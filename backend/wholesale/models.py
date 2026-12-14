
from decimal import Decimal

from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError


from currency.models import Currency, Exchanger


class CashNode(models.Model):
    """
    Универсальный денежный узел:
    - Касса
    - Машина инкассации
    """

    NODE_TYPE = [
        ("desk", "Касса"),
        ("safe", "Сейф"),
        ("car", "Машина инкассации"),
    ]

    name = models.CharField(max_length=100)
    telegram_group_id = models.CharField(max_length=32, blank=True)

    exchange_point = models.ForeignKey(
        Exchanger,
        on_delete=models.CASCADE,
        related_name="nodes",
        null=True,
        blank=True,
    )

    node_type = models.CharField(max_length=10, choices=NODE_TYPE)

    is_active = models.BooleanField(verbose_name="Активная",  default=True)

    class Meta:
        ordering = ['exchange_point']
        verbose_name = "Кассу или машину"
        verbose_name_plural = "Балансы"
        constraints = [
            models.UniqueConstraint(
                fields=["telegram_group_id"],
                condition=~models.Q(telegram_group_id=""),
                name="unique_cash_node_telegram_group",
            ),
        ]

    def clean(self):
        super().clean()
        if self.node_type != "car" and self.exchange_point_id is None:
            raise ValidationError({
                "exchange_point": "Для кассы и сейфа необходимо указать точку обмена."
            })

    def __str__(self):
        if self.exchange_point_id is None:
            return self.name
        return f"{self.name} — {self.exchange_point.address}"


# Баланс по валютам
class CashBalance(models.Model):

    """
    Баланс денег в месте хранения:
    - касса
    - машина инкассации
    """

    node = models.ForeignKey(
        CashNode,
        verbose_name="Касса",
        related_name="balances",
        on_delete=models.CASCADE
    )

    currency = models.ForeignKey(
        Currency,
        verbose_name="Валюта",
        related_name="balances",
        on_delete=models.CASCADE
    )

    balance = models.DecimalField(
        verbose_name="Остаток",
        max_digits=18,
        decimal_places=2,
        default=0
    )

    class Meta:
        ordering = ['currency']
        unique_together = ("node", "currency")
        verbose_name = "Баланс кассы"
        verbose_name_plural = "Балансы касс"

    def __str__(self):
        return f"{self.node} — {self.currency} — {self.balance}"


class CashMovement(models.Model):

    TYPE_CHOICES = (
        ('in', 'Приход'),
        ('out', 'Расход'),
        ('debt_in', 'Погашение долга: приход'),
        ('debt_out', 'Долг: расход'),
        ('buy', '⬇ Покупка'),
        ('sell', '⬆ Продажа'),
        ("collect", "Инкассация"),
        ("add", "Подкрепление"),
        ("reversal", "Сторно"),
        ("exchange", "Обмен"),
        # ('shift_close', 'Закрытие смены'),
    )

    node = models.ForeignKey(
        CashNode,
        verbose_name="Касса",
        on_delete=models.CASCADE,
        related_name="movements",
        null=True,
        blank=True
    )

    currency = models.ForeignKey(
        Currency,
        verbose_name="Валюта",
        on_delete=models.CASCADE
    )

    movement_type = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES
    )

    amount = models.DecimalField(
        max_digits=18,
        decimal_places=2
    )

    comment = models.TextField(blank=True)

    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)
        verbose_name = "Движение средств"
        verbose_name_plural = "История движений"


class StaffProfile(models.Model):

    ROLE_CHOICES = (
        ("boss", "Босс"),
        ("cashier", "Кассир"),
        ("collector", "Инкассатор"),
        ("manager", "Менеджер"),
        ("senior", "Старший"),
    )

    nodes = models.ManyToManyField(
        CashNode,
        verbose_name="Доступные кассы",
        blank=True
    )

    user = models.OneToOneField(User, on_delete=models.CASCADE)

    telephone = models.CharField(
        max_length=16, verbose_name="Номер телефона", blank=True)
    telegram_user_id = models.CharField(max_length=32, blank=True)

    role = models.CharField(
        max_length=20, verbose_name="Роль", choices=ROLE_CHOICES)

    is_active = models.BooleanField(verbose_name="Активний", default=True)

    class Meta:
        verbose_name = "Сотрудник"
        verbose_name_plural = "Сотрудники"
        constraints = [
            models.UniqueConstraint(
                fields=["telegram_user_id"],
                condition=~models.Q(telegram_user_id=""),
                name="unique_staff_telegram_user",
            ),
        ]

    def __str__(self):
        return f"{self.user} ({self.role})"


class Shift(models.Model):

    staff = models.ForeignKey(
        StaffProfile,
        on_delete=models.CASCADE,
        verbose_name="Сотрудник",
        related_name="shifts"
    )

    node = models.ForeignKey(
        CashNode,
        on_delete=models.CASCADE,
        verbose_name="Касса",
        related_name="shifts",
        null=True,
        blank=True
    )

    opened_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    is_open = models.BooleanField(
        default=True, verbose_name="Открыть смену")

    # Новое поле для слепка баланса
    morning_balances = models.JSONField(
        verbose_name="Утренний баланс",
        null=True,
        blank=True
    )

    def save(self, *args, **kwargs):

        if not self.pk and self.node:
            balances = CashBalance.objects.filter(
                node=self.node
            ).select_related('currency')

            self.morning_balances = {
                b.currency.code: {
                    "name": b.currency.name,
                    # Decimal не сериализуется в JSON напрямую
                    "amount": str(b.balance),
                    "sort_order": b.currency.sort_order
                } for b in balances
            }

        # self.full_clean()
        super().save(*args, **kwargs)

    def switch_node(self, new_node, by_user=None):
        if not self.is_open:
            raise ValidationError("Нельзя менять кассу в закрытой смене")
        if not new_node or not new_node.is_active:
            raise ValidationError("Нужна активная касса")
        if not self.staff.nodes.filter(pk=new_node.pk, is_active=True).exists():
            raise ValidationError("Нет доступа к выбранной кассе")
        if self.node_id == new_node.pk:
            return self

        conflict = Shift.objects.filter(
            staff=self.staff,
            node=new_node,
            is_open=True,
        ).exclude(pk=self.pk).exists()
        if conflict:
            raise ValidationError(
                "У сотрудника уже есть открытая смена на этой кассе")

        self.node = new_node
        balances = CashBalance.objects.filter(
            node=new_node).select_related("currency")
        self.morning_balances = {
            balance.currency.code: {
                "name": balance.currency.name,
                "amount": str(balance.balance),
                "sort_order": balance.currency.sort_order,
            }
            for balance in balances
        }
        self.save(update_fields=["node", "morning_balances"])
        return self

    class Meta:
        verbose_name = "Смена"
        verbose_name_plural = "Смены"
        constraints = [
            models.UniqueConstraint(
                fields=["staff", "node"],
                condition=models.Q(is_open=True),
                name="unique_open_shift_per_staff_and_node"
            )
        ]


class ManagerOrder(models.Model):
    STATUS_CHOICES = (
        ("draft", "Предварительный"),
        ("active", "Активный"),
        ("cancelled", "Отменён"),
    )

    manager = models.ForeignKey(
        StaffProfile,
        on_delete=models.PROTECT,
        related_name="manager_orders",
    )
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default="draft")
    source_text = models.TextField(blank=True)
    telegram_chat_id = models.CharField(max_length=32, blank=True)
    telegram_message_id = models.CharField(max_length=32, blank=True)
    telegram_group_id = models.CharField(max_length=32, blank=True)
    confirmed_by = models.ForeignKey(
        StaffProfile,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="confirmed_manager_orders",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Заказ менеджера"
        verbose_name_plural = "Заказы менеджеров"


class ManagerOrderItem(models.Model):
    ORDER_TYPES = (
        ("buy", "Купить"),
        ("sell", "Продать"),
        ("exchange", "Обмен"),
    )
    BONUS_TYPES = (
        (Decimal("5.00"), "5%"),
        (Decimal("10.00"), "10%"),
    )

    manager_order = models.ForeignKey(
        ManagerOrder,
        on_delete=models.CASCADE,
        related_name="items",
    )
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    target_currency = models.ForeignKey(
        Currency,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="manager_order_targets",
    )
    order_type = models.CharField(max_length=10, choices=ORDER_TYPES)
    amount_currency = models.DecimalField(max_digits=18, decimal_places=2)
    rate = models.DecimalField(max_digits=12, decimal_places=4)
    amount_base = models.DecimalField(max_digits=18, decimal_places=2)
    bonus_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        choices=BONUS_TYPES,
        default=Decimal("5.00"),
    )
    comment = models.TextField(blank=True)
    wholesale_order = models.ForeignKey(
        "WholesaleOrder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="manager_order_items",
    )

    class Meta:
        ordering = ["id"]
        verbose_name = "Позиция заказа менеджера"
        verbose_name_plural = "Позиции заказов менеджеров"


class ManagerRequest(models.Model):
    STATUS_CHOICES = (
        ("pending", "Ожидает проведения"),
        ("completed", "Выполнена"),
        ("no_show", "Неявка"),
        ("cancelled", "Отменена"),
    )
    ORDER_TYPES = (
        ("buy", "Покупка"),
        ("sell", "Продажа"),
        ("exchange", "Обмен"),
    )

    manager = models.ForeignKey(
        StaffProfile,
        on_delete=models.PROTECT,
        related_name="manager_requests",
    )
    node = models.ForeignKey(
        CashNode,
        on_delete=models.PROTECT,
        related_name="manager_requests",
    )
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    target_currency = models.ForeignKey(
        Currency,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="manager_request_targets",
    )
    order_type = models.CharField(max_length=10, choices=ORDER_TYPES)
    amount_currency = models.DecimalField(max_digits=18, decimal_places=2)
    actual_amount_currency = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True
    )
    rate = models.DecimalField(max_digits=12, decimal_places=4)
    comment = models.TextField(blank=True)
    source_text = models.TextField(blank=True)
    telegram_message_id = models.CharField(max_length=32, blank=True)
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default="pending"
    )
    cashier = models.ForeignKey(
        StaffProfile,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="cashier_manager_requests",
    )
    wholesale_order = models.OneToOneField(
        "WholesaleOrder",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="manager_request",
    )
    closed_by = models.ForeignKey(
        StaffProfile,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="closed_manager_requests",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Заявка менеджера"
        verbose_name_plural = "Заявки менеджеров"


class OperationBatch(models.Model):
    STATUSES = (
        ("draft", "Предварительный"),
        ("active", "Активный"),
        ("cancelled", "Отменён"),
    )

    status = models.CharField(max_length=10, choices=STATUSES, default="draft")
    source_text = models.TextField(blank=True)
    telegram_chat_id = models.CharField(max_length=32, blank=True)
    telegram_message_id = models.CharField(max_length=32, blank=True)
    created_by = models.ForeignKey(
        StaffProfile,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="operation_batches",
    )
    confirmed_by = models.ForeignKey(
        StaffProfile,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="confirmed_operation_batches",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Заказ из нескольких операций"
        verbose_name_plural = "Заказы из нескольких операций"


class WholesaleOrder(models.Model):

    STATUS_CHOICES = (
        ("draft", "Предварительный"),
        ("active", "Активный"),
        ("cancelled", "Отменён"),
    )

    ORDER_TYPES = (
        ("buy", "Покупка"),
        ("sell", "Продажа"),
        ("exchange", "Обмен"),
        ('in', 'Приход'),
        ('out', 'Расход'),
        ("collect", "Инкассация"),
        ("add", "Подкрепление"),
    )

    shift = models.ForeignKey(
        Shift, null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="orders"
    )

    currency = models.ForeignKey(
        Currency, verbose_name="Валюта", on_delete=models.CASCADE)

    base_currency = models.ForeignKey(
        Currency,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="base_orders"
    )

    order_type = models.CharField(max_length=10, choices=ORDER_TYPES)

    market_rate = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name="Mid-курс",
    )
    destination = models.CharField(max_length=10, null=True, blank=True)
    source = models.CharField(max_length=10, null=True, blank=True)
    customer_name = models.CharField(max_length=150, blank=True)

    amount_currency = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        verbose_name="Сума",
        null=True,
        blank=True
    )

    rate = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        verbose_name="Курс",
        null=True,
        blank=True
    )
    is_reversed = models.BooleanField(
        verbose_name="Сторно",
        default=False
    )
    amount_base = models.DecimalField(
        max_digits=18, null=True,
        verbose_name="Еквівалент",
        blank=True, decimal_places=2)

    profit = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        verbose_name="Прибуток",
        null=True,
        blank=True,
        default=0
    )

    batch = models.ForeignKey(
        OperationBatch,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="positions",
    )
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="active",
    )

    comment = models.TextField(verbose_name="Комментарий", blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Обмен валют"
        verbose_name_plural = "Обмен валют"


class OwnerBalance(models.Model):
    currency = models.OneToOneField(Currency, on_delete=models.PROTECT)
    balance = models.DecimalField(max_digits=18, decimal_places=4, default=0)


class DailyRateSnapshot(models.Model):
    date = models.DateField()
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    market_rate = models.DecimalField(max_digits=12, decimal_places=4)

    class Meta:
        unique_together = ("date", "currency")


class DailyPositionSnapshot(models.Model):
    date = models.DateField()
    holder = models.CharField(max_length=20)
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    unrealized_uah = models.DecimalField(max_digits=18, decimal_places=2)


class CashDebt(models.Model):
    DIRECTION_CHOICES = (
        ("owed_to_us", "Нам должны"),
        ("we_owe", "Мы должны"),
    )

    customer_name = models.CharField(max_length=150, verbose_name="Клиент")
    direction = models.CharField(
        max_length=20,
        choices=DIRECTION_CHOICES,
        verbose_name="Направление",
    )
    amount = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        verbose_name="Сумма",
    )
    currency = models.ForeignKey(
        Currency,
        on_delete=models.PROTECT,
        related_name="cash_debts",
        verbose_name="Валюта",
    )
    comment = models.TextField(blank=True, verbose_name="Комментарий")
    shift = models.ForeignKey(
        Shift,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="debts",
        verbose_name="Смена",
    )
    node = models.ForeignKey(
        CashNode,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="debts",
        verbose_name="Касса возникновения",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_cash_debts",
        verbose_name="Создал",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Создан")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Долг"
        verbose_name_plural = "Долги"

    def __str__(self):
        return f"{self.customer_name} — {self.amount} {self.currency}"


class CashDebtPayment(models.Model):
    debt = models.ForeignKey(
        CashDebt,
        on_delete=models.PROTECT,
        related_name="payments",
        verbose_name="Долг",
    )
    amount = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        verbose_name="Сумма погашения",
    )
    shift = models.ForeignKey(
        Shift,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="debt_payments",
        verbose_name="Смена погашения",
    )
    node = models.ForeignKey(
        CashNode,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="debt_payments",
        verbose_name="Касса погашения",
    )
    paid_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="paid_cash_debts",
        verbose_name="Погасил",
    )
    comment = models.TextField(blank=True, verbose_name="Комментарий")
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name="Дата погашения")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Погашение долга"
        verbose_name_plural = "История погашений"

    def __str__(self):
        return f"{self.debt} — {self.amount}"


class OwnerCompany(models.Model):
    """Место, где у собственника лежат деньги: Монобанк, Приват и т.д."""
    name = models.CharField("Компания", max_length=64, unique=True)
    is_active = models.BooleanField("Активна", default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Компания собственника"
        verbose_name_plural = "Компании собственника"

    def __str__(self):
        return self.name


class OwnerAccount(models.Model):
    """Валютный субсчёт внутри компании: Монобанк UAH, Монобанк USD."""
    company = models.ForeignKey(OwnerCompany, on_delete=models.PROTECT,
                                related_name="accounts")
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT,
                                 related_name="owner_accounts")

    class Meta:
        unique_together = ("company", "currency")
        ordering = ["company__name", "currency__sort_order"]
        verbose_name = "Валютный счёт собственника"
        verbose_name_plural = "Валютные счета собственника"

    def __str__(self):
        return f"{self.company.name} {self.currency.code.upper()}"


class OwnerOperation(models.Model):
    KIND_CHOICES = (
        ("expense", "Расход компании"),
        ("deal_adjustment", "Корректировка сделки"),
    )
    STATUS_CHOICES = (
        ("draft", "Черновик"),
        ("posted", "Проведена"),
        ("cancelled", "Отменена"),
    )

    account = models.ForeignKey(OwnerAccount, on_delete=models.PROTECT,
                                related_name="operations")
    kind = models.CharField("Вид", max_length=20, choices=KIND_CHOICES)
    # сумма в валюте счёта
    amount = models.DecimalField("Сумма", max_digits=18, decimal_places=2)
    comment = models.CharField("Комментарий", max_length=255)
    related_order = models.ForeignKey(
        "WholesaleOrder", null=True, blank=True, on_delete=models.PROTECT,
        related_name="owner_adjustments", verbose_name="Сделка")
    status = models.CharField("Статус", max_length=10,
                              choices=STATUS_CHOICES, default="draft")

    created_by = models.ForeignKey(User, null=True, blank=True,
                                   on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    posted_by = models.ForeignKey(User, null=True, blank=True,
                                  on_delete=models.PROTECT, related_name="+")
    posted_at = models.DateTimeField(null=True, blank=True)
    posted_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Операция с личным счётом"
        verbose_name_plural = "Операции с личным счётом"

    def clean(self):
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({"amount": "Сумма должна быть больше нуля"})
        if not (self.comment or "").strip():
            raise ValidationError({"comment": "Комментарий обязателен"})
        if self.kind == "deal_adjustment" and not self.related_order_id:
            raise ValidationError({"related_order": "Укажите сделку"})

    def __str__(self):
        return f"#{self.pk} {self.get_kind_display()} {self.amount} {self.account}"


class FxLot(models.Model):
    """Партия валюты для FIFO. holder=company — деньги компании,
    holder=owner — деньги на личных счетах собственника (с owner_account)."""
    HOLDERS = (("company", "Компания"), ("owner", "Собственник"))

    currency = models.ForeignKey(Currency, on_delete=models.PROTECT,
                                 related_name="fx_lots")
    holder = models.CharField(
        max_length=10, choices=HOLDERS, default="company")
    owner_account = models.ForeignKey(OwnerAccount, null=True, blank=True,
                                      on_delete=models.PROTECT, related_name="lots")
    source_order = models.ForeignKey("WholesaleOrder", null=True, blank=True,
                                     on_delete=models.PROTECT,
                                     related_name="lots_created")
    source_owner_operation = models.ForeignKey(
        OwnerOperation, null=True, blank=True, on_delete=models.PROTECT,
        related_name="lots_created")
    opened_at = models.DateTimeField()
    qty_initial = models.DecimalField(max_digits=18, decimal_places=4)
    qty_left = models.DecimalField(max_digits=18, decimal_places=4)
    unit_cost_uah = models.DecimalField(max_digits=18, decimal_places=6)
    is_opening = models.BooleanField(default=False)

    class Meta:
        ordering = ["opened_at", "id"]
        indexes = [models.Index(fields=["currency", "holder", "qty_left"])]


class LotConsumption(models.Model):
    """Какой лот был списан какой операцией (ордер или личная операция собственника)."""
    lot = models.ForeignKey(FxLot, on_delete=models.PROTECT,
                            related_name="consumptions")
    order = models.ForeignKey("WholesaleOrder", null=True, blank=True,
                              on_delete=models.PROTECT,
                              related_name="lot_consumptions")
    owner_operation = models.ForeignKey(OwnerOperation, null=True, blank=True,
                                        on_delete=models.PROTECT,
                                        related_name="lot_consumptions")
    qty = models.DecimalField(max_digits=18, decimal_places=4)
    cost_uah = models.DecimalField(max_digits=18, decimal_places=4)


class ProfitEntry(models.Model):
    """Журнал прибыли: сюда пишется P&L. Суммы в базовой валюте + зафиксированный UAH."""
    STREAMS = (
        ("spread_cash", "Спред: наличные"),
        ("cross", "Кросс-курсы"),
        ("manager_deal", "Сделки менеджеров"),
        ("exchange", "Обмен"),
        ("fee", "Комиссии"),
        ("expense", "Расходы кассы"),
        ("opex", "Расходы компании (личный счёт)"),
        ("other_income", "Прочие доходы"),
        ("revaluation", "Переоценка: компания"),
        ("revaluation_owner", "Переоценка: счёт собственника"),
        ("adjustment", "Корректировка"),
    )

    date = models.DateField()
    stream = models.CharField(max_length=24, choices=STREAMS)
    point = models.ForeignKey(Exchanger, null=True, blank=True,
                              on_delete=models.PROTECT)
    currency = models.ForeignKey(Currency, null=True, blank=True,
                                 on_delete=models.PROTECT)
    order = models.ForeignKey("WholesaleOrder", null=True, blank=True,
                              on_delete=models.PROTECT,
                              related_name="profit_entries")
    owner_operation = models.ForeignKey(OwnerOperation, null=True, blank=True,
                                        on_delete=models.PROTECT,
                                        related_name="profit_entries")
    reversal_of = models.ForeignKey("self", null=True, blank=True,
                                    on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    amount_uah = models.DecimalField(max_digits=18, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Запись прибыли"
        verbose_name_plural = "Журнал прибыли"
