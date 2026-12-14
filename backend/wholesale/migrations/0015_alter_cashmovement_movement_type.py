from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('wholesale', '0014_wholesaleorder_customer_name_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='cashmovement',
            name='movement_type',
            field=models.CharField(choices=[('in', 'Приход'), ('out', 'Расход'), ('debt_in', 'Погашение долга: приход'), ('debt_out', 'Долг: расход'), ('buy', '⬇ Покупка'), ('sell', '⬆ Продажа'), ('collect', 'Инкассация'), ('add', 'Подкрепление'), ('reversal', 'Сторно'), ('exchange', 'Обмен')], max_length=20),
        ),
    ]
