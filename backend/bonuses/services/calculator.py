from decimal import Decimal, ROUND_HALF_UP

from bonuses.services.rules import PREVIEW_EUR_RATE, PREVIEW_USD_RATE, get_bonus_rate


def calculate_margin(order):
    if order.order_type not in {"buy", "sell"}:
        return Decimal("0")
    preview_rate = {
        "usd": PREVIEW_USD_RATE,
        "eur": PREVIEW_EUR_RATE,
    }.get((order.currency.code or "").lower())
    if preview_rate is None:
        return Decimal("0")
    amount = Decimal(order.amount_currency or 0)
    return (amount * preview_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_bonus(margin, deal_type):
    return (margin * get_bonus_rate(deal_type)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )