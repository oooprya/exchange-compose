# wholesale/services/owner_operation_service.py
#
# Проведение операций с личными счетами собственника.
# Сейчас поддерживаются:
#   expense          — расход компании с личного счёта (СТО, шиномонтаж, реклама, ...)
#   deal_adjustment  — корректировка сделки (например, откат банкиру) с личного счёта
#
# Расход в валюте счёта списывается по FIFO из лотов этого счёта.
# В P&L пишется себестоимость списанного в гривне (как и для остальных расходов).

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from wholesale.models import FxLot, LotConsumption, OwnerOperation, ProfitEntry


QTY_Q = Decimal("0.01")
UAH_Q = Decimal("0.01")


class OwnerOperationService:

    @staticmethod
    @transaction.atomic
    def post(op_id, actor):
        op = (OwnerOperation.objects.select_for_update()
              .select_related("account__currency", "account__company", "related_order")
              .get(pk=op_id))

        if op.status != "draft":
            raise ValidationError("Заявка уже обработана")
        if op.amount is None or op.amount <= 0:
            raise ValidationError("Сумма должна быть больше нуля")

        account = op.account
        currency = account.currency
        now = timezone.now()

        if op.kind == "expense":
            stream = "opex"
            order = None
        elif op.kind == "deal_adjustment":
            if not op.related_order_id:
                raise ValidationError("Не указана сделка для корректировки")
            stream = "spread_cash"
            order = op.related_order
        else:
            raise ValidationError(f"Неизвестный вид операции: {op.kind}")

        # 1. Списываем валюту счёта по FIFO из лотов именно этого счёта
        cost_uah = OwnerOperationService._consume_owner_fifo(
            op=op, account=account, currency=currency, qty=op.amount)

        # 2. Пишем результат в журнал прибыли (расход — отрицательный)
        posted_date = timezone.localdate(now)
        ProfitEntry.objects.create(
            date=posted_date,
            stream=stream,
            point=None,
            currency=currency,
            order=order,
            owner_operation=op,
            amount=-op.amount,
            amount_uah=-cost_uah,
        )

        # 3. Помечаем заявку проведённой
        op.status = "posted"
        op.posted_by = actor
        op.posted_at = now
        op.posted_date = posted_date
        op.save(update_fields=["status", "posted_by",
                "posted_at", "posted_date"])
        return op

    @staticmethod
    def cancel(op):
        if op.status != "draft":
            raise ValidationError("Отменить можно только черновик")
        op.status = "cancelled"
        op.save(update_fields=["status"])
        return op

    @staticmethod
    def _consume_owner_fifo(op, account, currency, qty):
        """FIFO-списание из лотов конкретного счёта собственника.
        Возвращает себестоимость списанного в гривне.
        Если лотов не хватает, бросает ValidationError: транзакция откатывается целиком."""
        remaining = Decimal(qty).quantize(QTY_Q)
        cost_total = Decimal("0")

        lots = (FxLot.objects.select_for_update()
                .filter(holder="owner", owner_account=account,
                        currency=currency, qty_left__gt=0)
                .order_by("opened_at", "id"))

        for lot in lots:
            if remaining <= 0:
                break
            available = Decimal(lot.qty_left).quantize(QTY_Q)
            take = min(available, remaining)
            if take <= 0:
                continue

            part_cost = (take * Decimal(lot.unit_cost_uah)).quantize(
                UAH_Q, rounding=ROUND_HALF_UP)
            LotConsumption.objects.create(
                lot=lot,
                order=None,
                owner_operation=op,
                qty=take,
                cost_uah=part_cost,
            )
            lot.qty_left = available - take
            lot.save(update_fields=["qty_left"])

            cost_total += part_cost
            remaining -= take

        if remaining > 0:
            raise ValidationError(
                f"Недостаточно {currency.code.upper()} на счёте «{account}»: "
                f"не хватает {remaining}")

        return cost_total.quantize(UAH_Q, rounding=ROUND_HALF_UP)
