import json
import os
import tempfile
import unittest
from unittest.mock import Mock

from backend.agent.evaluation import (REQUIRED_AUTH, execute_live, live_configuration,
                                      live_enabled, offline_result)


class EvaluationHarnessTests(unittest.TestCase):
    def manifest(self, path):
        with open(path, "w", encoding="utf-8") as file:
            json.dump([{"id": "holdout-1", "objective": "Create product lifestyle visuals", "approval": "human-ticket-1"}], file)

    def test_defaults_off_and_live_requires_explicit_authorization(self):
        self.assertFalse(live_enabled({}))
        with self.assertRaises(PermissionError): live_configuration({}, REQUIRED_AUTH)
        self.assertIsNone(offline_result()["model_quality_metrics"])

    def test_live_configuration_fails_closed_on_missing_or_bad_caps(self):
        env = {"NOVAMIND_AGENT_LIVE_EVAL": "true"}
        with self.assertRaises(PermissionError): live_configuration(env, None)
        with self.assertRaises(ValueError): live_configuration(env, REQUIRED_AUTH)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False) as f:
            path = f.name
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        self.manifest(path)
        env.update({"NOVAMIND_EVAL_ADAPTER": "tests.adapter:factory", "NOVAMIND_EVAL_OBJECTIVES": path,
            "NOVAMIND_EVAL_OUTPUT": "result.json", "NOVAMIND_EVAL_MAX_CAMPAIGNS": "1",
            "NOVAMIND_EVAL_MAX_MODEL_CALLS": "4", "NOVAMIND_EVAL_MAX_TOOLS": "8",
            "NOVAMIND_EVAL_BUDGET_MICROUSD": "100000", "NOVAMIND_EVAL_INPUT_RATE_MICROUSD_PER_MILLION": "1",
            "NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION": "1"})
        self.assertEqual(len(live_configuration(env, REQUIRED_AUTH)["objectives"]), 1)
        env["NOVAMIND_EVAL_BUDGET_MICROUSD"] = "0"
        with self.assertRaises(ValueError): live_configuration(env, REQUIRED_AUTH)

    def test_runner_records_agent_baseline_usage_and_comparison(self):
        objective = {"id": "one", "objective": "new objective", "approval": "review-id"}
        cfg = {"objectives": [objective], "NOVAMIND_EVAL_MAX_MODEL_CALLS": 4,
               "NOVAMIND_EVAL_MAX_TOOLS": 8, "NOVAMIND_EVAL_BUDGET_MICROUSD": 1000,
               "NOVAMIND_EVAL_INPUT_RATE_MICROUSD_PER_MILLION": 100,
               "NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION": 200}
        class Session:
            approved = True
            def __init__(self, mode): self.mode = mode
            def run(self): return {"completed": True, "status": "REVIEW", "tool_calls": [self.mode],
                "token_usage": {"input_tokens": 10, "output_tokens": 2}, "budget_compliant": True,
                "human_review": "review://one"}
            def stop(self): pass
        class Adapter:
            per_campaign_budget = 1000
            def __init__(self): self.modes = []
            def start(self, obj, **kwargs):
                self.modes.append(kwargs)
                return Session("agent" if len(self.modes) == 1 else "baseline")
            def estimate_cost(self, usage, cfg): return 3
            def compare(self, agent, baseline): return {"paired_campaigns": len(agent), "completion_delta": 0}
        adapter = Adapter()
        results = execute_live(cfg, lambda _: adapter)
        self.assertEqual([x["mode"] for x in results["campaigns"] + results["baseline"]], ["agent", "fixed_baseline"])
        self.assertEqual(results["total_estimated_cost_micro_usd"], 6)
        self.assertEqual(results["metrics"]["paired_campaigns"], 1)
        self.assertTrue(all(call["require_human_approval"] for call in adapter.modes))

    def test_budget_exhaustion_and_cancel_stop_run(self):
        cfg = {"objectives": [{"id": "one", "objective": "x", "approval": "human"}],
               "NOVAMIND_EVAL_MAX_MODEL_CALLS": 2, "NOVAMIND_EVAL_MAX_TOOLS": 3,
               "NOVAMIND_EVAL_BUDGET_MICROUSD": 2, "NOVAMIND_EVAL_INPUT_RATE_MICROUSD_PER_MILLION": 1,
               "NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION": 1}
        class Session:
            approved = True
            def run(self): return {"completed": True, "token_usage": {"in": 1}}
            def stop(self): self.stopped = True
        class Adapter:
            per_campaign_budget = 2
            def start(self, *_a, **_kw): return Session()
            def estimate_cost(self, *_a): return 3
        with self.assertRaises(PermissionError): execute_live(cfg, lambda _: Adapter())
        with self.assertRaises(PermissionError): execute_live(cfg, lambda _: Adapter(), lambda: True)


if __name__ == "__main__": unittest.main()
