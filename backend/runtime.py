from dataclasses import dataclass

from backend.config import Settings, settings
from backend.providers.factory import build_provider
from backend.repositories.memory import InMemoryJobStore, InMemoryQueue
from backend.repositories.s3 import InMemoryObjectStore, S3ObjectStore
from backend.repositories.sqs import SqsQueue
from backend.repositories.dynamodb import DynamoDbJobStore
from backend.services.generation import GenerationService


@dataclass
class Runtime:
    settings: Settings
    store: object
    queue: object
    objects: object
    service: GenerationService


def build_runtime(runtime_settings: Settings = settings) -> Runtime:
    configured = (runtime_settings.job_table_name, runtime_settings.job_queue_url, runtime_settings.asset_bucket_name)
    if runtime_settings.storage_mode == "durable":
        if not all(configured):
            raise ValueError("Durable storage requires JOB_TABLE_NAME, JOB_QUEUE_URL and ASSET_BUCKET_NAME")
        store = DynamoDbJobStore(runtime_settings.job_table_name, runtime_settings.bedrock_region, retention_days=runtime_settings.job_retention_days)
        queue = SqsQueue(runtime_settings.job_queue_url, runtime_settings.bedrock_region)
        objects = S3ObjectStore(runtime_settings.asset_bucket_name, runtime_settings.bedrock_region)
    elif runtime_settings.storage_mode == "memory" and not any(configured):
        store, queue, objects = InMemoryJobStore(), InMemoryQueue(), InMemoryObjectStore()
    else:
        raise ValueError("Invalid or incomplete storage configuration")
    service = GenerationService(store, queue, build_provider(runtime_settings), objects, runtime_settings)
    return Runtime(runtime_settings, store, queue, objects, service)
