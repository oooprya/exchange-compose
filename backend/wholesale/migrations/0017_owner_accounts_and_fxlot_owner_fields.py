import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("currency", "0001_initial"),
        ("wholesale", "0016_cashdebt_cashdebtpayment_state"),
    ]

    operations = [
        migrations.CreateModel(
            name="OwnerCompany",
            fields=[
                ("id", models.BigAutoField(auto_created=True,
                 primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=64,
                 unique=True, verbose_name="Компания")),
                ("is_active", models.BooleanField(
                    default=True, verbose_name="Активна")),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="OwnerAccount",
            fields=[
                ("id", models.BigAutoField(auto_created=True,
                 primary_key=True, serialize=False, verbose_name="ID")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                 related_name="accounts", to="wholesale.ownercompany")),
                ("currency", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                 related_name="owner_accounts", to="currency.currency")),
            ],
            options={"unique_together": {("company", "currency")}, "ordering": [
                "company__name", "currency__sort_order"]},
        ),
        migrations.CreateModel(
            name="OwnerOperation",
            fields=[
                ("id", models.BigAutoField(auto_created=True,
                 primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[("expense", "Расход компании"), (
                    "deal_adjustment", "Корректировка сделки")], max_length=20, verbose_name="Вид")),
                ("amount", models.DecimalField(
                    decimal_places=2, max_digits=18, verbose_name="Сумма")),
                ("comment", models.CharField(
                    max_length=255, verbose_name="Комментарий")),
                ("status", models.CharField(choices=[("draft", "Черновик"), ("posted", "Проведена"), (
                    "cancelled", "Отменена")], default="draft", max_length=10)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("posted_at", models.DateTimeField(blank=True, null=True)),
                ("posted_date", models.DateField(blank=True, null=True)),
                ("account", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                 related_name="operations", to="wholesale.owneraccount")),
                ("created_by", models.ForeignKey(blank=True, null=True,
                 on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("posted_by", models.ForeignKey(blank=True, null=True,
                 on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("related_order", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                 related_name="owner_adjustments", to="wholesale.wholesaleorder")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddField(
            model_name="fxlot",
            name="owner_account",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="lots", to="wholesale.owneraccount"),
        ),
        migrations.AddField(
            model_name="fxlot",
            name="source_owner_operation",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="lots_created", to="wholesale.owneroperation"),
        ),
        migrations.AddField(
            model_name="lotconsumption",
            name="owner_operation",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="lot_consumptions", to="wholesale.owneroperation"),
        ),
        migrations.AlterField(
            model_name="lotconsumption",
            name="order",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="lot_consumptions", to="wholesale.wholesaleorder"),
        ),
        migrations.AddField(
            model_name="profitentry",
            name="owner_operation",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="profit_entries", to="wholesale.owneroperation"),
        ),
    ]
