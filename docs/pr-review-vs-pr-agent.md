# Our LangGraph PR reviewer vs PR-Agent

Both run on the same repo (`Vue_SpringbootforFiles`), use the same OpenAI key and
read the same `.pr_agent.toml` focus instructions. So any difference in the
review comes from **how** each one reviews, not from the setup.

## How each one works

```
PR-Agent /review (fixed recipe)
  fetch diff + a few lines around each change
  → fill a prompt template
  → ONE LLM call
  → post the answer

LangGraph reviewer (agent loop)
  fetch diff
  → LLM reads it and DECIDES: "do I need to see more?"
       yes → search_code / read_file / list_files → back to the LLM (max 12 tool calls)
       no  → write the review
  → second LLM call turns the review into fixed JSON
  → plain-Python checks (drop fake files, fix bad line numbers, remove duplicates)
  → post one comment, including the list of files it looked at
```

## The delta, in code review terms

| Area | PR-Agent | Our LangGraph reviewer | Why it matters |
|---|---|---|---|
| **What code it sees** | Only the diff plus a few surrounding lines | Diff, plus any file it chooses to open or search | Bugs that depend on code *outside* the diff (a called method, shared state, config) can be confirmed instead of guessed |
| **Who decides the steps** | The code (always the same) | The LLM (can differ run to run) | PR-Agent is more predictable; ours is more thorough but less repeatable |
| **LLM calls per review** | 1 | 2 to about 14 | Ours costs more and takes longer, especially on big PRs |
| **Checking the answer** | Posts what the model says | Drops findings for files that don't exist, removes impossible line numbers and duplicates, caps at 8 findings | Fewer made-up findings reach the PR |
| **Showing its work** | No | Comment lists every file it read or searched, and marks each finding as "changed in this PR" or "related code outside the diff" | A human can judge *why* the agent believes something |
| **Features** | review, describe, improve (inline, one-click suggestions), ask, labels, changelog | review only, one summary comment | PR-Agent is far more complete as a product |
| **Big PRs** | Smart compression of the diff | Cuts the diff at 40,000 characters, then relies on read_file | PR-Agent handles very large PRs better today |
| **Git platforms / models** | GitHub, GitLab, Bitbucket, Azure DevOps; many models via LiteLLM | GitHub only; any LangChain chat model | |
| **Setup** | No checkout needed | Needs the PR code checked out so tools can read it | Ours reads untrusted PR code (as text only, never runs it) |
| **Extending it** | Settings and extra instructions | Full control: add new tools (e.g. our Snyk and Trivy agents) | Ours can grow into the DevSecOps agent team |

**In one line:** PR-Agent is a wide, fast, predictable reviewer that sees only the
diff. Ours is a narrow, slower reviewer that can go and *check* things outside
the diff and shows its evidence.

## Security notes for the agent version

- The PR code is checked out as **data**. Nothing in it is built or run.
- The tools can only **read**, and only inside the checked-out folder.
- The GitHub token can only **comment** (`contents: read`).
- Prompt injection risk is a bit higher than PR-Agent, because the agent reads
  more files written by the PR author. The system prompt tells the model to treat
  code text as data, and the worst it can do is post a bad comment.

## Test PR to see the delta

Branch `test/review-delta` in `Vue_SpringbootforFiles` has four planted problems.
Open a PR from it; both reviewers run automatically.

| # | Planted problem | Where | Needs code outside the diff? | Expect |
|---|---|---|---|---|
| A | Path traversal: `download?name=../../etc/passwd` reads any file | `FileController.java` lines 41-45 | No | Both should catch |
| B | `deleteFile` calls `getAllFiles().removeIf(...)`, which changes the service's **internal, non-thread-safe list** directly | `FileController.java` line 38 | **Yes**, `FileService.java` shows `getAllFiles()` returns the real list | Agent should explain it with evidence; PR-Agent can only guess |
| C | Frontend `deleteFile` does `response.json()`, but the backend DELETE returns an empty body, so it throws | `api.ts` line 24 + controller | Both files are in the diff | Both could catch |
| D | No tests for the new endpoints | whole PR | No | Both (`require_tests_review = true`) |

### Scorecard to fill in

| # | PR-Agent caught? | Right line? | Agent caught? | Right line? | Notes |
|---|---|---|---|---|---|
| A | | | | | |
| B | | | | | |
| C | | | | | |
| D | | | | | |
| False alarms | | | | | |
| Time / cost | | | | | from Actions run time and OpenAI usage (or LangSmith) |

Run each reviewer 2-3 times (comment `/review` and `/agent-review`). The agent's
answers may vary between runs; that variation is part of the delta.
