# services/api/rag/management/commands/ingest_texts.py
import pathlib
from django.core.management.base import BaseCommand, CommandError

# ✅ import from the app path
from services.api.rag.models import Document, Chunk


def _chunk_text(s: str, max_chars: int = 1200, overlap: int = 120):
    s = s.replace("\r\n", "\n").strip()
    if len(s) <= max_chars:
        yield s
        return
    start = 0
    while start < len(s):
        end = min(len(s), start + max_chars)
        yield s[start:end]
        start = max(0, end - overlap)


class Command(BaseCommand):
    help = "Ingest .txt files from a folder into Document/Chunk"

    def add_arguments(self, parser):
        parser.add_argument("folder", type=str, help="Folder containing .txt files")
        parser.add_argument("--doc-version", dest="doc_version", type=str, default=None)

    def handle(self, *args, **opts):
        folder = pathlib.Path(opts["folder"])
        if not folder.exists():
            raise CommandError(f"Folder not found: {folder}")

        files = list(folder.glob("*.txt"))
        if not files:
            self.stdout.write(self.style.WARNING("No .txt files found"))
            return

        for fp in files:
            text = fp.read_text(encoding="utf-8", errors="ignore")
            # Strip BOM if present
            if text.startswith("\ufeff"):
                text = text.lstrip("\ufeff")

            title = fp.stem.replace("_", " ").title()

            # Option B fields
            doc, _ = Document.objects.get_or_create(
                title=title,
                defaults={
                    "source_path": str(fp),
                    "version": opts["doc_version"],
                    "mime": "text/plain",
                    "status": "INGESTING",
                },
            )

            # Clear old chunks (re-ingestion)
            doc.chunks.all().delete()

            for i, piece in enumerate(_chunk_text(text)):
                Chunk.objects.create(
                    document=doc,
                    section=f"{title} – Part {i+1}",
                    page=None,
                    text=piece,
                    token_count=len(piece.split()),
                )

            # Handy roll-up
            doc.chunks_count = doc.chunks.count()
            doc.status = "INDEXING"
            doc.save(update_fields=["chunks_count", "status", "updated_at"])

            self.stdout.write(
                self.style.SUCCESS(f"Ingested {fp.name} → {doc.chunks_count} chunks")
            )
