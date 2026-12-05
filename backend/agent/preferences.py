"""Human-approved user preferences; no LLM write path or cross-user scan."""
import json
import uuid
from backend.agent.dynamodb_store import s


class ApprovedPreferences:
    KEYS = {"palette", "tone", "composition"}

    def __init__(self, table_name, client): self.table, self.client = table_name, client

    def approve(self, principal, key, value):
        if key not in self.KEYS or not isinstance(value, str) or not 1 <= len(value) <= 500:
            raise ValueError("Invalid preference")
        item = {"pk": s("USER#" + principal.subject), "sk": s("PREFERENCE#" + key + "#" + uuid.uuid4().hex),
                "key": s(key), "value": s(value), "approved_by": s(principal.subject)}
        self.client.put_item(TableName=self.table, Item=item, ConditionExpression="attribute_not_exists(pk)")

    def list_owned(self, principal, limit=20):
        result = self.client.query(TableName=self.table,
            KeyConditionExpression="pk = :owner AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={":owner": s("USER#" + principal.subject), ":prefix": s("PREFERENCE#")},
            Limit=min(max(limit, 1), 20))
        return [{"key": item["key"]["S"], "value": item["value"]["S"]}
                for item in result.get("Items", []) if item.get("approved_by", {}).get("S") == principal.subject]
