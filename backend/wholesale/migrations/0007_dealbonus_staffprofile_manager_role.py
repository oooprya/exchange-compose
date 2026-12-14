from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("wholesale", "0006_alter_cashnode_options_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="staffprofile",
            name="role",
            field=models.CharField(
                choices=[
                    ("cashier", "Кассир"),
                    ("collector", "Инкассатор"),
                    ("manager", "Менеджер"),
                    ("senior", "Старший"),
                ],
                max_length=20,
            ),
        ),
        migrations.CreateModel(
            name="DealBonus",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("deal_type", models.CharField(choices=[("cold", "Холодная"), ("hot", "Горячая")], max_length=10)),
                ("status", models.CharField(choices=[("draft", "Черновик"), ("pending", "На проверке"), ("approved", "Утверждено"), ("rejected", "На исправлении")], default="pending", max_length=10)),
                ("margin_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("bonus_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("review_comment", models.TextField(blank=True)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("manager", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="deal_bonuses", to="wholesale.staffprofile", verbose_name="Менеджер")),
                ("order", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="deal_bonus", to="wholesale.wholesaleorder")),
                ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="reviewed_deal_bonuses", to="wholesale.staffprofile")),
            ],
            options={"ordering": ["-created_at"], "verbose_name": "Бонус по сделке", "verbose_name_plural": "Бонусы по сделкам"},
        ),
    ]
