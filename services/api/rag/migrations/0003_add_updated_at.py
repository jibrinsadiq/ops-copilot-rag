from django.db import migrations

class Migration(migrations.Migration):
    dependencies = [
        ("rag", "0002_option_b_upgrade"),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
            ALTER TABLE rag_document
            ADD COLUMN IF NOT EXISTS updated_at timestamptz;
            UPDATE rag_document SET updated_at = NOW() WHERE updated_at IS NULL;
            ALTER TABLE rag_document ALTER COLUMN updated_at SET NOT NULL;
            """,
            reverse_sql="""
            ALTER TABLE rag_document
            DROP COLUMN IF EXISTS updated_at;
            """,
        ),
    ]
