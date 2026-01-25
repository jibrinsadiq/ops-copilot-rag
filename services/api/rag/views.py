# services/api/rag/views.py
import json
import time
import pathlib
import logging
import re
import unicodedata
from functools import lru_cache

from django.core import management
from django.core.files.uploadedfile import UploadedFile
from django.db import connection
from django.http import JsonResponse, HttpResponseBadRequest, Http404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_GET

from .models import QueryLog, Document, Chunk
import hashlib
from django.utils import timezone
from celery.result import AsyncResult

import os
import urllib.request, urllib.error

from django.conf import settings



logger = logging.getLogger(__name__)


# NEW helper (put near your other helpers)
def _model_has_field(model, name: str) -> bool:
    return any(getattr(f, "name", None) == name for f in model._meta.get_fields())



# -------------------- Upload (inline ingestion for dev) --------------------
UPLOAD_DIR = pathlib.Path("/app/storage/uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

@csrf_exempt
def upload_and_ingest(request):
    if request.method != "POST":
        return HttpResponseBadRequest("POST with multipart/form-data")
    if "file" not in request.FILES:
        return HttpResponseBadRequest("No file field")

    uf: UploadedFile = request.FILES["file"]
    if not uf.name.lower().endswith((".txt", ".md", ".pdf")):
        return HttpResponseBadRequest("Only .txt, .md, .pdf supported")

    dest = UPLOAD_DIR / uf.name
    with open(dest, "wb") as f:
        for chunk in uf.chunks():
            f.write(chunk)

    # inline (blocking) for small files
    management.call_command("ingest_path", str(dest), doc_version="upload")
    return JsonResponse({"status": "ok", "filename": uf.name})


# -------------------- Embedding helper --------------------
@lru_cache(maxsize=1)
def _get_embedder():
    from fastembed import TextEmbedding
    return TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")

def _embed_query(q: str):
    model = _get_embedder()
    return list(model.embed([q]))[0]


# -------------------- Hybrid SQL search (fallback citations) --------------------
def _search_chunks_hybrid(query: str, limit: int = 5, w_lex: float = 0.5, w_vec: float = 0.5):
    qvec = _embed_query(query)
    qvec_str = "[" + ",".join(f"{float(x):.6f}" for x in qvec) + "]"  # pgvector literal

    sql = """
    WITH lex AS (
      SELECT c.id,
             ts_rank(c.tsv, websearch_to_tsquery('english', %s)) AS lex_rank
      FROM rag_chunk c
      WHERE c.tsv @@ websearch_to_tsquery('english', %s)
      ORDER BY lex_rank DESC
      LIMIT 50
    ),
    vec AS (
      SELECT c.id,
             1 - (embedding <=> %s::vector) AS vec_sim
      FROM rag_chunk c
      WHERE c.embedding IS NOT NULL
      ORDER BY c.embedding <=> %s::vector
      LIMIT 50
    ),
    unioned AS (
      SELECT id,
             COALESCE(lex_rank, 0) AS lex_rank,
             COALESCE(vec_sim, 0)  AS vec_sim
      FROM (
        SELECT id, lex_rank, NULL::float8 AS vec_sim FROM lex
        UNION
        SELECT id, NULL::float8 AS lex_rank, vec_sim FROM vec
      ) u
      GROUP BY id, lex_rank, vec_sim
    )
    SELECT c.id, c.text, c.section, c.page, d.title,
           (%s * lex_rank_norm + %s * vec_sim_norm) AS fused
    FROM (
      SELECT id,
             CASE WHEN max(lex_rank) OVER () > 0
                  THEN (lex_rank - min(lex_rank) OVER ())
                       / NULLIF(max(lex_rank) OVER () - min(lex_rank) OVER (), 0)
                  ELSE 0 END AS lex_rank_norm,
             CASE WHEN max(vec_sim) OVER () > 0
                  THEN (vec_sim - min(vec_sim) OVER ())
                       / NULLIF(max(vec_sim) OVER () - min(vec_sim) OVER (), 0)
                  ELSE 0 END AS vec_sim_norm
      FROM unioned
    ) s
    JOIN rag_chunk c ON c.id = s.id
    JOIN rag_document d ON d.id = c.document_id
    ORDER BY fused DESC
    LIMIT %s;
    """
    with connection.cursor() as cur:
        cur.execute(sql, [query, query, qvec_str, qvec_str, w_lex, w_vec, limit])
        rows = cur.fetchall()

    citations = []
    for (cid, ctext, section, page, title, fused) in rows:
        citations.append({
            "doc_id": title,
            "section": section or "",
            "page": page or 1,
            "url": "#",
        })
    return citations


# -------------------- Celery ingestion endpoints --------------------
@csrf_exempt
@require_POST
def ingest_start(request):
    doc_id = request.POST.get("document_id")
    try:
        doc_id = int(doc_id)
        Document.objects.only("id").get(pk=doc_id)
    except Exception:
        return JsonResponse({"error": "invalid or missing document_id"}, status=400)

    # lazy import so URLConf doesn't fail if Celery isn't wired yet
    try:
        from services.api.rag.tasks import ingest_document_task
    except Exception:
        try:
            from rag.tasks import ingest_document_task
        except Exception as e:
            return JsonResponse({"error": "celery task not found", "detail": str(e)}, status=500)

    async_res = ingest_document_task.delay(doc_id)
    return JsonResponse({"task_id": async_res.id, "document_id": doc_id})


#def _model_has_field(model, name: str) -> bool:
#    return any(getattr(f, "name", None) == name for f in model._meta.get_fields())

from django.views.decorators.http import require_GET
from django.http import JsonResponse

@require_GET
def ingest_status(request):
    """
    GET: ?document_id=<int>
    Returns total/embedded/status in a robust way.
    - Uses raw SQL to avoid ORM field/key errors.
    - Always returns HTTP 200; includes "error" if something fails.
    """
    doc_id_raw = request.GET.get("document_id", "")
    try:
        doc_id = int(doc_id_raw)
    except (TypeError, ValueError):
        # 200 with error so the UI doesn't show "Temporarily unavailable"
        return JsonResponse({"error": "missing or invalid document_id", "total_chunks": 0, "embedded_chunks": 0, "status": "NEW"})

    try:
        with connection.cursor() as cur:
            # Ensure the document exists
            cur.execute("SELECT id, COALESCE(status, '') FROM rag_document WHERE id = %s", [doc_id])
            row = cur.fetchone()
            if not row:
                return JsonResponse({"error": "document not found", "total_chunks": 0, "embedded_chunks": 0, "status": "NEW", "document_id": doc_id})

            # Count total chunks
            cur.execute("SELECT COUNT(*) FROM rag_chunk WHERE document_id = %s", [doc_id])
            total = int(cur.fetchone()[0] or 0)

            # Prefer embedding completion signal; fall back gracefully if column absent
            embedded = 0
            try:
                cur.execute("SELECT COUNT(*) FROM rag_chunk WHERE document_id = %s AND embedding IS NOT NULL", [doc_id])
                embedded = int(cur.fetchone()[0] or 0)
            except Exception:
                # If embedding column or pgvector is not present for any reason, just 0
                embedded = 0

        # Derive a human-ish status
        if total == 0:
            label = "NEW"
        elif embedded >= total:
            label = "READY"
        elif embedded == 0:
            label = "QUEUED/STARTING"
        else:
            label = "EMBEDDING"

        return JsonResponse({
            "document_id": doc_id,
            "status": label,
            "total_chunks": total,
            "embedded_chunks": embedded,
        })

    except Exception as e:
        # Never 500; surface the message so the UI can render it
        return JsonResponse({
            "document_id": doc_id,
            "status": "ERROR",
            "total_chunks": 0,
            "embedded_chunks": 0,
            "error": str(e),
        })


# -------------------- /api/ask : hybrid → CPU rerank → extractive QA --------------------
@csrf_exempt
def ask(request):
    if request.method != "POST":
        return HttpResponseBadRequest("POST only")

    # ---- request + tracing ----
    import uuid
    req_id = uuid.uuid4().hex[:8]
    ctype = (request.META.get("CONTENT_TYPE") or "").lower()

    # Accept JSON {"query": "..."} or form q=...
    query = ""
    if "application/json" in ctype:
        try:
            body = json.loads(request.body or "{}")
            query = (body.get("query") or "").strip()
        except json.JSONDecodeError:
            return HttpResponseBadRequest("Invalid JSON")
    else:
        query = (request.POST.get("query") or request.POST.get("q") or "").strip()

    if not query:
        return HttpResponseBadRequest("Missing 'query'")
    if len(query) > 2000:
        return HttpResponseBadRequest("Query too long")

    logger.warning("ASK start req_id=%s qlen=%d", req_id, len(query))

    t0 = time.perf_counter()
    citations: list[dict] = []
    answers: list[dict] = []
    answer_text = "I don't know based on my current documents."
    confidence = 0.2
    pipeline = "none"

    # keep these in outer scope so we can reuse for LLM context later
    candidates: list[dict] | None = None
    top: list[dict] | None = None

    # ---------------- retrieval ----------------
    try:
        t_retrieval0 = time.perf_counter()
        candidates = _search_candidates_hybrid(query, limit=30)
        t_retrieval1 = time.perf_counter()
        retrieval_ms = int((t_retrieval1 - t_retrieval0) * 1000)
        logger.warning(
            "ASK retrieval req_id=%s ms=%d candidates=%d",
            req_id, retrieval_ms, len(candidates or []),
        )

        if candidates:
            # ---------------- rerank ----------------
            try:
                t_rerank0 = time.perf_counter()
                from services.api.rag.rerank import rerank
                top = rerank(query, candidates, top_k=8)
                t_rerank1 = time.perf_counter()
                rerank_ms = int((t_rerank1 - t_rerank0) * 1000)
                logger.warning(
                    "ASK rerank req_id=%s ms=%d top=%d",
                    req_id, rerank_ms, len(top or []),
                )

                # 2a) De-duplicated citations (doc_id, page)
                seen_cp = set()
                citations = []
                for c in top:
                    key = (c.get("doc_id"), c.get("page") or 1)
                    if key in seen_cp:
                        continue
                    seen_cp.add(key)
                    citations.append({
                        "doc_id": c.get("doc_id"),
                        "section": c.get("section") or "",
                        "page": c.get("page") or 1,
                        "url": "#",
                    })

                # ---------------- extractive QA ----------------
                try:
                    t_qa0 = time.perf_counter()
                    from services.api.rag.extractive_qa import extract_answer
                    fused: list[dict] = []
                    spans_examined = 0

                    for c in top[:4]:  # QA over the best 4 contexts
                        spans = extract_answer(query, c["text"], top_k=2)  # [{answer,score,start,end},...]
                        spans_examined += len(spans or [])
                        for s in spans:
                            if float(s.get("score", 0.0)) < 0.05:
                                continue
                            ans_txt = _clean(s.get("answer", ""))
                            if len(ans_txt) < 3:
                                continue

                            fused_score = 0.7 * float(c.get("rerank_score", 0.0)) + 0.3 * float(s["score"])
                            excerpt = _clean(_excerpt(c["text"], int(s["start"]), int(s["end"]), pad=120))

                            fused.append({
                                "answer": ans_txt,
                                "score": float(fused_score),
                                "qa_score": float(s["score"]),
                                "rerank_score": float(c.get("rerank_score", 0.0)),
                                "doc_id": c.get("doc_id"),
                                "page": c.get("page") or 1,
                                "section": c.get("section") or "",
                                "excerpt": excerpt,
                            })

                    # Sort + de-dup by (clean answer, doc, page), keep top 3
                    fused.sort(key=lambda x: x["score"], reverse=True)
                    seen_ans = set()
                    for x in fused:
                        k = (_clean(x["answer"]).lower(), x["doc_id"], x["page"])
                        if k in seen_ans:
                            continue
                        seen_ans.add(k)
                        answers.append(x)
                        if len(answers) == 3:
                            break

                    t_qa1 = time.perf_counter()
                    qa_ms = int((t_qa1 - t_qa0) * 1000)
                    logger.warning(
                        "ASK qa req_id=%s ms=%d spans_examined=%d answers_kept=%d",
                        req_id, qa_ms, spans_examined, len(answers),
                    )

                    answer_text = f"Found {len(citations)} relevant source(s) after rerank. Showing {len(answers)} extractive snippet(s)."
                    confidence = 0.8 if answers else 0.75
                    pipeline = "rerank+extractive"

                except Exception as e:
                    logger.exception("ASK qa_error req_id=%s err=%s", req_id, str(e))
                    answer_text = f"Found {len(citations)} relevant source(s) after rerank. See citations below."
                    confidence = 0.75
                    pipeline = "rerank"

            except Exception as e:
                logger.exception("ASK rerank_error req_id=%s err=%s", req_id, str(e))
                t_fb0 = time.perf_counter()
                citations = _search_chunks_hybrid(query, limit=5)
                t_fb1 = time.perf_counter()
                fb_ms = int((t_fb1 - t_fb0) * 1000)
                logger.warning(
                    "ASK fallback_hybrid req_id=%s ms=%d cites=%d",
                    req_id, fb_ms, len(citations or []),
                )
                if citations:
                    answer_text = f"Found {len(citations)} relevant source(s). See citations below."
                    confidence = 0.6
                    pipeline = "fallback_hybrid"

    except Exception as e:
        logger.exception("ASK pipeline_error req_id=%s err=%s", req_id, str(e))
        # keep defaults

    # ---------------- LLM synthesis (optional) ----------------
    try:
        if USE_LLM_SYNTHESIS:
            contexts: list[dict] = []
            # Prefer extractive snippets
            if answers:
                for a in answers[:4]:
                    lbl = f"{a.get('doc_id', '?')} p.{a.get('page', 1)}"
                    txt = (a.get("excerpt") or a.get("answer") or "")[:1200]
                    if txt:
                        contexts.append({"label": lbl, "text": txt})
            # else fall back to reranked chunk texts
            elif top:
                for c in top[:4]:
                    lbl = f"{c.get('doc_id', '?')} p.{c.get('page', 1)}"
                    txt = (c.get("text") or "")[:1200]
                    if txt:
                        contexts.append({"label": lbl, "text": txt})
            # final fallback to raw candidates
            elif candidates:
                for c in candidates[:4]:
                    lbl = f"{c.get('doc_id', '?')} p.{c.get('page', 1)}"
                    txt = (c.get("text") or "")[:1200]
                    if txt:
                        contexts.append({"label": lbl, "text": txt})

            if contexts:
                ctx_chars = sum(len(c["text"]) for c in contexts)
                logger.warning(
                    "ASK llm_begin req_id=%s ctxs=%d ctx_chars=%d model=%s temp=%.3f max_tokens=%d",
                    req_id, len(contexts), ctx_chars, OLLAMA_MODEL, LLM_TEMP, LLM_MAX_TOKENS
                )
                t_llm0 = time.perf_counter()
                llm_text = _compose_llm_answer(query, contexts)
                t_llm1 = time.perf_counter()
                llm_ms = int((t_llm1 - t_llm0) * 1000)
                preview = (llm_text or "")[:120].replace("\n", " ")
                logger.warning("ASK llm_ok req_id=%s ms=%d preview=\"%s\"", req_id, llm_ms, preview)

                if llm_text:
                    answer_text = llm_text
                    pipeline = (pipeline + "+llm") if pipeline else "llm"
                    confidence = max(confidence, 0.85) if answers else max(confidence, 0.7)
    except Exception as e:
        # include elapsed until failure if we started timing
        logger.exception("ASK llm_error req_id=%s err=%s", req_id, str(e))

    total_ms = int((time.perf_counter() - t0) * 1000)
    logger.warning(
        "ASK done req_id=%s total_ms=%d pipeline=%s conf=%.3f cites=%d answers=%d",
        req_id, total_ms, pipeline, confidence, len(citations), len(answers)
    )

    # Persist basic metrics (unchanged)
    try:
        QueryLog.objects.create(query=query, latency_ms=total_ms, confidence=confidence)
    except Exception:
        pass

    return JsonResponse({
        "answer": answer_text,
        "answers": answers,      # extractive snippets (0–3)
        "citations": citations,
        "latency_ms": total_ms,
        "confidence": confidence,
        "pipeline": pipeline,
    })




def _search_candidates_hybrid(query: str, limit: int = 30):
    """
    Same hybrid as _search_chunks_hybrid but returns full candidate dicts
    for reranking: [{chunk_id, text, doc_id, section, page, title, fused}]
    """
    qvec = _embed_query(query)
    qvec_str = "[" + ",".join(f"{float(x):.6f}" for x in qvec) + "]"

    sql = """
    WITH lex AS (
      SELECT c.id,
             ts_rank(c.tsv, websearch_to_tsquery('english', %s)) AS lex_rank
      FROM rag_chunk c
      WHERE c.tsv @@ websearch_to_tsquery('english', %s)
      ORDER BY lex_rank DESC
      LIMIT 50
    ),
    vec AS (
      SELECT c.id,
             1 - (embedding <=> %s::vector) AS vec_sim
      FROM rag_chunk c
      WHERE c.embedding IS NOT NULL
      ORDER BY c.embedding <=> %s::vector
      LIMIT 50
    ),
    unioned AS (
      SELECT id,
             COALESCE(lex_rank, 0) AS lex_rank,
             COALESCE(vec_sim, 0)  AS vec_sim
      FROM (
        SELECT id, lex_rank, NULL::float8 AS vec_sim FROM lex
        UNION
        SELECT id, NULL::float8 AS lex_rank, vec_sim FROM vec
      ) u
      GROUP BY id, lex_rank, vec_sim
    )
    SELECT c.id, c.text, c.section, c.page, d.title,
           (%s * lex_rank_norm + %s * vec_sim_norm) AS fused
    FROM (
      SELECT id,
             CASE WHEN max(lex_rank) OVER () > 0
                  THEN (lex_rank - min(lex_rank) OVER ())
                       / NULLIF(max(lex_rank) OVER () - min(lex_rank) OVER (), 0)
                  ELSE 0 END AS lex_rank_norm,
             CASE WHEN max(vec_sim) OVER () > 0
                  THEN (vec_sim - min(vec_sim) OVER ())
                       / NULLIF(max(vec_sim) OVER () - min(vec_sim) OVER (), 0)
                  ELSE 0 END AS vec_sim_norm
      FROM unioned
    ) s
    JOIN rag_chunk c ON c.id = s.id
    JOIN rag_document d ON d.id = c.document_id
    ORDER BY fused DESC
    LIMIT %s;
    """
    with connection.cursor() as cur:
        cur.execute(sql, [query, query, qvec_str, qvec_str, 0.5, 0.5, limit])
        rows = cur.fetchall()

    # rows: id, text, section, page, title, fused
    out = []
    for (cid, ctext, section, page, title, fused) in rows:
        out.append({
            "chunk_id": cid,
            "text": ctext,
            "section": section or "",
            "page": page or 1,
            "doc_id": title,   # using title as doc label
            "title": title,
            "fused": float(fused),
            "metadata": {"title": title, "page": page},  # for reranker signature
        })
    return out


# -------------------- Text helpers --------------------
# -------------------- Text helpers --------------------
def _excerpt(text: str, start: int, end: int, pad: int = 120) -> str:
    s = max(0, start - pad)
    e = min(len(text), end + pad)
    return text[s:e].replace("\n", " ").strip()

_WS_RE = re.compile(r"\s+")
# join when a single letter was split from the end of a word: "actuall y" -> "actually"
_SINGLE_LETTER_JOIN = re.compile(r"\b([A-Za-z]{3,})\s+([A-Za-z])\b")
# join common suffix splits: "communic ation" -> "communication"
_SUFFIX_JOIN = re.compile(
    r"\b([A-Za-z]{3,})\s+(ation|tion|sion|ment|ments|ally|ality|ability|able|ible|ivity|ing|ings)\b",
    flags=re.IGNORECASE,
)

def _clean(text: str) -> str:
    if not text:
        return ""
    t = unicodedata.normalize("NFKC", text)
    t = t.replace("\u00AD", "")   # soft hyphen
    t = t.replace("\u00A0", " ")  # nbsp -> space
    t = _WS_RE.sub(" ", t).strip()
    # very conservative repairs
    t = _SINGLE_LETTER_JOIN.sub(r"\1\2", t)
    t = _SUFFIX_JOIN.sub(lambda m: m.group(1) + m.group(2), t)
    return t


# Merge obvious OCR gaps inside words: between letters (ASCII-focused, practical)
#_INTRA_WORD_GAP = re.compile(r"(?<=[a-z])\s+(?=[a-z])", flags=re.IGNORECASE)


# -------------------- Single-shot upload -> ingest+index (async) --------------------
# -------------------- Single-shot upload -> ingest+index (async) --------------------
@csrf_exempt
@require_POST
def upload_and_index(request):
    """
    POST multipart/form-data:
      - file: the .txt/.md/.pdf
      - (optional) doc_version: free text / tag

    Returns 202-style payload:
      { "document_id": <int>, "task_id": "<uuid>", "filename": "<name>" }
    """
    if "file" not in request.FILES:
        return HttpResponseBadRequest("No file field")

    uf: UploadedFile = request.FILES["file"]
    if not uf.name.lower().endswith((".txt", ".md", ".pdf")):
        return HttpResponseBadRequest("Only .txt, .md, .pdf supported")

    # Persist to uploads dir
    dest = UPLOAD_DIR / uf.name
    with open(dest, "wb") as f:
        for chunk in uf.chunks():
            f.write(chunk)

    # Optional metadata
    sha256 = hashlib.sha256(dest.read_bytes()).hexdigest()
    doc_version = (request.POST.get("doc_version") or "").strip() or None

    # Build Document kwargs defensively (only set fields that exist)
    doc_kwargs = {}
    if _model_has_field(Document, "title"):
        doc_kwargs["title"] = uf.name
    if _model_has_field(Document, "source_path"):
        doc_kwargs["source_path"] = str(dest)  # adjust to relative if your ingest expects it
    if _model_has_field(Document, "checksum"):
        doc_kwargs["sha256"] = sha256
    if _model_has_field(Document, "version") and doc_version:
        doc_kwargs["version"] = doc_version
    if _model_has_field(Document, "status"):
        doc_kwargs["status"] = "UPLOADED"
    if _model_has_field(Document, "uploaded_at"):
        doc_kwargs["uploaded_at"] = timezone.now()

    # Create Document
    doc = Document.objects.create(**doc_kwargs)

    # Import orchestrator from your API app (this is where it lives in your layout)
    try:
        from services.api.rag.tasks_orchestration import start_indexing_workflow
    except Exception as e:
        # optional fallback if you temporarily exposed it via tasks.py
        try:
            from services.api.rag.tasks import start_indexing_workflow
        except Exception:
            return JsonResponse(
                {"error": "orchestrator task not found", "detail": str(e)},
                status=500,
            )

    # Kick off the whole pipeline; returns the chord/finalize task id
    async_res = start_indexing_workflow.delay(doc.id)

    return JsonResponse(
        {"document_id": doc.id, "task_id": async_res.id, "filename": uf.name},
        status=202,
    )




def _ollama_generate(prompt: str, system: str = None) -> str:
    """
    Minimal client for Ollama /api/generate.
    Returns the final response string (non-stream).
    Raises on network errors; caller should catch and fallback.
    """
    payload = {
        "model": getattr(settings, "LLM_MODEL", "local/llama3.1-8b-instruct:q4km"),
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": getattr(settings, "LLM_TEMPERATURE", 0.2),
            "num_predict": getattr(settings, "LLM_MAX_TOKENS", 256),
        },
    }
    if system:
        # Ollama supports system via a template; many llama3-instruct templates accept "system" in prompt.
        # Safe approach: prepend system to the prompt explicitly.
        payload["prompt"] = f"<<SYS>>\n{system}\n<</SYS>>\n\n{prompt}"

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url=f"{getattr(settings,'LLM_ENDPOINT','http://ollama:11434')}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=getattr(settings, "LLM_TIMEOUT_SECONDS", 45)) as r:
        body = r.read().decode("utf-8") or "{}"
        obj = json.loads(body)
        # Ollama returns { "response": "...", ... }
        return (obj.get("response") or "").strip()




def _build_synthesis_prompt(query: str, contexts: list[dict]) -> str:
    """
    contexts: list of {'id': 'C1', 'title': str, 'page': int, 'text': str}
    Returns a single prompt string.
    """
    header = (
        "You are a careful assistant. Answer ONLY using the provided sources.\n"
        "If the answer is not contained, say: I don't know.\n"
        "Keep it concise and technically accurate.\n"
        "After the answer, output a line 'CITATIONS: <IDs comma-separated>'."
    )
    lines = [f"QUESTION: {query}", "", "SOURCES:"]
    for c in contexts:
        tag = c.get("id", "C?")
        title = c.get("title", "")
        page = c.get("page", 1)
        text = c.get("text", "")
        # keep contexts short to respect token budget
        if len(text) > 1200:
            text = text[:1200] + " …"
        lines.append(f"[{tag}] {title} (p.{page})\n{text}")
    lines.append("")
    lines.append("INSTRUCTIONS:")
    lines.append("1) Write the answer based ONLY on SOURCES.")
    lines.append("2) If insufficient, say: I don't know.")
    lines.append("3) End with: CITATIONS: C1,C3 (IDs you used).")
    return header + "\n\n" + "\n".join(lines)



def _parse_citation_tags(text: str) -> list[str]:
    """
    Extracts CITATIONS: C1,C2 from the model output; returns ['C1','C2'].
    Non-fatal if not present.
    """
    m = re.search(r"CITATIONS:\s*([A-Za-z0-9_,\-\s]+)", text, flags=re.IGNORECASE)
    if not m:
        return []
    raw = m.group(1)
    tags = [t.strip() for t in raw.split(",") if t.strip()]
    # normalize like 'c1' -> 'C1'
    return [t.upper() for t in tags]




# --- LLM (Ollama) helpers ---
import os
import urllib.request
import json

OLLAMA_BASE = os.getenv("OLLAMA_HOST", os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")).rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "local/llama3.1-8b-instruct:q4km")
LLM_TEMP = float(os.getenv("LLM_TEMPERATURE", "0.2"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "500"))
USE_LLM_SYNTHESIS = bool(int(os.getenv("USE_LLM_SYNTHESIS", "0")))

def _ollama_chat(messages: list[dict]) -> str:
    payload = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": LLM_TEMP,
            "num_predict": LLM_MAX_TOKENS,
        },
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_BASE}/api/chat",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=1800) as r:
        resp = json.loads(r.read().decode("utf-8"))
    # /api/chat returns {"message":{"content": "..."}}
    return ((resp.get("message") or {}).get("content") or "").strip()

def _compose_llm_answer(question: str, contexts: list[dict] ) -> str:
    # contexts: [{"text": "...", "label": "Title p.N"}, ...]
    parts = [f"- {c['label']}: {c['text'][:1200]}" for c in contexts if c.get("text")]
    ctx_block = "\n".join(parts[:4]) or "(no context)"
    sys = (
        "You are a careful assistant. Answer the user strictly using the provided excerpts. "
        "Cite sources inline like [Title p.N]. If the answer is not in the excerpts, say you don't know."
    )
    usr = f"Question: {question}\n\nExcerpts:\n{ctx_block}\n\nWrite a concise paragraph answer."
    return _ollama_chat([{"role": "system", "content": sys}, {"role": "user", "content": usr}])




# -------------------- Indexing status (document and/or Celery task) --------------------
@require_GET
def index_status(request):
    """
    GET /api/rag/status/?document_id=123&task_id=<uuid>
    - Either param is optional; send one or both.
    - Returns document status and (if task_id provided) Celery task state.
    """
    document_id_raw = request.GET.get("document_id", "").strip()
    task_id = (request.GET.get("task_id") or "").strip()

    data = {}

    # Document view (DB-driven status)
    if document_id_raw:
        try:
            doc_id = int(document_id_raw)
            # Use raw SQL lightly to avoid field surprises; fall back to ORM if you prefer
            with connection.cursor() as cur:
                cur.execute("SELECT id, COALESCE(status,''), COALESCE(chunks_count, 0), COALESCE(error_message,'') FROM rag_document WHERE id = %s", [doc_id])
                row = cur.fetchone()
            if not row:
                data["document"] = {"id": doc_id, "status": "NEW", "chunks": 0, "error": "document not found"}
            else:
                _, status_txt, chunks_cnt, err = row
                data["document"] = {
                    "id": doc_id,
                    "status": status_txt or "UNKNOWN",
                    "chunks": int(chunks_cnt or 0),
                    "error": err or None,
                }
        except Exception as e:
            data["document"] = {"id": document_id_raw, "status": "ERROR", "chunks": 0, "error": str(e)}

    # Celery view (worker-driven state)
    if task_id:
        try:
            ar = AsyncResult(task_id)
            data["celery"] = {
                "task_id": task_id,
                "state": ar.state,                 # PENDING/STARTED/RETRY/FAILURE/SUCCESS
                "ready": ar.ready(),
                "successful": ar.successful() if ar.ready() else None,
                "info": str(ar.info) if ar.info else None,
            }
        except Exception as e:
            data["celery"] = {"task_id": task_id, "state": "UNKNOWN", "error": str(e)}

    if not data:
        return JsonResponse({"error": "provide document_id or task_id"}, status=400)

    return JsonResponse(data, status=200)




# -------------------- Metrics --------------------
def metrics_summary(request):
    from django.db.models import Avg, Count
    agg = QueryLog.objects.aggregate(avg_lat=Avg("latency_ms"), cnt=Count("id"))
    return JsonResponse({
        "latency_p50_ms": None,          # add percentiles later
        "latency_p95_ms": None,
        "avg_latency_ms": int(agg["avg_lat"] or 0),
        "total_queries": int(agg["cnt"] or 0),
        "cache_hit_rate": 0.0,
        "cost_per_request_usd": 0.0,
        "recall_at_5_canary": 0.0
    })
