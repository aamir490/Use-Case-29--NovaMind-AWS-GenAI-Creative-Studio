import base64
import io
import json
import unittest
from email.parser import BytesParser
from email.policy import default
from unittest.mock import patch

from PIL import Image

from backend.domain.models import GenerationRequest
from backend.providers.cloudflare import CloudflareProvider
from backend.repositories.s3 import S3ObjectStore


class FeatureTests(unittest.TestCase):
    def test_private_preview_and_attachment_have_distinct_signed_headers(self):
        class Client:
            def __init__(self): self.calls = []
            def generate_presigned_url(self, operation, **kwargs):
                self.calls.append((operation, kwargs))
                return "https://signed.example.test/object"
        client = Client()
        store = S3ObjectStore("private-bucket", client=client)
        key = "users/offline/outputs/job/0.png"
        store.presign_preview(key, "offline", 900)
        store.presign_download(key, "offline", 900)
        self.assertNotIn("ResponseContentDisposition", client.calls[0][1]["Params"])
        self.assertEqual(client.calls[1][1]["Params"]["ResponseContentDisposition"],
                         'attachment; filename="0.png"')
        with self.assertRaises(ValueError):
            store.presign_download(key, "another-user", 900)

    def test_prompt_only_and_painted_guide_use_supported_input_image_field(self):
        source = io.BytesIO(); Image.new("RGB", (64, 64), "blue").save(source, format="PNG")
        guide = Image.new("RGB", (64, 64), "black")
        for x in range(8, 16):
            for y in range(8, 16): guide.putpixel((x, y), (255, 255, 255))
        guide_bytes = io.BytesIO(); guide.save(guide_bytes, format="PNG")
        request = GenerationRequest.from_dict({"operation": "image_to_image", "model": "flux-2-klein-4b",
                                               "prompt": "Repaint the subject", "source_object_key": "users/offline/inputs/image.png"},
                                              2000, 1000, 2048, 2048)
        response = json.dumps({"result": {"image": base64.b64encode(source.getvalue()).decode()}}).encode()
        class Response:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self): return response
        provider = CloudflareProvider("https://example.invalid", "offline", "offline-token",
                                      "flux-1", "flux-2", live_inference_enabled=True)
        def sent_image(mock):
            wire = mock.call_args.args[0]
            content_type = wire.get_header("Content-type")
            message = BytesParser(policy=default).parsebytes(b"Content-Type: " + content_type.encode() +
                                                               b"\r\nMIME-Version: 1.0\r\n\r\n" + wire.data)
            fields = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
            self.assertEqual(set(fields), {"prompt", "width", "height", "input_image_0"})
            return fields["input_image_0"].get_payload(decode=True)
        with patch("backend.providers.cloudflare.urlopen", return_value=Response()) as wire:
            provider.generate(request, source.getvalue(), source_content_type="image/png")
            self.assertEqual(sent_image(wire), source.getvalue())
        with patch("backend.providers.cloudflare.urlopen", return_value=Response()) as wire:
            provider.generate(request, source.getvalue(), guide_bytes.getvalue(), "image/png")
            guided = sent_image(wire)
            with Image.open(io.BytesIO(guided)) as image:
                self.assertNotEqual(image.getpixel((10, 10)), (0, 0, 255))
                self.assertEqual(image.getpixel((40, 40))[:3], (0, 0, 255))


if __name__ == "__main__":
    unittest.main()
