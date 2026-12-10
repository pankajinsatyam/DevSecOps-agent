"""
Read-only tools the PR review agent can call to look BEYOND the diff.

This is the main thing PR-Agent does not do: PR-Agent sends only the diff
(plus a few nearby lines) to the LLM. Our agent can decide on its own to
open another file, search for where a method is used, or list a folder.

All tools are locked to one folder (the checked-out PR code) and can only read.
"""

import re
from pathlib import Path

from langchain_core.tools import tool

MAX_LINES = 200  # most lines one read_file call returns
MAX_MATCHES = 40  # most lines one search_code call returns
SKIP_DIRS = {".git", "node_modules", "target", "dist", "build", ".venv"}


def _inside(root: Path, path: str) -> Path | None:
    """Turn a relative path into a full path, but only if it stays inside root.
    Returns None for tricks like '../../etc/passwd'."""
    full = (root / path).resolve()
    return full if full == root or root in full.parents else None


def _code_files(root: Path):
    """Walk the project and yield text-like files, skipping build/vendor folders."""
    for p in root.rglob("*"):
        if p.is_file() and not any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            yield p


def make_code_tools(root: Path) -> list:
    """Create the three tools, all locked to the `root` folder."""
    root = root.resolve()

    @tool
    def read_file(path: str, start_line: int = 1, end_line: int = 200) -> str:
        """Read part of a file from the repo (lines are numbered).
        Use it to see code the diff does not show: a called method, a config file,
        a class definition. Path is relative to the repo root, e.g.
        'file-app/src/main/java/com/pankaj/fileapp/FileService.java'."""
        full = _inside(root, path)
        if full is None:
            return "Error: that path is outside the repo."
        if not full.is_file():
            return f"Error: {path} not found. Try list_files or search_code."
        lines = full.read_text(errors="ignore").splitlines()
        start = max(start_line, 1)
        end = min(end_line, start + MAX_LINES - 1, len(lines))
        body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))
        return f"{path} (lines {start}-{end} of {len(lines)})\n{body}"

    @tool
    def search_code(pattern: str, file_glob: str = "*") -> str:
        """Search the whole repo for a word or regex, e.g. 'getAllFiles' or 'fetch\\('.
        Use it to find where a method is defined or who calls it.
        file_glob narrows the files, e.g. '*.java' or '*.vue'."""
        try:
            regex = re.compile(pattern)
        except re.error as err:
            return f"Error: bad regex ({err}). Try a plain word."
        hits = []
        for p in _code_files(root):
            if not p.match(file_glob):
                continue
            try:
                for n, line in enumerate(p.read_text(errors="ignore").splitlines(), 1):
                    if regex.search(line):
                        hits.append(f"{p.relative_to(root)}:{n}: {line.strip()}")
                        if len(hits) >= MAX_MATCHES:
                            return "\n".join(hits) + "\n...[more matches cut]"
            except OSError:
                continue
        return "\n".join(hits) or "No matches."

    @tool
    def list_files(folder: str = ".") -> str:
        """List files under a folder of the repo (relative path), to learn the layout."""
        full = _inside(root, folder)
        if full is None or not full.is_dir():
            return f"Error: folder {folder} not found."
        names = sorted(str(p.relative_to(root)) for p in _code_files(full))
        return "\n".join(names[:150]) or "Empty folder."

    return [read_file, search_code, list_files]
