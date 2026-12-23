"""Lightweight background job controller plugin for DevAgent."""

from __future__ import annotations

import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ManagedJob:
    job_id: str
    command: str
    cwd: str
    process: subprocess.Popen[str]
    started_at: float = field(default_factory=time.time)
    output_lines: list[str] = field(default_factory=list)


class JobController:
    """Tracks bounded background shell jobs started by DevAgent."""

    def __init__(self, *, max_lines: int = 400) -> None:
        self._max_lines = max_lines
        self._lock = threading.Lock()
        self._jobs: dict[str, ManagedJob] = {}

    def start(self, command: str, *, cwd: Path | str | None = None) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:8]
        work_dir = str(cwd or Path.cwd())
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", command],
            cwd=work_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        job = ManagedJob(job_id=job_id, command=command, cwd=work_dir, process=proc)
        with self._lock:
            self._jobs[job_id] = job

        def _drain() -> None:
            if proc.stdout is None:
                return
            for line in proc.stdout:
                with self._lock:
                    job.output_lines.append(line.rstrip("\n"))
                    if len(job.output_lines) > self._max_lines:
                        job.output_lines = job.output_lines[-self._max_lines:]

        threading.Thread(target=_drain, daemon=True, name=f"DevJob-{job_id}").start()
        return {"job_id": job_id, "pid": proc.pid, "status": "running"}

    def status(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return {"success": False, "error": f"Unknown job_id: {job_id}"}
            rc = job.process.poll()
            return {
                "success": True,
                "job_id": job.job_id,
                "pid": job.process.pid,
                "running": rc is None,
                "exit_code": rc,
                "elapsed_s": round(time.time() - job.started_at, 2),
                "lines": len(job.output_lines),
            }

    def logs(self, job_id: str, *, tail: int = 80) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return {"success": False, "error": f"Unknown job_id: {job_id}"}
            return {
                "success": True,
                "job_id": job.job_id,
                "output": "\n".join(job.output_lines[-max(1, tail):]),
            }

    def stop(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return {"success": False, "error": f"Unknown job_id: {job_id}"}
        if job.process.poll() is None:
            job.process.terminate()
            try:
                job.process.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                job.process.kill()
        return {"success": True, "job_id": job_id, "exit_code": job.process.poll()}

