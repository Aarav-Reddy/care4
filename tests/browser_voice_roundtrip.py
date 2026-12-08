"""Opt-in macOS Chrome smoke test with a fresh fictional session and synthetic microphone."""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import subprocess  # noqa: S404
import sys
import tempfile
import threading
import wave
from array import array
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

ROOT = Path(__file__).resolve().parents[1]
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


class QuietHandler(WSGIRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass  # The driver records bounded results. Never print session paths or cookies.


class ChromeFixtureServer(ThreadingMixIn, WSGIServer):
    # Chrome opens speculative loopback connections while fetching model assets.
    daemon_threads = True


class ProbePage(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path != "/":
            self.send_error(404)
            return
        body = (
            b"<!doctype html><title>Synthetic microphone diagnostic</title><button>Probe</button>"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Permissions-Policy", "camera=(), microphone=(self)")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


def microphone_fixture(directory: Path, index: int, phrase: str, env: dict[str, str]) -> Path:
    raw = directory / f"source-{index}.aiff"
    pcm = directory / f"pcm-{index}.wav"
    destination = directory / f"microphone-{index}.wav"
    for command in (
        ["/usr/bin/say", "-v", "Samantha", "-r", "150", "-o", str(raw), phrase],
        ["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@44100", "-c", "1", str(raw), str(pcm)],
    ):
        subprocess.run(command, env=env, check=True, timeout=60)  # noqa: S603
    with wave.open(str(pcm)) as source, wave.open(str(destination), "wb") as out:
        audio = source.readframes(source.getnframes())
        signal = array("h")
        signal.frombytes(audio)
        if len(signal) < 4000 or max(abs(sample) for sample in signal) < 300:
            raise RuntimeError("The synthetic microphone fixture has no usable signal.")
        if source.getframerate() != 44100 or source.getnchannels() != 1:
            raise RuntimeError("The synthetic microphone fixture requires mono 44.1 kHz audio.")
        voiced = [index for index, sample in enumerate(signal) if abs(sample) > 300]
        start = max(0, voiced[0] - 2205)
        end = min(len(signal), voiced[-1] + 2205)
        out.setparams(source.getparams())
        out.writeframes(bytes(44100 // 4 * 2))
        out.writeframes(audio[start * 2 : end * 2])
        out.writeframes(bytes(44100 // 4 * 2))
    return destination


def run() -> None:
    if sys.argv[1:] not in ([], ["--virtual-microphone"], ["--native-diagnostic"]):
        raise SystemExit(
            "Usage: browser_voice_roundtrip.py [--virtual-microphone|--native-diagnostic]"
        )
    virtual = "--virtual-microphone" in sys.argv
    sys.path.insert(0, str(ROOT))
    base = ROOT / ".care4"
    if base.is_symlink():
        raise RuntimeError("The fixture requires a repository-local data directory.")
    base.mkdir(mode=0o700, exist_ok=True)
    node = shutil.which("node")
    if not node or not CHROME.is_file() or sys.platform != "darwin":
        raise RuntimeError(
            "This opt-in test requires local macOS Chrome, Node, say, and afconvert."
        )
    public_env = {
        name: os.environ[name] for name in ("HOME", "PATH", "TMPDIR", "LANG") if name in os.environ
    }
    with tempfile.TemporaryDirectory(prefix="voice-roundtrip-", dir=base) as directory:
        data = Path(directory)
        if "--native-diagnostic" in sys.argv:
            raw_audio = microphone_fixture(data, 0, "I understand.", public_env)
            profile_probe = data / "probe-2"
            profile_probe.mkdir(mode=0o700)
            profile_audio = profile_probe / "synthetic.wav"
            shutil.copyfile(raw_audio, profile_audio)
            with ThreadingHTTPServer(("127.0.0.1", 0), ProbePage) as probe:
                thread = threading.Thread(target=probe.serve_forever, daemon=True)
                thread.start()
                try:
                    for index, source in enumerate((None, str(raw_audio), str(profile_audio))):
                        subprocess.run(  # noqa: S603
                            [node, str(ROOT / "tests/js/voice-roundtrip-driver.js")],
                            input=json.dumps(
                                {
                                    "diagnostic": True,
                                    "source": (
                                        "built-in fake source",
                                        "local WAV",
                                        "profile-local WAV",
                                    )[index],
                                    "audio": source,
                                    "chrome": str(CHROME),
                                    "profile": str(data / f"probe-{index}"),
                                    "origin": f"http://127.0.0.1:{probe.server_port}",
                                }
                            ),
                            env=public_env,
                            check=True,
                            text=True,
                            timeout=60,
                        )
                finally:
                    probe.shutdown()
                    thread.join(timeout=2)
            return
        os.environ.update(
            {
                "CARE4_DATA_ROOT": str(data),
                "DJANGO_SECRET_KEY": secrets.token_urlsafe(64),
                "CARE4_MASTER_KEY_V1": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
                "DJANGO_SETTINGS_MODULE": "care4.settings.development",
                "CARE4_OPERATIONAL_MODE": "DEMO",
            }
        )
        with ChromeFixtureServer(("127.0.0.1", 0), QuietHandler) as server:
            os.environ["CARE4_LOOPBACK_PORT"] = str(server.server_port)
            import django

            django.setup()
            from django.conf import settings
            from django.contrib.staticfiles.handlers import StaticFilesHandler
            from django.core.management import call_command
            from django.core.wsgi import get_wsgi_application
            from django.test import Client
            from django.urls import reverse

            from apps.core.demo import demo_uuid, seed_demo
            from apps.organizations.models import User
            from apps.simulations.models import SimulationSession

            call_command("migrate", interactive=False, verbosity=0)
            fixture = seed_demo()
            client = Client()
            client.force_login(User.objects.get(id=demo_uuid("user:care-worker-c201")))
            login = client.session
            login["active_organization_uuid"] = str(demo_uuid("organization:north"))
            login.save()
            session_id = fixture["speech_demo_session_uuid"]
            session = SimulationSession.objects.get(id=session_id)
            initial_count = session.turns.count()
            server.set_app(StaticFilesHandler(get_wsgi_application()))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for index, (phrase, action) in enumerate(
                    (
                        ("I understand.", "ACKNOWLEDGE_CONCERN"),
                        ("What would you like to finish?", "ASK_CLARIFYING_QUESTION"),
                    )
                ):
                    audio = microphone_fixture(data, index, phrase, public_env)
                    config = {
                        "origin": f"http://127.0.0.1:{server.server_port}",
                        "path": reverse("simulations:session", args=[session_id]),
                        "cookieName": settings.SESSION_COOKIE_NAME,
                        "cookieValue": login.session_key,
                        "chrome": str(CHROME),
                        "profile": str(data / f"chrome-{index}"),
                        "audio": str(audio),
                        "virtual": virtual,
                        "phrase": phrase,
                        "action": action,
                        "index": index,
                    }
                    subprocess.run(  # noqa: S603
                        [node, str(ROOT / "tests/js/voice-roundtrip-driver.js")],
                        input=json.dumps(config),
                        text=True,
                        env=public_env,
                        timeout=330,
                        check=True,
                    )
                    if session.turns.count() != initial_count + index + 1:
                        raise RuntimeError("The confirmed action did not save exactly one turn.")
            finally:
                server.shutdown()
                thread.join(timeout=2)
    print(
        "PASS two actual dictation and synthesized reply turns. The temporary fixture was removed."
    )


if __name__ == "__main__":
    run()
