"""Short-lived, action-bound signed delegation for Gateway targets."""
import base64
import binascii
import hashlib
import hmac
import json
import time

from backend.agent.contracts import Principal


def _b64(raw): return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class ActionCapability:
    def __init__(self, secret):
        if not isinstance(secret, bytes) or len(secret) < 32: raise ValueError("Signing secret required")
        self.secret = secret

    def issue(self, principal, campaign, action_id, epoch, ttl_seconds=60):
        if not 1 <= ttl_seconds <= 300: raise ValueError("Invalid expiry")
        payload = {"sub": principal.subject, "campaign": campaign, "action": action_id,
                   "epoch": epoch, "exp": int(time.time()) + ttl_seconds, "aud": "novamind-gateway-tool"}
        encoded = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
        return encoded + "." + _b64(hmac.new(self.secret, encoded.encode(), hashlib.sha256).digest())

    def verify(self, token, campaign, action_id, epoch):
        try:
            encoded, signature = token.split(".")
            expected = _b64(hmac.new(self.secret, encoded.encode(), hashlib.sha256).digest())
            if not hmac.compare_digest(signature, expected): raise ValueError()
            data = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            if data["aud"] != "novamind-gateway-tool" or data["campaign"] != campaign or \
               data["action"] != action_id or data["epoch"] != epoch or time.time() >= data["exp"]:
                raise ValueError()
            return Principal(data["sub"])
        except (ValueError, KeyError, TypeError, AttributeError, binascii.Error, UnicodeDecodeError):
            raise PermissionError("INVALID_CAPABILITY") from None
