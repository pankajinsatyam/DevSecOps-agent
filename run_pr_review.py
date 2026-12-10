"""
Run the PR review agent on one pull request.

In GitHub Actions (see the workflow in the target repo) it gets everything from
environment variables. You can also run it by hand from a Codespace:

    export GITHUB_TOKEN=...  OPENAI_API_KEY=...
    export GITHUB_REPOSITORY=pankajinsatyam/Vue_SpringbootforFiles
    export PR_NUMBER=3
    export REPO_PATH=/path/to/checked-out/pr/code
    export DRY_RUN=true          # print the comment instead of posting it
    python run_pr_review.py
"""

import os
import sys
from pathlib import Path

from agents.pr_review_agent import build_pr_review_agent, explored_steps
from common import github_pr
from common.llm import get_llm


def main():
    """Load the PR from GitHub, run the graph, then post (or print) the comment."""
    repo = os.environ["GITHUB_REPOSITORY"]
    number = int(os.environ["PR_NUMBER"])
    repo_root = Path(os.environ.get("REPO_PATH", ".")).resolve()
    dry_run = os.getenv("DRY_RUN", "false").lower() == "true"

    # 1. Collect the PR data (plain code, no LLM yet)
    pr = github_pr.get_pr(repo, number)
    pr["repo"] = repo
    files = github_pr.keep_reviewable(github_pr.get_changed_files(repo, number))
    extra = github_pr.read_review_settings(repo, pr["base_branch"])
    print(f"Reviewing {repo}#{number}: {pr['title']} ({len(files)} files)")

    if not files:
        print("Nothing reviewable in this PR (only deleted, binary or lock files).")
        return

    # 2. Run the graph
    agent = build_pr_review_agent(get_llm(), repo_root)
    start = {"pr": pr, "files": files, "extra_instructions": extra}
    # recursion_limit = max graph steps; the tool budget inside the agent stops it earlier
    result = agent.invoke(start, {"recursion_limit": 40})

    for step in explored_steps(result["messages"]):
        print("  ->", step)
    print(f"Findings after checks: {len(result['review']['findings'])}")

    # 3. Post the comment
    if dry_run:
        print("\n" + result["comment"])
    else:
        url = github_pr.post_or_update_comment(repo, number, result["comment"])
        print(f"Posted review: {url}")


if __name__ == "__main__":
    sys.exit(main())
