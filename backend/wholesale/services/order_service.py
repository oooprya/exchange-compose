from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from wholesale.models import WholesaleOrder
from wholesale.services.balance_service import BalanceService, broadcast_balance, get_node_balances
from wholesale.services.rates_service import get_mid


class OrderService:

    @staticmethod
    @transaction.atomic
    def reverse_order(order):
        """
        Сторно ордера: откат баланса через CashMovement.
        """
        if order.is_reversed:
            raise ValueError("Операция уже сторнирована")

        if order.created_at < timezone.now() - timedelta(hours=8):
            raise ValueError("Прошло более 8 часов, сторно невозможно")

        # Откатываем баланс
        BalanceService.reverse_order(order)

        # Помечаем ордер
        order.is_reversed = True
        order.save(update_fields=["is_reversed"])

        # WebSocket уведомление
        broadcast_balance(
            get_node_balances(
                node_id=order.shift.node_id,
                staff=order.shift.staff,
                opened_at=order.shift.opened_at
            )
        )

        return order

    @staticmethod
    @transaction.atomic
    def create_order(
        shift,
        currency,
        order_type,
        amount_currency,
        rate=None,
        amount_base=None,
        comment="",
        base_currency=None,
        destination=None,
        source=None,
        customer_name="",
    ):

        try:
            amount_currency = Decimal(
                str(amount_currency).replace(" ", "").replace(",", "."))
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError("Некорректная сумма")

        if rate is not None:
            try:
                rate = Decimal(str(rate).replace(" ", "").replace(",", "."))
            except (InvalidOperation, TypeError, ValueError):
                raise ValidationError("Некорректный курс")

        if amount_base is not None:
            try:
                amount_base = Decimal(
                    str(amount_base).replace(" ", "").replace(",", "."))
            except (InvalidOperation, TypeError, ValueError):
                raise ValidationError("Некорректная сумма эквивалента")

        if amount_currency <= 0:
            raise ValidationError("Сумма должна быть больше нуля")

        if order_type in {"buy", "sell"} and not rate:
            raise ValueError("Курс обязателен")

        if amount_base is None:
            amount_base = (
                (amount_currency * rate).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if rate else amount_currency
            )

        order = WholesaleOrder.objects.create(
            shift=shift,
            currency=currency,
            order_type=order_type,
            amount_currency=amount_currency,
            rate=rate,
            amount_base=amount_base,
            comment=comment,
            base_currency=base_currency,
            destination=destination,
            source=source,
            customer_name=customer_name,
            market_rate=get_mid(currency),
        )
        # Пополняем поле profit для дальнейшей агрегации
        # Условная формула: for 'sell' profit = amount_base, for 'buy' profit = -amount_base, others 0
        if order_type == 'sell':
            order.profit = amount_base
        elif order_type == 'buy':
            order.profit = -amount_base
        else:
            order.profit = Decimal('0')
        order.save(update_fields=['profit'])
        # обновляем баланс с информацией о версии базовой валюты
        BalanceService.apply_order(order, base_currency=base_currency)

        # # 🔴 обновляем dashboard
        broadcast_balance(
            get_node_balances(
                node_id=order.shift.node_id,
                staff=order.shift.staff,
                opened_at=order.shift.opened_at
            )
        )

        return order

    @staticmethod
    @transaction.atomic
    def create_collection_order(shift, items, comment, order_type="collect", destination=None, source=None):
        """Создайте отдельную запись в журнале для каждой выбранной валюты"""
        if not items:
            raise ValidationError("Не выбрана ни одна валюта")

        orders = []
        for item in items:
            try:
                amount = Decimal(str(item["amount"]).replace(
                    " ", "").replace(",", "."))
            except (InvalidOperation, TypeError, ValueError):
                raise ValidationError("Некорректная сумма")
            if amount <= 0:
                raise ValidationError("Сумма должна быть больше нуля")

            order = WholesaleOrder.objects.create(
                shift=shift,
                currency=item["currency"],
                order_type=order_type,
                amount_currency=amount,
                amount_base=amount,
                comment=comment,
                profit=Decimal("0"),
                destination=destination,
                source=source,
                market_rate=get_mid(item["currency"]),
            )
            BalanceService.apply_order(order)
            orders.append(order)

        broadcast_balance(
            get_node_balances(
                node_id=shift.node_id,
                staff=shift.staff,
                opened_at=shift.opened_at,
            )
        )
        return orders

    # order_service.py, class OrderService

    @staticmethod
    @transaction.atomic
    def create_exchange_order(shift, currency, base_currency, amount, rate, comment=""):
        """
        currency      — что отдаём из кассы (наш белый 'usd' или наш синий 'usdnew')
        base_currency — что получаем в кассу
        rate          — комиссия за единицу, всегда положительная (0.20 или 0.12)
        """
        if amount <= 0:
            raise ValidationError("Сумма должна быть больше нуля")
        if rate <= 0:
            raise ValidationError("Курс должен быть больше нуля")
        if currency.pk == base_currency.pk:
            raise ValidationError("Валюты должны различаться")

        commission = (amount * rate).quantize(Decimal("0.01"),
                                              rounding=ROUND_HALF_UP)
        sign = BalanceService.exchange_fee_sign(currency)

        order = WholesaleOrder.objects.create(
            shift=shift,
            currency=currency,
            base_currency=base_currency,
            order_type="exchange",
            amount_currency=amount,
            amount_base=amount,
            rate=rate,
            profit=sign * commission,
            comment=comment,
        )
        BalanceService.apply_order(order)

        broadcast_balance(get_node_balances(
            node_id=shift.node_id,
            staff=shift.staff,
            opened_at=shift.opened_at,
        ))
        return order
