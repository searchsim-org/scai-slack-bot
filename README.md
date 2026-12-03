# scai-bot: a Slack agent on Bolt for Python and the OpenAI Agents SDK

A Slack assistant built with [Bolt for Python](https://docs.slack.dev/tools/bolt-python/) and the [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/). It talks to any OpenAI-compatible model endpoint, for example a [LiteLLM](https://docs.litellm.ai/) proxy, so the model is a configuration choice. With the [Slack MCP Server](https://github.com/slackapi/slack-mcp-server) connected it can search messages, read channels, send messages, and manage canvases.

Started from the [bolt-python-starter-agent](https://github.com/slack-samples/bolt-python-starter-agent) template.

## What it does

People reach the agent in four places.

- App Home shows a welcome message and whether the Slack MCP Server is connected.
- Direct messages get a reply in a thread. Follow-ups in the same thread keep the conversation context.
- Channel @mentions get a reply in a thread under the message. In a channel the agent answers only messages that @mention it.
- The assistant panel (Add Agent in Slack) offers suggested prompts or free text.

Every user turn is tagged with the author's Slack mention before it reaches the model, so the agent knows who is asking in a shared thread. A message that @mentions the bot inside a thread or DM is answered once, by the mention handler, even though Slack delivers it as two events.

On a mention the agent reads what was already posted before it answers. In a thread it reads the thread. For a top-level message it reads the 20 most recent channel messages. On a later mention in the same thread it reads only the messages posted since its last reply.

Two tools ship with the agent.

- `add_emoji_reaction` reacts to the message being answered with an emoji that matches its topic. About 15 percent of reactions are skipped on purpose.
- `web_search` queries a self-hosted [SearXNG](https://docs.searxng.org/) instance. The tool is hidden from the model unless `SEARXNG_URL` is set. The agent picks one of four engine groups per query: general, news, science (arXiv, Crossref, Semantic Scholar, PubMed, OpenAlex, Google Scholar) or IT (Stack Overflow, GitHub, PyPI, MDN, Docker Hub).

### Slack MCP Server

When the app runs in OAuth HTTP mode, the agent connects to the Slack MCP Server with the asking user's token and acts with that user's permissions. The system prompt restricts searches and history reads to the current channel unless the user names another one.

## Setup

You need a Slack workspace where you can install apps.

### Create the Slack app

With the Slack CLI:

```sh
slack login
slack install
```

The CLI reads `manifest.json` from this directory, creates the app and installs it.

Without the CLI, open [api.slack.com/apps/new](https://api.slack.com/apps/new), choose "From an app manifest", pick the workspace, paste the contents of `manifest.json` into the JSON tab, and click through Create and Install to Workspace.

### Environment variables

Copy `.env.sample` to `.env` and fill it in.

```sh
LLM_API_KEY=your-key
LLM_BASE_URL=https://your-llm-endpoint.example
LLM_MODEL=model-name-the-endpoint-serves
SLACK_BOT_TOKEN=xoxb-...
SLACK_APP_TOKEN=xapp-...
```

The Slack tokens come from the app settings page. The Bot User OAuth Token is under OAuth & Permissions. The app-level token is created under Basic Information, App-Level Tokens, with the `connections:write` scope. `slack run` injects both itself, so they are only needed for `python3 app.py` and for the Kubernetes deployment.

The LLM values stay on the machine that runs the app. Slack only ever sees the manifest and the Slack tokens.

### Python environment

```sh
python3 -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate
pip install -r requirements.txt
```

## Running

### Development

```sh
slack run
```

or, with the tokens in `.env`:

```sh
python3 app.py
```

Both use Socket Mode, so no public URL is needed. `slack run` stops when the terminal closes.


### Search engine configuration

`k8s/searxng-settings.yml` holds a stock SearXNG tuned for a server IP.

- Only engines that returned results from the cluster's egress address are enabled. Engines that CAPTCHA, deny or time out from a datacenter address are dropped.
- An engine that blocks the instance is suspended for 10 to 60 minutes instead of SearXNG's default 1 to 15 days, so Google and DuckDuckGo rejoin whenever they answer.
- Engines with their own index (Brave, Yep, Bing, Yandex) get a weight bump so results do not collapse when Google blocks.
- Each engine gets 4 seconds, 6 at most, with one retry over HTTP/2. Slow engines are dropped while fast ones still answer.
- The incoming rate limiter is off because the service is only reachable inside the cluster. JSON output and metrics (`/stats/errors`) are on.

There is no result cache. Add Valkey or Redis if query volume grows.

### OAuth HTTP mode

This mode runs an HTTP server instead of Socket Mode. OAuth-based distribution needs it, and so does the Slack MCP Server connection.

1. Install [ngrok](https://ngrok.com/download) and run `ngrok http 3000`. Copy the `https://*.ngrok-free.app` URL.
2. In `manifest.json`, set `socket_mode_enabled` to `false` and replace `ngrok-free.app` with your ngrok domain.
3. Create a local dev app with `slack install -E local`, or paste the edited manifest at [api.slack.com/apps/new](https://api.slack.com/apps/new).
4. From the app settings page copy Client ID, Client Secret and Signing Secret into `.env`, and set the redirect URI:

   ```sh
   SLACK_CLIENT_ID=...
   SLACK_CLIENT_SECRET=...
   SLACK_SIGNING_SECRET=...
   SLACK_REDIRECT_URI=https://YOUR_NGROK_SUBDOMAIN.ngrok-free.app/slack/oauth_redirect
   ```

5. Start it with `slack run app_oauth.py` or `python3 app_oauth.py`, then open the install URL printed in the terminal.

Each ngrok restart changes the URL. Update `manifest.json` and `SLACK_REDIRECT_URI`, then reinstall the app.

On Slack CLI versions before 4.1.0, MCP must be switched on by hand: run `slack app settings`, open Agents & AI Apps, and toggle Model Context Protocol on.

## Using the app

Open a DM with the agent and type a message, or pick one of the suggested prompts. It replies in a thread; keep writing in that thread for follow-ups.

In a channel, invite the agent with `/invite @scai-bot`, then @mention it with your question. It replies in a thread under your message.

Click Add Agent in the top right of Slack to open the assistant panel.

## Development

### Tests and linting

```sh
pytest
ruff check
ruff format
```

### Project layout

- `manifest.json` describes the Slack app: scopes, events, and features.
- `app.py` starts the Socket Mode app and registers listeners. `app_oauth.py` is the HTTP mode entry point.
- `listeners/events/` handles `app_home_opened`, `app_mention` and `message`. `listeners/actions/feedback_buttons.py` handles the thumbs up and down on replies. `listeners/views/` builds the Block Kit views.
- `agent/agent.py` defines the agent, its system prompt and how it runs, with or without the Slack MCP server. `agent/deps.py` is the dataclass handed to tools at run time. `agent/tools/` holds one file per tool.
- `thread_context/store.py` is a thread-safe SQLite history store keyed by channel and thread, with a 24 hour TTL and a cap on stored conversations. It is in memory by default. Set `STORE_PATH` to a file to keep histories across restarts; `k8s/deployment.yaml` points it at a 1Gi volume. The same file holds the code that reads earlier Slack messages for context.
- `k8s/` holds the deploy and teardown scripts, the bot and SearXNG manifests, and the SearXNG settings.
- `apps/kai-bot/` is the Slack CLI project for the second bot.

