from decimal import Decimal, ROUND_HALF_UP
from datetime import date, datetime, time, timedelta
from currency.models import Currency, CartItem
from django.utils import timezone
from django.utils.timezone import localtime
from asgiref.sync import async_to_sync
from django.db.models import Sum, Q, Count
from channels.layers import get_channel_layer
from django.core.exceptions import ValidationError
from django.core.cache import cache
from wholesale.models import CashBalance, CashMovement, Shift
from django.db.models.functions import TruncMinute
from wholesale.models import WholesaleOrder
import logging

logger = logging.getLogger("wholesale")

CACHE_KEY_DASHBOARD_BALANCES = "wholesale_dashboard_balances"
CACHE_TIMEOUT_DASHBOARD_BALANCES = 10  # seconds
CACHE_KEY_AVERAGE_INVENTORY_COSTS = "wholesale_average_inventory_costs"
CACHE_TIMEOUT_AVERAGE_INVENTORY_COSTS = 60  # seconds

# Коды валюты «наш синий». При обмене с этой валютой клиент платит комиссию нам.
BLUE_USD_CODES = {"usdnew"}


def get_node_balances(node_id, staff=None, opened_at=None):

    balances = (
        CashBalance.objects
        .filter(node_id=node_id)
        .select_related("currency")
    )

    result = {}
    usd_total = Decimal("0")
    opened_at_str = None
    cashier = None
    phone = None

    if staff:
        user = staff.user
        cashier = user.get_full_name() or user.username
        phone = staff.telephone

        if opened_at:
            opened_at_str = localtime(opened_at).strftime("%H:%M")

    for b in balances:
        result[b.currency.code] = float(b.balance)
        if b.currency.code and b.currency.code.lower().startswith("usd"):
            usd_total += b.balance

    # Попробуем посчитать UAH-эквивалент всех балансов (нужен для диаграммы)
    try:
        rates_qs = CartItem.objects.filter(
            exchanger_id=1).values('currency__code', 'sell')
        from decimal import InvalidOperation
        rates = {}
        for it in rates_qs:
            code = (it.get('currency__code') or '').lower()
            try:
                rates[code] = Decimal(it.get('sell') or 0)
            except (InvalidOperation, TypeError):
                rates[code] = Decimal('0')

        rates['uah'] = Decimal('1.0')
        rates['usdold'] = rates.get('usd', Decimal('0.0'))

        total_uah = Decimal('0')
        usd_uah = Decimal('0')
        for b in balances:
            code = (b.currency.code or '').lower()
            rate = rates.get(code, rates.get('usd', Decimal('0')))
            amount = Decimal(b.balance or 0)
            total_uah += amount * rates.get(code, Decimal('0'))
            # if this is a USD-like currency, add to usd_uah using its specific rate
            if code.startswith('usd'):
                usd_uah += amount * rate
    except Exception:
        total_uah = Decimal('0')
        usd_uah = Decimal('0')

    # ✅ Добавляем данные по сделкам и прибыли для данного узла
    today = timezone.localdate()
    node_stats = compute_node_stats(node_id, today)

    return {
        "node_id": node_id,
        "cashier": cashier,
        "phone": phone,
        "opened_at": opened_at_str,
        "balances": result,
        "usd_total": float(usd_total),
        "total_uah": float(total_uah),
        "usd_uah": float(usd_uah),
        "deals_count": node_stats.get('deals_count', 0),
        "profit": node_stats.get('profit', 0),
    }


def compute_node_stats(node_id, selected_date=None):
    """
    Вычисляет статистику (сделки, прибыль) для конкретного узла на указанную дату.
    ⚠️ Исключает операции типа 'out' из подсчёта прибыли.
    """
    if selected_date is None:
        selected_date = timezone.localdate()

    # Считаем только операции buy/sell — коллекции не учитываем в сделках/прибыли
    orders_qs = (
        WholesaleOrder.objects
        .filter(
            shift__node_id=node_id,
            created_at__date=selected_date,
            order_type__in=['buy', 'sell']
        )
    )

    aggs = orders_qs.aggregate(
        deals_count=Count('id'),
        profit_sum=Sum('profit')
    )

    deals_count = aggs.get('deals_count') or 0
    profit_sum = aggs.get('profit_sum') or Decimal('0')

    # Попытка рассчитать прибыль через снимки (как в build_unfold_table)
    try:
        shift = Shift.objects.filter(
            node_id=node_id,
            opened_at__date=selected_date
        ).first()

        if shift and shift.morning_balances:
            # Получаем курсы
            rates_qs = CartItem.objects.filter(
                exchanger_id=1).values('currency__code', 'sell')
            rates = {}
            from decimal import InvalidOperation
            for it in rates_qs:
                code = (it.get('currency__code') or '').lower()
                try:
                    rates[code] = Decimal(it.get('sell') or 0)
                except (InvalidOperation, TypeError):
                    rates[code] = Decimal('0')

            rates['uah'] = Decimal('1.0')
            rates['usdold'] = rates.get('usd', Decimal('0.0'))

            # Утренний баланс в UAH эквиваленте
            morning_total = Decimal('0')
            for code, info in (shift.morning_balances or {}).items():
                try:
                    amount = Decimal(str(info.get('amount') or 0))
                except Exception:
                    amount = Decimal('0')
                morning_total += amount * rates.get(code.lower(), Decimal('0'))

            # Текущий баланс в UAH эквиваленте
            bal_qs = CashBalance.objects.filter(
                node_id=node_id).select_related('currency')
            evening_total = Decimal('0')
            for b in bal_qs:
                code = (b.currency.code or '').lower()
                evening_total += Decimal(b.balance or 0) * \
                    rates.get(code, Decimal('0'))

            profit_sum = evening_total - morning_total

            # Вычитаем эффект коллекций (add/collect), чтобы
            # подкрепление/инкассация не влияли на прибыль
            collection_movements = CashMovement.objects.filter(
                node_id=node_id,
                created_at__date=selected_date,
                movement_type__in=["add", "collect"]
            ).select_related('currency')

            collection_effect = Decimal('0')
            for cm in collection_movements:
                code = (cm.currency.code or '').lower()
                rate = rates.get(code, Decimal('0'))
                # add increases balance -> positive effect
                # collect decreases balance -> negative effect
                sign = Decimal(
                    '1') if cm.movement_type == 'add' else Decimal('-1')
                collection_effect += Decimal(cm.amount or 0) * rate * sign

            profit_sum -= collection_effect
    except Exception:
        # Fallback на сумму из ордеров
        pass

    return {
        'deals_count': int(deals_count),
        'profit': float(profit_sum),
    }


def broadcast_node(node_id):

    channel_layer = get_channel_layer()

    async_to_sync(channel_layer.group_send)(
        f"dashboard_node_{node_id}",
        {
            "type": "balance_update",
            "data": get_node_balances(node_id)
        }
    )


def broadcast_balance(data):

    channel_layer = get_channel_layer()

    # Add dashboard-wide values to node-level payloads when possible.
    if not data.get("global_totals"):
        data["global_totals"] = BalanceService.compute_global_totals()
    data["average_inventory_costs"] = (
        BalanceService.compute_average_inventory_costs()
    )

    async_to_sync(channel_layer.group_send)(
        "dashboard_global",
        {
            "type": "balance_update",
            "data": data
        }
    )


class BalanceService:

    @staticmethod
    def compute_average_inventory_costs():
        """Return weighted average UAH cost per currency unit still in stock."""
        cached = cache.get(CACHE_KEY_AVERAGE_INVENTORY_COSTS)
        if cached is not None:
            return cached

        inventory = {}

        def get_state(code):
            return inventory.setdefault(
                code,
                {
                    "amount": Decimal("0"),
                    "cost": Decimal("0"),
                    "known": True,
                },
            )

        def add_stock(code, amount, cost=None, basis_known=True):
            amount = amount or Decimal("0")
            if not code or amount <= 0:
                return

            state = get_state(code)
            if not basis_known:
                state["known"] = False
                state["amount"] += amount
                return

            if cost is None:
                if state["amount"] > 0 and state["known"]:
                    cost = amount * state["cost"] / state["amount"]
                else:
                    state["known"] = False
                    cost = Decimal("0")
            elif not state["known"]:
                state["known"] = False

            state["amount"] += amount
            state["cost"] += cost

        def remove_stock(code, amount):
            amount = amount or Decimal("0")
            if not code or amount <= 0:
                return Decimal("0"), False

            state = get_state(code)
            old_amount = state["amount"]
            if old_amount <= 0:
                return Decimal("0"), False

            if amount >= old_amount:
                removed_cost = state["cost"] if state["known"] else Decimal(
                    "0")
                fully_costed = state["known"] and amount == old_amount
                state.update(
                    amount=Decimal("0"),
                    cost=Decimal("0"),
                    known=True,
                )
                return removed_cost, fully_costed

            if not state["known"]:
                state["amount"] -= amount
                return Decimal("0"), False

            removed_cost = amount * state["cost"] / old_amount
            state["amount"] -= amount
            state["cost"] -= removed_cost
            return removed_cost, True

        def currency_code(currency):
            if not currency:
                return ""
            return (currency.code or "").strip().lower()

        orders = (
            WholesaleOrder.objects
            .filter(is_reversed=False)
            .select_related("currency", "base_currency")
            .only(
                "order_type",
                "amount_currency",
                "amount_base",
                "comment",
                "created_at",
                "currency__code",
                "base_currency__code",
            )
            .order_by("created_at", "id")
        )

        for order in orders.iterator(chunk_size=2000):
            if (order.comment or "").startswith("Сторно #"):
                continue

            order_type = (order.order_type or "").lower()
            code = currency_code(order.currency)
            amount = order.amount_currency or Decimal("0")
            amount_base = order.amount_base or Decimal("0")

            if not code:
                continue

            if "-" in code:
                parts = [part.strip().lower() for part in code.split("-")]
                if len(parts) != 2 or not all(parts):
                    continue

                pair_base = next(
                    (part for part in parts if part == "usd"),
                    parts[0],
                )
                pair_quote = parts[1] if parts[0] == pair_base else parts[0]
                declared_base = currency_code(order.base_currency)
                if declared_base in parts:
                    base_code = declared_base
                    quote_code = parts[1] if parts[0] == base_code else parts[0]
                elif pair_base == "usd":
                    base_code = (
                        declared_base
                        if declared_base.startswith("usd")
                        else pair_base
                    )
                    quote_code = pair_quote
                else:
                    continue

                if order_type == "buy":
                    transferred_cost, cost_known = remove_stock(
                        base_code, amount_base
                    )
                    add_stock(
                        quote_code,
                        amount,
                        transferred_cost if cost_known else None,
                        basis_known=cost_known,
                    )
                elif order_type == "sell":
                    transferred_cost, cost_known = remove_stock(
                        quote_code, amount
                    )
                    add_stock(
                        base_code,
                        amount_base,
                        transferred_cost if cost_known else None,
                        basis_known=cost_known,
                    )
                continue

            base_code = currency_code(order.base_currency)
            if base_code and base_code != "uah":
                continue

            if order_type == "buy":
                add_stock(code, amount, amount_base if amount_base > 0 else None)
            elif order_type == "sell":
                remove_stock(code, amount)
            elif order_type in {"add", "in", "collect", "out"}:
                if order_type in {"add", "in"}:
                    add_stock(code, amount)
                else:
                    remove_stock(code, amount)

        result = {
            code: float(state["cost"] / state["amount"])
            for code, state in inventory.items()
            if state["amount"] > 0 and state["known"]
        }
        cache.set(
            CACHE_KEY_AVERAGE_INVENTORY_COSTS,
            result,
            CACHE_TIMEOUT_AVERAGE_INVENTORY_COSTS,
        )
        return result

    @staticmethod
    def compute_global_totals(selected_date=None):
        """Return aggregated totals: uah, usd, profit as floats.

        If selected_date is provided, profit is summed for that date.
        """

        today = timezone.localdate()

        # UAH total
        uah_total = (
            CashBalance.objects
            .filter(currency__code__iexact="uah")
            .aggregate(total=Sum('balance'))
        ).get('total') or 0

        # USD total (any code starting with usd)
        usd_total = (
            CashBalance.objects
            .filter(currency__code__istartswith="usd")
            .aggregate(total=Sum('balance'))
        ).get('total') or 0

        # Profit, counts and sums for orders on selected_date
        if selected_date is None:
            selected_date = today

        # consider only buy/sell orders for global profit/deals counters
        day_start = timezone.make_aware(
            datetime.combine(selected_date, time.min)
        )
        day_end = timezone.make_aware(
            datetime.combine(selected_date + timedelta(days=1), time.min)
        )

        orders_qs = WholesaleOrder.objects.filter(
            created_at__gte=day_start,
            created_at__lt=day_end,
            order_type__in=['buy', 'sell']
        )

        aggs = orders_qs.aggregate(
            profit_total=Sum('profit'),
            deals_count=Count('id'),
            total_bought=Sum('amount_base', filter=Q(order_type='buy')),
            total_sold=Sum('amount_base', filter=Q(order_type='sell')),
            bought_usd_white=Sum(
                'amount_currency',
                filter=Q(order_type='buy', currency__code__iexact='usd')
            ),
            bought_usd_blue=Sum(
                'amount_currency',
                filter=Q(order_type='buy', currency__code__iexact='usdnew')
            ),
            bought_eur=Sum(
                'amount_currency',
                filter=Q(order_type='buy', currency__code__iexact='eur')
            ),
            sold_usd_white=Sum(
                'amount_currency',
                filter=Q(order_type='sell', currency__code__iexact='usd')
            ),
            sold_usd_blue=Sum(
                'amount_currency',
                filter=Q(order_type='sell', currency__code__iexact='usdnew')
            ),
            sold_eur=Sum(
                'amount_currency',
                filter=Q(order_type='sell', currency__code__iexact='eur')
            ),
        )

        # by default use orders aggregation
        profit_total = aggs.get('profit_total') or Decimal('0')
        deals_count = aggs.get('deals_count') or 0
        total_bought = aggs.get('total_bought') or Decimal('0')
        total_sold = aggs.get('total_sold') or Decimal('0')

        rates = {}
        usd_buy_rate = Decimal('1.0')
        try:
            rates_qs = CartItem.objects.filter(
                exchanger_id=1
            ).values('currency__code', 'sell', 'buy')
            from decimal import InvalidOperation
            for item in rates_qs:
                code = (item.get('currency__code') or '').lower()
                try:
                    rates[code] = Decimal(item.get('sell') or 0)
                except (InvalidOperation, TypeError):
                    rates[code] = Decimal('0')
                if code == 'usd':
                    try:
                        usd_buy_rate = Decimal(item.get('buy') or 1)
                    except (InvalidOperation, TypeError):
                        usd_buy_rate = Decimal('1.0')
        except Exception:
            pass
        rates['uah'] = Decimal('1.0')
        rates['usdold'] = rates.get('usd', Decimal('0.0'))

        # Попробуйте рассчитать прибыль как разницу между текущими остатками
        # (в эквиваленте гривны) и утренним снимком состояния
        # (Shift.morning_balances) — по аналогии с тем, как это реализовано
        # в методе admin.get_shift_report. Если для выбранной даты снимки
        # отсутствуют, используйте в качестве альтернативного варианта прибыль,
        # рассчитанную на основе агрегированных заказов.
        try:
            shifts = list(
                Shift.objects
                .filter(opened_at__gte=day_start, opened_at__lt=day_end)
                .only('id', 'node_id', 'morning_balances')
            )
            node_ids = {shift.node_id for shift in shifts if shift.node_id}
            balances_by_node = {}
            for row in (
                CashBalance.objects
                .filter(node_id__in=node_ids)
                .values('node_id', 'currency__code')
                .annotate(total=Sum('balance'))
            ):
                balances_by_node.setdefault(row['node_id'], []).append(
                    (row['currency__code'], row['total'])
                )

            collections_by_node = {}
            for row in (
                CashMovement.objects
                .filter(
                    node_id__in=node_ids,
                    created_at__gte=day_start,
                    created_at__lt=day_end,
                    movement_type__in=['add', 'collect'],
                )
                .values('node_id', 'currency__code', 'movement_type')
                .annotate(total=Sum('amount'))
            ):
                sign = Decimal(
                    '1') if row['movement_type'] == 'add' else Decimal('-1')
                code = (row['currency__code'] or '').lower()
                effect = (row['total'] or Decimal('0')) * rates.get(
                    code, Decimal('0')
                ) * sign
                collections_by_node[row['node_id']] = (
                    collections_by_node.get(
                        row['node_id'], Decimal('0')) + effect
                )

            print("\n========== COLLECTIONS DEBUG ==========")

            for row in CashMovement.objects.filter(
                created_at__gte=day_start,
                created_at__lt=day_end,
                movement_type__in=['add', 'collect']
            ).values(
                'node_id',
                'currency__code',
                'movement_type'
            ).annotate(total=Sum('amount')).order_by('node_id'):

                print(row)

            print("=======================================\n")

            profit_from_snapshots = Decimal('0')

            print("\n========== PROFIT DEBUG ==========")

            for shift in shifts:
                if not shift.morning_balances or not shift.node_id:
                    continue

                morning_total = Decimal('0')

                for code, info in shift.morning_balances.items():
                    amount = Decimal(str(info.get('amount') or 0))
                    morning_total += amount * \
                        rates.get(code.lower(), Decimal('0'))

                evening_total = Decimal('0')

                for currency_code, balance in balances_by_node.get(shift.node_id, []):
                    code = (currency_code or '').lower()
                    evening_total += Decimal(balance or 0) * rates.get(
                        code, Decimal('0')
                    )

                collection = collections_by_node.get(
                    shift.node_id, Decimal('0')
                )

                shift_profit = evening_total - morning_total - collection

                print({
                    "shift_id": shift.id,
                    "node_id": shift.node_id,
                    "morning": float(morning_total),
                    "current": float(evening_total),
                    "collections": float(collection),
                    "profit": float(shift_profit),
                })

            any_snapshot = False

            for shift in shifts:
                if not shift.morning_balances or not shift.node_id:
                    continue
                any_snapshot = True

                # morning equivalent
                morning_total = Decimal('0')
                for code, info in (shift.morning_balances or {}).items():
                    try:
                        amount = Decimal(str(info.get('amount') or 0))
                    except (InvalidOperation, TypeError):
                        amount = Decimal('0')
                    rate = rates.get(code.lower(), Decimal('0'))
                    morning_total += amount * rate

                # evening/current equivalent from DB
                evening_total = Decimal('0')
                for currency_code, balance in balances_by_node.get(shift.node_id, []):
                    code = (currency_code or '').lower()
                    rate = rates.get(code, Decimal('0'))
                    evening_total += Decimal(balance or 0) * rate

                profit_from_snapshots += (evening_total -
                                          morning_total - collections_by_node.get(
                                              shift.node_id, Decimal('0')
                                          ))

            if any_snapshot:
                profit_total = profit_from_snapshots

            print("TOTAL:", float(profit_from_snapshots))
            print("==================================\n")

        except Exception:
            # keep fallback profit_total from orders
            pass

        # Инициализируем дефолтное значение profit_usd на случай ошибки во втором блоке
        profit_usd = Decimal('0')

        # additionally compute UAH-equivalents and profit_usd
        try:
            # ─── РАСЧЕТ ПРОФИТА В USD ─────────────────────────────────────
            usd_sell_rate = rates.get('usd', Decimal('0'))
            if usd_sell_rate > 0:
                profit_usd = profit_total / usd_sell_rate
            else:
                profit_usd = Decimal('0')
            # ──────────────────────────────────────────────────────────────

            total_uah = Decimal('0')
            usd_uah = Decimal('0')
            currency_breakdown = {}

            # ❌ Список валют, которые НЕ должны попасть на график
            excluded_from_totals = ['usd', 'usdnew', 'usdold']

            balance_totals = (
                CashBalance.objects
                .values('currency__code', 'currency__short_name')
                .annotate(total=Sum('balance'))
            )
            for row in balance_totals:
                code = (row['currency__code'] or '').lower()
                amt = Decimal(row['total'] or 0)

                # Пропускаем нулевые балансы
                if amt == 0:
                    continue

                rate = rates.get(code, Decimal('0'))
                uah_equiv = amt * rate

                total_uah += uah_equiv
                if code.startswith('usd'):
                    usd_uah += uah_equiv

                # Рассчитываем USD-эквивалент
                if usd_buy_rate > 0:
                    usd_equiv = uah_equiv / usd_buy_rate
                else:
                    usd_equiv = Decimal('0')

                # 📊 Формируем breakdown
                if code:
                    # 👉 Делаем ключ БОЛЬШИМ (UAH, EUR) для совпадения с JS
                    code_upper = code.upper()
                    # 👉 Достаем short_name
                    display_name = row['currency__short_name'] or code_upper

                    if code_upper not in currency_breakdown:
                        currency_breakdown[code_upper] = {
                            'name': display_name,
                            'amount': Decimal('0'),
                            'uah_equiv': Decimal('0'),
                            'usd_equiv': Decimal('0')
                        }

                    currency_breakdown[code_upper]['amount'] += amt
                    currency_breakdown[code_upper]['uah_equiv'] += uah_equiv
                    currency_breakdown[code_upper]['usd_equiv'] += usd_equiv

        except Exception as e:
            print(f"WS Balance Error: {e}")
            total_uah = Decimal('0')
            usd_uah = Decimal('0')
            currency_breakdown = {}

        return {
            'uah': float(uah_total),
            'usd': float(usd_total),
            'total_uah': float(total_uah),
            'usd_uah': float(usd_uah),
            'currency_breakdown': {k: {
                'name': v['name'],
                'amount': float(v['amount']),
                'uah_equiv': float(v['uah_equiv']),
                'usd_equiv': float(v['usd_equiv'])
            } if isinstance(v, dict) else float(v) for k, v in currency_breakdown.items()},
            'profit': float(profit_total),
            'profit_usd': float(profit_usd),
            'deals_count': int(deals_count),
            'total_bought': float(total_bought),
            'total_sold': float(total_sold),
            'bought_usd_white': float(aggs.get('bought_usd_white') or 0),
            'bought_usd_blue': float(aggs.get('bought_usd_blue') or 0),
            'bought_eur': float(aggs.get('bought_eur') or 0),
            'sold_usd_white': float(aggs.get('sold_usd_white') or 0),
            'sold_usd_blue': float(aggs.get('sold_usd_blue') or 0),
            'sold_eur': float(aggs.get('sold_eur') or 0),
        }

    @staticmethod
    def get_dashboard_balances(selected_date=None):

        today = timezone.localdate()

        if selected_date is None or selected_date == today:
            cached = cache.get(CACHE_KEY_DASHBOARD_BALANCES)
            if cached is not None:
                return cached

            balances_qs = (
                CashBalance.objects
                .select_related("currency", "node", "node__exchange_point")
                .filter(balance__isnull=False)
                .exclude(balance=0)
            )

            usd_map = {
                row["node_id"]: {
                    "total": float(row["total"] or 0),
                    "new": float(row["new"] or 0),
                    "old": float(row["old"] or 0),
                }
                for row in (
                    balances_qs
                    .filter(currency__code__startswith="usd")
                    .values("node_id")
                    .annotate(
                        total=Sum("balance"),
                        new=Sum("balance", filter=Q(currency__code="usdnew")),
                        old=Sum("balance", filter=Q(currency__code="usdold")),
                    )
                )
            }

            nodes_data = {}

            for b in balances_qs:
                node = b.node
                if not node:
                    continue

                node_id = node.id

                if node_id not in nodes_data:
                    nodes_data[node_id] = {
                        "node_id": node_id,
                        "node_name": node.name,
                        "node_type": node.node_type,
                        "exchange_point": node.exchange_point,
                        "balances": [],
                        "usd": usd_map.get(node_id, {"total": 0, "new": 0, "old": 0}),
                        "cashier": None,
                        "phone": None,
                        "opened_at": None,
                    }

                nodes_data[node_id]["balances"].append({
                    "currency": b.currency.code,
                    "currency_name": b.currency.name,
                    "amount": float(b.balance),
                })

            # ─────────────────────────────────────────────
            # 👤 Смены (1 запрос)
            # ─────────────────────────────────────────────
            shifts = (
                Shift.objects
                .filter(is_open=True)
                .select_related("node", "staff__user")
            )

            for shift in shifts:
                node = shift.node
                if not node:
                    continue

                node_data = nodes_data.get(node.id)
                if not node_data:
                    continue

                user = shift.staff.user

                node_data.update({
                    "cashier": user.get_full_name() or user.username,
                    "phone": shift.staff.telephone,
                    "opened_at": (
                        localtime(shift.opened_at).strftime("%H:%M")
                        if shift.opened_at else None
                    )
                })

            result = list(nodes_data.values())

            cache.set(
                CACHE_KEY_DASHBOARD_BALANCES,
                result,
                CACHE_TIMEOUT_DASHBOARD_BALANCES
            )

            return result

        return BalanceService._get_dashboard_balances_for_date(selected_date)

    @staticmethod
    def _get_dashboard_balances_for_date(selected_date):

        if isinstance(selected_date, str):
            selected_date = date.fromisoformat(selected_date)

        shifts = (
            Shift.objects
            .filter(opened_at__date=selected_date)
            .select_related("node", "staff__user")
        )

        nodes_data = {}

        for shift in shifts:
            if not shift.node or not shift.morning_balances:
                continue

            usd_total = 0
            new_balance = 0
            old_balance = 0
            balances = []

            for code, info in shift.morning_balances.items():
                amount = float(info.get("amount") or 0)
                balances.append({
                    "currency": code,
                    "currency_name": info.get("name") or code.upper(),
                    "amount": amount,
                })

                if code.lower().startswith("usd"):
                    usd_total += amount
                    if code.lower() == "usdnew":
                        new_balance += amount
                    elif code.lower() == "usdold":
                        old_balance += amount

            nodes_data[shift.node.id] = {
                "node_id": shift.node.id,
                "node_name": shift.node.name,
                "node_type": shift.node.node_type,
                "exchange_point": shift.node.exchange_point,
                "balances": balances,
                "usd": {
                    "total": usd_total,
                    "new": new_balance,
                    "old": old_balance,
                },
                "cashier": shift.staff.user.get_full_name() or shift.staff.user.username,
                "phone": shift.staff.telephone,
                "opened_at": (
                    localtime(shift.opened_at).strftime("%H:%M")
                    if shift.opened_at else None
                ),
            }

        return list(nodes_data.values())

    # ─────────────────────────────────────────────
    # 💱 Обмен с комиссией
    # ─────────────────────────────────────────────

    @staticmethod
    def exchange_fee_sign(currency):
        """
        Знак комиссии в гривне, определяется валютой, которую касса ОТДАЁТ.
        +1: отдаём наш синий → клиент платит нам комиссию.
        -1: отдаём наш белый → мы платим клиенту комиссию.
        """
        code = (currency.code or "").lower()
        return Decimal("1") if code in BLUE_USD_CODES else Decimal("-1")

    @staticmethod
    def _adjust(node, currency, delta):
        balance, _ = CashBalance.objects.select_for_update().get_or_create(
            node=node,
            currency=currency,
            defaults={"balance": Decimal("0")},
        )
        balance.balance += delta
        balance.save(update_fields=["balance"])

    @staticmethod
    def _apply_exchange(order, reverse=False):
        """
        Проведение (или сторно при reverse=True) обмена одной строкой.
        currency      — что отдаём из кассы
        base_currency — что получаем в кассу
        """
        sign = Decimal("-1") if reverse else Decimal("1")
        node = order.shift.node
        uah = Currency.objects.get(code="uah")

        commission = (order.amount_currency * (order.rate or Decimal("0"))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        fee_sign = BalanceService.exchange_fee_sign(order.currency)

        # Основной обмен: отдали currency, получили base_currency
        BalanceService._adjust(node, order.currency, -
                               sign * order.amount_currency)
        BalanceService._adjust(node, order.base_currency,
                               sign * order.amount_base)

        # Комиссия в гривне: + если клиент платит нам, − если мы платим
        if commission:
            BalanceService._adjust(node, uah, sign * fee_sign * commission)

        legs = [
            (order.currency, order.amount_currency, "collect"),
            (order.base_currency, order.amount_base, "add"),
        ]
        if commission:
            legs.append((uah, commission, "in" if fee_sign > 0 else "out"))

        for cur, amt, mtype in legs:
            CashMovement.objects.create(
                node=node,
                currency=cur,
                movement_type="reversal" if reverse else mtype,
                amount=amt,
                comment=order.comment,
            )

        cache.delete(CACHE_KEY_DASHBOARD_BALANCES)

    @staticmethod
    def apply_order(order, base_currency=None):
        """
        Обычные курсы:
            buy  – касса получает валюту, отдаёт UAH
            sell – касса отдаёт валюту, получает UAH
            in   – приход в кассу
            out  – расход из кассы

        Кроссовые курсы (USD-EUR):
            buy  – касса получает первую валюту (EUR), отдаёт вторую (USD/USD-new)
            sell – касса отдаёт первую валюту (EUR), получает вторую (USD/USD-new)

        Обмен (exchange) проводится через _apply_exchange.
        """

        if order.order_type == "exchange":
            BalanceService._apply_exchange(order)
            return

        node = order.shift.node
        currency = order.currency
        amount = order.amount_currency
        amount_base = order.amount_base or Decimal("0")

        # Комментарий для записей в истории движений
        movement_comment = order.comment or (
            f"{order.currency} {order.base_currency} {order.rate} {order.amount_base}" if order.base_currency else ""
        )

        is_cross_rate = '-' in (currency.code or '')

        if is_cross_rate:
            parts = currency.code.split('-')

            if parts[0] == "usd":
                base_code = parts[0]
                quote_code = parts[1]
            elif parts[1] == "usd":
                base_code = parts[1]
                quote_code = parts[0]

            try:
                # Используем передаваемую версию базовой валюты (USD, USD-new и т.д.)
                if not base_currency:
                    base_currency = Currency.objects.get(code=base_code)
                quote_currency = Currency.objects.get(code=quote_code)
            except Currency.DoesNotExist:
                raise ValidationError(
                    f"Валюта {base_code} или {quote_code} не найдена")

            # Получаем балансы обеих валют
            base_balance, _ = CashBalance.objects.select_for_update().get_or_create(
                node=node,
                currency=base_currency,
                defaults={"balance": Decimal("0")}
            )

            quote_balance, _ = CashBalance.objects.select_for_update().get_or_create(
                node=node,
                currency=quote_currency,
                defaults={"balance": Decimal("0")}
            )

            if order.order_type == "buy":
                # Касса КУПИЛА quote (EUR): +amount, ОТДАЛА base (USD): -amount_base
                # if base_balance.balance < amount_base:
                #     raise ValidationError(
                #         f"Недостаточно {base_currency.code} в кассе")

                quote_balance.balance += amount
                base_balance.balance -= amount_base

            elif order.order_type == "sell":
                # Касса ПРОДАЛА quote (EUR): -amount, ПОЛУЧИЛА base (USD): +amount_base
                # if quote_balance.balance < amount:
                #     raise ValidationError(f"Недостаточно {quote_code} в кассе")

                quote_balance.balance -= amount
                base_balance.balance += amount_base

            quote_balance.save()
            base_balance.save()

            # Комментарий к движению (используем существующий комментарий заказа, если есть)
            movement_comment = order.comment or (
                f" {order.currency} → {order.amount_base} {order.rate}" if order.base_currency else ""
            )

            # Логирование обеих операций
            CashMovement.objects.create(
                node=node,
                currency=quote_currency,
                movement_type=order.order_type,
                amount=amount,
                comment=movement_comment,
            )

            # Для кросс-курсов вторая валюта отражает противоположное движение:
            # - при покупке (buy) мы забираем базовую валюту → отображаем как sell
            # - при продаже (sell) мы выдаём базовую валюту → отображаем как buy
            base_movement_type = (
                "sell" if order.order_type == "buy" else
                "buy" if order.order_type == "sell" else
                order.order_type
            )

            CashMovement.objects.create(
                node=node,
                currency=base_currency,
                movement_type=base_movement_type,
                amount=amount_base,
                comment=movement_comment,
            )

        else:
            # ==========================================
            # ОБЫЧНЫЙ КУРС (с UAH)
            # ==========================================
            uah = Currency.objects.get(code="uah")

            # Блокируем строки
            currency_balance, _ = CashBalance.objects.select_for_update().get_or_create(
                node=node,
                currency=currency,
                defaults={"balance": Decimal("0")}
            )

            # Для buy/sell нужен UAH
            if order.order_type in ["buy", "sell"]:
                uah_balance, _ = CashBalance.objects.select_for_update().get_or_create(
                    node=node,
                    currency=uah,
                    defaults={"balance": Decimal("0")}
                )

            # =========================
            # BUY
            # =========================
            if order.order_type == "buy":

                # if uah_balance.balance < amount_base:
                #     raise ValidationError("Недостаточно гривны в кассе")

                currency_balance.balance += amount
                uah_balance.balance -= amount_base

                uah_balance.save()

            # =========================
            # SELL
            # =========================
            elif order.order_type == "sell":

                # if currency_balance.balance < amount:
                #     raise ValidationError("Недостаточно валюты в кассе")

                currency_balance.balance -= amount
                uah_balance.balance += amount_base

                uah_balance.save()

            # IN → приход
            elif order.order_type == "in":

                currency_balance.balance += amount

            # =========================
            # OUT
            # =========================
            elif order.order_type == "out":

                currency_balance.balance -= amount

            # =========================
            # COLLECTIONS: подкрепление / инкассация
            # =========================
            elif order.order_type == "add":
                # Подкрепление — увеличиваем баланс
                currency_balance.balance += amount

            elif order.order_type == "collect":
                # Инкассация — уменьшаем баланс
                currency_balance.balance -= amount

            currency_balance.save()

            # Лог движения
            CashMovement.objects.create(
                node=node,
                currency=currency,
                movement_type=order.order_type,
                amount=amount,
                comment=movement_comment,
            )

        # Сбрасываем кэш дашборда при изменении баланса
        cache.delete(CACHE_KEY_DASHBOARD_BALANCES)

    @staticmethod
    def reverse_order(order):
        """
        Откатывает баланс по ордеру без создания нового WholesaleOrder.
        Создаёт одну или две записи CashMovement с типом 'reversal'.
        """

        if order.order_type == "exchange":
            BalanceService._apply_exchange(order, reverse=True)
            return

        node = order.shift.node
        currency = order.currency
        amount = order.amount_currency
        amount_base = order.amount_base or Decimal("0")
        comment = f"Сторно #{order.id} {currency} | {amount} → {amount_base}"

        is_cross_rate = '-' in (currency.code or '')

        if is_cross_rate:
            parts = currency.code.split('-')
            base_code = parts[0] if parts[0] == "usd" else parts[1]
            quote_code = parts[1] if parts[0] == "usd" else parts[0]

            base_currency = order.base_currency or Currency.objects.get(
                code=base_code)
            quote_currency = Currency.objects.get(code=quote_code)

            base_balance = CashBalance.objects.select_for_update().get(
                node=node, currency=base_currency
            )
            quote_balance = CashBalance.objects.select_for_update().get(
                node=node, currency=quote_currency
            )

            if order.order_type == "buy":
                # Оригинал: +quote, -base → откат: -quote, +base
                # if quote_balance.balance < amount:
                #     raise ValidationError(
                #         f"Недостаточно {quote_code} для сторно")
                quote_balance.balance -= amount
                base_balance.balance += amount_base
            elif order.order_type == "sell":
                # Оригинал: -quote, +base → откат: +quote, -base
                # if base_balance.balance < amount_base:
                #     raise ValidationError(
                #         f"Недостаточно {base_currency.code} для сторно")
                quote_balance.balance += amount
                base_balance.balance -= amount_base

            quote_balance.save()
            base_balance.save()

            CashMovement.objects.create(
                node=node, currency=quote_currency,
                movement_type="reversal", amount=amount, comment=comment
            )
            CashMovement.objects.create(
                node=node, currency=base_currency,
                movement_type="reversal", amount=amount_base, comment=comment
            )

        else:
            uah = Currency.objects.get(code="uah")

            currency_balance = CashBalance.objects.select_for_update().get(
                node=node, currency=currency
            )

            if order.order_type in ["buy", "sell"]:
                uah_balance = CashBalance.objects.select_for_update().get(
                    node=node, currency=uah
                )

            if order.order_type == "buy":
                # Оригинал: +валюта, -UAH → откат: -валюта, +UAH
                # if currency_balance.balance < amount:
                #     raise ValidationError("Недостаточно валюты для сторно")
                currency_balance.balance -= amount
                uah_balance.balance += amount_base
                uah_balance.save()

            elif order.order_type == "sell":
                # Оригинал: -валюта, +UAH → откат: +валюта, -UAH
                # if uah_balance.balance < amount_base:
                #     raise ValidationError("Недостаточно UAH для сторно")
                currency_balance.balance += amount
                uah_balance.balance -= amount_base
                uah_balance.save()

            elif order.order_type == "in":
                # if currency_balance.balance < amount:
                #     raise ValidationError("Недостаточно средств для сторно")
                currency_balance.balance -= amount

            elif order.order_type == "out":
                currency_balance.balance += amount

            elif order.order_type == "add":
                # Оригинал: подкрепление +amount -> откат: -amount
                currency_balance.balance -= amount

            elif order.order_type == "collect":
                # Оригинал: инкассация -amount -> откат: +amount
                currency_balance.balance += amount

            currency_balance.save()

            CashMovement.objects.create(
                node=node, currency=currency,
                movement_type="reversal", amount=amount, comment=comment
            )

        # Сбрасываем кэш дашборда при сторно
        cache.delete(CACHE_KEY_DASHBOARD_BALANCES)

    @staticmethod
    def get_shift_chart(shift, currency_code="uah"):

        if not shift or not shift.node:
            return []

        node = shift.node

        # фильтруем движения
        movements = (
            CashMovement.objects
            .filter(
                node=node,
                currency__code=currency_code,
                created_at__gte=shift.opened_at
            )
            .annotate(time=TruncMinute("created_at"))
            .values("time")
            .annotate(total=Sum("amount"))
            .order_by("time")
        )

        # накопление
        result = []
        total = 0

        for m in movements:
            total += float(m["total"] or 0)

            result.append({
                "time": m["time"].strftime("%H:%M"),
                "value": total
            })

        return result
