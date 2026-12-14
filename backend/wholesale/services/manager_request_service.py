from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from wholesale.models import CashNode, ManagerRequest, Shift, StaffProfile
from wholesale.services.order_service import OrderService


class ManagerRequestService:
    @staticmethod
    @transaction.atomic
    def create_from_app(
        manager,
        node_id,
        currency,
        order_type,
        amount_currency,
        rate,
        comment="",
    ):
        if manager.role != "manager" or not manager.is_active:
            raise PermissionDenied("Создавать заявки может только активный менеджер")

        node = CashNode.objects.filter(pk=node_id, is_active=True).first()
        if not node:
            raise ValidationError("Выбранная касса не найдена или отключена")
        if not manager.nodes.filter(pk=node.pk).exists():
            raise PermissionDenied("Менеджеру не разрешено создавать заявки для этой кассы")
        if order_type not in {"buy", "sell"}:
            raise ValidationError("Для заявки выберите покупку или продажу")

        amount = Decimal(str(amount_currency))
        request_rate = Decimal(str(rate))
        if amount <= 0 or request_rate <= 0:
            raise ValidationError("Сумма и курс должны быть больше нуля")

        return ManagerRequest.objects.create(
            manager=manager,
            node=node,
            currency=currency,
            order_type=order_type,
            amount_currency=amount,
            rate=request_rate,
            comment=comment.strip(),
            source_text=(
                f"{node.name}: {amount} {currency.code} "
                f"по {request_rate} {dict(ManagerRequest.ORDER_TYPES)[order_type].lower()}"
            ),
        )

    @staticmethod
    @transaction.atomic
    def create_from_telegram(
        manager_telegram_id,
        group_id,
        items,
        source_text="",
        message_id="",
    ):
        manager = StaffProfile.objects.filter(
            telegram_user_id=str(manager_telegram_id),
            role="manager",
            is_active=True,
        ).first()
        if not manager:
            raise PermissionDenied(
                "Telegram-пользователь не связан с активным менеджером")

        node = CashNode.objects.filter(
            telegram_group_id=str(group_id), is_active=True
        ).first()
        if not node:
            raise ValidationError(
                "Для этой Telegram-группы не настроена точка обмена")
        if not manager.nodes.filter(pk=node.pk).exists():
            raise PermissionDenied(
                "Менеджеру не разрешено создавать заявки для этой точки")
        if not items:
            raise ValidationError(
                "Заявка должна содержать хотя бы одну операцию")

        requests = []
        for item in items:
            amount = Decimal(str(item["amount_currency"]))
            rate = Decimal(str(item["rate"]))
            if amount <= 0 or rate <= 0:
                raise ValidationError("Сумма и курс должны быть больше нуля")
            if item["order_type"] not in {"buy", "sell", "exchange"}:
                raise ValidationError("Неизвестный тип операции")
            requests.append(ManagerRequest.objects.create(
                manager=manager,
                node=node,
                currency=item["currency"],
                target_currency=item.get("target_currency"),
                order_type=item["order_type"],
                amount_currency=amount,
                rate=rate,
                comment=item.get("comment", ""),
                source_text=source_text,
                telegram_message_id=str(message_id),
            ))
        return requests

    @staticmethod
    @transaction.atomic
    def claim(request_id, cashier):
        request = ManagerRequest.objects.select_for_update().select_related(
            "node").get(pk=request_id)
        if cashier.role != "cashier" or not cashier.is_active:
            raise PermissionDenied(
                "Заявку может принять только активный кассир")
        if request.status != "pending":
            raise ValidationError("Заявка уже закрыта")
        if request.cashier_id and request.cashier_id != cashier.pk:
            raise ValidationError("Заявку уже принял другой кассир")
        if not Shift.objects.filter(
            staff=cashier, node=request.node, is_open=True
        ).exists():
            raise PermissionDenied(
                "Для этой точки у кассира нет открытой смены")
        if not request.cashier_id:
            request.cashier = cashier
            request.claimed_at = timezone.now()
            request.save(update_fields=["cashier", "claimed_at"])
        return request

    @staticmethod
    @transaction.atomic
    def set_actual_amount(request_id, cashier, actual_amount):
        request = ManagerRequest.objects.select_for_update().get(pk=request_id)
        if cashier.role != "cashier" or not cashier.is_active:
            raise PermissionDenied(
                "Изменить сумму может только активный кассир")
        if request.status != "pending":
            raise ValidationError("Заявка уже закрыта")
        if request.cashier_id != cashier.pk:
            raise PermissionDenied("Сначала примите заявку")
        if not Shift.objects.filter(
            staff=cashier, node=request.node, is_open=True
        ).exists():
            raise PermissionDenied(
                "Для этой точки у кассира нет открытой смены")
        amount = Decimal(str(actual_amount))
        if amount <= 0:
            raise ValidationError("Фактическая сумма должна быть больше нуля")
        request.actual_amount_currency = amount
        request.save(update_fields=["actual_amount_currency"])
        return request

    @staticmethod
    @transaction.atomic
    def complete(request_id, cashier):
        request = ManagerRequest.objects.select_for_update().select_related(
            "node", "currency").get(pk=request_id)
        if cashier.role != "cashier" or not cashier.is_active:
            raise PermissionDenied(
                "Провести заявку может только активный кассир")
        if request.status != "pending":
            raise ValidationError("Заявка уже закрыта")
        if request.cashier_id != cashier.pk:
            raise PermissionDenied("Сначала примите заявку")
        shift = Shift.objects.filter(
            staff=cashier, node=request.node, is_open=True
        ).first()
        if not shift:
            raise PermissionDenied(
                "Для этой точки у кассира нет открытой смены")

        amount = request.actual_amount_currency
        if amount is None:
            raise ValidationError("Сначала укажите фактическую сумму")

        wholesale_order = OrderService.create_order(
            shift=shift,
            currency=request.currency,
            order_type=request.order_type,
            amount_currency=amount,
            rate=request.rate,
            comment=request.comment,
            base_currency=request.target_currency,
        )
        request.actual_amount_currency = amount
        request.wholesale_order = wholesale_order
        request.status = "completed"
        request.closed_by = cashier
        request.completed_at = timezone.now()
        request.save(update_fields=[
            "actual_amount_currency", "wholesale_order", "status",
            "closed_by", "completed_at",
        ])
        return request

    @staticmethod
    @transaction.atomic
    def mark_no_show(request_id, actor):
        request = ManagerRequest.objects.select_for_update().get(pk=request_id)
        if request.status != "pending":
            raise ValidationError("Заявка уже закрыта")
        if actor.role == "manager":
            ManagerRequestService._authorize_manager(request, actor)
        elif actor.role == "cashier":
            if not actor.is_active:
                raise PermissionDenied("Кассир неактивен")
            if request.cashier_id and request.cashier_id != actor.pk:
                raise PermissionDenied("Заявку принял другой кассир")
            if not Shift.objects.filter(
                staff=actor, node=request.node, is_open=True
            ).exists():
                raise PermissionDenied("Для этой точки у кассира нет открытой смены")
        else:
            raise PermissionDenied("Только менеджер или кассир может отметить неявку")

        request.status = "no_show"
        request.closed_by = actor
        request.completed_at = timezone.now()
        request.save(update_fields=["status", "closed_by", "completed_at"])
        return request

    @staticmethod
    @transaction.atomic
    def cancel(request_id, manager):
        request = ManagerRequest.objects.select_for_update().get(pk=request_id)
        ManagerRequestService._authorize_manager(request, manager)
        if request.status != "pending":
            raise ValidationError("Заявка уже закрыта")
        request.status = "cancelled"
        request.closed_by = manager
        request.completed_at = timezone.now()
        request.save(update_fields=["status", "closed_by", "completed_at"])
        return request

    @staticmethod
    def _authorize_manager(request, manager):
        if manager.role != "manager" or not manager.is_active:
            raise PermissionDenied(
                "Только активный менеджер может выполнить это действие")
        if request.manager_id != manager.pk:
            raise PermissionDenied("Менеджер не может управлять этой заявкой")
