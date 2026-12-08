"""Stream pinned public Qwen weights directly into a compact offline evaluation archive."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import mmap
import os
import re
import shutil
import signal
import stat
import struct
import sys
import tempfile
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit

from scripts.benchmark_qwen_voice import MODEL, REVISION, TEXT_ASSETS, WEIGHTS, unique_keys

MAGIC = b"CARE4Q1\0"
RESERVE = 700 * 1024**2
HEADER_LIMIT = 8 * 1024**2
GROUP = 64
CHUNK = 256 * 1024  # Elements per encoding or dequantization pass.
TALKER = "model.safetensors"
CODEC = "speech_tokenizer/model.safetensors"
PACKED_SHA256 = {
    # Keep both digests so tests can exercise other, independently verified source files.
    TALKER: (
        "180b3b10eb1c9f1b4db7806d5475bae3071c0243c299d49926bab1da3b6946f6",
        "59441c5b2232ad52717736db2ceaba5e0b25b6dca4929a904feb082940560ed3",
    ),
    CODEC: (
        "836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258",
        "6ce8c4840964f69a2a9ee3145e0f53e73e5d26467a5ddc8ba0ad7b6d5deaf51c",
    ),
}
BASE = "https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/" + REVISION + "/"
DTYPES = {
    "F16": (2, "float16"),
    "F32": (4, "float32"),
    "BF16": (2, "bfloat16"),
    "F64": (8, "float64"),
    "BOOL": (1, "bool"),
    "I8": (1, "int8"),
    "U8": (1, "uint8"),
    "I16": (2, "int16"),
    "U16": (2, "uint16"),
    "I32": (4, "int32"),
    "U32": (4, "uint32"),
    "I64": (8, "int64"),
    "U64": (8, "uint64"),
}


def _path(directory: Path, name: str, compact: bool = False) -> Path:
    if name not in (WEIGHTS if compact else {**WEIGHTS, **TEXT_ASSETS}):
        raise ValueError("Unknown Qwen artifact")
    path = directory / (name + ".care4q" if compact else name)
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError("Unexpected Qwen artifact path")
    return path


@contextlib.contextmanager
def _open(path: Path) -> Iterator[BinaryIO]:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("Qwen artifact is not a regular file")
        yield file


def _space(directory: Path, needed: int) -> None:
    if shutil.disk_usage(directory).free < RESERVE + needed:
        raise OSError(
            f"Insufficient storage for compact weights and the {RESERVE // 1024**2} MiB reserve"
        )


def _read(file: BinaryIO, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        part = file.read(size - len(data))
        if not part:
            raise ValueError("Truncated Qwen artifact")
        data.extend(part)
    return bytes(data)


def _layout(header: Any, name: str, source_bytes: int) -> list[dict[str, Any]]:
    if not isinstance(header, dict) or not 1 <= len(header) <= 20000:
        raise ValueError("Invalid safetensors header")
    table = []
    for key, spec in header.items():
        if key == "__metadata__":
            if not isinstance(spec, dict) or any(not isinstance(v, str) for v in spec.values()):
                raise ValueError("Invalid safetensors metadata")
            continue
        if (
            not re.fullmatch(r"[A-Za-z0-9_.-]{1,320}", key)
            or not isinstance(spec, dict)
            or set(spec) != {"dtype", "shape", "data_offsets"}
        ):
            raise ValueError("Invalid tensor entry")
        dtype, shape, offsets = spec["dtype"], spec["shape"], spec["data_offsets"]
        if (
            not isinstance(dtype, str)
            or dtype not in DTYPES
            or not isinstance(shape, list)
            or len(shape) > 8
            or any(type(n) is not int or not 0 <= n <= 2**31 for n in shape)
        ):
            raise ValueError("Invalid tensor type or shape")
        count = math.prod(shape)
        if (
            not isinstance(offsets, list)
            or len(offsets) != 2
            or any(type(v) is not int for v in offsets)
        ):
            raise ValueError("Invalid tensor offsets")
        start, end = offsets
        if not 0 <= start <= end <= source_bytes or end - start != count * DTYPES[dtype][0]:
            raise ValueError("Tensor size disagrees with header")
        bits = 0
        if dtype in {"F16", "BF16", "F32"} and count > 4096 and len(shape) >= 2:
            bits = 4 if name == TALKER else 8
        size = ((count + GROUP - 1) // GROUP) * (4 + GROUP * bits // 8) if bits else end - start
        table.append(
            {
                "name": key,
                "dtype": dtype,
                "shape": shape,
                "bits": bits,
                "source": start,
                "bytes": size,
            }
        )
    table.sort(key=lambda r: (r["source"], math.prod(r["shape"])))
    raw = 0
    packed = len(MAGIC)
    for row in table:
        if row.pop("source") != raw:
            raise ValueError("Tensor data overlaps or has a gap")
        raw += math.prod(row["shape"]) * DTYPES[row["dtype"]][0]
        row["offset"] = packed
        packed += row["bytes"]
    if not table or raw != source_bytes:
        raise ValueError("Incomplete safetensors layout")
    return table


def _encode(source: bytes, dtype: str, bits: int) -> bytes:
    import numpy as np  # type: ignore[import-not-found]

    if dtype == "BF16":
        values = (np.frombuffer(source, dtype="<u2").astype("<u4") << 16).view("<f4")
    else:
        values = np.frombuffer(source, dtype="<f2" if dtype == "F16" else "<f4").astype(
            "<f4", copy=False
        )
    if not np.isfinite(values).all():
        raise ValueError("Non-finite source weights")
    if values.size % GROUP:
        values = np.pad(values, (0, GROUP - values.size % GROUP))
    groups = values.reshape(-1, GROUP)
    limit = 7 if bits == 4 else 127
    scales = np.max(np.abs(groups), axis=1) / limit
    denominator = np.where(scales > 0, scales, np.float32(1))
    codes = np.clip(np.rint(groups / denominator[:, None]), -limit, limit).astype("i1")
    if bits == 4:
        unsigned = (codes + 8).astype("u1")
        data = unsigned[:, ::2] | (unsigned[:, 1::2] << 4)
    else:
        data = codes.view("u1")
    records = np.empty((len(scales), 4 + data.shape[1]), dtype="u1")
    records[:, :4] = scales.astype("<f4", copy=False).view("u1").reshape(-1, 4)
    records[:, 4:] = data
    return bytes(records)


def _json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _index(
    header: dict[str, Any], name: str, header_size: int
) -> tuple[bytes, list[dict[str, Any]]]:
    size, digest = WEIGHTS[name]
    table = _layout(header, name, size - 8 - header_size)
    # Include the exact source tensor layout so readers can derive and validate compact offsets.
    meta = _json(
        {"file": name, "sourceSha256": digest, "sourceHeaderBytes": header_size, "header": header}
    )
    if len(meta) > HEADER_LIMIT:
        raise ValueError("Compact metadata too large")
    return meta, table


def pack_stream(directory: Path, name: str, stream: BinaryIO) -> None:
    """Publish a compact stream only after verifying its original SHA-256."""
    destination = _path(directory, name, True)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    source_size, expected = WEIGHTS[name]
    lead = _read(stream, 8)
    length = struct.unpack("<Q", lead)[0]
    if not 2 <= length <= min(HEADER_LIMIT, source_size - 8):
        raise ValueError("Invalid safetensors header size")
    header_bytes = _read(stream, length)
    header = json.loads(header_bytes, object_pairs_hook=unique_keys)
    meta, table = _index(header, name, length)
    _space(destination.parent, len(MAGIC) + sum(r["bytes"] for r in table) + len(meta) + 40)
    original = hashlib.sha256(lead + header_bytes)
    compact = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".qwen-pack-") as out:

        def write(data: bytes) -> None:
            _space(destination.parent, len(data))
            out.write(data)
            compact.update(data)

        write(MAGIC)
        for row in table:
            remaining = math.prod(row["shape"])
            while remaining:
                n = min(CHUNK, remaining)
                source = _read(stream, n * DTYPES[row["dtype"]][0])
                original.update(source)
                write(_encode(source, row["dtype"], row["bits"]) if row["bits"] else source)
                remaining -= n
        if stream.read(1) or original.hexdigest() != expected:
            raise ValueError("Publisher source SHA-256 verification failed")
        write(meta)
        write(struct.pack("<Q", len(meta)))
        _space(destination.parent, 32)
        out.write(compact.digest())
        out.flush()
        os.fsync(out.fileno())
        os.fchmod(out.fileno(), 0o400)
        try:
            os.link(out.name, destination)
        except FileExistsError:
            verify_compact(directory, name)


def _check(file: BinaryIO, name: str) -> list[dict[str, Any]]:
    size = os.fstat(file.fileno()).st_size
    if not 40 + len(MAGIC) < size <= WEIGHTS[name][0] + HEADER_LIMIT + 48:
        raise ValueError("Invalid compact archive size")
    if _read(file, len(MAGIC)) != MAGIC:
        raise ValueError("Invalid compact archive signature")
    file.seek(-40, os.SEEK_END)
    mlen = struct.unpack("<Q", _read(file, 8))[0]
    digest = _read(file, 32)
    if not 2 <= mlen <= min(HEADER_LIMIT, size - 40 - len(MAGIC)):
        raise ValueError("Invalid compact index length")
    file.seek(-40 - mlen, os.SEEK_END)
    meta = json.loads(_read(file, mlen), object_pairs_hook=unique_keys)
    if (
        not isinstance(meta, dict)
        or set(meta) != {"file", "sourceSha256", "sourceHeaderBytes", "header"}
        or meta["file"] != name
        or meta["sourceSha256"] != WEIGHTS[name][1]
    ):
        raise ValueError("Unexpected source for compact weights")
    hlen = meta["sourceHeaderBytes"]
    if type(hlen) is not int or not 2 <= hlen <= min(HEADER_LIMIT, WEIGHTS[name][0] - 8):
        raise ValueError("Unexpected source header size")
    _, table = _index(meta["header"], name, hlen)
    if len(MAGIC) + sum(r["bytes"] for r in table) + mlen + 40 != size:
        raise ValueError("Invalid packed ranges")
    file.seek(0)
    check = hashlib.sha256()
    remaining = size - 32
    while remaining:
        chunk = _read(file, min(1024**2, remaining))
        check.update(chunk)
        remaining -= len(chunk)
    if check.digest() != digest:
        raise ValueError("Invalid packed-weight checksum")
    check.update(digest)
    original_hash, packed_hash = PACKED_SHA256[name]
    if WEIGHTS[name][1] == original_hash and check.hexdigest() != packed_hash:
        raise ValueError("The packed weights do not match the verified derivative")
    return table


def verify_compact(directory: Path, filename: str) -> None:
    with _open(_path(directory, filename, True)) as f:
        _check(f, filename)


def iter_weights(directory: Path, filename: str) -> Iterator[tuple[str, Any]]:
    """Yield one original-shaped CPU tensor at a time. The mapped archive stays read-only."""
    import numpy as np
    import torch  # type: ignore[import-not-found]

    if sys.byteorder != "little":
        raise ValueError("Compact Qwen inference requires a little-endian CPU")
    with _open(_path(directory, filename, True)) as file:
        rows = _check(file, filename)
        with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as source:
            for row in rows:
                count = math.prod(row["shape"])
                tensor = torch.empty(count, dtype=getattr(torch, DTYPES[row["dtype"]][1]))
                position = row["offset"]
                bits = row["bits"]
                for start in range(0, count, CHUNK):
                    n = min(CHUNK, count - start)
                    if not bits:
                        length = n * DTYPES[row["dtype"]][0]
                        block = bytearray(source[position : position + length])
                        tensor[start : start + n].copy_(torch.frombuffer(block, dtype=tensor.dtype))
                    else:
                        width = 4 + GROUP * bits // 8
                        length = ((n + GROUP - 1) // GROUP) * width
                        records = np.frombuffer(
                            source[position : position + length], dtype="u1"
                        ).reshape(-1, width)
                        scales = records[:, :4].copy().view("<f4")
                        codes = records[:, 4:]
                        if bits == 4:
                            values = np.empty((len(records), GROUP), dtype="i1")
                            values[:, ::2] = (codes & 15).astype("i1") - 8
                            values[:, 1::2] = (codes >> 4).astype("i1") - 8
                        else:
                            values = codes.view("i1")
                        floats = values.astype("<f4") * scales
                        tensor[start : start + n].copy_(torch.from_numpy(floats.reshape(-1)[:n]))
                    position += length
                yield row["name"], tensor.reshape(row["shape"])
                del tensor


class _PublisherRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        url = urlsplit(newurl)
        hosts = {
            "huggingface.co",
            "cdn-lfs.huggingface.co",
            "cdn-lfs.hf.co",
            "cdn-lfs-us-1.hf.co",
            "cdn-lfs-eu-1.hf.co",
            "cas-bridge.xethub.hf.co",
            "us.aws.cdn.hf.co",
            "eu.aws.cdn.hf.co",
        }
        if (
            url.scheme != "https"
            or url.hostname not in hosts
            or url.username
            or url.password
            or url.port not in (None, 443)
        ):
            raise ValueError("Unexpected Qwen publisher redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _text_asset(data: bytes, name: str) -> None:
    size, digest = TEXT_ASSETS[name]
    actual = hashlib.sha1(f"blob {size}\0".encode() + data, usedforsecurity=False).hexdigest()
    if len(data) != size or actual != digest:
        raise ValueError("Qwen tokenizer or configuration hash mismatch")


def _publisher(name: str, interval: tuple[int, int] | None = None) -> Any:
    if name not in WEIGHTS and name not in TEXT_ASSETS:
        raise ValueError("Unknown Qwen publisher file")
    headers = {"Accept-Encoding": "identity"}
    url = BASE + name
    if interval:
        start, end = interval
        headers["Range"] = f"bytes={start}-{end}"
        url += f"?care4_header={start}-{end}"
    # The initial HTTPS publisher URL is fixed. The handler checks every redirect.
    request = urllib.request.Request(url, headers=headers)  # noqa: S310
    return urllib.request.build_opener(_PublisherRedirect()).open(request, timeout=60)


def projected_size(name: str) -> dict[str, Any]:
    """Request only the two exact byte ranges that contain the safetensors header."""
    if name not in WEIGHTS:
        raise ValueError("Unknown Qwen weight file")
    total = WEIGHTS[name][0]

    def read_range(start: int, end: int) -> bytes:
        with _publisher(name, (start, end)) as response:
            if (
                response.status != 206
                or response.headers.get("Content-Range") != f"bytes {start}-{end}/{total}"
                or response.headers.get("Content-Encoding", "identity") != "identity"
            ):
                raise ValueError("Publisher did not provide the exact requested header range")
            return _read(response, end - start + 1)

    length = struct.unpack("<Q", read_range(0, 7))[0]
    if not 2 <= length <= min(HEADER_LIMIT, total - 8):
        raise ValueError("Unexpected Qwen source header length")
    header = json.loads(read_range(8, length + 7), object_pairs_hook=unique_keys)
    meta, rows = _index(header, name, length)
    modes = {"exact": 0, "int4": 0, "int8": 0}
    dtypes: dict[str, int] = {}
    for row in rows:
        modes[{0: "exact", 4: "int4", 8: "int8"}[row["bits"]]] += row["bytes"]
        dtypes[row["dtype"]] = dtypes.get(row["dtype"], 0) + 1
    return {
        "file": name,
        "sourceBytes": total,
        "headerBytesRead": length + 8,
        "tensors": len(rows),
        "dtypeCounts": dtypes,
        "encodedTensorBytes": modes,
        "archiveOverheadBytes": len(MAGIC) + len(meta) + 40,
        "packedBytes": len(MAGIC) + sum(modes.values()) + len(meta) + 40,
    }


def _install(name: str, network: bool) -> None:
    compact = name in WEIGHTS
    target = _path(MODEL, name, compact)
    if target.exists():
        if compact:
            verify_compact(MODEL, name)
        else:
            with _open(target) as file:
                _text_asset(file.read(TEXT_ASSETS[name][0] + 1), name)
        print("Verified", name, flush=True)
        return
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    _space(target.parent, HEADER_LIMIT)
    if network:
        stream = _publisher(name)
    else:
        stream = _open(_path(MODEL, name))
    with stream as reader:
        if compact:
            pack_stream(MODEL, name, reader)
        else:
            data = reader.read(TEXT_ASSETS[name][0] + 1)
            _text_asset(data, name)
            _space(target.parent, len(data))
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".qwen-text-") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
                os.fchmod(out.fileno(), 0o400)
                try:
                    os.link(out.name, target)
                except FileExistsError:
                    with _open(target) as existing:
                        _text_asset(existing.read(TEXT_ASSETS[name][0] + 1), name)
    print("Installed", name, flush=True)


def main() -> None:
    global RESERVE
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--download", action="store_true", help="Fetch only pinned Qwen publisher artifacts"
    )
    mode.add_argument(
        "--pack-local", action="store_true", help="Use already present local source weights"
    )
    mode.add_argument(
        "--sizes",
        action="store_true",
        help="Read only two bounded publisher header ranges per weight file",
    )
    parser.add_argument("--only", choices=("all", "text", "talker", "codec"), default="all")
    parser.add_argument("--reserve-mib", type=int, default=700)
    args = parser.parse_args()
    if not 128 <= args.reserve_mib <= 8192:
        parser.error("Choose a reserve between 128 and 8192 MiB")
    RESERVE = args.reserve_mib * 1024**2
    if args.sizes:
        if args.only == "text":
            parser.error("Only weight files have safetensors headers")
        selected = (
            [TALKER, CODEC] if args.only == "all" else [TALKER if args.only == "talker" else CODEC]
        )
        for name in selected:
            print(json.dumps(projected_size(name), sort_keys=True), flush=True)
        return
    groups = {"text": list(TEXT_ASSETS), "talker": [TALKER], "codec": [CODEC]}
    names = sum(groups.values(), []) if args.only == "all" else groups[args.only]
    for name in names:
        _install(name, args.download)


if __name__ == "__main__":
    # Unwind operator termination so the incomplete compact staging file is removed.
    def stop(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    main()
