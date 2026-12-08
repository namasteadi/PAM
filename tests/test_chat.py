"""The chat agent's tool loop: first with a scripted model, then with the real one."""

from types import SimpleNamespace as NS

from pam import chat
from tests.test_events import PAGES


def store_pages(conn):
    from pam import events

    for url, title, text in PAGES:
        events.store_event(conn, "browser", url, title, text)


def call(name, **args):
    return NS(function=NS(name=name, arguments=args))


def scripted(*replies):
    """A fake model that returns the given messages in order and records what it was sent."""
    seen = []

    def chat_fn(**kw):
        seen.append(kw)
        return NS(message=replies[len(seen) - 1])
    return chat_fn, seen


def test_loop_runs_tools_and_feeds_results_back(clean_db):
    store_pages(clean_db)
    fake, seen = scripted(
        NS(content="", tool_calls=[call("search_memory", query="vector search postgres")]),
        NS(content="", tool_calls=[call("read_item", id=2)]),
        NS(content="You read about *pgvector* HNSW indexes.", tool_calls=None),
    )
    ans = chat.ask(clean_db, "what did I read about vector search?", chat=fake)
    assert ans.text.startswith("You read about")
    assert [s[0] for s in ans.steps] == ["search_memory", "read_item"]
    tool_msgs = [m for m in seen[1]["messages"] if isinstance(m, dict) and m["role"] == "tool"]
    assert "example.com/pgvector" in tool_msgs[0]["content"]
    assert 'search_memory("vector search postgres") → read_item(2)' == ans.trace()


def test_loop_forces_an_answer_after_max_steps(clean_db):
    looping = NS(content="", tool_calls=[call("facts")])
    fake, seen = scripted(looping, looping, NS(content="Here's what I found.", tool_calls=None))
    ans = chat.ask(clean_db, "tell me everything", chat=fake, max_steps=2)
    assert ans.text == "Here's what I found." and len(ans.steps) == 2
    assert seen[-1]["tools"] is None                    # last round: no tools offered


def test_bad_tool_arguments_come_back_as_an_error(clean_db):
    out = chat.run_tool(clean_db, "daily_note", {"day": "not a date"})
    assert "error" in out
    assert "unknown tool" in chat.run_tool(clean_db, "rm_rf", {})


def test_conversations_remember_then_forget():
    t = {"now": 0.0}
    conv = chat.Conversations(idle_minutes=30, max_turns=2, clock=lambda: t["now"])
    for i in range(3):
        conv.add("D1", f"q{i}", f"a{i}")
    assert [m["content"] for m in conv.get("D1")] == ["q1", "a1", "q2", "a2"]
    t["now"] += 31 * 60
    assert conv.get("D1") == []


def test_real_model_answers_from_memory(clean_db):
    store_pages(clean_db)
    ans = chat.ask(clean_db, "Have I looked into finding similar items in Postgres? Give me the link.")
    assert any(name == "search_memory" for name, _ in ans.steps)
    assert "example.com/pgvector" in ans.text
