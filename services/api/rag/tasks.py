# services/api/rag/tasks.py
from __future__ import annotations

from typing import Iterable, List
from functools import lru_cache

from celery import shared_task, chord
from django.db import transaction
from django.db.models import Q

# Import models via the full package path used elsewhere in your project
from services.api.rag.models import Document, Chunk

# ---------- Embedder (CPU) ----------
@lru_cache(maxsize=1)
def _get_embedder():
    # Lightweight CPU embedder; matches your query-time model
    from fastembed import TextEmbedding
    return TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")


def _model_has_field(model, name: str) -> bool:
    return any(getattr(f, "name", None) == name for f in model._meta.get_fields())


# ===================== PUBLIC ENTRY (runs on 'ingest') =====================

@shared_task(bind=True, name="services.api.rag.tasks.ingest_document_task")
def ingest_document_task(self, document_id: int, batch_size: int = 64) -> dict:
    """
    Orchestrates embedding for all chunks in a Document:
      1) (optional) set Document.status='EMBEDDING'
      2) find chunks needing embeddings
      3) fan out batches to 'embed' queue
      4) run finalize_indexing on 'ingest' ONLY AFTER all batches complete
    """
    document_id = int(document_id)

    # 1) Mark document as EMBEDDING, if such a field exists
    try:
        with transaction.atomic():
            doc = Document.objects.select_for_update().get(pk=document_id)
            if _model_has_field(Document, "status"):
                doc.status = "EMBEDDING"
                doc.save(update_fields=["status"])
    except Document.DoesNotExist:
        return {"ok": False, "error": f"Document {document_id} not found"}

    # 2) Determine which chunks need embeddings
    qs = Chunk.objects.filter(document_id=document_id)
    # Needs embedding if vector is NULL OR status != EMBEDDED (when status exists)
    needs_q = Q(embedding__isnull=True)
    if _model_has_field(Chunk, "status"):
        needs_q |= ~Q(status="EMBEDDED") | Q(status__isnull=True)

    chunk_ids: List[int] = list(qs.filter(needs_q).order_by("id").values_list("id", flat=True))

    if not chunk_ids:
        # Nothing to do — finalize immediately so the UI shows READY
        finalize_indexing.apply_async(args=[document_id], queue="ingest")
        return {"ok": True, "document_id": document_id, "batches": 0, "chunks": 0}

    # 3) Build embed batch signatures routed to the 'embed' queue
    batches: List[List[int]] = [chunk_ids[i:i + batch_size] for i in range(0, len(chunk_ids), batch_size)]
    embed_sigs = [
        compute_embeddings_for_chunk_batch.s(document_id, batch).set(queue="embed")
        for batch in batches
    ]

    # 4) Chord: run finalize_indexing on 'ingest' AFTER all embed batches finish
    done_cb = finalize_indexing.s(document_id).set(queue="ingest")
    chord(embed_sigs, done_cb).apply_async(queue="ingest")

    return {"ok": True, "document_id": document_id, "batches": len(batches), "chunks": len(chunk_ids)}


# ===================== WORKER TASKS (run on 'embed') =====================

@shared_task(bind=True, name="services.api.rag.tasks.compute_embeddings_for_chunk_batch")
def compute_embeddings_for_chunk_batch(self, document_id: int, chunk_id_batch: Iterable[int]) -> dict:
    """
    Computes embeddings for a batch of Chunks on CPU and persists them.
    If Chunk.status exists, mark as 'EMBEDDED'.
    """
    ids = [int(i) for i in chunk_id_batch]
    if not ids:
        return {"ok": True, "updated": 0}

    # 1) Fetch the rows we need
    fields = ["id", "text"]
    if _model_has_field(Chunk, "status"):
        fields.append("status")
    chunks = list(Chunk.objects.filter(id__in=ids, document_id=document_id).only(*fields))

    if not chunks:
        return {"ok": True, "updated": 0}

    # 2) Compute vectors (FastEmbed returns a generator)
    embedder = _get_embedder()
    texts = [c.text or "" for c in chunks]
    vectors = list(embedder.embed(texts))  # each is an iterable[float]

    # 3) Persist (per-row to keep it simple and robust)
    updated = 0
    has_status = _model_has_field(Chunk, "status")
    for c, vec in zip(chunks, vectors):
        c.embedding = list(map(float, vec))
        update_fields = ["embedding"]
        if has_status:
            c.status = "EMBEDDED"
            update_fields.append("status")
        try:
            c.save(update_fields=update_fields)
            updated += 1
        except Exception:
            # continue with others
            continue

    return {"ok": True, "updated": updated}


@shared_task(bind=True, name="services.api.rag.tasks.finalize_indexing")
def finalize_indexing(self, _group_results: object, document_id: int) -> dict:
    """
    Called after all embed batches complete (via chord callback).
    If Document.status exists, set to 'READY' if all embedded, else 'EMBEDDING'.
    """
    try:
        with transaction.atomic():
            doc = Document.objects.select_for_update().get(pk=document_id)
            if _model_has_field(Document, "status"):
                total = Chunk.objects.filter(document_id=document_id).count()
                if _model_has_field(Chunk, "status"):
                    embedded = Chunk.objects.filter(document_id=document_id, status="EMBEDDED").count()
                else:
                    embedded = Chunk.objects.filter(document_id=document_id, embedding__isnull=False).count()

                doc.status = "READY" if total and embedded >= total else "EMBEDDING"
                doc.save(update_fields=["status"])
    except Document.DoesNotExist:
        return {"ok": False, "error": f"Document {document_id} not found"}

    return {"ok": True, "document_id": document_id}
