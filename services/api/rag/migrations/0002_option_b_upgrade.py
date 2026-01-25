from django.db import migrations

SQL = [
    # Ensure extensions
    "CREATE EXTENSION IF NOT EXISTS vector;",
    "CREATE EXTENSION IF NOT EXISTS pg_trgm;",

    # rag_document new columns (idempotent)
    "ALTER TABLE rag_document ADD COLUMN IF NOT EXISTS version varchar(50);",
    "ALTER TABLE rag_document ADD COLUMN IF NOT EXISTS mime varchar(100);",
    "ALTER TABLE rag_document ADD COLUMN IF NOT EXISTS sha256 varchar(64);",
    "ALTER TABLE rag_document ADD COLUMN IF NOT EXISTS status varchar(32);",
    "ALTER TABLE rag_document ADD COLUMN IF NOT EXISTS error_message text;",
    "ALTER TABLE rag_document ADD COLUMN IF NOT EXISTS uploaded_at timestamp with time zone;",
    "ALTER TABLE rag_document ADD COLUMN IF NOT EXISTS indexing_started_at timestamp with time zone;",
    "ALTER TABLE rag_document ADD COLUMN IF NOT EXISTS indexing_finished_at timestamp with time zone;",
    "ALTER TABLE rag_document ADD COLUMN IF NOT EXISTS chunks_count integer;",

    # rag_chunk: embedding column (plain), tsv column (generated), status
    "ALTER TABLE rag_chunk ADD COLUMN IF NOT EXISTS embedding vector(384);",
    # Add tsv only if missing, and make it a GENERATED ALWAYS column
    """
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'rag_chunk' AND column_name = 'tsv'
      ) THEN
        ALTER TABLE rag_chunk
          ADD COLUMN tsv tsvector
          GENERATED ALWAYS AS (to_tsvector('english', coalesce(text, '')))
          STORED;
      END IF;
    END$$;
    """,
    "ALTER TABLE rag_chunk ADD COLUMN IF NOT EXISTS status varchar(16);",

    # indexes (idempotent)
    "CREATE INDEX IF NOT EXISTS idx_rag_document_status ON rag_document (status);",
    "CREATE INDEX IF NOT EXISTS idx_rag_document_uploaded_at ON rag_document (uploaded_at);",
    "CREATE INDEX IF NOT EXISTS idx_rag_chunk_document_page ON rag_chunk (document_id, page);",
    "CREATE INDEX IF NOT EXISTS idx_rag_chunk_tsv ON rag_chunk USING GIN (tsv);",
]

class Migration(migrations.Migration):
    dependencies = [
        ("rag", "0001_initial"),
    ]

    operations = [migrations.RunSQL(sql, reverse_sql=migrations.RunSQL.noop) for sql in SQL]
