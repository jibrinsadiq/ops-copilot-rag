# services/api/rag/management/commands/ingest_path.py
import pathlib
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

# ✅ use the app’s real module path (Option B app)
from services.api.rag.models import Document, Chunk

from services.api.rag.ingest_utils import (
    read_text_file, read_pdf_file, chunk_text_by_sentences,
    sha256_of_text, guess_mime
)
from fastembed import TextEmbedding

EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


class Command(BaseCommand):
    help = "Ingest .txt/.md/.pdf from a file or folder. Computes chunks and embeddings."

    def add_arguments(self, parser):
        parser.add_argument("path", type=str, help="File or folder")
        parser.add_argument("--doc-version", dest="doc_version", type=str, default=None)
        parser.add_argument("--force", action="store_true", help="Reingest even if checksum unchanged")

    def handle(self, *args, **opts):
        base = pathlib.Path(opts["path"])
        if not base.exists():
            raise CommandError(f"Not found: {base}")

        # Gather files (non-recursive; change to rglob if you want recursion)
        files = []
        if base.is_file():
            files = [base]
        else:
            for ext in ("*.txt", "*.md", "*.pdf"):
                files.extend(base.glob(ext))

        if not files:
            self.stdout.write(self.style.WARNING("No supported files found"))
            return

        embedder = TextEmbedding(model_name=EMBED_MODEL)

        for fp in sorted(files):
            mime = guess_mime(fp)
            title = fp.stem.replace("_", " ").title()

            # --- Load text (PDF: list of page texts; text files: single page) ---
            if mime == "application/pdf":
                page_texts, num_pages = read_pdf_file(fp)  # (list[str], int)
                full_text = "\n\n".join(page_texts)
            else:
                full_text, num_pages = read_text_file(fp), None
                page_texts = [full_text]

            if not (full_text or "").strip():
                self.stdout.write(self.style.WARNING(f"Empty text: {fp.name}"))
                continue

            checksum = sha256_of_text(full_text)  # we’ll save in both checksum + sha256
            sha256 = checksum

            # --- Upsert Document + metadata (Option B fields) ---
            doc, created = Document.objects.get_or_create(
                title=title,
                defaults={
                    "source_path": str(fp),
                    "version": opts["doc_version"],
                    "mime": mime,
                    "num_pages": num_pages,
                    "checksum": checksum,
                    "sha256": sha256,
                    "status": "INGESTING",
                },
            )

            # Skip if unchanged and not forced
            if (not created) and (doc.checksum == checksum) and (not opts["force"]) and doc.chunks.exists():
                self.stdout.write(self.style.NOTICE(f"Unchanged, skipped: {fp.name}"))
                continue

            # Update metadata if changed
            needs_update = (
                created
                or doc.checksum != checksum
                or doc.mime != mime
                or doc.num_pages != num_pages
                or doc.version != opts["doc_version"]
                or doc.source_path != str(fp)
            )
            if needs_update:
                doc.source_path = str(fp)
                doc.version = opts["doc_version"]
                doc.mime = mime
                doc.num_pages = num_pages
                doc.checksum = checksum
                doc.sha256 = sha256
                doc.status = "INGESTING"
                doc.save(update_fields=[
                    "source_path", "version", "mime", "num_pages",
                    "checksum", "sha256", "status", "updated_at"
                ])

            # --- Rebuild chunks ---
            doc.chunks.all().delete()

            created_chunks = 0
            batch_texts, batch_ids = [], []

            def _flush_batch():
                nonlocal batch_texts, batch_ids, created_chunks
                if not batch_texts:
                    return
                embs = list(embedder.embed(batch_texts))
                with connection.cursor() as cur:
                    for cid, vec in zip(batch_ids, embs):
                        vec_str = "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"
                        # ✅ do NOT touch `tsv` – it’s GENERATED ALWAYS from `text`
                        cur.execute("UPDATE rag_chunk SET embedding = %s::vector WHERE id = %s;", [vec_str, cid])
                created_chunks += len(batch_texts)
                batch_texts, batch_ids = [], []

            # Iterate pages; chunk by sentences; create rows with page set
            for page_idx, page_text in enumerate(page_texts, start=1):
                for piece in chunk_text_by_sentences(page_text, max_chars=1200, overlap=120):
                    with transaction.atomic():
                        ch = Chunk.objects.create(
                            document=doc,
                            section=f"{title} – Page {page_idx}" if mime == "application/pdf" else f"{title}",
                            page=page_idx if mime == "application/pdf" else None,
                            text=piece,
                            token_count=len(piece.split()),
                            status=None,  # will be set to EMBEDDED by the embedder if you use tasks
                        )
                    batch_texts.append(piece)
                    batch_ids.append(ch.id)
                    if len(batch_texts) >= 128:
                        _flush_batch()

            _flush_batch()

            # update doc status + chunks_count
            doc.status = "INDEXING"
            doc.chunks_count = doc.chunks.count()
            doc.save(update_fields=["status", "chunks_count", "updated_at"])

            self.stdout.write(self.style.SUCCESS(f"Ingested {fp.name} → {created_chunks} chunks"))
