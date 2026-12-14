from bonuses.services.accrual import classify
from bonuses.services.adjustments import finalize, reject
from bonuses.services.calculator import calculate_margin
from bonuses.services.payouts import approve, close_month


class DealBonusService:
    calculate_margin = staticmethod(calculate_margin)
    classify = staticmethod(classify)
    finalize = staticmethod(finalize)
    reject = staticmethod(reject)
    approve = staticmethod(approve)
    close_month = staticmethod(close_month)


__all__ = ["DealBonusService"]