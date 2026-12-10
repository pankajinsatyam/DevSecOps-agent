"""
Offline test for the PR review agent: no OpenAI key and no GitHub needed.

A fake LLM plays back a script (ask for search_code, then read_file, then answer),
so we can check that the graph loops through the tools, that verify() cleans up
bad findings, and that the comment is built. Run with:  python -m pytest tests -q
"""

from pathlib import Path

from langchain_core.messages import AIMessage

from agents.pr_review_agent import (
    MAX_TOOL_CALLS,
    ReviewResult,
    build_pr_review_agent,
    number_patch,
)

# A tiny project on disk for the tools to read
SERVICE = """public class FileService {
    private final List<FileItem> files = new ArrayList<>();
    public List<FileItem> getAllFiles() {
        return files;
    }
}
"""
CONTROLLER_PATCH = """@@ -1,3 +1,7 @@
 public class FileController {
+    @DeleteMapping("/files/{id}")
+    public void deleteFile(@PathVariable int id) {
+        fileService.getAllFiles().removeIf(f -> f.id() == id);
+    }
 }"""


class FakeLLM:
    """Stands in for ChatOpenAI. Returns scripted answers one by one."""

    def __init__(self, replies, structured):
        """replies: AIMessages to return in order. structured: the ReviewResult to return."""
        self.replies = list(replies)
        self.structured = structured
        self.calls = 0

    def bind_tools(self, tools):
        """Real models attach tool schemas here; the fake just returns itself."""
        return self

    def invoke(self, messages):
        """Return the next scripted reply."""
        self.calls += 1
        return self.replies.pop(0)

    def with_structured_output(self, schema):
        """Return an object whose invoke() gives back the prepared ReviewResult."""
        fake = self

        class _Structured:
            """Small wrapper so the graph can call .invoke() on it."""

            def invoke(self, messages):
                """Return the prepared structured review."""
                return fake.structured

        return _Structured()


def make_repo(tmp_path: Path) -> Path:
    """Write the tiny project files into a temp folder."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src/FileService.java").write_text(SERVICE)
    (tmp_path / "src/FileController.java").write_text(
        "public class FileController {\n"
        '    @DeleteMapping("/files/{id}")\n'
        "    public void deleteFile(@PathVariable int id) {\n"
        "        fileService.getAllFiles().removeIf(f -> f.id() == id);\n"
        "    }\n}\n"
    )
    return tmp_path


def finding(**over):
    """Build one finding dict with sensible defaults, overriding some fields."""
    base = dict(
        file="src/FileController.java",
        line=4,
        severity="high",
        category="bug",
        title="Controller mutates service's internal list",
        problem="getAllFiles() returns the internal ArrayList, so removeIf changes shared state without locking.",
        fix="Add a removeFile(id) method in FileService and make the list thread-safe.",
        evidence="Read FileService.java: getAllFiles returns the field directly.",
    )
    base.update(over)
    return base


def run_agent(tmp_path, replies, findings):
    """Build the graph with the fake LLM and run it on the sample PR."""
    repo = make_repo(tmp_path)
    structured = ReviewResult(summary="Adds delete.", effort=2, has_tests=False, findings=findings)
    llm = FakeLLM(replies, structured)
    agent = build_pr_review_agent(llm, repo)
    start = {
        "pr": {"repo": "me/app", "number": 7, "title": "Add delete", "body": "", "head_sha": "abc"},
        "files": [{"filename": "src/FileController.java", "status": "modified", "patch": CONTROLLER_PATCH}],
        "extra_instructions": "Focus on security.",
    }
    return agent.invoke(start, {"recursion_limit": 60}), llm


def test_number_patch_gives_new_file_line_numbers():
    """Added lines 2-5 in the new file should be marked as changed."""
    text, changed = number_patch(CONTROLLER_PATCH)
    assert changed == {2, 3, 4, 5}
    assert '   4 +        fileService.getAllFiles()' in text


def test_agent_uses_tools_then_verifies(tmp_path):
    """The agent searches, reads a file outside the diff, then answers.
    verify() must drop a made-up file, fix a bad line number and remove a duplicate."""
    replies = [
        AIMessage("", tool_calls=[{"name": "search_code", "args": {"pattern": "getAllFiles"}, "id": "1"}]),
        AIMessage("", tool_calls=[{"name": "read_file", "args": {"path": "src/FileService.java"}, "id": "2"}]),
        AIMessage("Found: controller mutates the service list (src/FileController.java line 4)."),
    ]
    findings = [
        finding(),
        finding(),  # exact duplicate -> removed
        finding(file="src/DoesNotExist.java", title="Made up"),  # file missing -> dropped
        finding(file="src/FileService.java", line=999, severity="medium", title="List not thread-safe"),
    ]
    result, _ = run_agent(tmp_path, replies, findings)

    tool_results = [m for m in result["messages"] if m.type == "tool"]
    assert "src/FileService.java:3" in tool_results[0].content  # search found the method
    assert "return files;" in tool_results[1].content  # read_file saw code outside the diff

    kept = result["review"]["findings"]
    assert [f["title"] for f in kept] == ["Controller mutates service's internal list", "List not thread-safe"]
    assert kept[0]["in_diff"] is True  # line 4 was changed in the PR
    assert kept[1]["line"] is None and kept[1]["in_diff"] is False  # 999 was impossible

    comment = result["comment"]
    assert "changed in this PR" in comment and "related code outside the diff" in comment
    assert "`read_file` src/FileService.java" in comment
    assert "https://github.com/me/app/blob/abc/src/FileController.java#L4" in comment


def test_tool_budget_forces_an_answer(tmp_path):
    """If the model keeps asking for tools, it is cut off after MAX_TOOL_CALLS."""
    ask = lambda i: AIMessage("", tool_calls=[{"name": "list_files", "args": {}, "id": str(i)}])
    replies = [ask(i) for i in range(MAX_TOOL_CALLS)] + [AIMessage("Final review: looks fine.")]
    result, _ = run_agent(tmp_path, replies, [])
    assert result["tool_calls_used"] == MAX_TOOL_CALLS
    assert "No problems found" in result["comment"]


def test_read_file_cannot_escape_repo(tmp_path):
    """The read_file tool must refuse paths outside the repo folder."""
    from common.code_tools import make_code_tools

    read_file = make_code_tools(make_repo(tmp_path))[0]
    assert "outside the repo" in read_file.invoke({"path": "../../etc/passwd"})
