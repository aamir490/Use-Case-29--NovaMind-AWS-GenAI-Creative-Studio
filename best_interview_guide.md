# NovaMind AI — Technical Interview Preparation Guide

> Speak in your own words. The sample answers use first person, but I should be ready to explain the trade-offs and limits rather than memorize them.

## Contents

- [Project story and introductions](#project-story-and-introductions)
- [Architecture and AWS design](#architecture-and-aws-design)
- [Application workflows and source walkthrough](#application-workflows-and-source-walkthrough)
- [Generative AI integration](#generative-ai-integration)
- [Distributed systems and failure scenarios](#distributed-systems-and-failure-scenarios)
- [Data model and DynamoDB](#data-model-and-dynamodb)
- [Security](#security)
- [Cost and FinOps](#cost-and-finops)
- [Frontend engineering](#frontend-engineering)
- [Infrastructure, testing, and operations](#infrastructure-testing-and-operations)
- [Teardown and honest project status](#teardown-and-honest-project-status)
- [Senior interviewer challenge round](#senior-interviewer-challenge-round)
- [Mock interviews](#mock-interviews)
- [Speaking practice and vocabulary](#speaking-practice-and-vocabulary)
- [Rapid revision sheet](#rapid-revision-sheet)
- [Seven-day study plan](#seven-day-study-plan)

## How to use this guide

The project was successfully deployed and validated, then decommissioned on December 6, 2026. The stack reached `UPDATE_COMPLETE` before teardown; the teardown reached `DELETE_COMPLETE`. This is not a currently hosted application. The pre-teardown inventory contained 134 CloudFormation-managed resources. Retained resources were cleaned up and IAM resources were intentionally preserved. Application source and infrastructure definitions remain, but complete backup was waived, so restoration of prior deployed data is not guaranteed. Avoid implying account-wide zero billing was independently proven.

The active project is the Generative AI image application. AgentCore, MCP, Strands, autonomous agents, campaigns, and Bedrock inference are not active parts of this release. Bedrock invocation was explicitly denied to the worker. Async queues are deterministic job processing; they do not make the app an agent.

## Project story and introductions

### Question 1 — Tell me about yourself

**Interviewer:** Tell me about your technical background.

**My answer:** I work across AWS cloud engineering, DevOps, MLOps, and Generative AI application development. I like building the system around an AI capability: identity, APIs, storage, asynchronous processing, security, cost controls, and deployment. NovaMind AI is a project where I connected those pieces in an image-generation and editing application.

**Interviewer — Follow-up 1:** What did you personally implement?

**My answer:** I worked across the React and TypeScript frontend, Python backend, Cloudflare model integration, AWS CDK infrastructure, packaging, tests, deployment validation, and operational controls. I can walk through specific source paths and explain their boundaries.

**Interviewer — Critical follow-up:** Is this your first-person claim of operating a production service?

**My answer:** No. It was a deployed and validated project, but it was later decommissioned. I describe the recorded deployment evidence and do not claim current production operation, enterprise-scale load, or a security certification.

**What the interviewer is evaluating:** Ownership, clarity, and whether I distinguish implementation evidence from operational claims.

**Keywords to remember:** full-stack, serverless, inference, deployment validation, honest scope.

**Source code reference:** `frontend/src/App.tsx`; `backend/lambda_api.py`; `backend/services/generation.py`; `infra/lib/novamind-image-stack.ts`.

### Question 2 — Can you briefly explain NovaMind AI?

**Interviewer:** Give me your 30-second project introduction.

**My answer:** NovaMind AI is a browser-based image generation and editing studio. The React frontend authenticates with Cognito and calls an API Gateway API. A Python Lambda validates an administrator’s request, reserves daily quota, records a job in DynamoDB, and sends it to SQS. A worker Lambda calls Cloudflare Workers AI, stores the output in private S3, and updates job status. The project was deployed and validated on AWS, then decommissioned in December 2026.

**Interviewer — Follow-up 1:** What models did you use?

**My answer:** FLUX.1 Schnell for text-to-image generation and FLUX.2 Klein 4B for reference-based editing.

**Interviewer — Follow-up 2:** Is it live now?

**My answer:** No. The CloudFormation stack teardown completed. The code and infrastructure definitions remain, but the AWS-hosted application is not currently available.

**Interviewer — Critical follow-up:** Why is this more than a model API wrapper?

**My answer:** The provider call is one component. The project also handles authentication, server-side admin authorization, image ownership, job state, quotas, asynchronous execution, retries, idempotency, recovery, and deployment validation. Those are the application concerns that make a model call usable and governable.

**What the interviewer is evaluating:** Concise system-level explanation and scope accuracy.

**Keywords to remember:** Cognito, API Lambda, DynamoDB, SQS, worker, Cloudflare FLUX.

**Source code reference:** `backend/config.py`; `backend/providers/cloudflare.py`; `backend/worker.py`; `backend/repositories/dynamodb.py`.

### Question 3 — Why did you build this project?

**Interviewer:** What problem were you trying to solve?

**My answer:** I wanted a practical creative tool where an authenticated user could generate an image or edit a reference image, then find and download the result later. I also wanted to explore the engineering around inference: a request can be slow, cost money, fail ambiguously, or arrive more than once. I designed the workflow to make those states explicit.

**Interviewer — Follow-up:** Who is the intended user?

**My answer:** The workspace is for authenticated creators, with live inference and administration restricted to the `NovaMindAdmins` Cognito group in the active design. Public self-registration was disabled in the deployed user pool.

**Interviewer — Critical follow-up:** What business outcome did you measure?

**My answer:** I did not establish a business revenue or user-adoption metric. The demonstrated outcome was a functioning application workflow that was validated through deployment evidence and controlled test records.

**What the interviewer is evaluating:** Product reasoning without invented business impact.

**Keywords to remember:** creator workflow, asynchronous jobs, identity, cost governance.

**Source code reference:** `backend/lambda_api.py`; `frontend/src/features/studio/GenerationStudio.tsx`; `frontend/src/features/studio/EditingStudio.tsx`.

### Question 4 — Give me a 60-second explanation

**Interviewer:** Explain the project in about a minute.

**My answer:** NovaMind AI is a serverless creative studio for text-to-image generation and reference-based editing. The browser app is React and TypeScript, served from a private S3 bucket through CloudFront Origin Access Control. Cognito authenticates users, and API Gateway validates the JWT before the API Lambda runs. That Lambda validates the request and authorization, reserves user and global daily quota in DynamoDB, and publishes a job to SQS. A Lambda event-source mapping invokes the worker, which retrieves the Cloudflare credential from Secrets Manager, calls one of two FLUX models, and stores validated results in private S3. The frontend polls job status and receives owner-scoped presigned URLs. The stack also had a DLQ and scheduled reconciliation. It was successfully validated in AWS and later decommissioned.

**Interviewer — Follow-up:** What is your main design decision?

**My answer:** Separating API submission from inference. The API can acknowledge a job quickly, while SQS and the worker handle variable-duration work.

**Interviewer — Critical follow-up:** What is a trade-off?

**My answer:** The asynchronous design adds state management and recovery complexity. I accepted that because a model call is not a predictable short web request.

**What the interviewer is evaluating:** Ability to describe boundaries and trade-offs.

**Keywords to remember:** OAC, Cognito authorizer, quota reservation, queue, worker, presigned URL.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; `backend/lambda_api.py`; `backend/services/generation.py`.

### Question 5 — Explain it to HR

**Interviewer:** How would you describe the project to a non-technical interviewer?

**My answer:** I built a web application that lets approved users create and edit images with hosted AI models. I focused on making the full experience work: signing in, submitting work safely, tracking progress, storing images privately, and limiting usage. I deployed and validated it on AWS, then shut down the infrastructure to control ongoing costs. The source remains available as a portfolio project.

**Interviewer — Follow-up:** What was the hardest part?

**My answer:** Handling failure correctly across several services. For example, a provider timeout does not always tell me whether the model completed, so an automatic retry could potentially cause another charge.

**Interviewer — Critical follow-up:** What did you learn?

**My answer:** A model integration is only one part of a reliable AI product. Identity, state, retries, data ownership, and cost admission matter just as much.

**What the interviewer is evaluating:** Clear communication and reflection.

**Keywords to remember:** approved users, progress, private images, failure handling, cost.

**Source code reference:** `backend/services/generation.py`; `backend/providers/cloudflare.py`.

### Question 6 — What was your individual contribution?

**Interviewer:** What did you build yourself?

**My answer:** I developed and validated the application implementation across the frontend, backend, infrastructure-as-code, packaging, and deployment workflow. I also investigated runtime and deployment failures and added regression coverage. I preserve the distinction between my application work and managed AWS or Cloudflare services.

**Interviewer — Critical follow-up:** Did you train FLUX?

**My answer:** No. I integrated hosted inference APIs. I did not train or fine-tune the foundation models.

**What the interviewer is evaluating:** Accurate ownership.

**Keywords to remember:** integration, application engineering, managed services, no model training.

**Source code reference:** `backend/providers/cloudflare.py`; `infra/lib/novamind-image-stack.ts`.

### Question 7 — What makes this a Generative AI project?

**Interviewer:** Where is the Generative AI functionality?

**My answer:** The worker submits text and reference-image inputs to hosted FLUX models and receives generated image content. I integrated the model capabilities into a user workflow and handled their inputs, outputs, cost estimates, failures, and persistence. The AI capability is real, but I did not create the underlying model.

**Interviewer — Critical follow-up:** Does SQS make it Agentic AI?

**My answer:** No. SQS is deterministic job transport. The workflow follows application rules and does not plan autonomously or select tools through model reasoning.

**What the interviewer is evaluating:** Separation of GenAI inference and agent autonomy.

**Keywords to remember:** hosted model, inference, deterministic orchestration, no autonomous agent.

**Source code reference:** `backend/providers/cloudflare.py`; `backend/worker.py`.

## Architecture and AWS design

### Explain the architecture of your project

```mermaid
flowchart LR
  U[Browser: React + TypeScript] -->|HTTPS static app| CF[CloudFront]
  CF -->|OAC origin access| WEB[(Private web S3)]
  U <-->|Sign in / JWT| C[Cognito User Pool]
  U -->|JWT API request| APIG[API Gateway Cognito authorizer]
  APIG --> API[API Lambda]
  API -->|Job, quota, usage transactions| D[(DynamoDB)]
  API -->|Job message| Q[SQS jobs queue]
  Q -->|Event source mapping, batch 1| W[Worker Lambda]
  W -->|Get provider credential| SM[Secrets Manager]
  W <-->|HTTPS inference| FLUX[Cloudflare Workers AI FLUX]
  U <-->|Presigned upload / preview / download| IMG[(Private image S3)]
  W -->|Read source / write output| IMG
  W -->|Status and usage| D
  EB[EventBridge schedule] --> R[Reconciliation Lambda]
  R --> D
  Q --> DLQ[SQS dead-letter queue]
  API -. logs .-> CW[CloudWatch]
  W -. logs .-> CW
  CW -. budget and alerts .-> B[AWS Budgets]
```

### Question 8 — Walk me through the architecture

**Interviewer:** Explain the architecture from the browser to inference.

**My answer:** CloudFront serves the static frontend from a private S3 origin using OAC. The browser authenticates directly with Cognito and sends its Cognito token to API Gateway. The Cognito authorizer validates it before the API Lambda runs. The API Lambda validates the job and administrator permissions, reserves quota and records the job in DynamoDB, then sends a message to SQS. The event-source mapping invokes the worker. The worker retrieves provider credentials from Secrets Manager, reads an input image from private S3 when needed, calls Cloudflare over HTTPS, writes the result to S3, and updates DynamoDB. The browser polls status and uses presigned URLs for image access. EventBridge runs reconciliation, and failed queue deliveries can move to a DLQ.

**Interviewer — Follow-up 1:** Does CloudFront authenticate users?

**My answer:** No. In this architecture CloudFront delivers static assets. Cognito authenticates the user, and API Gateway validates the token for API requests.

**Interviewer — Follow-up 2:** Why does the browser authenticate directly with Cognito?

**My answer:** The browser uses the Cognito client to sign in and receive a token. It then sends that token to the API. The browser does not become the authority for the user ID; the API uses verified authorizer claims.

**Interviewer — Critical follow-up:** Why not send all image bytes through API Gateway and Lambda?

**My answer:** The API issues a short-lived presigned request after authorization. Direct browser-to-S3 transfer avoids using API Gateway and Lambda as an image proxy. It also requires careful key ownership checks and bucket privacy.

**What the interviewer is evaluating:** Trust boundaries, data flow, and service responsibilities.

**Keywords to remember:** CloudFront OAC, Cognito JWT, API authorizer, async queue, private S3.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; `backend/lambda_api.py:lambda_handler`; `backend/repositories/s3.py`.

### Question 9 — Why separate the API Lambda and worker Lambda?

**Interviewer:** Why not do inference inside the API request?

**My answer:** Inference has variable latency and can exceed a normal interactive API request window. The API should validate and accept work quickly. SQS holds the job while a worker performs the slower operation.

**Interviewer — Follow-up:** Where does synchronous processing end?

**My answer:** The synchronous path ends after the API validates, records/reserves the job, and publishes it to SQS. Model processing happens asynchronously in the worker.

**Interviewer — Critical follow-up:** What if the API writes DynamoDB but SQS send fails?

**My answer:** That is a consistency gap if these are separate systems. The code must surface the publication failure and use state/reconciliation or an outbox-style design to recover safely. I would verify the exact transaction and publication behavior before claiming atomicity across DynamoDB and SQS; AWS does not provide one transaction spanning both.

**What the interviewer is evaluating:** Distributed transaction awareness.

**Keywords to remember:** latency isolation, eventual consistency, outbox, reconciliation.

**Source code reference:** `backend/services/generation.py:submit`; `backend/repositories/sqs.py`; `backend/reconcile.py`.

### Question 10 — Why Cognito, API Gateway, Lambda, DynamoDB, SQS, S3, EventBridge?

**Interviewer:** Summarize the AWS service choices and failure impact.

**My answer:** Cognito manages user-pool authentication; if unavailable, users cannot sign in. API Gateway is the authenticated API edge; if it fails, the browser cannot submit or read application data. Lambda runs request, worker, and reconciliation code; a function failure affects its path. DynamoDB stores durable job and quota state; its failure must stop admission rather than bypass controls. SQS buffers work; a queue outage should prevent successful job acceptance. S3 stores frontend and image objects; an image-store failure can leave a job incomplete. EventBridge schedules reconciliation; its failure delays recovery scans but does not perform inference itself.

**Interviewer — Follow-up:** Alternatives?

**My answer:** RDS could fit relational queries but needs a different scaling and connection model. SNS is pub/sub fan-out, while SQS is a durable work queue. Step Functions would be useful for richer, explicit workflow orchestration, but adds state-machine cost and design. EC2 or Fargate could host long-running services, but require more runtime operations.

**Interviewer — Critical follow-up:** Did you benchmark these alternatives?

**My answer:** No. These are design comparisons, not measured performance results for this project.

**What the interviewer is evaluating:** Service fit and evidence discipline.

**Keywords to remember:** managed identity, queue, durable state, object storage, trade-off.

**Source code reference:** `infra/lib/novamind-image-stack.ts`.

### Question 11 — Compare common AWS alternatives

**Interviewer:** When would you choose these alternatives?

**My answer:** Lambda suited event-driven request and worker tasks. EC2 gives more host control but requires patching and capacity management; Fargate fits container services or longer-running workloads. API Gateway is a managed API front door; an ALB is natural for HTTP services behind compute. DynamoDB suits key-oriented, high-throughput state; RDS suits relational constraints and joins. SNS fans messages out; SQS buffers work. EventBridge routes events and schedules tasks; SQS holds work until consumed. Step Functions coordinates multi-step stateful workflows. CloudFront with private S3 is better than exposing an S3 website endpoint for this design. Cognito avoids building password management. Secrets Manager supports managed secret storage and retrieval; environment variables are appropriate for non-secret config but are a weaker place for long-lived provider credentials. CDK and Terraform are both IaC options; CDK lets me express AWS resources with TypeScript, while Terraform uses declarative providers and a separate state model.

**Interviewer — Critical follow-up:** Cloudflare Workers AI or Bedrock?

**My answer:** Cloudflare was the implemented provider. Bedrock is an alternative with AWS-native model access and IAM integration, but it was not active in this release and worker Bedrock calls were denied. I would compare model capability, regional availability, account controls, latency, data terms, and pricing before switching.

**What the interviewer is evaluating:** Ability to compare without misrepresenting implementation.

**Keywords to remember:** alternatives, workload fit, operational burden, no benchmark claim.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; `infra/config/environments.ts`.

## Application workflows and source walkthrough

### Question 12 — How does user login work?

**Interviewer:** Trace the login flow.

**My answer:** `AuthScreen` calls the Cognito client wrapper in `frontend/src/lib/auth.ts`. On a valid session, the app keeps the Cognito ID token and derives the group-based UI indicator. The browser sends the token as an Authorization bearer token. API Gateway’s Cognito authorizer verifies it, and backend identity comes from authorizer claims.

**Interviewer — Critical follow-up:** Is the UI’s `isAdmin` flag sufficient?

**My answer:** No. It only controls presentation. The API checks the verified `cognito:groups` claim for `NovaMindAdmins` before protected operations.

**What the interviewer is evaluating:** Authentication versus authorization.

**Keywords to remember:** ID token, verified claims, server-side group check.

**Source code reference:** `frontend/src/components/AuthScreen.tsx`; `frontend/src/lib/auth.ts`; `backend/lambda_api.py:_claims`; `_is_admin`.

### Question 13 — How does text-to-image generation work?

**Interviewer:** Trace a generation request.

**My answer:** `GenerationStudio` gathers a prompt and consent, then calls the API client. The API Lambda parses the request into a `GenerationRequest`, derives the user from claims, applies authorization and quotas, and submits through `GenerationService`. The job is persisted and queued. The worker claims it, calls `CloudflareProvider`, validates and stores the image, updates job and usage state, and the frontend polls until complete.

**Interviewer — Follow-up:** Which model and request body?

**My answer:** The configured model is `@cf/black-forest-labs/flux-1-schnell`. The provider adapter sends JSON containing the prompt and `steps: 4` to Cloudflare’s account-scoped AI run endpoint.

**Interviewer — Critical follow-up:** What if provider timeout occurs?

**My answer:** The outcome may be ambiguous because the provider might have accepted the request. The provider adapter marks such failures ambiguous, and the workflow avoids blindly repeating them.

**What the interviewer is evaluating:** End-to-end flow and paid-side-effect caution.

**Keywords to remember:** consent, validation, reservation, queue, provider attempt.

**Source code reference:** `frontend/src/features/studio/GenerationStudio.tsx`; `frontend/src/lib/api.ts`; `backend/domain/models.py:GenerationRequest.from_dict`; `backend/services/generation.py:submit/process`; `backend/providers/cloudflare.py:generate`.

### Question 14 — How does reference-based editing work?

**Interviewer:** Explain prompt-only and canvas-assisted editing.

**My answer:** The Editing Studio uploads a source image through a presigned POST and submits its object key with the prompt. A painted guide is optional. The worker retrieves the user-owned source and optional guide, validates image bytes, and the provider adapter prepares the image and sends multipart form data with prompt, dimensions, and `input_image_0` to `@cf/black-forest-labs/flux-2-klein-4b`.

**Interviewer — Follow-up:** Why preprocess the guide?

**My answer:** The adapter checks dimensions and composites the guide over the source before sending it as a reference input. This maps the canvas interaction into the provider request format.

**Interviewer — Critical follow-up:** Does it guarantee a precise inpainting mask?

**My answer:** I would not claim that. The source code prepares a visual guide overlay; exact provider semantics and output behavior depend on the model contract.

**What the interviewer is evaluating:** Input transformation and honest model behavior claims.

**Keywords to remember:** optional guide, source object key, multipart, image validation.

**Source code reference:** `frontend/src/features/studio/EditingStudio.tsx`; `frontend/src/features/studio/KonvaCanvas.tsx`; `backend/providers/cloudflare.py:_multipart/generate`.

### Question 15 — How does upload, Gallery, and download work?

**Interviewer:** How do users upload and retrieve images privately?

**My answer:** The API validates upload metadata and generates a presigned S3 POST constrained by content type, encryption, size, and expiry. The browser uploads directly. For output preview or download, the API first loads a job scoped to the authenticated owner and then issues a presigned URL. S3 remains private; the URL grants temporary access to the authorized object.

**Interviewer — Critical follow-up:** What if a user changes the object key?

**My answer:** The API must validate the key prefix and ownership before issuing a URL. The browser cannot choose another user’s identity for the API because backend identity comes from verified Cognito claims.

**What the interviewer is evaluating:** Object-level authorization and presigned URL boundaries.

**Keywords to remember:** private bucket, owner prefix, presigned POST/GET, expiration.

**Source code reference:** `backend/lambda_api.py`; `backend/repositories/s3.py:presign_upload/presign_preview/presign_download`; `backend/services/generation.py:download_urls/preview_urls`; `frontend/src/features/workspace/WorkspaceViews.tsx`.

### Question 16 — How do status, Usage, and Administration work?

**Interviewer:** What does the browser do after accepting a job?

**My answer:** The generation view polls the job endpoint and refreshes the result when it reaches a terminal state. Usage reads the authenticated user’s usage and history endpoints. Administration calls `/v1/admin/overview`, which the API protects with the server-side admin group check. DynamoDB stores status counters and usage aggregates.

**Interviewer — Critical follow-up:** What if the browser closes?

**My answer:** Processing is independent of the browser because the job is in SQS and persisted. On return, the user can request history and status again. The UI poll itself is not the job runner.

**What the interviewer is evaluating:** Separation of client lifecycle from backend job lifecycle.

**Keywords to remember:** polling, durable job state, owner scope, admin route.

**Source code reference:** `frontend/src/features/workspace/WorkspaceViews.tsx`; `frontend/src/features/studio/GenerationStudio.tsx`; `backend/lambda_api.py`; `backend/repositories/dynamodb.py:usage/admin_overview`.

### Question 17 — How does failed-job recovery work?

**Interviewer:** How can an operator recover a job?

**My answer:** The worker returns partial batch failures for messages it could not safely complete. SQS retries deliveries and eventually routes persistent failures to its DLQ. The generation service tracks provider-attempt outcomes and reconciliation checks stale jobs. The admin replay endpoint only allows certain known-safe failure states and rejects ambiguous provider outcomes.

**Interviewer — Critical follow-up:** Should you redrive every DLQ item?

**My answer:** No. A DLQ record must be correlated with its DynamoDB job and provider-attempt history. Replaying an ambiguous inference could create duplicate provider work or cost.

**What the interviewer is evaluating:** Operational recovery and safe replay.

**Keywords to remember:** partial batch failure, DLQ, attempt outcome, guarded replay.

**Source code reference:** `backend/worker.py:lambda_handler`; `backend/services/generation.py:replay_failed_job/reconcile`; `backend/lambda_api.py` admin replay route.

## Generative AI integration

### Question 18 — What is Generative AI and what is inference?

**Interviewer:** Explain the distinction between training and inference.

**My answer:** Generative AI models produce new content from inputs such as text or images. Training adjusts model parameters using data and substantial compute. Inference runs a trained model on a request to produce an output. My project integrates hosted inference; I did not train FLUX.

**Interviewer — Follow-up:** What is diffusion, conceptually?

**My answer:** Many image-generation systems learn to reverse a process that adds noise to data. During inference they iteratively transform a noisy representation toward an image conditioned on the prompt. That is a simplified conceptual explanation; I do not implement the internal model algorithm.

**What the interviewer is evaluating:** Fundamentals without claiming model internals.

**Keywords to remember:** training, inference, conditioning, generated output.

**Source code reference:** `backend/providers/cloudflare.py`; model implementation is external.

### Question 19 — Why Cloudflare Workers AI and two models?

**Interviewer:** Why use hosted inference and different models?

**My answer:** Hosted inference avoided downloading model weights and operating GPU infrastructure. The application uses FLUX.1 Schnell for text-to-image and FLUX.2 Klein 4B for reference-based editing because those are the configured model paths for the two workflows. I chose an explicit provider integration rather than building local serving.

**Interviewer — Follow-up:** How do you handle response formats?

**My answer:** The adapter accepts raw image bytes or parses a JSON response containing a base64 image, rejects malformed or missing output, and returns validated image bytes to the generation service for persistence.

**Interviewer — Critical follow-up:** What if Cloudflare changes its schema?

**My answer:** Provider contract tests should fail against the expected request/response shape. I would review official model documentation, update the adapter and tests, and deploy only after validating the new contract. I do not claim automatic multi-provider failover.

**What the interviewer is evaluating:** Provider abstraction, contract handling, and dependency management.

**Keywords to remember:** hosted inference, explicit provider, response validation, no fallback.

**Source code reference:** `backend/config.py`; `backend/providers/cloudflare.py`; `backend/providers/factory.py`; `backend/tests/test_provider.py`.

### Question 20 — Why not Bedrock or local models?

**Interviewer:** Why did you not run FLUX locally or use Bedrock?

**My answer:** The implemented provider was Cloudflare Workers AI. Local model hosting would require GPU capacity, model packaging, scaling, and additional operations. Bedrock is a reasonable alternative, but it was not the active inference path; the worker role explicitly denied `bedrock:InvokeModel*`. I would compare the required model, region, governance, latency, and price before changing providers.

**Interviewer — Critical follow-up:** Does hosted inference remove all cost or privacy concerns?

**My answer:** No. It shifts model execution to a provider, but prompts and images are sent to that provider when a request is submitted. The application informs users, stores credentials server-side, and uses HTTPS, but provider terms, retention, pricing, and account controls still need review.

**What the interviewer is evaluating:** Provider trade-offs and data flow awareness.

**Keywords to remember:** GPU operations, external dependency, provider terms, Bedrock deny.

**Source code reference:** `backend/providers/cloudflare.py`; `infra/lib/novamind-image-stack.ts`.

## Distributed systems and failure scenarios

### Question 21 — Why SQS and what are its delivery guarantees?

**Interviewer:** Explain the queue setup.

**My answer:** The jobs queue buffers requests for a worker Lambda. The event-source mapping polls SQS with batch size one, maximum concurrency two, and partial batch failure reporting. SQS gives at-least-once delivery, so duplicate delivery is possible. The worker claims jobs conditionally and uses job state/idempotency to prevent ordinary duplicate processing.

**Interviewer — Follow-up:** Why is visibility timeout 24 minutes if the worker timeout is four minutes?

**My answer:** It provides time beyond one execution for processing and retry conditions before a message becomes visible again. The queue configuration sets 24 minutes, worker timeout is four minutes, and message retention is four days. Visibility timeout does not itself guarantee exactly-once behavior.

**Interviewer — Critical follow-up:** Can you guarantee exactly-once inference?

**My answer:** No. I can make persistence and state transitions idempotent, but an external provider call can be accepted while its response is lost. Without provider-supported idempotency, exactly-once side effects cannot be guaranteed end-to-end.

**What the interviewer is evaluating:** Delivery semantics and side-effect boundaries.

**Keywords to remember:** at least once, visibility, idempotency, ambiguous call.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; `backend/worker.py`; `backend/repositories/dynamodb.py:claim`.

### Question 22 — What happens if the same message is delivered twice?

**Interviewer:** How do you prevent duplicate processing?

**My answer:** The worker claims the job using a conditional state transition. If another delivery already claimed or completed it, the duplicate should not claim it again. Idempotency keys also prevent duplicate submission from creating a second logical job for the same user/request key.

**Interviewer — Critical follow-up:** What if the first worker made the provider call but crashed before saving the result?

**My answer:** The provider outcome is uncertain. The attempt history and job state should mark the outcome ambiguous rather than treating it as a safe retry. That may leave work requiring review, but it avoids blindly spending again.

**What the interviewer is evaluating:** Idempotency scope versus external exactly-once limitations.

**Keywords to remember:** conditional claim, idempotency key, ambiguity.

**Source code reference:** `backend/services/generation.py:submit/process`; `backend/repositories/dynamodb.py:claim/transition`.

### Question 23 — What if S3 write succeeds but DynamoDB update fails?

**Interviewer:** How do you handle partial completion?

**My answer:** S3 and DynamoDB do not share a transaction. The job could have an output object while its record is stale. I would inspect the job attempt and object key, then use a safe state repair path. Reconciliation helps with eligible stale states, but I would not claim it resolves every possible orphan or ambiguous case automatically.

**Interviewer — Follow-up:** Would you delete the object immediately?

**My answer:** Not without confirming ownership and whether the provider completed. Cleanup must avoid deleting a valid result.

**What the interviewer is evaluating:** Cross-service consistency and data safety.

**Keywords to remember:** partial failure, orphan object, reconciliation, no distributed transaction.

**Source code reference:** `backend/services/generation.py:process/reconcile`; `backend/repositories/s3.py`; `backend/repositories/dynamodb.py`.

### Question 24 — What if a provider response is lost?

**Interviewer:** The provider may have finished, but your HTTP client timed out. What do you do?

**My answer:** Treat the outcome as ambiguous. The provider adapter marks request failures and server errors appropriately, and the service does not automatically retry ambiguous outcomes. This is a deliberate cost-safety trade-off; it can require investigation rather than risk duplicate inference.

**Interviewer — Critical follow-up:** Could you improve this?

**My answer:** If the provider supports idempotency keys or job lookup, I could use them. Otherwise, I can improve observability and manual review, but cannot prove the remote side effect did not occur.

**What the interviewer is evaluating:** Distributed transaction reasoning.

**Keywords to remember:** ambiguous outcome, provider idempotency, side effect.

**Source code reference:** `backend/providers/cloudflare.py:generate`; `backend/services/generation.py:process`.

### Question 25 — What are retries, DLQ, and reconciliation for?

**Interviewer:** How do these mechanisms differ?

**My answer:** SQS retries delivery when the worker reports a batch item failure; after three receives the queue redrives it to the DLQ. The service also has bounded job attempts. A DLQ preserves repeatedly failing messages for diagnosis. EventBridge periodically invokes a reconciliation Lambda that searches stale jobs and applies guarded recovery rules. They address different problems: delivery retry, poison-message isolation, and application-state recovery.

**Interviewer — Critical follow-up:** Does the DLQ automatically fix the job?

**My answer:** No. It isolates the message. Operators must correlate it with the DynamoDB job and attempt history before any eligible replay.

**What the interviewer is evaluating:** Operational lifecycle knowledge.

**Keywords to remember:** receive count, DLQ, scheduled recovery, guarded replay.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; `backend/worker.py`; `backend/reconcile.py`; `backend/services/generation.py:reconcile`.

## Data model and DynamoDB

### Question 26 — What is the DynamoDB data model?

**Interviewer:** Describe the keys and access patterns.

**My answer:** The application uses a single DynamoDB table with string `pk` and `sk` keys and GSIs for job ID lookup and status with created/updated timestamps. Key prefixes distinguish records such as user-owned jobs, quota rows, usage rows, idempotency records, and admin status counters. The repository methods are built around access patterns: submit/reserve, fetch by owner and job, list owned jobs, update transitions, query stale statuses, and summarize usage.

**Interviewer — Follow-up:** Give a fictional key example.

**My answer:** A user quota key can look like `pk = USER#user-demo`, `sk = QUOTA#2026-12-06`. A job record can be keyed under an owner partition with a job sort key. These examples are illustrative; actual records include additional fields and indexes.

**Interviewer — Critical follow-up:** What about hot partitions?

**My answer:** A global daily quota record is a serialization point because concurrent submissions update shared global state. At this pilot scale it enforces the global cap. At higher throughput I would measure contention and consider sharded counters or another admission-control design, while preserving an enforceable global bound.

**What the interviewer is evaluating:** Access-pattern-first modeling and scaling trade-offs.

**Keywords to remember:** partition key, sort key, GSI, conditional update, hot key.

**Source code reference:** `backend/repositories/dynamodb.py`; `infra/lib/novamind-image-stack.ts`.

### Question 27 — How do you enforce concurrent quota reservations?

**Interviewer:** Two requests arrive at the quota boundary simultaneously. What happens?

**My answer:** DynamoDB transaction updates user and global quota records with conditions that prevent incrementing beyond their limits. The job and related reservation records are included in the transaction. A competing request sees a conditional or transaction conflict and is rejected or handled as a quota outcome rather than both requests reading a stale value and exceeding the cap.

**Interviewer — Critical follow-up:** Is SQS part of that DynamoDB transaction?

**My answer:** No. DynamoDB transactions cannot include SQS. There is a boundary between durable reservation and queue publication. That needs explicit failure handling and reconciliation; I should not describe it as an atomic cross-service transaction.

**What the interviewer is evaluating:** Atomicity boundaries.

**Keywords to remember:** conditional write, transaction, race, queue boundary.

**Source code reference:** `backend/repositories/dynamodb.py:reserve/submit_job`; `backend/services/generation.py:submit`.

### Question 28 — How does the UTC quota reset work?

**Interviewer:** Why did you choose UTC?

**My answer:** The quota key uses the current UTC date, so a new quota partition starts at 00:00 UTC. The UI tells users this corresponds to 05:30 IST. UTC avoids server-local timezone or daylight-saving differences.

**Interviewer — Follow-up:** Does the daily limit reset by deleting a counter?

**My answer:** No manual reset is required. The date is part of the quota key, so requests after midnight UTC use the next day’s counter. Existing reservations remain associated with the prior UTC date.

**What the interviewer is evaluating:** Time boundary and reservation semantics.

**Keywords to remember:** UTC date key, no counter reset, IST display.

**Source code reference:** `backend/repositories/dynamodb.py:submit_job/usage`; `backend/repositories/memory.py`.

### Question 29 — How does ownership isolation work in persistence?

**Interviewer:** How do you keep one user from reading another user’s job?

**My answer:** The API derives `user_id` from verified Cognito claims and repository methods query records scoped to that owner. Presigned image issuance first resolves the job under that user. The browser-supplied job ID or object key does not grant authority by itself.

**Interviewer — Critical follow-up:** What if someone guesses a job ID?

**My answer:** The owner-scoped lookup should not return another user’s record. I would test that boundary directly for every read, delete, preview, and download route.

**What the interviewer is evaluating:** Authorization at the data access layer.

**Keywords to remember:** claim-derived identity, owner query, object authorization.

**Source code reference:** `backend/lambda_api.py`; `backend/repositories/dynamodb.py:list_owned/get`; `backend/services/generation.py`.

## Security

### Question 30 — Authentication versus authorization?

**Interviewer:** Explain the difference in your application.

**My answer:** Authentication establishes who signed in. Cognito issues a token and API Gateway validates it. Authorization decides what that identity may do. The API checks the verified user ID for ownership and the `NovaMindAdmins` group for admin-only actions such as inference or administration.

**Interviewer — Critical follow-up:** Can a regular user call an admin route directly?

**My answer:** The frontend is not the security boundary. API Gateway requires authentication and the backend checks the group before returning or changing protected data. A direct request without the group should be rejected.

**What the interviewer is evaluating:** Server-side enforcement.

**Keywords to remember:** Cognito authorizer, verified claims, admin group, deny by default.

**Source code reference:** `backend/lambda_api.py:_claims/_is_admin/lambda_handler`; `infra/lib/novamind-image-stack.ts`.

### Question 31 — How do you protect images and credentials?

**Interviewer:** Explain S3 and secret protection.

**My answer:** S3 public access is blocked. The web bucket is read by CloudFront through OAC. Image objects are under user-specific prefixes and accessed through short-lived presigned URLs after API authorization. The Cloudflare token is stored in Secrets Manager and retrieved by the worker; it is not placed in browser runtime configuration.

**Interviewer — Follow-up:** What if a presigned URL is shared?

**My answer:** Anyone holding a valid presigned URL may use it until expiry, so it should have a limited lifetime and only be issued after checking ownership. It is a bearer capability, not a permanently authenticated session.

**Interviewer — Critical follow-up:** Does deleting the AWS secret revoke a leaked Cloudflare token?

**My answer:** No. Deleting the stored copy does not revoke it at Cloudflare. I would rotate or revoke the provider token at its issuer, update the secret if the system were live, and investigate access logs.

**What the interviewer is evaluating:** Credential lifecycle and temporary URL risks.

**Keywords to remember:** OAC, private bucket, presigned URL, secret rotation.

**Source code reference:** `backend/repositories/s3.py`; `backend/providers/cloudflare.py:_credentials`; `frontend/public/runtime-config.js`.

### Question 32 — What input validation exists?

**Interviewer:** How do you reduce malicious or invalid uploads?

**My answer:** The request model validates operation, model pairing, prompt lengths, positive dimensions, and configured dimension ceilings. Upload validation checks filename, content type, and size; the signed POST constrains the content type, encryption header, and length. The worker validates image bytes and dimensions before processing. This reduces risk but does not replace a full malware scanning pipeline or a security assessment.

**Interviewer — Critical follow-up:** Is checking a file extension enough?

**My answer:** No. The backend validates actual image bytes through Pillow. An extension or browser MIME type alone is not trustworthy.

**What the interviewer is evaluating:** Defense in depth and limitations.

**Keywords to remember:** MIME metadata, byte validation, size, dimensions.

**Source code reference:** `backend/domain/models.py:GenerationRequest.from_dict`; `backend/validation.py`; `backend/repositories/s3.py`; `backend/services/generation.py`.

### Question 33 — What if a JWT is stolen or CORS is misconfigured?

**Interviewer:** How do these risks differ?

**My answer:** A stolen valid JWT can be used as the user until it expires or is otherwise invalidated, so tokens should be protected in the browser and transmitted only over HTTPS. CORS controls which browser origins may read responses; it is not authentication and does not stop a direct client from calling an API. The API authorizer and backend authorization still need to reject unauthorized requests.

**Interviewer — Critical follow-up:** What would you add for abuse protection?

**My answer:** I would assess throttling, WAF rules, anomaly monitoring, stricter session policy, and provider-side spend limits. These are proposed hardening steps unless explicitly present in the deployed configuration.

**What the interviewer is evaluating:** Correct security boundaries and honest future work.

**Keywords to remember:** bearer token, HTTPS, CORS is not auth, throttling.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; `backend/lambda_api.py`; `frontend/src/lib/auth.ts`.

## Cost and FinOps

### Question 34 — Explain the cost limits

**Interviewer:** What are the configured pilot limits?

**My answer:** The application configuration sets 20 jobs per user per UTC day, 40 globally per UTC day, and a $0.10 estimated global daily inference reservation. The SQS worker mapping has maximum concurrency two. Inference is administrator-controlled. The AWS monthly budget is $10, with a forecast alert configured when a notification subscriber is provided.

**Interviewer — Follow-up:** Is $0.10 a hard bill cap?

**My answer:** No. It is application-side estimated reservation logic, not a guaranteed Cloudflare invoice ceiling. AWS Budgets is also an alerting mechanism, not an automatic spending stop.

**Interviewer — Critical follow-up:** What if retries increase costs?

**My answer:** The app bounds attempts, avoids blind retries on ambiguous outcomes, and tracks estimates/attempts. Failed or ambiguous calls may still have provider cost. I must explain the estimate basis and distinguish it from actual billing.

**What the interviewer is evaluating:** Cost boundaries and bill realism.

**Keywords to remember:** 20/40, $0.10 estimate, concurrency 2, $10 AWS budget, not a cap.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; `infra/config/environments.ts`; `backend/config.py`; `backend/costing.py`.

### Question 35 — Why reserve quota before inference?

**Interviewer:** Why not check usage after the model call?

**My answer:** If I wait until after inference, multiple concurrent jobs could all spend before noticing the limit. The API reserves quota and estimated cost before it accepts work for dispatch. Conditional DynamoDB updates protect the cap under concurrency.

**Interviewer — Critical follow-up:** What happens to a reservation when a job fails?

**My answer:** Job count represents accepted daily work and is not simply a success counter. Estimated successful usage and attempt history are tracked separately. I would inspect the exact reservation release policy before saying every failure refunds the reservation; I do not equate failed jobs with zero provider cost.

**What the interviewer is evaluating:** Admission control and accounting semantics.

**Keywords to remember:** pre-admission, atomic conditional update, attempted versus successful usage.

**Source code reference:** `backend/repositories/dynamodb.py:submit_job/usage`; `backend/services/generation.py:submit/process`; `backend/costing.py`.

### Question 36 — Why decommission the stack?

**Interviewer:** Why did you shut it down?

**My answer:** I completed the deployment validation and then decommissioned the infrastructure to avoid unnecessary ongoing account costs for a portfolio project. I kept the application source and infrastructure definitions. I did not preserve a complete restoration backup, so I cannot promise recovery of the old deployed data.

**Interviewer — Critical follow-up:** How do you know costs are now zero?

**My answer:** I cannot claim account-wide zero billing without independently reviewing all account billing and residual resources. The stack teardown completed, retained resources were cleaned up, and IAM was preserved; account-wide billing confirmation is a separate check.

**What the interviewer is evaluating:** Lifecycle management and evidence boundaries.

**Keywords to remember:** teardown, retained cleanup, IAM preserved, no zero-bill claim.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; lifecycle evidence is described in the README and audit record.

## Frontend engineering

### Question 37 — What does the frontend implement?

**Interviewer:** Describe your frontend stack and responsibilities.

**My answer:** It is a React and TypeScript application built with Vite and Tailwind CSS. It provides landing, sign-in, generation, editing, Gallery, Usage, and administrator views. Konva powers the editing canvas guide. The frontend handles user interaction, upload flows, API calls, job polling, loading/error states, and image previews, but server authorization remains in the backend.

**Interviewer — Follow-up:** What is runtime configuration?

**My answer:** The app reads public API and Cognito identifiers from `window.NOVAMIND_CONFIG` or build-time environment values. It must never contain provider credentials.

**Interviewer — Critical follow-up:** Why not hide the admin navigation and rely on that?

**My answer:** Hiding navigation improves the UI but does not secure the endpoint. The API enforces authorization independently.

**What the interviewer is evaluating:** Client/server boundary.

**Keywords to remember:** React, TypeScript, Konva, runtime config, server enforcement.

**Source code reference:** `frontend/src/App.tsx`; `frontend/src/lib/config.ts`; `frontend/src/lib/api.ts`; `frontend/src/features/studio/KonvaCanvas.tsx`.

## Infrastructure, testing, and operations

### Question 38 — How is infrastructure deployed?

**Interviewer:** Explain CDK and CloudFormation in your project.

**My answer:** I define AWS resources in TypeScript CDK. Synthesis produces a CloudFormation template and assembly; CloudFormation applies that desired state when deployment is authorized. The deployment workflow also packages the Python application for Lambda, builds the frontend, renders public runtime config from stack outputs, and publishes frontend assets. Synthesis alone is not deployment.

**Interviewer — Follow-up:** What is CDK bootstrap?

**My answer:** Bootstrap creates supporting resources such as an asset bucket and deployment roles that CDK uses to publish assets and deploy. The former bootstrap assets bucket was deleted in cleanup, so redeployment may require fresh bootstrap in the account and region.

**Interviewer — Critical follow-up:** Is CI/CD implemented?

**My answer:** I would not claim a complete automated CI/CD pipeline based on this repository. A future improvement would be a reviewed pipeline with tests, security checks, synthesis diffs, and explicit deployment approval.

**What the interviewer is evaluating:** IaC, packaging, and deployment lifecycle knowledge.

**Keywords to remember:** CDK synth, CloudFormation, bootstrap, asset publication, no pipeline claim.

**Source code reference:** `infra/bin`; `infra/lib/novamind-image-stack.ts`; `infra/scripts/package-lambda.ps1`; `infra/scripts/deploy-dev.ps1`.

### Question 39 — How do you test without paid inference?

**Interviewer:** How can you test the provider path safely?

**My answer:** Unit tests mock HTTP responses and exercise request construction, response parsing, failures, and validation without calling the real model. Integration tests use local or fake AWS boundaries where available. The mock provider is the safe local default. Deployment validation also included frontend build, Lambda Linux import/Pillow validation, CDK synthesis, and AWS smoke checks, but those are different test layers.

**Interviewer — Critical follow-up:** Did you load test or penetration test this system?

**My answer:** I have no evidence of load testing or independent penetration testing, so I do not claim either.

**What the interviewer is evaluating:** Test taxonomy and evidence integrity.

**Keywords to remember:** contract test, mock provider, integration, smoke test, no live call.

**Source code reference:** `backend/tests`; `backend/tests/test_provider.py`; `frontend/src/**/*.test.tsx`; `_audit/P7.3R4` and `_audit/P7.3R5` evidence.

### Question 40 — How would you troubleshoot a failed job?

**Interviewer:** A user reports an image did not appear. What do you check?

**My answer:** I would start with the job ID and request ID, then check API response and sanitized API/worker logs. I would inspect the job status, attempt history, queue and DLQ state, and whether an output object exists in the user’s S3 prefix. I would correlate timestamps, provider result/error codes, DynamoDB transitions, and SQS receives. I would not replay until I know whether the provider outcome is safe.

**Interviewer — Follow-up:** Why might Gallery be empty while the job exists?

**My answer:** It could be a status/query issue, failed ownership filtering, missing output key, presigned URL issue, or S3 access failure. I would distinguish Gallery metadata from image retrieval.

**What the interviewer is evaluating:** Structured, evidence-led troubleshooting.

**Keywords to remember:** correlation ID, state, queue, provider attempt, object key.

**Source code reference:** `backend/observability.py`; `backend/lambda_api.py`; `backend/worker.py`; `backend/repositories/dynamodb.py`; `backend/repositories/s3.py`.

## Teardown and honest project status

### Question 41 — Is the application currently running on AWS?

**Interviewer:** Can I visit the deployed application now?

**My answer:** No. The application was successfully deployed and validated, then the stack was decommissioned on December 6, 2026. The historical `UPDATE_COMPLETE` deployment and subsequent `DELETE_COMPLETE` teardown are separate lifecycle events. The screenshots are historical evidence, not current hosting proof.

**Interviewer — Follow-up:** What did the pre-teardown inventory contain?

**My answer:** 134 CloudFormation-managed resources were identified. Retained resources were cleaned up and IAM resources were intentionally preserved.

**Interviewer — Critical follow-up:** Can you restore the previous images and records?

**My answer:** I cannot guarantee that. A complete backup was waived, although the source and infrastructure definitions remain available for a new deployment.

**What the interviewer is evaluating:** Accurate status reporting.

**Keywords to remember:** historical deployment, teardown complete, no live hosting, backup limitation.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; deployment and teardown evidence in `_audit/`.

### Question 42 — Why might resources remain after stack deletion?

**Interviewer:** Does `DELETE_COMPLETE` mean every resource was erased?

**My answer:** Not necessarily. CloudFormation removal policies can retain selected resources. Versioned S3 objects, external secrets, ECR repositories, bootstrap assets, and IAM resources may also have lifecycle outside the stack or require explicit cleanup. In this project, teardown cleanup addressed retained resources and other identified leftovers, while IAM resources were preserved.

**Interviewer — Critical follow-up:** How did you verify zero account costs?

**My answer:** I cannot say that account-wide charges were zero because that was not independently established. I can explain the stack teardown and cleanup evidence, then identify billing review as a separate verification.

**What the interviewer is evaluating:** CloudFormation lifecycle and residual-cost awareness.

**Keywords to remember:** Retain policy, versioned objects, bootstrap assets, IAM preserved.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; `infra/config/environments.ts`.

### Question 43 — Can you redeploy it?

**Interviewer:** What would redeployment require?

**My answer:** I would review current source and dependencies, rebuild and test the frontend and Lambda asset, configure the target account and region, inspect CDK diff/synthesis, and deploy only with authorization. Since the bootstrap assets bucket was removed, I may need to run CDK bootstrap again. I would provision a new provider secret securely and render new public API/Cognito runtime values. New resource IDs and endpoints are expected. I cannot promise restoration of prior data.

**Interviewer — Critical follow-up:** Would you reuse old identifiers?

**My answer:** I would not assume they remain valid. I would use new stack outputs and validate all references, permissions, bucket policies, authorizers, and queues.

**What the interviewer is evaluating:** Reproducibility and careful environment setup.

**Keywords to remember:** fresh bootstrap, secret provisioning, outputs, data recovery not guaranteed.

**Source code reference:** `infra/scripts/deploy-dev.ps1`; `infra/scripts/render-runtime-config.py`; `infra/config/environments.ts`.

## Senior interviewer challenge round

### Question 44 — Isn’t this just an API wrapper?

**Interviewer:** You call a hosted model. Where is the engineering?

**My answer:** The model itself is external, and I do not claim to have invented it. The engineering is the application boundary around inference: authorization, request validation, private image access, job persistence, queues, retries, ambiguous outcome handling, quotas, usage estimates, operations, and repeatable infrastructure. It is an integration project, not foundation-model research.

**Interviewer — Critical follow-up:** What would you simplify?

**My answer:** For a small demo I could remove the admin dashboard, reconciliation, or some operational records. I kept them because the project was also meant to explore controlled asynchronous workloads. I would use measured requirements to justify each component in a real product.

**What the interviewer is evaluating:** Confidence without defensiveness.

**Keywords to remember:** hosted model integration, application engineering, scope, trade-offs.

**Source code reference:** `backend/services/generation.py`; `infra/lib/novamind-image-stack.ts`.

### Question 45 — Is it production-ready?

**Interviewer:** Would you call this production-ready?

**My answer:** I would say it was deployed and validated, but I would not make a broad production-readiness claim. It was a bounded pilot with low concurrency and explicit quotas. I would still want a documented threat model, independent security review, load testing, backup/restore exercises, provider spend controls, and operational runbooks appropriate to a real service.

**Interviewer — Critical follow-up:** What bottlenecks appear at 10,000 users?

**My answer:** I would first measure API throttling, DynamoDB hot keys—especially the global quota record—worker concurrency, provider rate limits, and S3 transfer patterns. I would not assume the current global counter or concurrency configuration scales without change.

**What the interviewer is evaluating:** Production judgment and scaling methodology.

**Keywords to remember:** pilot, evidence, load testing, hot key, provider limits.

**Source code reference:** `infra/lib/novamind-image-stack.ts`; `backend/repositories/dynamodb.py`.

### Question 46 — How would you improve disaster recovery?

**Interviewer:** What would you change for recovery requirements?

**My answer:** I would define RPO and RTO first. Then I would add scheduled exports or backups for required DynamoDB data, S3 versioning/replication where justified, restore tests, and a runbook for rebuilding the stack and secret configuration. The old deployment’s complete backup was waived, so I cannot claim data recovery from it.

**Interviewer — Critical follow-up:** Would cross-region replication always be appropriate?

**My answer:** Not automatically. It adds cost and data-governance complexity. I would base it on recovery objectives and data requirements.

**What the interviewer is evaluating:** Recovery planning versus feature accumulation.

**Keywords to remember:** RPO, RTO, tested restore, cost trade-off.

**Source code reference:** Infrastructure in `infra/lib/novamind-image-stack.ts`; backup behavior is a proposed improvement.

### Question 47 — How would you extend this into Agentic AI?

**Interviewer:** Could you add an agent?

**My answer:** A future agent could help plan a multi-step creative task, call approved tools, inspect generated results, and ask for human approval before spending or publishing. It would need a strict tool allowlist, identity-bound permissions, budget reservations, audit records, bounded steps, and human approval. That is hypothetical; the active release does not use AgentCore, MCP, Strands, or autonomous agents.

**Interviewer — Critical follow-up:** Why not call the current SQS workflow an agent?

**My answer:** The worker follows deterministic code and a queue message. It does not autonomously reason about goals or select tools.

**What the interviewer is evaluating:** Clear GenAI/Agentic AI distinction.

**Keywords to remember:** hypothetical, bounded tools, human approval, deterministic worker.

**Source code reference:** `backend/worker.py`; legacy agent code exists but is outside active scope.

## Mock interviews

### Mock Interview 1 — HR and project introduction

**Interviewer:** What project are you most proud of?

**My answer:** NovaMind AI, a serverless image creation and editing application. I am proud that I worked through the full request lifecycle, not just the model call: sign-in, API authorization, job state, asynchronous processing, private images, and cost limits.

**Interviewer — Follow-up:** What was difficult?

**My answer:** Distributed failures. A queue can redeliver, a provider response can be ambiguous, and storage updates can partially succeed. I had to make the system’s states and retry rules explicit.

**Interviewer — Critical follow-up:** What was the final outcome?

**My answer:** The stack was deployed and validated, then intentionally decommissioned. The code is available, but the hosted application is not live and prior data restoration is not guaranteed.

**What the interviewer is evaluating:** Storytelling, ownership, outcome.

**Keywords to remember:** complete workflow, difficult failure states, honest lifecycle.

### Mock Interview 2 — AWS cloud and serverless engineering

**Interviewer:** Why did you choose SQS over a synchronous Lambda call?

**My answer:** The inference duration is variable. SQS decouples acceptance from processing and provides durable buffering, retry delivery, and DLQ routing.

**Interviewer — Follow-up:** What delivery guarantee do you design for?

**My answer:** At-least-once delivery. The worker uses conditional job claims and idempotent transitions, but I cannot promise exactly-once provider execution.

**Interviewer — Critical follow-up:** What is the hardest consistency gap?

**My answer:** DynamoDB and SQS do not share a transaction. A reservation may be recorded while publication fails. I need explicit error handling and recovery rather than claiming atomicity across both.

**What the interviewer is evaluating:** AWS mechanics and distributed-systems reasoning.

**Keywords to remember:** decoupling, at least once, transaction boundary, recovery.

### Mock Interview 3 — Generative AI and model integration

**Interviewer:** How do you call the image models?

**My answer:** The worker uses an explicit Cloudflare provider adapter. It sends a JSON prompt request to FLUX.1 Schnell for generation, or multipart prompt, dimensions, and reference-image data to FLUX.2 Klein 4B for editing. It parses image bytes or the JSON base64 response, validates the image, and stores the result.

**Interviewer — Follow-up:** How do you test this without paying?

**My answer:** I mock HTTP responses and test request and response contracts, errors, malformed outputs, and image validation. I do not need to invoke the live model for those tests.

**Interviewer — Critical follow-up:** The provider times out. Retry?

**My answer:** Not automatically if the outcome is ambiguous. I first need evidence the provider did not accept the request or a provider-supported idempotency mechanism.

**What the interviewer is evaluating:** Model API contract and side-effect control.

**Keywords to remember:** model IDs, multipart, base64, contract test, ambiguous.

### Mock Interview 4 — Distributed systems, security, and FinOps

**Interviewer:** A regular user posts directly to the admin endpoint. What prevents access?

**My answer:** API Gateway verifies the Cognito token, then the backend checks the verified group claim for `NovaMindAdmins`. The UI’s role-based navigation is not relied on for security.

**Interviewer — Follow-up:** How are costs bounded?

**My answer:** Admission uses per-user and global daily job limits plus a global estimated inference reservation. Worker concurrency is bounded at two. AWS Budgets monitors monthly AWS cost but does not stop spend, and the $0.10 inference estimate is not a provider billing cap.

**Interviewer — Critical follow-up:** A quota race occurs at midnight UTC?

**My answer:** The quota key includes the UTC date. A request uses the date at reservation time. Existing reservations remain on their original day; there is no manual counter reset. I would test boundary and concurrent requests with controlled clocks.

**What the interviewer is evaluating:** Layered authorization and nuanced accounting.

**Keywords to remember:** verified group, atomic reservation, UTC, alert versus cap.

### Mock Interview 5 — Senior architect and critical thinking

**Interviewer:** What would fail first under a traffic spike?

**My answer:** I would inspect the API throttle, the global quota item’s write contention, worker concurrency, SQS age, and Cloudflare rate limits. The present pilot configuration is not evidence of 10,000-user capacity.

**Interviewer — Follow-up:** How would you scale it?

**My answer:** First measure each bottleneck. I might shard global admission accounting, adjust queue concurrency within provider and budget limits, add alarms on queue age and provider errors, and define tenant-level limits. I would preserve an enforceable global cost boundary rather than simply raising concurrency.

**Interviewer — Critical follow-up:** What is your largest known limitation?

**My answer:** The external inference outcome cannot always be made exactly-once, and the old deployed data was not backed up for guaranteed restoration. I would address recovery objectives and provider idempotency before promising stronger guarantees.

**What the interviewer is evaluating:** Prioritization, scale judgment, candor.

**Keywords to remember:** measure first, hot key, provider limit, recovery objectives.

## Speaking practice and vocabulary

### Useful transitions

- “The main objective of this project was…”
- “Let me walk through the request path.”
- “I selected this service because…”
- “The important trade-off was…”
- “In the current implementation…”
- “I have not implemented that yet; my approach would be…”
- “I can confirm the deployment was validated, but it is now decommissioned.”

### Project vocabulary

| Term | Simple meaning | Example sentence |
|---|---|---|
| Inference | Running a trained model on an input | “The worker sends the prompt to hosted inference.” |
| Idempotency | Repeating an operation does not create a second logical result | “I use an idempotency key for job submission.” |
| Visibility timeout | Time an SQS message stays hidden while a worker handles it | “The queue visibility timeout exceeds the worker timeout.” |
| DLQ | Queue for repeatedly failing messages | “I inspect a DLQ item before considering replay.” |
| Presigned URL | Temporary signed permission to access an S3 object | “The API issues an owner-scoped presigned URL.” |
| OAC | CloudFront identity-based access to a private S3 origin | “OAC keeps the frontend bucket private.” |
| Ambiguous outcome | The caller cannot tell whether a remote action completed | “A provider timeout can leave inference outcome ambiguous.” |
| Reconciliation | A scheduled check that compares and repairs eligible state | “EventBridge invokes reconciliation for stale jobs.” |
| Quota reservation | Capacity set aside before work is accepted | “The API reserves quota before it queues inference.” |
| Retain policy | CloudFormation behavior that leaves a resource after stack deletion | “A Retain policy can leave data resources behind.” |

## Rapid revision sheet

### 15-step workflow

1. Browser loads React assets from CloudFront.
2. CloudFront reads private web S3 through OAC.
3. User signs in directly with Cognito.
4. Browser sends Cognito JWT to API Gateway.
5. Authorizer validates token.
6. API Lambda derives user from claims and checks admin membership.
7. API validates prompt, operation, dimensions, and image references.
8. DynamoDB transaction records job and reserves quota/cost.
9. API sends the job message to SQS.
10. Event-source mapping invokes worker Lambda.
11. Worker reads provider secret and any source image.
12. Worker calls Cloudflare Workers AI over HTTPS.
13. Worker validates and stores output in private S3.
14. DynamoDB job and usage state are updated.
15. Browser polls and uses an authorized presigned URL.

### Key values to remember

| Setting | Verified project value |
|---|---|
| Per-user daily job limit | 20 per UTC day |
| Global daily job limit | 40 per UTC day |
| Estimated global inference reservation | $0.10 per UTC day |
| Worker mapping | Batch size 1, maximum concurrency 2 |
| Job queue visibility timeout | 24 minutes |
| Worker Lambda timeout | 4 minutes |
| Queue retention | 4 days; DLQ retention 14 days |
| DLQ redrive threshold | 3 receives |
| Reconciliation cadence | Every 5 minutes |
| AWS monthly budget | $10; forecast alert threshold 80% if subscribed |
| Quota reset | 00:00 UTC / 05:30 IST |
| Text model | `@cf/black-forest-labs/flux-1-schnell` |
| Editing model | `@cf/black-forest-labs/flux-2-klein-4b` |
| AWS deployment lifecycle | `UPDATE_COMPLETE`, then `DELETE_COMPLETE` on Dec 6, 2026 |

### Ten mistakes to avoid

1. Saying the application is live now.
2. Claiming I trained FLUX.
3. Calling deterministic SQS processing an agent.
4. Claiming Bedrock inference is active.
5. Treating a hidden admin button as authorization.
6. Claiming exactly-once provider inference.
7. Calling $0.10 a guaranteed bill cap.
8. Calling an AWS Budget an automatic spending limit.
9. Claiming complete restoration after the backup was waived.
10. Claiming load tests, penetration tests, or zero account billing without evidence.

### One-page summary

NovaMind AI is a completed portfolio project for image generation and reference-based editing. Its architecture used React/TypeScript, CloudFront with private S3/OAC, Cognito, API Gateway, Python Lambda, DynamoDB, SQS/DLQ, EventBridge, Secrets Manager, CloudWatch, AWS Budgets, CDK/CloudFormation, and Cloudflare Workers AI. Generation used FLUX.1 Schnell; editing used FLUX.2 Klein 4B. The API validated identity and requests, reserved daily quota, and queued jobs. The worker performed inference, stored results privately, and updated status. Limits were 20 jobs/user/day, 40 global/day, $0.10 estimated daily inference, and worker concurrency 2; the separate AWS budget was $10/month. The stack was validated, then decommissioned on December 6, 2026. Source remains; restoration of former data is not guaranteed. AgentCore, MCP, Strands, autonomous agents, and Bedrock inference are outside the active application.

### Must-know question prompts

Use these for rapid recall; model concise answers from the sections above.

1. What did I build? 2. Why did I build it? 3. Who can submit inference? 4. What runs in the browser? 5. Why CloudFront? 6. What does OAC do? 7. How does Cognito fit? 8. Which token does the API receive? 9. Where is admin authorization enforced? 10. Why API Gateway? 11. Why split API and worker? 12. Why SQS? 13. What does the event-source mapping do? 14. What is the DLQ for? 15. What is at-least-once delivery? 16. How does idempotency help? 17. Can provider calls be exactly once? 18. What does DynamoDB store? 19. What are the key patterns? 20. How is quota atomic? 21. Why UTC? 22. How are images uploaded? 23. What is a presigned URL? 24. How is object ownership checked? 25. Where are credentials stored? 26. Which FLUX model generates? 27. Which model edits? 28. How is provider output parsed? 29. What happens on provider timeout? 30. What does reconciliation do? 31. What does the Usage dashboard show? 32. How is admin protected? 33. Why is Bedrock denied? 34. What is the estimated cost cap’s limitation? 35. What does AWS Budgets do? 36. Why Lambda instead of EC2? 37. Why DynamoDB instead of RDS? 38. When could Step Functions help? 39. How was frontend tested? 40. How was provider tested without inference? 41. How was the Lambda package validated? 42. What did CDK synth produce? 43. Was CI/CD implemented? 44. What is the deployment status now? 45. Why decommission? 46. What happened to 134 resources? 47. What remained intentionally? 48. Can data be restored? 49. Is account-wide zero billing proven? 50. What would I improve first?

### Twenty critical follow-ups

1. What if the DynamoDB write succeeds but SQS send fails? 2. What if two quota reservations race? 3. What if SQS sends a duplicate? 4. What if worker crashes after provider success? 5. What if HTTP response is lost? 6. What if S3 write succeeds but job update fails? 7. How do you avoid unsafe replay? 8. What if DLQ fills? 9. What if reconciliation races a worker? 10. What if the global quota key becomes hot? 11. What if a user changes a job ID? 12. What if a presigned URL leaks? 13. What if Cloudflare credentials leak? 14. How do you rotate a leaked token? 15. What if provider prices change? 16. What if SQS age rises? 17. What if Lambda concurrency hits its limit? 18. How would you recover after teardown? 19. How would you meet a one-hour RTO? 20. What evidence supports “validated”?

### AWS service responsibilities

| Service | Project responsibility |
|---|---|
| CloudFront/S3 | Static app delivery; private web and image object storage |
| Cognito/API Gateway | Authentication and authenticated API entry |
| Lambda | API, inference worker, reconciliation |
| DynamoDB | Job state, quota, usage, idempotency, counters |
| SQS/DLQ | Work buffering, retry delivery, poison-message isolation |
| EventBridge | Scheduled reconciliation trigger |
| Secrets Manager/IAM | Provider secret retrieval and scoped service permissions |
| CloudWatch/Budgets | Logs, metrics, alerts, monthly cost monitoring |
| CDK/CloudFormation | Infrastructure definition, synthesis, and deployment lifecycle |

## Seven-day study plan

| Day | Learning objective | Speaking exercise |
|---|---|---|
| 1 — Story | Explain motivation, contribution, and lifecycle. | Record the 30-second, 60-second, and HR versions twice. |
| 2 — Architecture | Trace browser, identity, API, queue, worker, storage, and provider. | Draw the Mermaid flow from memory and narrate every arrow. |
| 3 — Source walkthrough | Connect UI handlers to API, service, repository, and AWS calls. | Explain generation and editing using filenames and function names. |
| 4 — GenAI | Explain hosted inference, model contracts, outputs, and ambiguity. | Describe generation versus editing without claiming model training. |
| 5 — Security/distributed systems | Practice identity, ownership, retries, idempotency, and DynamoDB. | Answer five failure scenarios without saying “exactly once.” |
| 6 — FinOps/deployment/teardown | Recall limits, $10 budget, deployment validation, and teardown facts. | Explain why estimates and budgets are not guaranteed billing caps. |
| 7 — Mock rounds | Practice progressively difficult conversations. | Complete the five mock sessions aloud; shorten answers that exceed 90 seconds. |

## Source reference index

## Explain the complete source code of your project

### Question 48 — Trace a generation request through the code

**Interviewer:** Start at the Generate button and follow the request.

**My answer:** `GenerationStudio.tsx` gathers the prompt and consent, then calls `frontend/src/lib/api.ts`. The client sends `POST /v1/jobs` with JSON and an idempotency header. `backend/lambda_api.py:lambda_handler` reads identity from API Gateway authorizer claims, checks the admin group for live inference, parses the body with `GenerationRequest.from_dict`, and calls `GenerationService.submit`.

`submit` checks feature/provider compatibility, validates owner-scoped input keys, estimates cost, and calls `DynamoDbJobStore.create_idempotent`. That DynamoDB transaction writes the job and idempotency record, reserves user/global quotas and estimated cost, and increments the queued counter. After that transaction commits, `submit` publishes to `SqsJobQueue`. The SQS event source invokes `backend/worker.py:lambda_handler`, which calls `GenerationService.process`. It conditionally claims the job, loads and validates input if needed, records a provider attempt, calls `CloudflareProvider.generate`, validates output bytes, stores them in S3, and transitions the job to success. The frontend polls the job endpoint.

**Interviewer — Follow-up 1:** Is DynamoDB plus SQS atomic?

**My answer:** No. If queue publication fails, the DynamoDB transaction has already committed. The job remains queued. A client retry with the same idempotency key resolves to that existing job, and `submit` republishes queued/retrying jobs. This is a recovery path, not an outbox or a cross-service transaction.

**Interviewer — Follow-up 2:** What if two workers receive the same job?

**My answer:** The repository accepts claims only from `QUEUED` or `RETRYING`, checks the attempt ceiling, and conditions its update on the old status and counter state. The competing claim should fail its condition and return no job to process.

**Interviewer — Critical follow-up:** What if S3 succeeds and the DynamoDB success transition fails?

**My answer:** S3 and DynamoDB do not share a transaction. The code marks provider success followed by persistence failure as `COMPLETION_PERSISTENCE_FAILED` and records the attempt outcome as `PERSISTENCE_FAILED_AFTER_PROVIDER_SUCCESS`. The output object may remain while the job is failed. Automatic replay is not allowed for that outcome because it could duplicate inference. Cleanup or repair requires inspection.

**What the interviewer is evaluating:** Whether I can trace real boundaries and avoid claiming distributed atomicity.

**Keywords to remember:** claims, `submit`, transaction, queue boundary, conditional claim, persistence failure.

**Source code reference:** `frontend/src/features/studio/GenerationStudio.tsx`; `frontend/src/lib/api.ts`; `backend/lambda_api.py`; `backend/domain/models.py:GenerationRequest.from_dict`; `backend/services/generation.py:submit/process`; `backend/repositories/dynamodb.py:create_idempotent/claim`; `backend/repositories/sqs.py`; `backend/worker.py`.

### Question 49 — What states and retry decisions are implemented?

**Interviewer:** Explain job transitions and reconciliation.

**My answer:** Jobs begin `QUEUED`. A conditional claim moves them to `PROCESSING` and increments attempts. A retryable provider failure becomes `RETRYING` and raises `RetryableJobError`, allowing SQS to retry. Successful persistence moves to `SUCCEEDED`. Rejected, invalid, ambiguous, exhausted, or unrecoverable failures move to `FAILED`. Eligible failed jobs may move to `RETRYING` through the admin replay route. Terminal deletion uses `DELETING` before record removal.

Reconciliation runs every five minutes. It queries stale `QUEUED`, `RETRYING`, and `PROCESSING` jobs using the updated-time index. Stale queued/retrying work is conditionally returned to `QUEUED` and published. Stale processing work is marked failed as `PROCESSING_OUTCOME_UNKNOWN`; it is not automatically re-inferred because the provider side effect may have happened.

**Interviewer — Critical follow-up:** Which failures are replayable?

**My answer:** `replay_failed_job` accepts a failed job only if inference was authorized and its last provider outcome is `RETRYABLE_FAILURE`, or if a known pre-inference error is `JOB_INFRASTRUCTURE_ERROR` or `TRANSIENT_STORAGE_ERROR`. It rejects ambiguous, successful-then-persistence-failed, or other unknown outcomes.

**What the interviewer is evaluating:** State-machine accuracy and safe recovery.

**Keywords to remember:** expected-state condition, retryable, ambiguous, stale, guarded replay.

**Source code reference:** `backend/services/generation.py:_provider_failure/replay_failed_job/reconcile`; `backend/repositories/dynamodb.py:claim/transition`; `infra/lib/novamind-image-stack.ts`.

## Deeper DynamoDB model and FinOps

The active jobs table uses string partition key `pk` and sort key `sk`. Its GSIs are `job_id-index` (`job_id` partition key), `status-created_at-index` (`status` partition key, `created_at` sort key), and `status-updated_at-index` (`status` partition key, `updated_at` sort key). Campaign data uses a separate, inactive table and is outside active GenAI scope.

Fictional key examples:

| Record | Fictional key | Contents |
|---|---|---|
| Job | `USER#demo` / `JOB#2026-12-06T10:00Z#job_demo` | Request, fingerprint, status, timestamps, attempts, outputs, authorization, estimates. |
| Idempotency | `USER#demo` / `IDEMPOTENCY#<hash>` | Job ID, request fingerprint, TTL; raw client key is hashed. |
| User quota | `USER#demo` / `QUOTA#2026-12-06` | Accepted job count for UTC day. |
| Global quota | `GLOBAL#INFERENCE` / `QUOTA#2026-12-06` | Count and `reserved_cost_microusd`. |
| Status count | `ADMIN#STATUS` / `MONTH#2026-12#STATUS#QUEUED` | Monthly transition counter. |

Provider attempt history is stored with a job: attempt number, provider, `STARTED`/outcome, estimated cost, pricing version, and timestamps. Relevant outcomes include `SUCCEEDED`, `RETRYABLE_FAILURE`, `REJECTED`, `AMBIGUOUS`, `INVALID_PROVIDER_OUTPUT`, and `PERSISTENCE_FAILED_AFTER_PROVIDER_SUCCESS`.

### Question 50 — How is estimated inference cost calculated?

**Interviewer:** Give me the actual units and two examples.

**My answer:** Cost is integer micro-USD; one dollar is 1,000,000 micro-USD. Tile count is `ceil(width / 512) × ceil(height / 512)`. FLUX.1 Schnell estimates each output tile at 53 micro-USD plus four configured steps at 106 micro-USD each. At 1024×1024, that is four tiles: `4 × (53 + 4 × 106) = 1,908` micro-USD, or $0.001908. FLUX.2 Klein 4B reserves for the maximum 2048×2048 input: 16 tiles × 59 micro-USD, plus output tiles × 287 micro-USD. At 1024×1024, that is `16 × 59 + 4 × 287 = 2,088` micro-USD, or $0.002088.

**Interviewer — Follow-up:** When is reservation made and released?

**My answer:** At job admission, the DynamoDB transaction increments user and global daily job counts and global `reserved_cost_microusd`. The accepted job count is not released after failure, and the global daily reservation is conservative and is not decremented after failure. Successful monthly usage aggregates are updated on successful completion. This is an estimate, not provider billing; an ambiguous provider request may still incur external cost.

**Interviewer — Critical follow-up:** What about simultaneous requests at the limit?

**My answer:** Conditional transactional updates check the current count and reserved total in DynamoDB, so competing requests cannot both rely on the same stale read and exceed those conditions. The single global quota item can become a hot key at higher throughput; the pilot limits are not evidence of high-scale capacity.

**What the interviewer is evaluating:** Arithmetic, atomic admission, and billing caveats.

**Keywords to remember:** micro-USD, 512 tile, ceiling, reservation, successful aggregate, hot key.

**Source code reference:** `backend/costing.py:estimate_cloudflare_microusd`; `backend/repositories/dynamodb.py:create_idempotent`; `backend/services/generation.py:submit/process`.

```mermaid
stateDiagram-v2
  [*] --> QUEUED
  QUEUED --> PROCESSING: conditional worker claim
  RETRYING --> PROCESSING: conditional worker claim
  PROCESSING --> SUCCEEDED: provider + S3 + DynamoDB completion
  PROCESSING --> RETRYING: known retryable failure
  PROCESSING --> FAILED: rejected, invalid, ambiguous, exhausted
  QUEUED --> FAILED: disabled or unrecoverable
  FAILED --> RETRYING: eligible admin replay only
  SUCCEEDED --> DELETING: owner-authorized delete
  FAILED --> DELETING: owner-authorized delete
  CANCELLED --> DELETING: owner-authorized delete
  DELETING --> [*]: finalize record removal
```

## Generative AI model details

### Question 51 — Explain FLUX, prompts, steps, and image formats

**Interviewer:** What is happening in the model request?

**My answer:** At a general level, text-to-image models generate an image conditioned on prompt text. Diffusion models are often described as learning to denoise; flow-matching is another family of methods for learning a continuous transformation from noise toward data. These are general concepts. I did not inspect or implement the internals of the hosted FLUX models, and I do not claim to know their exact training algorithm from this repository.

For generation, `CloudflareProvider` sends JSON with `prompt` and `steps: 4` to `@cf/black-forest-labs/flux-1-schnell`. For editing it sends multipart fields `prompt`, `width`, and `height`, plus `input_image_0` to `@cf/black-forest-labs/flux-2-klein-4b`. It accepts raw image bytes or JSON with a base64 `result.image`. Pillow prepares large images and optional guide overlays; backend validation checks decoded type, size, and dimensions. The model output is not quality-scored automatically; quality evaluation would be a future test/evaluation capability.

**Interviewer — Critical follow-up:** Is four steps a quality guarantee?

**My answer:** No. It is the configured request parameter. Quality depends on model behavior and input, and I do not claim a benchmark or guarantee.

**What the interviewer is evaluating:** Correct distinction between provider contract and model internals.

**Keywords to remember:** hosted inference, conditioning, JSON, multipart, bytes/base64, no training claim.

**Source code reference:** `backend/config.py`; `backend/providers/cloudflare.py`; `backend/validation.py`; `backend/costing.py`.

## Project introductions

### 30 seconds

“NovaMind AI is a web studio for generating and editing images with hosted FLUX models. I built the application around the inference call: authentication, job status, private image storage, asynchronous processing, and usage limits. It was validated on AWS and later decommissioned, so it is a completed portfolio project, not a live service.”

### 60 seconds

“I wanted to make image generation work as a complete user workflow. Users authenticate, submit an image job, track it, and retrieve the result privately. The API reserves quota and queues work; a background worker calls Cloudflare Workers AI and stores the result. I handled retries carefully because a provider timeout can have an uncertain outcome. The stack was deployed and validated, then shut down to avoid ongoing costs.”

### Two minutes

“The app has a React and TypeScript studio for text-to-image generation and reference-based editing. Cognito handles sign-in, while API Gateway validates the token. The Python API Lambda derives identity from claims, checks administrator access for inference, validates input, estimates cost, and writes the job and quota reservation to DynamoDB. It then publishes to SQS. A worker claims the job conditionally, retrieves the Cloudflare credential from Secrets Manager, reads any private input image, calls FLUX.1 Schnell or FLUX.2 Klein 4B, validates output, stores it in private S3, and updates status. The browser polls and retrieves authorized images with presigned URLs.

“The main trade-off is reliability versus complexity. SQS and reconciliation handle asynchronous delivery, but DynamoDB and SQS are not one transaction and external inference cannot always be exactly once. Ambiguous calls are not blindly retried. The deployment was validated in AWS, then decommissioned on December 6, 2026. Source remains, but full deployed-data restoration is not guaranteed.”

### Five minutes and senior architect answer

Use the detailed walkthrough in [Question 48](#question-48-trace-a-generation-request-through-the-code), then add the failure model from [Question 49](#question-49-what-states-and-retry-decisions-are-implemented) and the trade-offs in [Question 50](#question-50-how-is-estimated-inference-cost-calculated). For a senior architect, emphasize that SQS delivery is at least once, admission is atomic only inside DynamoDB, global quota is a potential hot key, provider outcomes can be ambiguous, and current pilot limits do not prove scale. Mention transactional outbox, sharded admission, formal RPO/RTO, and provider-supported idempotency only as possible future improvements.

## Additional mock interview depth

The five original sessions remain above. To deepen each session, use the following non-repeating continuation exchanges.

### Mock Interview 1 — HR and project introduction: continuation

**Interviewer:** Why did you decommission work you had completed?

**My answer:** I completed the deployment validation, then removed the stack to avoid unnecessary ongoing costs. I kept source and IaC, but did not retain a full recovery backup.

**Interviewer:** What part represents your own contribution?

**My answer:** The integration and application logic, tests, infrastructure composition, packaging, and deployment validation. I did not create AWS services or train the model.

### Mock Interview 2 — AWS cloud and serverless: continuation

**Interviewer:** What is your biggest AWS consistency boundary?

**My answer:** DynamoDB admission and SQS publish are separate. I use idempotent resubmission for a queued job; a transactional outbox would be a stronger future design.

**Interviewer:** Why not Step Functions?

**My answer:** The current worker flow is relatively compact and queue-driven. Step Functions could make complex multi-step orchestration and waits more explicit, but I did not implement it.

### Mock Interview 3 — Generative AI: continuation

**Interviewer:** How would you compare generated-image quality?

**My answer:** I would define a representative prompt and editing set, measure task-specific human ratings and failure categories, and version model/configuration. The project does not claim automated quality benchmarks.

**Interviewer:** What if Cloudflare changes a response format?

**My answer:** Provider contract tests should detect the change. I would update the adapter against current documentation, validate fixtures, then deploy after review. There is no automatic fallback provider.

### Mock Interview 4 — Distributed systems, security, and FinOps: continuation

**Interviewer:** What if an image exists but Gallery metadata is missing?

**My answer:** I would correlate the job’s output keys and provider attempt with S3 and DynamoDB state. Since those services do not share a transaction, I would avoid deleting or replaying until I know whether inference succeeded.

**Interviewer:** Is CORS an authorization control?

**My answer:** No. CORS limits browser access behavior. API Gateway authentication and server-side ownership checks enforce access.

### Mock Interview 5 — Senior architect: continuation

**Interviewer:** What would you change before scaling?

**My answer:** I would load-test under explicit budget bounds, measure contention on the global quota item, review provider rate limits, and add operational thresholds for queue age and failures. Then I would decide whether sharded admission or another workflow engine is justified.

**Interviewer:** What is your recovery objective?

**My answer:** The project did not establish formal RPO/RTO. I would define them with stakeholders, implement backups and restore tests, and verify recovery before claiming a target.

## Speaking vocabulary

- **Idempotency:** Repeating a request does not create another logical job.
- **Atomicity:** A group of database changes succeeds together or none succeeds.
- **Conditional transaction:** A transaction that only applies if its conditions remain true.
- **Reconciliation:** A scheduled comparison that repairs eligible stale state.
- **Ambiguous outcome:** I cannot determine whether a remote provider completed a request.
- **Eventual consistency:** Separate services can temporarily show different state.
- **Admission control:** Deciding whether to accept work before it uses resources.
- **Fault tolerance:** Continuing or recovering safely when a component fails.
- **RPO:** The acceptable amount of data loss measured in time.
- **RTO:** The acceptable time to restore service.

## Rapid revision: individual prompts

### 50 must-know questions

1. What did I build?
2. Why did I build it?
3. Who can submit inference?
4. What runs in the browser?
5. What does CloudFront OAC protect?
6. How does Cognito fit?
7. Which identity claims does the API trust?
8. How is administrator access enforced?
9. Why API Gateway?
10. Why split API and worker?
11. Why SQS?
12. What does the event-source mapping do?
13. What is at-least-once delivery?
14. Why is the DLQ useful?
15. How do conditional claims help?
16. Can provider execution be exactly once?
17. What does DynamoDB store?
18. What are the table keys?
19. What are the three GSI names?
20. How is quota reservation atomic?
21. Why use UTC quota keys?
22. How does upload work?
23. What is a presigned URL?
24. How is image ownership checked?
25. Where are Cloudflare credentials stored?
26. Which model generates images?
27. Which model edits images?
28. What are the request formats?
29. How are provider responses parsed?
30. What does Pillow do here?
31. What happens after provider timeout?
32. What does reconciliation recover?
33. What is administrator replay allowed to retry?
34. How is inference cost estimated?
35. What is a micro-USD?
36. What are the 20/40/$0.10 limits?
37. What does worker concurrency 2 mean?
38. What does the $10 AWS Budget do?
39. Why Lambda over EC2?
40. Why DynamoDB over RDS?
41. Why not Bedrock in this release?
42. How did I test without live inference?
43. How was Lambda packaging validated?
44. What does CDK synthesis produce?
45. Was CI/CD implemented?
46. What is the deployment status now?
47. Why did I decommission the stack?
48. Can I restore all prior data?
49. Is account-wide zero billing proven?
50. What would I improve next?

### 20 critical follow-ups

1. What if DynamoDB commits but SQS publish fails?
2. What if two workers claim one job?
3. What if the provider succeeds and the response is lost?
4. What if output is in S3 but job update fails?
5. What if reconciliation sees an active job?
6. Which failures are safe to replay?
7. What if a regular user calls an admin route?
8. What if a presigned URL is shared?
9. What if a Cloudflare token leaks?
10. What if quotas race at the limit?
11. What if the global quota key becomes hot?
12. What is not transactional across AWS services?
13. How do failed jobs affect reservations?
14. How do estimates differ from bills?
15. What if provider returns 429?
16. What if the queue age grows?
17. What if Lambda concurrency is exhausted?
18. What would a 10,000-user design need?
19. What happened to retained resources at teardown?
20. What evidence supports “successfully validated”?

'''
p.write_text(s,encoding='utf-8')

- API routes and Cognito claim handling: `backend/lambda_api.py`.
- Job contracts and validation: `backend/domain/models.py`, `backend/validation.py`.
- Generation, retries, replay, and recovery: `backend/services/generation.py`.
- DynamoDB access patterns and transactions: `backend/repositories/dynamodb.py`.
- S3 signed uploads and downloads: `backend/repositories/s3.py`.
- SQS publishing: `backend/repositories/sqs.py`.
- Provider request/response handling: `backend/providers/cloudflare.py`.
- Worker and reconciliation entry points: `backend/worker.py`, `backend/reconcile.py`.
- Runtime settings and estimates: `backend/config.py`, `backend/costing.py`.
- Frontend auth/API/studios/workspaces: `frontend/src/lib/auth.ts`, `frontend/src/lib/api.ts`, `frontend/src/features/studio/`, `frontend/src/features/workspace/WorkspaceViews.tsx`.
- AWS resources and policies: `infra/lib/novamind-image-stack.ts`, `infra/config/environments.ts`.
- Packaging and deployment: `infra/scripts/package-lambda.ps1`, `infra/scripts/deploy-dev.ps1`, `infra/scripts/render-runtime-config.py`.
- Tests: `backend/tests/`, `frontend/src/**/*.test.tsx`; deployment evidence in `_audit/P7.3R4` and `_audit/P7.3R5`.

## Interview closing statement

“NovaMind AI gave me practical experience building the system around hosted image inference: authentication, asynchronous processing, private storage, quota admission, failure handling, and infrastructure deployment. I also learned to be precise about what the evidence proves. The project was validated on AWS, later decommissioned, and its source remains available, while recovery of the former deployed data is not guaranteed.”

