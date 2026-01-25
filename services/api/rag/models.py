from django.db import models
from django.utils import timezone
from django.contrib.postgres.search import SearchVectorField
from django.contrib.postgres.indexes import GinIndex
from pgvector.django import VectorField


class Document(models.Model):
    # Core metadata
    title = models.CharField(max_length=255)
    source_path = models.CharField(max_length=500, blank=True, null=True)

    # NEW canonical names
    version = models.CharField(max_length=50, blank=True, null=True)
    mime = models.CharField(max_length=100, blank=True, null=True)
    sha256 = models.CharField(max_length=64, blank=True, null=True)

    # Legacy field kept if you already created it in 0001
    checksum = models.CharField(max_length=64, blank=True, null=True)

    num_pages = models.IntegerField(blank=True, null=True)

    # Pipeline/status
    status = models.CharField(max_length=32, blank=True, null=True)   # UPLOADED/EMBEDDING/READY/ERROR
    error_message = models.TextField(blank=True, null=True)

    uploaded_at = models.DateTimeField(blank=True, null=True)
    indexing_started_at = models.DateTimeField(blank=True, null=True)
    indexing_finished_at = models.DateTimeField(blank=True, null=True)

    # Roll-up
    chunks_count = models.IntegerField(blank=True, null=True)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "rag"
        db_table = "rag_document"
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["uploaded_at"]),
        ]

    def mark_uploaded(self):
        self.status = "UPLOADED"
        self.uploaded_at = timezone.now()
        self.save(update_fields=["status", "uploaded_at", "updated_at"])


class Chunk(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="chunks")
    section = models.CharField(max_length=255, blank=True, null=True)
    page = models.IntegerField(blank=True, null=True)
    text = models.TextField()
    token_count = models.IntegerField(blank=True, null=True)

    # Vector (MiniLM-L6-v2 -> 384 dims)
    embedding = VectorField(dimensions=384, null=True)

    # FTS column (populate during ingest)
    tsv = SearchVectorField(null=True)

    # Optional per-chunk state
    status = models.CharField(max_length=16, null=True, blank=True)

    class Meta:
        app_label = "rag"
        db_table = "rag_chunk"
        indexes = [
            GinIndex(fields=["tsv"]),
            models.Index(fields=["document", "page"]),
        ]


class QueryLog(models.Model):
    query = models.TextField()
    latency_ms = models.IntegerField(null=True, blank=True)
    confidence = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "rag"
        db_table = "rag_querylog"
        indexes = [models.Index(fields=["created_at"])]
