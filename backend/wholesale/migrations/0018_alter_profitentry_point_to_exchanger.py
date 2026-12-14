import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("currency", "0001_initial"),
        ("wholesale", "0017_owner_accounts_and_fxlot_owner_fields"),
    ]

    operations = [
        migrations.RunPython(
            code=lambda apps, schema_editor: schema_editor.execute("""
                UPDATE wholesale_profitentry AS profit
                SET point_id = node.exchange_point_id
                FROM wholesale_cashnode AS node
                WHERE profit.point_id = node.id
                  AND node.exchange_point_id IS NOT NULL;

                UPDATE wholesale_profitentry AS profit
                SET point_id = NULL
                WHERE profit.point_id IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM currency_exchanger AS exchanger
                      WHERE exchanger.id = profit.point_id
                  );
            """),
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name="profitentry",
            name="point",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                to="currency.exchanger",
            ),
        ),
    ]
