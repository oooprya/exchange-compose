from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('wholesale', '0015_alter_cashmovement_movement_type'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='CashDebt',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('customer_name', models.CharField(max_length=150, verbose_name='Клиент')),
                        ('direction', models.CharField(choices=[('owed_to_us', 'Нам должны'), ('we_owe', 'Мы должны')], max_length=20, verbose_name='Направление')),
                        ('amount', models.DecimalField(decimal_places=2, max_digits=18, verbose_name='Сумма')),
                        ('comment', models.TextField(blank=True, verbose_name='Комментарий')),
                        ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Создан')),
                        ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_cash_debts', to=settings.AUTH_USER_MODEL, verbose_name='Создал')),
                        ('currency', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='cash_debts', to='currency.currency', verbose_name='Валюта')),
                        ('node', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='debts', to='wholesale.cashnode', verbose_name='Касса возникновения')),
                        ('shift', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='debts', to='wholesale.shift', verbose_name='Смена')),
                    ],
                    options={'verbose_name': 'Долг', 'verbose_name_plural': 'Долги', 'ordering': ['-created_at']},
                ),
                migrations.CreateModel(
                    name='CashDebtPayment',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('amount', models.DecimalField(decimal_places=2, max_digits=18, verbose_name='Сумма погашения')),
                        ('comment', models.TextField(blank=True, verbose_name='Комментарий')),
                        ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Дата погашения')),
                        ('debt', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payments', to='wholesale.cashdebt', verbose_name='Долг')),
                        ('node', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='debt_payments', to='wholesale.cashnode', verbose_name='Касса погашения')),
                        ('paid_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='paid_cash_debts', to=settings.AUTH_USER_MODEL, verbose_name='Погасил')),
                        ('shift', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='debt_payments', to='wholesale.shift', verbose_name='Смена погашения')),
                    ],
                    options={'verbose_name': 'Погашение долга', 'verbose_name_plural': 'История погашений', 'ordering': ['-created_at']},
                ),
            ],
        ),
    ]
