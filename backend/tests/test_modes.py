import random
import sqlite3

from council.modes import plan, speakers_for
from council.prompts import council_review_prompt
from council.store import Store

from .test_api import read_sse


def msg(author, content, label=None, status="complete", intermediate=False):
    return {"author": author, "content": content, "label": label, "status": status, "intermediate": intermediate}


CONTEXT = [msg("user", "How should I name my bakery?")]


def test_speakers_lead_first_and_always_both_outside_independent():
    assert speakers_for("independent", ["gpt"]) == ["gpt"]
    assert speakers_for("debate", ["gpt"]) == ["gpt", "claude"]
    assert speakers_for("council", ["claude", "gpt"]) == ["claude", "gpt"]


def test_brainstorm_alternates_for_two_rounds():
    steps = plan("brainstorm", ["gpt", "claude"])
    assert [[c.speaker for c in s] for s in steps] == [["gpt"], ["claude"], ["gpt"], ["claude"]]
    assert [s[0].label for s in steps] == ["Round 1", "Round 1", "Round 2", "Round 2"]


def test_debate_has_opening_rebuttal_closing_with_sides():
    steps = plan("debate", ["claude", "gpt"])
    assert [s[0].label for s in steps] == [
        "Opening · for", "Opening · against",
        "Rebuttal · for", "Rebuttal · against",
        "Closing · for", "Closing · against",
    ]
    assert "affirmative" in steps[0][0].system
    assert "opposing" in steps[1][0].system


def test_brainstorm_prompt_sees_earlier_replies_in_the_turn():
    steps = plan("brainstorm", ["claude", "gpt"])
    turn = [msg("claude", "Name it Crumb Theory.", "Round 1")]
    prompt = steps[1][0].prompt(CONTEXT, turn)
    assert "[Claude (Round 1)]\nName it Crumb Theory." in prompt
    assert prompt.rstrip().endswith("as GPT.")


def test_council_structure_and_intermediate_flags():
    steps = plan("council", ["gpt", "claude"])
    assert [[(c.speaker, c.label, c.intermediate) for c in s] for s in steps] == [
        [("gpt", "Answer", True), ("claude", "Answer", True)],
        [("gpt", "Review", True), ("claude", "Review", True)],
        [("gpt", "Synthesis", False)],
    ]


def test_council_review_is_anonymous_and_chair_sees_everything():
    answers = [msg("claude", "Claude says Flour Power.", "Answer", intermediate=True),
               msg("gpt", "GPT says Rise & Shine.", "Answer", intermediate=True)]
    review = council_review_prompt(CONTEXT, answers, rng=random.Random(0))
    assert "Answer A:" in review and "Answer B:" in review
    assert "[Claude]" not in review and "[GPT]" not in review

    reviews = [msg("gpt", "A is punchier.", "Review", intermediate=True)]
    chair_prompt = plan("council", ["claude", "gpt"])[2][0].prompt(CONTEXT, answers + reviews)
    assert "[GPT]\nGPT says Rise & Shine." in chair_prompt
    assert "[Review by GPT]\nA is punchier." in chair_prompt
    assert "You are Claude, chairing" in chair_prompt


def test_later_transcripts_skip_council_working_messages():
    history = CONTEXT + [
        msg("claude", "draft answer", "Answer", intermediate=True),
        msg("claude", "Final: Crumb Theory.", "Synthesis"),
        msg("user", "Any logo ideas?"),
    ]
    prompt = plan("independent", ["gpt"])[0][0].prompt(history, [])
    assert "draft answer" not in prompt
    assert "Final: Crumb Theory." in prompt


def test_migration_adds_intermediate_to_an_old_database(tmp_path):
    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
            conversation_id TEXT NOT NULL, turn_id TEXT NOT NULL, role TEXT NOT NULL, author TEXT NOT NULL,
            model TEXT, label TEXT, content TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, error TEXT,
            duration_ms INTEGER, created_at TEXT NOT NULL);
    """)
    db.close()
    store = Store(path)
    conv = store.create_conversation()
    turn = store.create_turn(conv["id"], "council", ["claude", "gpt"])
    m = store.add_message(conv["id"], turn["id"], role="assistant", author="claude", intermediate=True)
    assert m["intermediate"] is True


# end-to-end through the API with fake CLIs


def run_turn(client, cid, **body):
    with client.stream("POST", f"/api/conversations/{cid}/turns", json=body) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def test_debate_runs_six_statements_in_order(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    events = run_turn(client, cid, text="Should cities ban cars?", mode="debate", targets=["gpt"])
    started = [(d["message"]["author"], d["message"]["label"]) for e, d in events if e == "message_started"]
    assert started == [
        ("gpt", "Opening · for"), ("claude", "Opening · against"),
        ("gpt", "Rebuttal · for"), ("claude", "Rebuttal · against"),
        ("gpt", "Closing · for"), ("claude", "Closing · against"),
    ]
    assert [d["status"] for e, d in events if e == "message_done"] == ["complete"] * 6


def test_council_marks_working_messages_intermediate(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    run_turn(client, cid, text="Name my bakery", mode="council", targets=["claude", "gpt"])
    messages = client.get(f"/api/conversations/{cid}").json()["messages"]
    assert [(m["author"], m["label"], m["intermediate"]) for m in messages] == [
        ("user", None, False),
        ("claude", "Answer", True), ("gpt", "Answer", True),
        ("claude", "Review", True), ("gpt", "Review", True),
        ("claude", "Synthesis", False),
    ]


def test_regenerate_turn_replaces_its_replies(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    run_turn(client, cid, text="hello", targets=["claude", "gpt"])
    before = client.get(f"/api/conversations/{cid}").json()["messages"]

    with client.stream("POST", f"/api/conversations/{cid}/regenerate") as r:
        assert r.status_code == 200
        events = read_sse(r)
    assert events[-1][1]["status"] == "complete"

    after = client.get(f"/api/conversations/{cid}").json()["messages"]
    assert after[0]["id"] == before[0]["id"]
    assert [m["author"] for m in after] == ["user", "claude", "gpt"]
    assert {m["id"] for m in after[1:]}.isdisjoint({m["id"] for m in before[1:]})


def test_regenerate_one_reply_in_place(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    run_turn(client, cid, text="first", targets=["claude", "gpt"])
    run_turn(client, cid, text="second", targets=["claude", "gpt"])
    messages = client.get(f"/api/conversations/{cid}").json()["messages"]
    old_claude, latest_claude, latest_gpt = messages[1], messages[4], messages[5]

    # an earlier turn cannot be regenerated
    assert client.post(f"/api/messages/{old_claude['id']}/regenerate").status_code == 400

    with client.stream("POST", f"/api/messages/{latest_claude['id']}/regenerate") as r:
        assert r.status_code == 200
        events = read_sse(r)
    done = [d for e, d in events if e == "message_done"]
    assert [d["message_id"] for d in done] == [latest_claude["id"]]

    after = client.get(f"/api/conversations/{cid}").json()["messages"]
    assert [m["id"] for m in after] == [m["id"] for m in messages]
    assert after[5]["duration_ms"] == latest_gpt["duration_ms"]
    assert after[4]["status"] == "complete"


def test_regenerate_one_reply_is_refused_outside_independent_mode(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    run_turn(client, cid, text="debate this", mode="debate", targets=["claude"])
    last = client.get(f"/api/conversations/{cid}").json()["messages"][-1]
    assert client.post(f"/api/messages/{last['id']}/regenerate").status_code == 400


def test_web_turn_records_activity_and_regenerates_with_web(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    events = run_turn(client, cid, text="SEARCH the news", targets=["claude", "gpt"], web=True)
    activity = [(d["kind"], d["detail"], d["reset"]) for e, d in events if e == "activity"]
    assert ("search", "fake query", True) in activity      # narration before the search was cleared
    assert ("search", "fake gpt query", False) in activity

    messages = client.get(f"/api/conversations/{cid}").json()["messages"]
    claude = next(m for m in messages if m["author"] == "claude")
    assert claude["content"] == "Found it [source](https://example.com/a)."
    assert claude["activity"] == [{"kind": "search", "detail": "fake query"},
                                  {"kind": "fetch", "detail": "https://example.com/a"}]

    with client.stream("POST", f"/api/conversations/{cid}/regenerate") as r:
        events = read_sse(r)
    assert any(e == "activity" for e, _ in events)  # the regenerated turn still had web access


def test_turn_without_web_gets_no_tools(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    events = run_turn(client, cid, text="SEARCH the news", targets=["claude"])
    assert not any(e == "activity" for e, _ in events)
    assert client.get(f"/api/conversations/{cid}").json()["messages"][1]["content"] == "Hello from fake Claude."


def test_system_prompt_mentions_web_only_when_enabled():
    from council.prompts import system_prompt
    assert "search the web" in system_prompt("claude", "independent", web=True)
    assert "no tools" in system_prompt("claude", "independent", web=False)
