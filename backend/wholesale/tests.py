from datetime import datetime, time, timedelta
from decimal import Decimal
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.test import TestCase
from django.utils.formats import date_format
from django.utils import timezone

from currency.models import Currency, Exchanger
from currency.models import CartItem, Currency, Exchanger
from wholesale.models import (
    CashNode,
    Shift,
    StaffProfile,
    ManagerOrder,
    ManagerRequest,
    WholesaleOrder,
    CashBalance,
    CashDebt,
    CashDebtPayment,
    CashMovement,
)
from wholesale.services.balance_service import BalanceService, compute_node_stats
from wholesale.services.debt_service import DebtService
from wholesale.services.order_service import OrderService
from bonuses.services import DealBonusService
from wholesale.services.manager_order_service import ManagerOrderService
from wholesale.services.manager_request_service import ManagerRequestService
from wholesale.views import build_weekly_dashboard_stats


class AverageInventoryCostTests(TestCase):
    def setUp(self):
        self.eur = Currency.objects.create(name="Euro", code="eur")
        self.usd = Currency.objects.create(name="US Dollar", code="usd")
        self.usd_eur = Currency.objects.create(name="USD-EUR", code="usd-eur")
        self.created_at = timezone.now()
        self.order_number = 0

    def create_order(
        self,
        currency,
        order_type,
        amount_currency,
        amount_base=None,
        base_currency=None,
        is_reversed=False,
        comment="",
    ):
        self.order_number += 1
        order = WholesaleOrder.objects.create(
            currency=currency,
            order_type=order_type,
            amount_currency=Decimal(amount_currency),
            amount_base=(
                Decimal(amount_base) if amount_base is not None else None
            ),
            base_currency=base_currency,
            is_reversed=is_reversed,
            comment=comment,
        )
        order.created_at = self.created_at + \
            timedelta(seconds=self.order_number)
        order.save(update_fields=["created_at"])
        return order

    def test_partial_sale_preserves_average_cost_of_remaining_stock(self):
        self.create_order(self.eur, "buy", "100", "4000")
        self.create_order(self.eur, "buy", "100", "4400")
        self.create_order(self.eur, "sell", "50", "2200")

        costs = BalanceService.compute_average_inventory_costs()

        self.assertEqual(costs["eur"], 42.0)

    def test_full_sale_clears_cost_and_later_purchase_starts_new_average(self):
        self.create_order(self.eur, "buy", "100", "4000")
        self.create_order(self.eur, "sell", "100", "4200")

        self.assertNotIn(
            "eur",
            BalanceService.compute_average_inventory_costs(),
        )

        self.create_order(self.eur, "buy", "10", "500")
        costs = BalanceService.compute_average_inventory_costs()
        self.assertEqual(costs["eur"], 50.0)

    def test_cross_currency_orders_transfer_cost_between_currencies(self):
        self.create_order(self.usd, "buy", "100", "4000")
        self.create_order(
            self.usd_eur,
            "buy",
            "80",
            "100",
            base_currency=self.usd,
        )
        self.create_order(
            self.usd_eur,
            "sell",
            "80",
            "90",
            base_currency=self.usd,
        )

        costs = BalanceService.compute_average_inventory_costs()

        self.assertNotIn("eur", costs)
        self.assertAlmostEqual(costs["usd"], 4000 / 90)

    def test_reversed_order_is_not_included(self):
        self.create_order(
            self.eur,
            "buy",
            "100",
            "4000",
            is_reversed=True,
        )

        self.assertNotIn(
            "eur",
            BalanceService.compute_average_inventory_costs(),
        )

    def test_compensating_reversal_order_is_not_treated_as_a_purchase(self):
        original = self.create_order(
            self.eur,
            "sell",
            "100",
            "4200",
            is_reversed=True,
        )
        self.create_order(
            self.eur,
            "buy",
            "100",
            "4200",
            comment=f"Сторно #{original.pk}",
        )

        self.assertNotIn(
            "eur",
            BalanceService.compute_average_inventory_costs(),
        )

    def test_separate_currency_collection_orders_adjust_inventory_individually(self):
        self.create_order(self.eur, "buy", "100", "4000")
        self.create_order(self.usd, "buy", "100", "2000")
        self.create_order(self.eur, "collect", "50", "50")
        self.create_order(self.usd, "collect", "50", "50")

        costs = BalanceService.compute_average_inventory_costs()

        self.assertEqual(costs, {"eur": 40.0, "usd": 20.0})


class CashNodeExchangePointTests(TestCase):
    def setUp(self):
        self.exchange_point = Exchanger.objects.create(address="Test exchange")

    def test_collector_node_can_have_no_exchange_point(self):
        node = CashNode(
            name="Collector car",
            node_type="car",
        )

        node.full_clean()

        self.assertEqual(str(node), "Collector car")

    def test_desk_node_still_requires_exchange_point(self):
        node = CashNode(
            name="Cash desk",
            node_type="desk",
        )

        with self.assertRaises(ValidationError) as error:
            node.full_clean()

        self.assertIn("exchange_point", error.exception.message_dict)

    def test_desk_node_with_exchange_point_is_valid(self):
        node = CashNode(
            name="Cash desk",
            node_type="desk",
            exchange_point=self.exchange_point,
        )

        node.full_clean()


class WeeklyDashboardStatsTests(TestCase):
    def setUp(self):
        self.currency = Currency.objects.create(name="US Dollar", code="usd")
        exchanger = Exchanger.objects.create(
            id=1,
            address="Weekly stats exchange",
        )
        CartItem.objects.create(
            exchanger=exchanger,
            currency=self.currency,
            buy="39",
            sell="40",
        )

    def create_order(self, order_type, profit, created_at):
        order = WholesaleOrder.objects.create(
            currency=self.currency,
            order_type=order_type,
            profit=Decimal(profit),
        )
        order.created_at = created_at
        order.save(update_fields=["created_at"])

    def test_builds_seven_day_deals_and_usd_profit(self):
        selected_date = timezone.localdate()
        today = timezone.make_aware(
            datetime.combine(selected_date, time(hour=12)))
        yesterday = timezone.make_aware(
            datetime.combine(selected_date - timedelta(days=1), time(hour=12))
        )
        self.create_order("buy", "-1000", today)
        self.create_order("sell", "1600", today)
        self.create_order("in", "5000", today)
        self.create_order("sell", "1600", yesterday)
        self.create_order("sell", "50000", today - timedelta(days=8))

        result = build_weekly_dashboard_stats(selected_date)

        self.assertEqual(len(result), 7)
        yesterday_stats = next(
            item for item in result
            if item["label"] == date_format(selected_date - timedelta(days=1), "D")
        )
        self.assertEqual(yesterday_stats["deals"], 1)
        self.assertEqual(yesterday_stats["profit"], 40.0)
        self.assertEqual(
            [item["label"] for item in result],
            [
                date_format(selected_date - timedelta(days=offset), "D")
                for offset in range(7, 0, -1)
            ],
        )


class CollectionOrderTests(TestCase):
    def setUp(self):
        self.eur = Currency.objects.create(name="Euro", code="eur")
        self.usd = Currency.objects.create(name="US Dollar", code="usd")
        exchanger = Exchanger.objects.create(address="Test exchange")
        node = CashNode.objects.create(
            name="Test desk",
            exchange_point=exchanger,
            node_type="desk",
        )
        user = User.objects.create_user(username="cashier")
        staff = StaffProfile.objects.create(user=user, role="cashier")
        self.shift = Shift.objects.create(staff=staff, node=node)

    @patch("wholesale.services.order_service.BalanceService.apply_order")
    @patch("wholesale.services.order_service.broadcast_balance")
    @patch("wholesale.services.order_service.get_node_balances")
    def test_multi_collection_creates_currency_orders_with_same_comment(
        self,
        apply_order,
        broadcast_balance,
        get_node_balances,
    ):
        comment = "Перевод в хранилище"

        orders = OrderService.create_collection_order(
            shift=self.shift,
            items=[
                {"currency": self.eur, "amount": Decimal("50")},
                {"currency": self.usd, "amount": Decimal("75")},
            ],
            comment=comment,
        )

        self.assertEqual(len(orders), 2)
        self.assertEqual(
            [(order.currency, order.amount_currency) for order in orders],
            [(self.eur, Decimal("50")), (self.usd, Decimal("75"))],
        )
        self.assertEqual([order.comment for order in orders],
                         [comment, comment])
        self.assertEqual(
            list(WholesaleOrder.objects.values_list("comment", flat=True)),
            [comment, comment],
        )
        self.assertEqual(apply_order.call_count, 2)
        broadcast_balance.assert_called_once()


class ManagerOrderTests(TestCase):
    def setUp(self):
        manager_user = User.objects.create_user(username="manager-order")
        self.manager = StaffProfile.objects.create(
            user=manager_user, role="manager")
        senior_user = User.objects.create_user(username="manager-order-senior")
        self.senior = StaffProfile.objects.create(
            user=senior_user, role="senior")
        self.eur = Currency.objects.create(name="Manager Euro", code="eur")
        self.usd = Currency.objects.create(name="Manager USD", code="usd")

    @patch("wholesale.views.os.getenv", return_value="test-api-key")
    def test_api_creates_draft_without_manager_id(self, _getenv):
        response = self.client.post(
            "/api/manager-orders/",
            data=json.dumps({
                "items": [{
                    "currency_code": "eur",
                    "order_type": "buy",
                    "amount_currency": "3000",
                    "rate": "49.90",
                }],
                "source_text": "Тестовый заказ",
            }),
            content_type="application/json",
            HTTP_AUTHORIZATION="ApiKey test-api-key",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["order"]
                         ["manager_id"], self.manager.pk)
        self.assertEqual(response.json()["order"]["status"], "draft")
        self.assertEqual(ManagerOrder.objects.count(), 1)

    def test_two_positions_create_draft_and_confirm(self):
        order = ManagerOrderService.create(
            self.manager,
            [
                {"currency": self.eur, "order_type": "buy", "amount_currency": "3000",
                    "rate": "49.90", "bonus_percent": "5.00"},
                {"currency": self.usd, "order_type": "exchange",
                    "amount_currency": "32500", "rate": "0.10", "bonus_percent": "10.00"},
            ],
            source_text="Тестовый заказ",
        )
        self.assertEqual(order.status, "draft")
        self.assertEqual(order.items.count(), 2)

        confirmed = ManagerOrderService.confirm(order, self.senior)
        self.assertEqual(confirmed.status, "active")
        self.assertTrue(
            all(item.wholesale_order_id for item in confirmed.items.all()))


class ManagerRequestTests(TestCase):
    def setUp(self):
        exchanger = Exchanger.objects.create(address="Request exchange")
        self.node = CashNode.objects.create(
            name="Request desk",
            exchange_point=exchanger,
            node_type="desk",
            telegram_group_id="-100123",
        )
        manager_user = User.objects.create_user(username="request-manager")
        self.manager = StaffProfile.objects.create(
            user=manager_user, role="manager", telegram_user_id="101"
        )
        self.manager.nodes.add(self.node)
        cashier_user = User.objects.create_user(username="request-cashier")
        self.cashier = StaffProfile.objects.create(
            user=cashier_user, role="cashier", telegram_user_id="202"
        )
        self.cashier.nodes.add(self.node)
        self.shift = Shift.objects.create(staff=self.cashier, node=self.node)
        self.eur = Currency.objects.create(name="Request Euro", code="eur")

    def create_request(self):
        return ManagerRequestService.create_from_telegram(
            manager_telegram_id="101",
            group_id="-100123",
            items=[{
                "currency": self.eur,
                "order_type": "buy",
                "amount_currency": "3000",
                "rate": "49.90",
            }],
            source_text="купить 3000 евро * 49.90",
        )[0]

    def test_manager_can_create_request_for_an_assigned_node(self):
        manager_request = ManagerRequestService.create_from_app(
            manager=self.manager,
            node_id=self.node.pk,
            currency=self.eur,
            order_type="buy",
            amount_currency="1000",
            rate="49.6",
        )

        self.assertEqual(manager_request.manager, self.manager)
        self.assertEqual(manager_request.node, self.node)
        self.assertEqual(manager_request.amount_currency, Decimal("1000"))
        self.assertEqual(manager_request.rate, Decimal("49.6000"))

    def test_manager_cannot_create_request_for_unassigned_node(self):
        other_node = CashNode.objects.create(
            name="Unassigned desk",
            exchange_point=Exchanger.objects.create(address="Other exchange"),
            node_type="desk",
            telegram_group_id="-100456",
        )

        with self.assertRaises(PermissionDenied):
            ManagerRequestService.create_from_app(
                manager=self.manager,
                node_id=other_node.pk,
                currency=self.eur,
                order_type="buy",
                amount_currency="1000",
                rate="49.6",
            )

    def test_cashier_can_save_actual_amount_pending_then_execute_at_fixed_rate(self):
        manager_request = self.create_request()
        claimed = ManagerRequestService.claim(manager_request.pk, self.cashier)
        self.assertEqual(claimed.status, "pending")

        updated = ManagerRequestService.set_actual_amount(
            manager_request.pk, self.cashier, "3200"
        )
        self.assertEqual(updated.status, "pending")
        self.assertEqual(updated.amount_currency, Decimal("3000"))
        self.assertEqual(updated.actual_amount_currency, Decimal("3200"))

        wholesale_order = WholesaleOrder.objects.create(
            shift=self.shift,
            currency=self.eur,
            order_type="buy",
            amount_currency=Decimal("3200"),
            rate=Decimal("49.9000"),
            amount_base=Decimal("159680.00"),
        )
        with patch(
            "wholesale.services.manager_request_service.OrderService.create_order",
            return_value=wholesale_order,
        ) as create_order:
            completed = ManagerRequestService.complete(
                manager_request.pk, self.cashier
            )

        self.assertEqual(completed.status, "completed")
        self.assertEqual(completed.closed_by, self.cashier)
        self.assertEqual(completed.wholesale_order, wholesale_order)
        create_order.assert_called_once_with(
            shift=self.shift,
            currency=self.eur,
            order_type="buy",
            amount_currency=Decimal("3200"),
            rate=Decimal("49.9000"),
            comment="",
            base_currency=None,
        )

    def test_manager_or_cashier_can_mark_no_show(self):
        manager_request = self.create_request()
        cashier_user = User.objects.create_user(
            username="other-request-manager")
        other_manager = StaffProfile.objects.create(
            user=cashier_user, role="manager", telegram_user_id="303"
        )
        with self.assertRaises(PermissionDenied):
            ManagerRequestService.mark_no_show(
                manager_request.pk, other_manager)

        closed = ManagerRequestService.mark_no_show(
            manager_request.pk, self.manager
        )
        self.assertEqual(closed.status, "no_show")
        self.assertEqual(closed.closed_by, self.manager)

        cashier_request = self.create_request()
        ManagerRequestService.claim(cashier_request.pk, self.cashier)
        closed_by_cashier = ManagerRequestService.mark_no_show(
            cashier_request.pk, self.cashier
        )
        self.assertEqual(closed_by_cashier.status, "no_show")
        self.assertEqual(closed_by_cashier.closed_by, self.cashier)

    def test_cashier_must_have_open_shift_for_request_node(self):
        manager_request = self.create_request()
        other_exchanger = Exchanger.objects.create(
            address="Other request exchange")
        other_node = CashNode.objects.create(
            name="Other request desk",
            exchange_point=other_exchanger,
            node_type="desk",
        )
        self.shift.node = other_node
        self.shift.save(update_fields=["node"])

        with self.assertRaises(PermissionDenied):
            ManagerRequestService.claim(manager_request.pk, self.cashier)


class DebtServiceTests(TestCase):
    def setUp(self):
        self.currency = Currency.objects.create(name="Euro", code="eur")
        self.uah = Currency.objects.create(name="Hryvnia", code="uah")
        exchanger = Exchanger.objects.create(address="Debt test exchange")
        self.node = CashNode.objects.create(
            name="Debt test desk",
            exchange_point=exchanger,
            node_type="desk",
        )
        self.user = User.objects.create_user(username="debt-cashier")
        self.staff = StaffProfile.objects.create(
            user=self.user, role="cashier")
        CashBalance.objects.create(
            node=self.node,
            currency=self.currency,
            balance=Decimal("100"),
        )
        CashBalance.objects.create(
            node=self.node,
            currency=self.uah,
            balance=Decimal("100"),
        )
        self.shift = Shift.objects.create(staff=self.staff, node=self.node)

    @patch("wholesale.services.debt_service.DebtService._broadcast_shift_balance")
    def test_debt_creation_and_partial_payment_track_cash_and_remaining(self, _broadcast):
        debt = DebtService.create_debt(
            shift=self.shift,
            user=self.user,
            customer_name="Client",
            direction="owed_to_us",
            amount=Decimal("40"),
            currency=self.currency,
        )

        DebtService.make_payment(
            debt=debt,
            shift=self.shift,
            user=self.user,
            amount=Decimal("15"),
        )

        self.assertEqual(
            CashBalance.objects.get(
                node=self.node, currency=self.currency).balance,
            Decimal("75"),
        )
        self.assertEqual(
            list(CashMovement.objects.order_by(
                "id").values_list("movement_type", "amount")),
            [("debt_out", Decimal("40")), ("debt_in", Decimal("15"))],
        )
        self.assertEqual(
            debt.amount -
            debt.payments.aggregate(total=Sum("amount"))["total"],
            Decimal("25"),
        )

    @patch("wholesale.services.debt_service.DebtService._broadcast_shift_balance")
    def test_debt_we_owe_increases_cash_then_repayment_decreases_it(self, _broadcast):
        debt = DebtService.create_debt(
            self.shift,
            self.user,
            "Client",
            "we_owe",
            Decimal("30"),
            self.currency,
        )
        DebtService.make_payment(
            debt,
            self.shift,
            self.user,
            Decimal("10"),
        )

        balance = CashBalance.objects.get(
            node=self.node, currency=self.currency)
        self.assertEqual(balance.balance, Decimal("120"))
        self.assertEqual(
            list(CashMovement.objects.order_by(
                "id").values_list("movement_type", flat=True)),
            ["debt_in", "debt_out"],
        )
        self.assertEqual(debt.created_by, self.user)
        self.assertEqual(debt.payments.get().paid_by, self.user)

    @patch("wholesale.services.debt_service.DebtService._broadcast_shift_balance")
    def test_debt_cash_movements_do_not_count_as_profit(self, _broadcast):
        DebtService.create_debt(
            self.shift,
            self.user,
            "Client",
            "owed_to_us",
            Decimal("40"),
            self.uah,
        )

        self.assertEqual(compute_node_stats(self.node.pk)["profit"], 0.0)

    @patch("wholesale.services.debt_service.DebtService._broadcast_shift_balance")
    def test_overpayment_and_cash_shortage_are_rejected(self, _broadcast):
        debt = DebtService.create_debt(
            shift=self.shift,
            user=self.user,
            customer_name="Client",
            direction="owed_to_us",
            amount=Decimal("40"),
            currency=self.currency,
        )
        with self.assertRaises(ValidationError):
            DebtService.make_payment(
                debt, self.shift, self.user, Decimal("41")
            )
        with self.assertRaises(ValidationError):
            DebtService.create_debt(
                self.shift,
                self.user,
                "Client",
                "owed_to_us",
                Decimal("100"),
                self.currency,
            )
        self.assertEqual(CashDebt.objects.count(), 1)
        self.assertEqual(CashDebtPayment.objects.count(), 0)
