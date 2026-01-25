from django.db import migrations

# This migration makes sure `rag_chunk.tsv` is a *plain* column (not generated),
# backfills it, and creates a trigger to keep it updated whenever `text` changes.
FORWARDS_SQL = r"""
DO $$
DECLARE
  col_exists   boolean := false;
  is_generated boolean := false;
BEGIN
  -- Check if rag_chunk.tsv exists
  SELECT TRUE
    INTO col_exists
  FROM pg_attribute a
  JOIN pg_class c ON c.oid = a.attrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public'
    AND c.relname = 'rag_chunk'
    AND a.attname = 'tsv'
    AND a.attnum > 0
    AND NOT a.attisdropped;

  IF col_exists THEN
    -- If it exists, check if it is a STORED generated column
    SELECT (a.attgenerated = 's')
      INTO is_generated
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname = 'rag_chunk'
      AND a.attname = 'tsv';

    IF is_generated THEN
      -- Convert generated -> plain column by dropping the expression
      EXECUTE 'ALTER TABLE public.rag_chunk ALTER COLUMN tsv DROP EXPRESSION';
    END IF;
  ELSE
    -- No column: add it as a plain tsvector column
    EXECUTE 'ALTER TABLE public.rag_chunk ADD COLUMN tsv tsvector';
  END IF;
END
$$;

-- Backfill existing rows (safe to run repeatedly)
UPDATE rag_chunk SET tsv = to_tsvector('english', text);

-- Function to keep tsv updated
CREATE OR REPLACE FUNCTION rag_chunk_tsv_trigger() RETURNS trigger AS $$
BEGIN
  NEW.tsv := to_tsvector('english', NEW.text);
  RETURN NEW;
END
$$ LANGUAGE plpgsql;

-- (Re)create trigger
DROP TRIGGER IF EXISTS rag_chunk_tsv_update ON rag_chunk;

CREATE TRIGGER rag_chunk_tsv_update
BEFORE INSERT OR UPDATE OF text ON rag_chunk
FOR EACH ROW
EXECUTE FUNCTION rag_chunk_tsv_trigger();

-- Ensure GIN index exists
CREATE INDEX IF NOT EXISTS idx_rag_chunk_tsv ON rag_chunk USING GIN (tsv);
"""

# Rollback keeps the column and index (to avoid breaking queries),
# but removes trigger + function so you can re-run the forward safely.
BACKWARDS_SQL = r"""
DROP TRIGGER IF EXISTS rag_chunk_tsv_update ON rag_chunk;
DROP FUNCTION IF EXISTS rag_chunk_tsv_trigger();
"""

class Migration(migrations.Migration):

    dependencies = [
        ("rag", "0003_add_updated_at"),
    ]

    operations = [
        migrations.RunSQL(FORWARDS_SQL, reverse_sql=BACKWARDS_SQL),
    ]
