"""Verify streaming publication and compact tensor restoration using only synthetic weights."""

import hashlib
import io
import json
import struct
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from scripts import qwen_compact_weights as compact

numeric = find_spec("numpy") is not None and find_spec("torch") is not None


def frame(entries):
    header = {}
    payload = bytearray()
    for name, dtype, shape, data in entries:
        start = len(payload)
        payload.extend(data)
        header[name] = {"dtype": dtype, "shape": shape, "data_offsets": [start, len(payload)]}
    meta = json.dumps(header).encode()
    return struct.pack("<Q", len(meta)) + meta + payload


class CompactPublicationTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / ".care4/tmp"
        self.assertEqual(base.resolve(), base)
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=base)))
        self.enterContext(patch.object(compact, "MODEL", self.root))
        observed = compact.shutil.disk_usage(self.root)
        self.enterContext(
            patch.object(
                compact.shutil,
                "disk_usage",
                return_value=observed._replace(free=compact.RESERVE + 16 * 1024**2),
            )
        )
        self.source = frame([("example", "I32", [3], struct.pack("<3i", 1, 2, 3))])
        self.pin(compact.TALKER, self.source)

    def pin(self, name, source):
        self.enterContext(
            patch.dict(compact.WEIGHTS, {name: (len(source), hashlib.sha256(source).hexdigest())})
        )

    def test_bad_source_truncation_and_extra_bytes_publish_nothing(self):
        for source in (self.source[:-1], self.source + b"!", self.source[:-1] + b"!"):
            with self.assertRaises(ValueError):
                compact.pack_stream(self.root, compact.TALKER, io.BytesIO(source))
            self.assertFalse(list(self.root.iterdir()))

    def test_live_space_loss_aborts_and_complete_only_resume_rechecks_bytes(self):
        space = compact.shutil.disk_usage(self.root)
        free = space._replace(free=compact.RESERVE + 1000000)
        full = space._replace(free=compact.RESERVE)
        with (
            patch.object(compact.shutil, "disk_usage", side_effect=[free, free, full]),
            self.assertRaisesRegex(OSError, "reserve"),
        ):
            compact.pack_stream(self.root, compact.TALKER, io.BytesIO(self.source))
        self.assertFalse(list(self.root.iterdir()))
        compact.pack_stream(self.root, compact.TALKER, io.BytesIO(self.source))
        archive = self.root / (compact.TALKER + ".care4q")
        self.assertEqual(archive.stat().st_mode & 0o777, 0o400)
        before = archive.stat()
        # A concurrent publisher that finishes second must verify the winner.
        compact.pack_stream(self.root, compact.TALKER, io.BytesIO(self.source))
        self.assertEqual(before.st_ino, archive.stat().st_ino)
        with patch.object(compact.urllib.request, "build_opener", side_effect=AssertionError):
            compact._install(compact.TALKER, True)
            self.assertEqual(before.st_ino, archive.stat().st_ino)
            archive.chmod(0o600)
            data = bytearray(archive.read_bytes())
            data[len(compact.MAGIC)] ^= 1
            archive.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "checksum"):
                compact._install(compact.TALKER, True)

    def test_rejects_untrusted_paths_redirects_and_overlapping_tensors(self):
        with self.assertRaises(ValueError):
            compact.verify_compact(self.root, "../model.safetensors")
        archive = self.root / (compact.TALKER + ".care4q")
        archive.symlink_to(self.root / "other-file")
        with self.assertRaisesRegex(ValueError, "path"):
            compact.verify_compact(self.root, compact.TALKER)
        handler = compact._PublisherRedirect()
        for url in [
            "http://huggingface.co/t",
            "https://bad.invalid/t",
            "https://reader:@huggingface.co/t",
            "file:///etc/passwd",
        ]:
            with self.assertRaisesRegex(ValueError, "redirect"):
                handler.redirect_request(None, None, 302, "", {}, url)
        header = {
            "a": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
            "b": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
        }
        with self.assertRaisesRegex(ValueError, "overlaps"):
            compact._layout(header, compact.TALKER, 8)

    def test_size_probe_reads_only_exact_header_ranges_and_matches_the_published_size(self):
        intervals = []

        def publisher(name, interval):
            self.assertEqual(name, compact.TALKER)
            start, end = interval
            intervals.append(interval)
            response = io.BytesIO(self.source[start : end + 1])
            response.status = 206
            response.headers = {"Content-Range": f"bytes {start}-{end}/{len(self.source)}"}
            return response

        length = struct.unpack_from("<Q", self.source)[0]
        with patch.object(compact, "_publisher", side_effect=publisher):
            sizes = compact.projected_size(compact.TALKER)
        self.assertEqual(intervals, [(0, 7), (8, 7 + length)])
        self.assertEqual(sizes["headerBytesRead"], length + 8)
        compact.pack_stream(self.root, compact.TALKER, io.BytesIO(self.source))
        self.assertEqual(
            sizes["packedBytes"], (self.root / (compact.TALKER + ".care4q")).stat().st_size
        )
        response = io.BytesIO(self.source)
        response.status = 200
        response.headers = {}
        with (
            patch.object(compact, "_publisher", return_value=response),
            self.assertRaisesRegex(ValueError, "exact requested"),
        ):
            compact.projected_size(compact.TALKER)

    @unittest.skipUnless(numeric, "Needs installed numeric runtime")
    def test_grouped_talker_and_codec_preserve_shapes_and_restore_original_dtypes(self):
        import numpy as np
        import torch

        torch.set_num_threads(1)
        size = compact.CHUNK + 32
        values = np.sin(np.arange(size, dtype="<f4") / 135)
        values[:64] = 0
        matrix = values.reshape(2, -1)
        bf16 = (matrix.view("<u4") >> 16).astype("<u2")
        small = np.array([0, -7, 9], dtype="<f2")
        integer = np.arange(9010, dtype="<i4")
        source = frame(
            [
                ("a.weight", "BF16", list(matrix.shape), bf16.tobytes()),
                ("b.bias", "F16", [3], small.tobytes()),
                ("c.ids", "I32", [2, 4505], integer.tobytes()),
                ("empty", "F32", [0], b""),
            ]
        )
        vals = (bf16.astype("<u4") << 16).view("<f4")
        for name, limit in [(compact.TALKER, 7), (compact.CODEC, 127)]:
            self.pin(name, source)
            compact.pack_stream(self.root, name, io.BytesIO(source))
            loaded = dict(compact.iter_weights(self.root, name))
            self.assertEqual(set(loaded), {"a.weight", "b.bias", "c.ids", "empty"})
            got = loaded["a.weight"]
            self.assertEqual(tuple(got.shape), matrix.shape)
            self.assertEqual(got.dtype, torch.bfloat16)
            self.assertLessEqual(
                float(np.max(np.abs(got.float().numpy() - vals))), 1 / (2 * limit) + 0.004
            )
            self.assertTrue(np.array_equal(loaded["b.bias"].numpy(), small))
            self.assertTrue(np.array_equal(loaded["c.ids"].numpy().reshape(-1), integer))
            self.assertEqual(loaded["empty"].numel(), 0)
            self.assertTrue((self.root / (name + ".care4q")).stat().st_size < len(source))
