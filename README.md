# Ops Copilot (RAG)

Ops Copilot is a **Django + PostgreSQL/pgvector** Retrieval-Augmented Generation (RAG) platform designed for **fast, governed internal knowledge retrieval**. It ingests documents, builds **hybrid search (BM25 + vector)** indexes in the background, and returns **citations-first** results — with optional local LLM synthesis via **Ollama**.

> Focus: **reliability, auditability, and long-term maintainability** (idempotent pipelines, retries/backoff, safe migrations, and observable jobs).

---

## Features

- **Hybrid retrieval:** lexical **BM25 (tsvector/GIN)** + **pgvector (IVFFLAT)** semantic search
- **Background indexing:** Celery + RabbitMQ pipelines for chunking → embedding → indexing
- **Citations-first answers:** retrieval results returned with source references for traceability
- **Optional local LLM synthesis:** toggleable Ollama-based summarisation (no external LLM required)
- **Multi-format ingest:** PDF / TXT / MD (extensible)
- **Guardrails:** prompt-injection/PII-aware patterns (configurable)
- **Operational discipline:** idempotency, retries/backoff, health checks, structured logs

---

## Architecture (high level)

1. **Ingest** documents (upload/API/CLI)  
2. **Chunk** content into passages
3. **Embed** passages (FastEmbed `MiniLM-L6-v2`)
4. **Index**:
   - BM25 via Postgres `tsvector` (GIN)
   - Vector embeddings via `pgvector` (IVFFLAT)
5. **Query**:
   - hybrid rank + filters
6. **Respond** with **citations-first** (optionally: synthesis via Ollama)

---

## Tech Stack

- **Backend:** Python, Django (REST API)
- **Async:** Celery, RabbitMQ
- **Database:** PostgreSQL + `pgvector`
- **Retrieval:** BM25 (tsvector/GIN) + vector similarity (IVFFLAT)
- **Embeddings:** FastEmbed (`MiniLM-L6-v2`)
- **Optional LLM:** Ollama (e.g., Llama 3.1 GGUF)

---

## Quickstart (local)

### Prerequisites
- Docker + Docker Compose
- (Optional) Ollama installed and running locally

### Run
```bash
docker compose up --build
