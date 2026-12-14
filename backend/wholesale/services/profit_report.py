from decimal import Decimal
from django.db.models import Count, Sum
from wholesale.models import ProfitEntry

OPERATING_STREAMS = ["spread_cash", "cross",
                     "manager_deal", "exchange", "fee", "expense"]
REVALUATION_STREAMS = ["revaluation", "revaluation_owner"]
ADJUSTMENT_STREAMS = ["adjustment"]
KNOWN = set(OPERATING_STREAMS + REVALUATION_STREAMS + ADJUSTMENT_STREAMS)


def profit_report(date_from, date_to):
    if date_from > date_to:
        raise ValueError("Дата начала позже даты окончания")

    rows = (ProfitEntry.objects
            .filter(date__gte=date_from, date__lte=date_to)
            .values("stream")
            .annotate(total=Sum("amount_uah"), cnt=Count("id")))
    by_stream = {r["stream"]: r for r in rows}

    def amount(s):
        return by_stream.get(s, {}).get("total") or Decimal("0")

    unknown = [s for s in by_stream if s not in KNOWN]
    if unknown:
        raise ValueError(f"Неизвестные потоки прибыли: {unknown}")

    operating = {s: amount(s) for s in OPERATING_STREAMS}
    revaluation = {s: amount(s) for s in REVALUATION_STREAMS}
    adjustments = {
        "total": sum((amount(s) for s in ADJUSTMENT_STREAMS), Decimal("0")),
        "count": sum(by_stream.get(s, {}).get("cnt", 0) for s in ADJUSTMENT_STREAMS),
    }
    op_total = sum(operating.values(), Decimal("0"))
    rev_total = sum(revaluation.values(), Decimal("0"))

    return {
        "operating": operating,
        "revaluation": revaluation,
        "adjustments": adjustments,
        "operating_total": op_total,
        "revaluation_total": rev_total,
        "total": op_total + rev_total,
    }
