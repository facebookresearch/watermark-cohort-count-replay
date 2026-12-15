# Copyright (c) Meta Platforms, Inc. and affiliates.
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Document-count consistency replay from anonymous recorded counts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, ExitStack
from pathlib import Path
from typing import Any, NoReturn

MANIFEST = "TREE.json"
OBSERVATIONS = "observations.json"
REFERENCE = "reference.json"
FILES = (
    ".github/workflows/reader.yml",
    ".gitignore",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "DATA.md",
    "LICENSE",
    "NOTICE.md",
    "README.md",
    OBSERVATIONS,
    "replay.py",
    REFERENCE,
    "test_replay.py",
)
MAX_BYTES = 65536


def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def reject_constant(value: str) -> NoReturn:
    raise ValueError(f"unsupported JSON constant: {value}")


def decode(blob: bytes) -> Any:
    return json.loads(blob, object_pairs_hook=unique, parse_constant=reject_constant)


def canonical(obj: object) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def sha256(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


@contextmanager
def directory(name: str, parent: int | None = None) -> Iterator[int]:
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def regular(parent: int, name: str) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or stat.S_IMODE(before.st_mode) != 0o644
            or before.st_nlink != 1
            or not 0 < before.st_size <= MAX_BYTES
        ):
            raise ValueError(f"invalid regular file, mode, link count or size: {name}")
        data = stream.read(MAX_BYTES + 1)
        if (
            len(data) != before.st_size
            or os.fstat(fd).st_ctime_ns != before.st_ctime_ns
        ):
            raise ValueError(f"file changed during read: {name}")
    return data


def parse_manifest(blob: bytes) -> dict[str, tuple[int, str]]:
    obj = decode(blob)
    if not isinstance(obj, dict) or set(obj) != {"schema", "files"}:
        raise ValueError("invalid manifest schema")
    rows = obj["files"]
    if (
        type(obj["schema"]) is not int
        or obj["schema"] != 1
        or not isinstance(rows, list)
    ):
        raise ValueError("invalid manifest schema")
    files = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"path", "bytes", "sha256"}:
            raise ValueError("invalid manifest row")
        name, size, digest = row["path"], row["bytes"], row["sha256"]
        if (
            not isinstance(name, str)
            or name not in FILES
            or name in files
            or type(size) is not int
            or not 0 < size <= MAX_BYTES
            or not isinstance(digest, str)
            or re.fullmatch("[a-f0-9]{64}", digest) is None
        ):
            raise ValueError("invalid or duplicate manifest member")
        files[name] = (size, digest)
    if list(files) != sorted(FILES):
        raise ValueError("manifest membership or order differs")
    if canonical(obj) != blob:
        raise ValueError("manifest encoding is not canonical")
    return files


def checked_read(fd: int, name: str, expected: tuple[int, str]) -> bytes:
    data = regular(fd, name)
    if (len(data), sha256(data)) != expected:
        raise ValueError(f"manifest mismatch: {name}")
    return data


def scan(fd: int, manifest: dict[str, tuple[int, str]]) -> dict[str, bytes]:
    flat = {name for name in manifest if "/" not in name}
    if set(os.listdir(fd)) != flat | {MANIFEST, ".github"}:
        raise ValueError("reader has missing or undeclared files or directories")
    out = {name: checked_read(fd, name, manifest[name]) for name in sorted(flat)}
    with directory(".github", fd) as gh:
        if set(os.listdir(gh)) != {"workflows"}:
            raise ValueError("unexpected workflow directory contents")
        with directory("workflows", gh) as workflows:
            if set(os.listdir(workflows)) != {"reader.yml"}:
                raise ValueError("unexpected workflow membership")
            member = ".github/workflows/reader.yml"
            out[member] = checked_read(workflows, "reader.yml", manifest[member])
    return out


def snapshot(root: Path, pin: str) -> tuple[bytes, dict[str, bytes]]:
    if ".." in root.parts:
        raise ValueError("parent traversal in reader path")
    anchored = root.absolute()
    with ExitStack() as stack:
        fd = stack.enter_context(directory(anchored.anchor))
        for component in anchored.parts[1:]:
            fd = stack.enter_context(directory(component, fd))
        manifest = regular(fd, MANIFEST)
        if sha256(manifest) != pin:
            raise ValueError("reader differs from the trusted manifest pin")
        return manifest, scan(fd, parse_manifest(manifest))


def count_rows(blob: bytes, *, groups: int, width: int) -> list[list[int]]:
    obj = decode(blob)
    if (
        not isinstance(obj, dict)
        or set(obj) != {"schema", "rows"}
        or type(obj["schema"]) is not int
        or obj["schema"] != 1
        or not isinstance(obj["rows"], list)
        or len(obj["rows"]) != groups
    ):
        raise ValueError("invalid recorded count schema or cardinality")
    rows = obj["rows"]
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != width
            or any(
                type(item) is not int or not 0 <= item <= 1_000_000_000 for item in row
            )
        ):
            raise ValueError("invalid recorded count")
    if rows != sorted(rows):
        raise ValueError("recorded rows are not in canonical count order")
    return rows


def compute(blob: bytes) -> dict[str, list[int]]:
    rows = count_rows(blob, groups=6, width=15)
    sizes = []
    for row in rows:
        n = row[0]
        if n <= 0 or any(count != n for count in row):
            raise ValueError("inconsistent recorded denominator")
        sizes.append(n)
    return {"cohort_sizes": sizes}


def compare(measured: dict[str, list[int]], blob: bytes) -> None:
    reference = decode(blob)
    if (
        not isinstance(reference, dict)
        or set(reference) != {"cohort_sizes"}
        or not isinstance(reference["cohort_sizes"], list)
        or any(type(n) is not int for n in reference["cohort_sizes"])
        or measured != reference
    ):
        raise ValueError("replayed counts differ from frozen reference")


def run(root: Path, pin: str, action: str) -> dict[str, object]:
    _, files = snapshot(root, pin)
    result: dict[str, object] = {"manifest_sha256": pin, "files": len(files) + 1}
    if action == "replay":
        measured = compute(files[OBSERVATIONS])
        compare(measured, files[REFERENCE])
        result["totals"] = measured
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify", "replay"))
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    try:
        result = run(
            Path(__file__).absolute().parent, args.manifest_sha256, args.action
        )
    except (OSError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
