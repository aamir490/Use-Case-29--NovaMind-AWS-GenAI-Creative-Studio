"""Allowlisted trace fields; never log prompts, images, JWTs or raw tool output."""
import json
import logging

ALLOWED = {"campaign_id", "action_id", "tool", "status", "code", "duration_ms", "model_id", "cost_reservation_microusd"}


def trace(event, **fields):
    if not isinstance(event, str) or len(event) > 64: raise ValueError("Invalid event")
    safe = {key: value for key, value in fields.items()
            if key in ALLOWED and type(value) in (str, int) and len(str(value)) <= 128}
    logging.getLogger("novamind.agent").info(json.dumps({"event": event, **safe}, sort_keys=True))
