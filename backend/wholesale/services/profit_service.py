from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from wholesale.models import FxLot, LotConsumption, ProfitEntry, OwnerBalance
from wholesale.services.rates_service import get_mid


class ProfitService:
    @staticmethod
    def _qty(value):
        return Decimal(str(value or 0)).quantize(Decimal("0.01"))

    @staticmethod
    @transaction.atomic
    def consume_fifo(order, holder="company", currency=None, qty=None):
        currency = currency or order.currency
        remaining = ProfitService._qty(
            qty if qty is not None else order.amount_currency)
        if remaining <= 0:
            raise ValidationError("Сумма операции должна быть больше нуля")

        lots = list(
            FxLot.objects.select_for_update()
            .filter(currency=currency, holder=holder, qty_left__gt=0)
            .order_by("opened_at", "id")
        )
        cost_total = Decimal("0")
        for lot in lots:
            if remaining <= 0:
                break
            available = ProfitService._qty(lot.qty_left)
            used = min(available, remaining)
            cost = used * lot.unit_cost_uah
            cost_total += cost
            LotConsumption.objects.create(
                lot=lot, order=order, qty=used, cost_uah=cost)
            lot.qty_left = available - used
            lot.save(update_fields=["qty_left"])
            remaining -= used

        if remaining > 0:
            raise ValidationError(
                f"Недостаточно лотов {currency.code} у {holder}: не хватает {remaining}")
        return cost_total.quantize(Decimal("0.01"))

    @staticmethod
    @transaction.atomic
    def create_lot(order, holder="company", qty=None, unit_cost=None):
        qty = ProfitService._qty(
            qty if qty is not None else order.amount_currency)
        unit_cost = unit_cost if unit_cost is not None else get_mid(
            order.currency)
        if qty <= 0:
            raise ValidationError("Количество лота должно быть больше нуля")
        return FxLot.objects.create(
            currency=order.currency,
            holder=holder,
            source_order=order,
            opened_at=order.created_at,
            qty_initial=qty,
            qty_left=qty,
            unit_cost_uah=unit_cost,
            is_opening=False,
        )

    @staticmethod
    @transaction.atomic
    def transfer_lots(currency, qty, from_holder, to_holder, order):
        qty = ProfitService._qty(qty)
        remaining = qty
        for lot in FxLot.objects.select_for_update().filter(
            currency=currency, holder=from_holder, qty_left__gt=0
        ).order_by("opened_at", "id"):
            if remaining <= 0:
                break
            available = ProfitService._qty(lot.qty_left)
            moved = min(available, remaining)
            lot.qty_left = available - moved
            lot.save(update_fields=["qty_left"])
            FxLot.objects.create(
                currency=currency,
                holder=to_holder,
                source_order=order,
                opened_at=lot.opened_at,
                qty_initial=moved,
                qty_left=moved,
                unit_cost_uah=lot.unit_cost_uah,
                is_opening=False,
            )
            remaining -= moved
        if remaining > 0:
            raise ValidationError(
                f"Недостаточно лотов для переноса {currency.code}")

    @staticmethod
    def record_profit(order, stream, amount, currency=None):
        currency = currency or order.currency
        market_rate = order.market_rate or get_mid(currency)
        amount_uah = (Decimal(str(amount)) *
                      market_rate).quantize(Decimal("0.01"))
        return ProfitEntry.objects.create(
            date=order.created_at.date(),
            stream=stream,
            point=(
                order.shift.node.exchange_point
                if order.shift and order.shift.node.exchange_point_id
                else None
            ),
            currency=currency,
            order=order,
            amount=Decimal(str(amount)),
            amount_uah=amount_uah,
        )

    @staticmethod
    def post_buy(order):
        mid = get_mid(order.currency)
        ProfitService.create_lot(order, "company", order.amount_currency, mid)
        spread = mid * order.amount_currency - order.amount_base
        if spread:
            ProfitService.record_profit(order, "manager_deal" if getattr(order, "batch_id", None) or getattr(
                order, "manager_request_id", None) else "spread_cash", spread)

    @staticmethod
    def post_sell(order):
        cost = ProfitService.consume_fifo(order, "company")
        spread = order.amount_base - cost
        ProfitService.record_profit(order, "manager_deal" if getattr(order, "batch_id", None) or getattr(
            order, "manager_request_id", None) else "spread_cash", spread)

    @staticmethod
    def post_in(order):
        mid = get_mid(order.currency)
        ProfitService.create_lot(order, "company", order.amount_currency, mid)

    @staticmethod
    def post_out(order):
        cost = ProfitService.consume_fifo(order, "company")
        ProfitService.record_profit(order, "expense", -cost)

    @staticmethod
    def post_cross(order):
        given_currency = order.base_currency
        cost = ProfitService.consume_fifo(
            order, "company") if given_currency else Decimal("0")
        mid_received = get_mid(order.currency)
        ProfitService.create_lot(
            order, "company", order.amount_currency, mid_received)
        cross = mid_received * order.amount_currency - cost
        ProfitService.record_profit(order, "cross", cross)

    @staticmethod
    def post_exchange(order):
        if not order.base_currency:
            raise ValidationError("Для exchange не указана отдаваемая валюта")
        cost = ProfitService.consume_fifo(
            order, "company", order.base_currency)
        mid_received = get_mid(order.currency)
        ProfitService.create_lot(
            order, "company", order.amount_currency, mid_received)
        profit = mid_received * order.amount_currency - \
            cost + (order.amount_base or Decimal("0"))
        ProfitService.record_profit(order, "exchange", profit)

    @staticmethod
    def post_add(order):
        if order.source == "owner":
            ProfitService.transfer_lots(
                order.currency, order.amount_currency, "owner", "company", order)
            if (order.currency.code or "").lower() == "uah":
                owner_balance, _ = OwnerBalance.objects.get_or_create(
                    currency=order.currency,
                    defaults={"balance": Decimal("0")},
                )
                owner_balance.balance += order.amount_currency
                owner_balance.save(update_fields=["balance"])
        elif order.source != "collector":
            raise ValidationError(
                "Для add требуется source=owner или collector")

    @staticmethod
    def post_collect(order):
        if order.destination == "owner":
            ProfitService.transfer_lots(
                order.currency, order.amount_currency, "company", "owner", order)
            if (order.currency.code or "").lower() == "uah":
                owner_balance, _ = OwnerBalance.objects.get_or_create(
                    currency=order.currency,
                    defaults={"balance": Decimal("0")},
                )
                owner_balance.balance -= order.amount_currency
                owner_balance.save(update_fields=["balance"])
        elif order.destination != "car":
            raise ValidationError(
                "Для collect требуется destination=owner или car")

    @staticmethod
    def post_debt_in(order):
        return None

    @staticmethod
    def post_debt_out(order):
        return None

    @staticmethod
    @transaction.atomic
    def reverse(order):
        reversals = list(order.profit_entries.select_for_update())
        for entry in reversals:
            ProfitEntry.objects.create(
                date=entry.date,
                stream=entry.stream,
                point=entry.point,
                currency=entry.currency,
                order=order,
                reversal_of=entry,
                amount=-entry.amount,
                amount_uah=-entry.amount_uah,
            )

        for consumption in LotConsumption.objects.select_for_update().filter(order=order):
            consumption.lot.qty_left = ProfitService._qty(
                consumption.lot.qty_left) + consumption.qty
            consumption.lot.save(update_fields=["qty_left"])

        if order.order_type in {"buy", "in", "cross", "exchange"}:
            FxLot.objects.filter(source_order=order).update(qty_left=0)

        if order.order_type == "add" and order.source == "owner":
            ProfitService.transfer_lots(
                order.currency, order.amount_currency, "company", "owner", order)
        if order.order_type == "collect" and order.destination == "owner":
            ProfitService.transfer_lots(
                order.currency, order.amount_currency, "owner", "company", order)
