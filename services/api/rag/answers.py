# services/api/rag/answers.py
from .search import bm25_search, vector_search, merge_and_dedupe
from .rerank import rerank
from .qa import extract_answers_for_context  # your qa wrapper

def get_answers(question: str, *, bm25_k=50, vec_k=50, top_k=10, per_ctx_top=2, max_out=5):
    # 1) retrieve
    b = bm25_search(question, limit=bm25_k)
    v = vector_search(question, limit=vec_k)
    candidates = merge_and_dedupe(b + v)

    # 2) rerank
    top = rerank(question, candidates, top_k=top_k)

    # 3) extractive answers
    out = []
    for c in top:
        spans = extract_answers_for_context(question, c["text"], top_k=per_ctx_top)
        for s in spans:
            out.append({
                "answer": s["answer"],
                "score": 0.7 * c["rerank_score"] + 0.3 * s["score"],  # simple fusion
                "doc_id": c["doc_id"],
                "chunk_id": c["chunk_id"],
                "page": c.get("page"),
                "offset": s.get("start"),
                "context_excerpt": c["text"][max(0, s["start"]-120): s["end"]+120],
            })
    out.sort(key=lambda r: r["score"], reverse=True)
    return out[:max_out]
