from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from wholesale.models import OperationBatch, WholesaleOrder
from wholesale.services.balance_service import BalanceService, broadcast_balance, get_node_balances
from bonuses.services import DealBonusService


class OperationBatchService:
    @staticmethod
    @transaction.atomic
    def create_draft(shift, manager, positions, source_text="", chat_id="", message_id=""):
        if not positions:
            raise ValidationError("Не выбрана ни одна операция")

        batch = OperationBatch.objects.create(
            source_text=source_text,
            telegram_chat_id=str(chat_id),
            telegram_message_id=str(message_id),
            created_by=manager,
            status="draft",
        )

        for position in positions:
            amount = Decimal(str(position["amount_currency"]))
            rate = Decimal(str(position["rate"]))
            amount_base = (amount * rate).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            profit = (
                amount_base if position["order_type"] == "sell"
                else -amount_base if position["order_type"] == "buy"
                else Decimal("0")
            )
            order = WholesaleOrder.objects.create(
                shift=shift,
                currency=position["currency"],
                base_currency=position.get("base_currency"),
                order_type=position["order_type"],
                amount_currency=amount,
                rate=rate,
                amount_base=amount_base,
                profit=profit,
                comment=position.get("comment", ""),
                batch=batch,
                status="draft",
            )

            deal_type = position.get("bonus_type", "cold")
            if deal_type not in {"cold", "hot"}:
                raise ValidationError("Бонус должен быть 5% или 10%")
            DealBonusService.classify(order, manager, deal_type)

        return batch

    @staticmethod
    @transaction.atomic
    def confirm(batch, senior):
        if batch.status != "draft":
            raise ValidationError("Заказ уже обработан")

        shift = None
        for order in batch.positions.select_related("shift", "currency"):
            if order.status != "draft":
                continue
            if shift is None:
                shift = order.shift

            order.status = "active"
            order.save(update_fields=["status"])
            if order.order_type in {"buy", "sell"}:
                BalanceService.apply_order(order, base_currency=order.base_currency)

        batch.status = "active"
        batch.confirmed_by = senior
        batch.confirmed_at = timezone.now()
        batch.save(update_fields=["status", "confirmed_by", "confirmed_at"])

        if shift:
            broadcast_balance(
                get_node_balances(
                    node_id=shift.node_id,
                    staff=shift.staff,
                    opened_at=shift.opened_at,
                )
            )

        return batch
