from decimal import Decimal

from django.core.exceptions import ValidationError


COLD_RATE = Decimal("0.05")
HOT_RATE = Decimal("0.10")
PREVIEW_USD_RATE = Decimal("0.03")
PREVIEW_EUR_RATE = Decimal("0.05")


def get_bonus_rate(deal_type):
    if deal_type == "cold":
        return COLD_RATE
    if deal_type == "hot":
        return HOT_RATE
    raise ValidationError("Выберите холодную или горячую сделку")


def validate_classification(order, manager, deal_type):
    if order.is_reversed:
        raise ValidationError("Сторнированную сделку нельзя классифицировать")
    if order.order_type not in {"buy", "sell"}:
        raise ValidationError("Бонус доступен только для сделок купли-продажи")
    get_bonus_rate(deal_type)
    if not manager or not manager.is_active:
        raise ValidationError("Выберите активного менеджера")
    bonus = getattr(order, "deal_bonus", None)
    if bonus and bonus.status == "approved":
        raise ValidationError("Утверждённый бонус нельзя изменить")