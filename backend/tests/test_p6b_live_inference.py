import json
import unittest
import base64
import io
from email.parser import BytesParser
from email.policy import default
from unittest.mock import Mock

from backend.config import Settings
from backend.costing import estimate_cloudflare_microusd
from backend.domain.models import GenerationRequest
from backend.providers.mock import MockProvider
from backend.providers.cloudflare import CloudflareProvider
from backend.repositories.memory import InMemoryJobStore, InMemoryQueue
from backend.repositories.s3 import InMemoryObjectStore
from backend.runtime import Runtime
from backend.services.generation import GenerationService


class P6BLiveInferenceTests(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryJobStore()
        self.queue = InMemoryQueue()
        self.objects = InMemoryObjectStore()
        self.provider = MockProvider()
        self.settings = Settings(provider="cloudflare", enable_live_inference=True,
                                 max_daily_jobs=3, max_global_daily_jobs=5,
                                 max_global_daily_cost_microusd=100_000)
        self.service = GenerationService(self.store, self.queue, self.provider,
                                         self.objects, self.settings)

    @staticmethod
    def request():
        return GenerationRequest.from_dict({"operation": "text_to_image", "model": "flux-1-schnell",
                                            "prompt": "A small red kite"}, 2000, 1000, 2048, 2048)

    @staticmethod
    def event(path, method="POST", groups=None, body=None):
        claims = {"sub": "admin-user" if groups else "regular-user"}
        if groups is not None:
            claims["cognito:groups"] = groups
        return {"httpMethod": method, "path": path, "headers": {"Idempotency-Key": "p6b-test"},
                "body": json.dumps(body or {"operation": "text_to_image", "model": "flux-1-schnell",
                                            "prompt": "A small red kite"}),
                "requestContext": {"authorizer": {"claims": claims}}}

    def _api_runtime(self):
        return Runtime(self.settings, self.store, self.queue, self.objects, self.service)

    def test_live_submission_and_upload_require_cognito_admin_group(self):
        from backend import lambda_api
        original = lambda_api.runtime
        lambda_api.runtime = self._api_runtime()
        try:
            with unittest.mock.patch.object(self.objects, "presign_upload") as presign:
                response = lambda_api.lambda_handler(self.event("/v1/uploads", body={
                    "filename": "input.png", "content_type": "image/png", "size_bytes": 10}), None)
            self.assertEqual(response["statusCode"], 403)
            presign.assert_not_called()
            response = lambda_api.lambda_handler(self.event("/v1/jobs"), None)
            self.assertEqual(response["statusCode"], 403)
            self.assertEqual(self.store.jobs, {})

            with unittest.mock.patch.object(self.objects, "presign_upload", return_value={"upload_url": "signed"}) as presign:
                event = self.event("/v1/uploads", groups=["NovaMindAdmins"], body={
                    "filename": "input.png", "content_type": "image/png", "size_bytes": 10})
                response = lambda_api.lambda_handler(event, None)
            self.assertEqual(response["statusCode"], 201)
            presign.assert_called_once()
            response = lambda_api.lambda_handler(self.event("/v1/jobs", groups=["NovaMindAdmins"]), None)
            self.assertEqual(response["statusCode"], 202)
            self.assertTrue(next(iter(self.store.jobs.values())).inference_authorized)
        finally:
            lambda_api.runtime = original

    def test_worker_rejects_legacy_unmarked_jobs_before_provider_dispatch(self):
        provider = Mock()
        service = GenerationService(self.store, self.queue, provider, self.objects, self.settings)
        job = service.submit("old-user", self.request(), "old-job", inference_authorized=False)
        result = service.process("old-user", job.job_id)
        self.assertEqual(result.status, "FAILED")
        self.assertEqual(result.error_code, "INFERENCE_NOT_AUTHORIZED")
        provider.generate.assert_not_called()

    def test_replay_requires_original_admin_authorization(self):
        job = self.service.submit("admin-user", self.request(), "authorized", inference_authorized=True)
        self.store.transition(job.user_id, job.job_id, "QUEUED", "FAILED",
                              error_code="TRANSIENT_STORAGE_ERROR")
        legacy = self.service.submit("legacy-user", self.request(), "legacy", inference_authorized=False)
        self.store.transition(legacy.user_id, legacy.job_id, "QUEUED", "FAILED",
                              error_code="TRANSIENT_STORAGE_ERROR")
        with self.assertRaisesRegex(ValueError, "not authorized"):
            self.service.replay_failed_job(legacy.job_id)

    def test_cost_estimates_cover_maximum_input_and_output(self):
        flux1 = self.request()
        self.assertEqual(estimate_cloudflare_microusd(flux1, "cloudflare"), 1908)
        flux2 = GenerationRequest.from_dict({"operation": "image_to_image", "model": "flux-2-klein-4b",
                                             "prompt": "Restyle", "source_object_key": "users/u/inputs/x.png",
                                             "width": 1920, "height": 1920}, 2000, 1000, 2048, 2048)
        self.assertEqual(estimate_cloudflare_microusd(flux2, "cloudflare"), 5536)
        self.assertLessEqual(5 * 5536, 100_000)

    def test_cloudflare_wire_contracts_match_documented_model_inputs(self):
        from backend.providers import cloudflare as provider_module
        response_body = json.dumps({"result": {"image": base64.b64encode(b"image-bytes").decode()}}).encode()

        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return response_body

        provider = CloudflareProvider("https://api.cloudflare.com/client/v4", "account", "token",
            "@cf/black-forest-labs/flux-1-schnell", "@cf/black-forest-labs/flux-2-klein-4b",
            live_inference_enabled=True)
        with unittest.mock.patch.object(provider_module, "urlopen", return_value=Response()) as transport:
            provider.generate(self.request())
        payload = json.loads(transport.call_args.args[0].data)
        self.assertEqual(set(payload), {"prompt", "steps"})
        self.assertEqual(payload["steps"], 4)

        from PIL import Image
        image = Image.new("RGB", (1024, 768), "blue")
        source = io.BytesIO()
        image.save(source, format="PNG")
        edit = GenerationRequest.from_dict({"operation": "image_to_image", "model": "flux-2-klein-4b",
            "prompt": "Restyle", "source_object_key": "users/u/inputs/x.png", "width": 1920, "height": 1920},
            2000, 1000, 2048, 2048)
        with unittest.mock.patch.object(provider_module, "urlopen", return_value=Response()) as transport:
            provider.generate(edit, source.getvalue(), source_content_type="image/png")
        request = transport.call_args.args[0]
        self.assertTrue(request.get_header("Content-type").startswith("multipart/form-data; boundary="))
        raw_message = (b"Content-Type: " + request.get_header("Content-type").encode() +
                       b"\r\nMIME-Version: 1.0\r\n\r\n" + request.data)
        message = BytesParser(policy=default).parsebytes(raw_message)
        fields = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
        self.assertIn("input_image_0", fields)
        with Image.open(io.BytesIO(fields["input_image_0"].get_payload(decode=True))) as resized:
            self.assertLess(resized.width, 512)
            self.assertLess(resized.height, 512)
        self.assertIn(b"name=\"prompt\"", request.data)
        self.assertIn(b"name=\"width\"", request.data)
        self.assertIn(b"1920", request.data)

    def test_flux2_rejects_dimensions_outside_cloudflare_range(self):
        with self.assertRaisesRegex(ValueError, "between 256 and 1920"):
            GenerationRequest.from_dict({"operation": "image_to_image", "model": "flux-2-klein-4b",
                "prompt": "Restyle", "source_object_key": "users/u/inputs/x.png", "width": 2048, "height": 2048},
                2000, 1000, 2048, 2048)


if __name__ == "__main__":
    unittest.main()
