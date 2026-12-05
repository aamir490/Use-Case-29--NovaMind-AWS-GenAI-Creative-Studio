"""Concrete non-LLM comparison policy: explicit assets, one assessment each, no refinement."""
import json
from copy import deepcopy
from backend.agent.contracts import validate_decision


class FixedCreativePolicy:
    def __init__(self, assets):
        if not isinstance(assets, list) or not 1 <= len(assets) <= 6:
            raise ValueError("EXPLICIT_BASELINE_ASSETS_REQUIRED")
        self.assets = deepcopy(assets)
        for item in self.assets:
            if not isinstance(item, dict) or set(item) != {"tool", "arguments"} or item["tool"] not in {
                "generate_image", "edit_reference_image"}:
                raise ValueError("INVALID_BASELINE_ASSET")
            validate_decision({**item, "reason": "Fixed approved asset"})

    @staticmethod
    def _decision(tool, arguments):
        return validate_decision({"tool": tool, "arguments": arguments, "reason": "Fixed policy: no autonomous refinement"})

    def decide(self, context):
        observations = context["observations"]
        jobs = [o["result"] for o in observations if o.get("tool") in {"generate_image", "edit_reference_image"}]
        completed = {o["job"]["job_id"]: o["job"]["status"] for o in observations if "job" in o}
        evaluated = {o["result"]["job_id"] for o in observations if o.get("tool") == "evaluate_visual"}
        if len(jobs) > len(self.assets):
            return self._decision("stop_campaign", {"reason": "Unexpected extra asset"})
        for job in jobs:
            jid = job["job_id"]
            if completed.get(jid, job.get("status")) != "SUCCEEDED":
                return self._decision("stop_campaign", {"reason": "Asset not confirmed successful"})
            if jid not in evaluated:
                return self._decision("evaluate_visual", {"job_id": jid})
        if len(jobs) < len(self.assets):
            item = self.assets[len(jobs)]
            return self._decision(item["tool"], deepcopy(item["arguments"]))
        return self._decision("finish_campaign", {"summary": "All requested assets evaluated once; human quality review required."})


def evaluation_objective(objective):
    """Bind identical explicit deliverables to both approved campaign objectives."""
    FixedCreativePolicy(objective["assets"])
    text = objective["objective"] + "\nApproved requested assets: " + json.dumps(objective["assets"], sort_keys=True, separators=(",", ":"))
    if len(text) > 2000: raise ValueError("EVALUATION_OBJECTIVE_TOO_LONG")
    return text
