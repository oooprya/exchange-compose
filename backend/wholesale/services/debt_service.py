from decimal import Decimal

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from wholesale.models import CashBalance, CashDebt, CashDebtPayment, CashMovement
from wholesale.services.balance_service import (
    CACHE_KEY_DASHBOARD_BALANCES,
    broadcast_balance,
    get_node_balances,
)


class DebtService:
    @staticmethod
    def _apply_cash_movement(shift, currency, amount, movement_type, comment):
        node = shift.node
        balance, _ = CashBalance.objects.select_for_update().get_or_create(
            node=node,
            currency=currency,
            defaults={"balance": Decimal("0")},
        )
        if movement_type == "debt_out":
            # if balance.balance < amount:
            #     raise ValidationError("Недостаточно средств в кассе")
            balance.balance -= amount
        else:
            balance.balance += amount
        balance.save(update_fields=["balance"])

        CashMovement.objects.create(
            node=node,
            currency=currency,
            movement_type=movement_type,
            amount=amount,
            comment=comment,
        )
        cache.delete(CACHE_KEY_DASHBOARD_BALANCES)

    @staticmethod
    def _broadcast_shift_balance(shift):
        broadcast_balance(
            get_node_balances(
                node_id=shift.node_id,
                staff=shift.staff,
                opened_at=shift.opened_at,
            )
        )

    @staticmethod
    @transaction.atomic
    def create_debt(shift, user, customer_name, direction, amount, currency, comment=""):
        if not customer_name or not customer_name.strip():
            raise ValidationError("Укажите имя клиента")
        if direction not in dict(CashDebt.DIRECTION_CHOICES):
            raise ValidationError("Неизвестное направление долга")
        if amount <= 0:
            raise ValidationError("Сумма должна быть больше нуля")

        debt = CashDebt.objects.create(
            customer_name=customer_name.strip(),
            direction=direction,
            amount=amount,
            currency=currency,
            comment=comment,
            shift=shift,
            node=shift.node,
            created_by=user,
        )
        movement_type = "debt_out" if direction == "owed_to_us" else "debt_in"
        DebtService._apply_cash_movement(
            shift,
            currency,
            amount,
            movement_type,
            f"Долг #{debt.pk}: {debt.customer_name}. {comment}".strip(),
        )
        DebtService._broadcast_shift_balance(shift)
        return debt

    @staticmethod
    @transaction.atomic
    def make_payment(debt, shift, user, amount, comment=""):
        debt = CashDebt.objects.select_for_update().get(pk=debt.pk)
        paid_amount = debt.payments.aggregate(total=Sum("amount"))["total"] or Decimal("0")
        remaining = debt.amount - paid_amount
        if amount <= 0:
            raise ValidationError("Сумма погашения должна быть больше нуля")
        if amount > remaining:
            raise ValidationError("Сумма погашения превышает остаток долга")

        payment = CashDebtPayment.objects.create(
            debt=debt,
            amount=amount,
            shift=shift,
            node=shift.node,
            paid_by=user,
            comment=comment,
        )
        movement_type = "debt_in" if debt.direction == "owed_to_us" else "debt_out"
        DebtService._apply_cash_movement(
            shift,
            debt.currency,
            amount,
            movement_type,
            f"Погашение долга #{debt.pk}. {comment}".strip(),
        )
        DebtService._broadcast_shift_balance(shift)
        return payment