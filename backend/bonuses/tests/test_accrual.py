from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase

from bonuses.services import DealBonusService
from currency.models import CartItem, Currency, Exchanger
from wholesale.models import StaffProfile, WholesaleOrder


class BonusAccrualTests(TestCase):
    def setUp(self):
        self.currency = Currency.objects.create(name="US Dollar", code="usd")
        self.exchanger = Exchanger.objects.create(address="Bonus accrual test")
        CartItem.objects.create(
            exchanger=self.exchanger, currency=self.currency, buy="40", sell="42"
        )
        self.manager = StaffProfile.objects.create(
            user=User.objects.create_user(username="bonus-manager"), role="manager"
        )
        self.reviewer = StaffProfile.objects.create(
            user=User.objects.create_user(username="bonus-reviewer"), role="senior"
        )

    def make_order(self):
        return WholesaleOrder.objects.create(
            currency=self.currency, order_type="buy", amount_currency=Decimal("100"),
            rate=Decimal("41"), amount_base=Decimal("4100"), profit=Decimal("0"),
        )

    def test_classification_creates_pending_bonus_and_requires_review(self):
        order = self.make_order()
        bonus = DealBonusService.classify(order, self.manager, "cold")
        self.assertEqual(bonus.margin_amount, Decimal("3.00"))
        self.assertEqual(bonus.bonus_amount, Decimal("0.15"))
        self.assertEqual(bonus.status, "pending")
        self.assertEqual(DealBonusService.approve(order, self.reviewer).status, "approved")
        with self.assertRaises(ValidationError):
            DealBonusService.classify(order, self.manager, "hot")

    def test_finalize_uses_actual_profit(self):
        order = self.make_order()
        DealBonusService.classify(order, self.manager, "hot")
        bonus = DealBonusService.finalize(order, Decimal("500"))
        self.assertEqual(bonus.actual_margin_amount, Decimal("500.00"))
        self.assertEqual(bonus.actual_bonus_amount, Decimal("50.00"))
        self.assertTrue(bonus.is_finalized)