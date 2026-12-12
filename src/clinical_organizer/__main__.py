import argparse
import base64
import logging
import os
import secrets
import signal
from threading import Event

import psycopg
import uvicorn

from clinical_organizer.database import WORKER_LOCKS, Store, migrate, open_pool
from clinical_organizer.main import build_service
from clinical_organizer.settings import Settings


def worker(settings: Settings) -> None:
    stop = Event()

    def request_shutdown(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)
    with psycopg.connect(settings.database_url, autocommit=True, connect_timeout=5) as lock:
        acquired = lock.execute(
            "SELECT pg_try_advisory_lock(%s)", (WORKER_LOCKS[settings.mode],)
        ).fetchone()
        if not acquired[0]:
            raise SystemExit("An NFS-e worker already owns this environment.")
        with open_pool(settings.database_url) as pool:
            store = Store(pool, settings.mode)
            store.ready()
            service = build_service(settings, store)
            store.recover_worker()
            logging.getLogger(__name__).info("NFS-e worker ready in %s mode", settings.mode)
            while not stop.is_set():
                lock.execute("SELECT 1")
                if not service.process_one():
                    stop.wait(0.5)


def main() -> None:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("command", choices=["init-env", "migrate", "serve", "worker"])
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.command == "init-env":
        try:
            descriptor = os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise SystemExit(".env already exists.") from None
        with os.fdopen(descriptor, "w", encoding="utf-8") as env_file:
            key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
            env_file.write(
                f"POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\n"
                f"NFSE_API_TOKEN={secrets.token_urlsafe(32)}\n"
                f"NFSE_ENCRYPTION_KEY={key}\n"
            )
        print("Created .env with local test credentials.")
    elif args.command == "migrate":
        migrate(os.environ["DATABASE_URL"])
    elif args.command == "worker":
        worker(Settings.from_env())
    else:
        uvicorn.run(
            "clinical_organizer.main:app",
            host=os.environ.get("NFSE_BIND_HOST", "127.0.0.1"),
            port=8000,
            access_log=False,
        )


if __name__ == "__main__":
    main()
