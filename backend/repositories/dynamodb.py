import json
import time
from datetime import datetime, timezone, timedelta
from typing import Iterable, Optional

from backend.domain.models import GenerationRequest, IdempotencyConflict, JobRecord
from backend.costing import PRICING_VERSION
from backend.repositories.protocols import JobStore


class QuotaExceeded(RuntimeError):
    pass


def _s(value): return {"S": str(value)}
def _n(value): return {"N": str(int(value))}
def _bool(value): return {"BOOL": bool(value)}


def _attr(item, name, default=None):
    value = item.get(name)
    if value is None:
        return default
    if "S" in value: return value["S"]
    if "N" in value: return int(value["N"])
    if "BOOL" in value: return value["BOOL"]
    if "SS" in value: return list(value["SS"])
    if "L" in value: return [_attr({"v": entry}, "v") for entry in value["L"]]
    return default


def _conditional_failure(exc: Exception) -> bool:
    code = getattr(getattr(exc, "response", {}), "get", lambda *_: None)("Error", {}).get("Code") if getattr(exc, "response", None) else None
    return code == "TransactionCanceledException" or code == "ConditionalCheckFailedException"


class DynamoDbJobStore(JobStore):
    def __init__(self, table_name: str, region: str = "us-east-1", client=None, retention_days: int = 30):
        if not table_name:
            raise ValueError("DynamoDB table name is required")
        if client is None:
            import boto3
            client = boto3.client("dynamodb", region_name=region)
        self.client = client
        self.table_name = table_name
        self.retention_days = retention_days

    @staticmethod
    def _keys(user_id: str, job_id: str):
        return {"pk": _s(f"USER#{user_id}"), "sk": _s(job_id)}

    def _item(self, job: JobRecord) -> dict:
        request = job.request
        expires = job.expires_at or int(time.time() + self.retention_days * 86400)
        return {
            "pk": _s(f"USER#{job.user_id}"), "sk": _s(f"JOB#{job.created_at}#{job.job_id}"),
            "job_id": _s(job.job_id), "user_id": _s(job.user_id), "status": _s(job.status),
            "created_at": _s(job.created_at), "updated_at": _s(job.updated_at),
            "operation": _s(request.operation), "model": _s(request.model), "prompt": _s(request.prompt),
            "negative_prompt": _s(request.negative_prompt or ""),
            "source_object_key": _s(request.source_object_key or ""), "mask_object_key": _s(request.mask_object_key or ""),
            "width": _n(request.width), "height": _n(request.height),
            "metadata": _s(json.dumps(request.metadata, separators=(",", ":"))),
            "request_fingerprint": _s(job.request_fingerprint), "idempotency_key_hash": _s(job.idempotency_key_hash),
            "attempts": _n(job.attempts), "output_object_keys": {"L": [_s(key) for key in job.output_object_keys]},
            "provider_attempts": _s(json.dumps(job.provider_attempts, separators=(",", ":"))),
            "inference_authorized": _bool(job.inference_authorized),
            "status_counted": _bool(True),
            "expires_at": _n(expires), "job_index": _s(job.job_id),
        }

    def _from_item(self, item: dict) -> JobRecord:
        request = GenerationRequest(
            operation=_attr(item, "operation"), model=_attr(item, "model"), prompt=_attr(item, "prompt"),
            negative_prompt=_attr(item, "negative_prompt") or None,
            source_object_key=_attr(item, "source_object_key") or None,
            mask_object_key=_attr(item, "mask_object_key") or None,
            width=_attr(item, "width", 1024), height=_attr(item, "height", 1024),
            metadata=json.loads(_attr(item, "metadata", "{}")),
        )
        record = JobRecord(
            job_id=_attr(item, "job_id"), user_id=_attr(item, "user_id"), request=request,
            request_fingerprint=_attr(item, "request_fingerprint"), idempotency_key_hash=_attr(item, "idempotency_key_hash"),
            status=_attr(item, "status", "QUEUED"), created_at=_attr(item, "created_at"), updated_at=_attr(item, "updated_at"),
            output_object_keys=_attr(item, "output_object_keys", []), error_code=_attr(item, "error_code"),
            attempts=_attr(item, "attempts", 0), expires_at=_attr(item, "expires_at"),
            provider_attempts=json.loads(_attr(item, "provider_attempts", "[]")),
            inference_authorized=_attr(item, "inference_authorized", False),
        )
        record.provider_name = _attr(item, "provider_name")
        record.estimated_cost_microusd = _attr(item, "estimated_cost_microusd", 0)
        record.pricing_version = _attr(item, "pricing_version")
        return record

    def _get_item(self, user_id: str, job_id: str) -> Optional[dict]:
        return self._get_item_consistent(user_id, job_id)

    def _get_item_consistent(self, user_id: str, job_id: str) -> Optional[dict]:
        kwargs = {"TableName": self.table_name, "KeyConditionExpression": "#pk = :pk AND begins_with(#sk, :prefix)", "FilterExpression": "job_id = :job_id", "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"}, "ExpressionAttributeValues": {":pk": _s(f"USER#{user_id}"), ":prefix": _s("JOB#"), ":job_id": _s(job_id)}, "ConsistentRead": True}
        while True:
            response = self.client.query(**kwargs)
            for item in response.get("Items", []):
                if _attr(item, "user_id") == user_id and _attr(item, "job_id") == job_id:
                    return item
            cursor = response.get("LastEvaluatedKey")
            if not cursor:
                return None
            kwargs["ExclusiveStartKey"] = cursor

    def _get_idempotent(self, user_id: str, key_hash: str) -> Optional[dict]:
        response = self.client.get_item(TableName=self.table_name, Key={"pk": _s(f"USER#{user_id}"), "sk": _s(f"IDEMPOTENCY#{key_hash}")}, ConsistentRead=True)
        return response.get("Item")

    def _status_counter(self, month: str, status: str, delta: int):
        expires = int((datetime.now(timezone.utc) + timedelta(days=90)).timestamp())
        return {"Update": {"TableName": self.table_name,
                "Key": {"pk": _s("ADMIN#STATUS"), "sk": _s(f"MONTH#{month}#STATUS#{status}")},
                "UpdateExpression": "SET expires_at = :expires ADD job_count :delta",
                "ExpressionAttributeValues": {":expires": _n(expires), ":delta": _n(delta)}}}

    def create_idempotent(self, job: JobRecord, daily_limit: int, global_daily_limit: int = 1000, estimated_cost_microusd: int = 0, global_daily_cost_limit_microusd: int = 2000000) -> JobRecord:
        item = self._item(job)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        quota_key = {"pk": _s(f"USER#{job.user_id}"), "sk": _s(f"QUOTA#{today}")}
        expires = int((datetime.now(timezone.utc) + timedelta(days=2)).timestamp())
        idempotency = {"pk": _s(f"USER#{job.user_id}"), "sk": _s(f"IDEMPOTENCY#{job.idempotency_key_hash}"), "job_id": _s(job.job_id), "request_fingerprint": _s(job.request_fingerprint), "expires_at": _n(expires)}
        try:
            self.client.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.table_name, "Item": item, "ConditionExpression": "attribute_not_exists(pk)"}},
                {"Put": {"TableName": self.table_name, "Item": idempotency, "ConditionExpression": "attribute_not_exists(pk)"}},
                {"Update": {"TableName": self.table_name, "Key": quota_key, "UpdateExpression": "SET #updated = :now, expires_at = if_not_exists(expires_at, :expires) ADD generation_count :one", "ConditionExpression": "attribute_not_exists(generation_count) OR generation_count < :limit", "ExpressionAttributeNames": {"#updated": "updated_at"}, "ExpressionAttributeValues": {":now": _s(job.updated_at), ":expires": _n(expires), ":one": _n(1), ":limit": _n(daily_limit)}}},
                {"Update": {"TableName": self.table_name, "Key": {"pk": _s("GLOBAL#INFERENCE"), "sk": _s(f"QUOTA#{today}")}, "UpdateExpression": "SET expires_at = :expires ADD generation_count :one, reserved_cost_microusd :cost", "ConditionExpression": "(attribute_not_exists(generation_count) OR generation_count < :limit) AND ((attribute_not_exists(reserved_cost_microusd) AND :cost <= :global_cost_limit) OR (attribute_exists(reserved_cost_microusd) AND reserved_cost_microusd <= :cost_ceiling))", "ExpressionAttributeValues": {":one": _n(1), ":cost": _n(estimated_cost_microusd), ":limit": _n(global_daily_limit), ":cost_ceiling": _n(max(0, global_daily_cost_limit_microusd - estimated_cost_microusd)), ":global_cost_limit": _n(global_daily_cost_limit_microusd), ":expires": _n(expires)}}},
                self._status_counter(job.created_at[:7], "QUEUED", 1),
            ])
            return job
        except Exception as exc:
            if not _conditional_failure(exc):
                raise
            existing = self._get_idempotent(job.user_id, job.idempotency_key_hash)
            if existing:
                old_job = self._get_item_consistent(job.user_id, _attr(existing, "job_id"))
                if old_job and _attr(existing, "request_fingerprint") == job.request_fingerprint:
                    return self._from_item(old_job)
                if not old_job:
                    raise IdempotencyConflict("Idempotency key refers to a deleted job")
                raise IdempotencyConflict("Idempotency key was reused for a different request")
            raise QuotaExceeded("Daily generation quota exceeded")

    def get_owned(self, user_id: str, job_id: str) -> Optional[JobRecord]:
        item = self._get_item(user_id, job_id)
        return self._from_item(item) if item else None

    def get_by_job_id(self, job_id: str) -> Optional[JobRecord]:
        response = self.client.query(TableName=self.table_name, IndexName="job_id-index", KeyConditionExpression="job_id = :job_id", ExpressionAttributeValues={":job_id": _s(job_id)}, Limit=1)
        item = response.get("Items", [])
        return self._from_item(item[0]) if item else None

    def list_owned(self, user_id: str, limit: int) -> list[JobRecord]:
        response = self.client.query(TableName=self.table_name, KeyConditionExpression="#pk = :pk AND begins_with(#sk, :prefix)", ExpressionAttributeNames={"#pk": "pk", "#sk": "sk"}, ExpressionAttributeValues={":pk": _s(f"USER#{user_id}"), ":prefix": _s("JOB#")}, ScanIndexForward=False, Limit=max(1, min(limit, 100)))
        return [self._from_item(item) for item in response.get("Items", [])]

    def delete_owned(self, user_id: str, job_id: str) -> Optional[JobRecord]:
        item = self._get_item_consistent(user_id, job_id)
        if not item: return None
        job = self._from_item(item)
        if job.status not in {"SUCCEEDED", "FAILED", "CANCELLED", "DELETING"}:
            raise ValueError("Only terminal jobs can be deleted")
        try:
            now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            update = {"Update": {"TableName": self.table_name, "Key": self._keys(user_id, f"JOB#{job.created_at}#{job.job_id}"), "UpdateExpression": "SET #status = :deleting, updated_at = :now, status_counted = :uncounted", "ConditionExpression": "user_id = :user_id AND #status = :expected", "ExpressionAttributeNames": {"#status": "status"}, "ExpressionAttributeValues": {":user_id": _s(user_id), ":expected": _s(job.status), ":deleting": _s("DELETING"), ":uncounted": _bool(False), ":now": _s(now)}}}
            actions = [update]
            if job.status != "DELETING" and _attr(item, "status_counted", False):
                actions.append(self._status_counter(job.created_at[:7], job.status, -1))
            self.client.transact_write_items(TransactItems=actions)
            job.status = "DELETING"; job.updated_at = now
            return job
        except Exception as exc:
            if _conditional_failure(exc): raise ValueError("Only terminal jobs can be deleted") from exc
            raise

    def finalize_delete(self, user_id: str, job_id: str) -> Optional[JobRecord]:
        item = self._get_item_consistent(user_id, job_id)
        job = self._from_item(item) if item else None
        if not job or job.status != "DELETING": return None
        self.client.transact_write_items(TransactItems=[
            {"Delete": {"TableName": self.table_name, "Key": self._keys(user_id, f"JOB#{job.created_at}#{job.job_id}"), "ConditionExpression": "user_id = :user_id AND #status = :deleting", "ExpressionAttributeNames": {"#status": "status"}, "ExpressionAttributeValues": {":user_id": _s(user_id), ":deleting": _s("DELETING")}}},
        ])
        return job

    def claim(self, user_id: str, job_id: str, max_attempts: int, primary_key: Optional[dict] = None) -> Optional[JobRecord]:
        if primary_key and primary_key.get("pk") == f"USER#{user_id}" and primary_key.get("sk", "").endswith(f"#{job_id}"):
            key = {"pk": _s(primary_key["pk"]), "sk": _s(primary_key["sk"])}
        else:
            item = self._get_item_consistent(user_id, job_id)
            if not item: return None
            key = {"pk": item["pk"], "sk": item["sk"]}
        current = self.client.get_item(TableName=self.table_name, Key=key, ConsistentRead=True).get("Item")
        if not current or _attr(current, "user_id") != user_id: return None
        old_status = _attr(current, "status")
        if old_status not in {"QUEUED", "RETRYING"} or _attr(current, "attempts", 0) >= max_attempts: return None
        counted = _attr(current, "status_counted", False)
        values = {":processing": _s("PROCESSING"), ":expected": _s(old_status), ":now": _s(datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")), ":one": _n(1), ":max": _n(max_attempts), ":counted": _bool(True)}
        condition = "#status = :expected AND (attribute_not_exists(attempts) OR attempts < :max)"
        if "status_counted" in current:
            condition += " AND status_counted = :old_counted"
            values[":old_counted"] = _bool(counted)
        else:
            condition += " AND attribute_not_exists(status_counted)"
        update = {"Update": {"TableName": self.table_name, "Key": key, "UpdateExpression": "SET #status = :processing, updated_at = :now, status_counted = :counted ADD attempts :one", "ConditionExpression": condition, "ExpressionAttributeNames": {"#status": "status"}, "ExpressionAttributeValues": values}}
        actions = [update]
        month = _attr(current, "created_at", "")[:7]
        if counted: actions.append(self._status_counter(month, old_status, -1))
        actions.append(self._status_counter(month, "PROCESSING", 1))
        try:
            self.client.transact_write_items(TransactItems=actions)
            updated = self.client.get_item(TableName=self.table_name, Key=key, ConsistentRead=True).get("Item")
            return self._from_item(updated) if updated else None
        except Exception as exc:
            if _conditional_failure(exc): return None
            raise

    def transition(self, user_id: str, job_id: str, expected: str, next_status: str, **updates) -> Optional[JobRecord]:
        expected_updated_at = updates.pop("expected_updated_at", None)
        item = self._get_item(user_id, job_id)
        if not item: return None
        if next_status == "SUCCEEDED" and "estimated_cost_microusd" in updates:
            return self._transition_with_usage(user_id, job_id, item, expected, updates)
        expressions = ["#status = :next", "updated_at = :now"]
        names = {"#status": "status"}
        values = {":next": _s(next_status), ":expected": _s(expected), ":now": _s(datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))}
        for name, value in updates.items():
            if name == "output_object_keys":
                expressions.append("output_object_keys = :output"); values[":output"] = {"L": [_s(key) for key in value]}
            elif name == "provider_attempts":
                expressions.append("provider_attempts = :provider_attempts"); values[":provider_attempts"] = _s(json.dumps(value, separators=(",", ":")))
            else:
                expressions.append(f"{name} = :{name}"); values[f":{name}"] = _s(value) if isinstance(value, str) else _n(value)
        condition = "#status = :expected"
        if expected_updated_at is not None:
            condition += " AND updated_at = :expected_updated"
            values[":expected_updated"] = _s(expected_updated_at)
        try:
            update = {"Update": {"TableName": self.table_name, "Key": {"pk": item["pk"], "sk": item["sk"]}, "UpdateExpression": "SET " + ", ".join(expressions), "ConditionExpression": condition, "ExpressionAttributeNames": names, "ExpressionAttributeValues": values}}
            if next_status != expected:
                expressions.append("status_counted = :counted")
                values[":counted"] = _bool(next_status != "DELETING")
                update["Update"]["UpdateExpression"] = "SET " + ", ".join(expressions)
                changes = [update]
                month = _attr(item, "created_at", "")[:7]
                if _attr(item, "status_counted", False):
                    changes.append(self._status_counter(month, expected, -1))
                if next_status != "DELETING":
                    changes.append(self._status_counter(month, next_status, 1))
                self.client.transact_write_items(TransactItems=changes)
                updated = dict(item)
                updated.update({"status": _s(next_status), "updated_at": values[":now"], "status_counted": values[":counted"]})
                for name, value in updates.items():
                    if name == "output_object_keys": updated[name] = {"L": [_s(key) for key in value]}
                    elif name == "provider_attempts": updated[name] = _s(json.dumps(value, separators=(",", ":")))
                    else: updated[name] = _s(value) if isinstance(value, str) else _n(value)
                return self._from_item(updated)
            response = self.client.update_item(TableName=self.table_name, Key={"pk": item["pk"], "sk": item["sk"]}, UpdateExpression=update["Update"]["UpdateExpression"], ConditionExpression=condition, ExpressionAttributeNames=names, ExpressionAttributeValues=values, ReturnValues="ALL_NEW")
            return self._from_item(response["Attributes"])
        except Exception as exc:
            if _conditional_failure(exc): return None
            raise

    def _transition_with_usage(self, user_id: str, job_id: str, item: dict, expected: str, updates: dict) -> Optional[JobRecord]:
        now = datetime.now(timezone.utc)
        month = now.strftime("%Y-%m")
        provider = updates.get("provider_name", "unknown")
        provider_attr = f"provider_{provider}_jobs" if provider in {"cloudflare", "mock", "bedrock"} else "provider_other_jobs"
        values = {":next": _s("SUCCEEDED"), ":expected": _s(expected), ":now": _s(now.isoformat().replace("+00:00", "Z")), ":one": _n(1), ":cost": _n(updates["estimated_cost_microusd"]), ":provider": _s(provider), ":pricing": _s(updates.get("pricing_version", "unpriced")), ":output": {"L": [_s(key) for key in updates.get("output_object_keys", [])]}, ":provider_attempts": _s(json.dumps(updates.get("provider_attempts", []), separators=(",", ":")))}
        job_names = {"#status": "status"}
        job_values = {key: values[key] for key in (":next", ":expected", ":now", ":provider", ":cost", ":pricing", ":output", ":provider_attempts")}
        update_job = {"Update": {"TableName": self.table_name, "Key": {"pk": item["pk"], "sk": item["sk"]}, "UpdateExpression": "SET #status = :next, updated_at = :now, provider_name = :provider, estimated_cost_microusd = :cost, pricing_version = :pricing, output_object_keys = :output, provider_attempts = :provider_attempts, status_counted = :counted", "ConditionExpression": "#status = :expected", "ExpressionAttributeNames": job_names, "ExpressionAttributeValues": {**job_values, ":counted": _bool(True)}}}
        def summary_update(key):
            return {"Update": {"TableName": self.table_name, "Key": key, "UpdateExpression": "SET updated_at = :now ADD completed_jobs :one, estimated_cost_microusd :cost, #provider_count :one", "ExpressionAttributeNames": {"#provider_count": provider_attr}, "ExpressionAttributeValues": {":one": _n(1), ":cost": _n(updates["estimated_cost_microusd"]), ":now": _s(now.isoformat().replace("+00:00", "Z"))}}}
        try:
            changes = [
                update_job,
                summary_update({"pk": _s(f"USER#{user_id}"), "sk": _s(f"USAGE#{month}")}),
                summary_update({"pk": _s("ADMIN#USAGE"), "sk": _s(f"USAGE#{month}")}),
            ]
            job_month = _attr(item, "created_at", "")[:7]
            if _attr(item, "status_counted", False): changes.append(self._status_counter(job_month, expected, -1))
            changes.append(self._status_counter(job_month, "SUCCEEDED", 1))
            self.client.transact_write_items(TransactItems=changes)
            updated = dict(item)
            updated.update({"status": _s("SUCCEEDED"), "updated_at": values[":now"], "provider_name": values[":provider"], "estimated_cost_microusd": values[":cost"], "pricing_version": values[":pricing"], "output_object_keys": values[":output"], "provider_attempts": values[":provider_attempts"], "status_counted": _bool(True)})
            return self._from_item(updated)
        except Exception as exc:
            if _conditional_failure(exc): return None
            raise

    def get_usage(self, user_id: str, daily_limit: int) -> dict:
        now = datetime.now(timezone.utc)
        month, day = now.strftime("%Y-%m"), now.strftime("%Y-%m-%d")
        usage = self.client.get_item(TableName=self.table_name, Key={"pk": _s(f"USER#{user_id}"), "sk": _s(f"USAGE#{month}")}, ConsistentRead=True).get("Item", {})
        quota = self.client.get_item(TableName=self.table_name, Key={"pk": _s(f"USER#{user_id}"), "sk": _s(f"QUOTA#{day}")}, ConsistentRead=True).get("Item", {})
        providers = {name: _attr(usage, f"provider_{name}_jobs", 0) for name in ("cloudflare", "mock", "bedrock")}
        return {"month": month, "daily_limit": daily_limit, "daily_jobs": _attr(quota, "generation_count", 0), "completed_jobs": _attr(usage, "completed_jobs", 0), "estimated_cost_microusd": _attr(usage, "estimated_cost_microusd", 0), "cost_basis": "estimated successful inference only", "pricing_version": PRICING_VERSION, "providers": providers}

    def admin_overview(self, limit: int) -> dict:
        now = datetime.now(timezone.utc)
        month = now.strftime("%Y-%m")
        usage = self.client.get_item(TableName=self.table_name, Key={"pk": _s("ADMIN#USAGE"), "sk": _s(f"USAGE#{month}")}, ConsistentRead=True).get("Item", {})
        counts = {}
        jobs: dict[str, JobRecord] = {}
        recent_limit = max(1, min(limit, 100))
        for status in ("QUEUED", "PROCESSING", "RETRYING", "SUCCEEDED", "FAILED", "CANCELLED"):
            summary = self.client.get_item(TableName=self.table_name, Key={"pk": _s("ADMIN#STATUS"), "sk": _s(f"MONTH#{month}#STATUS#{status}")}, ConsistentRead=True).get("Item", {})
            counts[status] = _attr(summary, "job_count", 0)
            page = self.client.query(TableName=self.table_name, IndexName="status-created_at-index", KeyConditionExpression="#status = :status AND #created >= :month_start", ExpressionAttributeNames={"#status": "status", "#created": "created_at"}, ExpressionAttributeValues={":status": _s(status), ":month_start": _s(month + "-01T00:00:00Z")}, ScanIndexForward=False, Limit=recent_limit)
            for entry in page.get("Items", []):
                record = self._from_item(entry); jobs[record.job_id] = record
        recent = sorted(jobs.values(), key=lambda value: value.created_at, reverse=True)[:max(1, min(limit, 100))]
        public = []
        for job in recent:
            record = job.public("admin")
            record.update({"user_id": job.user_id, "model": job.request.model, "provider": getattr(job, "provider_name", None), "estimated_cost_microusd": getattr(job, "estimated_cost_microusd", 0)})
            public.append(record)
        return {"month": month, "status_count_period_basis": "job creation month", "usage_period_basis": "successful completion month", "recent_jobs_per_status_limit": recent_limit, "usage": {"completed_jobs": _attr(usage, "completed_jobs", 0), "estimated_cost_microusd": _attr(usage, "estimated_cost_microusd", 0), "cost_basis": "estimated successful inference only", "pricing_version": PRICING_VERSION, "providers": {name: _attr(usage, f"provider_{name}_jobs", 0) for name in ("cloudflare", "mock", "bedrock")}}, "status_counts": counts, "recent_jobs": public}

    def stale(self, statuses: Iterable[str], cutoff_iso: str, limit: int) -> list[JobRecord]:
        results: list[JobRecord] = []
        for status in statuses:
            response = self.client.query(TableName=self.table_name, IndexName="status-updated_at-index", KeyConditionExpression="#status = :status AND #updated < :cutoff", ExpressionAttributeNames={"#status": "status", "#updated": "updated_at"}, ExpressionAttributeValues={":status": _s(status), ":cutoff": _s(cutoff_iso)}, Limit=limit)
            results.extend(self._from_item(item) for item in response.get("Items", []))
        return results[:limit]
