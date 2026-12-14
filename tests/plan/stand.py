"""Lifecycle and observations for isolated PostgreSQL/Redis and test processes."""
import asyncio
import base64
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import redis
from sqlalchemy import func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload
from sqlalchemy.pool import NullPool

from app.db.models.job import Job
from app.db.models.job_item import JobItem
from app.db.models.parse_result import ParseResultModel
from app.db.uow import SQLAlchemyUnitOfWork
from tests.plan.runtime import QUEUE

TERMINAL = {"completed", "partial", "failed"}


async def until(probe, timeout=60, interval=1):
    deadline = time.monotonic() + timeout
    while True:
        result = await probe()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise AssertionError(f"Condition not met after {timeout:g} seconds: {probe.__name__}")
        await asyncio.sleep(interval)


class Stand:
    def __init__(self, path, db_url, redis_url):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        db = make_url(db_url)
        broker = httpx.URL(redis_url)
        if (db.drivername != "postgresql+asyncpg" or db.host != "127.0.0.1"
                or not (db.database or "").endswith("_test")
                or broker.scheme != "redis" or broker.host != "127.0.0.1"
                or broker.path != "/15"):
            raise ValueError("Use a dedicated loopback PostgreSQL *_test DB and Redis /15")
        self.engine = create_async_engine(db_url, poolclass=NullPool)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.redis = redis.Redis.from_url(redis_url, socket_timeout=5)
        self.control = self.path / "control.json"
        self.set_control()
        self.processes = {}
        self.env = os.environ | {
            "DATABASE_URL": db_url, "REDIS_URL": redis_url,
            "INSTAGRAM_SESSION_ID": "test-session", "PARSER_PLAN_CONTROL": str(self.control),
        }
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.base_url = f"http://127.0.0.1:{self.port}"

    def uow(self):
        return SQLAlchemyUnitOfWork(self.sessions)

    def set_control(self, **config):
        temporary = self.control.with_suffix(".tmp")
        temporary.write_text(json.dumps(config))
        temporary.replace(self.control)

    async def reset(self):
        assert "worker" not in self.processes
        async with self.sessions.begin() as session:
            await session.execute(text("TRUNCATE parse_results, job_items, jobs"))
        self.redis.flushdb()

    async def start(self, name, concurrency=4):
        assert name not in self.processes
        argument = self.port if name == "api" else concurrency
        log = self.path / f"{name}.log"
        offset = log.stat().st_size if log.exists() else 0
        with log.open("ab") as stream:
            process = subprocess.Popen(
                [sys.executable, "-m", "tests.plan.runtime", name, str(argument)],
                env=self.env, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True,
            )
        self.processes[name] = process

        async def ready():
            assert process.poll() is None, log.read_text()
            if name == "worker":
                return "PLAN_READY" in log.read_text()[offset:]
            async with httpx.AsyncClient(base_url=self.base_url, trust_env=False) as client:
                try:
                    return (await client.get("/health")).status_code == 200
                except httpx.TransportError:
                    return False

        await until(ready, timeout=30, interval=0.1)

    async def stop(self, name, *, crash=False):
        process = self.processes.pop(name, None)
        if process is None or process.poll() is not None:
            return
        if crash:
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.terminate()
        try:
            await asyncio.to_thread(process.wait, 60)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            await asyncio.to_thread(process.wait)
            raise

    def dependency_action(self, action):
        command = os.environ.get(f"PARSER_PLAN_{action.upper()}_DEPS")
        if not command:
            raise RuntimeError(f"Configure PARSER_PLAN_{action.upper()}_DEPS")
        subprocess.run(shlex.split(command), check=True, timeout=90, env=self.env)

    def record(self, event, values):
        with (self.path / "evidence.jsonl").open("a") as stream:
            stream.write(json.dumps({"at": time.time(), "event": event, "values": values},
                                    default=str, ensure_ascii=False) + "\n")

    def calls(self, method):
        path = self.path / "fixture.jsonl"
        if not path.exists():
            return []
        lines = path.read_text().splitlines(keepends=True)
        return [event for line in lines if line.endswith("\n")
                if (event := json.loads(line))["method"] == method]

    def messages(self):
        messages = []
        for key in self.redis.scan_iter(match=QUEUE + "*", _type="list"):
            for raw in self.redis.lrange(key, 0, -1):
                value = json.loads(raw)
                assert value["content-type"] == "application/json"
                args, kwargs, _ = json.loads(base64.b64decode(value["body"]))
                assert not kwargs
                messages.append((value["headers"]["task"], value["headers"]["id"], args))
        return messages

    async def counts(self):
        async with self.sessions() as session:
            return tuple([
                await session.scalar(select(func.count()).select_from(model))
                for model in (Job, JobItem, ParseResultModel)
            ]) + (len(self.messages()),)

    async def snapshot(self, job_id):
        async with self.sessions() as session:
            job = await session.get(Job, job_id)
            items = list(await session.scalars(
                select(JobItem).where(JobItem.job_id == job_id).options(selectinload(JobItem.result))
            ))
            self.record("postgres-snapshot", {
                "job_id": job_id, "job": model_columns(job),
                "items": [model_columns(item) | {"result": model_columns(item.result)}
                          for item in items],
            })
            return job, items

    async def finished(self, job_id, timeout=60):
        async def load():
            job, items = await self.snapshot(job_id)
            if job and job.status in TERMINAL and all(i.finished_at for i in items):
                return job, items

        return await until(load, timeout)

    async def close(self):
        try:
            await self.stop("worker")
        finally:
            try:
                await self.stop("api")
            finally:
                await self.engine.dispose()
                self.redis.close()


def model_columns(model):
    if model is None:
        return None
    return {column.key: getattr(model, column.key)
            for column in inspect(type(model)).column_attrs}
