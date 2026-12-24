"""Async slicing job queue backed by Redis/Huey when configured, with thread-pool fallback."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading
import time
from typing import Literal
import uuid

from pydantic import BaseModel, Field

try:
    from .config import get_settings
    from .iga_slicer import slice_conformal_toolpath
    from .schemas import SliceRequest, SliceResponse
except ImportError:
    from config import get_settings
    from iga_slicer import slice_conformal_toolpath
    from schemas import SliceRequest, SliceResponse

JobStatus = Literal["queued", "running", "completed", "failed"]


class JobSubmitResponse(BaseModel):
    """Immediate acknowledgement returned by ``POST /api/jobs/slice``."""

    job_id: str
    status: JobStatus = "queued"
    queue_backend: str = "thread_pool"


class JobStatusResponse(BaseModel):
    """Status, progress, and completed ``SliceResponse`` payload returned by ``GET /api/jobs/{job_id}``."""

    job_id: str
    status: JobStatus
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    created_at: float
    updated_at: float
    error: str | None = None
    result: SliceResponse | None = None


class SliceJobManager:
    """Manages asynchronous IGA slicing jobs with Redis/Huey support and in-process fallback."""

    def __init__(self, max_workers: int = 2, max_retained_jobs: int = 200) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, JobStatusResponse] = {}
        self._max_retained_jobs = max_retained_jobs
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="iga-job")
        self._huey = None
        self._huey_task = None
        self.backend_name = "thread_pool"

        settings = get_settings()
        if settings.REDIS_URL:
            self._init_redis_huey(settings.REDIS_URL)

    def _init_redis_huey(self, redis_url: str) -> None:
        try:
            from huey import RedisHuey  # type: ignore[import-not-found]

            huey_app = RedisHuey("iga_slicer_jobs", url=redis_url)

            @huey_app.task()
            def _run_huey_slice(job_id: str, req_dict: dict[str, object]) -> dict[str, object]:
                req = SliceRequest.model_validate(req_dict)
                res = slice_conformal_toolpath(req)
                return res.model_dump()

            self._huey = huey_app
            self._huey_task = _run_huey_slice
            self.backend_name = "redis_huey"
        except Exception:
            # Fall back cleanly to local thread pool if redis/huey driver is unavailable
            self._huey = None
            self._huey_task = None
            self.backend_name = "thread_pool"

    def _prune_old_jobs(self) -> None:
        if len(self._jobs) <= self._max_retained_jobs:
            return
        ordered = sorted(self._jobs.values(), key=lambda j: j.created_at)
        for stale in ordered[: len(self._jobs) - self._max_retained_jobs]:
            self._jobs.pop(stale.job_id, None)

    def _execute_local(self, job_id: str, req: SliceRequest) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            self._jobs[job_id] = job.model_copy(
                update={"status": "running", "progress": 0.2, "updated_at": time.time()}
            )

        try:
            result = slice_conformal_toolpath(req)
            with self._lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    self._jobs[job_id] = job.model_copy(
                        update={
                            "status": "completed",
                            "progress": 1.0,
                            "updated_at": time.time(),
                            "result": result,
                        }
                    )
        except Exception as exc:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    self._jobs[job_id] = job.model_copy(
                        update={
                            "status": "failed",
                            "progress": 1.0,
                            "updated_at": time.time(),
                            "error": str(exc),
                        }
                    )

    def enqueue_slice(self, req: SliceRequest) -> JobSubmitResponse:
        """Queue a slicing job and return its ``job_id`` immediately."""
        job_id = uuid.uuid4().hex
        now = time.time()
        record = JobStatusResponse(
            job_id=job_id,
            status="queued",
            progress=0.0,
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._jobs[job_id] = record
            self._prune_old_jobs()

        if self._huey_task is not None:
            try:
                self._huey_task(job_id, req.model_dump())
                return JobSubmitResponse(
                    job_id=job_id,
                    status="queued",
                    queue_backend=self.backend_name,
                )
            except Exception:
                # Gracefully degrade to local thread pool if Redis broker is unreachable at enqueue time
                pass

        self._executor.submit(self._execute_local, job_id, req)
        return JobSubmitResponse(
            job_id=job_id,
            status="queued",
            queue_backend="thread_pool",
        )

    def get_job(self, job_id: str) -> JobStatusResponse | None:
        """Retrieve current status and optional result for ``job_id``."""
        with self._lock:
            return self._jobs.get(job_id)

    def check_readiness(self) -> tuple[bool, dict[str, object]]:
        """Check queue/executor readiness without executing an IGA solve."""
        info: dict[str, object] = {
            "backend": self.backend_name,
            "active_jobs": len(self._jobs),
        }
        if self._huey is not None:
            try:
                # Ping Redis storage when configured
                self._huey.storage.conn.ping()
                info["redis_connected"] = True
                return True, info
            except Exception as exc:
                info["redis_connected"] = False
                info["error"] = str(exc)
                return False, info
        info["thread_pool_ready"] = not self._executor._shutdown
        return not self._executor._shutdown, info


_JOB_MANAGER: SliceJobManager | None = None


def get_job_manager() -> SliceJobManager:
    """Return the singleton SliceJobManager."""
    global _JOB_MANAGER
    if _JOB_MANAGER is None:
        _JOB_MANAGER = SliceJobManager()
    return _JOB_MANAGER
