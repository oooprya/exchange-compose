from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from bonuses.services.calculator import calculate_bonus, calculate_margin


class BonusCalculatorTests(SimpleTestCase):
    def test_preview_margin_uses_currency_rate(self):
        order = SimpleNamespace(
            order_type="buy", currency=SimpleNamespace(code="usd"),
            amount_currency=Decimal("100"),
        )
        self.assertEqual(calculate_margin(order), Decimal("3.00"))

    def test_euro_preview_margin_uses_fixed_rate(self):
        order = SimpleNamespace(
            order_type="sell", currency=SimpleNamespace(code="eur"),
            amount_currency=Decimal("200"),
        )
        self.assertEqual(calculate_margin(order), Decimal("10.00"))

    def test_bonus_amount_uses_deal_type_rate(self):
        self.assertEqual(calculate_bonus(Decimal("10.00"), "hot"), Decimal("1.00"))