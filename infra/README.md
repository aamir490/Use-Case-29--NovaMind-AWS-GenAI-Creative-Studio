# NovaMind AI — deployment and operations

Target: AWS profile `novamind`, `us-east-1`, environment `dev`, prefix `novamind-image`. Cloudflare is the explicit provider. Bedrock stays disabled; there is no paid provider fallback.

## Offline validation

From the project root, with project-local Node dependencies installed:

```powershell
Push-Location frontend
npm ci --legacy-peer-deps
npm run build
Pop-Location
Push-Location infra
npm ci
npm run build
npm run synth
Pop-Location
```

Synthesis requires `frontend/dist` because CDK packages that directory for the private web bucket. Synthesis does not need AWS credentials or bootstrap. The Lambda asset contains maintained backend source and the pinned-range Pillow runtime wheel used for bounded image verification; backend tests, `_audit`, legacy root Lambda files, images, and local environments are excluded. The packaging script targets the Lambda Python 3.12 x86_64 Linux ABI. The Lambda runtime supplies boto3.

The frontend source and deploy artifact are separate: static runtime configuration is read from `frontend/public/runtime-config.js` and overwritten after CDK deploy. It contains public API/Cognito identifiers only. Never put Cloudflare credentials in Vite configuration or this file. Usage and provider-attempt values are explicitly estimates; successful-job aggregates exclude failed or ambiguous calls, which remain visible in each job's attempt history.

## Queue and admin recovery

The admin-only `POST /v1/admin/jobs/{job_id}/replay` endpoint conditionally requeues a failed job only when its latest provider attempt was explicitly classified retryable, or a known pre-inference infrastructure failure occurred. It rejects ambiguous provider outcomes and successful inference followed by persistence failure. It requires the server-verified `NovaMindAdmins` Cognito group. Do not use native SQS DLQ redrive for image jobs: inspect the DLQ record and job attempt history, use this endpoint only when eligible, verify the job returns to `RETRYING`, then remove the original DLQ item. Never replay `AMBIGUOUS` outcomes.

Admin status counts are maintained transactionally in `ADMIN#STATUS` records and read with bounded recent-job queries. They are grouped by job creation month; cost/usage aggregates are grouped by successful completion month. If a deployment has pre-existing job rows from before these counters, perform a one-time status-counter backfill during a maintenance window before cutover. No AWS data was inspected for this remediation.

## Deployment

Prerequisites: authorized AWS profile `novamind`, CDK bootstrap completed in `us-east-1`, AWS CLI, and a local protected JSON file shaped as `{"account_id":"…","api_token":"…"}`. Keep that file outside the repository and restrict its filesystem permissions.

Run from the project root when deployment is authorized:

```powershell
./infra/scripts/deploy-dev.ps1 -CloudflareSecretFile "C:\secure\novamind-cloudflare.json"
```

The script runs local builds, offline synth, `cdk deploy`, writes the secret file contents directly to Secrets Manager through the AWS CLI's `file://` input, and publishes public runtime IDs to S3 before invalidating `/runtime-config.js`. It does not print the secret value. The stack creates and retains a Secrets Manager secret; deploy installs its JSON content before users submit inference.

The stack creates the Cognito `NovaMindAdmins` group but does not add accounts to it. After creating an administrator user, assign it with the Cognito `AdminAddUserToGroup` operation for the deployed user pool. The UI's group check is only presentation; admin endpoints independently check the verified Cognito group claim.

Set `NOVAMIND_BUDGET_ALERT_EMAIL` before deployment to subscribe an email to the $50 monthly AWS budget's 80% forecasted threshold. Confirm the email subscription. Without it, the budget still records spend but sends no notification. The budget is an alert, not an automatic spending cap. Lambda concurrency, API throttles, and 20 accepted jobs per user per day bound application traffic; Cloudflare account limits and billing controls remain separate.

## Teardown and redeployment

`cdk destroy` removes replaceable compute/API resources but S3 buckets, DynamoDB table, and the Cloudflare secret are retained to protect data and credentials. Before full teardown, export any required job/usage records and outputs. For permanent deletion, first confirm retention requirements, then empty the two named buckets and explicitly delete retained S3, DynamoDB, and Secrets Manager resources using the `novamind` profile. Deletion commands are intentionally not automated here.

Redeploy with the deployment command. Review any CDK replacement diff before approval, restore the secret JSON to Secrets Manager if its ARN changed, and publish runtime configuration after the stack outputs are available.

## Cost assumptions

The stack is pay per request/on demand, with no NAT gateway, provisioned Lambda concurrency, or Bedrock invocation. Monthly costs depend on traffic and region; the stack budget defaults to $50 USD and is not a hard cap. Cost estimates and explicit assumptions are in `_audit/P4_integration_report.md`.
