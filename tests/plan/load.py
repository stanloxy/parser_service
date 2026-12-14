"""Run controlled k6 profiles against the isolated parser test stand."""
import argparse
import asyncio
import csv
import json
import math
import os
import shlex
import signal
import socket
import statistics
import subprocess
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import select, text

from app.db.models.job import Job
from app.db.models.job_item import JobItem
from app.db.models.parse_result import ParseResultModel
from tests.plan.stand import QUEUE, TERMINAL, Stand


@dataclass(frozen=True)
class Phase:
    name: str
    duration: int
    intensity: int


@dataclass(frozen=True)
class Profile:
    kind: str
    size: int
    delay: float
    phases: tuple[Phase, ...]
    repeats: int = 3
    workers: int = 4
    errors: bool = False
    mixed: bool = False


def phases(warmup, seconds, intensity):
    warm = (Phase("warmup", warmup, intensity),) if warmup else ()
    return (*warm, Phase("measure", seconds, intensity))


def profiles(soak_clients):
    cases = {
        "N01": Profile("closed", 1, 0.2, phases(60, 180, 1)),
        "N04": Profile("batch", 100, 1, (Phase("measure", 1800, 20),)),
        "N05": Profile("closed", 1, 0.2, (
            Phase("warmup", 60, 5), Phase("steady", 120, 5),
            Phase("spike", 60, 50), Phase("recovery", 180, 5),
        )),
        "N07": Profile("closed", 10, 0.2, phases(60, 180, 5), errors=True),
        "N11": Profile("open", 10, 1, phases(0, 240, 2)),
    }
    if soak_clients:
        cases["N06"] = Profile("closed", 1, 0.2, phases(60, 1800, soak_clients), repeats=2)
    for index, clients in enumerate((1, 5, 10, 20, 50), 1):
        cases[f"N02.{index}"] = Profile("closed", 1, 0.2, phases(60, 180, clients))
    for index, size in enumerate((1, 10, 100, 500), 1):
        cases[f"N03.{index}"] = Profile("closed", size, 0.2, phases(60, 180, 5))
    for index, rate in enumerate((1, 2, 5, 10), 1):
        cases[f"N08.{index}"] = Profile("open", 1, 0.2, phases(60, 180, rate))
    for index, rate in enumerate((0, 5, 20, 50)):
        cases[f"N09.{index}"] = Profile("read", 10, 1, phases(0, 120, rate))
    for index in (0, 1):
        cases[f"N10.{index}"] = Profile("closed", 10, 0.2, phases(60, 300, 5), mixed=bool(index))
    for index, workers in enumerate((1, 2, 4), 1):
        cases[f"N12.{index}"] = Profile("open", 1, 0.2, phases(60, 180, 10), workers=workers)
    return cases


def k6_scenarios(profile, cap):
    scenarios = {}
    seconds = 0
    for phase in profile.phases:
        duration = min(cap, phase.duration) if cap and profile.kind != "batch" else phase.duration
        common = dict(startTime=f"{seconds}s",
                      gracefulStop="30m" if profile.kind == "closed" else "5s")
        seconds += duration
        if profile.kind == "batch":
            scenarios[phase.name] = dict(common, executor="shared-iterations", vus=1,
                                         iterations=phase.intensity, maxDuration=f"{duration}s")
        elif profile.kind == "closed":
            scenarios[phase.name] = dict(common, executor="constant-vus", vus=phase.intensity,
                                         duration=f"{duration}s")
        elif phase.intensity:
            scenarios[phase.name] = dict(
                common, executor="constant-arrival-rate", rate=phase.intensity, timeUnit="1s",
                duration=f"{duration}s", preAllocatedVUs=min(60, 5 + phase.intensity),
                maxVUs=max(20, 3 * phase.intensity),
            )
    return scenarios, seconds


def read_lines(path, *, k6=False):
    if not path.exists():
        return []
    events = []
    with path.open() as stream:
        for line in stream:
            if not line.endswith("\n"):
                continue
            if k6 and not line.startswith("{"):
                continue
            value = json.loads(line)
            if k6:
                message = value.get("msg", "")
                if not message.startswith('{"event":'):
                    continue
                value = json.loads(message)
            events.append(value)
    return events


async def database_progress(stand):
    async with stand.sessions() as session:
        return (await session.execute(text("""
            SELECT (SELECT count(*) FROM job_items WHERE finished_at IS NOT NULL) AS finished,
                   (SELECT count(*) FROM job_items WHERE status = 'failed') AS failed,
                   (SELECT count(*) FROM job_items WHERE status IN ('queued', 'running')) AS pending,
                   (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()) AS connections
        """))).one()


def inspect_worker(stand):
    if "worker" not in stand.processes:
        return 0, 0
    from celery import Celery

    client = Celery(broker=stand.env["REDIS_URL"])
    try:
        inspector = client.control.inspect(destination=["plan@localhost"], timeout=0.25)
        active = inspector.active()
        reserved = inspector.reserved()
        if active is None or reserved is None:
            return None, None
        return sum(map(len, active.values())), sum(map(len, reserved.values()))
    finally:
        client.close()


async def sample(stand, samples, stop):
    csv_path = stand.path / "stand.csv"
    fields = ("at", "ready", "active", "reserved", "finished", "failed", "pending", "pg_connections")
    with csv_path.open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        while not stop.is_set():
            begin = time.monotonic()
            active, reserved = await asyncio.to_thread(inspect_worker, stand)
            finished, failed, pending, connections = await database_progress(stand)
            ready = sum(stand.redis.llen(key) for key in stand.redis.scan_iter(
                match=QUEUE + "*", _type="list",
            ))
            row = dict(at=time.time(), ready=ready, active=active, reserved=reserved,
                       finished=finished, failed=failed, pending=pending, pg_connections=connections)
            samples.append(row)
            writer.writerow(row)
            stream.flush()
            await asyncio.sleep(max(0, 1 - (time.monotonic() - begin)))


async def resources(stand, generator, stop):
    docker_stats = os.environ.get("PARSER_PLAN_DOCKER_STATS")
    with (stand.path / "resources.jsonl").open("w") as stream:
        while not stop.is_set():
            processes = {"k6": getattr(generator, "pid", None)} | {
                name: proc.pid for name, proc in stand.processes.items()
            }
            result = await asyncio.to_thread(
                subprocess.run, ["ps", "-axo", "pid=,ppid=,pcpu=,rss="],
                capture_output=True, text=True, timeout=3,
            )
            pids = {pid for pid in processes.values() if pid is not None}
            rows = [line.split() for line in result.stdout.splitlines()]
            tree = [row for row in rows if int(row[0]) in pids or int(row[1]) in pids]
            redis_info = stand.redis.info()
            sample = dict(at=time.time(), processes=processes, ps=tree,
                          redis={key: redis_info[key] for key in (
                              "used_memory", "used_cpu_sys", "used_cpu_user", "redis_version",
                          )})
            if docker_stats:
                docker = await asyncio.to_thread(
                    subprocess.run, shlex.split(docker_stats),
                    capture_output=True, text=True, timeout=10,
                )
                sample["docker_stats"] = docker.stdout if not docker.returncode else docker.stderr
            stream.write(json.dumps(sample) + "\n")
            stream.flush()
            await asyncio.sleep(5)


async def observe_jobs(stand, events_path, seeded, stop, completed):
    seen = {}
    seed_times = {entry["id"]: entry for entry in seeded}
    async with httpx.AsyncClient(base_url=stand.base_url, trust_env=False) as client:
        with (stand.path / "collector.jsonl").open("w") as stream:
            while not stop.is_set():
                for row in read_lines(events_path, k6=True):
                    if row["event"] == "post" and row["id"]:
                        seen.setdefault(row["id"], row)
                    elif row["event"] == "complete":
                        completed.setdefault(row["id"], row)
                seen.update(seed_times)
                remaining = [job_id for job_id in seen if job_id not in completed]
                for start in range(0, len(remaining), 20):
                    ids = remaining[start:start + 20]
                    responses = await asyncio.gather(
                        *(client.get(f"/v1/jobs/{job_id}") for job_id in ids),
                        return_exceptions=True,
                    )
                    for job_id, response in zip(ids, responses):
                        now = time.time() * 1000
                        if isinstance(response, httpx.HTTPError):
                            row = dict(id=job_id, error=str(response), at=now)
                        else:
                            row = dict(id=job_id, http_status=response.status_code, at=now)
                            if response.status_code == 200:
                                data = response.json()
                                if data["id"] != job_id:
                                    raise AssertionError(f"Collector returned wrong job for {job_id}")
                                row["status"] = data["status"]
                                if data["status"] in TERMINAL:
                                    completed[job_id] = row | {
                                        "elapsed": now - seen[job_id]["at"],
                                        "phase": seen[job_id]["phase"],
                                    }
                        stream.write(json.dumps(row) + "\n")
                    stream.flush()
                await asyncio.sleep(5)


async def preload(stand, offset):
    seeded = []
    async with httpx.AsyncClient(base_url=stand.base_url, trust_env=False) as client:
        for index in range(100):
            urls = [f"https://www.youtube.com/watch?v={offset * 100000000 + index * 1000 + j:011d}"
                    for j in range(1, 11)]
            response = await client.post("/v1/jobs", json={"items": [
                {"url": url, "platform": "youtube"} for url in urls
            ]})
            assert response.status_code == 202, response.text
            seeded.append(dict(id=response.json()["id"], urls=urls, phase="seed",
                               at=time.time() * 1000, status=202, event="post"))
    (stand.path / "seed.json").write_text(json.dumps(seeded))
    assert len(stand.messages()) == 1000
    return seeded


async def reconcile(stand, posts, profile):
    accepted = {UUID(row["id"]): row for row in posts if row["id"]}
    assert len(accepted) == sum(bool(row["id"]) for row in posts), "Repeated job UUID"
    issues = []
    snapshots = []
    failed_requests = {
        tuple(sorted(row["urls"])): row for row in posts if not row["id"]
    }
    async with stand.sessions() as session:
        jobs = (await session.scalars(select(Job))).all()
        items = (await session.scalars(select(JobItem))).all()
        results = (await session.scalars(select(ParseResultModel))).all()
        by_item = {result.job_item_id: result for result in results}
        assert len(by_item) == len(results)
        by_job = {}
        for item in items:
            by_job.setdefault(item.job_id, []).append(item)
        for job in jobs:
            rows = by_job.get(job.id, [])
            urls = Counter(item.url for item in rows)
            source = accepted.pop(job.id, None)
            if source is None:
                match = failed_requests.get(tuple(sorted(urls.elements())))
                issues.append(dict(job=str(job.id), issue="committed-without-202", request=match,
                                   urls=list(urls.elements())))
                continue
            if urls != Counter(source["urls"]) or job.total_items != len(source["urls"]):
                issues.append(dict(job=str(job.id), issue="wrong-items"))
            if job.status != ("partial" if profile.errors else "completed"):
                issues.append(dict(job=str(job.id), issue="job-status", actual=job.status))
            for item in rows:
                result = by_item.get(item.id)
                post_id = item.url.split("=")[-1]
                failed = profile.errors and post_id[-2:] in ("07", "08")
                correct_result = result and (
                    result.platform_post_id, result.canonical_url, result.views, result.likes,
                    result.comments, result.reposts,
                ) == (post_id, item.url, 1200, 0, 7, None)
                correct_error = (item.error_type, item.error_message) == (
                    "ParsingError", "Failed to parse YouTube video: " + item.url,
                )
                if failed:
                    valid = item.status == "failed" and correct_error and result is None
                else:
                    valid = (item.status == "completed" and correct_result
                             and item.error_type is item.error_message is None)
                if not valid or item.attempts != 1 or item.platform != "youtube":
                    issues.append(dict(item=str(item.id), job=str(job.id), issue="item-outcome",
                                       actual=item.status, attempts=item.attempts))
                snapshots.append(dict(
                    job=job.id, phase=source["phase"], item=item.id, url=item.url, status=item.status,
                    result=result.id if result else None, created_at=item.created_at,
                    started_at=item.started_at, finished_at=item.finished_at,
                    waiting_s=(item.started_at - item.created_at).total_seconds()
                    if item.started_at else None,
                ))
        issues.extend(dict(job=str(job_id), issue="missing-accepted-job") for job_id in accepted)
    (stand.path / "sql.json").write_text(json.dumps(snapshots, default=str, ensure_ascii=False))
    (stand.path / "integrity.json").write_text(json.dumps(issues, ensure_ascii=False, indent=2))
    return issues, snapshots


def percentiles(values):
    values = sorted(values)
    return {f"p{p}": values[math.ceil(len(values) * p / 100) - 1]
            for p in (50, 95, 99)} if values else {}


def summarize(events, samples, windows, completed, drained, dropped, snapshots):
    summary = {"drain_seconds": drained, "phases": {}}
    for name, (start, end, target) in windows.items():
        if end < start:
            continue
        rows = [row for row in samples if start <= row["at"] < end]
        window = {"start_epoch": start, "end_epoch": end,
                  "duration": end - start, "target_requests": target,
                  "dropped_iterations": dropped[name],
                  "queue_max": max((row["ready"] for row in rows), default=None),
                  "queue_at_boundary": rows[-1]["ready"] if rows else None,
                  "finished_elements": sum(
                      item["finished_at"] is not None
                      and start <= item["finished_at"].timestamp() < end for item in snapshots
                  )}
        seconds = max(end - start, 0.001)
        window["completion_rate"] = window["finished_elements"] / seconds
        for operation, status in (("post", 202), ("get", 200)):
            requests = [
                row for row in events
                if row["event"] == operation and row.get("phase") == name
                and (operation == "post" or start <= row["at"] / 1000 < end)
            ]
            succeeded = [row for row in requests if row["status"] == status]
            window[operation] = {
                "total": len(requests), "rate": len(requests) / seconds,
                "codes": dict(Counter(row["status"] for row in requests)),
                "errors": len(requests) - len(succeeded),
                "accepted_elements": sum(len(row["urls"]) for row in succeeded)
                if operation == "post" else None,
                **percentiles(row["duration"] for row in succeeded),
            }
        window["job_ms"] = percentiles(
            row["elapsed"] for row in completed.values() if row["phase"] == name
        )
        window["waiting_s"] = percentiles(
            item["waiting_s"] for item in snapshots
            if item["phase"] == name and item["waiting_s"] is not None
        )
        window["offered"] = window["get"]["total"] if window["post"]["total"] == 0 else (
            window["post"]["total"]
        )
        window["offer_deficit"] = max(0, target - window["offered"]) if target is not None else None
        summary["phases"][name] = window
    return summary


async def pause_and_restart_worker(stand, profile, generator, events_path, options):
    transitions = {}
    first = options.smoke_seconds or 60
    off = options.smoke_seconds or 60
    on = options.smoke_seconds or 120
    # One k6 stream runs across both transitions. Duration is extended below.
    await asyncio.sleep(first)
    transitions["stop_started"] = time.time()
    await stand.stop("worker")
    transitions["stopped"] = time.time()
    before = (await database_progress(stand)).finished
    await asyncio.sleep(off)
    after = (await database_progress(stand)).finished
    assert before == after, "Worker completion during full stop"
    stop_phase_end = time.time()
    stopped_posts = [
        row for row in read_lines(events_path, k6=True)
        if row["event"] == "post" and row["id"]
        and transitions["stopped"] <= row["sent"] / 1000
        and row["at"] / 1000 <= stop_phase_end
    ]
    stopped_items = set()
    for row in stopped_posts:
        _, items = await stand.snapshot(UUID(row["id"]))
        stopped_items.update(str(item.id) for item in items)
    queued = Counter(args[0] for _, _, args in stand.messages())
    assert len(stopped_items) == 10 * len(stopped_posts)
    assert all(queued[item_id] == 1 for item_id in stopped_items)
    assert stopped_posts, "No confirmed requests during the full stop"
    stand.record("worker-off", {
        "job_ids": [row["id"] for row in stopped_posts],
        "queued_items": {item_id: queued[item_id] for item_id in sorted(stopped_items)},
    })
    transitions["stopped_accepted"] = len(stopped_posts)
    transitions["start_started"] = time.time()
    await stand.start("worker", profile.workers)
    transitions["ready"] = time.time()
    await asyncio.sleep(on)
    transitions["end"] = time.time()
    if generator and generator.returncode is None:
        generator.send_signal(signal.SIGINT)
    return transitions


async def run_case(case, profile, repetition, options, offset):
    stand = Stand(
        options.output / case / str(repetition),
        os.environ["PARSER_PLAN_DATABASE_URL"], os.environ["PARSER_PLAN_REDIS_URL"],
    )
    stop = asyncio.Event()
    tasks = []
    generator = None
    try:
        await stand.reset()
        delay = min(profile.delay, 0.05) if options.smoke_seconds else profile.delay
        stand.set_control(delay=delay, errors=profile.errors, mixed=profile.mixed,
                          slow_delay=0.2 if options.smoke_seconds else 5)
        await stand.start("api")
        seeded = await preload(stand, offset) if profile.kind == "read" else []
        await stand.start("worker", profile.workers)
        scenarios, duration = k6_scenarios(profile, options.smoke_seconds)
        if case == "N11":
            duration = 600
            scenarios["measure"]["duration"] = f"{duration}s"
        events_path = stand.path / "k6-events.jsonl"
        config = dict(kind=profile.kind, size=profile.size, errors=profile.errors,
                      offset=offset, scenarios=scenarios, jobs=seeded)
        db_version = (await database_version(stand))
        versions = {
            "postgresql": db_version, "redis": stand.redis.info("server")["redis_version"],
            "k6": subprocess.check_output([options.k6, "version"], text=True).strip(),
            "host": socket.gethostname(), "cpu_count": os.cpu_count(),
        }
        (stand.path / "config.json").write_text(json.dumps(
            config | dict(versions=versions, workers=profile.workers, cap=options.smoke_seconds,
                          delay=delay, mixed=profile.mixed), indent=2,
        ))
        samples = []
        completed = {}
        tasks.append(asyncio.create_task(sample(stand, samples, stop)))
        if profile.kind == "read":
            await asyncio.sleep(30 if not options.smoke_seconds else 1)
            assert (await database_progress(stand)).pending > 0
        started = time.time()
        if scenarios:
            with events_path.open("wb") as log:
                generator = await asyncio.create_subprocess_exec(
                    options.k6, "run", "--quiet", "--log-format=json",
                    "--log-output=stdout",
                    f"--out=json={stand.path / 'k6-metrics.jsonl'}",
                    str(Path(__file__).with_name("load.js")),
                    env=os.environ | {"PLAN_CONFIG": json.dumps(config), "PLAN_URL": stand.base_url,
                                      "K6_NO_USAGE_REPORT": "true"},
                    stdout=log, stderr=asyncio.subprocess.STDOUT,
                )
        tasks.append(asyncio.create_task(resources(stand, generator, stop)))
        if profile.kind in ("open", "batch"):
            tasks.append(asyncio.create_task(observe_jobs(
                stand, events_path, seeded, stop, completed,
            )))
        transitions = (
            await pause_and_restart_worker(stand, profile, generator, events_path, options)
            if case == "N11" else {}
        )
        if generator:
            grace = options.drain_timeout if profile.kind == "closed" else 90
            status = await asyncio.wait_for(generator.wait(), duration + grace)
            assert status == 0 or (case == "N11" and status == 105), (
                events_path
            ).read_text()
        else:
            await asyncio.sleep(duration)
        ended = time.time()
        if profile.kind == "closed":
            ended = min(ended, started + duration)
        if transitions:
            ended = transitions["end"]
        metrics = read_lines(stand.path / "k6-metrics.jsonl")
        events = read_lines(events_path, k6=True)
        windows = phase_windows(profile, started, ended, options.smoke_seconds, transitions, events)
        dropped = Counter()
        for point in metrics:
            if point.get("type") == "Point" and point["metric"] == "dropped_iterations":
                data = point["data"]
                phase = data["tags"].get("scenario")
                if transitions:
                    at = datetime.fromisoformat(data["time"]).timestamp()
                    phase = next((name for name, (start, end, target) in windows.items()
                                  if start <= at < end), phase)
                dropped[phase] += int(data["value"])
        assert not any(row["event"] in ("bad-read", "bad-post") for row in events), events_path
        posts = seeded + [row for row in events if row["event"] == "post"]
        for row in events:
            if row["event"] == "complete":
                completed[row["id"]] = row
        deadline = time.monotonic() + options.drain_timeout
        while time.monotonic() <= deadline:
            for task in tasks:
                if task.done():
                    task.result()
            if samples and samples[-1]["at"] >= ended:
                row = samples[-1]
                if (row["ready"], row["pending"], row["active"], row["reserved"]) == (0, 0, 0, 0):
                    break
            await asyncio.sleep(1)
        else:
            await reconcile(stand, posts, profile)
            raise AssertionError(f"Drain timeout. Last sample: {samples[-1] if samples else None}")
        drained_at = samples[-1]["at"]
        for row in reversed(samples):
            if row["at"] < ended or (
                row["ready"], row["pending"], row["active"], row["reserved"]
            ) != (0, 0, 0, 0):
                break
            drained_at = row["at"]
        drained = max(0, drained_at - ended)
        if profile.kind in ("open", "batch"):
            deadline = time.monotonic() + 20
            accepted = {row["id"] for row in posts if row["id"]}
            while accepted - completed.keys() and time.monotonic() < deadline:
                await asyncio.sleep(0.5)
        for row in posts:
            if row["id"] in completed:
                completed[row["id"]]["phase"] = row["phase"]
        issues, snapshots = await reconcile(stand, posts, profile)
        summary = summarize(events, samples, windows, completed, drained, dropped, snapshots)
        if transitions:
            summary["transitions"] = transitions
        if case == "N06":
            start, end, _ = windows["measure"]
            buckets = {f"{index * 5}-{(index + 1) * 5}min": (t, min(t + 300, end), None)
                       for index, t in enumerate(range_window(start, end, 300))}
            measurement = [row for row in events if row.get("phase") == "measure"
                           and row["event"] in ("post", "get")]
            for row in measurement:
                at = row.get("sent", row["at"]) / 1000
                row["phase"] = next((key for key, (a, b, _) in buckets.items() if a <= at < b),
                                    "tail")
            summary["five_minute_windows"] = summarize(
                measurement, samples, buckets, {}, drained, Counter(), snapshots,
            )["phases"]
        if case in ("N10.0", "N10.1"):
            verify_delay_mix(stand, posts, profile, delay, options.smoke_seconds)
        if case == "N10.1":
            summary["waiting_by_delay_s"] = {
                label: percentiles(item["waiting_s"] for item in snapshots
                                   if (int(item["url"][-2:]) in (9, 10)) == slow
                                   and item["waiting_s"] is not None)
                for label, slow in (("short", False), ("long", True))
            }
        if case == "N05":
            start, end, _ = windows["steady"]
            baseline = [row["ready"] for row in samples if start <= row["at"] < end]
            start, end, _ = windows["recovery"]
            recovery = [row for row in samples if start <= row["at"] < end]
            recovery_seconds = None
            if baseline:
                for index in range(len(recovery) - 4):
                    if all(min(baseline) <= row["ready"] <= max(baseline)
                           for row in recovery[index:index + 5]):
                        recovery_seconds = recovery[index]["at"] - start
                        break
            summary["queue_recovery_seconds"] = recovery_seconds
        (stand.path / "summary.json").write_text(json.dumps(summary, indent=2))
        assert not issues, stand.path / "integrity.json"
        assert posts, "No POST workload observed"
        if case == "N04":
            assert len(posts) == 20, "N04 did not submit the planned 20 batches"
        print(f"{case} / {repetition}: {len(posts)} submitted, drain {drained:.1f}s", flush=True)
    finally:
        stop.set()
        if generator and generator.returncode is None:
            generator.kill()
            await generator.wait()
        try:
            await asyncio.gather(*tasks)
        finally:
            await stand.close()


def verify_delay_mix(stand, posts, profile, default_delay, smoke_seconds):
    expected_delays = {}
    slow_delay = 0.2 if smoke_seconds else 5
    for row in posts:
        if not row["id"]:
            continue
        for url in row["urls"]:
            is_slow = profile.mixed and url[-2:] in ("09", "10")
            expected_delays[url] = slow_delay if is_slow else default_delay
    calls = stand.calls("extract_info")
    actual_delays = {row["url"]: row["delay"] for row in calls}
    assert len(calls) == len(expected_delays)
    assert actual_delays == expected_delays


async def database_version(stand):
    async with stand.sessions() as session:
        return await session.scalar(text("SHOW server_version"))


def range_window(start, end, width):
    while start < end:
        yield start
        start += width


def phase_windows(profile, started, ended, cap, transitions, events):
    if transitions:
        stops = [("worker_up", started, transitions["stop_started"]),
                 ("worker_stopping", transitions["stop_started"], transitions["stopped"]),
                 ("worker_off", transitions["stopped"], transitions["start_started"]),
                 ("worker_starting", transitions["start_started"], transitions["ready"]),
                 ("worker_restarted", transitions["ready"], transitions["end"])]
        for row in events:
            for name, start, end in stops:
                if row["event"] == "post" and start <= row["sent"] / 1000 < end:
                    row["phase"] = name
                    break
        return {name: (start, end, round((end - start) * 2)) for name, start, end in stops}
    if profile.kind == "batch":
        sent = [row["sent"] / 1000 for row in events if row["event"] == "post"]
        received = [row["at"] / 1000 for row in events if row["event"] == "post"]
        return {"measure": (min(sent, default=started), max(received, default=ended), 20)}
    result = {}
    for phase in profile.phases:
        duration = min(cap, phase.duration) if cap else phase.duration
        target = phase.intensity * duration if profile.kind in ("open", "read") else None
        origin = next((row["phaseStart"] / 1000 for row in events
                       if row.get("phase") == phase.name and row.get("phaseStart")), started)
        result[phase.name] = (origin, origin + duration, target)
        started = origin + duration
    return result


def choose_soak_clients(root):
    for index, clients in reversed(list(enumerate((1, 5, 10, 20, 50), 1))):
        repetitions = sorted((root / f"N02.{index}").glob("*/summary.json"))
        if len(repetitions) != 3:
            continue
        stable = []
        for summary_path in repetitions:
            config = json.loads(summary_path.with_name("config.json").read_text())
            if config["cap"] or json.loads(summary_path.with_name("integrity.json").read_text()):
                break
            with summary_path.with_name("stand.csv").open() as stream:
                rows = list(csv.DictReader(stream))
            summary = json.loads(summary_path.read_text())
            start = summary["phases"]["measure"]["start_epoch"]
            first = [int(row["ready"]) for row in rows if start <= float(row["at"]) < start + 60]
            last = [int(row["ready"]) for row in rows if start + 120 <= float(row["at"]) < start + 180]
            stable.append(first and last and statistics.median(last) <= statistics.median(first))
        if len(stable) == 3 and all(stable):
            return clients
    return None


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+", help="N01, N02.1, … or minimum / all")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--k6", default="k6")
    parser.add_argument("--repeat", type=int, choices=(1, 2, 3))
    parser.add_argument("--smoke-seconds", type=int, help="Shorten timed phases for harness QA")
    parser.add_argument("--drain-timeout", type=int, default=1800)
    options = parser.parse_args()
    if options.smoke_seconds is not None and options.smoke_seconds < 1:
        parser.error("--smoke-seconds must be positive")
    if not all(os.environ.get(f"PARSER_PLAN_{service}_URL") for service in ("DATABASE", "REDIS")):
        parser.error("Set PARSER_PLAN_DATABASE_URL and PARSER_PLAN_REDIS_URL")
    options.output = options.output.resolve()
    cases = profiles(None)
    ordered = []
    for selector in options.cases:
        if selector == "minimum":
            ordered.extend(key for key in cases
                           if key.split(".")[0] in ("N01", "N02", "N03", "N04", "N08"))
        elif selector == "all":
            ordered.extend(sorted([*cases, "N06"]))
        elif selector == "N06" or selector in cases:
            ordered.append(selector)
        else:
            parser.error(f"Unknown profile {selector}")
    for case in dict.fromkeys(ordered):
        profile = cases.get(case)
        if case == "N06":
            clients = choose_soak_clients(options.output)
            if clients is None:
                options.output.mkdir(parents=True, exist_ok=True)
                (options.output / "N06-skipped.txt").write_text(
                    "No N02 tier met the queue stability condition across three verified runs.\n"
                )
                print("N06 skipped: no qualifying N02 tier", flush=True)
                continue
            profile = profiles(clients)[case]
        for repetition in range(1, (options.repeat or profile.repeats) + 1):
            folder = options.output / case / str(repetition)
            if folder.exists():
                raise FileExistsError(folder)
            case_index = sorted([*cases, "N06"]).index(case)
            offset = case_index * 20 + repetition * 5
            await run_case(case, profile, repetition, options, offset)


if __name__ == "__main__":
    asyncio.run(main())
