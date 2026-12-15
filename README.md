# Document-count consistency replay

Check that six archived cohorts used the same document count across their recorded analyses.
See [DATA.md](DATA.md) for the count definitions and [NOTICE.md](NOTICE.md)
for data attribution and distribution scope. The reader code uses the MIT
license in [LICENSE](LICENSE).

Run from a clean standalone extraction on Linux with CPython 3.12 and
`unshare`. There are no third-party Python dependencies, downloads, model
weights, or data archives. Substitute the SHA-256 of `TREE.json` from a trusted
source pin; a checksum derived from an untrusted copy is not authentication.

```bash
pin='<trusted manifest SHA-256>'
unshare -Urn -- bash -euo pipefail -s -- "$pin" <<'OFFLINE'
python3.12 -I -B replay.py verify --manifest-sha256 "$1"
python3.12 -I -B replay.py replay --manifest-sha256 "$1"
PYTHONNOUSERSITE=1 python3.12 -B -m unittest -v test_replay
python3.12 -I -B replay.py verify --manifest-sha256 "$1"
OFFLINE
```

A successful replay writes verified counts to stdout and leaves the source
unchanged. A wrong pin, missing or extra file, changed counts, or disagreement
with the frozen reference is a nonzero failure. The tree manifest checks exact
membership, file mode, byte count, and hash; links are not permitted. Run the
CI block rather than replaying from a worktree with `.git` metadata. A host
that cannot make an isolated network namespace cannot run the offline CI block.
