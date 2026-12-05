"""Verify caller JWT independently of model and Gateway tool arguments."""
import jwt

from backend.agent.contracts import Principal


class CognitoVerifier:
    def __init__(self, issuer, client_id, jwks):
        if not issuer.startswith("https://") or not client_id or not isinstance(jwks, dict):
            raise ValueError("Trusted issuer, client and keys required")
        self.issuer, self.client_id = issuer, client_id
        self.keys = {item["kid"]: jwt.algorithms.RSAAlgorithm.from_jwk(item) for item in jwks.get("keys", [])}

    def __call__(self, transport):
        token = transport.get("verified_bearer") if isinstance(transport, dict) else None
        if not token: raise PermissionError("UNAUTHENTICATED")
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256": raise ValueError("Unsupported algorithm")
            key = self.keys[header["kid"]]
            claims = jwt.decode(token, key, algorithms=["RS256"], issuer=self.issuer,
                                audience=self.client_id, options={"require": ["exp", "iat", "iss", "sub", "aud"]})
            if claims.get("token_use") != "id": raise ValueError("Wrong token use")
            return Principal(claims["sub"])
        except (KeyError, ValueError, jwt.PyJWTError) as exc:
            raise PermissionError("UNAUTHENTICATED") from exc
