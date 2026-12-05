"""Action-scoped vision reservation and settlement. Costs are integer micro-USD estimates."""


def reservation(pricing, vision, amount, keys):
    from backend.agent.vision import BedrockVision
    if not isinstance(vision, BedrockVision):
        return None  # mock assessments never release a real provider reservation
    if (pricing is None or pricing.version == "UNVERIFIED_DISABLED" or
        pricing.model_id != vision.config.model_id or
        vision.config.max_tokens > pricing.max_output_tokens or amount < pricing.reserve(vision=True)):
        raise PermissionError("REVIEWED_VISION_PRICING_REQUIRED")
    return {"status": "HELD", "reserved": amount, "keys": list(keys),
            "model_id": pricing.model_id, "price_version": pricing.version,
            "input_rate": pricing.input_micro_usd_per_million,
            "output_rate": pricing.output_micro_usd_per_million}


def settle(store, tx, state, action, result):
    charge = action.get("vision_charge")
    if charge is None:
        return False
    if charge["status"] != "HELD":
        raise PermissionError("VISION_ALREADY_SETTLED")
    usage = result.get("usage")
    if (result.get("model") != charge["model_id"] or not isinstance(usage, dict) or
        any(type(usage.get(k)) is not int or usage[k] < 0 for k in ("input_tokens", "output_tokens"))):
        raise ValueError("VISION_USAGE_UNAVAILABLE")
    actual = (usage["input_tokens"] * charge["input_rate"] +
              usage["output_tokens"] * charge["output_rate"] + 999999) // 1000000
    reserved = charge["reserved"]
    if state["held"] < reserved:
        raise ValueError("RESERVATION_NOT_FOUND")
    for key in charge["keys"]:
        store.settle(tx, key, reserved, actual)
    state["held"] += actual - reserved
    charge.update(status="SETTLED", actual=actual, usage=dict(usage), overrun=actual > reserved)
    store.audit(tx, state, "vision_cost_settled", action_id=state["pending"],
                reserved=reserved, actual=actual, overrun=actual > reserved,
                price_version=charge["price_version"])
    return actual > reserved
