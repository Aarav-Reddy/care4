"""Temporary, speaker-controlled voice practice on the local Care4 device."""

from __future__ import annotations

import atexit
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from care4.types import Care4Request, is_loopback_request

LEASE = 24
LIFETIME = 300
MAX_READING = 6 * 16000 * 4
MAX_AUDIO = 30 * 24000 * 4
MAX_COMPARISON = 8 + 2 * MAX_AUDIO
MAX_WORKERS = 2
KINDS = {
    "reading": (b"R", "application/octet-stream", MAX_READING),
    "play": (b"P", "text/plain", 480),
    "compare": (b"C", "text/plain", 480),
}
PURPOSES = {
    b"v3:adult-self:analysis",
    b"v3:adult-self:synthesis",
    b"v3:adult-self:both",
    b"v4:adult-self:extended-synthesis",
    b"v4:adult-self:extended-both",
    b"v5:adult-self:compare-synthesis",
    b"v5:adult-self:compare-both",
    b"v6:adult-self:trial-compare-synthesis",
    b"v6:adult-self:trial-compare-both",
}
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")
Owner = tuple[str, str, str]


class Unavailable(Exception):
    """A local worker is unavailable or returned invalid output."""


def model_trial_enabled() -> bool:
    return os.environ.get("CARE4_VOICE_MODEL_TRIAL") == "1"


def available(request: HttpRequest) -> bool:
    # A reverse proxy must never turn a remote upload into an apparent local reading.
    return (
        os.name == "posix"
        and is_loopback_request(request)
        and request.META.get("wsgi.multiprocess") is False
        and request.META.get("wsgi.multithread") is True
        and not any(
            k == "HTTP_FORWARDED" or k.startswith("HTTP_X_FORWARDED") or k == "HTTP_X_REAL_IP"
            for k in request.META
        )
    )


class Session:
    def __init__(self, owner: Owner, purpose: str) -> None:
        base = Path(settings.BASE_DIR)
        entry = base / "scripts" / "voice_lab_pipe.mjs"
        node = shutil.which("node")
        if not node or entry != entry.resolve() or not entry.is_file():
            raise Unavailable
        env = {"NODE_NO_WARNINGS": "1"}
        if purpose.startswith("trial-compare-"):
            if not model_trial_enabled():
                raise Unavailable
            env["CARE4_VOICE_MODEL_TRIAL"] = "1"
        self.process = subprocess.Popen(  # noqa: S603
            [node, str(entry), purpose],
            cwd=base,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
        self.owner = owner
        self.comparison = purpose.startswith(("compare-", "trial-compare-"))
        self.token = secrets.token_urlsafe(32)
        self.until = time.monotonic() + LIFETIME
        self.lease = time.monotonic() + LEASE
        self.busy = threading.Lock()
        self.stopped = threading.Event()

    def watch(self) -> None:
        while not self.stopped.wait(1):
            with _lock:
                if (
                    time.monotonic() >= min(self.lease, self.until)
                    or self.process.poll() is not None
                ):
                    _close(self)
                    return

    def exchange(self, opcode: bytes, data: bytes) -> tuple[bytes, bytes]:
        proc = self.process
        if proc.stdin is None or proc.stdout is None:
            raise Unavailable
        proc.stdin.write(opcode + len(data).to_bytes(4, "big"))
        proc.stdin.write(data)
        proc.stdin.flush()
        header = proc.stdout.read(5)
        if len(header) != 5:
            raise Unavailable
        kind = header[:1]
        size = int.from_bytes(header[1:], "big")
        limits = {b"A": MAX_AUDIO, b"C": MAX_COMPARISON, b"J": 8192, b"E": 8192}
        if kind not in limits or size > limits[kind]:
            raise Unavailable
        body = proc.stdout.read(size)
        if len(body) != size or (kind == b"A" and (not size or size % 4)):
            raise Unavailable
        if kind == b"C":
            first = int.from_bytes(body[:4], "big")
            second = int.from_bytes(body[4:8], "big")
            if (
                size <= 8
                or size != 8 + first + second
                or any(n > MAX_AUDIO or n % 4 for n in (first, second))
            ):
                raise Unavailable
        return kind, body


_lock = threading.RLock()
_sessions: dict[str, Session] = {}


def _close(item: Session) -> None:
    # Call only under the registry lock. Killing first unblocks a pending pipe read.
    if _sessions.pop(item.token, None) is None:
        return
    item.stopped.set()
    proc = item.process
    # A neural converter can still be running after its Node parent exits.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()
    for pipe in (proc.stdin, proc.stdout):
        if pipe is not None:
            pipe.close()


@atexit.register
def close_workers() -> None:
    with _lock:
        for worker in list(_sessions.values()):
            _close(worker)


def _open(owner: Owner, purpose: str) -> Session | None:
    with _lock:
        if len(_sessions) >= MAX_WORKERS or any(s.owner == owner for s in _sessions.values()):
            return None
        worker = Session(owner, purpose)
        _sessions[worker.token] = worker
        threading.Thread(target=worker.watch, daemon=True).start()
        return worker


def _lookup(request: HttpRequest, owner: Owner) -> Session | None:
    key = request.headers.get("X-Care4-Voice-Tab", "")
    if not TOKEN.fullmatch(key):
        return None
    item = _sessions.get(key)
    if item is None or item.owner != owner:
        return None
    if time.monotonic() >= min(item.lease, item.until):
        _close(item)
        return None
    return item


def _read(request: HttpRequest, content_type: str, maximum: int) -> bytes | None:
    length = request.META.get("CONTENT_LENGTH", "")
    if not re.fullmatch(r"[0-9]{1,7}", str(length)) or request.META.get("HTTP_TRANSFER_ENCODING"):
        return None
    size = int(length)
    if not 0 < size <= maximum or request.content_type != content_type:
        return None
    data = request.read(size + 1)
    return data if len(data) == size else None


@never_cache
@require_GET
def page(request: Care4Request) -> HttpResponse:
    if not request.user.is_authenticated or not available(request) or request.GET:
        raise Http404
    return render(request, "core/private_voice.html", {"voice_model_trial": model_trial_enabled()})


@never_cache
@require_POST
def api(request: Care4Request, action: str) -> HttpResponse:
    if not (
        request.user.is_authenticated
        and request.user.is_active
        and request.session.session_key
        and available(request)
        and not request.GET
        and request.headers.get("Origin") == f"{request.scheme}://{request.get_host()}"
        and request.headers.get("Sec-Fetch-Site") == "same-origin"
    ):
        return HttpResponse(status=403)
    owner = (
        str(request.user.pk),
        request.session.session_key,
        str(getattr(getattr(request, "active_organization", None), "pk", "")),
    )
    if action == "enroll":
        choice = _read(request, "text/plain", max(map(len, PURPOSES)))
        if choice not in PURPOSES or choice is None:
            return HttpResponse(status=400)
        purpose = choice.decode("ascii").rsplit(":", 1)[1]
        if purpose.startswith("trial-compare-") and not model_trial_enabled():
            return HttpResponse(status=403)
        if purpose != "analysis":
            assets = Path(settings.BASE_DIR) / ".care4" / "voice-models"
            if (
                not (assets / "openvoice-v2/checkpoint.pth").is_file()
                or not (assets / "reference-runtime/bin/python").is_file()
            ):
                return JsonResponse({"code": "converter_unavailable"}, status=503)
        try:
            item = _open(owner, purpose)
        except (OSError, Unavailable):
            return HttpResponse(status=503)
        if item is None:
            return HttpResponse(status=409)
        opcode, data = b"B", b""
    else:
        with _lock:
            item = _lookup(request, owner)
            if item is None:
                return HttpResponse(status=403)
            if (action == "compare" and not item.comparison) or (
                action == "play" and item.comparison
            ):
                return HttpResponse(status=403)
            if action in {"withdraw", "heartbeat"}:
                if request.META.get("CONTENT_LENGTH") not in (None, "", "0"):
                    return HttpResponse(status=400)
                if action == "withdraw":
                    _close(item)
                else:
                    item.lease = time.monotonic() + LEASE
                return HttpResponse(status=204)
        if action not in KINDS:
            return HttpResponse(status=404)
        opcode, content_type, maximum = KINDS[action]
        payload = _read(request, content_type, maximum)
        if payload is None:
            return HttpResponse(status=400)
        data = payload

    if not item.busy.acquire(blocking=False):
        return HttpResponse(status=409)
    try:
        kind, result = item.exchange(opcode, data)
        with _lock:
            if _sessions.get(item.token) is not item or time.monotonic() >= min(
                item.until, item.lease
            ):
                _close(item)
                return HttpResponse(status=410)
            if kind == b"E":
                return HttpResponse(status=422)
            if (kind, action) in {(b"A", "play"), (b"C", "compare")}:
                return HttpResponse(result, content_type="application/octet-stream")
            if kind == b"J" and action in {"reading", "enroll"}:
                info: dict[str, Any] = json.loads(result)
                if action == "enroll":
                    info.update(key=item.token, lifetime=LIFETIME)
                return JsonResponse(info)
            raise Unavailable
    except (Unavailable, OSError, ValueError):
        with _lock:
            _close(item)
        return HttpResponse(status=503)
    finally:
        item.busy.release()
