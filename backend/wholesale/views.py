from datetime import date, timedelta
from currency.models import Currency, CartItem
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.db.models import Sum, Count
from django.db.models.functions import TruncDate
from wholesale.services.balance_service import BalanceService
from channels.layers import get_channel_layer
from django.http import JsonResponse
from asgiref.sync import async_to_sync
import json
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.formats import date_format
import logging
from django.db import transaction
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
from django.contrib import admin
import requests


from currency.models import Currency

from .models import (
    CashNode,
    CashBalance,
    CashMovement,
    WholesaleOrder,
    Shift,
    OperationBatch,
    StaffProfile,
    ManagerOrder,
    ManagerOrderItem,
    ManagerRequest,
)
from .services.operation_batch_service import OperationBatchService
from .services.manager_order_service import ManagerOrderService
from .services.manager_request_service import ManagerRequestService
import os


from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render

from wholesale.services.access import is_boss
from wholesale.services.profit_report import profit_report
from django.contrib import messages
from django.urls import reverse
from .models import OwnerAccount, OwnerCompany, OwnerOperation


@staff_member_required
def profit_report_view(request):
    if not is_boss(request.user):
        raise PermissionDenied
    today = timezone.localdate()
    try:
        date_from = date.fromisoformat(request.GET.get(
            "from", today.replace(day=1).isoformat()))
        date_to = date.fromisoformat(request.GET.get("to", today.isoformat()))
    except ValueError:
        date_from, date_to = today.replace(day=1), today
    return render(request, "wholesale/profit_report.html", {
        "report": profit_report(date_from, date_to),
        "date_from": date_from,
        "date_to": date_to,
    })


logger = logging.getLogger(__name__)


def _parse_dashboard_cell_value(value):
    if value in (None, "", "—"):
        return None
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    text = str(value).strip()
    if not text or text == "—":
        return None
    cleaned = text.replace(" ", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _format_dashboard_value(value):
    if value is None:
        return "—"
    return f"{value:,.0f}".replace(",", " ")


def build_dashboard_view_rows(rows, view_mode="cash"):
    if view_mode != "exchange":
        return rows

    grouped = {}

    for row in rows:
        cells = row.get("cells") or []
        if not cells:
            continue

        exchange_point_id = row.get("exchange_point_id")
        exchange_point_name = row.get("exchange_point_name") or "Без точки"
        key = (exchange_point_id, exchange_point_name)

        if key not in grouped:
            grouped[key] = {
                "node_id": None,
                "exchange_point_id": exchange_point_id,
                "exchange_point_name": exchange_point_name,
                "cells": [exchange_point_name],
                "opened_today_by": [],
                "is_group": True,
            }

        bucket = grouped[key]
        opener = row.get("opened_today_by")
        if opener and opener not in bucket["opened_today_by"]:
            bucket["opened_today_by"].append(opener)
        while len(bucket["cells"]) < len(cells):
            bucket["cells"].append("—")

        for idx in range(1, len(cells)):
            current_value = _parse_dashboard_cell_value(bucket["cells"][idx])
            incoming_value = _parse_dashboard_cell_value(cells[idx])
            if incoming_value is None:
                continue

            if current_value is None:
                current_value = 0

            bucket["cells"][idx] = _format_dashboard_value(
                current_value + incoming_value)

    return list(grouped.values())


@require_POST
@login_required
def switch_active_node_view(request):
    """Set an active CashNode in the session.

    Expected POST params:
    - node_id: integer

    Returns JSON: {"success": True, "selected_node_id": <id>} or error payload.
    """
    node_id = request.POST.get("node_id")
    if not node_id:
        return JsonResponse({"success": False, "error": "node_id is required"}, status=400)

    try:
        node_pk = int(node_id)
    except (TypeError, ValueError):
        return JsonResponse({"success": False, "error": "invalid node_id"}, status=400)

    staff = getattr(request.user, "staffprofile", None)
    if not staff:
        return JsonResponse({"success": False, "error": "staff profile not found"}, status=403)

    # Verify that requested node is allowed for this staff
    allowed = staff.nodes.filter(pk=node_pk).exists()
    if not allowed and not request.user.is_superuser:
        return JsonResponse({"success": False, "error": "node not permitted"}, status=403)

    node = get_object_or_404(CashNode, pk=node_pk, is_active=True)

    # Persist selection in session
    request.session["selected_node_id"] = node.pk

    return JsonResponse({"success": True, "selected_node_id": node.pk, "node_name": str(node)})


@require_POST
@login_required
def collect_cash_view(request):
    """Move cash from a 'desk' node to a 'safe' or 'car' node.

    Expected POST params:
    - source_node_id
    - target_node_id
    - currency_id
    - amount
    - comment (optional)

    Operation is atomic and uses select_for_update on balances.
    """
    data = request.POST
    source_id = data.get("source_node_id")
    target_id = data.get("target_node_id")
    currency_id = data.get("currency_id")
    amount_raw = data.get("amount")
    comment = data.get("comment", "")

    # Basic validation
    if not all([source_id, target_id, currency_id, amount_raw]):
        return JsonResponse({"success": False, "error": "missing required parameters"}, status=400)

    try:
        source_pk = int(source_id)
        target_pk = int(target_id)
        currency_pk = int(currency_id)
    except (TypeError, ValueError):
        return JsonResponse({"success": False, "error": "invalid id(s) provided"}, status=400)

    try:
        amount = Decimal(str(amount_raw))
    except (InvalidOperation, TypeError):
        return JsonResponse({"success": False, "error": "invalid amount"}, status=400)

    if amount <= 0:
        return JsonResponse({"success": False, "error": "amount must be positive"}, status=400)

    # Quantize to cents
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # Resolve objects
    source_node = get_object_or_404(CashNode, pk=source_pk, is_active=True)
    target_node = get_object_or_404(CashNode, pk=target_pk, is_active=True)
    currency = get_object_or_404(Currency, pk=currency_pk)

    # Business rules: source must be desk, target must be safe or car
    if source_node.node_type != "desk":
        return JsonResponse({"success": False, "error": "source node must be a desk"}, status=400)
    if target_node.node_type not in ("safe", "car"):
        return JsonResponse({"success": False, "error": "target node must be a safe or car"}, status=400)

    staff = getattr(request.user, "staffprofile", None)
    if not staff:
        return JsonResponse({"success": False, "error": "staff profile not found"}, status=403)

    # Permission check: staff must have access to the source node (or be superuser)
    if not (request.user.is_superuser or staff.nodes.filter(pk=source_node.pk).exists()):
        return JsonResponse({"success": False, "error": "no permission for source node"}, status=403)

    # Perform atomic move using row locking
    try:
        with transaction.atomic():
            src_qs = CashBalance.objects.select_for_update().filter(
                node=source_node, currency=currency)
            tgt_qs = CashBalance.objects.select_for_update().filter(
                node=target_node, currency=currency)

            source_balance = src_qs.first()
            if not source_balance:
                return JsonResponse({"success": False, "error": "source has no balance for this currency"}, status=400)

            if source_balance.balance < amount:
                return JsonResponse({"success": False, "error": "insufficient funds"}, status=400)

            target_balance = tgt_qs.first()
            if not target_balance:
                # create target balance row if absent
                target_balance = CashBalance.objects.create(
                    node=target_node, currency=currency, balance=Decimal("0.00"))

            # Update balances
            source_balance.balance = (
                source_balance.balance - amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            source_balance.save(update_fields=["balance"])

            target_balance.balance = (
                target_balance.balance + amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            target_balance.save(update_fields=["balance"])

            # Create movement records
            CashMovement.objects.create(
                node=source_node,
                currency=currency,
                movement_type="collect",
                amount=amount,
                comment=comment,
            )

            CashMovement.objects.create(
                node=target_node,
                currency=currency,
                movement_type="in",
                amount=amount,
                comment=comment,
            )

            # Create wholesale order linked to the currently open shift (if any)
            shift = Shift.objects.filter(staff=staff, is_open=True).first()
            WholesaleOrder.objects.create(
                shift=shift,
                currency=currency,
                order_type="collect",
                amount_currency=amount,
                comment=comment,
            )

    except Exception as exc:
        logger.exception("collect_cash_view failed")
        return JsonResponse({"success": False, "error": "internal error"}, status=500)

    return JsonResponse({
        "success": True,
        "amount": str(amount),
        "source_balance": str(source_balance.balance),
        "target_balance": str(target_balance.balance),
    })


logger = logging.getLogger(__name__)


def _operation_api_authorized(request):
    expected = os.getenv("API_KEY", "")
    authorization = request.headers.get("Authorization", "")
    return bool(expected) and authorization == f"ApiKey {expected}"


def _manager_request_payload(manager_request):
    return {
        "id": manager_request.pk,
        "status": manager_request.status,
        "manager_id": manager_request.manager_id,
        "cashier_id": manager_request.cashier_id,
        "node_id": manager_request.node_id,
        "node": manager_request.node.name,
        "order_type": manager_request.order_type,
        "currency": manager_request.currency.code,
        "target_currency": manager_request.target_currency.code if manager_request.target_currency else None,
        "amount_currency": str(manager_request.amount_currency),
        "actual_amount_currency": str(manager_request.actual_amount_currency) if manager_request.actual_amount_currency is not None else None,
        "rate": str(manager_request.rate),
        "comment": manager_request.comment,
        "wholesale_order_id": manager_request.wholesale_order_id,
        "created_at": manager_request.created_at.isoformat(),
        "completed_at": manager_request.completed_at.isoformat() if manager_request.completed_at else None,
    }


def _notify_manager_request_cashiers(request_id):
    manager_request = ManagerRequest.objects.select_related(
        "node", "currency", "target_currency").get(pk=request_id)
    token = os.getenv("TOKEN", "")
    if not token:
        logger.warning(
            "Telegram token is not configured; request %s was not sent", request_id)
        return

    shifts = Shift.objects.filter(
        node=manager_request.node,
        is_open=True,
        staff__role="cashier",
        staff__is_active=True,
    ).exclude(staff__telegram_user_id="").select_related("staff").distinct()
    text = (
        f"Новая заявка #{manager_request.pk} · {manager_request.node.name}\n"
        f"{manager_request.get_order_type_display()} {manager_request.amount_currency} "
        f"{manager_request.currency.code} по курсу {manager_request.rate}"
    )
    reply_markup = {"inline_keyboard": [[{
        "text": "Принять клиента",
        "callback_data": f"manager_request_accept:{manager_request.pk}",
    }]]}
    for shift in shifts:
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={
                    "chat_id": shift.staff.telegram_user_id,
                    "text": text,
                    "reply_markup": reply_markup,
                },
                timeout=5,
            )
            response.raise_for_status()
        except requests.RequestException:
            logger.exception(
                "Failed to notify cashier %s about manager request %s",
                shift.staff_id,
                request_id,
            )


def _staff_from_telegram_id(telegram_user_id, role):
    return StaffProfile.objects.filter(
        telegram_user_id=str(telegram_user_id),
        role=role,
        is_active=True,
    ).first()


def _manager_request_action_error(exc):
    status = 403 if isinstance(exc, PermissionDenied) else 400
    return JsonResponse({"success": False, "error": str(exc)}, status=status)


@csrf_exempt
def manager_requests_api(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Метод не поддерживается"}, status=405)
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)
    try:
        payload = json.loads(request.body or "{}")
        items = []
        for raw in payload.get("items", []):
            currency = Currency.objects.filter(
                code=raw["currency_code"], is_visible=True
            ).first()
            if not currency:
                raise ValidationError(
                    f"Валюта не найдена: {raw['currency_code']}")
            target_currency = None
            if raw.get("target_currency_code"):
                target_currency = Currency.objects.filter(
                    code=raw["target_currency_code"], is_visible=True
                ).first()
                if not target_currency:
                    raise ValidationError(
                        f"Валюта не найдена: {raw['target_currency_code']}"
                    )
            items.append({
                "currency": currency,
                "target_currency": target_currency,
                "order_type": raw["order_type"],
                "amount_currency": raw["amount_currency"],
                "rate": raw["rate"],
                "comment": raw.get("comment", ""),
            })

        manager_requests = ManagerRequestService.create_from_telegram(
            manager_telegram_id=payload.get("manager_telegram_id"),
            group_id=payload.get("telegram_group_id"),
            items=items,
            source_text=payload.get("source_text", ""),
            message_id=payload.get("telegram_message_id", ""),
        )
        for manager_request in manager_requests:
            transaction.on_commit(
                lambda request_id=manager_request.pk:
                _notify_manager_request_cashiers(request_id)
            )
        return JsonResponse({
            "success": True,
            "requests": [_manager_request_payload(item) for item in manager_requests],
        }, status=201)
    except PermissionDenied as exc:
        return _manager_request_action_error(exc)
    except (KeyError, json.JSONDecodeError, InvalidOperation, ValidationError, ValueError) as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


@csrf_exempt
@require_POST
def manager_request_claim_api(request, request_id):
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)
    try:
        payload = json.loads(request.body or "{}")
        cashier = _staff_from_telegram_id(
            payload.get("telegram_user_id"), "cashier")
        if not cashier:
            raise PermissionDenied(
                "Telegram-пользователь не связан с активным кассиром")
        manager_request = ManagerRequestService.claim(request_id, cashier)
        return JsonResponse({"success": True, "request": _manager_request_payload(manager_request)})
    except ManagerRequest.DoesNotExist:
        return JsonResponse({"success": False, "error": "Заявка не найдена"}, status=404)
    except PermissionDenied as exc:
        return _manager_request_action_error(exc)
    except (json.JSONDecodeError, ValidationError) as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


@csrf_exempt
@require_POST
def manager_request_amount_api(request, request_id):
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)
    try:
        payload = json.loads(request.body or "{}")
        cashier = _staff_from_telegram_id(
            payload.get("telegram_user_id"), "cashier")
        if not cashier:
            raise PermissionDenied(
                "Telegram-пользователь не связан с активным кассиром")
        manager_request = ManagerRequestService.set_actual_amount(
            request_id, cashier, payload["actual_amount_currency"]
        )
        return JsonResponse({"success": True, "request": _manager_request_payload(manager_request)})
    except ManagerRequest.DoesNotExist:
        return JsonResponse({"success": False, "error": "Заявка не найдена"}, status=404)
    except PermissionDenied as exc:
        return _manager_request_action_error(exc)
    except (KeyError, json.JSONDecodeError, InvalidOperation, ValidationError, ValueError) as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


@csrf_exempt
@require_POST
def manager_request_complete_api(request, request_id):
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)
    try:
        payload = json.loads(request.body or "{}")
        cashier = _staff_from_telegram_id(
            payload.get("telegram_user_id"), "cashier")
        if not cashier:
            raise PermissionDenied(
                "Telegram-пользователь не связан с активным кассиром")
        manager_request = ManagerRequestService.complete(request_id, cashier)
        return JsonResponse({"success": True, "request": _manager_request_payload(manager_request)})
    except ManagerRequest.DoesNotExist:
        return JsonResponse({"success": False, "error": "Заявка не найдена"}, status=404)
    except PermissionDenied as exc:
        return _manager_request_action_error(exc)
    except (json.JSONDecodeError, InvalidOperation, ValidationError, ValueError) as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


@csrf_exempt
@require_POST
def manager_request_close_api(request, request_id, action):
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)
    if action not in {"no-show", "cancel"}:
        return JsonResponse({"success": False, "error": "Неизвестное действие"}, status=404)
    try:
        payload = json.loads(request.body or "{}")
        manager = _staff_from_telegram_id(
            payload.get("telegram_user_id"), "manager")
        if not manager:
            raise PermissionDenied(
                "Telegram-пользователь не связан с активным менеджером")
        if action == "no-show":
            manager_request = ManagerRequestService.mark_no_show(
                request_id, manager)
        else:
            manager_request = ManagerRequestService.cancel(request_id, manager)
        return JsonResponse({"success": True, "request": _manager_request_payload(manager_request)})
    except ManagerRequest.DoesNotExist:
        return JsonResponse({"success": False, "error": "Заявка не найдена"}, status=404)
    except PermissionDenied as exc:
        return _manager_request_action_error(exc)
    except (json.JSONDecodeError, ValidationError) as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


def _manager_order_payload(order):
    return {
        "id": order.pk,
        "status": order.status,
        "source_text": order.source_text,
        "telegram_chat_id": order.telegram_chat_id,
        "telegram_message_id": order.telegram_message_id,
        "telegram_group_id": order.telegram_group_id,
        "confirmed_at": order.confirmed_at.isoformat() if order.confirmed_at else None,
        "created_at": order.created_at.isoformat(),
        "manager_id": order.manager_id,
        "items": [{
            "id": item.pk,
            "order_type": item.order_type,
            "currency": item.currency.code,
            "target_currency": item.target_currency.code if item.target_currency else None,
            "amount_currency": str(item.amount_currency),
            "rate": str(item.rate),
            "amount_base": str(item.amount_base),
            "bonus_percent": str(item.bonus_percent),
            "comment": item.comment,
            "wholesale_order_id": item.wholesale_order_id,
        } for item in order.items.select_related("currency", "target_currency")],
    }


@csrf_exempt
def manager_orders_api(request):
    if request.method == "GET":
        if not request.user.is_authenticated and not _operation_api_authorized(request):
            return JsonResponse({"success": False, "error": "Требуется авторизация"}, status=401)
        orders = ManagerOrder.objects.select_related(
            "manager").prefetch_related("items")
        status = request.GET.get("status")
        if status:
            orders = orders.filter(status=status)
        return JsonResponse({"success": True, "orders": [_manager_order_payload(order) for order in orders[:200]]})

    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Метод не поддерживается"}, status=405)
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)
    try:
        payload = json.loads(request.body or "{}")
        manager = StaffProfile.objects.filter(pk=payload.get(
            "manager_id"), role="manager", is_active=True).first()
        if not manager:
            manager = StaffProfile.objects.filter(
                role="manager", is_active=True).first()
        if not manager:
            raise ValidationError("Активный менеджер не найден")

        items = []
        for raw in payload.get("items", []):
            currency = Currency.objects.filter(
                code=raw["currency_code"], is_visible=True).first()
            if not currency:
                raise ValidationError(
                    f"Валюта не найдена: {raw['currency_code']}")
            target_currency = None
            if raw.get("target_currency_code"):
                target_currency = Currency.objects.filter(
                    code=raw["target_currency_code"], is_visible=True).first()
            items.append({
                "currency": currency,
                "target_currency": target_currency,
                "order_type": raw["order_type"],
                "amount_currency": raw["amount_currency"],
                "rate": raw["rate"],
                "bonus_percent": raw.get("bonus_percent", "5.00"),
                "comment": raw.get("comment", ""),
            })
        order = ManagerOrderService.create(
            manager=manager,
            items=items,
            source_text=payload.get("source_text", ""),
            chat_id=payload.get("telegram_chat_id", ""),
            message_id=payload.get("telegram_message_id", ""),
            group_id=payload.get("telegram_group_id", ""),
        )
        return JsonResponse({"success": True, "order": _manager_order_payload(order)}, status=201)
    except (KeyError, json.JSONDecodeError, InvalidOperation, ValidationError, ValueError) as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


@login_required
def manager_order_detail_api(request, order_id):
    order = get_object_or_404(ManagerOrder, pk=order_id)
    if request.method == "GET":
        return JsonResponse({"success": True, "order": _manager_order_payload(order)})
    if request.method == "DELETE":
        if order.status != "draft":
            return JsonResponse({"success": False, "error": "Можно отменить только предварительный заказ"}, status=400)
        order.status = "cancelled"
        order.save(update_fields=["status", "updated_at"])
        return JsonResponse({"success": True, "order": _manager_order_payload(order)})
    return JsonResponse({"success": False, "error": "Метод не поддерживается"}, status=405)


@csrf_exempt
@require_POST
def manager_order_confirm_api(request, order_id):
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)
    order = get_object_or_404(ManagerOrder, pk=order_id)
    try:
        staff = getattr(request.user, "staffprofile", None)
        order = ManagerOrderService.confirm(order, staff or order.manager)
        return JsonResponse({"success": True, "order": _manager_order_payload(order)})
    except ValidationError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


@csrf_exempt
@require_POST
def manager_order_cancel_api(request, order_id):
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)
    order = get_object_or_404(ManagerOrder, pk=order_id)
    if order.status != "draft":
        return JsonResponse({"success": False, "error": "Можно отменить только предварительный заказ"}, status=400)
    order.status = "cancelled"
    order.save(update_fields=["status", "updated_at"])
    return JsonResponse({"success": True, "order": _manager_order_payload(order)})


@csrf_exempt
@require_POST
def manager_order_item_api(request, order_id, item_id):
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)
    order = get_object_or_404(ManagerOrder, pk=order_id)
    item = get_object_or_404(ManagerOrderItem, pk=item_id, manager_order=order)
    if order.status != "draft":
        return JsonResponse({"success": False, "error": "Нельзя менять активный заказ"}, status=400)
    try:
        payload = json.loads(request.body or "{}")
        if "amount_currency" in payload:
            item.amount_currency = Decimal(str(payload["amount_currency"]))
        if "rate" in payload:
            item.rate = Decimal(str(payload["rate"]))
        if "bonus_percent" in payload:
            bonus = Decimal(str(payload["bonus_percent"]))
            if bonus not in {Decimal("5.00"), Decimal("10.00")}:
                raise ValidationError("Бонус позиции должен быть 5% или 10%")
            item.bonus_percent = bonus
        if "comment" in payload:
            item.comment = payload["comment"]
        item.amount_base = (
            item.amount_currency * item.rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        item.save()
        payload_items = _manager_order_payload(order)["items"]
        updated_item = next(
            entry for entry in payload_items if entry["id"] == item.pk)
        return JsonResponse({"success": True, "item": updated_item})
    except (json.JSONDecodeError, InvalidOperation, ValidationError) as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


@require_POST
def operation_batch_draft_api(request):
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)

    try:
        payload = json.loads(request.body or "{}")
        shift = None
        if payload.get("shift_id"):
            shift = Shift.objects.filter(
                pk=payload["shift_id"], is_open=True).first()

        manager = None
        if payload.get("manager_id"):
            manager = StaffProfile.objects.filter(
                pk=payload["manager_id"], role="manager", is_active=True
            ).first()
        if not manager:
            manager = StaffProfile.objects.filter(
                role="manager", is_active=True).first()
        if not manager:
            raise ValidationError("Активный менеджер не найден")
        if not shift:
            shift = Shift.objects.filter(staff=manager, is_open=True).first()

        positions = []
        for item in payload.get("positions", []):
            currency = Currency.objects.filter(
                code=item["currency_code"], is_visible=True).first()
            if not currency:
                raise ValidationError(
                    f"Валюта не найдена: {item['currency_code']}")
            positions.append({
                "currency": currency,
                "order_type": item["order_type"],
                "amount_currency": item["amount"],
                "rate": item["rate"],
                "comment": item.get("comment", ""),
                "bonus_type": item.get("bonus_type", "cold"),
            })

        batch = OperationBatchService.create_draft(
            shift=shift,
            manager=manager,
            positions=positions,
            source_text=payload.get("source_text", ""),
            chat_id=payload.get("telegram_chat_id", ""),
            message_id=payload.get("telegram_message_id", ""),
        )
        preview = [{
            "id": position.pk,
            "order_type": position.order_type,
            "currency": position.currency.code,
            "amount": str(position.amount_currency),
            "rate": str(position.rate),
            "bonus_type": position.deal_bonus.deal_type,
            "bonus_percent": "10" if position.deal_bonus.deal_type == "hot" else "5",
        } for position in batch.positions.select_related("currency", "deal_bonus")]
        return JsonResponse({"success": True, "batch_id": batch.pk, "positions": preview})
    except (KeyError, json.JSONDecodeError, InvalidOperation, ValidationError, ValueError) as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


@require_POST
def operation_batch_confirm_api(request, batch_id):
    if not _operation_api_authorized(request):
        return JsonResponse({"success": False, "error": "Unauthorized"}, status=401)

    try:
        payload = json.loads(request.body or "{}")
        manager = None
        if payload.get("manager_id"):
            manager = StaffProfile.objects.filter(
                pk=payload["manager_id"], role="manager", is_active=True
            ).first()
        if not manager:
            manager = StaffProfile.objects.filter(
                role="manager", is_active=True).first()
        if not manager:
            raise ValidationError("Активный менеджер не найден")
        batch = get_object_or_404(OperationBatch, pk=batch_id)
        batch = OperationBatchService.confirm(batch, manager)
        return JsonResponse({"success": True, "batch_id": batch.pk, "status": batch.status})
    except (KeyError, json.JSONDecodeError, ValidationError, ValueError) as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)


@transaction.atomic
def reverse_order(request, order_id):

    order = get_object_or_404(WholesaleOrder, id=order_id)

    # проверка 45 минут
    if timezone.now() - order.created_at > timedelta(minutes=45):
        raise ValidationError("Время сторно истекло")

    # только последний
    last_order = WholesaleOrder.objects.order_by("-created_at").first()
    if order.id != last_order.id:
        raise ValidationError("Можно сторнировать только последнюю операцию")

    reverse_type = {
        "buy": "sell",
        "sell": "buy",
        "in": "out",
        "out": "in"
    }[order.order_type]

    reverse_order = WholesaleOrder.objects.create(
        shift=order.shift,
        currency=order.currency,
        order_type=reverse_type,
        amount_currency=order.amount_currency,
        amount_base=order.amount_base,
        rate=order.rate,
        comment=f"Сторно #{order.id}",
    )

    # Пополняем поле profit для сторно-ордера: применяем ту же логику (sell +, buy -)
    if reverse_type == 'sell':
        reverse_order.profit = reverse_order.amount_base or Decimal('0')
    elif reverse_type == 'buy':
        reverse_order.profit = -(reverse_order.amount_base or Decimal('0'))
    else:
        reverse_order.profit = Decimal('0')
    reverse_order.save(update_fields=['profit'])

    # Отмечаем оригинал как сторнированный
    order.is_reversed = True
    order.save(update_fields=['is_reversed'])

    BalanceService.apply_order(reverse_order)

    return redirect(request.META.get("HTTP_REFERER", "/admin/"))


@login_required
def dashboard_balances_api(request):
    """
    Используется только для первоначальной загрузки,
    realtime работает через WebSocket.
    """

    balances = (
        CashBalance.objects
        .values(
            "node_id",
            "currency__code"
        )
        .annotate(total=Sum("balance"))
    )

    # include global totals for initial render
    try:
        date_str = request.GET.get("date")
        selected_date = None
        if date_str:
            try:
                selected_date = date.fromisoformat(date_str)
            except Exception:
                selected_date = None

        global_totals = BalanceService.compute_global_totals(selected_date)
    except Exception:
        global_totals = {"uah": 0, "usd": 0, "profit": 0}

    staff = getattr(request.user, "staffprofile", None)
    is_boss = bool(request.user.is_superuser or (
        staff and staff.role == "boss"))
    if not is_boss:
        global_totals = {
            key: value
            for key, value in global_totals.items()
            if key not in {"profit", "profit_usd", "profit_uah"}
        }

    return JsonResponse({
        "balances": list(balances),
        "global_totals": global_totals,
        "average_inventory_costs": (
            BalanceService.compute_average_inventory_costs()
        ),
    })


def dashboard_fragment(request):
    request.current_app = admin.site.name
    return admin.site.index(request)


def build_unfold_table(balances, selected_date=None, view_mode="cash", include_profit=True):
    collector_nodes = [
        node for node in balances if node.get("node_type") == "car"]
    cash_nodes = [node for node in balances if node.get("node_type") != "car"]

    # ─────────────────────────────
    # 📊 1. Собираем все валюты + totals
    # ─────────────────────────────
    currency_totals = {}

    for node in balances:
        for b in node["balances"]:
            code = b["currency"].lower()
            amount = b["amount"] or 0

            currency_totals[code] = currency_totals.get(code, 0) + amount

    # ─────────────────────────────
    # 📌 2. Сортировка валют по sort_order
    # ─────────────────────────────
    currencies_qs = Currency.objects.all().order_by("sort_order")

    currencies = []
    display_names = {}

    for c in currencies_qs:

        code = c.code.lower()

        # Определяем, что выводить в заголовок (short_name или код)
        name_to_show = c.short_name if c.short_name else c.code.upper()

        # ❌ убираем валюты которых нет
        if currency_totals.get(code, 0) == 0:
            continue

        currencies.append(code)
        display_names[code] = name_to_show

    # ─────────────────────────────
    # 💰 3. Вставляем USD total после UAH
    # ─────────────────────────────
    final_columns = []

    for code in currencies:
        final_columns.append(code)

        if code == "uah":
            final_columns.append("usd_total")

    # ─────────────────────────────
    # 🧾 4. HEADERS
    # ─────────────────────────────
    headers = ["Касса"]

    for col in final_columns:
        if col == "usd_total":
            headers.append("Общий $")
        else:
            headers.append(display_names.get(col, col.upper()))

    # Добавляем Сделки для всех ролей и Прибыль только для boss/superuser
    headers.append("Сделки")
    if include_profit:
        headers.append("Прибыль")

    # Подготовим агрегацию по ордерам для выбранной даты (если передана)
    orders_aggs = {}
    average_inventory_costs = BalanceService.compute_average_inventory_costs()
    if selected_date is not None:
        qs = (
            WholesaleOrder.objects
            .filter(created_at__date=selected_date)
            # .exclude(order_type='out')
            .values('shift__node_id')
            .annotate(deals_count=Count('id'), profit_sum=Sum('profit'))
        )
        for r in qs:
            node_id = r.get('shift__node_id')
            if node_id is None:
                continue
            orders_aggs[node_id] = {
                'deals_count': r.get('deals_count') or 0,
                'profit_sum': r.get('profit_sum') or 0,
            }

        # Prepare currency sell rates and USD buy rate
        try:
            rates_qs = CartItem.objects.filter(
                exchanger_id=1).values('currency__code', 'sell', 'buy')
            rates = {}
            usd_buy_rate = Decimal('1.0')  # По умолчанию

            for it in rates_qs:
                code = (it.get('currency__code') or '').lower()
                try:
                    rates[code] = Decimal(it.get('sell') or 0)
                except (InvalidOperation, TypeError):
                    rates[code] = Decimal('0')

                # Сохраняем курс покупки для USD
                if code == 'usd':
                    try:
                        usd_buy_rate = Decimal(it.get('buy') or 1)
                    except (InvalidOperation, TypeError):
                        pass

            rates['uah'] = Decimal('1.0')
            rates['usdold'] = rates.get('usd', Decimal('0.0'))
        except Exception:
            rates = None

    # ─────────────────────────────
    # 📄 5. ROWS
    # ─────────────────────────────
    balances = sorted(
        balances,
        key=lambda node: (
            node.get("exchange_point") is None,
            getattr(node.get("exchange_point"), "id", 0),
        ),
    )

    rows = []
    collector_rows = []

    for node in balances:

        # 👉 делаем быстрый dict валют
        currency_map = {
            b["currency"].lower(): b["amount"]
            for b in node["balances"]
        }

        first_cell = node["node_name"]

        row = [first_cell]

        for col in final_columns:

            if col == "usd_total":
                val = node.get("usd", {}).get("total", 0)
            else:
                val = currency_map.get(col, 0)

            if val:

                fl_val = f'{val:,.0f}'
                content = fl_val.replace(",", " ")
            else:
                content = "—"

            row.append(content)

        # Добавляем сделки и прибыль для узла
        node_id = node.get('node_id')
        deals_val = orders_aggs.get(node_id, {}).get('deals_count', 0)

        # Try to compute profit from morning snapshot if available for the node
        profit_val = None
        if selected_date is not None and rates is not None:
            try:
                shift = Shift.objects.filter(
                    node_id=node_id, opened_at__date=selected_date).first()
                if shift and shift.morning_balances:
                    # morning equivalent
                    morning_total = Decimal('0')
                    for code, info in (shift.morning_balances or {}).items():
                        try:
                            amount = Decimal(str(info.get('amount') or 0))
                        except Exception:
                            amount = Decimal('0')
                        morning_total += amount * \
                            rates.get(code.lower(), Decimal('0'))

                    # evening/current equivalent from DB
                    bal_qs = CashBalance.objects.filter(
                        node_id=node_id).select_related('currency')
                    evening_total = Decimal('0')
                    for b in bal_qs:
                        code = (b.currency.code or '').lower()
                        evening_total += Decimal(b.balance or 0) * \
                            rates.get(code, Decimal('0'))

                    # subtract collection movements effect so they don't affect profit
                    from wholesale.models import CashMovement
                    collection_movements = CashMovement.objects.filter(
                        node_id=node_id,
                        created_at__date=selected_date,
                        movement_type__in=["add", "collect"]
                    ).select_related('currency')

                    collection_effect = Decimal('0')
                    for cm in collection_movements:
                        code = (cm.currency.code or '').lower()
                        rate = rates.get(code, Decimal('0'))
                        # add увеличивает баланс → вычитаем из прибыли
                        # collect уменьшает баланс → не вычитаем
                        if cm.movement_type == 'add':
                            collection_effect += Decimal(cm.amount or 0) * rate
                        else:  # collect
                            collection_effect -= Decimal(cm.amount or 0) * rate

                    profit_val = evening_total - morning_total - collection_effect
            except Exception:
                profit_val = None

        if profit_val is None:
            profit_val = orders_aggs.get(node_id, {}).get('profit_sum', 0)

        row.append(str(deals_val))
        if include_profit:
            # Форматируем прибыль как целое с разделением пробелом
            row.append(f"{float(profit_val):,.0f}".replace(",", " "))

        node_row = {
            "node_id": node["node_id"],
            "exchange_point_id": getattr(node.get("exchange_point"), "id", None),
            "exchange_point_name": str(node.get("exchange_point") or ""),
            "opened_today_by": [node["opened_today_by"]] if node.get("opened_today_by") else [],
            "opened_today_by": [node["opened_today_by"]] if node.get("opened_today_by") else [],
            "cells": row,
            "row_kind": "collector-node" if node.get("node_type") == "car" else "node",
        }
        if node.get("node_type") == "car":
            collector_rows.append(node_row)
        else:
            rows.append(node_row)

    rows = build_dashboard_view_rows(rows, view_mode=view_mode)
    cell_currency_codes = [None] + final_columns + ["deals"]
    if include_profit:
        cell_currency_codes.append("profit")
    for row_obj in rows:
        row_obj["cell_currency_codes"] = cell_currency_codes
        if row_obj.get("exchange_point_id") is not None:
            row_obj["row_kind"] = "exchange"

    for row_obj in collector_rows:
        row_obj["cell_currency_codes"] = cell_currency_codes

    collector_table = None
    if collector_nodes:
        visible_columns = []
        for column in final_columns:
            if column == "usd_total":
                has_balance = any(
                    node.get("usd", {}).get("total", 0) != 0
                    for node in collector_nodes
                )
            else:
                has_balance = any(
                    balance["amount"] != 0
                    for node in collector_nodes
                    for balance in node["balances"]
                    if balance["currency"].lower() == column
                )
            if has_balance:
                visible_columns.append(column)

        visible_indexes = [final_columns.index(
            column) + 1 for column in visible_columns]
        collector_currency_codes = [None, *visible_columns, "deals", "profit"]
        collector_table_rows = [
            {
                **row_obj,
                "cells": [
                    row_obj["cells"][0],
                    *(row_obj["cells"][index] for index in visible_indexes),
                    *row_obj["cells"][-2:],
                ],
                "cell_currency_codes": collector_currency_codes,
            }
            for row_obj in collector_rows
        ]
        collector_totals_row = ["ИТОГО"]
        for column in visible_columns:
            if column == "usd_total":
                total = sum(
                    node.get("usd", {}).get("total", 0)
                    for node in collector_nodes
                )
            else:
                total = sum(
                    balance["amount"]
                    for node in collector_nodes
                    for balance in node["balances"]
                    if balance["currency"].lower() == column
                )
            collector_totals_row.append(f"{total:,.0f}".replace(",", " "))

        collector_totals_row.extend([
            f"{sum(_parse_dashboard_cell_value(row_obj['cells'][-2]) or 0 for row_obj in collector_rows):,.0f}".replace(
                ",", " "),
            f"{sum(_parse_dashboard_cell_value(row_obj['cells'][-1]) or 0 for row_obj in collector_rows):,.0f}".replace(
                ",", " "),
        ])
        collector_table_rows.append({
            "cells": collector_totals_row,
            "cell_currency_codes": collector_currency_codes,
            "row_kind": "collector-total",
        })

        collector_table = {
            "headers": [
                "Инкассаторы",
                *(headers[index] for index in visible_indexes),
                *headers[-2:],
            ],
            "rows": collector_table_rows,
        }

    totals_row = ["ИТОГО"]

    for col in final_columns:
        if col == "usd_total":
            total = sum(n.get("usd", {}).get("total", 0) for n in cash_nodes)
        else:
            total = sum(
                next((b["amount"]
                      for b in n["balances"] if b["currency"].lower() == col), 0)
                for n in cash_nodes
            )

        totals_row.append(f"{total:,.0f}".replace(",", " "))

    deals_total = sum(
        _parse_dashboard_cell_value(row_obj["cells"][-2]) or 0
        for row_obj in rows
    )
    profit_total = sum(
        _parse_dashboard_cell_value(row_obj["cells"][-1]) or 0
        for row_obj in rows
    )
    totals_row.append(f"{deals_total:,.0f}".replace(",", " "))
    if include_profit:
        totals_row.append(f"{profit_total:,.0f}".replace(",", " "))

    rows.append({
        "node_id": None,
        "cells": totals_row,
        "cell_currency_codes": cell_currency_codes,
        "row_kind": "total",
    })

    average_row = ["Ср. себестоимость остатка"]
    for col in final_columns:
        if col == "usd_total":
            average_row.append("—")
            continue

        average_cost = average_inventory_costs.get(col.lower())
        if average_cost is None:
            average_row.append("—")
        else:
            average_row.append(f"{average_cost:,.4f}".replace(",", " "))

    average_row.append("—")
    if include_profit:
        average_row.append("—")
    rows.append({
        "node_id": None,
        "cells": average_row,
        "cell_currency_codes": cell_currency_codes,
        "row_kind": "average",
    })

    # Рассчитываем эквиваленты валют в UAH и USD для круговой диаграммы
    currency_breakdown = {}
    if rates is not None:
        for col in final_columns:
            if col == "usd_total":
                continue

            # Считаем сырую сумму по этой валюте во всех кассах
            raw_total = sum(
                next((b["amount"]
                     for b in n["balances"] if b["currency"] == col), 0)
                for n in balances
            )

            if raw_total > 0:
                rate = rates.get(col.lower(), Decimal('0'))
                uah_equiv = Decimal(raw_total) * rate

                # Считаем Эквивалент в долларе (UAH эквивалент / курс покупки USD)
                if usd_buy_rate > 0:
                    usd_equiv = uah_equiv / usd_buy_rate
                else:
                    usd_equiv = Decimal('0')

                if uah_equiv > 0 or col.lower() == 'uah':
                    # Теперь мы передаем не просто цифру, а объект со всеми данными
                    currency_breakdown[col.upper()] = {
                        "name": display_names.get(col.lower(), col.upper()),
                        "amount": float(raw_total),
                        "uah_equiv": float(uah_equiv),
                        "usd_equiv": float(usd_equiv)
                    }
    else:
        currency_breakdown = {}

    return {
        "headers": headers,
        "rows": rows,
        "columns": final_columns,
        "striped": True,
        "hoverable": True,
        "currency_breakdown": json.dumps(currency_breakdown),
        "collector_table": collector_table,
    }


def dashboard_callback(request, context):

    user = request.user
    staff = getattr(user, "staffprofile", None)

    is_boss = bool(
        request.user.is_superuser or
        (staff and staff.role == "boss")
    )
    is_senior = bool(
        request.user.is_superuser or
        (staff and staff.role in {"boss", "senior"})
    )

    selected_date = request.GET.get("date")
    if selected_date:
        try:
            selected_date = date.fromisoformat(selected_date)
        except ValueError:
            selected_date = timezone.localdate()
    else:
        selected_date = timezone.localdate()

    today = timezone.localdate()
    prev_date = selected_date - timedelta(days=1)
    next_date = selected_date + timedelta(days=1)

    dashboard_view = request.GET.get("view", "cash")
    if dashboard_view not in {"cash", "exchange"}:
        dashboard_view = "cash"

    context["selected_date"] = selected_date
    context["today"] = today
    context["prev_date"] = prev_date
    context["next_date"] = next_date
    context["dashboard_view"] = dashboard_view
    context["is_senior"] = is_senior
    context["is_boss"] = is_boss

    if request.GET.get("_dashboard_fragment") != "1":
        context["dashboard_loading"] = True
        context["dashboard_balances"] = []
        return context

    context["dashboard_loading"] = False
    dashboard = BalanceService.get_dashboard_balances(selected_date)

    first_day_of_month = selected_date.replace(day=1)
    context["profit_report_from"] = first_day_of_month
    context["profit_report"] = None
    if is_boss:
        try:
            context["profit_report"] = profit_report(
                first_day_of_month, selected_date)
        except Exception:
            # Отчёт не должен ломать весь дашборд
            logger.exception("profit_report failed for %s", selected_date)

    if user.is_superuser or is_senior:
        table = build_unfold_table(
            dashboard,
            selected_date,
            view_mode=dashboard_view,
            include_profit=is_boss,
        )
        context["collector_table"] = (
            table.pop("collector_table", None) if is_boss else None
        )
        context["dashboard_balances"] = table
        # Глобальные итоги с прибылью доступны только boss/superuser.
        try:
            if not is_boss:
                context["global_totals"] = None
                return context
            global_totals = BalanceService.compute_global_totals(selected_date)
            # Добавляем наш breakdown в глобальные итоги
            global_totals['currency_breakdown'] = table.get(
                "currency_breakdown", "{}")
            context["global_totals"] = global_totals
        except Exception:
            context["global_totals"] = {
                "uah": 0, "usd": 0, "profit": 0, "currency_breakdown": "{}"}
        return context

    if staff and staff.role == "cashier":
        # Показываем только балансы по тем кассам, к которым у кассира есть доступ.
        allowed_node_ids = set(staff.nodes.filter(
            is_active=True).values_list("id", flat=True))
        context["dashboard_balances"] = [
            node for node in dashboard if node.get("node_id") in allowed_node_ids
        ]

    return context


def build_weekly_dashboard_stats(selected_date):
    week_start = selected_date - timedelta(days=7)
    daily_orders = (
        WholesaleOrder.objects
        .filter(
            created_at__date__gte=week_start,
            created_at__date__lt=selected_date,
            order_type__in=("buy", "sell"),
        )
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(deals=Count("id"), profit=Sum("profit"))
    )
    daily_stats = {row["day"]: row for row in daily_orders}

    usd_sell_rate = CartItem.objects.filter(
        exchanger_id=1,
        currency__code__iexact="usd",
    ).values_list("sell", flat=True).first()
    try:
        usd_sell_rate = Decimal(str(usd_sell_rate or 0))
    except (InvalidOperation, TypeError):
        usd_sell_rate = Decimal("0")

    result = []
    for day_offset in range(7):
        day = week_start + timedelta(days=day_offset)
        stats = daily_stats.get(day, {})
        profit = stats.get("profit") or Decimal("0")
        profit_usd = profit / usd_sell_rate if usd_sell_rate else Decimal("0")
        result.append({
            "label": date_format(day, "D"),
            "deals": stats.get("deals", 0),
            "profit": float(profit_usd),
        })

    return result


@login_required
@transaction.atomic
def switch_cashdesk(request, shift_id):
    """API: переключить активную кассу открытой смены.

    POST payload: {"node_id": <int>} или form-data `node_id`.
    Возвращает JSON: {success: bool, node: {id,name}, balances: {CODE: amount}}
    """
    # Получаем смену
    shift = get_object_or_404(Shift, pk=shift_id)

    # Проверяем, что смена открыта
    if not shift.is_open:
        return JsonResponse({"error": "Смена закрыта"}, status=400)

    # Проверяем принадлежность смены пользователю (или суперюзеру)
    staff_user = getattr(shift.staff, 'user', None)
    if not (request.user.is_superuser or staff_user == request.user):
        return JsonResponse({"error": "Не ваша смена"}, status=403)

    # Достаём node_id из body или form
    try:
        if request.content_type == 'application/json':
            payload = json.loads(request.body.decode('utf-8') or '{}')
            node_id = payload.get('node_id')
        else:
            node_id = request.POST.get('node_id')
    except Exception:
        node_id = None

    if not node_id:
        return JsonResponse({"error": "node_id required"}, status=400)

    new_node = get_object_or_404(CashNode, pk=node_id)

    # Проверяем, что у сотрудника есть доступ к этой кассе
    if not shift.staff.nodes.filter(pk=new_node.pk, is_active=True).exists():
        return JsonResponse({"error": "Нет доступа к выбранной кассе"}, status=403)

    old_node = shift.node
    if old_node and old_node.pk == new_node.pk:
        # Ничего не меняем
        balances = {b.currency.code: str(b.balance) for b in CashBalance.objects.filter(
            node=new_node).select_related('currency')}
        return JsonResponse({"success": True, "node": {"id": new_node.id, "name": str(new_node)}, "balances": balances})

    # Делегируем переключение в модельную логику
    try:
        shift.switch_node(new_node, by_user=request.user)
        logger.info("Shift %s: node switched %s -> %s by %s", shift.id,
                    getattr(old_node, 'id', None), new_node.id, request.user.id)
    except ValidationError as e:
        return JsonResponse({"error": str(e)}, status=400)

    # Отдаём балансы новой кассы
    balances = {b.currency.code: str(b.balance) for b in CashBalance.objects.filter(
        node=new_node).select_related('currency')}

    # Отправляем уведомление в глобальную dashboard группу через Channels
    try:
        channel_layer = get_channel_layer()
        payload = {
            "event": "cashdesk_switched",
            "shift_id": shift.id,
            "node": {"id": new_node.id, "name": str(new_node)},
            "balances": balances,
            "changed_by": request.user.id,
        }
        async_to_sync(channel_layer.group_send)(
            "dashboard_global",
            {"type": "balance_update", "data": payload},
        )
    except Exception:
        logger.exception(
            "Failed to send websocket notification for shift %s", shift.id)

    return JsonResponse({"success": True, "node": {"id": new_node.id, "name": str(new_node)}, "balances": balances})


# ─── Расход компании с личного счёта собственника ────────────────────────────

def _to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _default_ids(user, companies, accounts):
    """Компания по умолчанию: которой пользователь пользовался последний раз,
    иначе самая частая среди расходов. Валюта: гривна этой компании, иначе первая."""
    company_ids = set(companies.values_list("pk", flat=True))
    last = (OwnerOperation.objects.filter(created_by=user, kind="expense")
            .order_by("-created_at")
            .values_list("account__company_id", flat=True).first())
    if last not in company_ids:
        last = (OwnerOperation.objects
                .filter(kind="expense", account__company__in=company_ids)
                .values("account__company_id")
                .annotate(n=Count("id"))
                .order_by("-n")
                .values_list("account__company_id", flat=True).first())
    if last not in company_ids:
        last = companies.values_list("pk", flat=True).first()

    account = (accounts.filter(company_id=last, currency__code__iexact="uah").first()
               or accounts.filter(company_id=last).first())
    return last, (account.pk if account else None)


@staff_member_required
def owner_expense_view(request):
    if not is_boss(request.user):
        raise PermissionDenied

    companies = OwnerCompany.objects.filter(is_active=True).order_by("name")
    accounts = (OwnerAccount.objects.filter(company__is_active=True)
                .select_related("company", "currency")
                .order_by("company__name", "currency__sort_order"))

    ctx = {
        "companies": companies,
        "accounts": accounts,
        "error": None,
        "amount": "",
        "comment": "",
    }

    if request.method == "POST":
        try:
            op = OwnerExpenseService.create_and_post(
                account_id=request.POST.get("account"),
                amount_raw=request.POST.get("amount"),
                comment=request.POST.get("comment"),
                actor=request.user,
            )
            messages.success(
                request,
                f"Расход {op.amount} {op.account.currency.code.upper()} "
                f"· {op.account.company.name} проведён",
            )
            return redirect(reverse("admin:index"))
        except ValidationError as exc:
            ctx["error"] = exc.messages[0]
            ctx["amount"] = request.POST.get("amount", "")
            ctx["comment"] = request.POST.get("comment", "")
            ctx["selected_account_id"] = _to_int(request.POST.get("account"))
            ctx["selected_company_id"] = (
                OwnerAccount.objects.filter(pk=ctx["selected_account_id"])
                .values_list("company_id", flat=True).first())
    else:
        company_id, account_id = _default_ids(
            request.user, companies, accounts)
        ctx["selected_company_id"] = company_id
        ctx["selected_account_id"] = account_id

    return render(request, "wholesale/owner_expense.html", ctx)


class OwnerExpenseService:
    @staticmethod
    @transaction.atomic
    def create_and_post(account_id, amount_raw, comment, actor):
        comment = (comment or "").strip()
        if not comment:
            raise ValidationError("Заполните комментарий")

        try:
            amount = Decimal(str(amount_raw or "").replace(" ", "")
                             .replace("\xa0", "").replace(",", "."))
        except (InvalidOperation, ValueError):
            raise ValidationError("Введите сумму числом")
        amount = amount.quantize(Decimal("0.01"))
        if amount <= 0:
            raise ValidationError("Сумма должна быть больше нуля")

        account = (OwnerAccount.objects.select_related("company", "currency")
                   .filter(pk=_to_int(account_id), company__is_active=True).first())
        if account is None:
            raise ValidationError("Выберите валюту")

        op = OwnerOperation.objects.create(
            account=account, kind="expense", amount=amount,
            comment=comment, created_by=actor, status="draft",
        )
        # Импорт внутри функции: сервис проведения не должен ломать загрузку views при старте
        from .services.owner_operation_service import OwnerOperationService
        OwnerOperationService.post(op.pk, actor)
        op.refresh_from_db()
        return op
