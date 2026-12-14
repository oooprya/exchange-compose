from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True
    dependencies = [("wholesale", "0012_remove_bonus_models")]
    operations = [migrations.SeparateDatabaseAndState(
        database_operations=[],
        state_operations=[
            migrations.CreateModel(
                name="DealBonus",
                fields=[
                    ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                    ("deal_type", models.CharField(choices=[("cold", "Холодная"), ("hot", "Горячая")], max_length=10)),
                    ("status", models.CharField(choices=[("draft", "Черновик"), ("pending", "На проверке"), ("approved", "Утверждено"), ("rejected", "На исправлении")], default="pending", max_length=10)),
                    ("margin_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                    ("bonus_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                    ("actual_profit", models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                    ("actual_margin_amount", models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                    ("actual_bonus_amount", models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                    ("is_finalized", models.BooleanField(default=False)),
                    ("finalized_at", models.DateTimeField(blank=True, null=True)),
                    ("review_comment", models.TextField(blank=True)),
                    ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                    ("created_at", models.DateTimeField(auto_now_add=True)),
                    ("updated_at", models.DateTimeField(auto_now=True)),
                    ("manager", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="deal_bonuses", to="wholesale.staffprofile", verbose_name="Менеджер")),
                    ("order", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="deal_bonus", to="wholesale.wholesaleorder")),
                    ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="reviewed_deal_bonuses", to="wholesale.staffprofile")),
                ],
                options={"db_table": "wholesale_dealbonus", "ordering": ["-created_at"], "verbose_name": "Бонус по сделке", "verbose_name_plural": "Бонусы по сделкам"},
            ),
            migrations.CreateModel(
                name="BonusMonthClose",
                fields=[
                    ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                    ("year", models.PositiveIntegerField()),
                    ("month", models.PositiveSmallIntegerField()),
                    ("deal_count", models.PositiveIntegerField(default=0)),
                    ("preliminary_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                    ("actual_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                    ("final_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                    ("closed_at", models.DateTimeField(auto_now_add=True)),
                    ("closed_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="closed_bonus_months", to="wholesale.staffprofile")),
                    ("manager", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="bonus_month_closes", to="wholesale.staffprofile")),
                ],
                options={"db_table": "wholesale_bonusmonthclose", "verbose_name": "Закрытие месячного бонуса", "verbose_name_plural": "Закрытия месячных бонусов", "ordering": ["-year", "-month", "manager"]},
            ),
            migrations.AddConstraint(
                model_name="bonusmonthclose",
                constraint=models.UniqueConstraint(fields=("manager", "year", "month"), name="unique_bonus_month_close"),
            ),
        ],
    )]