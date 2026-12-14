"""Process entry points for the local test stand."""
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

import billiard
import uvicorn
import yt_dlp
from instagrapi.exceptions import ClientError
from yt_dlp.utils import DownloadError

from app.parsers import instagram
from tests.plan.data import E, G, M, T, T_INFO, Y, Y_INFO, media

QUEUE = "parser_plan"
logger = logging.getLogger("celery.worker.plan")


def configure_celery():
    from app.worker.celery_app import celery_app

    celery_app.conf.update(
        task_default_queue=QUEUE, task_always_eager=False, task_acks_late=False,
        worker_prefetch_multiplier=1, worker_send_task_events=True,
        broker_transport_options={"visibility_timeout": 60},
    )
    return celery_app


def local_connections_only(event, args):
    if event == "socket.connect":
        address = args[1]
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1"):
            raise RuntimeError(f"Non-loopback test connection: {address[0]}")


def install_doubles(control):
    path = Path(control)
    calls = path.with_name("fixture.jsonl")

    def record(method, url=None, **fields):
        with calls.open("a") as stream:
            stream.write(json.dumps(dict(method=method, url=url, time=time.time(), **fields))
                         + "\n")

    def settings():
        return json.loads(path.read_text())

    class YoutubeDL:
        def __init__(self, options):
            assert options["quiet"] and options["skip_download"]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, *, download):
            assert download is False
            config = settings()
            post_id = url.split("=")[-1]
            position = int(post_id[-2:]) if post_id.isdecimal() else 0
            delay = config.get("delay", 0)
            if config.get("mixed") and position in (9, 10):
                delay = config.get("slow_delay", 5)
            record("extract_info", url, delay=delay)
            time.sleep(delay)
            if url == Y and config.get("hold"):
                deadline = time.monotonic() + 90
                while settings().get("hold"):
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Fixture barrier was not released")
                    time.sleep(0.05)
            if url == E or config.get("errors") and position in (7, 8):
                raise DownloadError("fixture")
            if url == T:
                return T_INFO.copy()
            if url not in (Y, M) and not re.fullmatch(
                r"https://www\.youtube\.com/watch\?v=\d{11}", url
            ):
                raise AssertionError(f"Unexpected fixture URL: {url}")
            info = Y_INFO | {"id": post_id, "webpage_url": url,
                             "title": config.get("title", Y_INFO["title"])}
            if url == M:
                info.pop("view_count")
            return info

    class Client:
        def login_by_sessionid(self, session_id):
            assert session_id == "test-session"
            record("login_by_sessionid")
            if settings().get("login_error"):
                raise ClientError("fixture")

        def media_pk_from_url(self, url):
            assert url == G
            record("media_pk_from_url", url)
            return 3001

        def media_info(self, pk):
            assert pk == 3001
            record("media_info", G)
            return media()

    yt_dlp.YoutubeDL = YoutubeDL
    instagram.Client = Client
    return record


def main():
    sys.addaudithook(local_connections_only)
    record = install_doubles(os.environ["PARSER_PLAN_CONTROL"])
    celery_app = configure_celery()
    if sys.argv[1] == "api":
        from app.main import app

        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[2]))
        return

    # Billiard defaults to spawn on macOS. This stand uses prefork so the
    # children inherit the library doubles and the process connection guard.
    billiard.set_start_method("fork", force=True)
    from celery.signals import task_prerun, worker_ready

    @worker_ready.connect(weak=False)
    def ready(**kwargs):
        config = celery_app.conf
        logger.warning(
            "PLAN_READY queue=%s acks_late=%s prefetch=%s publish_retry=%s "
            "reject_on_worker_lost=%s task_max_retries=%s transport=%s",
            QUEUE, config.task_acks_late, config.worker_prefetch_multiplier,
            config.task_publish_retry, config.task_reject_on_worker_lost,
            celery_app.tasks["process_job_item"].max_retries, config.broker_transport_options,
        )

    @task_prerun.connect(weak=False)
    def started(task_id, args, **kwargs):
        record("task_prerun", task_id=task_id, item_id=args[0])

    celery_app.worker_main([
        "worker", "--loglevel=INFO", "--pool=prefork", "--concurrency", sys.argv[2],
        "--queues", QUEUE, "--hostname", "plan@localhost", "--without-gossip",
        "--without-mingle", "--events",
    ])


if __name__ == "__main__":
    main()
