"""Client for Siris' Second Brain -- Brad's Markdown knowledge vault
(https://github.com/bradmairs/Siris-Second-Brain), checked out on disk.

Not an HTTP API, unlike every other integration here: the vault is a folder
of Obsidian-compatible notes that ships its own engine, `tools/brain.py`
(stdlib-only Python), which owns how notes are named, linked and updated.
This client shells out to that engine rather than re-implementing it, so
the vault's linking rules live in exactly one place and SirisAI never
writes a note file itself:

- `search`/`get_note` are read-only.
- `learn` is additive: a new title creates a linked note, an existing
  title (or alias -- "Dom" finds "Dom Mairs") gets a dated update
  appended. Nothing is ever overwritten, which is why the tool wrapping it
  can be SAFE_ACTION where obsidian_create_or_update_note (a full PUT
  replace) is CONFIRM_REQUIRED.
- `file_note`/`clear_memory_inbox`/`relink` are the nightly upkeep's
  writes (app/second_brain/jobs.py): they move inbox captures to where
  the router says they belong and archive filed memory entries, never
  deleting anything.

Optional git sync (`git_sync=True`): reads and writes always use the
local checkout straight away. At most every `pull_interval` seconds, one of
them also starts a pull on a background thread, and each learn makes a
local commit and starts a push on a background thread, so a reply never
waits on the network. A push that meets someone else's commits (a Claude
Code session, another device) rebases onto them once. Sync failures never
fail a read or a write -- the local checkout stays usable and the error is
kept on `last_sync_error` for the health check.
"""

import contextlib
import fcntl
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from app.core.images import shrink

logger = logging.getLogger(__name__)

Runner = Callable[..., subprocess.CompletedProcess]


class SecondBrainError(RuntimeError):
    """The engine refused or failed a request (bad vault path, engine error)."""


MAX_REBASE_STEPS = 20

# Lookups that only read, answered by the engine kept loaded (warm_engine.py).
WARM_COMMANDS = frozenset({"search", "show", "recent"})


class _WarmEngine:
    """The child process that keeps Siris's engine loaded (4.65.0). One question at a time; started when first
    needed, and again when the engine's own code changes or it has died."""

    def __init__(self, engine: Path, python: str, env: dict[str, str]) -> None:
        self._engine, self._python, self._env = engine, python, env
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._mark: int | None = None

    def ask(self, args: list[str], timeout: float) -> dict[str, Any] | None:
        """The engine's reply, or None when this one isn't free or didn't work (the caller runs the engine the
        ordinary way). Raises TimeoutExpired when it took too long: starting again would only take as long."""
        if not self._lock.acquire(timeout=2.0):
            return None
        try:
            proc = self._running()
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(json.dumps({"args": args}) + "\n")
            proc.stdin.flush()
            too_long = threading.Event()

            def give_up() -> None:
                too_long.set()
                proc.kill()   # ends the readline below

            late = threading.Timer(timeout, give_up)
            late.start()
            try:
                line = proc.stdout.readline()
            finally:
                late.cancel()
            if not line:
                self._stop()
                if too_long.is_set():
                    raise subprocess.TimeoutExpired(["brain.py", *args], timeout)
                return None
            return json.loads(line)
        except subprocess.TimeoutExpired:
            self._stop()
            raise
        except Exception:  # noqa: BLE001 - the ordinary way still works
            logger.info("The warm engine failed; running it the ordinary way", exc_info=True)
            self._stop()
            return None
        finally:
            self._lock.release()

    def _running(self) -> "subprocess.Popen[str]":
        mark = self._engine.stat().st_mtime_ns
        if self._proc is not None and (self._proc.poll() is not None or mark != self._mark):
            self._stop()
        if self._proc is None:
            self._proc = subprocess.Popen(
                [self._python, str(Path(__file__).with_name("warm_engine.py")), str(self._engine)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                cwd=str(self._engine.parent.parent), env={**os.environ, **self._env},
            )
            self._mark = mark
        return self._proc

    def _stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        with contextlib.suppress(Exception):
            proc.kill()
            proc.wait(timeout=5)
        for pipe in (proc.stdin, proc.stdout):
            with contextlib.suppress(Exception):
                pipe.close()   # type: ignore[union-attr]

    def close(self) -> None:
        with self._lock:
            self._stop()


def _join_json(base: str | None, theirs: str, ours: str) -> str | None:
    """Both sides' entries of a JSON list or object, each once; what one side took out stays out. None if it isn't JSON."""
    try:
        b, t, o = (json.loads(x) if x else None for x in (base, theirs, ours))
    except ValueError:
        return None
    joined: Any
    if isinstance(t, list) and isinstance(o, list):
        def key(x: Any) -> str:
            return json.dumps(x, sort_keys=True, ensure_ascii=False)

        was = {key(x) for x in b} if isinstance(b, list) else set()
        in_t, in_o = {key(x) for x in t}, {key(x) for x in o}
        joined = [x for x in t if key(x) in in_o or key(x) not in was] + [x for x in o if key(x) not in in_t and key(x) not in was]
    elif isinstance(t, dict) and isinstance(o, dict):
        was_d = b if isinstance(b, dict) else {}
        joined = {k: (o[k] if k in o and o[k] != was_d.get(k) else t.get(k, o.get(k))) for k in [*t, *(k for k in o if k not in t)]
                  if not (k in was_d and (k not in t or k not in o))}
    else:
        return None
    return json.dumps(joined, indent=1, ensure_ascii=False) + "\n"


class SecondBrainClient:
    def __init__(
        self,
        path: str,
        git_sync: bool = False,
        pull_interval: float = 60.0,
        python: str = sys.executable,
        timeout: float = 30.0,
        author_name: str = "SirisAI",
        author_email: str = "sirisai@localhost",
        engine_env: dict[str, str] | None = None,
        runner: Runner = subprocess.run,
        commit_interval: float = 0.0,
        keep_warm: bool = False,
    ) -> None:
        self.path = Path(path)
        self.git_sync = git_sync
        self._pull_interval = pull_interval
        self._python = python
        self._timeout = timeout
        self._author = (author_name, author_email)
        self._run = runner
        # e.g. BRAIN_EMBED_URL / BRAIN_EMBED_MODEL, so the engine links by meaning with the same Ollama.
        self._engine_env = dict(engine_env or {})
        self._warm = _WarmEngine(self.engine, python, self._engine_env) if keep_warm else None
        self._lock = threading.Lock()  # one engine write or git operation at a time
        # None until the first pull: 0.0 read as "pulled at boot", so for the first minute after the
        # machine started (time.monotonic() < pull_interval) nothing was pulled at all (7.50).
        self._last_pull: float | None = None
        self._push_pending = threading.Event()
        self._push_thread: threading.Thread | None = None
        self._pull_thread: threading.Thread | None = None
        self.last_sync_error: str | None = None
        self._picture_index: tuple[float, dict[str, Path]] = (0.0, {})
        # Batched commits (5.83): with commit_interval > 0, writes are committed together at most
        # that often ("siris: 12 changes -- ..."), instead of one commit per write.
        self._commit_interval = commit_interval
        self._pending_messages: list[str] = []
        self._commit_timer: threading.Timer | None = None
        self.last_push_ok: float | None = None   # time.time() of the last successful push

    @property
    def engine(self) -> Path:
        return self.path / "tools" / "brain.py"

    # ---------- engine ----------

    def _engine_call(self, args: list[str], stdin: str | None = None, raw: bool = False) -> Any:
        if not self.engine.exists():
            raise SecondBrainError(
                f"No brain engine at {self.engine} -- is SIRISAI_BRAIN_PATH a checkout of Siris-Second-Brain?"
            )
        args = [a.replace("\0", "") for a in args]   # no program can be given one
        try:
            if self._warm is not None and args[0] in WARM_COMMANDS and stdin is None:
                reply = self._warm.ask(args, self._timeout)
                if reply is not None and reply.get("code") == 0:
                    return reply["out"] if raw else json.loads(reply["out"])
            proc = self._run(
                [self._python, str(self.engine), *args],
                input=stdin,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                cwd=str(self.path),
                env={**os.environ, **self._engine_env},
            )
        except subprocess.TimeoutExpired as exc:
            raise SecondBrainError(f"Siris's engine took more than {self._timeout:g} s to {args[0]}") from exc
        if proc.returncode != 0:
            raise SecondBrainError((proc.stderr or proc.stdout or f"brain.py exited {proc.returncode}").strip())
        return proc.stdout if raw else json.loads(proc.stdout)

    def search(self, query: str, limit: int = 10) -> list[dict]:
        """Notes matching `query`, best first: each has `title`, `path`
        (cite it), `type`, `tags` and readable `excerpts`."""
        self._maybe_pull()
        # Options before "--" so a query starting with "-" is never read as a flag.
        return self._engine_call(["search", "--limit", str(limit), "--output", "json", "--", query])

    def recent(self, folder: str = "", limit: int = 8) -> list[dict]:
        """The most recently updated notes, newest first, optionally under one folder (engine 2.18):
        title, path, as_of, tags and their first lines."""
        self._maybe_pull()
        return self._engine_call(["recent", "--folder", folder, "--limit", str(limit)])

    def get_note(self, title: str) -> dict | None:
        """One note -- body, frontmatter, aliases, tags, links out and
        backlinks -- by title, alias, or a close title match. None if
        nothing matches."""
        self._maybe_pull()
        return self._engine_call(["show", "--output", "json", "--", title])

    def learn(self, items: list[dict[str, Any]]) -> list[dict]:
        """Add knowledge: each item is {title, content, tags?, source?,
        type?, links?, aliases?}. Returns what the engine did per item
        (`action` created/updated, `title`, `path`, `links`)."""
        results = self._write(["learn", "--json", "-", "--output", "json"], stdin=json.dumps(items),
                              message=lambda r: self._learned_message(r))
        return results

    @staticmethod
    def _learned_message(results: list[dict]) -> str:
        """What was learned, without what the engine skipped (nothing in it, or a note Brad deleted)."""
        titles = dict.fromkeys(x["title"] for x in results if x.get("action") != "skipped")
        return "siris: learned " + ", ".join(titles) if titles or not results else ""

    def _write(self, args: list[str], message: Callable[[Any], str], stdin: str | None = None, raw: bool = False) -> Any:
        """Run an engine command that changes the vault, then commit and push it."""
        self.lookup_cache: dict[str, Any] = {}   # app/second_brain/lookup.py: what was found may have changed
        self._maybe_pull()
        with self._lock:
            result = self._engine_call(args, stdin=stdin, raw=raw)
            note = message(result)
            if self.git_sync and note:
                if self._commit_interval > 0:
                    self._pending_messages.append(note)
                else:
                    self._commit(note)
        if self.git_sync and note:   # no message: the engine changed nothing, so there's nothing to commit
            if self._commit_interval > 0:
                self._schedule_commit()
            else:
                self._schedule_push()
        return result

    ATTACHMENTS = "Attachments"

    def save_attachment(self, name: str, data: bytes) -> str:
        """Write a file (a captured photo) into the vault's Attachments/
        folder and return its path inside the vault, for an Obsidian embed
        (`![[Attachments/name]]`). It's committed with the next write."""
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in name).strip("-.") or "attachment"
        with self._lock:
            folder = self.path / self.ATTACHMENTS
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / safe
            stem, suffix, n = target.stem, target.suffix, 2
            while target.exists():
                target = folder / f"{stem}-{n}{suffix}"
                n += 1
            target.write_bytes(shrink(data))
        return f"{self.ATTACHMENTS}/{target.name}"

    # What a note's picture can be: an SVG can run code, so it isn't one.
    PICTURES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif",
                ".heic": "image/heic", ".heif": "image/heif"}

    def picture(self, target: str) -> Path | None:
        """NEXT_VERSION: the picture a note embeds (`![[photo.jpg]]`, or with folders), as Obsidian finds it: that path, else
        the file of that name wherever it is. None when there isn't one. It's picked from the pictures in the vault, so
        what's asked for never makes a path; hidden folders (.git, .deleted) and links leading out are left out."""
        self._maybe_pull()
        wanted = target.split("|")[0].split("#")[0].strip().replace("\\", "/").strip("/").casefold()
        if not wanted:
            return None
        found = self._pictures()
        if wanted not in found:
            found = self._pictures(fresh=True)   # added since it was last looked at
        path = found.get(wanted) or found.get(wanted.rsplit("/", 1)[-1])
        return path if path is not None and path.is_file() else None

    def _pictures(self, fresh: bool = False) -> dict[str, Path]:
        """Every picture in the vault, by its path and by its name (the shortest path wins, as in Obsidian). Looked at
        again after a minute, and at most every five seconds, so a page of pictures reads the folders once."""
        at, found = self._picture_index
        age = time.monotonic() - at
        if at and age < (5 if fresh else 60):
            return found
        root = self.path.resolve()
        rels: list[tuple[str, Path]] = []
        for folder, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith((".", "_site"))]
            for name in names:
                file = Path(folder) / name
                if file.suffix.lower() in self.PICTURES and file.resolve().is_relative_to(root):
                    rels.append((file.relative_to(root).as_posix().casefold(), file))
        out: dict[str, Path] = {}
        for rel, file in sorted(rels, key=lambda r: (r[0].count("/"), r[0])):
            out[rel] = file
        for rel, file in sorted(rels, key=lambda r: (r[0].count("/"), r[0])):
            out.setdefault(rel.rsplit("/", 1)[-1], file)
        self._picture_index = (time.monotonic(), out)
        return out

    def inbox(self) -> dict:
        """What's waiting in 00-Inbox: `memory` (the memory inbox's entries: `id`,
        `date`, `text`, `plain`) and `notes` (other captures: `title`, `path`, `type`,
        `created`, `source`, `routing`, `text`)."""
        self._maybe_pull()
        return self._engine_call(["inbox", "--output", "json"])

    def activity(self, days: int) -> list[dict]:
        """The vault's activity log for the last `days` days ({date, at, line}),
        e.g. "🧠 Learned [[X]]". Empty for a vault from before the log."""
        self._maybe_pull()
        try:
            return self._engine_call(["log", "--days", str(days), "--output", "json"])
        except SecondBrainError:
            return []

    def review_queue(self, count: int = 3) -> list[dict]:
        """Notes Siris wrote that Brad hasn't checked, most connected first:
        `title`, `path`, `links`, `as_of`, an `excerpt` and (vault engine 3.02) a `card`."""
        self._maybe_pull()
        return self._engine_call(["review", "--count", str(count), "--output", "json"])

    def mark_reviewed(self, title: str) -> dict:
        """Brad read this note and it's right; it leaves the review queue."""
        return self._write(["review", "--output", "json", "--", title],
                           message=lambda r: f"siris: {r.get('title', title)} reviewed by Brad")

    def recall_check(self) -> dict:
        """The vault's recall check (`brain.py eval --record`): how many of its
        known questions search answers with the right note in the top 3
        (`score`, `found`, `total`, `misses`). Recorded for the mind map."""
        return self._write(["eval", "--record", "--output", "json"],
                           message=lambda r: f"siris: recall check {round(r.get('score', 0) * 100)}%")

    def file_note(self, title: str, type: str = "auto", into: str = "", folder: str = "", new_title: str = "") -> dict:
        """File one inbox capture where the router says it belongs, or merge it
        into the existing note `into`. `new_title` files it under a better name
        (the old one stays an alias). `action` is filed (moved), merged (added
        to that note; the capture is archived), left (unsure, with `reasons`)
        or missing."""
        args = ["file", "--type", type, "--output", "json"] + (["--into", into] if into else []) \
            + (["--folder", folder] if folder else []) + (["--title", new_title] if new_title else [])
        return self._write([*args, "--", title],
                           message=lambda r: f"siris: filed {r.get('title', title)}")

    def archive_split(self, title: str, into: list[str]) -> dict:
        """An inbox capture whose pieces were added to the notes `into`
        (the nightly sort's split): moved to 04-Archive/Inbox with
        `split_into` recording where they went. `action` is split, left
        or missing."""
        args = ["file", "--output", "json"] + [a for t in into for a in ("--split-into", t)]
        return self._write([*args, "--", title], message=lambda r: f"siris: split {r.get('title', title)}")

    def clear_memory_inbox(self, filed: list[dict[str, str]]) -> dict:
        """Archive memory-inbox entries ({"id", "filed_to"}) once they're filed.
        They move to 04-Archive/Inbox; nothing is deleted."""
        return self._write(["clear-memory-inbox", "--json", "-", "--output", "json"], stdin=json.dumps(filed),
                           message=lambda r: f"siris: filed {r.get('archived', 0)} memory inbox entries")

    def link(self, a: str, b: str) -> dict:
        """Connect two notes both ways, acting on an insights "could be linked"
        suggestion. `action` is linked or already-linked; an unknown note raises."""
        return self._write(["link", "--output", "json", "--", a, b],
                           message=lambda r: f"siris: linked {r.get('a', a)} and {r.get('b', b)}")

    def unrelate(self, a: str, b: str) -> dict:
        """Dismiss a "could be linked" suggestion: the pair is remembered in the
        vault and never suggested again. Neither note changes."""
        return self._write(["unrelate", "--output", "json", "--", a, b],
                           message=lambda r: f"siris: {r.get('a', a)} and {r.get('b', b)} aren't related")

    def skip(self, a: str, b: str) -> dict:
        """Skip a "could be linked" suggestion: not now and not again, without saying
        they aren't related (vault engine 3.02 or later). `action` is skipped or
        already-skipped."""
        return self._write(["skip", "--output", "json", "--", a, b],
                           message=lambda r: f"siris: skipped linking {r.get('a', a)} and {r.get('b', b)}")

    def looks_right(self, a: str, b: str) -> dict:
        """Keep a link the engine made itself and take it off the review list for good
        (vault engine 3.02 or later). `action` is kept or not-auto-linked."""
        return self._write(["looks-right", "--output", "json", "--", a, b],
                           message=lambda r: f"siris: kept the link between {r.get('a', a)} and {r.get('b', b)}")

    def remove_line(self, note: str, heading: str, starts: str) -> dict:
        """Take the lines starting with `starts` out from under a heading of a note."""
        return self._write(["remove-line", "--output", "json", "--", note, heading, starts],
                           message=lambda r: f"siris: updated {r.get('title', note)}")

    def set_block(self, note: str, name: str, text: str) -> dict:
        """Write Siris' own block in a note, between its `<!-- siris:NAME -->` markers (made under
        the title if missing), replacing what was there. `action` is set or unchanged."""
        return self._write(["set-block", "--output", "json", "--", note, name, "-"], stdin=text,
                           message=lambda r: f"siris: updated {r.get('title', note)}")

    def add_line(self, note: str, heading: str, line: str) -> dict:
        """Add one line under a heading of a note, once (`action` added or already-there)."""
        return self._write(["add-line", "--output", "json", "--", note, heading, line],
                           message=lambda r: f"siris: added to {r.get('title', note)}")

    def duplicates(self) -> list[dict]:
        """Pairs of notes that look like one topic written twice: [{a, b, score, why}]."""
        self._maybe_pull()
        return self._engine_call(["duplicates", "--output", "json"])

    def merge(self, source: str, into: str) -> dict:
        """Fold note `source` into note `into` (same topic): its text becomes a dated
        "Merged from" update, links to it point at `into`, and it's archived in
        04-Archive/Merged. Its title stays findable as an alias. Unknown notes raise."""
        return self._write(["merge", "--output", "json", "--", source, into],
                           message=lambda r: f"siris: merged {r.get('from', source)} into {r.get('into', into)}")

    def distinct(self, a: str, b: str) -> dict:
        """Two notes that look alike are different things: never suggest merging them again."""
        return self._write(["distinct", "--output", "json", "--", a, b],
                           message=lambda r: f"siris: {r.get('a', a)} and {r.get('b', b)} are different notes")

    def project_pages(self) -> list[dict]:
        """Refresh the page for each project a #project-list note names (GVW Projects):
        [{project, action created/updated/unchanged, path, mentions, tasks, people}]."""
        return self._write(["project-pages", "--apply", "--output", "json"],
                           message=lambda r: "siris: refreshed project pages ("
                           + ", ".join(p["project"] for p in r if p["action"] != "unchanged")[:150] + ")")

    def autolink(self) -> dict:
        """Link every pair of notes the engine is confident about (a calibrated
        similarity threshold, 80% by default); unsure pairs stay as insights'
        suggestions. Returns `linked` [{a, b, confidence, why}], `deferred` and
        `thresholds`."""
        return self._write(["autolink", "--output", "json"],
                           message=lambda r: f"siris: auto-linked {len(r.get('linked') or [])} note pairs")

    def done(self, note: str, task: str | None = None) -> dict:
        """Mark something done: tick `task` in `note` (`- [x] … ✅ date`), or, with no
        task, mark the project itself finished, which takes its deadline and leftover
        tasks out of insights. `action` is done, project-done or already-done; an
        unknown note or task raises."""
        args = ["done", "--output", "json", "--", note, *([task] if task else [])]
        return self._write(args, message=lambda r: f"siris: done {r.get('task') or r.get('note', note)}")

    def unlink(self, a: str, b: str) -> dict:
        """Disconnect two notes both ways (connection bullets removed, inline links
        turned back into plain words) and remember they're not related, so nothing
        automatic links them again. `action` is unlinked or not-linked."""
        return self._write(["unlink", "--output", "json", "--", a, b],
                           message=lambda r: f"siris: unlinked {r.get('a', a)} and {r.get('b', b)}")

    def edit_note(self, title: str, body: str, expect: str | None = None) -> dict:
        """Brad's own edit from SirisOS (engine 1.98): the note's text becomes `body`, its
        frontmatter kept. `expect` is the version he opened (from get_note); an edit made
        from an older copy raises SecondBrainError instead of overwriting newer text."""
        args = ["edit", "--output", "json", "--body", "-", *(["--expect", expect] if expect else []), "--", title]
        return self._write(args, stdin=body, message=lambda r: f"siris: Brad edited {r.get('title', title)}")

    def note_history(self, title: str, limit: int = 20) -> dict:
        """4.36: what changed on a note, newest first, from the vault's git history: each change's
        commit, when, its message and a few of the lines added and taken out. For SirisOS's What changed?"""
        note = self.get_note(title)
        if not note or not note.get("path"):
            raise SecondBrainError(f"No note called {title!r}.")
        rel = str(note["path"])
        log = self._git("log", f"-n{max(1, min(limit, 50))}", "--follow", "--format=%H%x1f%cI%x1f%s", "--", rel)
        changes = []
        for line in (log.stdout or "").splitlines():
            parts = line.split("\x1f")
            if len(parts) != 3:
                continue
            commit, at, message = parts
            diff = self._git("show", "--format=", "--unified=0", commit, "--", rel).stdout or ""
            lines = diff.splitlines()
            added = [ln[1:] for ln in lines if ln.startswith("+") and not ln.startswith("+++") and ln[1:].strip()]
            removed = [ln[1:] for ln in lines if ln.startswith("-") and not ln.startswith("---") and ln[1:].strip()]
            changes.append({"commit": commit, "at": at, "message": message, "added": added[:6], "removed": removed[:6],
                            "more": max(0, len(added) - 6) + max(0, len(removed) - 6)})
        return {"title": note.get("title") or title, "path": rel, "changes": changes}

    def restore_version(self, title: str, commit: str) -> dict:
        """4.36: put a note back as it was at `commit` (its text; frontmatter kept), as Brad's own edit."""
        if not re.fullmatch(r"[0-9a-f]{7,40}", commit or ""):
            raise SecondBrainError("That isn't a version of the note.")
        note = self.get_note(title)
        if not note or not note.get("path"):
            raise SecondBrainError(f"No note called {title!r}.")
        old = self._git("show", f"{commit}:{note['path']}")
        if old.returncode != 0:
            raise SecondBrainError("That version of the note isn't in Siris' history.")
        text = old.stdout or ""
        body = re.sub(r"\A---\n.*?\n---\n?", "", text, count=1, flags=re.S)
        return self.edit_note(note.get("title") or title, body)

    def delete_note(self, title: str, permanent: bool = False) -> dict:
        """Delete a note Brad asked to delete. It moves to the vault's .deleted/
        folder (out of search, links and the map) and links to it in other notes
        are removed; restore_note() undoes it. `permanent` removes the file
        instead (it stays in git history). Unknown notes and the brain's hubs
        raise SecondBrainError."""
        args = ["delete", "--output", "json", *(["--permanent"] if permanent else []), "--", title]
        return self._write(args, message=lambda r: f"siris: deleted {r.get('title', title)}"
                           + (" permanently" if permanent else ""))

    def restore_note(self, title: str) -> dict:
        """Bring back a deleted note where it was, reconnecting the notes that linked to it."""
        return self._write(["restore", "--output", "json", "--", title],
                           message=lambda r: f"siris: restored {r.get('title', title)}")

    def undo(self, title: str = "") -> dict:
        """Take back the last change to the notes, or to one note (engine 3.64): `what` was undone, when, and which
        `notes` it was about. Raises SecondBrainError when there's nothing to undo or the same lines changed since."""
        return self._write(["undo", "--output", "json", *(["--", title] if title else [])],
                           message=lambda r: "siris: undid " + ", ".join(r.get("notes", [])[:4]))

    def purge_note(self, title: str) -> dict:
        """Permanently remove a note that's already deleted (it stays in git history)."""
        return self._write(["purge", "--output", "json", "--", title],
                           message=lambda r: f"siris: deleted {r.get('title', title)} permanently")

    def deleted_notes(self) -> list[dict]:
        """Deleted notes, newest first: `title`, `type`, `path`, `date`, `linked_from`, `restorable`."""
        self._maybe_pull()
        return self._engine_call(["deleted", "--output", "json"])

    def relink(self) -> int:
        """Link plain mentions of note titles across the vault; returns how many links were added."""
        out = self._write(["relink"], raw=True, message=lambda r: "siris: relink")
        match = re.search(r"Added (\d+) links", out or "")
        return int(match.group(1)) if match else 0

    def route(self, title: str, content: str, type: str = "auto") -> dict:
        """Where the vault's router would file this, without writing:
        `action` (create/update), `title`, `type`, `folder`, `areas`,
        `confidence` and `reasons`."""
        self._maybe_pull()
        return self._engine_call(["route", "--type", type, "--output", "json", "-c", content, "--", title])

    def list_notes(self) -> list[dict]:
        """Every note's `title`, `type`, `aliases` and `path`."""
        self._maybe_pull()
        return self._engine_call(["list", "--output", "json"])

    def gaps(self) -> list[dict]:
        """What the vault knows it doesn't know: `title`, `kind`
        (fill_in / confirm / unwritten), `detail` and, from engine 3.41, `worth` (0-5, best first)."""
        self._maybe_pull()
        return self._engine_call(["gaps", "--output", "json"])

    def insights(self, days: int = 30) -> dict:
        """What the vault can tell about itself, worked out by the engine
        without an LLM: `highlights` (ready-made sentences), `summary`
        counts, daily `activity`, growing `topics`, `hubs`, `deadlines`,
        `overdue_tasks`, `stale_projects`, `inbox`, `gaps` and
        `suggested_links` (notes that read alike but aren't linked)."""
        self._maybe_pull()
        return self._engine_call(["insights", "--days", str(days), "--output", "json"])

    def tasks(self) -> list[dict]:
        """Every open task in the vault, soonest due first: {task, note, due,
        type, since}. Needs the vault engine 1.41 or later (`brain.py tasks`);
        `since` (when it was written) comes with 2.71."""
        self._maybe_pull()
        return self._engine_call(["tasks", "--output", "json"])

    # ---------- 5.83: upkeep commands (vault engine 2.49, tools/upkeep.py) ----------

    def on_this_day(self, limit: int = 3) -> list[dict]:
        """Notes and updates from this day a year ago (or 1, 3, 6 months while the brain is young)."""
        self._maybe_pull()
        return self._engine_call(["on-this-day", "--limit", str(limit)])

    def people(self, days: int = 21, stale: int = 90) -> dict:
        """{birthdays: upcoming within `days`, quiet: people not heard about in `stale` days}."""
        self._maybe_pull()
        return self._engine_call(["people", "--days", str(days), "--stale", str(stale)])

    def clear_empty_captures(self, days: int = 1) -> list[dict]:
        """Delete (restorably) inbox captures with nothing in them, older than `days` days: the
        sort can't file them, so they'd wait for ever. Needs the vault engine 3.06."""
        return self._write(["empty-captures", "--days", str(days), "--apply"],
                           message=lambda r: "siris: cleared " + ", ".join(x["title"] for x in r) + " (empty)" if r else "")

    def doctor(self, fix: bool = True) -> dict:
        """The brain's own health check (engine 3.31): {notes, problems, tidy, fixed}. `fix` puts right what
        Siris left behind (empty updates, links to itself); problems and the rest are only reported."""
        return self._write(["doctor", "--output", "json", *(["--fix"] if fix else [])],
                           message=lambda r: f"siris: tidied {sum(r['fixed'].values())} notes" if r.get("fixed") else "")

    def summaries(self, limit: int = 10) -> list[dict]:
        """Busy notes whose short summary is missing or older than their newest update:
        {title, updates, newest, summary_as_of}. Needs the vault engine 3.02."""
        self._maybe_pull()
        return self._engine_call(["summaries", "--limit", str(limit)])

    def set_birthday(self, name: str, when: str) -> dict:
        """Put `birthday:` (MM-DD or YYYY-MM-DD) on a person's note, found by name, alias or
        relation ("Mum"); an existing one is kept. `action` is set, kept, unchanged or unknown.
        Needs the vault engine 2.81."""
        return self._write(["set-birthday", "--", name, when],
                           message=lambda r: f"siris: birthday for {r.get('title', name)}")

    def decide(self, text: str, why: str = "", project: str = "", source: str = "") -> dict:
        """Record a decision in the Decision Log (and the project's ## Decisions)."""
        args = ["decide", text] + (["--why", why] if why else []) + (["--project", project] if project else []) \
            + (["--source", source] if source else [])
        return self._write(args, message=lambda r: f"siris: decision recorded ({text[:60]})")

    def project_status(self, title: str, status: str) -> dict:
        """Set a project active, on-hold or done (done moves it to 04-Archive)."""
        return self._write(["project-status", title, status], message=lambda r: f"siris: {r['title']} is {r['status']}")

    def readiness(self, write: bool = False) -> Any:
        """How rebuild-ready each app note is; `write` puts the table in the Home Lab Rebuild Guide."""
        if write:
            return self._write(["readiness", "--write"], message=lambda r: "siris: rebuild readiness")
        return self._engine_call(["readiness", "--output", "json"])

    def compact(self, title: str | None = None, keep: int = 6, apply: bool = False, min_kb: int = 20) -> list[dict]:
        """Move big notes' older updates into their history notes (dry run unless `apply`)."""
        args = ["compact"] + ([title] if title else ["--all", "--min-kb", str(min_kb)]) + ["--keep", str(keep)]
        if not apply:
            return self._engine_call(args)
        return self._write(args + ["--apply"], message=lambda r: "siris: moved older updates of "
                           + ", ".join(x["title"] for x in r if x.get("moved")))

    def app_updates(self, keep: int = 2) -> list[dict]:
        """Every app's note and how many updates would move to its history, its release log (engine 3.41)."""
        return self._engine_call(["compact", "--apps", "--keep", str(keep)])

    def week(self, days: int = 7) -> dict:
        """What the notes recorded lately, in their own words (engine 3.41): `projects` (GVW, by name), `work`, `life`
        and `home_lab` ({note, date, text}), `apps` ({updates, versions}) and `decisions` ({date, text})."""
        self._maybe_pull()
        return self._engine_call(["week", "--days", str(days)])

    def lessons(self, start: str, end: str) -> list[dict]:
        """Lessons the notes wrote down between two days, newest first: {date, note, group, text} (engine 3.85)."""
        self._maybe_pull()
        return self._engine_call(["lessons", "--from", start, "--to", end])

    def brief(self, topic: str) -> dict:
        """One page on a topic (engine 3.85): `markdown`, and the same as parts (now, updates, decisions, people, tasks…)."""
        self._maybe_pull()
        return self._engine_call(["brief", "--output", "json", "--", topic])

    def past(self, title: str, on: str, to: str = "") -> dict:
        """What a note said on a day, and what was `added` and `removed` by `to`, or by now (engine 3.85, from git)."""
        self._maybe_pull()
        return self._engine_call(["past", f"--on={on}", *([f"--to={to}"] if to else []), "--", title])

    def year(self, year: int) -> dict:
        """The year in review (engine 3.85): `markdown`, decisions with their outcomes, lessons, finished, learned."""
        self._maybe_pull()
        return self._engine_call(["year", "--output", "json", str(year)])

    def stale(self, limit: int = 10) -> list[dict]:
        """Facts likely out of date, the likeliest first: {title, kind, detail, as_of, days} (engine 3.85)."""
        self._maybe_pull()
        return self._engine_call(["stale", "--limit", str(limit)])

    def still_true(self, title: str, fact: str) -> dict:
        """Brad says a fact `stale` found still holds: it isn't asked about for six months."""
        return self._write(["still-true", "--", title, fact], message=lambda r: f"siris: {r['title']} still true")

    def question_learned(self, question: str, note: str) -> dict:
        """Remember that `note` answers `question`: search puts it first, and the recall check asks it (engine 3.41)."""
        return self._write(["question", "--note", note, "--", question], message=lambda r: f"siris: {r['note']} answers a question Brad asked")

    def prune_links(self, apply: bool = False) -> dict:
        """Weak automatic links on the busiest notes (removed only with `apply`)."""
        if not apply:
            return self._engine_call(["prune-links"])
        return self._write(["prune-links", "--apply"], message=lambda r: f"siris: pruned {r['count']} weak links")

    def render_map(self) -> str:
        """The vault's interactive mind map as one self-contained HTML page,
        drawn fresh from the notes as they are now."""
        self._maybe_pull()
        with self._lock:
            self._engine_call(["graph"], raw=True)
            return (self.path / "_site" / "index.html").read_text(encoding="utf-8")

    def learned_today(self, date: str) -> list[dict[str, str]]:
        """What the brain learned or updated on `date` (YYYY-MM-DD), from the
        "🧠 Learned [[X]]" lines in the vault's activity log (`brain.py log`).
        A vault from before the activity log kept them in that day's daily
        note instead, so that's read when the engine has no `log` command."""
        self._maybe_pull()
        try:
            text = "\n".join(e.get("line", "") for e in self._engine_call(["log", "--date", date, "--output", "json"]))
        except SecondBrainError:
            note = self.get_note(date)
            if note is None or note.get("title") != date:
                return []
            text = note.get("body", "")
        seen: dict[str, str] = {}
        for action, title in re.findall(r"🧠 (Learned|Updated) \[\[([^\]|#]+)", text):
            seen.setdefault(title, action.lower())
        return [{"title": t, "action": a} for t, a in seen.items()]

    # ---------- git sync ----------

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        name, email = self._author
        with self._git_file_lock():
            return self._run(
                ["git", "-C", str(self.path), "-c", f"user.name={name}", "-c", f"user.email={email}", *args],
                capture_output=True,
                text=True,
                timeout=self._timeout,
            )

    @contextlib.contextmanager
    def _git_file_lock(self, wait: float = 120.0):
        """The vault's cross-process git lock (the engine's upkeep.git_lock uses the same file), so
        SirisAI, the hourly Obsidian sync and engine scripts never pull at the same moment."""
        lock = self.path / ".git" / "siris-git.lock"
        if not lock.parent.is_dir():
            yield
            return
        with open(lock, "a") as f:
            end = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() > end:
                        yield   # better a rare clash than a hung reply
                        return
                    time.sleep(0.3)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def _schedule_commit(self) -> None:
        if self._commit_timer is None or not self._commit_timer.is_alive():
            self._commit_timer = threading.Timer(self._commit_interval, self._flush_commits)
            self._commit_timer.daemon = True
            self._commit_timer.start()

    def _flush_commits(self) -> None:
        with self._lock:
            summary = self._pending_summary()
            if not summary:
                return
            self._commit(summary)
        self._schedule_push()

    def _pending_summary(self) -> str:
        messages, self._pending_messages = self._pending_messages, []
        if len(messages) <= 1:
            return messages[0] if messages else ""
        parts = list(dict.fromkeys(m.removeprefix("siris: ") for m in messages))
        return f"siris: {len(messages)} changes -- " + "; ".join(parts)

    def _sync_failed(self, what: str, proc: subprocess.CompletedProcess) -> None:
        self.last_sync_error = f"git {what} failed: {(proc.stderr or proc.stdout).strip()[:300]}"
        logger.warning("Second brain %s", self.last_sync_error)

    def _maybe_pull(self) -> None:
        """Start a background pull if one is due and none is running."""
        if not self.git_sync or (self._last_pull is not None and time.monotonic() - self._last_pull < self._pull_interval):
            return
        if self._pull_thread is not None and self._pull_thread.is_alive():
            return
        self._last_pull = time.monotonic()  # claim this interval now, so callers don't start a second pull
        self._pull_thread = threading.Thread(target=self._locked_pull, name="second-brain-pull", daemon=True)
        self._pull_thread.start()

    def _locked_pull(self) -> None:
        with self._lock:
            self._pull()
        if self._push_pending.is_set():   # changes were committed on the way
            self._schedule_push()

    def _pull(self) -> None:
        # 4.58.2: commit first. Commits are gathered for a while, so a pull used to set unsaved changes aside and put them
        # back afterwards; when both sides had touched a file that left "<<<<<<<" in it, and the next commit kept it. Seven
        # files had that, and on 20 Dec 2026 the broken .deleted.json stopped every save.
        pending = self._pending_summary()
        if self._git("status", "--porcelain").stdout.strip():
            self._commit(pending or "siris: local changes before syncing")
            self._push_pending.set()
        proc = self._git("pull", "--rebase", "--quiet")
        self._last_pull = time.monotonic()
        for _ in range(MAX_REBASE_STEPS):
            if proc.returncode == 0 or not self._unmerged():
                break
            if not self._join_both_sides():
                break
            proc = self._git("-c", "core.editor=true", "rebase", "--continue")
        if proc.returncode != 0:
            self._sync_failed("pull", proc)
            if (self.path / ".git" / "rebase-merge").exists() or (self.path / ".git" / "rebase-apply").exists():
                self._git("rebase", "--abort")   # as it was before; nothing half merged

    def _unmerged(self) -> list[str]:
        return [f for f in self._git("diff", "--name-only", "--diff-filter=U", "-z").stdout.split("\0") if f]

    def _join_both_sides(self) -> bool:
        """Settle a clash by keeping what each side added: lines of a note, entries of a JSON list. False when it can't."""
        for name in self._unmerged():
            sides = []
            for stage in (1, 2, 3):   # what both started from, theirs, ours
                shown = self._git("show", f":{stage}:{name}")
                sides.append(shown.stdout if shown.returncode == 0 else None)
            base, theirs, ours = sides
            if theirs is None or ours is None:   # one side deleted it: keep the copy there is
                joined = theirs if theirs is not None else ours
            elif name.endswith(".json"):
                joined = _join_json(base, theirs, ours)
            else:
                joined = self._join_lines(base or "", theirs, ours)
            if joined is None:
                return False
            (self.path / name).write_text(joined, encoding="utf-8")
            if self._git("add", "--", name).returncode != 0:
                return False
        return True

    def _join_lines(self, base: str, theirs: str, ours: str) -> str | None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / n for n in ("theirs", "base", "ours")]
            for path, text in zip(paths, (theirs, base, ours), strict=True):
                path.write_text(text, encoding="utf-8")
            proc = self._git("merge-file", "-p", "--union", *map(str, paths))
        return proc.stdout if proc.returncode == 0 else None

    def _commit(self, message: str) -> None:
        self._git("add", "-A")
        proc = self._git("commit", "--quiet", "-m", message[:200])
        if proc.returncode != 0 and "nothing to commit" not in (proc.stdout + proc.stderr):
            self._sync_failed("commit", proc)

    def _schedule_push(self) -> None:
        """Coalesce pushes: a learn while a push is running just marks
        another push as due, rather than queueing one push per write."""
        self._push_pending.set()
        if self._push_thread is None or not self._push_thread.is_alive():
            self._push_thread = threading.Thread(target=self._push_loop, name="second-brain-push", daemon=True)
            self._push_thread.start()

    def _push_loop(self) -> None:
        while self._push_pending.is_set():
            self._push_pending.clear()
            with self._lock:
                proc = self._git("push", "--quiet")
                if proc.returncode != 0:
                    # Someone else pushed first (a Claude Code session, another device): rebase onto it once.
                    self._pull()
                    proc = self._git("push", "--quiet")
                if proc.returncode == 0:
                    self.last_sync_error = None
                    self.last_push_ok = time.time()
                else:
                    self._sync_failed("push", proc)

    def flush(self, timeout: float = 30.0) -> None:
        """Wait for background pulls and pushes to finish (tests, shutdown)."""
        if self._commit_timer is not None and self._commit_timer.is_alive():
            self._commit_timer.cancel()
            self._flush_commits()
        for thread in (self._pull_thread, self._push_thread):
            if thread is not None:
                thread.join(timeout)
        # A push started after a pull we just waited on: wait for that too.
        if self._push_thread is not None:
            self._push_thread.join(timeout)

    def close(self) -> None:
        self.flush(timeout=10.0)
        if self._warm is not None:
            self._warm.close()
