"""Exercise self-voice through Care4's normal authenticated URLs."""

from __future__ import annotations

import io
import shutil
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import patch

from django.conf import settings
from django.http import HttpResponse
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from apps.core import private_voice
from apps.organizations.models import User
from care4.types import Care4Request

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse


class PrivateVoiceRouteTests(TestCase):
    speaker: User
    other: User

    @classmethod
    def setUpTestData(cls) -> None:
        cls.speaker = User.objects.create_user(username="synthetic-speaker")
        cls.other = User.objects.create_user(username="other-synthetic-speaker")

    def setUp(self) -> None:
        local: dict[str, Any] = {
            "HTTP_HOST": "127.0.0.1:8000",
            "wsgi.multithread": True,
            "wsgi.multiprocess": False,
        }
        self.client = Client(enforce_csrf_checks=True, **local)
        self.client.force_login(self.speaker)
        self.addCleanup(private_voice.close_workers)

    def page(self) -> _MonkeyPatchedWSGIResponse:
        return self.client.get(reverse("private_voice"))

    def post(
        self,
        action: str,
        data: str | bytes = "",
        key: str = "",
        content_type: str = "text/plain",
        **headers: str,
    ) -> _MonkeyPatchedWSGIResponse:
        options: dict[str, Any] = {
            "HTTP_ORIGIN": "http://127.0.0.1:8000",
            "HTTP_SEC_FETCH_SITE": "same-origin",
            "HTTP_X_CSRFTOKEN": self.client.cookies["csrftoken"].value,
            "HTTP_X_CARE4_VOICE_TAB": key,
            **headers,
        }
        return self.client.post(
            reverse("private_voice_api", args=(action,)),
            data=data,
            content_type=content_type,
            **options,
        )

    def test_page_permits_local_microphone_and_requires_signed_in_local_device(self) -> None:
        page = self.page()
        self.assertContains(page, reverse("private_voice"))
        self.assertContains(page, "My voice")
        self.assertContains(page, "voice-text")
        self.assertIn("microphone=(self)", page["Permissions-Policy"])
        self.assertIn("no-store", page["Cache-Control"])
        denied: tuple[dict[str, Any], ...] = (
            {"REMOTE_ADDR": "192.0.2.1"},
            {"HTTP_X_FORWARDED_FOR": "192.0.2.3"},
            {"wsgi.multiprocess": True},
            {"wsgi.multithread": False},
        )
        for changes in denied:
            response = self.client.get(reverse("private_voice"), **changes)
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("microphone=(self)", response["Permissions-Policy"])
        self.client.logout()
        self.assertEqual(self.page().status_code, 404)

    def test_consent_checks_happen_before_model_startup(self) -> None:
        self.page()
        with patch.object(private_voice, "_open") as factory:
            for bad in (
                "both",
                "v1:adult-self:both",
                "v2:adult-self:analysis",
                "v2:adult-self:both",
                "v3:adult-self:other",
                "v3:adult-self:extended-both",
                "v4:adult-self:extended-analysis",
                "v4:adult-self:both",
                "v4:adult-self:compare-both",
                "v5:adult-self:compare-analysis",
                "v5:adult-self:extended-both",
                "x" * 34,
            ):
                self.assertEqual(self.post("enroll", bad).status_code, 400)
            for change in (
                {"HTTP_ORIGIN": "https://different.invalid"},
                {"HTTP_SEC_FETCH_SITE": "cross-site"},
                {"HTTP_X_CSRFTOKEN": ""},
            ):
                self.assertEqual(
                    self.post("enroll", "v3:adult-self:both", **change).status_code, 403
                )
            self.assertEqual(self.post("reading", "hello").status_code, 403)
            factory.assert_not_called()

    def test_missing_learned_converter_returns_a_setup_error_before_recording(self) -> None:
        self.page()
        with (
            override_settings(BASE_DIR=Path(settings.BASE_DIR) / "tests"),
            patch.object(private_voice, "_open") as start,
        ):
            for scope in (
                "v3:adult-self:both",
                "v4:adult-self:extended-synthesis",
                "v5:adult-self:compare-synthesis",
            ):
                result = self.post("enroll", scope)
                self.assertEqual(result.status_code, 503)
                self.assertEqual(result.json(), {"code": "converter_unavailable"})
                self.assertNotIn("key", result.json())
        start.assert_not_called()

    def test_real_worker_challenges_for_two_distinct_readings_and_withdraws(self) -> None:
        self.page()
        start = self.post("enroll", "v3:adult-self:analysis")
        self.assertEqual(start.status_code, 200)
        first = start.json()
        key = first["key"]
        self.assertEqual((first["reading"], first["total"]), (1, 2))
        self.assertEqual(self.post("heartbeat", key="different").status_code, 403)
        self.assertEqual(self.post("enroll", "v3:adult-self:synthesis").status_code, 409)
        self.assertEqual(self.post("play", "Another line.", key=key).status_code, 422)
        read = dict(key=key, content_type="application/octet-stream")
        self.assertEqual(
            self.post("reading", b"x" * (private_voice.MAX_READING + 4), **read).status_code, 400
        )
        self.assertEqual(
            self.post("reading", struct.pack("<f", float("nan")) * 2000, **read).status_code, 422
        )
        second = self.post("reading", bytes(8000), **read)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["reading"], 2)
        self.assertNotEqual(first["prompt"], second.json()["prompt"])
        self.assertEqual(self.post("withdraw", key=key).status_code, 204)
        self.assertEqual(self.post("heartbeat", key=key).status_code, 403)
        self.assertFalse(private_voice._sessions)

    def test_owner_and_login_session_bind_the_tab_key_and_lease_expires(self) -> None:
        self.page()
        key = self.post("enroll", "v3:adult-self:synthesis").json()["key"]
        for user in (self.other, self.speaker):
            self.client.force_login(user)
            self.page()
            self.assertEqual(self.post("withdraw", key=key).status_code, 403)
        with private_voice._lock:
            item = private_voice._sessions[key]
            item.lease = time.monotonic() - 1
        self.assertTrue(item.stopped.wait(3))
        self.assertIsNotNone(item.process.wait(timeout=2))
        self.assertFalse(private_voice._sessions)

    def test_fitted_voice_plays_new_text_through_the_authenticated_app(self) -> None:
        self.assert_practice_roundtrip(extended=False)

    def test_optional_six_readings_fit_a_voice_through_the_authenticated_app(self) -> None:
        self.assert_practice_roundtrip(extended=True)

    def test_comparison_requires_separate_permission_before_readings(self) -> None:
        self.page()
        for purpose in ("v3:adult-self:synthesis", "v4:adult-self:extended-both"):
            key = self.post("enroll", purpose).json()["key"]
            self.assertEqual(self.post("compare", "I can wait.", key=key).status_code, 403)
            self.assertEqual(self.post("withdraw", key=key).status_code, 204)
        key = self.post("enroll", "v5:adult-self:compare-synthesis").json()["key"]
        self.assertEqual(self.post("play", "I can wait.", key=key).status_code, 403)
        self.assertEqual(self.post("compare", "I can wait.", key=key).status_code, 422)
        self.assertEqual(self.post("withdraw", key=key).status_code, 204)

    def test_experimental_comparison_requires_operator_and_speaker_permission(self) -> None:
        with patch.dict("os.environ", {"CARE4_VOICE_MODEL_TRIAL": "0"}):
            self.assertNotContains(self.page(), 'id="voice-trial"')
            with patch.object(private_voice, "_open") as start:
                self.assertEqual(
                    self.post("enroll", "v6:adult-self:trial-compare-both").status_code, 403
                )
                start.assert_not_called()
        with patch.dict("os.environ", {"CARE4_VOICE_MODEL_TRIAL": "1"}):
            self.assertContains(self.page(), 'id="voice-trial"')
            for scope in (
                "v5:adult-self:trial-compare-both",
                "v6:adult-self:compare-synthesis",
                "v6:adult-self:trial-compare-analysis",
            ):
                self.assertEqual(self.post("enroll", scope).status_code, 400)
            key = self.post("enroll", "v6:adult-self:trial-compare-synthesis").json()["key"]
            self.assertEqual(self.post("play", "A new line.", key=key).status_code, 403)
            self.assertEqual(self.post("withdraw", key=key).status_code, 204)

    def test_worker_receives_only_the_selected_trial_switch(self) -> None:
        with (
            patch.dict("os.environ", {"CARE4_VOICE_MODEL_TRIAL": "1", "UNRELATED_FLAG": "1"}),
            patch("apps.core.private_voice.subprocess.Popen") as launch,
        ):
            for scope in ("compare-synthesis", "trial-compare-synthesis"):
                private_voice.Session(("test", "test", ""), scope)
                env = {"NODE_NO_WARNINGS": "1"}
                if scope.startswith("trial-"):
                    env["CARE4_VOICE_MODEL_TRIAL"] = "1"
                self.assertEqual(launch.call_args.kwargs["env"], env)

    def test_invalid_paired_pcm_lengths_fail_closed(self) -> None:
        with patch("apps.core.private_voice.subprocess.Popen") as launch:
            session = private_voice.Session(("test", "test", ""), "compare-synthesis")
            process = launch.return_value
            process.stdin = io.BytesIO()
            for data in (
                b"",
                bytes(8),
                struct.pack(">II", 4, 4) + bytes(4),
                struct.pack(">II", 3, 0) + bytes(3),
                struct.pack(">II", 0, private_voice.MAX_AUDIO + 4),
            ):
                process.stdout = io.BytesIO(b"C" + len(data).to_bytes(4, "big") + data)
                with self.assertRaises(private_voice.Unavailable):
                    session.exchange(b"C", b"Say hello.")
            data = struct.pack(">II", 4, 0) + struct.pack("<f", 0.5)
            process.stdout = io.BytesIO(b"C" + len(data).to_bytes(4, "big") + data)
            self.assertEqual(session.exchange(b"C", b"Say hello."), (b"C", data))

    def test_same_sentence_plays_with_two_private_fits(self) -> None:
        self.assert_practice_roundtrip(extended=True, compare=True)

    def assert_practice_roundtrip(self, *, extended: bool, compare: bool = False) -> None:
        # All samples come from a public synthetic voice and stay in process memory.
        node = shutil.which("node")
        if not node:
            self.skipTest("Missing installed Node runtime")
        root = Path(settings.BASE_DIR)
        if not (root / ".care4/voice-models/reference-runtime/bin/python").is_file():
            self.skipTest("Missing installed OpenVoice reference runtime")
        run = subprocess.run(  # noqa: S603
            [
                node,
                str(root / "tests/js/private-voice-fixture.mjs"),
                *(["--extended"] if extended else []),
            ],
            cwd=root,
            env={},
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=130,
            check=True,
        )
        self.page()
        scope = "v4:adult-self:extended-both" if extended else "v3:adult-self:both"
        if compare:
            scope = "v5:adult-self:compare-both"
        total = 6 if extended else 2
        start = self.post("enroll", scope).json()
        self.assertEqual(start["total"], total)
        prompts = {start["prompt"]}
        key = start["key"]
        # The browser renews its lease during long calibration. Exercise the same view.
        beat = cast(
            Care4Request,
            RequestFactory().post(
                reverse("private_voice_api", args=("heartbeat",)),
                data="",
                content_type="text/plain",
                HTTP_HOST="127.0.0.1:8000",
                HTTP_ORIGIN="http://127.0.0.1:8000",
                HTTP_SEC_FETCH_SITE="same-origin",
                HTTP_X_CARE4_VOICE_TAB=key,
            ),
        )
        beat.META.update({"wsgi.multithread": True, "wsgi.multiprocess": False})
        beat.user = self.speaker
        beat.session = self.client.session
        stop = threading.Event()

        def renew() -> None:
            while not stop.wait(4):
                if private_voice.api(beat, "heartbeat").status_code != 204:
                    return

        timer = threading.Thread(target=renew, daemon=True)
        timer.start()
        try:
            offset = 0
            for index in range(total):
                size = int.from_bytes(run.stdout[offset : offset + 4], "big")
                self.assertTrue(7680 <= size <= private_voice.MAX_READING)
                offset += 4
                read = self.post(
                    "reading",
                    run.stdout[offset : offset + size],
                    key=key,
                    content_type="application/octet-stream",
                )
                self.assertEqual(read.status_code, 200)
                offset += size
                info = read.json()
                if index + 1 < total:
                    self.assertNotIn(info["prompt"], prompts)
                    prompts.add(info["prompt"])
                    self.assertEqual(info["total"], total)
                    self.assertEqual(info["reading"], index + 2)
                    if index == 1:
                        self.assertEqual(
                            self.post(
                                "compare" if compare else "play", "A new sentence.", key=key
                            ).status_code,
                            422,
                        )
                else:
                    self.assertTrue(info["canPlay"], str(info["analysis"]["reason"]))
                    if extended:
                        self.assertEqual(info["enrollment"]["submitted"], 6)
                        self.assertTrue(
                            3 <= info["enrollment"]["used"] <= info["enrollment"]["verified"] <= 6
                        )
                    else:
                        self.assertNotIn("enrollment", info)
                    if compare:
                        self.assertEqual(info["comparison"], {"two": True, "six": True})
                    else:
                        self.assertNotIn("comparison", info)
                    reference = info["analysis"]["reference"]
                    status = reference["status"]
                    if (root / ".care4/voice-models/commonaccent/classifier.ckpt").is_file():
                        self.assertIn(status, ("match", "uncertain"), reference["reason"])
                        self.assertEqual(reference["readings"], 2)
                    else:
                        self.assertEqual(status, "unavailable")
                    self.assertEqual(
                        {f["id"] for f in info["analysis"]["features"]}, {"bath", "rhoticity"}
                    )
            self.assertEqual(offset, len(run.stdout))
            action = "compare" if compare else "play"
            result = self.post(action, "Bring the green blanket tomorrow.", key=key)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result["Content-Type"], "application/octet-stream")
            self.assertIn("no-store", result["Cache-Control"])
            clips = [result.content]
            if compare:
                first, second = struct.unpack_from(">II", result.content)
                self.assertEqual(len(result.content), 8 + first + second)
                clips = [result.content[8 : 8 + first], result.content[8 + first :]]
                self.assertNotEqual(clips[0], clips[1])
            for clip in clips:
                self.assertTrue(24000 < len(clip) <= private_voice.MAX_AUDIO)
                self.assertGreater(max(abs(v[0]) for v in struct.iter_unpack("<f", clip)), 0.01)
            self.assertEqual(self.post(action, "9" * 126, key=key).status_code, 422)
            self.assertEqual(self.post("withdraw", key=key).status_code, 204)
            self.assertEqual(
                self.post(action, "Bring the green blanket tomorrow.", key=key).status_code, 403
            )
        finally:
            stop.set()
            timer.join(timeout=2)

    def test_withdrawing_during_playback_discards_the_pending_result(self) -> None:
        self.page()
        key = self.post("enroll", "v3:adult-self:synthesis").json()["key"]
        with private_voice._lock:
            session = private_voice._sessions[key]
        pending = threading.Event()
        release = threading.Event()

        def slow_result(opcode: bytes, data: bytes) -> tuple[bytes, bytes]:
            pending.set()
            if not release.wait(4):
                raise TimeoutError
            return b"A", bytes(4000)

        req = cast(
            Care4Request,
            RequestFactory().post(
                reverse("private_voice_api", args=("play",)),
                data="A new sentence.",
                content_type="text/plain",
                HTTP_HOST="127.0.0.1:8000",
                HTTP_ORIGIN="http://127.0.0.1:8000",
                HTTP_SEC_FETCH_SITE="same-origin",
                HTTP_X_CARE4_VOICE_TAB=key,
            ),
        )
        req.META.update({"wsgi.multithread": True, "wsgi.multiprocess": False})
        req.user = self.speaker
        req.session = self.client.session
        results: list[HttpResponse] = []
        with patch.object(session, "exchange", side_effect=slow_result):
            thread = threading.Thread(target=lambda: results.append(private_voice.api(req, "play")))
            thread.start()
            try:
                self.assertTrue(pending.wait(3))
                self.assertEqual(self.post("withdraw", key=key).status_code, 204)
                self.assertIsNotNone(session.process.poll())
            finally:
                release.set()
                thread.join(timeout=3)
        self.assertEqual([r.status_code for r in results], [410])
        self.assertEqual(results[0].content, b"")
