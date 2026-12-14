from django.db.models import Count, Sum

from bonuses.models import DealBonus


def monthly_bonus_rows(start, end):
    return (
        DealBonus.objects
        .filter(order__created_at__gte=start, order__created_at__lt=end)
        .values("manager_id", "manager__user__first_name", "manager__user__username")
        .annotate(
            deal_count=Count("id"),
            preliminary_amount=Sum("bonus_amount"),
            actual_amount=Sum("actual_bonus_amount"),
        )
    )