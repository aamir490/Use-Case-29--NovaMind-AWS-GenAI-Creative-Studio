import * as path from "node:path";
import * as fs from "node:fs";
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as apigateway from "aws-cdk-lib/aws-apigateway";
import * as agentcore from "aws-cdk-lib/aws-bedrockagentcore";
import * as budgets from "aws-cdk-lib/aws-budgets";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as origins from "aws-cdk-lib/aws-cloudfront-origins";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as cloudwatch from "aws-cdk-lib/aws-cloudwatch";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as eventsources from "aws-cdk-lib/aws-lambda-event-sources";
import * as events from "aws-cdk-lib/aws-events";
import * as eventTargets from "aws-cdk-lib/aws-events-targets";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import * as secretsmanager from "aws-cdk-lib/aws-secretsmanager";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3deploy from "aws-cdk-lib/aws-s3-deployment";
import * as sqs from "aws-cdk-lib/aws-sqs";
import { EnvironmentConfig } from "../config/environments";
import { agentCoreDeploymentEligible } from "./agent-expiry";

export interface NovaMindImageStackProps extends cdk.StackProps { target: EnvironmentConfig; }

export class NovaMindImageStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: NovaMindImageStackProps) {
    super(scope, id, props);
    const { target } = props;
    const name = (suffix: string) => `${target.prefix}-${target.environment}-${suffix}`;
    const providerSecret = target.cloudflareSecretArn
      ? secretsmanager.Secret.fromSecretCompleteArn(this, "CloudflareSecret", target.cloudflareSecretArn)
      : new secretsmanager.Secret(this, "CloudflareSecret", { secretName: name("cloudflare"), removalPolicy: cdk.RemovalPolicy.RETAIN });

    const assets = new s3.Bucket(this, "AssetBucket", {
      bucketName: name("assets"), blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED, enforceSSL: true,
      lifecycleRules: [{ expiration: cdk.Duration.days(30), prefix: "users/" }], removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    const web = new s3.Bucket(this, "WebBucket", {
      bucketName: name("web"), blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED, enforceSSL: true, removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    const distribution = new cloudfront.Distribution(this, "WebDistribution", {
      defaultRootObject: "index.html", priceClass: cloudfront.PriceClass.PRICE_CLASS_100,
      defaultBehavior: { origin: origins.S3BucketOrigin.withOriginAccessControl(web), viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS, compress: true },
      errorResponses: [{ httpStatus: 403, responseHttpStatus: 200, responsePagePath: "/index.html", ttl: cdk.Duration.minutes(1) }, { httpStatus: 404, responseHttpStatus: 200, responsePagePath: "/index.html", ttl: cdk.Duration.minutes(1) }],
    });
    assets.addCorsRule({ allowedOrigins: [`https://${distribution.distributionDomainName}`], allowedMethods: [s3.HttpMethods.POST], allowedHeaders: ["*"], exposedHeaders: ["ETag"], maxAge: 300 });
    const frontendDeployment = new s3deploy.BucketDeployment(this, "DeployFrontend", {
      sources: [s3deploy.Source.asset(path.join(__dirname, "../../frontend/dist"))], destinationBucket: web,
      distribution, distributionPaths: ["/*"], prune: true, retainOnDelete: false,
    });
    // CDK's BucketDeployment provider emits a broad CloudFront invalidation grant.
    // Replace it with this stack's distribution ARN before synthesis.
    const deploymentRole = (frontendDeployment as unknown as { handlerRole: iam.Role }).handlerRole;
    const deploymentPolicy = deploymentRole.node.findChild("DefaultPolicy").node.defaultChild as iam.CfnPolicy;
    deploymentPolicy.addPropertyOverride("PolicyDocument.Statement.2.Resource", distribution.distributionArn);

    const jobs = new dynamodb.Table(this, "JobsTable", {
      tableName: name("jobs"), partitionKey: { name: "pk", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "sk", type: dynamodb.AttributeType.STRING }, billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      encryption: dynamodb.TableEncryption.AWS_MANAGED, pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true }, timeToLiveAttribute: "expires_at",
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    // Campaign controls are authenticated, opt-in and administrator-only. Paid runtime stays disabled.
    const campaigns = new dynamodb.Table(this, "CampaignsTable", {
      tableName: name("campaigns"), partitionKey: { name: "pk", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "sk", type: dynamodb.AttributeType.STRING }, billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true }, removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    const campaignDlq = new sqs.Queue(this, "CampaignDlq", { queueName: name("campaigns-dlq"),
      encryption: sqs.QueueEncryption.SQS_MANAGED, retentionPeriod: cdk.Duration.days(14) });
    const campaignQueue = new sqs.Queue(this, "CampaignQueue", { queueName: name("campaigns"),
      encryption: sqs.QueueEncryption.SQS_MANAGED, visibilityTimeout: cdk.Duration.minutes(5),
      deadLetterQueue: { queue: campaignDlq, maxReceiveCount: 3 } });
    new logs.LogGroup(this, "AgentAuditLogs", { logGroupName: `/aws/novamind/${name("agent-audit")}`,
      retention: logs.RetentionDays.ONE_MONTH, removalPolicy: cdk.RemovalPolicy.RETAIN });
    jobs.addGlobalSecondaryIndex({ indexName: "job_id-index", partitionKey: { name: "job_id", type: dynamodb.AttributeType.STRING }, projectionType: dynamodb.ProjectionType.ALL });
    jobs.addGlobalSecondaryIndex({ indexName: "status-created_at-index", partitionKey: { name: "status", type: dynamodb.AttributeType.STRING }, sortKey: { name: "created_at", type: dynamodb.AttributeType.STRING }, projectionType: dynamodb.ProjectionType.ALL });
    jobs.addGlobalSecondaryIndex({ indexName: "status-updated_at-index", partitionKey: { name: "status", type: dynamodb.AttributeType.STRING }, sortKey: { name: "updated_at", type: dynamodb.AttributeType.STRING }, projectionType: dynamodb.ProjectionType.ALL });
    const dlq = new sqs.Queue(this, "JobsDlq", { queueName: name("jobs-dlq"), encryption: sqs.QueueEncryption.SQS_MANAGED, retentionPeriod: cdk.Duration.days(14) });
    const queue = new sqs.Queue(this, "JobsQueue", { queueName: name("jobs"), encryption: sqs.QueueEncryption.SQS_MANAGED, retentionPeriod: cdk.Duration.days(4), visibilityTimeout: cdk.Duration.minutes(24), deadLetterQueue: { queue: dlq, maxReceiveCount: 3 } });

    const lambdaPackage = path.join(__dirname, "../lambda-package");
    if (!fs.existsSync(path.join(lambdaPackage, "backend/lambda_api.py"))) {
      throw new Error("Lambda package is missing; run infra/scripts/package-lambda.ps1 before CDK synthesis.");
    }
    const code = lambda.Code.fromAsset(lambdaPackage);
    const liveInferenceEnabled = process.env.NOVAMIND_ENABLE_LIVE_INFERENCE === "true";
    const commonEnv = {
      NOVAMIND_ENV: target.environment, STORAGE_MODE: "durable", AI_PROVIDER: target.provider, REQUIRE_AUTH: "true", ALLOW_DEV_ANONYMOUS: "false",
      ENABLE_PREMIUM_BEDROCK: String(target.enablePremiumBedrock), JOB_TABLE_NAME: jobs.tableName, JOB_QUEUE_URL: queue.queueUrl,
      ASSET_BUCKET_NAME: assets.bucketName, CAMPAIGNS_TABLE: campaigns.tableName,
      MAX_CAMPAIGN_APPROVAL_BUDGET_MICROUSD: "5000000",
      ENABLE_LIVE_INFERENCE: String(liveInferenceEnabled), MAX_GLOBAL_DAILY_JOBS: "40", MAX_GLOBAL_DAILY_COST_MICROUSD: "100000",
      CORS_ALLOWED_ORIGINS: `https://${distribution.distributionDomainName}`, MAX_DAILY_JOBS: "20", MAX_JOB_ATTEMPTS: "3",
      MAX_UPLOAD_BYTES: "10485760", MAX_PROMPT_CHARS: "2000", MAX_IMAGE_WIDTH: "2048", MAX_IMAGE_HEIGHT: "2048",
      JOB_RETENTION_DAYS: "30", UPLOAD_URL_TTL_SECONDS: "900", DOWNLOAD_URL_TTL_SECONDS: "3600",
    };
    const workerEnv = liveInferenceEnabled ? { ...commonEnv, CLOUDFLARE_SECRET_ARN: providerSecret.secretArn } : commonEnv;
    const makeLogGroup = (suffix: string) => new logs.LogGroup(this, `${suffix}Logs`, { logGroupName: `/aws/lambda/${name(suffix.toLowerCase())}`, retention: logs.RetentionDays.ONE_MONTH, removalPolicy: cdk.RemovalPolicy.RETAIN });
    const apiLogs = makeLogGroup("api"); const workerLogs = makeLogGroup("worker"); const reconcileLogs = makeLogGroup("reconcile");
    const apiFn = new lambda.Function(this, "ApiFunction", { functionName: name("api"), runtime: lambda.Runtime.PYTHON_3_12, handler: "backend.lambda_api.lambda_handler", code, logGroup: apiLogs, timeout: cdk.Duration.seconds(15), memorySize: 512, environment: commonEnv, tracing: lambda.Tracing.ACTIVE });
    const workerFn = new lambda.Function(this, "WorkerFunction", { functionName: name("worker"), runtime: lambda.Runtime.PYTHON_3_12, handler: "backend.worker.lambda_handler", code, logGroup: workerLogs, timeout: cdk.Duration.minutes(4), memorySize: 1024, environment: workerEnv, tracing: lambda.Tracing.ACTIVE });
    const reconcileFn = new lambda.Function(this, "ReconcileFunction", { functionName: name("reconcile"), runtime: lambda.Runtime.PYTHON_3_12, handler: "backend.reconcile.lambda_handler", code, logGroup: reconcileLogs, timeout: cdk.Duration.seconds(30), memorySize: 256, environment: commonEnv });
    apiFn.node.addDependency(apiLogs); workerFn.node.addDependency(workerLogs); reconcileFn.node.addDependency(reconcileLogs);

    const tableResources = [jobs.tableArn, `${jobs.tableArn}/index/*`];
    apiFn.addToRolePolicy(new iam.PolicyStatement({ actions: ["dynamodb:GetItem", "dynamodb:Query", "dynamodb:UpdateItem", "dynamodb:TransactWriteItems"], resources: tableResources }));
    apiFn.addToRolePolicy(new iam.PolicyStatement({ actions: ["dynamodb:PutItem"], resources: [jobs.tableArn] }));
    campaigns.grantReadWriteData(apiFn);
    apiFn.addEnvironment("ENABLE_CAMPAIGN_CONTROL", String(process.env.NOVAMIND_ENABLE_CAMPAIGN_CONTROL === "true"));
    workerFn.addToRolePolicy(new iam.PolicyStatement({ actions: ["dynamodb:GetItem", "dynamodb:Query", "dynamodb:UpdateItem", "dynamodb:TransactWriteItems"], resources: tableResources }));
    workerFn.addToRolePolicy(new iam.PolicyStatement({ effect: iam.Effect.DENY, actions: ["bedrock:InvokeModel*"], resources: ["*"] }));
    reconcileFn.addToRolePolicy(new iam.PolicyStatement({ actions: ["dynamodb:Query", "dynamodb:UpdateItem", "dynamodb:TransactWriteItems"], resources: tableResources }));
    const userObjectArn = assets.arnForObjects("users/*");
    apiFn.addToRolePolicy(new iam.PolicyStatement({ actions: ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"], resources: [userObjectArn] }));
    workerFn.addToRolePolicy(new iam.PolicyStatement({ actions: ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"], resources: [userObjectArn] }));
    queue.grantSendMessages(apiFn);
    if (liveInferenceEnabled) {
      queue.grantConsumeMessages(workerFn);
      queue.grantSendMessages(reconcileFn);
      workerFn.addEventSource(new eventsources.SqsEventSource(queue, { batchSize: 1, maxConcurrency: 2, reportBatchItemFailures: true }));
    }
    new events.Rule(this, "QueueReconciliation", { schedule: events.Schedule.rate(cdk.Duration.minutes(5)), targets: [new eventTargets.LambdaFunction(reconcileFn)] });
    if (liveInferenceEnabled) providerSecret.grantRead(workerFn);
    if (target.enablePremiumBedrock) {
      if (!target.premiumModelArn) throw new Error("Premium Bedrock requires an explicit model ARN");
      workerFn.addToRolePolicy(new iam.PolicyStatement({ actions: ["bedrock:InvokeModel"], resources: [target.premiumModelArn] }));
    }

    const userPool = new cognito.UserPool(this, "UserPool", {
      userPoolName: name("users"), selfSignUpEnabled: false, signInAliases: { email: true, username: true },
      standardAttributes: { email: { required: true, mutable: true } },
      passwordPolicy: { minLength: 12, requireLowercase: true, requireUppercase: true, requireDigits: true, requireSymbols: true },
      accountRecovery: cognito.AccountRecovery.EMAIL_ONLY, removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    userPool.addGroup("NovaMindAdmins", { groupName: "NovaMindAdmins", description: "Server-authorized NovaMind administrators" });
    const client = userPool.addClient("WebClient", { authFlows: { userSrp: true }, preventUserExistenceErrors: true, enableTokenRevocation: true, accessTokenValidity: cdk.Duration.hours(1), idTokenValidity: cdk.Duration.hours(1), refreshTokenValidity: cdk.Duration.days(30) });
    // Managed resources are opt-in until a reviewed container, model rate card,
    // signed delegation target and account-specific integration tests exist.
    const agentImage = process.env.NOVAMIND_AGENTCORE_IMAGE_URI;
    const configuredExceptionExpiry = process.env.NOVAMIND_AGENT_SECURITY_EXCEPTION_EXPIRES_AT;
    const managedExpiryShutdownVerified = process.env.NOVAMIND_MANAGED_RUNTIME_EXPIRY_SHUTDOWN_VERIFIED === "true";
    const agentCoreEligible = agentCoreDeploymentEligible(agentImage, configuredExceptionExpiry,
      managedExpiryShutdownVerified);
    if (agentImage && !agentCoreEligible) {
      throw new Error("AgentCore deployment blocked: managed Runtime/Gateway expiry shutdown is not verified for the original exception expiry.");
    }
    if (agentCoreEligible) {
      const imageUri = agentImage;
      const modelArn = process.env.NOVAMIND_AGENT_MODEL_ARN;
      if (!imageUri || !modelArn || !imageUri.includes(".dkr.ecr.")) throw new Error("AgentCore requires explicit ECR image and model ARN");
      const source = new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com", {
        conditions: { StringEquals: { "aws:SourceAccount": cdk.Stack.of(this).account },
          ArnLike: { "aws:SourceArn": cdk.Stack.of(this).formatArn({ service: "bedrock-agentcore", resource: "*" }) } },
      });
      const runtimeRole = new iam.Role(this, "AgentRuntimeRole", { assumedBy: source });
      const actionSecret = new secretsmanager.Secret(this, "AgentActionSecret", {
        secretName: name("agent-action"), generateSecretString: { passwordLength: 64, excludePunctuation: true },
        removalPolicy: cdk.RemovalPolicy.RETAIN,
      });
      actionSecret.grantRead(runtimeRole);
      campaigns.grantReadWriteData(runtimeRole);
      jobs.grantReadData(runtimeRole);
      campaignQueue.grantSendMessages(runtimeRole);
      /* Disabled-inference pilot: no Bedrock inference authorization.
         * Replace only after separate live-inference approval and IAM review.
         */
      runtimeRole.addToPolicy(new iam.PolicyStatement({
        effect: iam.Effect.DENY,
        actions: ["bedrock:InvokeModel*"],
        resources: ["*"],
      }));
      runtimeRole.addToPolicy(new iam.PolicyStatement({ actions: ["s3:GetObject"], resources: [assets.arnForObjects("users/*/outputs/*")] }));
      runtimeRole.addToPolicy(new iam.PolicyStatement({ actions: ["ecr:GetAuthorizationToken"], resources: ["*"] }));
      const agentRepositoryArn = cdk.Stack.of(this).formatArn({ service: "ecr", resource: "repository",
        resourceName: imageUri.split("/").slice(1).join("/").split("@")[0].split(":")[0] });
      runtimeRole.addToPolicy(new iam.PolicyStatement({ actions: ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
        resources: [agentRepositoryArn] }));
      const gatewayRole = new iam.Role(this, "AgentGatewayRole", { assumedBy: source });
      const policy = new agentcore.CfnPolicyEngine(this, "AgentPolicyEngine", { name: name("agent_policy").replace(/-/g, "_") });
      gatewayRole.addToPolicy(new iam.PolicyStatement({ actions: ["bedrock-agentcore:AuthorizeAction",
        "bedrock-agentcore:PartiallyAuthorizeActions", "bedrock-agentcore:GetPolicyEngine"], resources: [policy.attrPolicyEngineArn] }));
      const gateway = new agentcore.CfnGateway(this, "AgentGateway", { name: name("agent-gateway"),
        roleArn: gatewayRole.roleArn, authorizerType: "CUSTOM_JWT", protocolType: "MCP",
        authorizerConfiguration: { customJwtAuthorizer: {
          discoveryUrl: `https://cognito-idp.${target.region}.amazonaws.com/${userPool.userPoolId}/.well-known/openid-configuration`,
          allowedClients: [client.userPoolClientId],
          customClaims: [
            {
              inboundTokenClaimName: "token_use",
              inboundTokenClaimValueType: "STRING",
              authorizingClaimMatchValue: {
                claimMatchOperator: "EQUALS",
                claimMatchValue: { matchValueString: "access" },
              },
            },
            {
              inboundTokenClaimName: "cognito:groups",
              inboundTokenClaimValueType: "STRING_ARRAY",
              authorizingClaimMatchValue: {
                claimMatchOperator: "CONTAINS",
                claimMatchValue: { matchValueString: "NovaMindAdmins" },
              },
            },
          ],
        } }, policyEngineConfiguration: { arn: policy.attrPolicyEngineArn, mode: "ENFORCE" },
      });
      const runtime = new agentcore.CfnRuntime(this, "CampaignRuntime", {
        agentRuntimeName: name("campaign-agent").replace(/-/g, "_"), agentRuntimeArtifact: { containerConfiguration: { containerUri: imageUri } },
        roleArn: runtimeRole.roleArn, protocolConfiguration: "HTTP", networkConfiguration: { networkMode: "PUBLIC" },
        requestHeaderConfiguration: { requestHeaderAllowlist: ["Authorization"] },
        authorizerConfiguration: { customJwtAuthorizer: {
          discoveryUrl: `https://cognito-idp.${target.region}.amazonaws.com/${userPool.userPoolId}/.well-known/openid-configuration`,
          allowedClients: [client.userPoolClientId],
          customClaims: [
            {
              inboundTokenClaimName: "token_use",
              inboundTokenClaimValueType: "STRING",
              authorizingClaimMatchValue: {
                claimMatchOperator: "EQUALS",
                claimMatchValue: { matchValueString: "access" },
              },
            },
            {
              inboundTokenClaimName: "cognito:groups",
              inboundTokenClaimValueType: "STRING_ARRAY",
              authorizingClaimMatchValue: {
                claimMatchOperator: "CONTAINS",
                claimMatchValue: { matchValueString: "NovaMindAdmins" },
              },
            },
          ],
        } }, environmentVariables: { CAMPAIGNS_TABLE: campaigns.tableName, JOB_TABLE_NAME: jobs.tableName,
          JOB_QUEUE_URL: queue.queueUrl, ASSET_BUCKET_NAME: assets.bucketName,
          AGENT_CAPABILITY_SECRET_ARN: actionSecret.secretArn, AGENT_GATEWAY_URL: gateway.attrGatewayUrl,
          COGNITO_ISSUER: `https://cognito-idp.${target.region}.amazonaws.com/${userPool.userPoolId}`,
          COGNITO_CLIENT_ID: client.userPoolClientId,
          BEDROCK_REASONING_MODEL_ID: modelArn.split("/").pop()!,
          BEDROCK_PRICE_VERSION: process.env.NOVAMIND_AGENT_PRICE_VERSION || "UNVERIFIED_DISABLED",
          BEDROCK_INPUT_MICROUSD_PER_MILLION: process.env.NOVAMIND_AGENT_INPUT_RATE || "0",
          BEDROCK_OUTPUT_MICROUSD_PER_MILLION: process.env.NOVAMIND_AGENT_OUTPUT_RATE || "0",
          ENABLE_LIVE_AGENT: "false", ENABLE_LIVE_INFERENCE: "false" },
      });
      new agentcore.CfnPolicy(this, "AgentStatusPolicy", { name: name("agent_status_policy").replace(/-/g, "_"),
        policyEngineId: policy.attrPolicyEngineId,
        definition: { cedar: { statement: `permit(principal, action == AgentCore::Action::"status___get_job_status", resource == AgentCore::Gateway::"${gateway.attrGatewayArn}");` } },
      });
      const targetLogs = new logs.LogGroup(this, "AgentStatusLogs", { logGroupName: `/aws/lambda/${name("agent-status")}`,
        retention: logs.RetentionDays.ONE_MONTH, removalPolicy: cdk.RemovalPolicy.RETAIN });
      const targetFn = new lambda.Function(this, "AgentStatusFunction", { functionName: name("agent-status"),
        runtime: lambda.Runtime.PYTHON_3_12, handler: "backend.agent.gateway_lambda.lambda_handler", code,
        logGroup: targetLogs, timeout: cdk.Duration.seconds(10), memorySize: 256,
        environment: { CAMPAIGNS_TABLE: campaigns.tableName, JOB_TABLE_NAME: jobs.tableName,
          AGENT_CAPABILITY_SECRET_ARN: actionSecret.secretArn, AGENT_GATEWAY_ID: gateway.attrGatewayIdentifier } });
      campaigns.grantReadData(targetFn); jobs.grantReadData(targetFn); actionSecret.grantRead(targetFn);
      targetFn.grantInvoke(gatewayRole);
      new agentcore.CfnGatewayTarget(this, "AgentStatusTarget", { gatewayIdentifier: gateway.attrGatewayIdentifier,
        name: "status", targetConfiguration: { mcp: { lambda: { lambdaArn: targetFn.functionArn,
          toolSchema: { inlinePayload: [{ name: "get_job_status", description: "Read an owned campaign job status.",
            inputSchema: { type: "object", required: ["campaign_id", "job_id", "capability"],
              properties: { campaign_id: { type: "string" }, job_id: { type: "string" },
                capability: { type: "string" } } } }] } } } } });
      const creativeTools: { name: string; properties: Record<string, { type: string }>; required: string[] }[] = [
        { name: "get_campaign_context", properties: {}, required: [] },
        { name: "get_campaign_assets", properties: {}, required: [] },
        { name: "get_execution_budget", properties: {}, required: [] },
        { name: "generate_image", properties: { prompt: { type: "string" }, width: { type: "integer" }, height: { type: "integer" } }, required: ["prompt", "width", "height"] },
        { name: "edit_reference_image", properties: { prompt: { type: "string" }, width: { type: "integer" }, height: { type: "integer" }, reference_asset_id: { type: "string" } }, required: ["prompt", "width", "height", "reference_asset_id"] },
        { name: "evaluate_visual", properties: { job_id: { type: "string" } }, required: ["job_id"] },
      ];
      const creativeLogs = new logs.LogGroup(this, "AgentCreativeLogs", { logGroupName: `/aws/lambda/${name("agent-creative")}`,
        retention: logs.RetentionDays.ONE_MONTH, removalPolicy: cdk.RemovalPolicy.RETAIN });
      const creativeFn = new lambda.Function(this, "AgentCreativeFunction", { functionName: name("agent-creative"),
        runtime: lambda.Runtime.PYTHON_3_12, handler: "backend.agent.gateway_lambda.lambda_handler", code,
        logGroup: creativeLogs, timeout: cdk.Duration.seconds(10), memorySize: 256,
        environment: { CAMPAIGNS_TABLE: campaigns.tableName, JOB_TABLE_NAME: jobs.tableName,
          JOB_QUEUE_URL: queue.queueUrl, ASSET_BUCKET_NAME: assets.bucketName,
          AGENT_CAPABILITY_SECRET_ARN: actionSecret.secretArn, AGENT_GATEWAY_ID: gateway.attrGatewayIdentifier,
          ENABLE_LIVE_INFERENCE: "false" } });
      campaigns.grantReadWriteData(creativeFn); jobs.grantReadData(creativeFn); actionSecret.grantRead(creativeFn);
      creativeFn.grantInvoke(gatewayRole);
      new agentcore.CfnGatewayTarget(this, "AgentCreativeTarget", { gatewayIdentifier: gateway.attrGatewayIdentifier,
        name: "creative", targetConfiguration: { mcp: { lambda: { lambdaArn: creativeFn.functionArn,
          toolSchema: { inlinePayload: creativeTools.map(tool => ({ name: tool.name,
            description: `Trusted campaign ${tool.name}; requires a signed admitted action.`,
            inputSchema: { type: "object", required: ["campaign_id", "capability", ...tool.required],
              properties: { campaign_id: { type: "string" }, capability: { type: "string" }, ...tool.properties } } })) } } } } });
      creativeTools.forEach((tool, index) => new agentcore.CfnPolicy(this, `AgentCreativePolicy${index}`, {
        name: name(`agent_creative_${index}`).replace(/-/g, "_"), policyEngineId: policy.attrPolicyEngineId,
        definition: { cedar: { statement: `permit(principal, action == AgentCore::Action::"creative___${tool.name}", resource == AgentCore::Gateway::"${gateway.attrGatewayArn}");` } },
      }));
      new cdk.CfnOutput(this, "AgentGatewayId", { value: gateway.attrGatewayIdentifier });
    }
    const apiAccessLogs = new logs.LogGroup(this, "ApiAccessLogs", { logGroupName: `/aws/apigateway/${name("api")}`, retention: logs.RetentionDays.ONE_MONTH, removalPolicy: cdk.RemovalPolicy.RETAIN });
    const api = new apigateway.RestApi(this, "Api", {
      restApiName: name("api"), endpointTypes: [apigateway.EndpointType.REGIONAL],
      cloudWatchRole: false,
      defaultCorsPreflightOptions: { allowOrigins: [`https://${distribution.distributionDomainName}`], allowHeaders: ["Authorization", "Content-Type", "Idempotency-Key"], allowMethods: ["OPTIONS", "POST", "GET", "DELETE"] },
      deployOptions: { stageName: "dev", metricsEnabled: true, dataTraceEnabled: false, loggingLevel: apigateway.MethodLoggingLevel.ERROR, throttlingBurstLimit: 20, throttlingRateLimit: 10, accessLogDestination: new apigateway.LogGroupLogDestination(apiAccessLogs), accessLogFormat: apigateway.AccessLogFormat.jsonWithStandardFields() },
    });
    const authorizer = new apigateway.CognitoUserPoolsAuthorizer(this, "Authorizer", { cognitoUserPools: [userPool] });
    const auth = { authorizer, authorizationType: apigateway.AuthorizationType.COGNITO };
    const v1 = api.root.addResource("v1"); const jobsRoute = v1.addResource("jobs");
    const campaignCollection = v1.addResource("campaigns");
    campaignCollection.addMethod("GET", new apigateway.LambdaIntegration(apiFn), auth);
    campaignCollection.addMethod("POST", new apigateway.LambdaIntegration(apiFn), auth);
    const campaignsRoute = campaignCollection.addResource("{campaign_id}");
    campaignsRoute.addMethod("GET", new apigateway.LambdaIntegration(apiFn), auth);
    for (const operation of ["answer", "cancel", "observe"]) {
      campaignsRoute.addResource(operation).addMethod("POST", new apigateway.LambdaIntegration(apiFn), auth);
    }
    campaignsRoute.addResource("approve").addMethod("POST", new apigateway.LambdaIntegration(apiFn), auth);
    campaignsRoute.addResource("reject").addMethod("POST", new apigateway.LambdaIntegration(apiFn), auth);
    jobsRoute.addMethod("POST", new apigateway.LambdaIntegration(apiFn), auth); jobsRoute.addMethod("GET", new apigateway.LambdaIntegration(apiFn), auth);
    const jobRoute = jobsRoute.addResource("{job_id}"); jobRoute.addMethod("GET", new apigateway.LambdaIntegration(apiFn), auth); jobRoute.addMethod("DELETE", new apigateway.LambdaIntegration(apiFn), auth);
    jobRoute.addResource("download").addMethod("GET", new apigateway.LambdaIntegration(apiFn), auth);
    v1.addResource("uploads").addMethod("POST", new apigateway.LambdaIntegration(apiFn), auth);
    v1.addResource("usage").addMethod("GET", new apigateway.LambdaIntegration(apiFn), auth);
    const admin = v1.addResource("admin"); admin.addResource("overview").addMethod("GET", new apigateway.LambdaIntegration(apiFn), auth);
    admin.addResource("jobs").addResource("{job_id}").addResource("replay").addMethod("POST", new apigateway.LambdaIntegration(apiFn), auth);

    const alarm = (id: string, metric: cloudwatch.IMetric, threshold: number) => new cloudwatch.Alarm(this, id, { metric, threshold, evaluationPeriods: 1, datapointsToAlarm: 1, treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING });
    alarm("ApiErrorsAlarm", apiFn.metricErrors({ period: cdk.Duration.minutes(5), statistic: "sum" }), 5);
    alarm("WorkerErrorsAlarm", workerFn.metricErrors({ period: cdk.Duration.minutes(5), statistic: "sum" }), 3);
    alarm("DlqMessagesAlarm", dlq.metricApproximateNumberOfMessagesVisible({ period: cdk.Duration.minutes(5), statistic: "maximum" }), 0);
    new budgets.CfnBudget(this, "MonthlyCostBudget", {
      budget: { budgetName: name("monthly-cost-budget"), budgetLimit: { amount: target.monthlyBudgetUsd, unit: "USD" }, timeUnit: "MONTHLY", budgetType: "COST" },
      notificationsWithSubscribers: target.budgetAlertEmail ? [{ notification: { comparisonOperator: "GREATER_THAN", notificationType: "FORECASTED", threshold: 80, thresholdType: "PERCENTAGE" }, subscribers: [{ address: target.budgetAlertEmail, subscriptionType: "EMAIL" }] }] : [],
    });

    new cdk.CfnOutput(this, "CloudFrontDomain", { value: distribution.distributionDomainName });
    new cdk.CfnOutput(this, "DistributionId", { value: distribution.distributionId });
    new cdk.CfnOutput(this, "ApiUrl", { value: api.url });
    new cdk.CfnOutput(this, "UserPoolId", { value: userPool.userPoolId });
    new cdk.CfnOutput(this, "UserPoolClientId", { value: client.userPoolClientId });
    new cdk.CfnOutput(this, "AssetBucketName", { value: assets.bucketName });
    new cdk.CfnOutput(this, "CloudflareSecretArn", { value: providerSecret.secretArn });
    new cdk.CfnOutput(this, "WebBucketName", { value: web.bucketName });
    new cdk.CfnOutput(this, "JobsTableName", { value: jobs.tableName });
    new cdk.CfnOutput(this, "CampaignsTableName", { value: campaigns.tableName });
    new cdk.CfnOutput(this, "CampaignQueueName", { value: campaignQueue.queueName });
    new cdk.CfnOutput(this, "JobsQueueName", { value: queue.queueName });
    new cdk.CfnOutput(this, "DeadLetterQueueName", { value: dlq.queueName });
  }
}



