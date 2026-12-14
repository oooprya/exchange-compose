from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from wholesale.models import FxLot, DailyPositionSnapshot, ProfitEntry
from wholesale.services.rates_service import get_mid


class Command(BaseCommand):
    help = "Calculate daily unrealized revaluation for company and owner positions"

    @transaction.atomic
    def handle(self, *args, **options):
        today = timezone.localdate()
        previous = today - timedelta(days=1)

        for holder, stream in (("company", "revaluation"), ("owner", "revaluation_owner")):
            unrealized_by_currency = {}
            for row in FxLot.objects.filter(holder=holder, qty_left__gt=0).values("currency_id", "currency__code"):
                currency_id = row["currency_id"]
                qty_left = FxLot.objects.filter(holder=holder, currency_id=currency_id, qty_left__gt=0).aggregate(total=Sum("qty_left"))["total"] or Decimal("0")
                cost = FxLot.objects.filter(holder=holder, currency_id=currency_id, qty_left__gt=0)
                cost_uah = sum((lot.qty_left * lot.unit_cost_uah for lot in cost), Decimal("0"))
                currency = cost.first().currency
                mid = get_mid(currency)
                unrealized = qty_left * mid - cost_uah
                unrealized_by_currency[currency_id] = (currency, unrealized)

                current, _ = DailyPositionSnapshot.objects.update_or_create(
                    date=today,
                    holder=holder,
                    currency=currency,
                    defaults={"unrealized_uah": unrealized.quantize(Decimal("0.01"))},
                )

                previous_value = DailyPositionSnapshot.objects.filter(
                    date=previous,
                    holder=holder,
                    currency=currency,
                ).aggregate(total=Sum("unrealized_uah"))["total"] or Decimal("0")
                diff = unrealized - previous_value
                if diff:
                    ProfitEntry.objects.create(
                        date=today,
                        stream=stream,
                        point=None,
                        currency=currency,
                        order=None,
                        amount=diff,
                        amount_uah=diff.quantize(Decimal("0.01")),
                    )

            self.stdout.write(self.style.SUCCESS(f"{holder}: {len(unrealized_by_currency)} positions"))
