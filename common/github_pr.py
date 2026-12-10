"""
Small helpers to talk to the GitHub REST API for one pull request.

PR-Agent does the same kind of work inside its "git_providers" code.
We keep it tiny and readable: get the PR, get the changed files,
read the review settings file, and post one comment.
"""

import base64
import os
import tomllib

import requests

API = "https://api.github.com"

# A hidden marker inside our comment, so the next run can find and update
# the same comment instead of adding a new one every time.
COMMENT_MARKER = "<!-- langgraph-pr-reviewer -->"

# Files that only add noise to a code review (lock files, images, build output).
SKIP_SUFFIXES = (".lock", "package-lock.json", ".png", ".jpg", ".svg", ".ico", ".min.js")


def _headers():
    """Build the HTTP headers. GITHUB_TOKEN comes from the GitHub Actions run."""
    return {
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def get_pr(repo: str, number: int) -> dict:
    """Get the pull request's title, description and branch names."""
    resp = requests.get(f"{API}/repos/{repo}/pulls/{number}", headers=_headers(), timeout=30)
    resp.raise_for_status()
    data = resp.json()
    return {
        "number": number,
        "title": data["title"],
        "body": data.get("body") or "",
        "head_sha": data["head"]["sha"],
        "base_branch": data["base"]["ref"],
        "html_url": data["html_url"],
    }


def get_changed_files(repo: str, number: int) -> list[dict]:
    """Get every changed file in the PR with its diff ("patch").

    GitHub returns at most 100 files per page, so we keep asking for the next
    page until a page comes back empty.
    """
    files, page = [], 1
    while True:
        resp = requests.get(
            f"{API}/repos/{repo}/pulls/{number}/files",
            headers=_headers(),
            params={"per_page": 100, "page": page},
            timeout=30,
        )
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            return files
        for f in batch:
            files.append(
                {
                    "filename": f["filename"],
                    "status": f["status"],  # added / modified / removed / renamed
                    "patch": f.get("patch", ""),  # empty for binary or very large files
                }
            )
        page += 1


def keep_reviewable(files: list[dict]) -> list[dict]:
    """Drop files that are not worth reviewing: deleted files, lock files,
    images, and files GitHub gave no text diff for."""
    return [
        f
        for f in files
        if f["status"] != "removed" and f["patch"] and not f["filename"].endswith(SKIP_SUFFIXES)
    ]


def read_review_settings(repo: str, base_branch: str) -> str:
    """Read extra review instructions from .pr_agent.toml on the BASE branch.

    We reuse PR-Agent's own settings file so both reviewers get the same focus.
    Reading from the base branch (main), not the PR branch, means a PR cannot
    change its own review rules. Returns "" if the file or setting is missing.
    """
    resp = requests.get(
        f"{API}/repos/{repo}/contents/.pr_agent.toml",
        headers=_headers(),
        params={"ref": base_branch},
        timeout=30,
    )
    if resp.status_code == 404:
        return ""
    resp.raise_for_status()
    text = base64.b64decode(resp.json()["content"]).decode()
    settings = tomllib.loads(text)
    return settings.get("pr_reviewer", {}).get("extra_instructions", "")


def post_or_update_comment(repo: str, number: int, body: str) -> str:
    """Post the review as one PR comment. If our earlier comment exists
    (found by the hidden marker), edit it instead of adding a new one.
    Returns the comment's web link."""
    body = f"{COMMENT_MARKER}\n{body}"
    resp = requests.get(
        f"{API}/repos/{repo}/issues/{number}/comments",
        headers=_headers(),
        params={"per_page": 100},
        timeout=30,
    )
    resp.raise_for_status()
    for comment in resp.json():
        if COMMENT_MARKER in (comment.get("body") or ""):
            upd = requests.patch(comment["url"], headers=_headers(), json={"body": body}, timeout=30)
            upd.raise_for_status()
            return upd.json()["html_url"]

    new = requests.post(
        f"{API}/repos/{repo}/issues/{number}/comments",
        headers=_headers(),
        json={"body": body},
        timeout=30,
    )
    new.raise_for_status()
    return new.json()["html_url"]
