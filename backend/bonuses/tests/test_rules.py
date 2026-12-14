from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from bonuses.services.rules import get_bonus_rate


class BonusRulesTests(SimpleTestCase):
    def test_bonus_rates(self):
        self.assertEqual(str(get_bonus_rate("cold")), "0.05")
        self.assertEqual(str(get_bonus_rate("hot")), "0.10")

    def test_invalid_type_is_rejected(self):
        with self.assertRaises(ValidationError):
            get_bonus_rate("unknown")