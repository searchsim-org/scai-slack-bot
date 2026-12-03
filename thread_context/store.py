import json
import logging
import sqlite3
import threading
import time


class ConversationStore:
    """Thread-safe conversation history store, keyed by (channel_id, thread_ts).

    Backed by SQLite: in memory by default, on disk when `path` is a file, so
    histories (including tool calls and their results) survive a restart.
    Includes TTL-based cleanup and a maximum conversation limit.
    """

    def __init__(
        self,
        ttl_seconds: int = 86400,
        max_conversations: int = 1000,
        path: str = ":memory:",
    ):
        # One connection shared across Bolt's worker threads, serialized by the lock.
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        self._ttl_seconds = ttl_seconds
        self._max_conversations = max_conversations
        with self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS conversations ("
                "channel_id TEXT, thread_ts TEXT, messages TEXT, seen_ts TEXT, "
                "timestamp REAL, PRIMARY KEY (channel_id, thread_ts))"
            )

    def _get(self, column: str, channel_id: str, thread_ts: str):
        with self._lock:
            row = self._db.execute(
                f"SELECT {column} FROM conversations "
                "WHERE channel_id = ? AND thread_ts = ? AND timestamp > ?",
                (channel_id, thread_ts, time.time() - self._ttl_seconds),
            ).fetchone()
        return row and row[0]

    def get_history(self, channel_id: str, thread_ts: str) -> list | None:
        """Retrieve conversation history for a thread.

        Returns None if no history exists or if the history has expired.
        """
        messages = self._get("messages", channel_id, thread_ts)
        return None if messages is None else json.loads(messages)

    def seen_ts(self, channel_id: str, thread_ts: str) -> str | None:
        """Slack ts of the last message handled in this thread, if any."""
        return self._get("seen_ts", channel_id, thread_ts)

    def set_history(
        self,
        channel_id: str,
        thread_ts: str,
        messages: list,
        seen_ts: str | None = None,
    ) -> None:
        """Store conversation history for a thread, and the Slack ts it is current up to."""
        now = time.time()
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO conversations VALUES (?, ?, ?, ?, ?)",
                (channel_id, thread_ts, json.dumps(messages), seen_ts, now),
            )
            # Remove expired entries and enforce the max conversation limit.
            self._db.execute(
                "DELETE FROM conversations WHERE timestamp <= ?",
                (now - self._ttl_seconds,),
            )
            self._db.execute(
                "DELETE FROM conversations WHERE rowid NOT IN (SELECT rowid "
                "FROM conversations ORDER BY timestamp DESC LIMIT ?)",
                (self._max_conversations,),
            )


def fetch_slack_context(
    client,
    channel_id: str,
    event: dict,
    limit: int = 20,
    after_ts: str | None = None,
    skip_user: str | None = None,
) -> list:
    """Slack messages posted before `event`, as one user turn for the agent.

    With no `after_ts`: everything before the event, i.e. the thread so far, or
    the recent channel messages for a top-level message. With `after_ts`: only
    the thread messages posted since then, minus `skip_user` (the bot itself,
    whose replies are already in the stored history).
    Returns [] if there is nothing or the read fails.
    """
    try:
        if event.get("thread_ts"):
            messages = client.conversations_replies(
                channel=channel_id, ts=event["thread_ts"], limit=200
            )["messages"]
        else:
            # Newest first; flip to chronological.
            messages = client.conversations_history(
                channel=channel_id, latest=event["ts"], limit=limit
            )["messages"][::-1]
    except Exception:
        # Missing scope or bot not in the channel: answer without context rather than fail.
        logging.getLogger(__name__).warning(
            "Could not read Slack context for %s", channel_id, exc_info=True
        )
        return []

    earlier = [
        m
        for m in messages
        if float(after_ts or 0) < float(m["ts"]) < float(event["ts"])
        and m.get("text")
        and not (skip_user and m.get("user") == skip_user)
    ]
    if len(earlier) > limit:
        # ponytail: thread parent + latest replies; summarize the middle if long threads matter.
        earlier = earlier[:1] + earlier[-(limit - 1) :]
    if not earlier:
        return []

    lines = "\n".join(
        f"<@{m.get('user') or m.get('bot_id', 'unknown')}>: {m['text']}"
        for m in earlier
    )
    return [
        {
            "role": "user",
            "content": (
                "Slack messages posted in this thread since your last reply"
                if after_ts
                else "Earlier Slack messages in this conversation"
            )
            + f", oldest first (context only, already posted by the people named):\n{lines}",
        }
    ]


def load_history(
    store: ConversationStore,
    client,
    channel_id: str,
    thread_ts: str,
    event: dict,
    bot_user_id,
) -> list:
    """Stored history for the thread, topped up from Slack with what the bot has not seen.

    Slack is the durable record: after a restart (empty store) the whole context is
    re-read from the thread, so nothing needs to be persisted here.
    """
    history = store.get_history(channel_id, thread_ts)
    if history is None:
        return fetch_slack_context(client, channel_id, event)
    seen = store.seen_ts(channel_id, thread_ts)
    if not seen:
        return history
    return history + fetch_slack_context(
        client, channel_id, event, after_ts=seen, skip_user=bot_user_id
    )
