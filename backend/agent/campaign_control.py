"""Authenticated pilot campaign controls. This module never invokes a model."""
import hashlib
import time

from backend.agent.core import CampaignAgent


def public_campaign(state):
    approval = state.get("approval")
    actions = []
    assets = []
    questions = []
    for aid, action in state["actions"].items():
        result = action.get("result", {})
        row = {"id": aid, "tool": action["tool"], "status": action["status"]}
        if "reason" in action.get("decision", {}): row["summary"] = action["decision"]["reason"]
        if action["tool"] in {"generate_image", "edit_reference_image", "get_job_status"} and result.get("job_id"):
            row["job_id"] = result["job_id"]
            if action["status"] == "RECORDED" and action["tool"] != "get_job_status" and result["job_id"] not in assets:
                assets.append(result["job_id"])
        if action["tool"] == "request_clarification" and action["status"] == "RECORDED":
            questions = result.get("questions", [])
        actions.append(row)
    evaluations = [{k: v for k, v in e.items() if k in {"evaluation_id", "job_id", "scores", "evidence", "recommendations", "uncertainties"}}
                   for e in state["evaluations"].values()]
    return {"id": state["id"], "objective": state["objective"], "status": state["status"],
            "version": state["version"], "plan_version": state["plan_version"], "plan": state["plan"],
            "expires_at": int(state["expires"]), "expired": time.time() >= state["expires"],
            "held_micro_usd": state["held"], "model_calls": state["model_calls"], "tool_calls": state["tool_calls"],
            "approval": {k: approval[k] for k in ("status", "plan_version", "max_budget", "expires_at", "tools")}
            if approval else None, "actions": actions, "asset_job_ids": assets,
            "questions": questions if state["status"] == "CLARIFYING" else [], "evaluations": evaluations,
            "selected": state.get("selected"), "execution_enabled": False}


class CampaignControl:
    def __init__(self, store, generation):
        self.store = store
        self.agent = CampaignAgent(store, None, generation)

    def read(self, principal, cid):
        state = self.store.read(principal, cid)
        if not state.get("api_managed"): raise PermissionError("NOT_FOUND")
        return state

    def create(self, principal, objective, key):
        if not isinstance(objective, str) or not 1 <= len(objective.strip()) <= 2000:
            raise ValueError("INVALID_OBJECTIVE")
        if not isinstance(key, str) or not 8 <= len(key) <= 128:
            raise ValueError("IDEMPOTENCY_KEY_REQUIRED")
        objective = objective.strip()
        cid = "cmp_" + hashlib.sha256((principal.subject + "\0" + key).encode()).hexdigest()[:32]
        try:
            state = self.read(principal, cid)
        except PermissionError:
            try:
                self.agent.create(principal, objective, managed_id=cid)
            except Exception as exc:
                # A lost create response can be recovered by the same idempotency key.
                try: state = self.read(principal, cid)
                except PermissionError:
                    if getattr(exc, "response", {}).get("Error", {}).get("Code") == "TransactionCanceledException":
                        raise ValueError("CREATE_LIMIT_OR_CONFLICT") from None
                    raise exc
            else: state = self.read(principal, cid)
        if state["objective"] != objective: raise ValueError("IDEMPOTENCY_CONFLICT")
        return public_campaign(state)

    def change(self, principal, cid, operation, payload):
        state = self.read(principal, cid)
        if operation == "cancel":
            if state["status"] not in {"CANCELLED", "STOPPED", "REVIEW", "UNKNOWN"}:
                self.agent.cancel(principal, cid)
        elif operation == "answer": self.agent.answer(principal, cid, payload.get("answer"))
        elif operation == "observe": self.agent.observe(principal, cid, payload.get("job_id"))
        else: raise ValueError("INVALID_OPERATION")
        return public_campaign(self.read(principal, cid))
