from django.core.management.base import BaseCommand
from django.utils import timezone

from currency.models import Currency
from wholesale.models import DailyRateSnapshot
from wholesale.services.rates_service import get_mid


class Command(BaseCommand):
    help = "Snapshot mid rates at end of day"

    def handle(self, *args, **options):
        today = timezone.localdate()
        created = 0
        for currency in Currency.objects.exclude(code__iexact="uah"):
            try:
                market_rate = get_mid(currency)
            except Exception:
                continue
            _, was_created = DailyRateSnapshot.objects.update_or_create(
                date=today,
                currency=currency,
                defaults={"market_rate": market_rate},
            )
            created += int(was_created)
        self.stdout.write(self.style.SUCCESS(f"Snapshot: {created} new rates for {today}"))
