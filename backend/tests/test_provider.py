import unittest

from backend.domain.models import GenerationRequest
from backend.providers.mock import MockProvider
from backend.repositories.memory import InMemoryJobStore, InMemoryQueue
from backend.services.generation import GenerationService


class ProviderTests(unittest.TestCase):
    def test_mock_provider_is_deterministic_and_network_free(self):
        request = GenerationRequest.from_dict({
            "operation": "text_to_image",
            "model": "flux-1-schnell",
            "prompt": "a geometric poster",
        }, 2000, 1000, 2048, 2048)
        provider = MockProvider()
        first = provider.generate(request)
        second = provider.generate(request)
        self.assertEqual(first.outputs, second.outputs)
        self.assertEqual(first.provider, "mock")

    def test_idempotency_returns_original_job(self):
        request = GenerationRequest.from_dict({
            "operation": "text_to_image",
            "model": "flux-1-schnell",
            "prompt": "a geometric poster",
        }, 2000, 1000, 2048, 2048)
        service = GenerationService(InMemoryJobStore(), InMemoryQueue(), MockProvider())
        first = service.submit("user-1", request, "same-key")
        second = service.submit("user-1", request, "same-key")
        self.assertEqual(first.job_id, second.job_id)


if __name__ == "__main__":
    unittest.main()
