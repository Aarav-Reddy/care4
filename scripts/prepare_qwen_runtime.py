"""Install the inference-only Qwen overlay from publisher-verified Python distributions."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import struct
import subprocess
import sys
import tarfile
import zipfile
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import IO, Any
from urllib.parse import urlparse

from packaging.tags import sys_tags  # type: ignore[import-not-found]
from packaging.utils import parse_wheel_filename  # type: ignore[import-not-found]

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ROOT = ROOT / ".care4/voice-models/qwen-tts-runtime"
LIBS = RUNTIME_ROOT / "libs"
RESERVE = 700 * 1024**2
GROUPS = {
    "core": {
        "qwen-tts": "0.1.1",
        "transformers": "4.57.3",
        "accelerate": "1.12.0",
        "huggingface-hub": "0.36.2",
        "tokenizers": "0.22.2",
        "safetensors": "0.6.2",
        "regex": "2025.11.3",
        "requests": "2.32.5",
        "certifi": "2025.11.12",
        "charset-normalizer": "3.4.4",
        "urllib3": "2.5.0",
        "psutil": "7.1.3",
        "einops": "0.8.1",
    },
    "audio": {
        "librosa": "0.11.0",
        "soundfile": "0.13.1",
        "cffi": "2.0.0",
        "pycparser": "2.23",
        "lazy-loader": "0.4",
        "soxr": "1.0.0",
        "sox": "1.5.0",
        "audioread": "3.1.0",
        "decorator": "5.2.1",
        "msgpack": "1.1.2",
        "pooch": "1.8.2",
        "platformdirs": "4.5.0",
    },
    "numeric": {
        "numba": "0.62.1",
        "llvmlite": "0.45.1",
        "scikit-learn": "1.7.2",
        "threadpoolctl": "3.6.0",
        "onnxruntime": "1.23.2",
        "flatbuffers": "25.9.23",
        "protobuf": "6.33.1",
        "coloredlogs": "15.0.1",
        "humanfriendly": "10.0",
        "standard-aifc": "3.13.0",
        "standard-sunau": "3.13.0",
        "standard-chunk": "3.13.0",
        "audioop-lts": "0.2.2",
    },
}


def limit(n: int = 0) -> None:
    if shutil.disk_usage(RUNTIME_ROOT).free < RESERVE + n:
        raise OSError(f"Insufficient runtime space for the {RESERVE // 1024**2} MiB reserve")


def fetch(url: str, domain: str, maximum: int) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != domain:
        raise ValueError("Invalid package source")
    return subprocess.check_output(
        ["/usr/bin/curl", "-fsS", "--max-time", "120", "--max-filesize", str(maximum), url]
    )


def write_member(name: str, size: int, src: IO[bytes], created: list[Path]) -> None:
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError("Unsafe package member")
    target = LIBS.joinpath(*relative.parts)
    if target.resolve() != target or target.suffix == ".pth":
        raise ValueError("Unsafe package target")
    limit(65536)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with target.open("xb") as dest:
        created.append(target)
        left = size
        while left:
            part = src.read(min(1024**2, left))
            if not part:
                raise ValueError("Incomplete package member")
            limit(len(part) + 65536)
            dest.write(part)
            left -= len(part)


def asset_for(name: str, version: str) -> dict[str, Any]:
    info = json.loads(fetch(f"https://pypi.org/pypi/{name}/{version}/json", "pypi.org", 4000000))
    tags = {tag: i for i, tag in enumerate(sys_tags())}
    wheels = []
    for asset in info["urls"]:
        if asset["filename"].endswith(".whl"):
            allowed = parse_wheel_filename(asset["filename"])[-1].intersection(tags)
            if allowed:
                wheels.append((min(tags[t] for t in allowed), asset["filename"], asset))
    if wheels:
        chosen = min(wheels, key=lambda x: x[:2])[2]
    elif name == "sox":
        chosen = next(item for item in info["urls"] if item["filename"] == "sox-1.5.0.tar.gz")
    else:
        raise ValueError("No compatible wheel for " + name)
    return dict(chosen)


def install(name: str, version: str) -> None:
    chosen = asset_for(name, version)
    stamp = RUNTIME_ROOT / (name + ".installed.json")
    installed = {
        d.metadata["Name"].lower().replace("_", "-"): d.version
        for d in metadata.distributions(path=[str(LIBS)])
    }
    if (
        stamp.is_file()
        and installed.get(name) == version
        and json.loads(stamp.read_bytes())["sha256"] == chosen["digests"]["sha256"]
    ):
        return
    maximum = int(chosen["size"])
    if not 1 <= maximum <= 128 * 1024**2:
        raise ValueError("Distribution exceeds bounded workspace")
    local = RUNTIME_ROOT / chosen["filename"]
    data = (
        local.read_bytes()
        if name == "qwen-tts" and local.is_file()
        else fetch(chosen["url"], "files.pythonhosted.org", maximum)
    )
    if len(data) != maximum or hashlib.sha256(data).hexdigest() != chosen["digests"]["sha256"]:
        raise ValueError("Invalid distribution digest")
    created: list[Path] = []
    try:
        if chosen["filename"].endswith(".whl"):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                files = [item for item in archive.infolist() if not item.is_dir()]
                limit(sum(item.file_size + 16384 for item in files))
                for member in files:
                    dest = PurePosixPath(member.filename)
                    # This overlay is imported explicitly. Startup hooks are unnecessary.
                    if dest.suffix == ".pth":
                        continue
                    if dest.parts[0].endswith(".data"):
                        if len(dest.parts) < 3 or dest.parts[1] not in {"purelib", "platlib"}:
                            continue
                        dest = PurePosixPath(*dest.parts[2:])
                    if (member.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("Unexpected symlink in wheel")
                    with archive.open(member) as src:
                        write_member(str(dest), member.file_size, src, created)
        else:
            # Only the published pure-Python sox package lacks a wheel. Exclude build scripts.
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
                for item in archive:
                    path = PurePosixPath(item.name)
                    if not item.isfile() or len(path.parts) < 2 or path.parts[0] != "sox-1.5.0":
                        continue
                    if path.parts[1] == "sox" and path.suffix == ".py":
                        dest = PurePosixPath(*path.parts[1:])
                    elif path.parts[1:] == ("PKG-INFO",):
                        dest = PurePosixPath("sox-1.5.0.dist-info/METADATA")
                    else:
                        continue
                    source_member = archive.extractfile(item)
                    if source_member is None:
                        raise ValueError("Invalid source archive")
                    with source_member:
                        write_member(str(dest), item.size, source_member, created)
        limit(65536)
        with stamp.open("x") as f:
            created.append(stamp)
            json.dump(
                {
                    "version": version,
                    "file": chosen["filename"],
                    "sha256": chosen["digests"]["sha256"],
                },
                f,
            )
        print(name, version, "ready", flush=True)
    except BaseException:
        for created_file in reversed(created):
            created_file.unlink()
        raise


def measured_wheel(asset: dict[str, Any]) -> tuple[int, int]:
    """Read only the publisher's ZIP directory to estimate installation disk usage."""
    url = asset["url"]
    if not asset["filename"].endswith(".whl") or urlparse(url).hostname != "files.pythonhosted.org":
        raise ValueError("Expected an official wheel")

    def read_range(offset: int, length: int) -> bytes:
        if not 1 <= length <= 12 * 1024**2 or offset < 0 or offset + length > asset["size"]:
            raise ValueError("Invalid wheel metadata range")
        data = subprocess.check_output(
            [
                "/usr/bin/curl",
                "-fsS",
                "--max-time",
                "60",
                "--range",
                f"{offset}-{offset + length - 1}",
                "--max-filesize",
                str(length),
                url,
            ]
        )
        if len(data) != length:
            raise ValueError("Incomplete wheel metadata")
        return data

    tail = read_range(asset["size"] - 22, 22)
    signature, disk, start, count, total, length, offset, comment = struct.unpack("<4s4H2IH", tail)
    if signature != b"PK\x05\x06" or disk or start or count != total or comment:
        raise ValueError("Unsupported wheel directory")
    central = read_range(offset, length)
    cursor = logical = members = 0
    fixed = struct.Struct("<4s6H3I5H2I")
    for _ in range(total):
        fields = fixed.unpack_from(central, cursor)
        if fields[0] != b"PK\x01\x02":
            raise ValueError("Invalid wheel directory")
        k = cursor + fixed.size
        raw_name = central[k : k + fields[10]].decode("utf-8")
        parts = PurePosixPath(raw_name).parts
        if not raw_name.endswith(("/", ".pth")) and (
            not parts[0].endswith(".data") or parts[1] in {"purelib", "platlib"}
        ):
            logical += fields[9]
            members += 1
        cursor = k + sum(fields[10:13])
    if cursor != len(central):
        raise ValueError("Unexpected wheel metadata length")
    return logical, members


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=GROUPS)
    parser.add_argument("--measure", action="store_true")
    parser.add_argument("--reserve-mib", type=int, default=700)
    args = parser.parse_args()
    if not 128 <= args.reserve_mib <= 8192 or RUNTIME_ROOT.resolve() != RUNTIME_ROOT:
        sys.exit("Choose a reserve of 128 to 8192 MiB inside the verified Care4 workspace.")
    RESERVE = args.reserve_mib * 1024**2
    measure = args.measure
    if not measure:
        LIBS.mkdir(mode=0o700, parents=True, exist_ok=True)
    remaining = 0
    for package, release in GROUPS[args.group].items():
        if measure:
            size, count = measured_wheel(asset_for(package, release))
            print(package, size, "unpacked bytes;", count, "files", flush=True)
            remaining += size
        else:
            install(package, release)
    if measure:
        print("Total unpacked bytes:", remaining)
