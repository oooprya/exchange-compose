from decimal import Decimal, InvalidOperation

from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Sum

from wholesale.models import FxLot, CashBalance
from wholesale.services.balance_service import BalanceService, CACHE_KEY_AVERAGE_INVENTORY_COSTS


class Command(BaseCommand):
    help = "Create opening FIFO lots from CashBalance cutover balances"

    def add_arguments(self, parser):
        parser.add_argument("--manual-cost", action="append", default=[])

    @transaction.atomic
    def handle(self, *args, **options):
        if FxLot.objects.filter(is_opening=True).exists():
            raise CommandError("Opening lots already exist")

        manual = {}
        for item in options["manual_cost"]:
            try:
                code, value = item.split("=", 1)
                manual[code.strip().lower()] = Decimal(value)
            except (ValueError, InvalidOperation):
                raise CommandError(f"Invalid --manual-cost value: {item}")

        cache.delete(CACHE_KEY_AVERAGE_INVENTORY_COSTS)
        costs = BalanceService.compute_average_inventory_costs()
        created = []

        for balance in CashBalance.objects.select_related("currency").select_for_update():
            code = (balance.currency.code or "").lower()
            if code == "uah" or "-" in code:
                continue
            if code in manual:
                cost = manual[code]
            else:
                cost = costs.get(code)
            if cost is None and balance.balance:
                raise CommandError(f"No inventory cost for {code}; use --manual-cost {code}=... ")

            if balance.balance:
                lot = FxLot.objects.create(
                    currency=balance.currency,
                    holder="company",
                    source_order=None,
                    qty_initial=balance.balance,
                    qty_left=balance.balance,
                    unit_cost_uah=Decimal(str(cost)),
                    is_opening=True,
                )
                created.append(lot)

        for lot in created:
            actual = CashBalance.objects.filter(
                currency=lot.currency,
            ).aggregate(total=Sum("balance"))["total"] or Decimal("0")
            remaining = FxLot.objects.filter(currency=lot.currency, holder="company").aggregate(total=Sum("qty_left"))["total"] or Decimal("0")
            if remaining != actual:
                raise CommandError(f"Lot/balance mismatch for {lot.currency.code}")

        self.stdout.write(self.style.SUCCESS(f"Cutover created {len(created)} opening lots"))
