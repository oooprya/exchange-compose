from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("wholesale", "0007_dealbonus_staffprofile_manager_role"),
    ]

    operations = [
        migrations.AddField(
            model_name="dealbonus",
            name="actual_profit",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True),
        ),
        migrations.AddField(
            model_name="dealbonus",
            name="actual_margin_amount",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True),
        ),
        migrations.AddField(
            model_name="dealbonus",
            name="actual_bonus_amount",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True),
        ),
        migrations.AddField(
            model_name="dealbonus",
            name="is_finalized",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="dealbonus",
            name="finalized_at",
            field=models.DateTimeField(blank=True, null=True),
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
            options={
                "verbose_name": "Закрытие месячного бонуса",
                "verbose_name_plural": "Закрытия месячных бонусов",
                "ordering": ["-year", "-month", "manager"],
            },
        ),
        migrations.AddConstraint(
            model_name="bonusmonthclose",
            constraint=models.UniqueConstraint(fields=("manager", "year", "month"), name="unique_bonus_month_close"),
        ),
    ]
