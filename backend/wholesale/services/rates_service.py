# wholesale/services/rates_service.py
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError
from currency.models import CartItem


def _to_decimal(value, field):
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValidationError(f"Курс {field} не задан в CartItem")
    try:
        return Decimal(str(value).replace(" ", "").replace("\xa0", "").replace(",", "."))
    except (InvalidOperation, ValueError):
        raise ValidationError(f"Некорректный курс {field}: «{value}»")


def get_mid(currency):
    code = (currency.code or "").lower()
    if code == "uah":
        return Decimal("1")
    if code in {"usdnew", "usdold"}:
        code = "usd"

    item = CartItem.objects.filter(
        currency__code__iexact=code, exchanger_id=1).first()
    if item is None:
        raise ValidationError(f"Нет курса для валюты {currency.code}")

    buy = _to_decimal(item.buy, "покупки")
    sell = _to_decimal(item.sell, "продажи")
    if buy <= 0 or sell <= 0:
        raise ValidationError(f"Курс {currency.code} должен быть больше нуля")
    return ((buy + sell) / 2).quantize(Decimal("0.0001"))
