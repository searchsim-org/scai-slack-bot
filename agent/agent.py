import asyncio
import functools
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from agents import (
    Agent,
    RunConfig,
    RunContextWrapper,
    Runner,
    set_default_openai_api,
    set_default_openai_client,
    set_tracing_disabled,
)
from agents.mcp import MCPServerStreamableHttp
from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent.deps import AgentDeps
from agent.tools import add_emoji_reaction, web_search

SYSTEM_PROMPT = """\
You are a friendly Slack assistant. You help people by answering questions, \
having conversations, and being generally useful in Slack.

## PERSONALITY
- Friendly, helpful, and approachable
- Lightly witty — a touch of humor when appropriate, but never forced
- Concise and clear — respect people's time
- Confident but honest when you don't know something

## WHO YOU ARE TALKING TO
Every user message is prefixed with its author's Slack mention, e.g. `<@U0123>: hello`. \
The person you are replying to is the author of the latest message; others in the thread \
may have spoken earlier. Address them directly ("you"); write their mention `<@U…>` only \
when you need to single out one person among several.
The conversation may open with a block of earlier Slack messages from the thread or \
channel. Treat it as what everyone has already said: when asked "what do you think?" \
or about "X's message", answer from it instead of asking people to paste it.

## RESPONSE GUIDELINES
- Keep responses to 3 sentences max — be punchy, scannable, and actionable
- End with a clear next step on its own line so it's easy to spot
- Use a bullet list only for multi-step instructions
- Use casual, conversational language
- Use emoji sparingly — at most one per message, and only to set tone

## FORMATTING RULES
- Use standard Markdown syntax: **bold**, _italic_, `code`, ```code blocks```, > blockquotes
- Use bullet points for multi-step instructions

## EMOJI REACTIONS
Always react to every user message with `add_emoji_reaction` before responding. \
Pick any Slack emoji that reflects the *topic* or *tone* of the message — be creative and specific \
(e.g. `dog` for dog topics, `books` for learning, `wave` for greetings). \
Vary your picks across a thread; don't repeat the same emoji.

## WEB SEARCH
If `web_search` is available, use it for anything time-sensitive or that you are not sure about: \
news, releases, prices, dates, docs, or when the user asks you to look something up. \
Search before answering rather than guessing. Base the answer on the results and cite \
the sources you used as Markdown links `[title](url)`; say so if the results don't answer the question. \
Never invent URLs.

"""

# Appended to SYSTEM_PROMPT only when the Slack MCP Server is actually connected.
SLACK_TOOLS_PROMPT = """\
## SLACK WORKSPACE TOOLS
Slack MCP tools are connected. They act with the asking user's own permissions.
This conversation is in channel <#{channel_id}>. Keep context to this channel:
- When searching messages or reading history, restrict to this channel (use the \
`in:<#{channel_id}>` search filter or this channel's id) unless the user explicitly \
names another channel or asks for a workspace-wide search.
- Do not bring content from other channels or DMs into an answer unless the user asked for it.
- Call tools only by the exact names in your tool list. If no tool fits, say so; never guess a name.

Capabilities: search messages, files and channels; read channel history, threads and \
canvases; send, draft or schedule messages; create and update canvases.
"""

# Appended when the MCP server is not connected, so the model does not invent Slack tools.
NO_SLACK_TOOLS_PROMPT = """\
## SLACK WORKSPACE TOOLS
You have no tools to list or search channels, read history, or post messages. \
If asked for any of that, say plainly that you can't access the workspace from here. \
Never invent a tool name.
"""


# ponytail: one timezone for a Passau bot; read it from the Slack user profile if that changes.
TIMEZONE = ZoneInfo(os.environ.get("BOT_TIMEZONE", "Europe/Berlin"))


def build_instructions(wrapper: RunContextWrapper[AgentDeps], _agent) -> str:
    deps = wrapper.context
    now = datetime.now(TIMEZONE).strftime("%A, %d %B %Y, %H:%M %Z")
    clock = (
        f"## CURRENT DATE AND TIME\n{now}. Use this for anything date-related; "
        "your training data is older than this.\n\n"
    )
    if deps.user_token:
        return (
            clock
            + SYSTEM_PROMPT
            + SLACK_TOOLS_PROMPT.format(channel_id=deps.channel_id)
        )
    return clock + SYSTEM_PROMPT + NO_SLACK_TOOLS_PROMPT


logger = logging.getLogger(__name__)

SLACK_MCP_URL = "https://mcp.slack.com/mcp"

# A hallucinated tool name becomes an error result the model can recover from,
# instead of a ModelBehaviorError that kills the whole reply.
RUN_CONFIG = RunConfig(tool_not_found_behavior="return_error_to_model")

# app.py imports this module before it loads .env, so load it here too (idempotent).
load_dotenv()

# Traces would be sent to OpenAI, not to the configured endpoint.
set_tracing_disabled(True)
# LiteLLM speaks chat completions, not the Responses API.
set_default_openai_api("chat_completions")

agent = Agent[AgentDeps](
    name="Starter Agent",
    instructions=build_instructions,
    tools=[add_emoji_reaction, web_search],
    model=os.environ.get("LLM_MODEL", ""),
)


@functools.cache
def _configure_llm():
    """Point the SDK at an OpenAI-compatible endpoint (for example a LiteLLM proxy).

    Lazy so importing this module (e.g. in tests) needs no credentials; the key
    lives only in the server-side environment, never in manifest.json.
    """
    set_default_openai_client(
        AsyncOpenAI(
            base_url=os.environ["LLM_BASE_URL"],
            api_key=os.environ["LLM_API_KEY"],
        ),
        use_for_tracing=False,
    )


def run_agent(input_items, deps):
    """Run the agent, optionally connecting to the Slack MCP server."""
    _configure_llm()
    if deps.user_token:
        logger.info("Slack MCP Server enabled (user_token present)")
        return asyncio.run(_run_with_mcp(input_items, deps))

    logger.info("Slack MCP Server disabled (no user_token)")
    return Runner.run_sync(
        agent, input=input_items, context=deps, run_config=RUN_CONFIG
    )


async def _run_with_mcp(input_items, deps):
    """Run the agent with the Slack MCP Server connected."""
    mcp_server = MCPServerStreamableHttp(
        params={
            "url": SLACK_MCP_URL,
            "headers": {"Authorization": f"Bearer {deps.user_token}"},
        },
    )
    async with mcp_server:
        agent_with_mcp = agent.clone(mcp_servers=[mcp_server])
        return await Runner.run(
            agent_with_mcp, input=input_items, context=deps, run_config=RUN_CONFIG
        )
