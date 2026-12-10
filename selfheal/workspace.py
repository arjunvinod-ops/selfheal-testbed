"""A throwaway git copy of the testbed: inject faults, apply edits, diff, reset."""
from __future__ import annotations

import difflib
import os
import shutil
import stat
import subprocess
from pathlib import Path

from .models import Edit

SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache"}


def _force_remove(func, path, _exc):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, onexc=_force_remove)


def read_text(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def _fuzzy_span(text: str, find: str) -> tuple[int, int] | None:
    """Character span of the unique run of lines in text that equals find's lines, ignoring
    leading/trailing whitespace on each line. None if there is no match or more than one."""
    find_lines = [l.strip() for l in find.splitlines()]
    while find_lines and not find_lines[-1]:
        find_lines.pop()
    if not any(find_lines):
        return None
    lines = text.splitlines(keepends=True)
    stripped = [l.strip() for l in lines]
    n = len(find_lines)
    hits = [i for i in range(len(lines) - n + 1) if stripped[i:i + n] == find_lines]
    if len(hits) != 1:
        return None
    start = sum(len(l) for l in lines[:hits[0]])
    return start, start + sum(len(l) for l in lines[hits[0]:hits[0] + n])


def closest_snippet(text: str, find: str, context: int = 1) -> str:
    """The run of lines in text most similar to find (plus context), for retry feedback."""
    lines = text.splitlines()
    n = max(1, len(find.rstrip("\n").splitlines()))
    best, best_i = 0.0, 0
    for i in range(max(1, len(lines) - n + 1)):
        ratio = difflib.SequenceMatcher(None, "\n".join(lines[i:i + n]), find.rstrip("\n")).ratio()
        if ratio > best:
            best, best_i = ratio, i
    lo, hi = max(0, best_i - context), min(len(lines), best_i + n + context)
    return "\n".join(lines[lo:hi])


class Workspace:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.fuzzy_matches: list[str] = []
        self.relaxed: list[str] = []

    @classmethod
    def create(cls, testbed: Path, path: Path) -> "Workspace":
        remove_tree(path)
        shutil.copytree(testbed, path, ignore=shutil.ignore_patterns(*SKIP_DIRS))
        ws = cls(path)
        ws.git("init", "-q", "-b", "main")
        ws.git("config", "core.autocrlf", "false")
        ws.git("config", "user.name", "Arjun Vinod")
        ws.git("config", "user.email", "266706500+arjunvinod-ops@users.noreply.github.com")
        ws.commit("baseline")
        ws.git("tag", "baseline")
        return ws

    def git(self, *args: str, check: bool = True) -> str:
        proc = subprocess.run(
            ["git", *args], cwd=self.path, capture_output=True, text=True, encoding="utf-8"
        )
        if check and proc.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed: {proc.stderr.strip()}")
        return proc.stdout

    def head(self) -> str:
        return self.git("rev-parse", "HEAD").strip()

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.head()

    def inject(self, edits: list[Edit], fault_id: str) -> None:
        errors = self.apply_edits(edits)
        if errors:
            raise RuntimeError(f"fault {fault_id} did not apply: {errors}")
        self.commit(f"inject fault {fault_id}")
        self.git("tag", "-f", "fault")

    def reset(self, ref: str = "fault") -> None:
        self.git("reset", "-q", "--hard", ref)
        self.git("clean", "-q", "-fdx")

    def _resolve(self, rel: str) -> Path:
        target = (self.path / rel).resolve()
        root = self.path.resolve()
        if root not in target.parents or ".git" in target.relative_to(root).parts:
            raise ValueError(f"path outside workspace: {rel}")
        return target

    def apply_edits(self, edits: list[Edit]) -> list[str]:
        """Apply find/replace edits; returns a list of errors (empty on success).

        An exact match is tried first. If there is none, a unique line-by-line match that differs
        only in leading/trailing whitespace is accepted and recorded in self.fuzzy_matches.
        Two other lenient readings are recorded in self.relaxed: an empty 'find' on an existing
        file appends, and a 'find' that occurs several times replaces every occurrence.
        """
        errors = []
        self.fuzzy_matches = []
        self.relaxed = []
        for e in edits:
            try:
                target = self._resolve(e.path)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if not target.exists():
                if e.find == "":
                    write_text(target, e.replace)
                else:
                    errors.append(f"{e.path}: file does not exist")
                continue
            text = read_text(target)
            if e.find == "":
                if not e.replace:
                    errors.append(f"{e.path}: empty 'find' and empty 'replace'")
                    continue
                sep = "" if text == "" or text.endswith("\n") else "\n"
                write_text(target, text + sep + e.replace)
                self.relaxed.append(f"{e.path}: append")
                continue
            count = text.count(e.find)
            if count == 0:
                span = _fuzzy_span(text, e.find)
                if span is None:
                    errors.append(f"{e.path}: 'find' text not found: {e.find[:120]!r}\n"
                                  f"closest text actually in {e.path} (copy it exactly):\n"
                                  f"{closest_snippet(text, e.find)!r}")
                    continue
                start, end = span
                replacement = e.replace
                if text[start:end].endswith("\n") and not replacement.endswith("\n"):
                    replacement += "\n"
                write_text(target, text[:start] + replacement + text[end:])
                self.fuzzy_matches.append(e.path)
            else:
                if count > 1 and not e.replace_all:
                    self.relaxed.append(f"{e.path}: replace_all x{count}")
                write_text(target, text.replace(e.find, e.replace))
        return errors

    def edit_fits(self, edit: dict) -> bool:
        """Could this stored edit be applied to the current files? A past fix whose 'find' text is
        absent here was made for different code, however similar the failure log looked."""
        try:
            target = self._resolve(edit.get("path", ""))
        except ValueError:
            return False
        find = edit.get("find", "")
        if find == "":
            return True
        if not target.exists():
            return False
        text = read_text(target)
        return find in text or _fuzzy_span(text, find) is not None

    def text_files(self) -> dict[str, str]:
        """Every text file in the workspace, by POSIX path relative to the root."""
        files = {}
        for p in sorted(self.path.rglob("*")):
            rel = p.relative_to(self.path)
            if p.is_file() and not SKIP_DIRS.intersection(rel.parts):
                try:
                    files[rel.as_posix()] = read_text(p)
                except UnicodeDecodeError:
                    continue
        return files

    def diff(self) -> str:
        self.git("add", "-A")
        return self.git("diff", "--cached")

    def baseline_test_count(self) -> int:
        out = self.git("grep", "-c", "def test_", "baseline", "--", "tests", check=False)
        return sum(int(line.rsplit(":", 1)[1]) for line in out.splitlines() if ":" in line)

    def snapshot(self, max_file: int = 20_000, max_total: int = 60_000) -> str:
        """Concatenate the repository's small text files for the LLM prompt."""
        parts, total = [], 0
        for p in sorted(self.path.rglob("*")):
            rel = p.relative_to(self.path)
            if not p.is_file() or SKIP_DIRS.intersection(rel.parts):
                continue
            try:
                text = read_text(p)
            except UnicodeDecodeError:
                continue
            if len(text) > max_file or total + len(text) > max_total:
                parts.append(f"### {rel.as_posix()}\n(omitted: too large)")
                continue
            total += len(text)
            parts.append(f"### {rel.as_posix()}\n```\n{text}\n```")
        return "\n\n".join(parts)
