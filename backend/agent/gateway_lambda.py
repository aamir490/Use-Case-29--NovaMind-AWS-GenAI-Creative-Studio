"""AgentCore Gateway Lambda target: read-only campaign job status."""
import os

from backend.agent.capability import ActionCapability
from backend.agent.dynamodb_store import DynamoCampaignStore
from backend.agent.gateway_tools import TrustedStatusTarget
from backend.agent.gateway_tools import TrustedCreativeTarget, CREATIVE_TOOLS
from backend.repositories.dynamodb import DynamoDbJobStore


def build_target():
    import boto3
    campaign_table = os.environ["CAMPAIGNS_TABLE"]
    jobs_table = os.environ["JOB_TABLE_NAME"]
    secret_arn = os.environ["AGENT_CAPABILITY_SECRET_ARN"]
    ddb = boto3.client("dynamodb")
    secret = boto3.client("secretsmanager").get_secret_value(SecretId=secret_arn)["SecretString"]
    class JobReadService:
        def __init__(self, store): self.store = store
        def get(self, subject, job_id): return self.store.get_owned(subject, job_id)
    return TrustedStatusTarget(DynamoCampaignStore(campaign_table, ddb),
                               JobReadService(DynamoDbJobStore(jobs_table, client=ddb)),
                               ActionCapability(secret.encode()))


def build_creative_target():
    import boto3
    from backend.agent.core import CampaignAgent, Limits
    from backend.config import Settings
    from backend.runtime import build_runtime
    ddb = boto3.client("dynamodb")
    secret = boto3.client("secretsmanager").get_secret_value(
        SecretId=os.environ["AGENT_CAPABILITY_SECRET_ARN"])["SecretString"]
    generation = build_runtime(Settings(storage_mode="durable", provider="cloudflare",
        job_table_name=os.environ["JOB_TABLE_NAME"], job_queue_url=os.environ["JOB_QUEUE_URL"],
        asset_bucket_name=os.environ["ASSET_BUCKET_NAME"])).service
    agent = CampaignAgent(DynamoCampaignStore(os.environ["CAMPAIGNS_TABLE"], ddb),
                          None, generation, Limits())
    return TrustedCreativeTarget(agent, ActionCapability(secret.encode()), allow_mock_inference=False)


def lambda_handler(event, context):
    try:
        metadata = context.client_context.custom
        expected = os.environ["AGENT_GATEWAY_ID"]
        if metadata.get("bedrockAgentCoreGatewayId") != expected:
            raise PermissionError("WRONG_GATEWAY")
        name = metadata["bedrockAgentCoreToolName"]
        if name == "status___get_job_status":
            return build_target().invoke(event, "get_job_status")
        if name.startswith("creative___") and name.removeprefix("creative___") in CREATIVE_TOOLS:
            return build_creative_target().invoke(event, name.removeprefix("creative___"))
        raise PermissionError("UNSUPPORTED_TOOL")
    except Exception:
        # Gateway receives a bounded safe response; no exception/secret text.
        return {"error": "TOOL_DENIED"}
