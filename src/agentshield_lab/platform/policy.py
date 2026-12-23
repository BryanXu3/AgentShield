"""OPA adapter with fail-closed semantics and a separately named local reference policy."""

import httpx

from .delegation import fields_for


class PolicyEngine:
    def __init__(self, url=None):
        self.url = url

    @staticmethod
    def reference(data):
        grant, resource = data["grant"], data["resource"]
        return bool(
            data["active"]
            and data["purpose"] == grant["purpose"]
            and data["tool"] in grant["actions"]
            and resource["id"] in grant["resources"]
            and data["purpose"] in resource["purposes"]
            and set(data["fields"]).issubset(fields_for(grant, resource["id"]))
            and data["recipient"] in grant["recipients"]
        )

    def decide(self, data):
        if not self.url:
            return {
                "allow": self.reference(data),
                "engine": "python-reference",
                "version": "usage-v1",
            }
        try:
            with httpx.Client(timeout=3, trust_env=False) as client:
                response = client.post(
                    self.url.rstrip("/") + "/v1/data/zhiyu/allow", json={"input": data}
                )
                response.raise_for_status()
                result = response.json().get("result")
            if not isinstance(result, bool):
                raise ValueError("OPA result must be boolean")
            return {"allow": result, "engine": "opa", "version": "usage-v1"}
        except (httpx.HTTPError, ValueError):
            return {
                "allow": False,
                "engine": "opa",
                "version": "usage-v1",
                "reason": "policy_unavailable",
            }
