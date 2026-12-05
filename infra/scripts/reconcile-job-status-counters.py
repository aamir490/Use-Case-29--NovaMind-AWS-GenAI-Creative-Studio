"""Dry-run by default; repair monthly status counters only during a paused pilot."""
import argparse
import collections
import json

import boto3

STATUSES = ("QUEUED", "PROCESSING", "RETRYING", "SUCCEEDED", "FAILED", "CANCELLED")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--month", required=True, help="UTC creation month, YYYY-MM")
    parser.add_argument("--profile", default="novamind")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--table", default="novamind-image-dev-jobs")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--quiescent-confirmed", action="store_true")
    args = parser.parse_args()
    if len(args.month) != 7 or args.month[4] != "-" or not args.month[:4].isdigit() or not args.month[5:].isdigit():
        raise ValueError("Month must be YYYY-MM")
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    ddb = session.client("dynamodb")
    if args.apply:
        if not args.quiescent_confirmed:
            raise ValueError("Apply requires an explicitly confirmed paused pilot")
        config = session.client("lambda").get_function_configuration(FunctionName="novamind-image-dev-api")
        if config.get("Environment", {}).get("Variables", {}).get("ENABLE_LIVE_INFERENCE") != "false":
            raise ValueError("Block live submissions before repair")
        mappings = session.client("lambda").list_event_source_mappings(FunctionName="novamind-image-dev-worker")
        if any(m.get("State") != "Disabled" for m in mappings.get("EventSourceMappings", [])):
            raise ValueError("Disable worker event source mappings before repair")
        sqs = session.client("sqs")
        for queue_name in ("novamind-image-dev-jobs", "novamind-image-dev-jobs-dlq"):
            url = sqs.get_queue_url(QueueName=queue_name)["QueueUrl"]
            attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=[
                "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible",
                "ApproximateNumberOfMessagesDelayed"])["Attributes"]
            if any(int(value) for value in attrs.values()):
                raise ValueError("Source queue and DLQ must be empty before repair")
    counts = collections.Counter({status: 0 for status in STATUSES})
    kwargs = {"TableName": args.table, "ConsistentRead": True,
              "ProjectionExpression": "pk, sk, #status, created_at, status_counted",
              "FilterExpression": "begins_with(pk, :user) AND begins_with(sk, :job) AND begins_with(created_at, :month)",
              "ExpressionAttributeNames": {"#status": "status"},
              "ExpressionAttributeValues": {":user": {"S": "USER#"}, ":job": {"S": "JOB#"},
                                            ":month": {"S": args.month}}}
    while True:
        page = ddb.scan(**kwargs)
        for item in page.get("Items", []):
            status = item.get("status", {}).get("S")
            if status in STATUSES and item.get("status_counted", {}).get("BOOL", False):
                counts[status] += 1
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    changes = []
    for status in STATUSES:
        key = {"pk": {"S": "ADMIN#STATUS"}, "sk": {"S": f"MONTH#{args.month}#STATUS#{status}"}}
        item = ddb.get_item(TableName=args.table, Key=key, ConsistentRead=True).get("Item", {})
        observed = int(item.get("job_count", {}).get("N", "0"))
        actual = counts[status]
        if observed == actual:
            continue
        changes.append({"status": status, "observed": observed, "actual": actual})
        if args.apply:
            ddb.update_item(TableName=args.table, Key=key, UpdateExpression="SET job_count = :actual",
                            ConditionExpression="attribute_not_exists(job_count) OR job_count = :observed",
                            ExpressionAttributeValues={":actual": {"N": str(actual)},
                                                       ":observed": {"N": str(observed)}})
    print(json.dumps({"month": args.month, "applied": args.apply, "changes": changes}))


if __name__ == "__main__":
    main()
