"""AgentCore Runtime composition root. Live model work defaults off."""
import json
import os
from urllib.request import urlopen

from backend.agent.core import CampaignAgent, Limits
from backend.agent.capability import ActionCapability
from backend.agent.dynamodb_store import DynamoCampaignStore
from backend.agent.gateway_tools import StrandsGatewayClient
from backend.agent.identity import CognitoVerifier
from backend.agent.integration import RuntimeBoundary
from backend.agent.pricing import BedrockPricing
from backend.agent.reasoning import BedrockReasoningConfig, StrandsReasoner, configured_bedrock_model
from backend.agent.runtime_http import serve
from backend.runtime import build_runtime
from backend.config import Settings


def configuration(env):
    required = ("CAMPAIGNS_TABLE", "JOB_TABLE_NAME", "JOB_QUEUE_URL", "ASSET_BUCKET_NAME",
                "COGNITO_ISSUER", "COGNITO_CLIENT_ID", "AGENT_GATEWAY_URL", "AGENT_CAPABILITY_SECRET_ARN",
                "BEDROCK_REASONING_MODEL_ID",
                "BEDROCK_PRICE_VERSION", "BEDROCK_INPUT_MICROUSD_PER_MILLION",
                "BEDROCK_OUTPUT_MICROUSD_PER_MILLION")
    if any(not env.get(key) for key in required): raise ValueError("Incomplete agent configuration")
    if env["BEDROCK_PRICE_VERSION"] == "UNVERIFIED_DISABLED":
        raise ValueError("Unverified Bedrock pricing")
    rates = BedrockPricing(env["BEDROCK_REASONING_MODEL_ID"], env["BEDROCK_PRICE_VERSION"],
        int(env["BEDROCK_INPUT_MICROUSD_PER_MILLION"]), int(env["BEDROCK_OUTPUT_MICROUSD_PER_MILLION"]),
        int(env.get("MAX_REASONING_INPUT_TOKENS", "8000")), int(env.get("MAX_REASONING_OUTPUT_TOKENS", "2048")),
        int(env.get("MAX_VISION_IMAGE_TOKENS", "2048")))
    limits = Limits.from_pricing(rates)
    if limits.model_reservation <= 0 or limits.vision_reservation <= 0:
        raise ValueError("Invalid price reservation")
    return rates, limits


def build_boundary(env=None, *, ddb=None, generation=None, jwks=None, model=None, signing_secret=None):
    env = os.environ if env is None else env
    rates, limits = configuration(env)
    if env.get("ENABLE_LIVE_AGENT") != "true" or env.get("ENABLE_LIVE_INFERENCE") != "true":
        # No implicit mock production path. Tests inject a model and set a test-only
        # flag; managed configuration never sets it.
        if env.get("AGENT_OFFLINE_TEST") != "true" or model is None:
            raise PermissionError("LIVE_AGENT_DISABLED")
    if ddb is None:
        import boto3
        ddb = boto3.client("dynamodb")
    if generation is None:
        generation = build_runtime(Settings(storage_mode="durable", provider="cloudflare",
            job_table_name=env["JOB_TABLE_NAME"], job_queue_url=env["JOB_QUEUE_URL"],
            asset_bucket_name=env["ASSET_BUCKET_NAME"])).service
    if jwks is None:
        with urlopen(env["COGNITO_ISSUER"].rstrip("/") + "/.well-known/jwks.json", timeout=5) as response:
            jwks = json.load(response)
    verifier = CognitoVerifier(env["COGNITO_ISSUER"], env["COGNITO_CLIENT_ID"], jwks)
    if signing_secret is None:
        import boto3
        signing_secret = boto3.client("secretsmanager").get_secret_value(
            SecretId=env["AGENT_CAPABILITY_SECRET_ARN"])["SecretString"].encode()
    signer = ActionCapability(signing_secret)
    if model is None:
        import boto3
        model = configured_bedrock_model(BedrockReasoningConfig(rates.model_id,
            max_tokens=rates.max_output_tokens), boto3.session.Session())
    reasoner = StrandsReasoner(BedrockReasoningConfig(rates.model_id,
        max_tokens=rates.max_output_tokens), model=model)
    store = DynamoCampaignStore(env["CAMPAIGNS_TABLE"], ddb)
    agent = CampaignAgent(store, reasoner, generation, limits)
    def for_bearer(bearer):
        gateway = StrandsGatewayClient(env["AGENT_GATEWAY_URL"], bearer, signer)
        return CampaignAgent(store, reasoner, generation, limits, tool_executor=gateway)
    return RuntimeBoundary(agent, verifier, for_bearer)


def main():
    port = int(os.getenv("AGENT_PORT", "8080"))
    if not 1 <= port <= 65535: raise ValueError("Invalid port")
    if os.getenv("ENABLE_LIVE_AGENT") != "true" or os.getenv("ENABLE_LIVE_INFERENCE") != "true":
        class Disabled:
            def invoke(self, *_): raise PermissionError("LIVE_AGENT_DISABLED")
        serve(Disabled(), port=port)
    else:
        serve(build_boundary(), port=port)


if __name__ == "__main__": main()
