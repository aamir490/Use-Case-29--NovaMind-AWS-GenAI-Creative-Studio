import json

class SqsQueue:
    def __init__(self, queue_url: str, region: str = "us-east-1", client=None):
        if not queue_url: raise ValueError("SQS queue URL is required")
        if client is None:
            import boto3
            client = boto3.client("sqs", region_name=region)
        self.client = client
        self.queue_url = queue_url

    def publish(self, job) -> None:
        self.client.send_message(QueueUrl=self.queue_url, MessageBody=json.dumps({"job_id": job.job_id, "user_id": job.user_id, "pk": f"USER#{job.user_id}", "sk": f"JOB#{job.created_at}#{job.job_id}"}))
