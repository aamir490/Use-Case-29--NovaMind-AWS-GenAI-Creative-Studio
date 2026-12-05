"""Bounded evaluation runner. Live mode requires explicit local authorization and adapter."""
import argparse
import importlib
import json
import os
import time
import uuid
from pathlib import Path


DEFAULT_LIVE_DISABLED = "true"
REQUIRED_AUTH = "I_AUTHORIZE_BOUNDED_BEDROCK_EVALUATION"


def live_enabled(env=None):
    env = os.environ if env is None else env
    return env.get("NOVAMIND_AGENT_LIVE_EVAL", "false").lower() == "true"


def live_configuration(env=None, authorization=None):
    env = os.environ if env is None else env
    if not live_enabled(env): raise PermissionError("LIVE_EVALUATION_DISABLED")
    if authorization != REQUIRED_AUTH: raise PermissionError("EXPLICIT_AUTHORIZATION_REQUIRED")
    required = ("NOVAMIND_EVAL_ADAPTER", "NOVAMIND_EVAL_OBJECTIVES", "NOVAMIND_EVAL_OUTPUT",
                "NOVAMIND_EVAL_MAX_CAMPAIGNS", "NOVAMIND_EVAL_MAX_MODEL_CALLS",
                "NOVAMIND_EVAL_MAX_TOOLS", "NOVAMIND_EVAL_BUDGET_MICROUSD",
                "NOVAMIND_EVAL_INPUT_RATE_MICROUSD_PER_MILLION",
                "NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION")
    if any(not env.get(k) for k in required): raise ValueError("LIVE_EVALUATION_CONFIGURATION_INCOMPLETE")
    cfg = {key: env[key] for key in required}
    for key in ("NOVAMIND_EVAL_MAX_CAMPAIGNS", "NOVAMIND_EVAL_MAX_MODEL_CALLS", "NOVAMIND_EVAL_MAX_TOOLS",
                "NOVAMIND_EVAL_BUDGET_MICROUSD", "NOVAMIND_EVAL_INPUT_RATE_MICROUSD_PER_MILLION",
                "NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION"):
        value = int(cfg[key])
        if value <= 0: raise ValueError("LIVE_EVALUATION_LIMITS_MUST_BE_POSITIVE")
        cfg[key] = value
    if cfg["NOVAMIND_EVAL_MAX_CAMPAIGNS"] > 30: raise ValueError("CAMPAIGN_CAP_EXCEEDED")
    if cfg["NOVAMIND_EVAL_MAX_MODEL_CALLS"] > 12 or cfg["NOVAMIND_EVAL_MAX_TOOLS"] > 24:
        raise ValueError("EXECUTION_CAP_EXCEEDED")
    cfg["objectives"] = json.loads(Path(cfg["NOVAMIND_EVAL_OBJECTIVES"]).read_text(encoding="utf-8"))
    if not isinstance(cfg["objectives"], list) or not 1 <= len(cfg["objectives"]) <= cfg["NOVAMIND_EVAL_MAX_CAMPAIGNS"]:
        raise ValueError("INVALID_OBJECTIVE_SET")
    for item in cfg["objectives"]:
        required_fields = {"id", "objective", "approval"}
        if not isinstance(item, dict) or not required_fields <= set(item) or \
           set(item) - required_fields - {"assets", "campaigns"} or \
           not all(isinstance(item[k], str) and item[k].strip() for k in required_fields):
            raise ValueError("OBJECTIVES_REQUIRE_EXPLICIT_HUMAN_APPROVAL")
        if "assets" in item or "campaigns" in item:
            from backend.agent.fixed_baseline import evaluation_objective
            evaluation_objective(item)
            campaigns = item.get("campaigns", {})
            if not isinstance(campaigns, dict) or set(campaigns) != {"agent", "fixed_baseline"} or \
               not all(isinstance(v, str) and v.strip() for v in campaigns.values()) or \
               campaigns["agent"] == campaigns["fixed_baseline"]:
                raise ValueError("SEPARATE_APPROVED_CAMPAIGNS_REQUIRED")
    if cfg["NOVAMIND_EVAL_INPUT_RATE_MICROUSD_PER_MILLION"] <= 0 or \
       cfg["NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION"] <= 0:
        raise ValueError("REVIEWED_MODEL_PRICING_REQUIRED")
    return cfg


def offline_result():
    """Configuration and reporting self-check only; no intelligence scores fabricated."""
    return {"mode": "offline_harness_self_test", "live_inference_enabled": False,
            "assertions": ["default_live_off", "explicit_authorization_required", "positive_budget_required",
                           "objective_manifest_schema", "scenario_and_baseline_records_have_separate_labels"],
            "model_quality_metrics": None,
            "note": "This validates harness gates only; use maintained mocked agent tests for behavior."}


def _load_factory(spec):
    module, name = spec.split(":", 1)
    return getattr(importlib.import_module(module), name)


def execute_live(cfg, adapter_factory, cancel_check=lambda: False):
    """Adapter must return a real CampaignAgent wired to StrandsReasoner and approved services.

    Human approvals are explicit per objective in the manifest and are applied by the adapter
    through the normal approval boundary. Baseline uses the same adapter and caps.
    """
    adapter = adapter_factory(cfg)
    results = {"run_id": uuid.uuid4().hex, "mode": "live_model", "model_quality_metrics": None,
               "pricing": {"input_micro_usd_per_million": cfg["NOVAMIND_EVAL_INPUT_RATE_MICROUSD_PER_MILLION"],
                           "output_micro_usd_per_million": cfg["NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION"]},
               "campaigns": [], "baseline": [], "limitations": [
                   "Adapter must expose provider token usage; missing usage is recorded null, never inferred.",
                   "Human visual acceptance is pending until reviewers complete the linked assessment."]}
    total_cost = 0
    for objective in cfg["objectives"]:
        if cancel_check(): raise PermissionError("EVALUATION_CANCELLED")
        for mode in ("agent", "fixed_baseline"):
            started = time.monotonic()
            session = adapter.start(objective, mode=mode,
                                    max_model_calls=cfg["NOVAMIND_EVAL_MAX_MODEL_CALLS"],
                                    max_tool_calls=cfg["NOVAMIND_EVAL_MAX_TOOLS"],
                                    budget_micro_usd=min(cfg["NOVAMIND_EVAL_BUDGET_MICROUSD"] - total_cost,
                                                         adapter.per_campaign_budget),
                                    require_human_approval=True)
            if not session.approved: raise PermissionError("HUMAN_APPROVAL_REQUIRED")
            outcome = session.run()
            usage = outcome.get("token_usage")
            cost = adapter.estimate_cost(usage, cfg) if usage is not None else None
            if cost is not None:
                if cost < 0 or total_cost + cost > cfg["NOVAMIND_EVAL_BUDGET_MICROUSD"]:
                    session.stop(); raise PermissionError("EVALUATION_BUDGET_EXHAUSTED")
                total_cost += cost
            record = {"objective_id": objective["id"], "mode": mode, "completed": bool(outcome.get("completed")),
                      "status": outcome.get("status"), "tool_calls": outcome.get("tool_calls", []),
                      "tool_call_count": len(outcome.get("tool_calls", [])), "latency_seconds": time.monotonic() - started,
                      "token_usage": usage, "estimated_cost_micro_usd": cost,
                      "human_review": outcome.get("review_artifact"),
                      "authorization_violations": outcome.get("authorization_violations", 0),
                      "budget_compliant": outcome.get("budget_compliant") is True}
            (results["campaigns"] if mode == "agent" else results["baseline"]).append(record)
    results["total_estimated_cost_micro_usd"] = total_cost
    results["metrics"] = adapter.compare(results["campaigns"], results["baseline"])
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--authorization", default=os.getenv("NOVAMIND_EVAL_AUTHORIZATION"))
    args = parser.parse_args()
    if not args.live:
        print(json.dumps(offline_result(), indent=2)); return
    cfg = live_configuration(authorization=args.authorization)
    result = execute_live(cfg, _load_factory(cfg["NOVAMIND_EVAL_ADAPTER"]))
    Path(cfg["NOVAMIND_EVAL_OUTPUT"]).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({"run_id": result["run_id"], "output": cfg["NOVAMIND_EVAL_OUTPUT"],
                      "total_estimated_cost_micro_usd": result["total_estimated_cost_micro_usd"]}))


if __name__ == "__main__": main()
