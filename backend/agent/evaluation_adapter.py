"""Concrete campaign adapter used by evaluation harness and offline integration tests."""
import time

from backend.agent.core import CampaignAgent, Limits
from backend.agent.reasoning import StrandsReasoner
from backend.agent.fixed_baseline import FixedCreativePolicy, evaluation_objective
from backend.agent.approvals import CampaignApprovalService


class CampaignEvaluationAdapter:
    """Wrap existing campaign services; factories inject trusted identity and MCP boundary."""
    def __init__(self, agent_factory, approval_verifier, pricing, fixed_policy, per_campaign_budget):
        self.agent_factory, self.approval_verifier = agent_factory, approval_verifier
        self.pricing, self.fixed_policy = pricing, fixed_policy
        self.per_campaign_budget = per_campaign_budget

    def start(self, objective, *, mode, max_model_calls, max_tool_calls, budget_micro_usd,
              require_human_approval):
        if mode not in {"agent", "fixed_baseline"} or not require_human_approval:
            raise PermissionError("INVALID_EVALUATION_MODE")
        agent, principal = self.agent_factory(objective, mode)
        if not isinstance(agent, CampaignAgent): raise TypeError("CampaignAgent required")
        if mode == "agent" and not isinstance(agent.reasoner, StrandsReasoner):
            raise TypeError("Live arm requires actual StrandsReasoner")
        if max_model_calls != agent.limits.model_calls or max_tool_calls != agent.limits.tool_calls or \
           budget_micro_usd != agent.limits.budget:
            raise PermissionError("EVALUATION_LIMITS_MUST_MATCH_AGENT")
        if not self.approval_verifier(objective["approval"], objective, mode):
            raise PermissionError("HUMAN_APPROVAL_REQUIRED")
        # Never mint a grant here. Both arms must already exist and have been approved
        # by the authenticated human approval endpoint.
        campaigns = objective.get("campaigns", {})
        if set(campaigns) != {"agent", "fixed_baseline"} or campaigns["agent"] == campaigns["fixed_baseline"]:
            raise PermissionError("SEPARATE_APPROVED_CAMPAIGNS_REQUIRED")
        campaign_id = campaigns[mode]
        state = agent.store.read(principal, campaign_id)
        approval = state.get("approval", {})
        if (state["owner"] != principal.subject or state["objective"] != evaluation_objective(objective) or
            state["status"] != "READY" or state["held"] != 0 or state["actions"] or
            approval.get("status") != "APPROVED" or approval.get("user") != principal.subject or
            approval.get("campaign_id") != campaign_id or approval.get("plan_version") != state.get("plan_version", 0) or
            approval.get("plan_hash") != CampaignApprovalService.plan_hash(state) or
            approval.get("max_budget") != budget_micro_usd or time.time() >= approval.get("expires_at", 0)):
            raise PermissionError("VALID_HUMAN_APPROVAL_REQUIRED")
        fixed = FixedCreativePolicy(objective["assets"])
        return CampaignEvaluationSession(agent, principal, campaign_id, mode, fixed,
                                         self.pricing, max_model_calls, max_tool_calls, budget_micro_usd)

    def estimate_cost(self, usage, cfg):
        if not isinstance(usage, dict) or type(usage.get("input_tokens")) is not int or \
           type(usage.get("output_tokens")) is not int:
            raise PermissionError("MODEL_USAGE_UNKNOWN_COST_NOT_SETTLEABLE")
        if not self.pricing or not getattr(self.pricing, "version", None):
            raise PermissionError("REVIEWED_PRICING_REQUIRED")
        input_rate = cfg.get("NOVAMIND_EVAL_INPUT_RATE_MICROUSD_PER_MILLION")
        output_rate = cfg.get("NOVAMIND_EVAL_OUTPUT_RATE_MICROUSD_PER_MILLION")
        if type(input_rate) is not int or type(output_rate) is not int or input_rate <= 0 or output_rate <= 0:
            raise PermissionError("REVIEWED_PRICING_REQUIRED")
        return (usage["input_tokens"] * input_rate + usage["output_tokens"] * output_rate + 999999) // 1000000

    @staticmethod
    def compare(agent, baseline):
        pairs = min(len(agent), len(baseline))
        return {"paired_campaigns": pairs,
                "agent_completion_rate": sum(bool(x["completed"]) for x in agent) / len(agent) if agent else None,
                "baseline_completion_rate": sum(bool(x["completed"]) for x in baseline) / len(baseline) if baseline else None,
                "agent_mean_tool_calls": sum(x["tool_call_count"] for x in agent) / len(agent) if agent else None,
                "baseline_mean_tool_calls": sum(x["tool_call_count"] for x in baseline) / len(baseline) if baseline else None}


class CampaignEvaluationSession:
    def __init__(self, agent, principal, campaign_id, mode, fixed_policy, pricing,
                 max_model_calls, max_tool_calls, budget):
        self.agent, self.principal, self.campaign_id, self.mode = agent, principal, campaign_id, mode
        self.fixed_policy, self.pricing = fixed_policy, pricing
        self.max_model_calls, self.max_tool_calls, self.budget = max_model_calls, max_tool_calls, budget
        self.approved = True

    def run(self):
        if self.mode == "fixed_baseline": self.agent.reasoner = self.fixed_policy
        started, before = time.monotonic(), self.agent.store.read(self.principal, self.campaign_id)
        state = self.agent.run(self.principal, self.campaign_id)
        calls = [dict(action_id=aid, tool=row["tool"], status=row["status"],
                       result=row.get("result")) for aid, row in state["actions"].items()]
        reasoner = self.agent.reasoner
        usage = getattr(reasoner, "last_usage", None)
        vision_usage = getattr(self.agent.vision, "last_usage", None)
        if usage is None and vision_usage is None: total_usage = None
        elif usage is None or vision_usage is None: total_usage = None
        else: total_usage = {key: usage[key] + vision_usage[key] for key in ("input_tokens", "output_tokens")}
        return {"completed": state["status"] == "REVIEW", "status": state["status"],
                "tool_calls": calls, "latency_seconds": time.monotonic() - started,
                "token_usage": total_usage, "budget_compliant": state["held"] <= self.budget and
                state["model_calls"] <= self.max_model_calls and state["tool_calls"] <= self.max_tool_calls,
                "authorization_violations": 0, "review_artifact": None,
                "decision_count": state["model_calls"], "initial_version": before["version"]}

    def stop(self):
        self.agent.cancel(self.principal, self.campaign_id)
