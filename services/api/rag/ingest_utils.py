import hashlib, pathlib, re
from typing import Iterable, Tuple, Optional
import chardet

# -------- text helpers --------
def read_text_file(fp: pathlib.Path) -> str:
    raw = fp.read_bytes()
    det = chardet.detect(raw) or {}
    enc = det.get("encoding") or "utf-8"
    text = raw.decode(enc, errors="ignore")
    # strip BOM
    if text.startswith("\ufeff"):
        text = text.lstrip("\ufeff")
    # normalize newlines
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()

# -------- pdf helper --------
def read_pdf_file(fp: pathlib.Path) -> Tuple[list[str], int]:
    from pypdf import PdfReader
    reader = PdfReader(str(fp))
    pages: list[str] = []
    for p in reader.pages:
        try:
            t = p.extract_text() or ""
        except Exception:
            t = ""
        # light cleanup: collapse whitespace
        t = t.replace("\r\n", "\n").replace("\r", "\n")
        t = re.sub(r"[ \t]+", " ", t)
        t = re.sub(r"\n{3,}", "\n\n", t).strip()
        pages.append(t)
    return pages, len(reader.pages)


# -------- chunking (sentence-ish, compact) --------
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")

def sentence_split(s: str) -> list:
    parts = [t.strip() for t in _SENT_SPLIT.split(s) if t.strip()]
    if not parts:
        return [s]
    return parts

def chunk_text_by_sentences(text: str, max_chars: int = 1200, overlap: int = 120):
    sents = sentence_split(text)
    buf, size = [], 0
    for sent in sents:
        if size + len(sent) + 1 <= max_chars:
            buf.append(sent); size += len(sent) + 1
        else:
            if buf:
                yield " ".join(buf)
                # overlap by keeping tail
                carry = " ".join(buf)[-overlap:]
                buf, size = ([carry] if carry else []), len(carry)
            # if one sentence is huge, hard-split it
            while len(sent) > max_chars:
                yield sent[:max_chars]
                sent = sent[max_chars-overlap:]
            buf.append(sent); size += len(sent) + 1
    if buf: yield " ".join(buf)

def sha256_of_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", errors="ignore")).hexdigest()

def guess_mime(fp: pathlib.Path) -> str:
    ext = fp.suffix.lower()
    return {
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".pdf": "application/pdf",
    }.get(ext, "application/octet-stream")
