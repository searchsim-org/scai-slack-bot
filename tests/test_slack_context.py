from unittest.mock import Mock

from slack_sdk import WebClient

from thread_context import fetch_slack_context


def test_thread_context_excludes_current_and_later_messages():
    client = Mock(WebClient)
    client.conversations_replies.return_value = {
        "messages": [
            {"ts": "1.0", "user": "U1", "text": "API credit drafts are in the doc"},
            {"ts": "2.0", "user": "U2", "text": "<@BOT> what do you think"},
            {"ts": "3.0", "user": "U3", "text": "later"},
        ]
    }
    items = fetch_slack_context(client, "C1", {"ts": "2.0", "thread_ts": "1.0"})
    assert len(items) == 1
    assert "<@U1>: API credit drafts" in items[0]["content"]
    assert "what do you think" not in items[0]["content"]
    assert "later" not in items[0]["content"]


def test_top_level_uses_channel_history_in_chronological_order():
    client = Mock(WebClient)
    client.conversations_history.return_value = {
        "messages": [
            {"ts": "2.0", "user": "U1", "text": "second"},
            {"ts": "1.0", "user": "U1", "text": "first"},
        ]
    }
    content = fetch_slack_context(client, "C1", {"ts": "3.0"})[0]["content"]
    assert content.index("first") < content.index("second")


def test_read_failure_returns_no_context():
    client = Mock(WebClient)
    client.conversations_history.side_effect = RuntimeError("not_in_channel")
    assert fetch_slack_context(client, "C1", {"ts": "3.0"}) == []


def test_engaged_thread_picks_up_unseen_messages_but_not_own_replies():
    from thread_context import ConversationStore, load_history

    store = ConversationStore()
    store.set_history("C1", "1.0", [{"role": "user", "content": "old"}], seen_ts="2.0")
    client = Mock(WebClient)
    client.conversations_replies.return_value = {
        "messages": [
            {"ts": "1.0", "user": "U1", "text": "already seen"},
            {"ts": "2.5", "user": "BOT", "text": "my own reply"},
            {"ts": "3.0", "user": "U3", "text": "said without a mention"},
            {"ts": "4.0", "user": "U2", "text": "<@BOT> and now?"},
        ]
    }
    history = load_history(
        store, client, "C1", "1.0", {"ts": "4.0", "thread_ts": "1.0"}, "BOT"
    )
    assert history[0]["content"] == "old"
    assert "said without a mention" in history[1]["content"]
    assert "already seen" not in history[1]["content"]
    assert "my own reply" not in history[1]["content"]


def test_channel_thread_reply_without_mention_is_ignored():
    from listeners.events.message import handle_message

    client, say = Mock(WebClient), Mock()
    context = Mock(bot_user_id="BOT")
    handle_message(
        client=client,
        context=context,
        event={
            "ts": "2.0",
            "thread_ts": "1.0",
            "channel_type": "channel",
            "text": "hi",
        },
        logger=Mock(),
        say=say,
        say_stream=Mock(),
        set_status=Mock(),
    )
    say.assert_not_called()
    client.conversations_replies.assert_not_called()


def test_store_survives_restart_and_expires(tmp_path):
    from thread_context import ConversationStore

    path = str(tmp_path / "c.db")
    history = [
        {"role": "user", "content": "hi"},
        {"type": "function_call_output", "output": "x"},
    ]
    ConversationStore(path=path).set_history("C1", "1.0", history, seen_ts="2.0")

    reopened = ConversationStore(path=path)
    assert reopened.get_history("C1", "1.0") == history
    assert reopened.seen_ts("C1", "1.0") == "2.0"
    assert reopened.get_history("C1", "9.0") is None
    assert ConversationStore(path=path, ttl_seconds=-1).get_history("C1", "1.0") is None

    capped = ConversationStore(max_conversations=1)
    capped.set_history("C1", "1.0", history)
    capped.set_history("C1", "2.0", history)
    assert capped.get_history("C1", "1.0") is None
    assert capped.get_history("C1", "2.0") == history
