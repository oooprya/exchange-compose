from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("wholesale", "0011_managerorder_managerorderitem")]
    operations = [migrations.SeparateDatabaseAndState(
        database_operations=[],
        state_operations=[
            migrations.DeleteModel(name="DealBonus"),
            migrations.DeleteModel(name="BonusMonthClose"),
        ],
    )]