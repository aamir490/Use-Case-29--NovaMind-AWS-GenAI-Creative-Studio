from backend.observability import log_event
from backend.runtime import Runtime, build_runtime


runtime: Runtime = build_runtime()


def lambda_handler(event, context):
    count = runtime.service.reconcile()
    log_event("queue_reconciliation", count=count)
    return {"requeued": count}
