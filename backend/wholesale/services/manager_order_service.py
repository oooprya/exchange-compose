from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from wholesale.models import ManagerOrder, ManagerOrderItem, Shift, WholesaleOrder
from wholesale.services.balance_service import BalanceService, broadcast_balance, get_node_balances


class ManagerOrderService:
    @staticmethod
    @transaction.atomic
    def create(manager, items, source_text="", chat_id="", message_id="", group_id=""):
        if not items:
            raise ValidationError(
                "Заказ должен содержать хотя бы одну позицию")

        order = ManagerOrder.objects.create(
            manager=manager,
            status="draft",
            source_text=source_text,
            telegram_chat_id=str(chat_id),
            telegram_message_id=str(message_id),
            telegram_group_id=str(group_id),
        )

        for item in items:
            amount = Decimal(str(item["amount_currency"]))
            rate = Decimal(str(item["rate"]))
            bonus = Decimal(str(item.get("bonus_percent", "5.00")))
            if bonus not in {Decimal("5.00"), Decimal("10.00")}:
                raise ValidationError("Бонус позиции должен быть 5% или 10%")

            amount_base = (amount * rate).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            ManagerOrderItem.objects.create(
                manager_order=order,
                currency=item["currency"],
                target_currency=item.get("target_currency"),
                order_type=item["order_type"],
                amount_currency=amount,
                rate=rate,
                amount_base=amount_base,
                bonus_percent=bonus,
                comment=item.get("comment", ""),
            )
        return order

    @staticmethod
    @transaction.atomic
    def confirm(order, reviewer):
        if order.status != "draft":
            raise ValidationError("Заказ уже обработан")

        shift = Shift.objects.filter(staff=order.manager, is_open=True).first()
        for item in order.items.select_related("currency", "target_currency"):
            if item.wholesale_order_id:
                continue

            profit = item.amount_base if item.order_type == "sell" else - \
                item.amount_base if item.order_type == "buy" else Decimal("0")
            wholesale_order = WholesaleOrder.objects.create(
                shift=shift,
                currency=item.currency,
                base_currency=item.target_currency,
                order_type=item.order_type,
                amount_currency=item.amount_currency,
                rate=item.rate,
                amount_base=item.amount_base,
                profit=profit,
                comment=item.comment,
                status="active",
            )
            item.wholesale_order = wholesale_order
            item.save(update_fields=["wholesale_order"])

            if shift and item.order_type in {"buy", "sell"}:
                BalanceService.apply_order(
                    wholesale_order, base_currency=item.target_currency)

        order.status = "active"
        order.confirmed_by = reviewer
        order.confirmed_at = timezone.now()
        order.save(update_fields=[
                   "status", "confirmed_by", "confirmed_at", "updated_at"])

        if shift:
            broadcast_balance(get_node_balances(
                node_id=shift.node_id,
                staff=shift.staff,
                opened_at=shift.opened_at,
            ))
        return order
