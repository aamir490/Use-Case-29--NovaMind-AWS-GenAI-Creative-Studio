"""DynamoDB campaign store: conditional checkpoints, budgets and audit in one transaction."""
import json
import uuid
from datetime import datetime, timezone


def s(value): return {"S": str(value)}
def n(value): return {"N": str(int(value))}


class DynamoCampaignStore:
    def __init__(self, table_name, client):
        if not table_name or client is None: raise ValueError("Durable table/client required")
        self.table, self.client = table_name, client

    @staticmethod
    def key(owner, campaign_id):
        return {"pk": s("USER#" + owner), "sk": s("CAMPAIGN#" + campaign_id)}

    def create(self, campaign):
        item = {**self.key(campaign["owner"], campaign["id"]), "version": n(0), "body": s(json.dumps(campaign))}
        if not campaign.get("api_managed"):
            self.client.put_item(TableName=self.table, Item=item, ConditionExpression="attribute_not_exists(pk)")
            return
        # Bounded pilot creation; retries do not increment counters because all writes are atomic.
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        operations = [{"Put": {"TableName": self.table, "Item": item,
                                "ConditionExpression": "attribute_not_exists(pk)"}}]
        for key, limit in (("USER#" + campaign["owner"] + "#" + day, 3), ("GLOBAL#" + day, 20)):
            operations.append({"Update": {"TableName": self.table,
                "Key": {"pk": s("CAMPAIGN_CREATE#" + key), "sk": s("COUNT")},
                "UpdateExpression": "ADD #count :one",
                "ConditionExpression": "attribute_not_exists(#count) OR #count < :limit",
                "ExpressionAttributeNames": {"#count": "count"},
                "ExpressionAttributeValues": {":one": n(1), ":limit": n(limit)}}})
        self.client.transact_write_items(TransactItems=operations)

    def read(self, principal, campaign_id):
        response = self.client.get_item(TableName=self.table, Key=self.key(principal.subject, campaign_id), ConsistentRead=True)
        item = response.get("Item")
        if not item: raise PermissionError("NOT_FOUND")
        return json.loads(item["body"]["S"])

    class Transaction:
        def __init__(self, store): self.store, self.budgets, self.events = store, {}, []

    def audit(self, tx, state, kind, **fields):
        tx.events.append({"kind": kind, "version": state["version"], **fields})

    def _balance(self, tx, key):
        prior, current = tx.budgets.get(key, (None, None))
        if prior is None:
            response = self.client.get_item(TableName=self.table,
                Key={"pk": s("BUDGET#" + key), "sk": s("BALANCE")}, ConsistentRead=True)
            prior = int(response["Item"]["held"]["N"]) if response.get("Item") else 0
            current = prior
        return prior, current

    def reserve(self, tx, key, amount, limit):
        if amount < 0 or limit < 0: raise ValueError("Invalid reservation")
        prior, current = self._balance(tx, key)
        if current + amount > limit: raise PermissionError("BUDGET_EXCEEDED")
        tx.budgets[key] = (prior, current + amount)

    def settle(self, tx, key, reserved, actual):
        if type(reserved) is not int or type(actual) is not int or reserved <= 0 or actual < 0:
            raise ValueError("INVALID_SETTLEMENT")
        prior, current = self._balance(tx, key)
        if current < reserved: raise ValueError("RESERVATION_NOT_FOUND")
        # Record actual cost even if it exceeds a reservation. Further admission
        # is blocked by the campaign stop and normal budget conditions.
        tx.budgets[key] = (prior, current - reserved + actual)

    def mutate(self, principal, campaign_id, fn):
        state = self.read(principal, campaign_id)
        expected = state["version"]
        tx = self.Transaction(self)
        result = fn(state, tx)
        state["version"] += 1
        encoded = json.dumps(state)
        if len(encoded.encode("utf-8")) > 300000:
            raise ValueError("CAMPAIGN_CHECKPOINT_TOO_LARGE")
        operations = [{"Update": {"TableName": self.table, "Key": self.key(principal.subject, campaign_id),
            "UpdateExpression": "SET #body = :body, #version = :next",
            "ConditionExpression": "#version = :expected",
            "ExpressionAttributeNames": {"#body": "body", "#version": "version"},
            "ExpressionAttributeValues": {":body": s(encoded), ":next": n(expected + 1), ":expected": n(expected)}}}]
        for key, (old, new) in tx.budgets.items():
            operations.append({"Update": {"TableName": self.table,
                "Key": {"pk": s("BUDGET#" + key), "sk": s("BALANCE")},
                "UpdateExpression": "SET held = :new",
                "ConditionExpression": "(attribute_not_exists(held) AND :old = :zero) OR held = :old",
                "ExpressionAttributeValues": {":old": n(old), ":new": n(new), ":zero": n(0)}}})
        for event in tx.events:
            operations.append({"Put": {"TableName": self.table,
                "Item": {"pk": s("AUDIT#" + principal.subject + "#" + campaign_id),
                         "sk": s(datetime.now(timezone.utc).isoformat() + "#" + uuid.uuid4().hex),
                         "event": s(json.dumps(event))}, "ConditionExpression": "attribute_not_exists(pk)"}})
        self.client.transact_write_items(TransactItems=operations)
        return result
