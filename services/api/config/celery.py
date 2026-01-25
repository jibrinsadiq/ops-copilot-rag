# services/api/config/celery.py
import os
from celery import Celery

# Ensure Django settings are loaded
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "services.api.config.settings")

app = Celery("opsrag")
app.config_from_object("django.conf:settings", namespace="CELERY")

# Autodiscover tasks in this package + rag app
# This makes Celery search for tasks.py in services.api.rag
app.autodiscover_tasks(["services.api.rag"])

# Optional: make queues explicit (match your settings/routes)
from kombu import Queue
app.conf.task_queues = (
    Queue("ingest"),
    Queue("embed"),
)

# Nice: JSON everywhere
app.conf.accept_content = ["json"]
app.conf.task_serializer = "json"
app.conf.result_serializer = "json"
