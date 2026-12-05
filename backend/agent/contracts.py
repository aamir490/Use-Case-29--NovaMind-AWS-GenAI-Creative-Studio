"""Versioned MCP tool descriptions and strict decision validation."""
from dataclasses import dataclass
from typing import Protocol


def obj(properties, required=None):
    return {"type": "object", "properties": properties, "required": list(properties) if required is None else required,
            "additionalProperties": False}


TEXT = {"type": "string", "minLength": 1, "maxLength": 2000}
SHORT = {"type": "string", "minLength": 1, "maxLength": 300}
IMAGE = {"prompt": TEXT, "width": {"enum": [512, 1024]}, "height": {"enum": [512, 1024]}}
SCHEMAS = {
    "get_campaign_context": obj({}),
    "get_campaign_assets": obj({}),
    "get_execution_budget": obj({}),
    "request_clarification": obj({"questions": {"type": "array", "items": SHORT, "minItems": 1, "maxItems": 3}}),
    "revise_plan": obj({"goal": SHORT, "tasks": {"type": "array", "minItems": 1, "maxItems": 10,
                                               "items": obj({"objective": SHORT, "success_criterion": SHORT})}}),
    "generate_image": obj(IMAGE),
    "edit_reference_image": obj({**IMAGE, "reference_asset_id": SHORT}),
    "get_job_status": obj({"job_id": SHORT}),
    "evaluate_visual": obj({"job_id": SHORT}),
    "select_candidate": obj({"job_id": SHORT, "reason": SHORT}),
    "stop_campaign": obj({"reason": SHORT}),
    "finish_campaign": obj({"summary": TEXT}),
}
TOOLS = [{"name": name, "description": {
    "get_campaign_context": "Read this campaign's brief, plan and recent observations.",
    "get_campaign_assets": "List owned campaign job handles and approved references.",
    "get_execution_budget": "Read reserved budget and execution counters; admission remains server-enforced.",
    "request_clarification": "Ask missing business requirements and suspend for the user.",
    "revise_plan": "Create or revise a creative plan using observed results; does not grant permissions.",
    "generate_image": "Submit one Cloudflare FLUX text-to-image job after approval.",
    "edit_reference_image": "Submit prompt-based reference editing; no mask inpainting.",
    "get_job_status": "Read an owned campaign job; no inference.",
    "evaluate_visual": "Assess an owned completed image against the brief and brand; assessment is advisory.",
    "select_candidate": "Choose an owned generated image for human review.",
    "stop_campaign": "Stop without selecting an image and explain unmet requirements.",
    "finish_campaign": "Present results or unmet requirements for human review.",
}[name], "inputSchema": schema} for name, schema in SCHEMAS.items()]
DECISION = obj({"tool": {"enum": list(SCHEMAS)}, "arguments": {"type": "object"}, "reason": SHORT})


def validate_decision(value):
    from jsonschema import Draft202012Validator
    Draft202012Validator(DECISION).validate(value)
    Draft202012Validator(SCHEMAS[value["tool"]]).validate(value["arguments"])
    return value


@dataclass(frozen=True)
class Principal:
    """Construct only at a trusted ingress after authentication, never from tool arguments."""
    subject: str

    def __post_init__(self):
        if not isinstance(self.subject, str) or not self.subject:
            raise ValueError("Authenticated subject required")


class Reasoner(Protocol):
    def decide(self, context: dict) -> dict: ...


class ReferenceResolver(Protocol):
    """Trusted adapter must return an immutable, validated input snapshot owned by subject."""
    def resolve(self, subject: str, asset_id: str) -> str: ...
