# services/api/rag/migrations/0001_initial.py
# Squashed initial migration: tables + pgvector + tsv + indexes
from django.db import migrations, models
import django.db.models.deletion
from pgvector.django import VectorField

class Migration(migrations.Migration):
    initial = True
    dependencies = []

    operations = [
        # 0) Ensure pgvector extension exists before we create a VectorField column
        migrations.RunSQL(
            "CREATE EXTENSION IF NOT EXISTS vector;",
            reverse_sql="",
        ),

        # 1) Core tables
        migrations.CreateModel(
            name="Document",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255)),
                ("source_path", models.CharField(max_length=500, blank=True, null=True)),
                ("version", models.CharField(max_length=50, blank=True, null=True)),
                ("mime_type", models.CharField(max_length=100, blank=True, null=True)),
                ("checksum", models.CharField(max_length=64, blank=True, null=True)),
                ("num_pages", models.IntegerField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"db_table": "rag_document"},
        ),

        migrations.CreateModel(
            name="QueryLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("query", models.TextField()),
                ("latency_ms", models.IntegerField(blank=True, null=True)),
                ("confidence", models.FloatField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"db_table": "rag_querylog"},
        ),

        migrations.CreateModel(
            name="Chunk",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("section", models.CharField(max_length=255, blank=True, null=True)),
                ("page", models.IntegerField(blank=True, null=True)),
                ("text", models.TextField()),
                ("token_count", models.IntegerField(blank=True, null=True)),
                # Matches your models.py exactly; requires extension above
                ("embedding", VectorField(dimensions=384, null=True)),
                ("status", models.CharField(max_length=16, blank=True, null=True)),
                ("document", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="chunks", to="rag.document")),
            ],
            options={"db_table": "rag_chunk"},
        ),

        # 2) Generated tsv column (not represented in models.py on purpose)
        migrations.RunSQL(
            """
            ALTER TABLE rag_chunk
            ADD COLUMN IF NOT EXISTS tsv tsvector
            GENERATED ALWAYS AS (to_tsvector('english', text)) STORED;
            """,
            """
            ALTER TABLE rag_chunk
            DROP COLUMN IF EXISTS tsv;
            """,
        ),

        # 3) GIN index for lexical search on that generated column
        migrations.RunSQL(
            """
            CREATE INDEX IF NOT EXISTS rag_chunk_tsv_gin
            ON rag_chunk USING GIN (tsv);
            """,
            """
            DROP INDEX IF EXISTS rag_chunk_tsv_gin;
            """,
        ),

        # 4) IVFFLAT index for vector search (cosine)
        #    NOTE: requires pgvector >= 0.5.0 and ANALYZE after sizable inserts.
        migrations.RunSQL(
            """
            CREATE INDEX IF NOT EXISTS rag_chunk_emb_ivfflat
            ON rag_chunk USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
            """,
            """
            DROP INDEX IF EXISTS rag_chunk_emb_ivfflat;
            """,
        ),
    ]
