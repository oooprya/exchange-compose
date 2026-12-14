from django.db import models

from bonuses.choices import DEAL_TYPE_CHOICES, STATUS_CHOICES


class DealBonus(models.Model):
    DEAL_TYPES = DEAL_TYPE_CHOICES
    STATUSES = STATUS_CHOICES

    order = models.OneToOneField(
        "wholesale.WholesaleOrder", on_delete=models.CASCADE, related_name="deal_bonus"
    )
    manager = models.ForeignKey(
        "wholesale.StaffProfile", on_delete=models.PROTECT,
        related_name="deal_bonuses", verbose_name="Менеджер",
    )
    deal_type = models.CharField(max_length=10, choices=DEAL_TYPE_CHOICES)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="pending")
    margin_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    bonus_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    actual_profit = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    actual_margin_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    actual_bonus_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    is_finalized = models.BooleanField(default=False)
    finalized_at = models.DateTimeField(null=True, blank=True)
    review_comment = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        "wholesale.StaffProfile", null=True, blank=True, on_delete=models.PROTECT,
        related_name="reviewed_deal_bonuses",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "wholesale_dealbonus"
        ordering = ["-created_at"]
        verbose_name = "Бонус по сделке"
        verbose_name_plural = "Бонусы по сделкам"

    def __str__(self):
        return f"#{self.order_id}: {self.get_deal_type_display()} - {self.bonus_amount}"


class BonusMonthClose(models.Model):
    manager = models.ForeignKey(
        "wholesale.StaffProfile", on_delete=models.PROTECT,
        related_name="bonus_month_closes",
    )
    year = models.PositiveIntegerField()
    month = models.PositiveSmallIntegerField()
    deal_count = models.PositiveIntegerField(default=0)
    preliminary_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    actual_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    final_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    closed_by = models.ForeignKey(
        "wholesale.StaffProfile", on_delete=models.PROTECT,
        related_name="closed_bonus_months",
    )
    closed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "wholesale_bonusmonthclose"
        constraints = [models.UniqueConstraint(
            fields=["manager", "year", "month"], name="unique_bonus_month_close"
        )]
        ordering = ["-year", "-month", "manager"]
        verbose_name = "Закрытие месячного бонуса"
        verbose_name_plural = "Закрытия месячных бонусов"