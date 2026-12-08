"""Opt-in local Chrome test of typed self-voice practice using public synthetic audio."""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.browser_voice_roundtrip import CHROME, ChromeFixtureServer, QuietHandler  # noqa: E402


def run() -> None:
    if sys.argv[1:] not in ([], ["--extended"], ["--compare"], ["--trial"]):
        raise SystemExit("Usage: tests/browser_private_voice.py [--extended | --compare | --trial]")
    trial = sys.argv[1:] == ["--trial"]
    compare = trial or sys.argv[1:] == ["--compare"]
    extended = compare or sys.argv[1:] == ["--extended"]
    if sys.platform != "darwin" or not CHROME.is_file():
        raise SystemExit("This opt-in check requires installed macOS Google Chrome.")
    node = shutil.which("node")
    if not node:
        raise SystemExit("This check requires the local Node runtime.")
    temporary = ROOT / ".care4" / "tmp"
    if temporary != temporary.resolve():
        raise SystemExit("Use a repository-local temporary directory.")
    temporary.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="private-voice-chrome-", dir=temporary) as owned:
        data = Path(owned)
        temp = data / "tmp"
        temp.mkdir(mode=0o700)
        env = {
            "PATH": os.environ.get("PATH", ""),
            "TMPDIR": str(temp),
            "TZ": "UTC",
            "LANG": "en_US.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        with ChromeFixtureServer(("127.0.0.1", 0), QuietHandler) as server:
            os.environ.update(
                CARE4_VOICE_MODEL_TRIAL="1" if trial else "0",
                CARE4_DATA_ROOT=str(data),
                DJANGO_SECRET_KEY=secrets.token_urlsafe(64),
                CARE4_MASTER_KEY_V1=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
                DJANGO_SETTINGS_MODULE="care4.settings.development",
                CARE4_LOOPBACK_PORT=str(server.server_port),
            )
            import django

            django.setup()
            from django.conf import settings
            from django.contrib.staticfiles.handlers import StaticFilesHandler
            from django.core.management import call_command
            from django.core.wsgi import get_wsgi_application
            from django.test import Client

            from apps.core.private_voice import close_workers
            from apps.organizations.models import User

            call_command("migrate", interactive=False, verbosity=0)
            user = User.objects.create_user(username="synthetic-local-browser-fixture")
            client = Client()
            client.force_login(user)
            app = StaticFilesHandler(get_wsgi_application())

            def serve(environ: dict[str, Any], start_response: Any) -> Any:
                # The fixture uses the same threaded, single-process model as Django runserver.
                environ["wsgi.multithread"] = True
                return app(environ, start_response)

            server.set_app(serve)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                fixture = subprocess.run(  # noqa: S603
                    [
                        node,
                        str(ROOT / "tests/js/private-voice-fixture.mjs"),
                        "--browser",
                        *(["--extended"] if extended else []),
                    ],
                    cwd=ROOT,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    check=True,
                    timeout=130,
                )
                config = {
                    "origin": f"http://127.0.0.1:{server.server_port}",
                    "fixtures": json.loads(fixture.stdout),
                    "extended": extended,
                    "compare": compare,
                    "trial": trial,
                    "chrome": str(CHROME),
                    "profile": str(data / "isolated-profile"),
                    "cache": str(data / "cache"),
                    "crash": str(data / "crash"),
                    "cookie": settings.SESSION_COOKIE_NAME,
                    "session": client.session.session_key,
                }
                driver = ROOT / "tests/js/private-voice-chrome-driver.js"
                with subprocess.Popen(  # noqa: S603
                    [node, str(driver)],
                    stdin=subprocess.PIPE,
                    text=True,
                    env=env,
                    cwd=ROOT,
                    start_new_session=True,
                ) as proc:
                    try:
                        proc.communicate(input=json.dumps(config), timeout=300)
                    finally:
                        # Remove any residual browser helpers on error, timeout or interruption.
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    if proc.returncode:
                        raise RuntimeError("The isolated browser check failed.")
            finally:
                close_workers()
                server.shutdown()
                thread.join(timeout=3)


if __name__ == "__main__":
    run()
