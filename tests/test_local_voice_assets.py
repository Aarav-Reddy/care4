"""Access, integrity, and isolated worker policy for the optional public assets."""

from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import RequestFactory, override_settings
from django.urls import reverse

from apps.simulations.local_voice import ASSETS, open_voice_available
from tests.domain_support import Care4DomainTestCase


class LocalVoiceAssetTests(Care4DomainTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.north.synthetic_speech_enabled = True
        self.north.save(update_fields=("synthetic_speech_enabled",))
        self.url = reverse("local_voice_asset", args=("model.onnx",))
        self.content = b"public synthetic test fixture"
        self.file = self.runtime_root / "example.onnx"
        self.file.write_bytes(self.content)
        record = (
            self.file.relative_to(Path(settings.BASE_DIR)).as_posix(),
            len(self.content),
            sha256(self.content).hexdigest(),
        )
        patcher = patch.dict(ASSETS, {"model.onnx": record}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.defaults["HTTP_HOST"] = "127.0.0.1:8000"

    def test_asset_requires_active_candidate_and_loopback_demo(self) -> None:
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.activate_client(self.owner, self.north)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.activate_client(self.candidate, self.north)
        result = self.client.get(self.url)
        self.assertEqual(result.content, self.content)
        self.assertEqual(result["Content-Length"], str(len(self.content)))
        self.assertEqual(result["Content-Type"], "application/octet-stream")
        self.assertEqual(result["Cache-Control"], "private, no-store")
        self.assertNotIn("wasm-unsafe-eval", result["Content-Security-Policy"])
        self.assertEqual(self.client.post(self.url).status_code, 405)
        self.assertEqual(self.client.get(self.url, {"text": "sample"}).status_code, 404)
        self.assertEqual(self.client.get(self.url, REMOTE_ADDR="192.0.2.1").status_code, 404)
        with override_settings(ALLOWED_HOSTS=["example.test"]):
            self.assertEqual(self.client.get(self.url, HTTP_HOST="example.test").status_code, 404)
        with override_settings(CARE4_OPERATIONAL_MODE="TRAINING"):
            self.assertEqual(self.client.get(self.url).status_code, 404)
        with override_settings(CARE4_CUSTOMER_DEMO=True):
            self.assertEqual(self.client.get(self.url).status_code, 404)
        self.north.synthetic_speech_enabled = False
        self.north.save(update_fields=("synthetic_speech_enabled",))
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_missing_changed_and_linked_files_fail_closed(self) -> None:
        self.activate_client(self.candidate, self.north)
        self.file.write_bytes(b"x" * len(self.content))
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.file.unlink()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        other = self.runtime_root / "original"
        other.write_bytes(self.content)
        self.file.symlink_to(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get("/local-voice/unlisted.bin").status_code, 404)

    def test_worker_has_its_own_wasm_policy(self) -> None:
        self.activate_client(self.candidate, self.north)
        with override_settings(BASE_DIR=self.runtime_root):
            worker = self.runtime_root / "static/js/kitten-worker.js"
            worker.parent.mkdir(parents=True)
            worker.write_text("// Synthetic worker fixture.\n", encoding="utf-8")
            response = self.client.get("/local-voice/worker.js")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/javascript")
        policy = response["Content-Security-Policy"]
        self.assertIn("script-src 'self' 'wasm-unsafe-eval'", policy)
        self.assertNotIn("'unsafe-eval'", policy)
        self.assertIn("worker-src 'none'", policy)

    def test_availability_requires_english_and_every_intact_file(self) -> None:
        request = RequestFactory().get("/", HTTP_HOST="127.0.0.1")
        request.user = self.candidate
        request.active_organization = self.north
        _path, size, digest = ASSETS["model.onnx"]
        with (
            override_settings(BASE_DIR=self.runtime_root),
            patch.dict(ASSETS, {"model.onnx": (self.file.name, size, digest)}, clear=True),
        ):
            self.assertFalse(open_voice_available(request, "en"))
            worker = self.runtime_root / "static/js/kitten-worker.js"
            worker.parent.mkdir(parents=True)
            worker.write_text("// Synthetic worker fixture.\n", encoding="utf-8")
            self.assertTrue(open_voice_available(request, "en-US"))
            self.assertFalse(open_voice_available(request, "fr"))
            self.file.write_bytes(b"x" * size)
            self.assertFalse(open_voice_available(request, "en"))
