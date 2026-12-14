from decimal import Decimal
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("wholesale", "0010_operationbatch_and_order_status"),
    ]

    operations = [
        migrations.CreateModel(
            name="ManagerOrder",
            fields=[
                ("id", models.BigAutoField(auto_created=True,
                 primary_key=True, serialize=False, verbose_name="ID")),
                ("status", models.CharField(choices=[("draft", "Предварительный"), (
                    "active", "Активный"), ("cancelled", "Отменён")], default="draft", max_length=10)),
                ("source_text", models.TextField(blank=True)),
                ("telegram_chat_id", models.CharField(blank=True, max_length=32)),
                ("telegram_message_id", models.CharField(blank=True, max_length=32)),
                ("telegram_group_id", models.CharField(blank=True, max_length=32)),
                ("confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("confirmed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                 related_name="confirmed_manager_orders", to="wholesale.staffprofile")),
                ("manager", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                 related_name="manager_orders", to="wholesale.staffprofile")),
            ],
            options={"ordering": ["-created_at"], "verbose_name": "Заказ менеджера",
                     "verbose_name_plural": "Заказы менеджеров"},
        ),
        migrations.CreateModel(
            name="ManagerOrderItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True,
                 primary_key=True, serialize=False, verbose_name="ID")),
                ("order_type", models.CharField(choices=[
                 ("buy", "Купить"), ("sell", "Продать"), ("exchange", "Обмен")], max_length=10)),
                ("amount_currency", models.DecimalField(
                    decimal_places=2, max_digits=18)),
                ("rate", models.DecimalField(decimal_places=4, max_digits=12)),
                ("amount_base", models.DecimalField(
                    decimal_places=2, max_digits=18)),
                ("bonus_percent", models.DecimalField(choices=[(Decimal("5.00"), "5%"), (Decimal(
                    "10.00"), "10%")], decimal_places=2, default=Decimal("5.00"), max_digits=5)),
                ("comment", models.TextField(blank=True)),
                ("currency", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, to="currency.currency")),
                ("manager_order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                 related_name="items", to="wholesale.managerorder")),
                ("target_currency", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                 related_name="manager_order_targets", to="currency.currency")),
                ("wholesale_order", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                 related_name="manager_order_items", to="wholesale.wholesaleorder")),
            ],
            options={"ordering": ["id"], "verbose_name": "Позиция заказа менеджера",
                     "verbose_name_plural": "Позиции заказов менеджеров"},
        ),
    ]
