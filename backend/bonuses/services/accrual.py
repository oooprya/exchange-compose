from django.db import transaction

from bonuses.models import DealBonus
from bonuses.services.calculator import calculate_bonus, calculate_margin
from bonuses.services.rules import validate_classification


@transaction.atomic
def classify(order, manager, deal_type):
    validate_classification(order, manager, deal_type)
    margin = calculate_margin(order)
    bonus_amount = calculate_bonus(margin, deal_type)
    bonus = getattr(order, "deal_bonus", None)
    if bonus:
        bonus.manager = manager
        bonus.deal_type = deal_type
        bonus.status = "pending"
        bonus.margin_amount = margin
        bonus.bonus_amount = bonus_amount
        bonus.review_comment = ""
        bonus.reviewed_by = None
        bonus.reviewed_at = None
        bonus.save()
        return bonus
    return DealBonus.objects.create(
        order=order, manager=manager, deal_type=deal_type, status="pending",
        margin_amount=margin, bonus_amount=bonus_amount,
    )