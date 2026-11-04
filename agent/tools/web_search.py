import asyncio
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Literal

from agents import function_tool

# Self-hosted SearXNG (k8s/searxng.yaml). Same result shape as most search APIs:
# results[].title / url / content.
MAX_RESULTS = 5
SNIPPET_CHARS = 400
TIMEOUT_SECONDS = 15  # > SearXNG outgoing.max_request_timeout


def _is_configured(*_):
    # Hide the tool from the model entirely when it cannot work.
    return bool(os.environ.get("SEARXNG_URL"))


def _fetch(query: str, category: str) -> dict:
    # ponytail: stdlib urllib, swap for httpx if we ever need retries/pooling
    params = urllib.parse.urlencode(
        {"q": query, "format": "json", "safesearch": 1, "categories": category}
    )
    url = f"{os.environ['SEARXNG_URL'].rstrip('/')}/search?{params}"
    # SearXNG's bot detection wants a client IP header; POD_IP comes from the Deployment.
    headers = {"X-Real-IP": os.environ.get("POD_IP", "127.0.0.1")}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
        return json.load(resp)


def format_results(results: list[dict]) -> str:
    if not results:
        return "No results found. Try a shorter or differently worded query."
    lines = []
    for i, r in enumerate(results, 1):
        snippet = " ".join(r.get("content", "").split())[:SNIPPET_CHARS]
        lines.append(
            f"{i}. {r.get('title', '').strip()}\n   URL: {r.get('url', '')}\n   {snippet}"
        )
    return "\n\n".join(lines)


@function_tool(is_enabled=_is_configured)
async def web_search(
    query: str, category: Literal["general", "news", "science", "it"]
) -> str:
    """Search the web for current information.

    Use this when the question is about recent events, news, prices, versions,
    schedules, or anything that may have changed since your training data, or
    when the user asks you to look something up or share a link. Do not use it
    for general knowledge, conversation, or questions about the Slack workspace.

    Write the query like a search engine query: a few specific keywords, not a
    full sentence. Run separate searches for separate questions.

    Returns a numbered list of results with title, URL and a short snippet.
    Cite the URLs you relied on in your answer.

    Args:
        query: The search query, 2-10 keywords.
        category: Which engines to ask. "general" for most questions; "news" for
            current events; "science" for papers, datasets and research
            (arXiv, Crossref, Semantic Scholar, PubMed); "it" for programming,
            packages and software questions (Stack Overflow, GitHub, PyPI, MDN).
    """
    query = query.strip()
    if not query:
        return "Search query was empty. Provide a few keywords."
    try:
        data = await asyncio.to_thread(_fetch, query, category)
    except urllib.error.HTTPError as e:
        return f"Search failed (HTTP {e.code}). Tell the user you could not search right now."
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return f"Search failed ({e}). Tell the user you could not search right now."
    return format_results(data.get("results", [])[:MAX_RESULTS])
