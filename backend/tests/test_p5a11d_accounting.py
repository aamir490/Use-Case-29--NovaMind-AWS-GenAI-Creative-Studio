import unittest
from unittest.mock import Mock

from backend.agent.evaluation_adapter import CampaignEvaluationAdapter
from backend.agent.pricing import BedrockPricing
from backend.agent.reasoning import _normalize_usage, _usage_from_event


class UsageAccountingTests(unittest.TestCase):
    def test_normalizes_real_bedrock_usage_and_rejects_missing(self):
        self.assertEqual(_normalize_usage({"inputTokens": 123, "outputTokens": 45}),
                         {"input_tokens": 123, "output_tokens": 45})
        self.assertEqual(_usage_from_event({"event": {"metadata": {"usage": {
            "inputTokens": 12, "outputTokens": 3}}}}), {"input_tokens": 12, "output_tokens": 3})
        self.assertIsNone(_normalize_usage({"inputTokens": 3}))
        self.assertIsNone(_normalize_usage({"inputTokens": True, "outputTokens": 1}))

    def test_cost_requires_reviewed_price_and_observed_usage(self):
        pricing = BedrockPricing("model", "reviewed-2026-12", 2000000, 8000000, 10, 10, 10)
        adapter = CampaignEvaluationAdapter(Mock(), Mock(return_value=True), pricing, Mock(), 1000)
        cfg = {"NOVAMIND_EVAL_INPUT_RATE_MICROUSD_PER_MILLION": 2000000,
               "NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION": 8000000}
        self.assertEqual(adapter.estimate_cost({"input_tokens": 100, "output_tokens": 50}, cfg), 600)
        with self.assertRaises(PermissionError): adapter.estimate_cost(None, cfg)
        with self.assertRaises(PermissionError): adapter.estimate_cost({"input_tokens": 0, "output_tokens": 0},
            {**cfg, "NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION": 0})


if __name__ == "__main__": unittest.main()
