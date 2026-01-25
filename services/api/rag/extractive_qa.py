# services/api/rag/extractive_qa.py
from typing import List, Dict
from transformers import pipeline

QA_MODEL = "distilbert-base-cased-distilled-squad"
# CPU by default (device=-1). If you add GPU later, pass device=0.
_qa = pipeline("question-answering", model=QA_MODEL, tokenizer=QA_MODEL, device=-1)

def extract_answer(question: str, context: str, top_k: int = 3) -> List[Dict]:
    """
    Return a list of {'answer','score','start','end'} sorted by score desc.
    Always returns a list, even when top_k=1.
    """
    if not context:
        return []
    out = _qa(question=question, context=context, top_k=top_k)  # <-- top_k (not topk)
    if isinstance(out, dict):
        out = [out]
    results: List[Dict] = []
    for a in out:
        ans = (a.get("answer") or "").strip()
        if not ans:
            continue
        results.append({
            "answer": ans,
            "score": float(a.get("score", 0.0)),
            "start": int(a.get("start", 0)),
            "end": int(a.get("end", 0)),
        })
    results.sort(key=lambda x: x["score"], reverse=True)
    return results
