import asyncio
import json
import sys

from agents.tool_context import ToolContext

from agent.tools import web_search
from agent.tools.web_search import format_results


def test_web_search_formats_results_and_hides_without_key(monkeypatch):
    # The package re-exports the tool under the module's name, so fetch the module itself.
    ws = sys.modules["agent.tools.web_search"]

    monkeypatch.delenv("SEARXNG_URL", raising=False)
    assert ws._is_configured(None, None) is False
    monkeypatch.setenv("SEARXNG_URL", "http://localhost:8080")
    assert ws._is_configured(None, None) is True

    monkeypatch.setattr(
        ws,
        "_fetch",
        lambda q, c: {
            "results": [
                {
                    "title": " Py 3.14 ",
                    "url": "https://x.y/a",
                    "content": "a  b\n c" * 200,
                }
            ]
            * 8  # more than MAX_RESULTS, to check the cap
        },
    )
    out = asyncio.run(
        web_search.on_invoke_tool(
            ToolContext(
                None, tool_name="web_search", tool_call_id="c1", tool_arguments="{}"
            ),
            json.dumps({"query": "py", "category": "general"}),
        )
    )
    assert out.startswith("1. Py 3.14\n   URL: https://x.y/a\n   a b c")
    assert out.count("URL:") == 5  # capped at MAX_RESULTS
    assert len(out) < 5 * 500
    assert "No results" in format_results([])
