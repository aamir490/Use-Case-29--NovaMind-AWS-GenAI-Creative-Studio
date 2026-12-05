from datetime import datetime, timezone
from threading import RLock
from typing import Dict, Iterable, Optional, Tuple

from backend.domain.models import IdempotencyConflict, JobRecord
from backend.repositories.dynamodb import QuotaExceeded


class InMemoryJobStore:
    """Thread-safe test double with the same state-machine semantics as DynamoDB."""
    def __init__(self):
        self.jobs: Dict[str, JobRecord] = {}
        self.idempotency: Dict[Tuple[str, str], Tuple[str, str]] = {}
        self.daily_counts: Dict[Tuple[str, str], int] = {}
        self.global_daily_counts: Dict[str, int] = {}
        self.global_daily_cost_microusd: Dict[str, int] = {}
        self.usage_month: Dict[Tuple[str, str], dict] = {}
        self.lock = RLock()

    def find_idempotent(self, user_id: str, key_hash: str) -> Optional[JobRecord]:
        with self.lock:
            entry = self.idempotency.get((user_id, key_hash))
            return self.jobs.get(entry[0]) if entry else None

    def save(self, job: JobRecord) -> None:
        with self.lock:
            self.jobs[job.job_id] = job
            self.idempotency[(job.user_id, job.idempotency_key_hash)] = (job.job_id, job.request_fingerprint)

    def create_idempotent(self, job: JobRecord, daily_limit: int, global_daily_limit: int = 1000, estimated_cost_microusd: int = 0, global_daily_cost_limit_microusd: int = 2000000) -> JobRecord:
        with self.lock:
            entry = self.idempotency.get((job.user_id, job.idempotency_key_hash))
            if entry and entry[0] not in self.jobs:
                raise IdempotencyConflict("Idempotency key refers to a deleted job")
            existing = self.find_idempotent(job.user_id, job.idempotency_key_hash)
            if existing:
                if existing.request_fingerprint != job.request_fingerprint:
                    raise IdempotencyConflict("Idempotency key was reused for a different request")
                return existing
            day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            quota_key = (job.user_id, day)
            if self.daily_counts.get(quota_key, 0) >= daily_limit:
                raise QuotaExceeded("Daily generation quota exceeded")
            if self.global_daily_counts.get(day, 0) >= global_daily_limit:
                raise QuotaExceeded("Global daily generation quota exceeded")
            if self.global_daily_cost_microusd.get(day, 0) + estimated_cost_microusd > global_daily_cost_limit_microusd:
                raise QuotaExceeded("Global daily estimated-cost quota exceeded")
            self.daily_counts[quota_key] = self.daily_counts.get(quota_key, 0) + 1
            self.global_daily_counts[day] = self.global_daily_counts.get(day, 0) + 1
            self.global_daily_cost_microusd[day] = self.global_daily_cost_microusd.get(day, 0) + estimated_cost_microusd
            self.save(job)
            return job

    def get_owned(self, user_id: str, job_id: str) -> Optional[JobRecord]:
        with self.lock:
            job = self.jobs.get(job_id)
            return job if job and job.user_id == user_id else None

    def get_by_job_id(self, job_id: str) -> Optional[JobRecord]:
        with self.lock: return self.jobs.get(job_id)

    def list_owned(self, user_id: str, limit: int) -> list[JobRecord]:
        with self.lock:
            jobs = [job for job in self.jobs.values() if job.user_id == user_id]
            return sorted(jobs, key=lambda job: job.created_at, reverse=True)[:max(1, min(limit, 100))]

    def delete_owned(self, user_id: str, job_id: str) -> Optional[JobRecord]:
        with self.lock:
            job = self.get_owned(user_id, job_id)
            if not job: return None
            if job.status not in {"SUCCEEDED", "FAILED", "CANCELLED", "DELETING"}:
                raise ValueError("Only terminal jobs can be deleted")
            job.status = "DELETING"
            return job

    def finalize_delete(self, user_id: str, job_id: str) -> Optional[JobRecord]:
        with self.lock:
            job = self.get_owned(user_id, job_id)
            if not job or job.status != "DELETING": return None
            del self.jobs[job_id]
            return job

    def claim(self, user_id: str, job_id: str, max_attempts: int, primary_key: Optional[dict] = None) -> Optional[JobRecord]:
        with self.lock:
            job = self.get_owned(user_id, job_id)
            if not job or job.status not in {"QUEUED", "RETRYING"} or job.attempts >= max_attempts:
                return None
            job.status = "PROCESSING"
            job.attempts += 1
            job.updated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            return job

    def transition(self, user_id: str, job_id: str, expected: str, next_status: str, **updates) -> Optional[JobRecord]:
        with self.lock:
            expected_updated_at = updates.pop("expected_updated_at", None)
            job = self.get_owned(user_id, job_id)
            if not job or job.status != expected or (expected_updated_at is not None and job.updated_at != expected_updated_at): return None
            job.status = next_status
            job.updated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            for key, value in updates.items(): setattr(job, key, value)
            if next_status == "SUCCEEDED" and "estimated_cost_microusd" in updates:
                month = datetime.now(timezone.utc).strftime("%Y-%m")
                for owner in (user_id, "*"):
                    summary = self.usage_month.setdefault((owner, month), {"completed_jobs": 0, "estimated_cost_microusd": 0, "providers": {}})
                    summary["completed_jobs"] += 1
                    summary["estimated_cost_microusd"] += int(updates["estimated_cost_microusd"])
                    provider = updates.get("provider_name", "unknown")
                    summary["providers"][provider] = summary["providers"].get(provider, 0) + 1
            return job

    def stale(self, statuses: Iterable[str], cutoff_iso: str, limit: int) -> list[JobRecord]:
        with self.lock:
            allowed = set(statuses)
            candidates = [job for job in self.jobs.values() if job.status in allowed and job.updated_at < cutoff_iso]
            return sorted(candidates, key=lambda job: job.updated_at)[:limit]

    def get_usage(self, user_id: str, daily_limit: int) -> dict:
        now = datetime.now(timezone.utc)
        with self.lock:
            monthly = dict(self.usage_month.get((user_id, now.strftime("%Y-%m")), {}))
            monthly.setdefault("completed_jobs", 0); monthly.setdefault("estimated_cost_microusd", 0); monthly.setdefault("providers", {})
            today = self.daily_counts.get((user_id, now.strftime("%Y-%m-%d")), 0)
        return {"month": now.strftime("%Y-%m"), "daily_limit": daily_limit, "daily_jobs": today, "cost_basis": "estimated successful inference only", "pricing_version": "cloudflare-workers-ai-2026-12-04", **monthly}

    def admin_overview(self, limit: int) -> dict:
        now = datetime.now(timezone.utc)
        with self.lock:
            usage = dict(self.usage_month.get(("*", now.strftime("%Y-%m")), {}))
            monthly_jobs = [job for job in self.jobs.values() if job.created_at.startswith(now.strftime("%Y-%m"))]
            jobs = sorted(monthly_jobs, key=lambda item: item.created_at, reverse=True)[:max(1, min(limit, 100))]
            counts = {status: sum(job.status == status for job in monthly_jobs) for status in ("QUEUED", "PROCESSING", "RETRYING", "SUCCEEDED", "FAILED", "CANCELLED")}
            usage.setdefault("cost_basis", "estimated successful inference only")
            usage.setdefault("pricing_version", "cloudflare-workers-ai-2026-12-04")
            return {"month": now.strftime("%Y-%m"), "status_count_period_basis": "job creation month", "usage_period_basis": "successful completion month", "recent_jobs_per_status_limit": max(1, min(limit, 100)), "usage": usage, "status_counts": counts, "recent_jobs": [job.public("admin") | {"user_id": job.user_id, "model": job.request.model, "provider": getattr(job, "provider_name", None), "estimated_cost_microusd": getattr(job, "estimated_cost_microusd", 0)} for job in jobs]}


class InMemoryQueue:
    def __init__(self):
        self.messages: list[dict] = []
        self.lock = RLock()

    def publish(self, job: JobRecord) -> None:
        with self.lock:
            self.messages.append({"job_id": job.job_id, "user_id": job.user_id})
