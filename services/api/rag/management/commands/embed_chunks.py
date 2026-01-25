# services/api/rag/management/commands/compute_embeddings.py
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.models import F

from services.api.rag.models import Chunk

class Command(BaseCommand):
    help = "Compute embeddings for rag_chunk.text and store in embedding column"

    def add_arguments(self, parser):
        parser.add_argument(
            "--model",
            default="sentence-transformers/all-MiniLM-L6-v2",
            help="FastEmbed model name",
        )
        parser.add_argument(
            "--only-missing",
            action="store_true",
            help="Embed only chunks where embedding IS NULL",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Process at most N chunks (useful for testing)",
        )

    def handle(self, *args, **opts):
        from fastembed import TextEmbedding  # lazy import

        model = TextEmbedding(model_name=opts["model"])

        qs = Chunk.objects.values("id", "text").order_by("id")
        if opts["only-missing"]:
            qs = qs.filter(embedding__isnull=True)
        if opts["limit"]:
            qs = qs[: opts["limit"]]

        batch, ids = [], []
        count = 0

        def flush():
            nonlocal batch, ids, count
            if not batch:
                return
            embs = list(model.embed(batch))  # list[list[float]]
            with connection.cursor() as cur:
                for cid, vec in zip(ids, embs):
                    vec_str = "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"
                    # Write only the embedding (tsv is GENERATED ALWAYS)
                    cur.execute(
                        "UPDATE rag_chunk SET embedding = %s::vector WHERE id = %s;",
                        [vec_str, cid],
                    )
                    # Optionally mark as embedded if you keep a status field
                    try:
                        cur.execute(
                            "UPDATE rag_chunk SET status = 'EMBEDDED' WHERE id = %s;",
                            [cid],
                        )
                    except Exception:
                        # If there is no 'status' column, just ignore
                        pass
            count += len(batch)
            batch.clear()
            ids.clear()

        for row in qs.iterator(chunk_size=256):
            ids.append(row["id"])
            batch.append(row["text"] or "")
            if len(batch) >= 256:
                flush()
        flush()

        self.stdout.write(self.style.SUCCESS(f"Embedded {count} chunks"))
