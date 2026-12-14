from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from bonuses.services.rules import get_bonus_rate


@transaction.atomic
def finalize(order, actual_profit):
    bonus = getattr(order, "deal_bonus", None)
    if not bonus:
        raise ValidationError("Сделка ещё не классифицирована")
    if order.is_reversed:
        raise ValidationError("Сторнированную сделку нельзя финализировать")
    try:
        profit = Decimal(str(actual_profit))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Укажите корректную фактическую прибыль")
    actual_margin = max(profit, Decimal("0")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    actual_bonus = (actual_margin * get_bonus_rate(bonus.deal_type)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    bonus.actual_profit = profit.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    bonus.actual_margin_amount = actual_margin
    bonus.actual_bonus_amount = actual_bonus
    bonus.is_finalized = True
    bonus.finalized_at = timezone.now()
    bonus.save(update_fields=[
        "actual_profit", "actual_margin_amount", "actual_bonus_amount",
        "is_finalized", "finalized_at", "updated_at",
    ])
    return bonus


@transaction.atomic
def reject(order, reviewer, comment=""):
    bonus = getattr(order, "deal_bonus", None)
    if not bonus:
        raise ValidationError("Сделка ещё не классифицирована")
    if bonus.status == "approved":
        raise ValidationError("Утверждённый бонус нельзя отправить на исправление")
    bonus.status = "rejected"
    bonus.review_comment = comment.strip()
    bonus.reviewed_by = reviewer
    bonus.reviewed_at = timezone.now()
    bonus.save(update_fields=[
        "status", "review_comment", "reviewed_by", "reviewed_at", "updated_at"
    ])
    return bonus