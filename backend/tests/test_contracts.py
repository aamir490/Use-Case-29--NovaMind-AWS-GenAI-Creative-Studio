import unittest

from backend.domain.models import ContractError, GenerationRequest


class ContractTests(unittest.TestCase):
    def test_text_to_image_contract(self):
        request = GenerationRequest.from_dict({
            "operation": "text_to_image",
            "model": "flux-1-schnell",
            "prompt": "a calm ocean at sunrise",
        }, 2000, 1000, 2048, 2048)
        self.assertEqual(request.model, "flux-1-schnell")

    def test_edit_requires_source(self):
        with self.assertRaises(ContractError):
            GenerationRequest.from_dict({
                "operation": "image_to_image",
                "model": "flux-2-klein-4b",
                "prompt": "edit the sky",
            }, 2000, 1000, 2048, 2048)

    def test_dimensions_are_bounded(self):
        with self.assertRaises(ContractError):
            GenerationRequest.from_dict({
                "operation": "text_to_image",
                "model": "flux-1-schnell",
                "prompt": "test",
                "width": 4096,
            }, 2000, 1000, 2048, 2048)

    def test_object_keys_are_user_scoped(self):
        from backend.providers.mock import MockProvider
        from backend.repositories.memory import InMemoryJobStore, InMemoryQueue
        from backend.services.generation import GenerationService

        request = GenerationRequest.from_dict({
            "operation": "image_to_image",
            "model": "flux-2-klein-4b",
            "prompt": "edit the sky",
            "source_object_key": "users/other/inputs/source.png",
        }, 2000, 1000, 2048, 2048)
        service = GenerationService(InMemoryJobStore(), InMemoryQueue(), MockProvider())
        with self.assertRaises(ContractError):
            service.submit("user-1", request, "key-1")


if __name__ == "__main__":
    unittest.main()
