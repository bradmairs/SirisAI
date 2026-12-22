"""Siris's engine (tools/brain.py) kept loaded, for lookups (4.65.0).

Every question SirisAI answers looks in the notes first, and each lookup started a new Python, compiled the engine,
read all 370 notes and parsed 7 MB of embeddings: about half a second before the model saw the question. This runs as
one child process (app/second_brain/client.py starts it) that keeps all of that and re-reads only what changed.

It's a script, not imported by SirisAI: `python warm_engine.py <vault>/tools/brain.py`. One JSON line in
({"args": [...]}), one JSON line out ({"code", "out", "err"}), until its input closes. Only reads go through it
(client.WARM_COMMANDS); anything that writes still gets a process of its own.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
from pathlib import Path
from typing import Any


def load(engine: Path) -> Any:
    sys.dont_write_bytecode = True   # the vault is a git checkout: no __pycache__ in it
    sys.path.insert(0, str(engine.parent))
    spec = importlib.util.spec_from_file_location("brain", engine)
    assert spec and spec.loader
    brain = importlib.util.module_from_spec(spec)
    sys.modules["brain"] = brain
    spec.loader.exec_module(brain)
    return brain


def keep_notes(brain: Any) -> None:
    """load_vault() that parses a note again only when its file changed (time or size)."""
    if not all(hasattr(brain, n) for n in ("load_vault", "vault_files", "Note")):
        return
    kept: dict[str, tuple[tuple[int, int], Any]] = {}

    def load_vault() -> dict[str, Any]:
        notes, seen = {}, set()
        for path in brain.vault_files():
            key, stat = str(path), path.stat()
            mark = (stat.st_mtime_ns, stat.st_size)
            if key not in kept or kept[key][0] != mark:
                kept[key] = (mark, brain.Note(path))
            seen.add(key)
            note = kept[key][1]
            name = note.title.lower()
            if name in notes and note.folder == "04-Archive" and notes[name].folder != "04-Archive":
                continue   # as the engine does: an archived copy never stands in front of the live note
            notes[name] = note
        for gone in set(kept) - seen:
            del kept[gone]
        return notes

    brain.load_vault = load_vault


def refresh_embeddings(brain: Any, seen: list[Any]) -> None:
    """Forget the loaded embeddings when another process added to the file, or after a failure (the engine
    gives up on the embedding model for the life of its process, which was one lookup and is now hours)."""
    emb = getattr(brain, "_EMBEDDER", None)
    if emb is None:
        return
    try:
        stat = emb.cache_path.stat()
        mark: Any = (stat.st_mtime_ns, stat.st_size)
    except (OSError, AttributeError):
        mark = None
    if getattr(emb, "failed", False) or (seen and mark != seen[0]):
        brain._EMBEDDER = None
    seen[:] = [mark]


def answer(brain: Any, args: list[str]) -> dict[str, Any]:
    out, err = io.StringIO(), io.StringIO()
    code: Any = 0
    sys.argv = ["brain.py", *args]
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            brain.main()
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) or exc.code is None else 1
            if isinstance(exc.code, str):
                err.write(exc.code)
        except Exception as exc:  # noqa: BLE001 - reported to the caller, who runs it the ordinary way
            code = 1
            err.write(f"{type(exc).__name__}: {exc}")
    return {"code": code or 0, "out": out.getvalue(), "err": err.getvalue()[-2000:]}


def serve(engine: Path) -> None:
    replies = sys.stdout
    brain = load(engine)
    keep_notes(brain)
    seen: list[Any] = []
    for line in sys.stdin:
        refresh_embeddings(brain, seen)
        reply = answer(brain, json.loads(line)["args"])
        written = getattr(brain, "_EMBEDDER", None)
        if written is not None:   # its own additions aren't a change to notice
            with contextlib.suppress(OSError, AttributeError):
                stat = written.cache_path.stat()
                seen[:] = [(stat.st_mtime_ns, stat.st_size)]
        replies.write(json.dumps(reply) + "\n")
        replies.flush()


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
