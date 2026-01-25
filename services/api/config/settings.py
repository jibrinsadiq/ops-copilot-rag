import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-secret")
DEBUG = bool(int(os.getenv("DJANGO_DEBUG", "1")))
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "rest_framework",
    # IMPORTANT: point to your real app module path
    "services.api.rag",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
]

# --- PROJECT PATHS ---
ROOT_URLCONF = "services.api.config.urls"
WSGI_APPLICATION = "services.api.config.wsgi.application"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "ui" / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": []},
}]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("POSTGRES_DB", "opsrag"),
        "USER": os.getenv("POSTGRES_USER", "opsrag"),
        "PASSWORD": os.getenv("POSTGRES_PASSWORD", "changeme"),
        "HOST": os.getenv("POSTGRES_HOST", "db"),
        "PORT": os.getenv("POSTGRES_PORT", "5432"),
    }
}

TIME_ZONE = "UTC"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

REST_FRAMEWORK = {}
PRELOAD_EMBED_MODEL = True

# --- Celery + RabbitMQ ---
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "amqp://guest:guest@rabbit:5672//")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "rpc://")
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_TIME_LIMIT = 600
CELERY_TASK_SOFT_TIME_LIMIT = 540
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_DEFAULT_QUEUE = "ingest"
CELERY_TASK_ROUTES = {
    "services.api.rag.tasks.ingest_document_task": {"queue": "ingest"},
    "services.api.rag.tasks.finalize_indexing": {"queue": "ingest"},
    "services.api.rag.tasks.compute_embeddings_for_chunk_batch": {"queue": "embed"},
    # add this if you’re using the single-shot orchestrator
    "services.api.rag.tasks_orchestration.start_indexing_workflow": {"queue": "ingest"},
}




# --- LLM / Synthesis ---
LLM_ENDPOINT = os.getenv("LLM_ENDPOINT", "http://ollama:11434")
LLM_MODEL = os.getenv("LLM_MODEL", "local/llama3.1-8b-instruct:q4km")
LLM_TIMEOUT_SECONDS = int(os.getenv("LLM_TIMEOUT_SECONDS", "45"))
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
USE_LLM_SYNTHESIS = bool(int(os.getenv("USE_LLM_SYNTHESIS", "0")))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "256"))










