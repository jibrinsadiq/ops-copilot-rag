# rerank.py
from sentence_transformers import CrossEncoder
from typing import List, Tuple

# instantiate once (module init)
RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
_reranker = CrossEncoder(RERANK_MODEL)  # runs on CPU by default

def rerank(question: str, candidates: List[dict], top_k:int=5) -> List[dict]:
    """
    candidates: list of dicts with at least {'chunk_id','text','metadata'}
    returns top_k candidates with added 'score' sorted desc
    """
    pairs = [(question, c["text"]) for c in candidates]
    # batch inference
    scores = _reranker.predict(pairs, batch_size=32)  # tune batch_size
    for c, s in zip(candidates, scores):
        c["rerank_score"] = float(s)
    candidates.sort(key=lambda x: x["rerank_score"], reverse=True)
    return candidates[:top_k]
