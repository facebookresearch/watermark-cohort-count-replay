# Copyright (c) Meta Platforms, Inc. and affiliates.
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Portable tests for the complete recorded replay."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar, TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from . import replay
else:
    import replay


class RecordedTest(unittest.TestCase):
    packaged_root: ClassVar[Path | None] = None

    def setUp(self) -> None:
        origin = self.packaged_root or Path(__file__).absolute().parent
        self.pin = replay.sha256((origin / replay.MANIFEST).read_bytes())
        manifest, self.files = replay.snapshot(origin, self.pin)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, blob in {**self.files, replay.MANIFEST: manifest}.items():
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(blob)
            p.chmod(0o644)

    def repin(self, name: str, data: object) -> str:
        blob = json.dumps(data).encode()
        (self.root / name).write_bytes(blob)
        m = self.root / replay.MANIFEST
        doc = replay.decode(m.read_bytes())
        for row in doc["files"]:
            if row["path"] == name:
                row.update(bytes=len(blob), sha256=replay.sha256(blob))
        data_bytes = replay.canonical(doc)
        m.write_bytes(data_bytes)
        return replay.sha256(data_bytes)

    def test_replay_and_repeat(self) -> None:
        expected = replay.decode(self.files[replay.REFERENCE])
        for _ in range(2):
            self.assertEqual(
                replay.run(self.root, self.pin, "replay")["totals"], expected
            )
        self.assertEqual(replay.snapshot(self.root, self.pin)[1], self.files)

    def test_repinned_count_fails_scientific_comparison(self) -> None:
        data = replay.decode(self.files[replay.OBSERVATIONS])
        data["rows"][0] = [n - 1 for n in data["rows"][0]]
        data["rows"].sort()
        pin = self.repin(replay.OBSERVATIONS, data)
        self.assertEqual(
            replay.run(self.root, pin, "verify")["files"], len(replay.FILES) + 1
        )
        with self.assertRaisesRegex(ValueError, "counts differ"):
            replay.run(self.root, pin, "replay")

    def test_reference_is_not_input_to_compute(self) -> None:
        obs = self.files[replay.OBSERVATIONS]
        before = replay.compute(obs)
        other = replay.decode(self.files[replay.REFERENCE])
        other["cohort_sizes"][0] += 1
        pin = self.repin(replay.REFERENCE, other)
        self.assertEqual(replay.compute(obs), before)
        with self.assertRaisesRegex(ValueError, "counts differ"):
            replay.run(self.root, pin, "replay")

    def test_bad_schema_and_denominator(self) -> None:
        for replacement, error in (
            (True, "invalid recorded count"),
            (-1, "invalid recorded count"),
            (0, "inconsistent"),
        ):
            data = replay.decode(self.files[replay.OBSERVATIONS])
            data["rows"][0][0] = replacement
            with self.subTest(replacement=replacement), self.assertRaisesRegex(
                ValueError, error
            ):
                replay.compute(json.dumps(data).encode())
        data = replay.decode(self.files[replay.OBSERVATIONS])
        data["rows"].pop()
        with self.assertRaisesRegex(ValueError, "cardinality"):
            replay.compute(json.dumps(data).encode())

    def test_wrong_pin_and_tampered_bytes(self) -> None:
        with self.assertRaisesRegex(ValueError, "trusted manifest pin"):
            replay.snapshot(self.root, "0" * 64)
        (self.root / replay.OBSERVATIONS).write_bytes(
            self.files[replay.OBSERVATIONS] + b"\n"
        )
        with self.assertRaisesRegex(ValueError, "manifest mismatch"):
            replay.snapshot(self.root, self.pin)

    def test_extra_and_missing_members(self) -> None:
        extra = self.root / ".github/workflows/extra.yml"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "workflow membership"):
            replay.snapshot(self.root, self.pin)
        extra.unlink()
        (self.root / replay.REFERENCE).unlink()
        with self.assertRaisesRegex(ValueError, "missing or undeclared"):
            replay.snapshot(self.root, self.pin)

    def test_links_and_wrong_mode(self) -> None:
        p = self.root / replay.REFERENCE
        p.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "invalid regular file"):
            replay.snapshot(self.root, self.pin)
        p.chmod(0o644)
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = temp / "hardlink"
        os.link(p, target)
        with self.assertRaisesRegex(ValueError, "link count"):
            replay.snapshot(self.root, self.pin)
        p.unlink()
        p.symlink_to(target)
        with self.assertRaises(OSError):
            replay.snapshot(self.root, self.pin)

    def test_duplicate_keys_and_unsafe_manifest(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            replay.decode(b'{"schema":1,"schema":1}')
        m = replay.decode((self.root / replay.MANIFEST).read_bytes())
        m["files"].append(m["files"][0])
        with self.assertRaisesRegex(ValueError, "duplicate manifest"):
            replay.parse_manifest(json.dumps(m).encode())
        m["files"][0]["path"] = "../observations.json"
        with self.assertRaisesRegex(ValueError, "invalid or duplicate manifest"):
            replay.parse_manifest(json.dumps(m).encode())

    def test_noncanonical_manifest(self) -> None:
        m = replay.decode((self.root / replay.MANIFEST).read_bytes())
        with self.assertRaisesRegex(ValueError, "encoding is not canonical"):
            replay.parse_manifest(json.dumps(m).encode())

    def test_verified_snapshot_is_stable(self) -> None:
        _, files = replay.snapshot(self.root, self.pin)
        (self.root / replay.OBSERVATIONS).write_bytes(b"{}")
        self.assertEqual(
            replay.compute(files[replay.OBSERVATIONS]),
            replay.decode(files[replay.REFERENCE]),
        )
