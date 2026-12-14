from datetime import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from bonuses.models import BonusMonthClose
from bonuses.selectors import monthly_bonus_rows
from wholesale.models import StaffProfile


@transaction.atomic
def approve(order, reviewer):
    bonus = getattr(order, "deal_bonus", None)
    if not bonus:
        raise ValidationError("Сделка ещё не классифицирована")
    if bonus.status == "approved":
        raise ValidationError("Бонус уже утвержден")
    if order.is_reversed:
        raise ValidationError("Сторнированную сделку нельзя утвердить")
    bonus.status = "approved"
    bonus.reviewed_by = reviewer
    bonus.reviewed_at = timezone.now()
    bonus.save(update_fields=["status", "reviewed_by", "reviewed_at", "updated_at"])
    return bonus


@transaction.atomic
def close_month(year, month, reviewer):
    if month < 1 or month > 12:
        raise ValidationError("Некорректный номер месяца")
    if not reviewer or not reviewer.is_active:
        raise ValidationError("Выберите активного руководителя")
    start = timezone.make_aware(datetime(year, month, 1))
    end = timezone.make_aware(
        datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)
    )
    closes = []
    for row in monthly_bonus_rows(start, end):
        preliminary = row["preliminary_amount"] or Decimal("0")
        actual = row["actual_amount"] or Decimal("0")
        manager = StaffProfile.objects.get(pk=row["manager_id"])
        close, _ = BonusMonthClose.objects.update_or_create(
            manager=manager, year=year, month=month,
            defaults={
                "deal_count": row["deal_count"],
                "preliminary_amount": preliminary,
                "actual_amount": actual,
                "final_amount": actual if actual else preliminary,
                "closed_by": reviewer,
            },
        )
        closes.append(close)
    return closes