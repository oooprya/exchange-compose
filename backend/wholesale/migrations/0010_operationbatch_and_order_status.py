from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("wholesale", "0009_add_boss_staff_role"),
    ]

    operations = [
        migrations.CreateModel(
            name="OperationBatch",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("status", models.CharField(choices=[("draft", "Предварительный"), ("active", "Активный"), ("cancelled", "Отменён")], default="draft", max_length=10)),
                ("source_text", models.TextField(blank=True)),
                ("telegram_chat_id", models.CharField(blank=True, max_length=32)),
                ("telegram_message_id", models.CharField(blank=True, max_length=32)),
                ("confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("confirmed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="confirmed_operation_batches", to="wholesale.staffprofile")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="operation_batches", to="wholesale.staffprofile")),
            ],
            options={"ordering": ["-created_at"], "verbose_name": "Заказ из нескольких операций", "verbose_name_plural": "Заказы из нескольких операций"},
        ),
        migrations.AddField(
            model_name="wholesaleorder",
            name="batch",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="positions", to="wholesale.operationbatch"),
        ),
        migrations.AddField(
            model_name="wholesaleorder",
            name="status",
            field=models.CharField(choices=[("draft", "Предварительный"), ("active", "Активный"), ("cancelled", "Отменён")], default="active", max_length=10),
        ),
    ]
