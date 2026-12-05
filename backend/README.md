# NovaMind AI backend foundation

The backend is intentionally safe-by-default:

- `AI_PROVIDER=mock` is the default and performs no network calls.
- `AI_PROVIDER=cloudflare` explicitly selects the configured FLUX provider.
- `AI_PROVIDER=bedrock` is rejected unless `ENABLE_PREMIUM_BEDROCK=true`.
- There is no automatic paid-provider fallback.

`lambda_api.py` defines the authenticated API Gateway contract, history, deletion, presigned asset access, and idempotency behavior. `worker.py` and `reconcile.py` provide SQS processing, bounded retry handling, DLQ-compatible partial failures, and stale-queue reconciliation. Durable DynamoDB, S3, and SQS adapters are selected automatically when their Lambda environment values are present.
