from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("wholesale", "0018_alter_profitentry_point_to_exchanger"),
    ]

    operations = [
        migrations.AddField(
            model_name="wholesaleorder",
            name="client_fee",
            field=models.DecimalField(
                decimal_places=2,
                default=0,
                max_digits=18,
                verbose_name="Комиссия с клиента",
            ),
        ),
    ]
