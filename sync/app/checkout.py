"""Reads a PR's code straight from git objects.

Nothing is checked out to disk, so links, hooks, filters and odd paths in a PR cannot reach this machine's files.
"""
import base64
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

SOURCE, TARGET = "refs/review/source", "refs/review/target"
BRANCH = re.compile(r"refs/heads/[^\s:~^?*\[\\\x00-\x1f]+")
NO_DIFF = re.compile(r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|uv\.lock|Pipfile\.lock|composer\.lock|Gemfile\.lock|Cargo\.lock|go\.sum|packages\.lock\.json)$"
                     r"|\.(min\.js|min\.css|map|snap|svg)$|(^|/)(node_modules|vendor|dist)/", re.I)
MAX_FILE = 1_000_000
MAX_LINES, MAX_RESULTS = 400, 100


class CheckoutError(Exception):
    pass


@dataclass(frozen=True)
class Change:
    path: str
    diff: str | None  # None: binary or generated, listed only
    lines: set[int]  # lines of the new version that the diff shows, so a comment can be placed on them
    added: int
    deleted: int


def _shown_lines(diff: str) -> set[int]:
    lines, at = set(), 0
    for row in diff.split("\n"):
        if m := re.match(r"@@ -\S+ \+(\d+)", row):
            at = int(m[1])
        elif at and row[:1] in ("+", " "):
            lines.add(at)
            at += 1
    return lines


class Checkout:
    def __init__(self, cache: Path, url: str, *, token: str, key: str):
        if not re.fullmatch(r"[\w-]+", key):
            raise CheckoutError("unexpected repository id")
        self._dir, self._url = Path(cache) / key, url
        self._env = {"PATH": os.environ.get("PATH", ""), "HOME": "/nonexistent", "LC_ALL": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
        self._auth = {}
        if token:  # through the environment: a command line is visible to other processes, a config file stays on disk
            basic = base64.b64encode(f":{token}".encode()).decode()
            self._auth = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "http.extraHeader", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
                          "GIT_CONFIG_KEY_1": "http.followRedirects", "GIT_CONFIG_VALUE_1": "false"}

    def _git(self, *args: str, timeout: int = 60, ok: tuple[int, ...] = (0,), auth: bool = False) -> str:
        command = ["git", "--git-dir", str(self._dir), "--literal-pathspecs", "-c", "core.quotePath=false", *args]
        try:
            r = subprocess.run(command, env={**self._env, **(self._auth if auth else {})}, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise CheckoutError(f"git {args[0]} took longer than {timeout} seconds") from None
        except ValueError:  # a NUL byte in an argument
            raise CheckoutError("not a valid path or text") from None
        if r.returncode not in ok:
            raise CheckoutError(f"git {args[0]} failed: {r.stderr.decode(errors='replace').strip()[:300]}")
        return r.stdout.decode(errors="replace")

    def fetch(self, source: str, target: str) -> None:
        for ref in (source, target):
            if not BRANCH.fullmatch(ref) or ".." in ref or "@{" in ref:
                raise CheckoutError("not a branch name")
        if not (self._dir / "HEAD").exists():
            self._dir.mkdir(parents=True, exist_ok=True)
            self._git("init", "--bare", "--quiet")
        self._git("fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--", self._url, f"+{source}:{SOURCE}", f"+{target}:{TARGET}", timeout=900, auth=True)
        self._head = self._git("rev-parse", "--verify", SOURCE).strip()
        self._base = self._git("merge-base", TARGET, SOURCE).strip()

    def changes(self) -> list[Change]:
        found = []
        for entry in self._git("diff", "--numstat", "-z", "--no-renames", self._base, self._head).split("\0"):
            if not entry:
                continue
            added, deleted, path = entry.split("\t", 2)
            diff, lines = None, set()
            if added != "-" and not NO_DIFF.search(path):
                text = self._git("diff", "--unified=5", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", self._base, self._head, "--", path)
                diff = text[text.find("@@"):] if "@@" in text else ""
                lines = _shown_lines(diff)
            found.append(Change(path, diff, lines, int(added) if added != "-" else 0, int(deleted) if deleted != "-" else 0))
        return found

    def _entries(self, *args: str) -> list[tuple[str, str, str]]:
        """(kind, size, path)"""
        rows = [r.split("\t", 1) for r in self._git("ls-tree", "-z", "-l", "--full-tree", *args).split("\0") if r]
        return [(meta.split()[1], meta.split()[3], path) for meta, path in rows]

    def read(self, path: str, start: int = 1, end: int | None = None) -> str:
        entry = next((e for e in self._entries(self._head, "--", path) if e[2] == path and e[0] == "blob"), None) if path else None
        if not entry:
            raise CheckoutError("no such file")
        if int(entry[1]) > MAX_FILE:
            raise CheckoutError("the file is too large to read")
        text = self._git("cat-file", "blob", f"{self._head}:{path}")
        if "\0" in text:
            raise CheckoutError("this is a binary file")
        rows, start = text.removesuffix("\n").split("\n"), max(1, start)
        last = min(len(rows), start + MAX_LINES - 1, end or len(rows))
        shown = "\n".join(f"{i}: {rows[i - 1][:500]}" for i in range(start, last + 1))
        return shown + (f"\n({len(rows)} lines in total)" if last < len(rows) and end is None else "")

    def list_files(self, folder: str = "") -> list[str]:
        folder = folder.strip("/")
        return [path for _, _, path in self._entries("-r", self._head, *(["--", folder + "/"] if folder and folder != "." else []))]

    def search(self, text: str, folder: str = "") -> list[str]:
        if not text.strip():
            raise CheckoutError("nothing to search for")
        folder = folder.strip("/")
        out = self._git("grep", "-z", "-n", "-I", "-F", "--no-color", "--full-name", "--max-count=20", "-e", text, self._head, *(["--", folder] if folder and folder != "." else []), ok=(0, 1))
        found = []
        for row in out.split("\n"):
            parts = row.split("\0", 2)
            if len(parts) == 3:
                found.append(f"{parts[0].removeprefix(self._head + ':')}:{parts[1]}: {parts[2][:300]}")
        return found[:MAX_RESULTS]
