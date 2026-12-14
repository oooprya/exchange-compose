import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("wholesale", "0012_remove_bonus_models"),
    ]

    operations = [
        migrations.AddField(
            model_name="cashnode",
            name="telegram_group_id",
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.AddField(
            model_name="staffprofile",
            name="telegram_user_id",
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.CreateModel(
            name="ManagerRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("order_type", models.CharField(choices=[("buy", "Покупка"), ("sell", "Продажа"), ("exchange", "Обмен")], max_length=10)),
                ("amount_currency", models.DecimalField(decimal_places=2, max_digits=18)),
                ("actual_amount_currency", models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                ("rate", models.DecimalField(decimal_places=4, max_digits=12)),
                ("comment", models.TextField(blank=True)),
                ("source_text", models.TextField(blank=True)),
                ("telegram_message_id", models.CharField(blank=True, max_length=32)),
                ("status", models.CharField(choices=[("pending", "Ожидает проведения"), ("completed", "Выполнена"), ("no_show", "Неявка"), ("cancelled", "Отменена")], default="pending", max_length=10)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("claimed_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("cashier", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="cashier_manager_requests", to="wholesale.staffprofile")),
                ("closed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="closed_manager_requests", to="wholesale.staffprofile")),
                ("currency", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="currency.currency")),
                ("manager", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manager_requests", to="wholesale.staffprofile")),
                ("node", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manager_requests", to="wholesale.cashnode")),
                ("target_currency", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manager_request_targets", to="currency.currency")),
                ("wholesale_order", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manager_request", to="wholesale.wholesaleorder")),
            ],
            options={
                "ordering": ["-created_at"],
                "verbose_name": "Заявка менеджера",
                "verbose_name_plural": "Заявки менеджеров",
            },
        ),
        migrations.AddConstraint(
            model_name="cashnode",
            constraint=models.UniqueConstraint(condition=~models.Q(telegram_group_id=""), fields=("telegram_group_id",), name="unique_cash_node_telegram_group"),
        ),
        migrations.AddConstraint(
            model_name="staffprofile",
            constraint=models.UniqueConstraint(condition=~models.Q(telegram_user_id=""), fields=("telegram_user_id",), name="unique_staff_telegram_user"),
        ),
    ]