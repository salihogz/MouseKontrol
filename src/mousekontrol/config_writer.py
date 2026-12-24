"""config_writer.py — targeted, comment-preserving, atomic config saves (Qt-free).

~/.config/mousekontrol/config.yaml is a full, commented copy of default_config.yaml. Rewriting
it with yaml.dump would erase every comment, so saves go through ruamel.yaml's round-trip mode:
only the dotted keys passed in `changes` are touched. The file is written to a sibling temp
file and moved into place with os.replace, so a crash or a bad value never leaves a
half-written config (Mimari İlke #6 spirit: never corrupt the user's config).
"""

import os
import stat
import tempfile
from pathlib import Path
from typing import Any, Dict

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap


def save_changes(path: Path, changes: Dict[str, Any]) -> None:
    # Follow symlinks: the temp file must sit next to the REAL file and replace THAT, otherwise
    # os.replace would swap the symlink itself for a regular file (breaking dotfile managers).
    path = Path(os.path.realpath(path))
    yaml = YAML()  # round-trip mode (keeps comments, key order, quoting)
    yaml.preserve_quotes = True
    yaml.width = 4096  # never refold long scalars (a rewritten line would churn the user's file)

    data = yaml.load(path.read_text(encoding="utf-8")) if path.exists() else None
    if data is None:
        data = CommentedMap()
    if not isinstance(data, CommentedMap):
        raise ValueError(f"{path}: top-level YAML must be a mapping")

    for dotted, value in changes.items():
        *parents, leaf = dotted.split(".")
        node = data
        for key in parents:
            child = node.get(key)
            if child is None:
                child = CommentedMap()
                node[key] = child
            elif not isinstance(child, CommentedMap):
                raise ValueError(f"{path}: config key {key!r} is not a mapping, cannot set {dotted}")
            node = child
        node[leaf] = value

    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(os.stat(path).st_mode) if path.exists() else 0o600
    # mkstemp: unique name (two concurrent saves cannot collide) created with 0600 from the start.
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            yaml.dump(data, handle)
            handle.flush()
            os.fsync(handle.fileno())  # data on disk before the rename makes it the live file
        os.chmod(tmp, mode)  # keep the original file's permissions (e.g. a private 0600 config)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
