from django.core.management.base import BaseCommand

class Command(BaseCommand):
    help = "Run a Celery worker via manage.py"

    def add_arguments(self, parser):
        parser.add_argument("--queues", "-Q", default=None, help="Comma-separated queues (e.g. ingest,embed)")
        parser.add_argument("--concurrency", "-c", type=int, default=2, help="Worker concurrency")
        parser.add_argument("--loglevel", "-l", default="INFO", help="Log level")
        parser.add_argument("--hostname", "-n", default=None, help="Optional worker hostname (e.g. worker-ingest@%h)")

    def handle(self, *args, **opts):
        # Import your Celery app (must exist at services/api/config/celery.py and export `app`)
        from services.api.config.celery import app

        argv = ["worker", f"--loglevel={opts['loglevel']}", f"--concurrency={opts['concurrency']}"]
        if opts.get("queues"):
            argv.append(f"--queues={opts['queues']}")
        if opts.get("hostname"):
            argv.append(f"--hostname={opts['hostname']}")

        self.stdout.write("Starting Celery with: " + " ".join(argv))
        app.worker_main(argv)
