"""Which branch and commit the code folder is on, read straight from ``.git``.

No git program is needed: the app's Windows account may not have one on its PATH. Anything
that can't be read right now (no ``.git``, a file in the middle of being written) comes
back as ``None``, and callers simply try again later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")  # SHA-1 or SHA-256


@dataclass(frozen=True)
class Head:
    branch: str | None  # "main", or None when HEAD is detached or unreadable
    commit: str | None  # the full hash, or None when it can't be read


def read_head(repo: Path = ROOT) -> Head:
    git = repo / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return Head(None, None)
    if not head.startswith("ref: "):  # detached HEAD: the file holds the hash itself
        return Head(None, head if _SHA.match(head) else None)
    ref = head[5:].strip()
    branch = ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else None
    return Head(branch, _resolve(git, ref))


def _resolve(git: Path, ref: str) -> str | None:
    try:
        sha = (git / ref).read_text(encoding="utf-8").strip()
        return sha if _SHA.match(sha) else None
    except FileNotFoundError:
        pass  # after "git gc" the ref may only be in packed-refs
    except OSError:
        return None
    try:
        packed = (git / "packed-refs").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in packed.splitlines():
        sha, _, name = line.partition(" ")
        if name.strip() == ref and _SHA.match(sha):
            return sha
    return None
