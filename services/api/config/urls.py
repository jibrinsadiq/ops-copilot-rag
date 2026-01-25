# services/api/config/urls.py
from django.urls import path, include
from django.views.generic import TemplateView
from django.http import JsonResponse
from django.db.models import Max, Count

# USE THE API-LAYER VIEWS (services.api.rag.views), not rag.views
from services.api.rag import views as rag_views

# --- Optional warm-ups (non-fatal if missing) ---
try:
    # Warm embedder once
    rag_views._get_embedder()
    # Warm reranker & QA if present
    from services.api.rag.rerank import _reranker  # noqa: F401
    from services.api.rag.extractive_qa import _qa  # noqa: F401
except Exception:
    pass


def documents_list(request):
    """
    GET /api/documents/list
    Returns up to 50 most-recent documents with lightweight progress info.
    """
    from services.api.rag.models import Document, Chunk

    docs = list(Document.objects.all().order_by("-id")[:50])

    counts = (
        Chunk.objects.values("document_id")
        .annotate(total=Count("id"), max_page=Max("page"))
    )
    count_map = {c["document_id"]: c for c in counts}

    # If you store per-chunk status="EMBEDDED", expose embedded counts; else zero.
    try:
        embedded_counts = (
            Chunk.objects.filter(status="EMBEDDED")
            .values("document_id").annotate(embedded=Count("id"))
        )
        embedded_map = {c["document_id"]: c["embedded"] for c in embedded_counts}
    except Exception:
        embedded_map = {}

    out = []
    for d in docs:
        meta = count_map.get(d.id, {"total": 0, "max_page": 0})
        out.append({
            "id": d.id,
            "title": getattr(d, "title", f"Document {d.id}"),
            "status": getattr(d, "status", None),
            "total_chunks": int(meta.get("total") or 0),
            "embedded_chunks": int(embedded_map.get(d.id, 0)),
            "max_page": int(meta.get("max_page") or 0),
            "created_at": getattr(d, "created_at", None).isoformat()
                          if getattr(d, "created_at", None) else None,
        })
    return JsonResponse({"documents": out})


urlpatterns = [
    # --- RAG API ---
    path("api/ask/", rag_views.ask, name="api_ask"),
    path("api/metrics/summary", rag_views.metrics_summary, name="metrics"),

    # Legacy dev upload (blocking ingest via management command)
    path("api/ingest/upload", rag_views.upload_and_ingest, name="upload_ingest"),

    # Explicit ingest start (older flow)
    path("api/ingest/start/", rag_views.ingest_start, name="ingest_start"),

    # Accept both with and without trailing slash to match the UI
    path("api/ingest/status", rag_views.ingest_status, name="ingest_status_no_slash"),
    path("api/ingest/status/", rag_views.ingest_status, name="ingest_status"),

    # NEW: single-shot upload -> ingest+index (async)
    path("api/rag/upload", rag_views.upload_and_index, name="rag_upload_and_index"),
    path("api/rag/upload/", rag_views.upload_and_index, name="rag_upload_and_index_slash"),

    # NEW: unified status (document + optional Celery task_id)
    path("api/rag/status", rag_views.index_status, name="rag_index_status_no_slash"),
    path("api/rag/status/", rag_views.index_status, name="rag_index_status"),

    # NEW: documents list for UI dropdowns
    path("api/documents/list", documents_list, name="documents_list"),

    # --- UI ---
    path("ui/ask/", TemplateView.as_view(template_name="ask.html"), name="ui_ask"),
]
