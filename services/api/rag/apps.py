from django.apps import AppConfig

class RagConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "services.api.rag"  # ✅ full dotted path to your package
    label = "rag"              # optional, keeps the app label as "rag"


