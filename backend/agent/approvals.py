"""Owner-authenticated human campaign approval state transitions."""
import hashlib
import time


TOOLS = {"reason", "generate_image", "edit_reference_image", "evaluate_visual"}


class CampaignApprovalService:
    def __init__(self, store, max_campaign_budget=5000000):
        if max_campaign_budget <= 0: raise ValueError("Positive approval budget cap required")
        self.store, self.max_budget = store, max_campaign_budget

    def approve(self, principal, campaign_id, *, expected_plan_version, max_budget, expires_at, idempotency_key):
        now = int(time.time())
        if type(expected_plan_version) is not int or expected_plan_version < 0 or \
           type(max_budget) is not int or not 1 <= max_budget <= self.max_budget or \
           type(expires_at) is not int or not now < expires_at <= now + 86400 or \
           not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
            raise ValueError("Invalid approval scope")
        fingerprint = hashlib.sha256(f"{principal.subject}|{campaign_id}|{expected_plan_version}|{max_budget}|{expires_at}".encode()).hexdigest()
        def apply(state, tx):
            if state.get("plan_version", 0) != expected_plan_version:
                raise ValueError("STALE_PLAN")
            if state["status"] in {"CANCELLED", "REVIEW", "STOPPED", "UNKNOWN"}:
                raise PermissionError("CAMPAIGN_STOPPED")
            prior = state.get("approval")
            managed = state.get("api_managed", False)
            tools = TOOLS
            if managed:
                if state["status"] != "READY" or now >= state["expires"] or expires_at > state["expires"]:
                    raise ValueError("CAMPAIGN_NOT_APPROVABLE")
                if max_budget > 1000000 or max_budget <= state["held"]:
                    raise ValueError("INVALID_REMAINING_BUDGET")
                if idempotency_key in state.get("approval_keys", []): raise ValueError("APPROVAL_REPLAY")
                if len(state.get("approval_keys", [])) >= 32: raise ValueError("APPROVAL_LIMIT")
                # A pre-plan grant permits reasoning only. Creative execution requires a reviewed plan.
                tools = (TOOLS - {"edit_reference_image"}) if state.get("plan") else {"reason"}
            if prior and prior.get("status") == "APPROVED" and (not managed or now < prior["expires_at"]):
                if prior.get("idempotency_key") == idempotency_key and prior.get("fingerprint") == fingerprint:
                    raise ValueError("APPROVAL_REPLAY")
                raise ValueError("APPROVAL_ALREADY_ACTIVE")
            grant = {"status": "APPROVED", "approval_id": hashlib.sha256(idempotency_key.encode()).hexdigest(),
                     "idempotency_key": idempotency_key, "fingerprint": fingerprint,
                     "user": principal.subject, "campaign_id": campaign_id,
                     "plan_version": expected_plan_version, "plan_hash": self.plan_hash(state),
                     "max_budget": max_budget, "expires_at": expires_at,
                     "tools": sorted(tools), "issued_at": now}
            state["approval"] = grant
            state["grant"], state["grant_expires"] = sorted(tools), expires_at
            if managed: state["approval_keys"].append(idempotency_key)
            self.store.audit(tx, state, "human_campaign_approved", approval_id=grant["approval_id"],
                             plan_version=expected_plan_version, max_budget=max_budget)
            return grant
        return self.store.mutate(principal, campaign_id, apply)

    def reject(self, principal, campaign_id, *, expected_plan_version):
        def apply(state, tx):
            if state.get("plan_version", 0) != expected_plan_version: raise ValueError("STALE_PLAN")
            approval = state.get("approval")
            if not approval or approval.get("status") != "APPROVED": raise ValueError("NO_ACTIVE_APPROVAL")
            approval["status"], approval["revoked_at"] = "REJECTED", int(time.time())
            state["grant"], state["grant_expires"] = [], 0
            state["epoch"] += 1
            self.store.audit(tx, state, "human_campaign_rejected", approval_id=approval["approval_id"])
            return {"status": "REJECTED", "campaign_id": campaign_id}
        return self.store.mutate(principal, campaign_id, apply)

    @staticmethod
    def plan_hash(state):
        import json
        return hashlib.sha256(json.dumps({"objective": state["objective"], "plan": state.get("plan")},
                                         sort_keys=True, separators=(",", ":")).encode()).hexdigest()
