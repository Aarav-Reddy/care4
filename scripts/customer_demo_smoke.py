#!/usr/bin/env python3
"""Real loopback smoke for the isolated synthetic customer demo."""

from __future__ import annotations

import argparse
import http.cookiejar
import os
import re
import stat
import sys
import urllib.parse
import urllib.request
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).absolute().parent.parent
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from care4.safe_files import SafeFileError, read_bounded_regular_file  # noqa: E402

EXPECTED_DATA_ROOT = REPOSITORY_ROOT / ".care4" / "customer-demo"
CSRF_PATTERN = re.compile(
    rb'name=["\']csrfmiddlewaretoken["\'][^>]*value=["\']([^"\']+)["\']'
)


def _port(value: str) -> int:
    try:
        parsed = int(value, 10)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("port must be an integer") from exc
    if not 1 <= parsed <= 65_535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return parsed


def _credentials() -> tuple[str, str]:
    configured = os.environ.get("CARE4_DATA_ROOT")
    data_root = Path(configured).absolute() if configured else EXPECTED_DATA_ROOT
    if data_root != EXPECTED_DATA_ROOT:
        raise RuntimeError("customer smoke requires the dedicated customer-demo data root")
    destination = data_root / "customer-demo-credentials.txt"
    metadata = destination.lstat()
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or (os.name != "nt" and stat.S_IMODE(metadata.st_mode) & 0o077)
        or metadata.st_size > 4_096
    ):
        raise RuntimeError("customer credentials are missing, unsafe, or oversized")
    try:
        decoded = read_bounded_regular_file(
            trusted_root=data_root,
            relative_path=destination.name,
            maximum_bytes=4_096,
            purpose="Customer-demo credentials",
            allow_empty=False,
        ).decode("utf-8", errors="strict")
    except (SafeFileError, UnicodeError) as exc:
        raise RuntimeError("customer credentials are unavailable or unsafe") from exc
    values: dict[str, str] = {}
    for line in decoded.splitlines():
        key, separator, value = line.partition("=")
        if not separator or key not in {"username", "password"} or key in values or not value:
            raise RuntimeError("customer credentials are malformed")
        values[key] = value
    if set(values) != {"username", "password"}:
        raise RuntimeError("customer credentials are incomplete")
    return values["username"], values["password"]


def _csrf(html: bytes) -> str:
    match = CSRF_PATTERN.search(html)
    if match is None:
        raise RuntimeError("a required CSRF form token was unavailable")
    return match.group(1).decode("ascii", errors="strict")


class CustomerDemoClient:
    def __init__(self, port: int):
        self.origin = f"http://127.0.0.1:{port}"
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )

    def get(self, path: str) -> bytes:
        request = urllib.request.Request(  # noqa: S310  # nosec B310
            f"{self.origin}{path}",
            headers={"User-Agent": "Care4-Customer-Demo-Smoke/1.0"},
            method="GET",
        )
        with self.opener.open(request, timeout=5) as response:  # noqa: S310  # nosec B310
            if response.status != 200:
                raise RuntimeError("a customer-demo GET returned a non-success status")
            return bytes(response.read(1_000_001))

    def post_form(self, path: str, values: dict[str, str], *, referer: str) -> bytes:
        body = urllib.parse.urlencode(values).encode("ascii")
        request = urllib.request.Request(  # noqa: S310  # nosec B310
            f"{self.origin}{path}",
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": self.origin,
                "Referer": f"{self.origin}{referer}",
                "User-Agent": "Care4-Customer-Demo-Smoke/1.0",
            },
            method="POST",
        )
        with self.opener.open(request, timeout=8) as response:  # noqa: S310  # nosec B310
            if response.status != 200:
                raise RuntimeError("a customer-demo form did not complete")
            return bytes(response.read(1_000_001))

    def post_audio(self, csrf_token: str) -> bytes:
        boundary = "Care4SyntheticCustomerSmokeBoundary"
        fields = {
            "csrfmiddlewaretoken": csrf_token,
            "declared_duration_seconds": "4",
            "disclosure_visible": "on",
            "subject_willing": "on",
            "context_appropriate": "on",
            "third_parties_authorized": "on",
            "no_provocation": "on",
        }
        chunks: list[bytes] = []
        for name, value in fields.items():
            chunks.extend(
                (
                    f"--{boundary}\r\n".encode("ascii"),
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii"),
                    value.encode("ascii"),
                    b"\r\n",
                )
            )
        chunks.extend(
            (
                f"--{boundary}\r\n".encode("ascii"),
                b'Content-Disposition: form-data; name="media"; filename="synthetic.ogg"\r\n',
                b"Content-Type: audio/ogg\r\n\r\n",
                b"OggS" + (b"CARE4-SYNTHETIC-AUDIO" * 3),
                b"\r\n",
                f"--{boundary}--\r\n".encode("ascii"),
            )
        )
        request = urllib.request.Request(  # noqa: S310  # nosec B310
            f"{self.origin}/customer-demo/audio/",
            data=b"".join(chunks),
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Origin": self.origin,
                "Referer": f"{self.origin}/customer-demo/audio/",
                "User-Agent": "Care4-Customer-Demo-Smoke/1.0",
            },
            method="POST",
        )
        with self.opener.open(request, timeout=8) as response:  # noqa: S310  # nosec B310
            if response.status != 200:
                raise RuntimeError("the synthetic audio smoke upload did not complete")
            return bytes(response.read(1_000_001))


def run(port: int) -> None:
    username, password = _credentials()
    client = CustomerDemoClient(port)
    login = client.get("/sign-in/?next=/customer-demo/")
    hub = client.post_form(
        "/sign-in/",
        {
            "csrfmiddlewaretoken": _csrf(login),
            "username": username,
            "password": password,
            "next": "/customer-demo/",
        },
        referer="/sign-in/?next=/customer-demo/",
    )
    if b"Sample intake survey" not in hub or b"Demo payment preview" not in hub:
        raise RuntimeError("authenticated customer hub content is incomplete")

    intake = client.get("/customer-demo/intake/")
    if b"Fictional D-101 usually starts the morning" not in intake:
        raise RuntimeError("sample survey content is unavailable")

    audio = client.get("/customer-demo/audio/")
    if b"Synthetic audio sample stored" in audio:
        audio = client.post_form(
            "/customer-demo/audio/delete/",
            {"csrfmiddlewaretoken": _csrf(audio)},
            referer="/customer-demo/audio/",
        )
    if b"Synthetic/non-personal demonstration audio only" not in audio:
        raise RuntimeError("synthetic audio disclosure or upload route is unavailable")
    stored = client.post_audio(_csrf(audio))
    if b"Synthetic audio sample stored" not in stored:
        raise RuntimeError("encrypted synthetic audio was not confirmed")
    restored = client.post_form(
        "/customer-demo/audio/delete/",
        {"csrfmiddlewaretoken": _csrf(stored)},
        referer="/customer-demo/audio/",
    )
    if b"Synthetic/non-personal demonstration audio only" not in restored:
        raise RuntimeError("synthetic audio deletion did not restore the upload route")

    payment = client.get("/customer-demo/payment/")
    if b"LOCAL DEMO" not in payment or b"$0.00" not in payment:
        raise RuntimeError("truthful no-charge plan preview is unavailable")
    confirmed = client.post_form(
        "/customer-demo/payment/",
        {"csrfmiddlewaretoken": _csrf(payment), "confirm_no_charge": "on"},
        referer="/customer-demo/payment/",
    )
    if b"No charge, payment transaction, subscription, or invoice was created" not in confirmed:
        raise RuntimeError("session-only plan confirmation is unavailable")

    signed_out = client.post_form(
        "/sign-out/",
        {"csrfmiddlewaretoken": _csrf(confirmed)},
        referer="/customer-demo/payment/",
    )
    if b"Sign in to the Care4 customer demo" not in signed_out:
        raise RuntimeError("customer sign-out did not return to local sign-in")
    relogin_page = client.get("/sign-in/?next=/customer-demo/")
    relogged = client.post_form(
        "/sign-in/",
        {
            "csrfmiddlewaretoken": _csrf(relogin_page),
            "username": username,
            "password": password,
            "next": "/customer-demo/",
        },
        referer="/sign-in/?next=/customer-demo/",
    )
    if b"Try the Care4 customer experience" not in relogged:
        raise RuntimeError("customer relogin did not return to the customer hub")
    print(
        "PASS customer_demo_live_http: login, intake, encrypted audio, deletion, "
        "payment preview, sign-out, and relogin"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=_port, default=8010)
    arguments = parser.parse_args()
    try:
        run(arguments.port)
    except Exception as exc:
        print(f"FAIL customer_demo_live_http: {type(exc).__name__}; no secret output retained")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
