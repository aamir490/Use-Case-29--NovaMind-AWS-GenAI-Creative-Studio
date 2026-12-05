"""One model-selected action per durable episode; no predetermined creative sequence."""
import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from backend.agent.contracts import TOOLS, validate_decision
from backend.domain.models import GenerationRequest


@dataclass(frozen=True)
class Limits:
    budget: int = 1000000
    user_daily_budget: int = 5000000
    global_daily_budget: int = 10000000
    model_reservation: int = 100000
    vision_reservation: int = 100000
    image_reservation: int = 100000
    model_calls: int = 12
    tool_calls: int = 24
    refinements: int = 3
    images: int = 6
    max_execution_seconds: int = 900

    @classmethod
    def from_pricing(cls, pricing, **overrides):
        return cls(model_reservation=pricing.reserve(), vision_reservation=pricing.reserve(vision=True), **overrides)

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in self.__dict__.values()):
            raise ValueError("Positive server-configured limits required")


class CampaignAgent:
    def __init__(self, store, reasoner, generation, limits=Limits(), references=None, vision=None, image_reader=None,
                 tool_executor=None, vision_pricing=None):
        self.store, self.reasoner, self.generation = store, reasoner, generation
        self.limits, self.references = limits, references
        self.vision, self.image_reader = vision, image_reader
        self.tool_executor = tool_executor
        self.vision_pricing = vision_pricing

    def create(self, principal, objective, *, managed_id=None):
        if not isinstance(objective, str) or not 1 <= len(objective.strip()) <= 2000:
            raise ValueError("Invalid objective")
        state = dict(id=managed_id or ("cmp_" + uuid.uuid4().hex), owner=principal.subject, objective=objective,
                     version=0, plan_version=0, epoch=0, status="READY", expires=time.time() + min(86400, self.limits.max_execution_seconds),
                     grant=[], grant_expires=0, references=[], held=0, model_calls=0, tool_calls=0, refinements=0,
                     images=0, plan=None, observations=[], actions={}, evaluations={}, selected=None,
                     proposal=None, pending=None)
        if managed_id is not None:
            state["api_managed"] = True
            state["approval_keys"] = []
        self.store.create(state)
        return state["id"]

    def approve(self, principal, campaign_id, tools, references=(), ttl_seconds=900):
        allowed = {"reason", "generate_image", "edit_reference_image", "evaluate_visual"}
        if not set(tools) <= allowed or type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 86400:
            raise ValueError("Unsupported grant")
        def apply(s, db):
            self._active(s)
            if s.get("api_managed"): raise PermissionError("AUTHENTICATED_APPROVAL_REQUIRED")
            s["grant"] = sorted(set(tools))
            s["grant_expires"] = min(s["expires"], time.time() + ttl_seconds)
            s["references"] = list(references)
            self.store.audit(db, s, "human_approval", tools=s["grant"])
        self.store.mutate(principal, campaign_id, apply)

    def cancel(self, principal, campaign_id):
        def apply(s, db):
            s["epoch"] += 1
            s["status"], s["grant"] = "CANCELLED", []
            if s.get("api_managed"):
                s["grant_expires"] = 0
                if s.get("approval"): s["approval"]["status"] = "CANCELLED"
            self.store.audit(db, s, "cancelled")
        self.store.mutate(principal, campaign_id, apply)

    def answer(self, principal, campaign_id, answer):
        if not isinstance(answer, str) or not 1 <= len(answer) <= 2000:
            raise ValueError("Invalid answer")
        def apply(s, db):
            self._active(s)
            if s["status"] != "CLARIFYING": raise ValueError("No pending question")
            s["observations"].append({"user_answer": answer})
            if s.get("api_managed"):
                s["plan"] = None
                s["plan_version"] += 1
                s["grant"], s["grant_expires"] = [], 0
                if s.get("approval"): s["approval"]["status"] = "STALE"
            s["status"] = "READY"
            self.store.audit(db, s, "user_answer")
        self.store.mutate(principal, campaign_id, apply)

    @staticmethod
    def _active(s):
        if s["status"] in {"CANCELLED", "REVIEW", "STOPPED", "UNKNOWN"} or time.time() >= s["expires"]:
            raise PermissionError("CAMPAIGN_STOPPED")

    def _admit(self, s, db, name, amount):
        self._active(s)
        if name in {"reason", "generate_image", "edit_reference_image", "evaluate_visual"} and (
            name not in s["grant"] or time.time() >= s.get("grant_expires", 0)):
            raise PermissionError("APPROVAL_REQUIRED")
        approval = s.get("approval")
        if s.get("api_managed") and name in {"reason", "generate_image", "edit_reference_image", "evaluate_visual"} and not approval:
            raise PermissionError("AUTHENTICATED_APPROVAL_REQUIRED")
        if approval and name in {"reason", "generate_image", "edit_reference_image", "evaluate_visual"}:
            from backend.agent.approvals import CampaignApprovalService
            if approval.get("status") != "APPROVED" or approval.get("user") != s["owner"] or \
               approval.get("campaign_id") != s["id"] or approval.get("plan_version") != s.get("plan_version", 0) or \
               approval.get("plan_hash") != CampaignApprovalService.plan_hash(s) or time.time() >= approval.get("expires_at", 0):
                raise PermissionError("APPROVAL_INVALID")
            if s["held"] + amount > approval["max_budget"]:
                raise PermissionError("APPROVAL_BUDGET_EXCEEDED")
        if s["held"] + amount > self.limits.budget: raise PermissionError("BUDGET_EXCEEDED")
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        keys = ("USER#" + s["owner"] + day, "GLOBAL#" + day)
        self.store.reserve(db, keys[0], amount, self.limits.user_daily_budget)
        self.store.reserve(db, keys[1], amount, self.limits.global_daily_budget)
        s["held"] += amount
        return keys

    def step(self, principal, campaign_id):
        """Reason once, then execute the proposed action. Waiting work requires observe()."""
        action_id = uuid.uuid4().hex
        def begin(s, db):
            self._active(s)
            if s["status"] != "READY": raise PermissionError("CAMPAIGN_BUSY")
            if s["proposal"] is not None: raise PermissionError("EXECUTE_PENDING_PROPOSAL")
            from backend.agent.fixed_baseline import FixedCreativePolicy
            fixed = type(self.reasoner) is FixedCreativePolicy
            if not fixed and s["model_calls"] >= self.limits.model_calls: raise PermissionError("MODEL_LIMIT")
            self._admit(s, db, "reason", 0 if fixed else self.limits.model_reservation)
            s["model_calls"] += int(not fixed)
            s["pending"], s["status"] = action_id, "REASONING"
            self.store.audit(db, s, "model_admitted", action_id=action_id)
            return {"objective": s["objective"], "plan": s["plan"], "observations": s["observations"][-20:],
                    "tools": TOOLS, "remaining_images": self.limits.images - s["images"]}
        context = self.store.mutate(principal, campaign_id, begin)
        try:
            proposal = validate_decision(self.reasoner.decide(context))
            def save(s, db):
                if s["status"] == "CANCELLED": return
                if s["pending"] != action_id or s["status"] != "REASONING": raise PermissionError("STALE_EPISODE")
                s["proposal"], s["pending"], s["status"] = proposal, action_id, "READY"
                self.store.audit(db, s, "decision", action_id=action_id, tool=proposal["tool"],
                                 digest=hashlib.sha256(json.dumps(proposal, sort_keys=True).encode()).hexdigest())
            self.store.mutate(principal, campaign_id, save)
        except Exception:
            self._unknown(principal, campaign_id, action_id)
            raise RuntimeError("REASONING_OUTCOME_UNKNOWN") from None
        return self.execute(principal, campaign_id)

    def run(self, principal, campaign_id):
        """Autonomous bounded episode; suspend on jobs, clarification or review."""
        for _ in range(self.limits.model_calls):
            state = self.store.read(principal, campaign_id)
            if state["status"] != "READY": return state
            if state.get("api_managed") and ("reason" not in state["grant"] or time.time() >= state["grant_expires"]):
                return state  # stop at a human approval checkpoint, including after plan revisions
            if state["proposal"] is not None:
                self.execute(principal, campaign_id)
            else:
                self.step(principal, campaign_id)
        return self.store.read(principal, campaign_id)

    def execute(self, principal, campaign_id):
        def begin(s, db):
            self._active(s)
            if s["status"] != "READY" or not s["proposal"]: raise PermissionError("NO_PENDING_PROPOSAL")
            p, aid = s["proposal"], s["pending"]
            name = p["tool"]
            if s.get("api_managed") and s["plan"] is None and name not in {"get_campaign_context", "get_execution_budget", "get_campaign_assets", "request_clarification", "revise_plan", "stop_campaign"}:
                raise PermissionError("PLAN_APPROVAL_REQUIRED")
            if s["tool_calls"] >= self.limits.tool_calls: raise PermissionError("TOOL_LIMIT")
            if name == "revise_plan" and s["refinements"] >= self.limits.refinements:
                raise PermissionError("REFINEMENT_LIMIT")
            if name == "evaluate_visual":
                if not self.vision or not self.image_reader: raise PermissionError("VISION_NOT_CONFIGURED")
                if s["model_calls"] >= self.limits.model_calls: raise PermissionError("MODEL_LIMIT")
                job_id = p["arguments"]["job_id"]
                if not any(a.get("result", {}).get("job_id") == job_id for a in s["actions"].values()):
                    raise PermissionError("NOT_FOUND")
            if name == "select_candidate":
                job_id = p["arguments"]["job_id"]
                if not any(e["job_id"] == job_id for e in s["evaluations"].values()):
                    raise PermissionError("EVALUATION_REQUIRED")
            paid = name in {"generate_image", "edit_reference_image"}
            if paid and self.generation.settings.provider != "mock":
                raise PermissionError("LIVE_IMAGE_EXECUTION_DISABLED")
            if paid and s["images"] >= self.limits.images: raise PermissionError("IMAGE_LIMIT")
            if name == "edit_reference_image":
                if not self.references or p["arguments"]["reference_asset_id"] not in s["references"]:
                    raise PermissionError("REFERENCE_NOT_APPROVED")
            amount = (self.limits.image_reservation if paid else
                      self.limits.vision_reservation if name == "evaluate_visual" else 0)
            keys = self._admit(s, db, name, amount)
            vision_charge = None
            if name == "evaluate_visual":
                from backend.agent.vision_accounting import reservation
                vision_charge = reservation(self.vision_pricing, self.vision, amount, keys)
            s["tool_calls"] += 1
            s["images"] += int(paid)
            if name == "evaluate_visual": s["model_calls"] += 1
            s["status"] = "EXECUTING"
            s["actions"][aid] = {"tool": name, "status": "ADMITTED", "decision": p}
            if vision_charge is not None: s["actions"][aid]["vision_charge"] = vision_charge
            self.store.audit(db, s, "tool_admitted", action_id=aid, tool=name)
            return aid, p
        aid, p = self.store.mutate(principal, campaign_id, begin)
        try:
            name, args = p["tool"], p["arguments"]
            result = args
            if name in {"generate_image", "edit_reference_image", "get_job_status", "evaluate_visual",
                        "get_campaign_context", "get_campaign_assets", "get_execution_budget"}:
                result = (self.tool_executor.call(principal, campaign_id, aid, name, args,
                          self.store.read(principal, campaign_id)["epoch"]) if self.tool_executor
                          else self.perform_tool(principal, campaign_id, aid, name, args))
            def finish(s, db):
                action = s["actions"][aid]
                if action["status"] not in {"ADMITTED", "DISPATCHED"}:
                    raise PermissionError("STALE_TOOL_RESULT")
                overrun = False
                if name == "evaluate_visual":
                    from backend.agent.vision_accounting import settle
                    overrun = settle(self.store, db, s, action, result)
                action.update(status="RECORDED", result=result)
                s["observations"].append({"tool": name, "result": result})
                s["proposal"], s["pending"] = None, None
                if name == "revise_plan":
                    s["plan"], s["refinements"] = args, s["refinements"] + 1
                    s["plan_version"] = s.get("plan_version", 0) + 1
                    if s.get("approval"):
                        s["approval"]["status"] = "STALE"
                        s["grant"], s["grant_expires"] = [], 0
                if name == "evaluate_visual": s["evaluations"][result["evaluation_id"]] = result
                if name == "select_candidate": s["selected"] = args["job_id"]
                if s["status"] not in {"CANCELLED", "UNKNOWN"}:
                    s["status"] = ("WAITING_JOB" if result.get("status") in {"QUEUED", "PROCESSING", "RETRYING"}
                                   else "CLARIFYING" if name == "request_clarification"
                                   else "REVIEW" if name in {"finish_campaign", "select_candidate"}
                                   else "STOPPED" if name == "stop_campaign" else "READY")
                if overrun and s["status"] not in {"CANCELLED", "UNKNOWN"}:
                    s["status"], s["grant"], s["grant_expires"] = "STOPPED", [], 0
                self.store.audit(db, s, "tool_result", action_id=aid, tool=name)
            self.store.mutate(principal, campaign_id, finish)
            return result
        except Exception:
            self._unknown(principal, campaign_id, aid)
            raise RuntimeError("TOOL_OUTCOME_UNKNOWN") from None

    def perform_tool(self, principal, campaign_id, aid, name, args):
        """Shared business operation; admission and trusted target checks precede this call."""
        if name in {"generate_image", "edit_reference_image"}:
            editing = name == "edit_reference_image"
            payload = {k: v for k, v in args.items() if k != "reference_asset_id"}
            payload.update(operation="image_to_image" if editing else "text_to_image",
                           model="flux-2-klein-4b" if editing else "flux-1-schnell")
            if editing: payload["source_object_key"] = self.references.resolve(principal.subject, args["reference_asset_id"])
            request = GenerationRequest.from_dict(payload, 2000, 1000, 2048, 2048)
            job = self.generation.submit(principal.subject, request, campaign_id + ":" + aid)
            return {"job_id": job.job_id, "status": job.status}
        if name == "get_job_status": return self._job(principal, campaign_id, args["job_id"])
        if name == "evaluate_visual":
            from backend.agent.vision import BedrockVision, validate_assessment
            owned_job = self._job(principal, campaign_id, args["job_id"])
            if owned_job["status"] != "SUCCEEDED": raise PermissionError("JOB_NOT_READY")
            asset = self.image_reader.read(principal.subject, args["job_id"])
            state = self.store.read(principal, campaign_id)
            usage = None
            if isinstance(self.vision, BedrockVision):
                raw, usage = self.vision.assess_with_usage(state["objective"], state["plan"], asset)
            else:
                raw = self.vision.assess(state["objective"], state["plan"], asset)
            assessment = validate_assessment(raw)
            return {"evaluation_id": "eval_" + aid, "job_id": args["job_id"], "scores": assessment["scores"],
                    "evidence": assessment["evidence"], "recommendations": assessment["recommendations"],
                    "uncertainties": assessment["uncertainties"], "technical": asset["technical"],
                    "image_sha256": asset["sha256"], "model": getattr(getattr(self.vision, "config", None), "model_id", "mock"),
                    **({"usage": usage} if usage is not None else {})}
        state = self.store.read(principal, campaign_id)
        if name == "get_campaign_context":
            summary = {"objective": state["objective"], "plan": state["plan"],
                       "observations": state["observations"][-20:], "version": state["version"]}
            while summary["observations"] and len(json.dumps(summary).encode()) > 14000:
                summary["observations"].pop(0)
            summary["truncated"] = len(summary["observations"]) < min(20, len(state["observations"]))
            return summary
        if name == "get_campaign_assets":
            jobs = [a["result"]["job_id"] for a in state["actions"].values()
                    if a.get("status") == "RECORDED" and "job_id" in a.get("result", {})]
            return {"job_ids": jobs[-20:], "approved_reference_ids": state["references"][:20]}
        if name == "get_execution_budget":
            return {"held_microusd": state["held"], "campaign_limit_microusd": self.limits.budget,
                    "model_calls": state["model_calls"], "model_call_limit": self.limits.model_calls,
                    "tool_calls": state["tool_calls"], "tool_call_limit": self.limits.tool_calls,
                    "images": state["images"], "image_limit": self.limits.images,
                    "refinements": state["refinements"], "refinement_limit": self.limits.refinements}
        raise PermissionError("UNSUPPORTED_TOOL")

    def _unknown(self, principal, campaign_id, aid):
        def apply(s, db):
            if s["status"] != "CANCELLED": s["status"] = "UNKNOWN"
            self.store.audit(db, s, "outcome_unknown", action_id=aid)
        self.store.mutate(principal, campaign_id, apply)

    def recover(self, principal, campaign_id):
        """Never redispatch an interrupted model or tool invocation."""
        s = self.store.read(principal, campaign_id)
        if s["status"] in {"REASONING", "EXECUTING"}:
            self._unknown(principal, campaign_id, s["pending"])
        return self.store.read(principal, campaign_id)

    def _job(self, principal, campaign_id, job_id):
        s = self.store.read(principal, campaign_id)
        if not any(a.get("result", {}).get("job_id") == job_id for a in s["actions"].values()):
            raise PermissionError("NOT_FOUND")
        job = self.generation.get(principal.subject, job_id)
        if not job: raise PermissionError("NOT_FOUND")
        return {"job_id": job.job_id, "status": job.status, "error_code": job.error_code}

    def observe(self, principal, campaign_id, job_id):
        result = self._job(principal, campaign_id, job_id)
        def apply(s, db):
            self._active(s)
            if s["status"] != "WAITING_JOB": raise PermissionError("NOT_WAITING")
            if s.get("api_managed"):
                waiting = [a["result"]["job_id"] for a in s["actions"].values() if a.get("status") == "RECORDED" and a.get("tool") in {"generate_image", "edit_reference_image"} and a.get("result", {}).get("job_id")]
                if not waiting or waiting[-1] != job_id: raise PermissionError("NOT_WAITING_FOR_JOB")
            if result["status"] not in {"SUCCEEDED", "FAILED", "CANCELLED"}: return
            s["observations"].append({"job": result})
            s["status"] = "READY" if result["status"] == "SUCCEEDED" else "UNKNOWN"
            self.store.audit(db, s, "job_observed", job_id=job_id, status=result["status"])
        self.store.mutate(principal, campaign_id, apply)
        return result
