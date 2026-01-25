from rest_framework import serializers

ALLOWED_MIME_PREFIXES = (
    "text/",
    "application/pdf",
)

class UploadDocumentSerializer(serializers.Serializer):
    file = serializers.FileField()
    doc_version = serializers.CharField(required=False, allow_blank=True)

    def validate_file(self, f):
        ctype = getattr(f, "content_type", None)
        # Optional MIME check (relaxed by default)
        if ctype and not any(ctype.startswith(p) for p in ALLOWED_MIME_PREFIXES):
            pass
        # Optional size check
        max_mb = 100
        if getattr(f, "size", 0) > max_mb * 1024 * 1024:
            raise serializers.ValidationError(f"File too large (>{max_mb} MB).")
        return f


class IndexStatusQuerySerializer(serializers.Serializer):
    document_id = serializers.IntegerField(required=False)
    task_id = serializers.CharField(required=False)

    def validate(self, attrs):
        if not attrs.get("document_id") and not attrs.get("task_id"):
            raise serializers.ValidationError("Provide document_id or task_id.")
        return attrs
