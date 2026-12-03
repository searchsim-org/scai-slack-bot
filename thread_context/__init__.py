import os

from .store import ConversationStore, fetch_slack_context, load_history

# STORE_PATH=/some/file.db keeps histories across restarts; unset means in-memory only.
conversation_store = ConversationStore(path=os.environ.get("STORE_PATH", ":memory:"))

__all__ = ["conversation_store", "fetch_slack_context", "load_history"]
