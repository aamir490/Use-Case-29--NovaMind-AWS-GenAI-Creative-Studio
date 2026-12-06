<div align="center">

<img src="novamind-logo.png" alt="NovaMind AI" width="132" />

# NovaMind AI — AWS-Powered Generative AI Creative Studio

### Secure, Scalable and Cost-Controlled Serverless Image Generation & Editing Platform

**Designed and developed by Aamir Imran**<br />
Project Development: **Completed** · AWS Deployment: **Successfully Validated** · AWS Infrastructure: **Decommissioned** · Project Type: **Professional Portfolio**

![Project Development: Completed](https://img.shields.io/badge/Project%20Development-Completed-2E8B57)
![AWS Deployment: Successfully Validated](https://img.shields.io/badge/AWS%20Deployment-Successfully%20Validated-2E8B57)
![AWS Infrastructure: Decommissioned](https://img.shields.io/badge/AWS%20Infrastructure-Decommissioned-6B7280)
![Project Type: Professional Portfolio](https://img.shields.io/badge/Project%20Type-Professional%20Portfolio-4F46E5)

[![GitHub](https://img.shields.io/badge/GitHub-aamir490-181717?logo=github)](https://github.com/aamir490)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Aamir%20Imran-0A66C2?logo=linkedin)](https://www.linkedin.com/in/aamir-imran/)

![AWS](https://img.shields.io/badge/AWS-Cloud-232F3E?logo=amazonaws)
![Generative AI](https://img.shields.io/badge/Generative%20AI-Image%20workflows-7B61FF)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript)
![Tailwind CSS](https://img.shields.io/badge/Tailwind%20CSS-3-06B6D4?logo=tailwindcss)

![AWS Lambda](https://img.shields.io/badge/AWS%20Lambda-Python-FF9900?logo=awslambda)
![API Gateway](https://img.shields.io/badge/API%20Gateway-REST-FF4F8B?logo=amazonapigateway)
![Amazon Cognito](https://img.shields.io/badge/Amazon-Cognito-DD344C?logo=amazoncognito)
![Amazon S3](https://img.shields.io/badge/Amazon-S3-569A31?logo=amazons3)
![DynamoDB](https://img.shields.io/badge/Amazon-DynamoDB-4053D6?logo=amazondynamodb)
![Amazon SQS](https://img.shields.io/badge/Amazon-SQS-FF4F8B?logo=amazonsqs)
![CloudFront](https://img.shields.io/badge/Amazon-CloudFront-8C4FFF?logo=amazoncloudfront)
![AWS CDK](https://img.shields.io/badge/AWS-CDK-232F3E?logo=amazonaws)
![Cloudflare Workers AI](https://img.shields.io/badge/Cloudflare-Workers%20AI-F38020?logo=cloudflare)

</div>

## Contents

- [Why I built NovaMind AI](#why-i-built-novamind-ai)
- [What the application does](#what-the-application-does)
- [Active Generative AI Architecture](#active-generative-ai-architecture)
- [AWS services](#aws-services)
- [Frontend and external technologies](#frontend-and-external-technologies)
- [Cloudflare Workers AI integration](#cloudflare-workers-ai-integration)
- [End-to-end workflow](#end-to-end-workflow)
- [Application screenshots](#application-screenshots-historical-interface-walkthrough)
- [AWS Infrastructure — Deployment Evidence](#aws-infrastructure-historical-deployment-evidence)
- [Security architecture](#security-architecture)
- [Reliability and asynchronous processing](#reliability-and-asynchronous-processing)
- [FinOps and cost controls](#finops-and-cost-controls)
- [Engineering challenges and solutions](#engineering-challenges-and-solutions)
- [Repository structure](#repository-structure)
- [Local setup and deployment](#local-setup-and-deployment)
- [Testing and validation](#testing-and-validation)
- [What I learned](#what-i-learned)
- [Project status and scope](#project-status-and-scope)
- [About me](#about-me)

## Why I built NovaMind AI

I wanted to build a practical creative tool around image generation and editing, then take it beyond a model demo. A prompt box connected to an inference API can produce an image, but it leaves the hard application work unanswered: who may submit a request, where source images live, how long-running work is tracked, what happens after a timeout, and how usage is bounded.

Those questions shaped this project. I chose a serverless AWS design so the application could use managed identity, storage, queues, persistence, monitoring, and infrastructure provisioning without running a fleet of always-on application servers. I put inference behind an asynchronous job workflow because model calls can take longer than a normal web request and need explicit status, retry, and failure handling.

The result gave me hands-on experience connecting a hosted image model to a complete application: Cognito identity, API authorization, atomic quota reservations, SQS processing, private S3 objects, DynamoDB job state, operational recovery, and an infrastructure deployment process. The work was as much about controlling side effects and failure cases as it was about calling a model endpoint.

## What the application does

NovaMind AI is a browser-based image creation workspace for authenticated users. An administrator can submit inference jobs; regular users can use the authenticated read-only workspace where enabled. Public self-registration is disabled in the deployed Cognito user pool.

- **Text-to-image generation** using Cloudflare Workers AI FLUX.1 Schnell.
- **Reference-based image editing** using FLUX.2 Klein 4B, with an optional painted guide on the source image.
- **Generation and Editing Studios**, including an interactive Konva canvas for the edit guide.
- **Image Gallery** with owner-scoped previews, downloads, and deletion.
- **Cognito sign-in** and server-side administrator checks for inference and administration operations.
- **Usage and Administration dashboards** for daily quotas, job history, status counts, and estimated inference usage.
- **Asynchronous job processing** with job-status polling, bounded retries, and recovery handling.
- **Private image storage** with short-lived presigned upload and access URLs.
- **Application-level inference reservations** intended to bound accepted daily workload and estimated provider usage.

## Active Generative AI Architecture

![NovaMind AI active Generative AI architecture](aws_resources_pic/aws-architecutre.png)

*Figure 1 — Active AWS and Cloudflare architecture. The diagram documents the Generative AI application; it does not represent the suspended Agentic AI work as deployed functionality.*

The application has several deliberately separate paths. The **browser downloads the static React application from CloudFront**, which reads the private web S3 origin through Origin Access Control (OAC). The **browser authenticates directly with Cognito** using the Cognito client library. After sign-in, the browser sends a Cognito-issued JWT to **API Gateway**, whose Cognito authorizer validates the request before invoking the API Lambda. For image bytes, the browser uses short-lived, owner-scoped presigned S3 URLs; image data does not need to pass through the API Lambda.

The API Lambda validates the authenticated identity, request, admin requirements, and quotas. It records the job and usage reservation in DynamoDB and publishes a job message to SQS. A Lambda event-source mapping invokes the worker. The worker retrieves the Cloudflare credential from Secrets Manager, reads any source image from private S3, calls the selected Cloudflare model over HTTPS, stores the result in private S3, and updates job state and usage. The frontend polls the API for job status and obtains a presigned URL for authorized images.

The stack also includes a reconciliation Lambda on an EventBridge schedule. It checks for eligible stale work and repairs recoverable state through the applicationâ€™s guarded job logic. Failed queue deliveries can reach an SQS dead-letter queue (DLQ) after the configured receive limit. CloudWatch provides logs and operational alarms; AWS Budgets provides monthly spend monitoring and optional notifications.

## AWS services

| AWS Service | Purpose in NovaMind AI | Why I chose it |
|---|---|---|
| Amazon CloudFront | Delivers the static single-page application over HTTPS. | It provides a managed global edge entry point and works with a private S3 origin. |
| Amazon S3 | Holds the frontend assets and user image objects in separate private buckets. | It stores static files and larger image payloads without routing bytes through Lambda. |
| Amazon Cognito | Authenticates users and issues JWTs; the `NovaMindAdmins` group gates server-side administrative operations. | It supplies managed user-pool authentication integrated with the API authorizer. |
| Amazon API Gateway | Exposes the authenticated REST API for jobs, usage, Gallery, and administration. | It validates Cognito tokens before requests reach the API Lambda. |
| AWS Lambda | Runs API, asynchronous worker, and reconciliation handlers on Python 3.12. | Each function can scale with demand and has a narrow application responsibility. |
| Amazon DynamoDB | Persists job records, idempotency data, quota reservations, usage, and status counters. | Conditional writes and transactions support atomic admission and state transitions. |
| Amazon SQS | Buffers asynchronous image-generation and editing jobs. | It decouples API response time from variable inference processing time. |
| SQS dead-letter queues | Hold jobs that exceed the configured receive/retry policy for inspection. | They make repeated delivery failures visible without silently discarding the job. |
| Amazon EventBridge | Schedules periodic reconciliation of eligible stale jobs. | It provides a managed timer for operational recovery checks. |
| AWS Secrets Manager | Stores the Cloudflare account credential used by the worker. | The provider token is fetched at runtime and is not packaged in the browser or Lambda source. |
| AWS IAM | Scopes each Lambdaâ€™s access to the required queues, table, secret, and user image prefix. | Least-privilege roles reduce the impact of a handler defect; the worker explicitly denies Bedrock invocation. |
| Amazon CloudWatch | Receives Lambda logs, metrics, and alarms. | It gives operators evidence for failures and service health. |
| AWS Budgets | Tracks the configured $10 monthly AWS cost budget and forecast alert when an email subscriber is configured. | It adds account-level cost visibility; it is an alerting control, not a spending cap. |
| AWS CloudFormation | Represents the provisioned stack and its deployment changes. | It records the infrastructure state managed by CDK. |
| AWS CDK | Defines the stack in TypeScript and synthesizes CloudFormation templates. | Infrastructure remains reviewable alongside application source and can be synthesized before deployment. CDK is a development framework, not a runtime AWS service. |

## Frontend and external technologies

| Technology | Use |
|---|---|
| React, TypeScript, and Vite | Build the browser application and its typed UI modules. |
| Tailwind CSS | Provides the utility styling configuration used by the frontend. |
| Konva and React-Konva | Power the canvas used to paint an optional editing guide. |
| Amazon Cognito Identity JS | Manages Cognito sign-in from the browser. |
| Python, boto3, and Pillow | Implement the Lambda application, AWS clients, and bounded image validation/preparation. |
| Cloudflare Workers AI | Hosts the FLUX text-to-image and image-editing inference endpoints called by the worker. |

## Cloudflare Workers AI integration

The deployed application uses Cloudflare Workers AI as its explicit inference provider:

- **Generation:** `@cf/black-forest-labs/flux-1-schnell`
- **Reference-based editing:** `@cf/black-forest-labs/flux-2-klein-4b`

The worker sends HTTPS requests to Cloudflareâ€™s account-scoped AI run API. Generation sends a JSON prompt request with the configured step count. Editing sends multipart form data containing the prompt, requested dimensions, and prepared reference image; when the user paints a guide, the backend prepares that guide with the source image before the provider request. The provider adapter handles image bytes and the JSON/base64 image response shape, validates the returned image, and persists valid output to S3.

The worker reads the account ID and API token from the configured Secrets Manager secret. The frontend never receives those credentials. Provider errors are converted to sanitized application errors. Retry decisions are bounded, and ambiguous network outcomes are not blindly replayed because Cloudflare may have accepted a request before a timeout. The app records estimated inference cost as usage data; estimates do not represent a Cloudflare invoice or total AWS cost.

Hosted inference lets this project integrate image models without downloading model weights, provisioning GPU instances, or operating model-serving infrastructure. It also means provider availability, pricing, limits, and billing remain external dependencies that must be reviewed separately.

## End-to-end workflow

1. A user opens the React application from CloudFront. CloudFront reads the private frontend bucket through OAC.
2. The user signs in directly with Cognito; the browser receives a Cognito session token.
3. The browser sends authenticated API requests with the token to API Gateway.
4. API Gateway validates the Cognito token. The API Lambda derives the user ID from verified claims and checks administrator membership for protected operations.
5. For an image input, the API returns a short-lived presigned upload request. The browser uploads the image directly to the private image bucket under the userâ€™s object prefix.
6. The API validates the job request and atomically reserves applicable per-user/global quota and estimated daily inference cost while recording job state.
7. The API publishes the job to SQS and returns the accepted job identifier.
8. The SQS event-source mapping invokes the worker with batch size 1, maximum concurrency 2, and partial batch failure reporting.
9. The worker retrieves Cloudflare credentials from Secrets Manager and reads the authorized source image from S3 when editing.
10. The worker calls the selected Cloudflare model over HTTPS, validates the output, and writes the generated or edited image to private S3.
11. The worker updates job state and usage records in DynamoDB. Bounded retry and idempotency rules protect state from duplicate delivery and uncertain provider outcomes.
12. The frontend polls the authenticated API for job completion and refreshes Usage or Gallery data.
13. For an image preview or download, the API checks ownership and returns a short-lived presigned S3 URL. The browser retrieves the image directly from private S3.

## Application screenshots — historical interface walkthrough

These screenshots document the application interface during the completed AWS pilot. They are historical evidence and do not indicate that the application is currently hosted.

### Landing pages

The landing views introduce NovaMind AI and its creative workflow before authentication.

![NovaMind AI landing page](project_pics/landing_page_1.png)

*Figure 2 — Public landing page and workspace entry point.*

![NovaMind AI product overview](project_pics/landing_page_2.png)

*Figure 3 — Landing-page presentation of product capabilities.*

![NovaMind AI workflow overview](project_pics/landing_page_3.png)

*Figure 4 — Landing-page workflow and feature overview.*

### Authentication

This capture shows the Cognito sign-in screen used by the application. It is historical UI evidence; the AWS user pool has since been decommissioned.

![NovaMind AI Cognito sign-in screen](project_pics/Login_page_4.png)

*Figure 5 — Application sign-in interface.*

### Generation Studio

The generation views show the prompt-driven studio and its result area connected to asynchronous job submission.

![NovaMind AI Generation Studio](project_pics/Generate_page_1.png)

*Figure 6 — Generation Studio before submitting a prompt.*

![NovaMind AI generation result view](project_pics/Generate_page_2.png)

*Figure 7 — Generation Studio displaying a completed job.*

### Generated artwork

These sample outputs illustrate visual results included with the project; they are not performance measurements.

![Generated artwork sample one](project_pics/Image_generation_result_1.jpg)

*Figure 8 — Sample generated artwork.*

![Generated artwork sample two](project_pics/Image_generation_result_2.jpg)

*Figure 9 — Sample generated artwork.*

![Generated artwork sample three](project_pics/Image_generation_result_3.jpg)

*Figure 10 — Sample generated artwork.*

![Generated artwork sample four](project_pics/Image_geneation_reault_4.jpg)

*Figure 11 — Sample generated artwork (original filename retained).*

### Editing Studio

The Editing Studio captures show reference-image editing and the canvas-assisted guide workflow.

![NovaMind AI Editing Studio](project_pics/Edit_image_1.png)

*Figure 12 — Editing Studio with its image input and editing controls.*

![NovaMind AI canvas-assisted editing result](project_pics/Edir_iamge_2.png)

*Figure 13 — Editing workspace showing an image-editing result.*

### Gallery

The Gallery organizes completed user images and their available actions.

![NovaMind AI image Gallery](project_pics/Gallery_1.png)

*Figure 14 — Gallery view from the deployed application.*

### Usage dashboard

The Usage dashboard presents job activity and estimated inference usage. Its figures are historical and should not be interpreted as current account data.

![NovaMind AI Usage dashboard](project_pics/Usage_1.png)

*Figure 15 — Usage and estimated-cost dashboard.*

### Administration

The administrator dashboard summarizes job status and operational usage for the pilot.

![NovaMind AI Administration dashboard](project_pics/Administration_1.png)

*Figure 16 — Administrator view of job and usage metrics.*

## AWS Infrastructure: historical deployment evidence

The AWS console captures below document the successful deployment before its teardown. The stack first reached `UPDATE_COMPLETE` with 134 CloudFormation-managed resources. The subsequent teardown reached `DELETE_COMPLETE` on December 6, 2026. Retained resources were cleaned up and IAM resources were preserved. These screenshots are historical deployment evidence, not proof of current AWS hosting.

### Amazon API Gateway

The API Gateway console capture documents the authenticated API layer used by the browser application.

![Amazon API Gateway deployment](aws_resources_pic/aws-api-gateway.png)

*Figure 17 — API Gateway resource evidence from the deployed stack.*

### AWS CloudFormation

This stack view records the infrastructure lifecycle and is historical evidence of deployment state.

![AWS CloudFormation stack](aws_resources_pic/aws-cloudformation.png)

*Figure 18 — CloudFormation stack evidence from the deployment.*

### Amazon CloudFront

The distribution delivered the static frontend through the private S3 origin.

![Amazon CloudFront distribution](aws_resources_pic/aws-cloudfront.png)

*Figure 19 — CloudFront distribution evidence.*

### Amazon CloudWatch

CloudWatch provided operational logs and monitoring for the Lambda application.

![Amazon CloudWatch monitoring](aws_resources_pic/aws-cloudwatch.png)

*Figure 20 — CloudWatch operational evidence.*

### Amazon Cognito

Cognito provided user-pool authentication and the administrator group used by server-side authorization.

![Amazon Cognito user pool](aws_resources_pic/aws-cognito.png)

*Figure 21 — Cognito authentication resource evidence.*

### Amazon DynamoDB

DynamoDB stored job, quota, usage, and related application state.

![Amazon DynamoDB tables](aws_resources_pic/aws-DynamoDB.png)

*Figure 22 — DynamoDB persistence layer evidence.*

### AWS Lambda

The Lambda functions implemented the authenticated API, asynchronous worker, and reconciliation tasks.

![AWS Lambda functions](aws_resources_pic/aws-lambda.png)

*Figure 23 — Lambda compute resources from the deployed stack.*

### Amazon S3

The S3 resources held private frontend assets and user image objects.

![Amazon S3 buckets](aws_resources_pic/aws-s3-bucket.png)

*Figure 24 — S3 storage resource evidence.*

### AWS Secrets Manager

Secrets Manager stored the external provider credential for worker-side retrieval. The screenshot is historical and does not expose or imply a currently active secret.

![AWS Secrets Manager secret](aws_resources_pic/aws-secret-manager.png)

*Figure 25 — Secrets Manager integration evidence.*

### Amazon SQS

SQS buffered image jobs and routed repeatedly failing deliveries to a dead-letter queue.

![Amazon SQS queues](aws_resources_pic/aws-sqs.png)

*Figure 26 — SQS job and dead-letter queue evidence.*

### Cloudflare Workers AI integration

This provider dashboard capture documents the external inference integration used during the pilot; it does not show current provider availability.

![Cloudflare Workers AI FLUX integration](aws_resources_pic/cloudflare-flux.png)

*Figure 27 — Historical Cloudflare FLUX integration evidence.*

**Screenshot privacy note:** Several historical AWS console captures visibly contain an account holder name and AWS account ID. The signed-in application captures may show usernames, prompts, job details, private images, or usage data; the Cloudflare capture may show provider account context. The images are intentionally preserved as requested. Review these details before making the repository public.

## Security architecture

- **Cognito authentication:** API routes use a Cognito authorizer. The API derives user identity from verified claims rather than trusting a user ID supplied by the browser.
- **Administrator authorization:** sensitive administration and inference operations check the `NovaMindAdmins` group on the server. A frontend-only role indicator is not the authorization boundary.
- **No public self-registration:** the deployed user pool is configured with self sign-up disabled.
- **Private S3 access:** both web and image buckets block public access. CloudFront uses OAC for the web origin. User image access is issued through short-lived owner-scoped presigned URLs.
- **Scoped IAM:** Lambda execution roles receive task-specific permissions. The worker role explicitly denies `bedrock:InvokeModel*` in the active configuration.
- **Credential handling:** Cloudflare credentials are stored in Secrets Manager and retrieved by the worker. Public runtime configuration contains only API and Cognito identifiers.
- **Input validation:** API and provider paths validate prompts, upload metadata, image size/type/dimensions, and job inputs before processing.
- **External transport and diagnostics:** model calls use HTTPS. Application errors and operational logs are sanitized to avoid logging tokens, prompts, or image contents.

These are implemented controls, not a claim of certification or a substitute for an independent security assessment.

## Reliability and asynchronous processing

SQS separates the short API submission request from longer image inference. The deployed job mapping uses batch size 1, maximum concurrency 2, and partial batch failure reporting. The queue has a 24-minute visibility timeout for the workerâ€™s four-minute execution window, a four-day retention period, and a DLQ configured after three receives with fourteen-day retention.

The backend uses idempotency keys and conditional job transitions so duplicate queue delivery does not intentionally duplicate a completed operation. Provider attempts are recorded; retryable failures are bounded, while ambiguous provider outcomes are not automatically replayed. An administrator replay route is guarded and limited to eligible known-safe failures. A five-minute EventBridge schedule invokes reconciliation for stale work. CloudWatch logs and alarms support operational investigation.

These mechanisms reduce the chance that a browser timeout, duplicate delivery, or transient dependency failure leaves the user without a clear job state. They cannot guarantee that an external provider never experiences an outage or ambiguous response.

## FinOps and cost controls

The deployed pilot configuration records the following application limits:

- **20 accepted jobs per user per UTC day**.
- **40 accepted jobs globally per UTC day**.
- **$0.10 estimated inference reservation per UTC day globally**.
- **Worker event-source maximum concurrency: 2**.
- **UTC quota reset:** 00:00 UTC (05:30 IST).
- **Inference access:** administrator-controlled.
- **AWS monthly budget:** $10 with an 80% forecast alert when a notification subscriber is configured.

Quota and estimated-cost reservations are application controls around accepted work. They are not a guaranteed Cloudflare billing cap, and they do not cap AWS charges. AWS Budgets sends monitoring alerts; it does not automatically stop spending. Actual provider and AWS charges can differ from application estimates because of pricing changes, retries, taxes, and infrastructure use.

The serverless design avoids an always-on application server and the active stack does not invoke Bedrock. Queue concurrency, request quotas, and bounded retries limit the rate of inference work accepted by the application.

## Engineering challenges and solutions

| Engineering Challenge | My Solution | Engineering Benefit |
|---|---|---|
| Model calls can exceed a normal browser/API request window. | Persist a job, return an identifier, and process through SQS and a Lambda worker. | Submission stays separate from variable-duration inference. |
| Users must not access another userâ€™s source or output images. | Keep S3 private, use user-prefixed object keys, and authorize before issuing short-lived presigned URLs. | Image bytes can move directly between browser and S3 without making the bucket public. |
| Duplicate delivery and retries can affect state or provider spend. | Use idempotency, conditional state transitions, bounded retry rules, and ambiguous-outcome protection. | The backend makes retry decisions explicit and records attempt outcomes. |
| Inference must be limited and estimated cost visible. | Reserve quotas atomically before queue publication and report the UTC reset and estimate basis. | Limits are enforced before work is admitted, while dashboards distinguish estimates from billing. |
| Provider credentials must not reach the browser or source repository. | Retrieve the Cloudflare secret in the worker from Secrets Manager. | Static assets and public runtime configuration contain no provider token. |
| A deployment can change many related resources. | Define infrastructure in CDK, synthesize account-bound assemblies, and compare proposed changes before deployment. | Infrastructure changes can be reviewed before CloudFormation applies them. |
| Stuck jobs require a recovery path. | Schedule guarded reconciliation through EventBridge and use a DLQ for repeated delivery failures. | Recoverable state can be found without automatically replaying ambiguous paid requests. |

## Repository structure

```text
AI_Image_Editor/
├── backend/                  # Python API, worker, domain, storage, providers and tests
├── frontend/                 # React + TypeScript application and frontend tests
├── infra/                    # AWS CDK source, packaging and deployment scripts
├── tests/                    # Shared test guidance
├── project_pics/             # Application screenshots and sample artwork
├── aws_resources_pic/        # Architecture and AWS/provider evidence screenshots
├── _audit/                   # Local validation and deployment evidence
├── .env.example              # Safe local environment template
└── README.md                 # Project overview and operating notes
```

Generated CDK assemblies, Lambda build directories, `node_modules`, Python environments, caches, and other local build output are intentionally omitted from this overview.

## Local setup and deployment

### Prerequisites

- Python 3.12 and pip.
- Node.js and npm compatible with the lockfiles.
- AWS CLI and AWS CDK CLI for infrastructure work.
- An AWS profile with appropriate permissions for future infrastructure work. The previous CDK bootstrap assets bucket was deleted during teardown, so fresh CDK bootstrapping in the target account and Region may be required before redeployment.
- A Cloudflare Workers AI credential only for a separately authorized live deployment. Never place it in the frontend or commit it to Git.

### Frontend development

```powershell
Set-Location frontend
npm ci --legacy-peer-deps
npm run dev
```

The checked-in runtime configuration is intentionally blank for the API and Cognito pool/client. Local UI work can use the applicationâ€™s preview behavior; authenticated API calls require valid runtime values. `frontend/public/runtime-config.js` is public and must contain only API/Cognito identifiers, never provider secrets.

### Backend tests

Create a local environment and install the backendâ€™s pinned-range runtime dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
```

Then, from the repository root, run the backend test suite:

```powershell
python -m unittest discover -s backend/tests -p "test_*.py"
```

The safe local defaults use a mock provider and do not make live inference calls. Durable AWS adapters are selected by the deployed Lambda environment; local tests should use isolated test settings and fixtures.

### Frontend checks

```powershell
Set-Location frontend
npm ci --legacy-peer-deps
npm test
npm run build
```

### Infrastructure validation

With project dependencies installed and `frontend/dist` available:

```powershell
Set-Location infra
npm ci
npm run build
npm run synth
```

Synthesis creates a local CDK/CloudFormation assembly; it does not itself deploy resources. The projectâ€™s deployment script is more consequential: it builds, synthesizes, runs `cdk deploy`, stores the supplied Cloudflare JSON in Secrets Manager, publishes public runtime configuration to S3, and invalidates CloudFront. Review the script and synthesized change set before running it, and use it only when deployment is authorized:

```powershell
Set-Location ..
./infra/scripts/deploy-dev.ps1 -CloudflareSecretFile "C:\secure\novamind-cloudflare.json"
```

The protected JSON file must contain `account_id` and `api_token`, live outside the repository, and have restricted filesystem access. The script is documented here but was not run while preparing this README. Recreating infrastructure can produce new resource IDs, API endpoints, and runtime configuration values; compare replacements and retained resources before applying any redeployment.

For teardown planning, review the CDK removal policies and retained S3, DynamoDB, and secret resources first. Do not treat stack deletion as permanent data erasure; retained resources need a separate, deliberate retention-policy decision.

## Testing and validation

I use backend tests for API, provider, persistence, authorization, quota, retry, and job-state behavior, and frontend tests for API and UI contracts. The repository also contains end-to-end offline integration coverage with DynamoDB Local and mocked provider/storage/queue boundaries.

The latest focused validation evidence available during this README update is from the P7.3R4/P7.3R5 release work on December 6, 2026: the targeted backend quota-transition and Gallery/DynamoDB regression tests passed (**8 tests**); targeted frontend API/Gallery tests passed (**6 tests**); the production frontend build passed; Linux Lambda handler imports and Pillow image operation validation passed for the packaged functions; and infrastructure TypeScript validation and account-bound CDK synthesis passed. The subsequent approved deployment reached CloudFormation `UPDATE_COMPLETE` with 134 resources preserved, and its recorded checks verified the Lambda assets, frontend delivery, queue state, security controls, and existing data.

These are recorded results from that release evidence, not tests rerun as part of writing this README. I do not claim a penetration test, certification, load test, or continuing public availability.

## What I learned

I learned that a useful Generative AI product is a system around the model, not just the model request. The application needed authenticated identity, carefully scoped image access, an asynchronous state machine, and a cost admission decision before a paid request could begin.

Implementing this project also made the operational boundaries concrete: a provider timeout can be ambiguous, SQS delivery can repeat, usage counters need atomic updates, and a budget alert is not a spending limit. I gained practical experience packaging Python dependencies for the Lambda Linux runtime, validating a CDK assembly against an accountâ€™s deployed stack, and keeping the public frontend configuration separate from provider secrets.

## Project status and scope

The active project is **NovaMind AI — AWS-Powered Generative AI Creative Studio**. Project development is completed for the portfolio release. AWS hosting was decommissioned on December 6, 2026, after the successful deployment lifecycle: the stack had reached `UPDATE_COMPLETE` with 134 CloudFormation-managed resources, followed by `DELETE_COMPLETE`. Retained resources were cleaned up; IAM resources were preserved. Application source and infrastructure definitions remain available, but restoration of previously deployed data is not guaranteed because a complete backup was waived. All application and AWS screenshots in this README are historical deployment evidence, not proof of current hosting. Its active image inference path is Cloudflare Workers AI; Amazon Bedrock is not used for active inference, and the deployed worker role explicitly denies Bedrock model invocation. AgentCore, MCP, Strands, autonomous-agent, and campaign components are legacy or suspended development work and are not represented as part of this active Generative AI application. Campaign execution is disabled.

The repository currently has no root `LICENSE` file; no license or third-party ownership claim is implied by this README.

## About me

### Aamir Imran

AWS Cloud | DevOps | MLOps | Generative AI | Agentic AI Engineering

![Project Development: Completed](https://img.shields.io/badge/Project%20Development-Completed-2E8B57)
![AWS Deployment: Successfully Validated](https://img.shields.io/badge/AWS%20Deployment-Successfully%20Validated-2E8B57)
![AWS Infrastructure: Decommissioned](https://img.shields.io/badge/AWS%20Infrastructure-Decommissioned-6B7280)
![Project Type: Professional Portfolio](https://img.shields.io/badge/Project%20Type-Professional%20Portfolio-4F46E5)

[![GitHub](https://img.shields.io/badge/GitHub-aamir490-181717?logo=github)](https://github.com/aamir490)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Aamir%20Imran-0A66C2?logo=linkedin)](https://www.linkedin.com/in/aamir-imran/)

I enjoy building AI applications that combine useful model capabilities with secure access, reliable operations, and clear cost boundaries. NovaMind AI is my practical exploration of those engineering trade-offs in a serverless creative product.
