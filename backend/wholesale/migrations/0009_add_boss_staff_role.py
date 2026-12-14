from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("wholesale", "0008_dealbonus_actual_bonus_month_close"),
    ]

    operations = [
        migrations.AlterField(
            model_name="staffprofile",
            name="role",
            field=models.CharField(
                choices=[
                    ("boss", "Босс"),
                    ("cashier", "Кассир"),
                    ("collector", "Инкассатор"),
                    ("manager", "Менеджер"),
                    ("senior", "Старший"),
                ],
                max_length=20,
                verbose_name="Роль",
            ),
        ),
    ]
