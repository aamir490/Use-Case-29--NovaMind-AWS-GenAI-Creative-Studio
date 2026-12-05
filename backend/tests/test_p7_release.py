import json
from unittest.mock import patch

from backend import lambda_api


def test_suspended_campaign_routes_fail_closed_before_loading_agent_code():
    def event(path, method="GET", campaign_id=None):
        return {"httpMethod": method, "path": path,
                "pathParameters": {"campaign_id": campaign_id} if campaign_id else {},
                "requestContext": {"authorizer": {"claims": {"sub": "release-admin", "cognito:groups": ["NovaMindAdmins"]}}}}

    with patch.dict("os.environ", {"ENABLE_CAMPAIGN_CONTROL": "false"}), patch.object(
            lambda_api, "_campaign_approval_service", side_effect=AssertionError("agent service loaded")):
        for path, method, campaign_id in (
                ("/v1/campaigns", "GET", None),
                ("/v1/campaigns", "POST", None),
                ("/v1/campaigns/cmp_123", "GET", "cmp_123"),
                ("/v1/campaigns/cmp_123/approve", "POST", "cmp_123")):
            response = lambda_api._handle_event(event(path, method, campaign_id), None)
            assert response["statusCode"] == 403
            assert json.loads(response["body"])["error"]["code"] == "CAMPAIGN_PILOT_DISABLED"
