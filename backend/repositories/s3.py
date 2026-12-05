import os
import uuid
from typing import Dict

from backend.validation import ImageValidationError, validate_object_key, validate_upload_metadata


class S3ObjectStore:
    def __init__(self, bucket_name: str, region: str = "us-east-1", client=None):
        if not bucket_name: raise ValueError("S3 bucket name is required")
        if client is None:
            import boto3
            client = boto3.client("s3", region_name=region)
        self.client = client
        self.bucket_name = bucket_name

    def presign_upload(self, user_id: str, filename: str, content_type: str, size_bytes: int, ttl_seconds: int, max_bytes: int) -> dict:
        validate_upload_metadata(filename, content_type, size_bytes, max_bytes)
        key = f"users/{user_id}/inputs/{uuid.uuid4().hex}/{filename}"
        fields = {"Content-Type": content_type, "x-amz-server-side-encryption": "AES256"}
        post = self.client.generate_presigned_post(self.bucket_name, key, Fields=fields, Conditions=[{"Content-Type": content_type}, {"x-amz-server-side-encryption": "AES256"}, ["content-length-range", size_bytes, size_bytes]], ExpiresIn=ttl_seconds)
        return {"key": key, "upload": post}

    def get_bytes(self, key: str, user_id: str, max_bytes: int = 10485760):
        validate_object_key(key, user_id, "inputs")
        response = self.client.get_object(Bucket=self.bucket_name, Key=key)
        content_length = response.get("ContentLength")
        if not isinstance(content_length, int) or content_length <= 0 or content_length > max_bytes:
            response["Body"].close()
            raise ImageValidationError("Image exceeds the configured size limit")
        data = response["Body"].read(max_bytes + 1)
        if len(data) > max_bytes:
            response["Body"].close()
            raise ImageValidationError("Image exceeds the configured size limit")
        return data, response.get("ContentType", "application/octet-stream")

    def put_bytes(self, key: str, data: bytes, content_type: str, user_id: str) -> None:
        validate_object_key(key, user_id, "outputs")
        self.client.put_object(Bucket=self.bucket_name, Key=key, Body=data, ContentType=content_type, ServerSideEncryption="AES256")

    def presign_download(self, key: str, user_id: str, ttl_seconds: int) -> str:
        validate_object_key(key, user_id, "outputs")
        return self.client.generate_presigned_url("get_object", Params={"Bucket": self.bucket_name, "Key": key, "ResponseContentDisposition": f'attachment; filename="{os.path.basename(key)}"'}, ExpiresIn=ttl_seconds)

    def presign_preview(self, key: str, user_id: str, ttl_seconds: int) -> str:
        validate_object_key(key, user_id, "outputs")
        return self.client.generate_presigned_url("get_object", Params={"Bucket": self.bucket_name, "Key": key}, ExpiresIn=ttl_seconds)

    def delete_keys(self, keys: list[str], user_id: str) -> None:
        safe = [validate_object_key(key, user_id, "inputs" if key.startswith(f"users/{user_id}/inputs/") else "outputs") for key in keys]
        if safe:
            response = self.client.delete_objects(Bucket=self.bucket_name, Delete={"Objects": [{"Key": key} for key in safe]})
            if response.get("Errors"):
                raise RuntimeError("Some image objects could not be deleted")


class InMemoryObjectStore:
    def __init__(self): self.objects: Dict[str, tuple[bytes, str]] = {}
    def presign_upload(self, user_id, filename, content_type, size_bytes, ttl_seconds, max_bytes):
        validate_upload_metadata(filename, content_type, size_bytes, max_bytes)
        key = f"users/{user_id}/inputs/mock/{filename}"
        return {"key": key, "upload": {"url": "mock://upload", "fields": {"key": key, "Content-Type": content_type}}}
    def get_bytes(self, key, user_id, max_bytes=10485760):
        validate_object_key(key, user_id, "inputs")
        data, content_type = self.objects[key]
        if len(data) > max_bytes: raise ImageValidationError("Image exceeds the configured size limit")
        return data, content_type
    def put_bytes(self, key, data, content_type, user_id):
        validate_object_key(key, user_id, "outputs")
        self.objects[key] = (data, content_type)
    def presign_download(self, key, user_id, ttl_seconds):
        validate_object_key(key, user_id, "outputs")
        return f"mock://download/{key}"
    def presign_preview(self, key, user_id, ttl_seconds):
        validate_object_key(key, user_id, "outputs")
        return f"mock://preview/{key}"
    def delete_keys(self, keys, user_id):
        for key in keys:
            validate_object_key(key, user_id, "inputs" if key.startswith(f"users/{user_id}/inputs/") else "outputs")
            self.objects.pop(key, None)
