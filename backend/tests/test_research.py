"""Deep research: the brief, the staged run, depth enforcement and the fallbacks, against fake CLIs."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from council.check import run_check
from council.config import ResearchConfig
from council.orchestrator import ActiveTurn, Orchestrator
from council.modes import Call
from council.prompts import render_transcript
from council.research import Depth, parse_plan
from council.server import create_app
from council.store import Store

from .test_api import read_sse


# plans and depth


def test_plan_block_is_parsed_and_removed_from_the_brief():
    text = ('I will look at four things.\n\n```research-plan\n{"sub_questions": ['
            '{"question": "A?", "assignee": "gpt"}, {"question": "B?", "assignee": "nobody"}, '
            '{"question": "C?"}]}\n```')
    clean, plan = parse_plan(text, lead="claude")
    assert clean == "I will look at four things."
    # Unknown or missing assignees alternate, starting with the lead.
    assert [(q.id, q.question, q.assignee) for q in plan] == [(1, "A?", "gpt"), (2, "B?", "gpt"), (3, "C?", "claude")]


def test_missing_or_broken_plan_gives_none():
    assert parse_plan("No plan here.", "claude") == ("No plan here.", None)
    clean, plan = parse_plan("Brief.\n```research-plan\n{not json\n```", "claude")
    assert clean == "Brief." and plan is None


def test_plan_is_capped_at_eight_sub_questions():
    items = ", ".join(f'"Q{i}?"' for i in range(12))
    _, plan = parse_plan(f"x\n```research-plan\n[{items}]\n```", "gpt")
    assert len(plan) == 8


def test_depth_counts_sites_from_pages_read_only():
    d = Depth().add([
        {"kind": "search", "detail": "q"},
        {"kind": "fetch", "detail": "https://www.example.org/a"},
        {"kind": "fetch", "detail": "https://example.org/b"},
        {"kind": "fetch", "detail": "https://iana.org/"},
    ])
    assert (d.searches, d.pages, d.sites) == (1, 3, {"example.org", "iana.org"})
    cfg = ResearchConfig(min_searches=1, min_pages=3, min_sites=2)
    assert d.enough(cfg)
    assert not d.enough(ResearchConfig(min_searches=1, min_pages=3, min_sites=3))


def test_depth_counts_a_page_read_twice_once():
    d = Depth().add([{"kind": "fetch", "detail": "https://a.org/x"}, {"kind": "fetch", "detail": "https://a.org/x"}])
    assert d.pages == 1


def test_codex_page_reads_are_counted_from_real_codex_output(settings, monkeypatch, tmp_path):
    """Replays the web events of a real Codex 0.177.4 research call (18 Dec 2026).

    Counting only open_page actions saw 13 searches and no pages there, so every GPT sub-question
    would have been sent back twice. GPT in fact ran 66 queries and viewed 20 distinct pages; nine
    more views failed with no URL and must not count.
    """
    from council.providers import Activity, stream_codex
    from .conftest import FAKES
    monkeypatch.setenv("FAKE_CODEX_REPLAY", str(FAKES / "codex_research_sample.jsonl"))

    async def collect():
        return [e async for e in stream_codex("x", system="s", cfg=settings.codex, cwd=str(tmp_path), web=True)
                if isinstance(e, Activity)]
    activity = asyncio.run(collect())
    d = Depth().add([{"kind": a.kind, "detail": a.detail} for a in activity])
    assert (d.searches, d.pages, len(d.sites)) == (66, 20, 13)
    fetches = [a.detail for a in activity if a.kind == "fetch"]
    assert len(fetches) == len(set(fetches)) == 20 and all(f.startswith("https://") for f in fetches)


# runs through the API


@pytest.fixture
def make_client(settings):
    def make(**research):
        for name, value in research.items():
            setattr(settings.research, name, value)
        return TestClient(create_app(settings))
    return make


def post_sse(client, url, **body):
    with client.stream("POST", url, json=body) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def brief(client, cid, text, lead="claude"):
    post_sse(client, f"/api/conversations/{cid}/turns", text=text, mode="research", targets=[lead])
    msgs = client.get(f"/api/conversations/{cid}").json()["messages"]
    return msgs[-1], msgs


def start(client, cid, brief_id):
    post_sse(client, f"/api/conversations/{cid}/research/start", brief_id=brief_id)
    msgs = client.get(f"/api/conversations/{cid}").json()["messages"]
    turn_id = msgs[-1]["turn_id"]
    return [m for m in msgs if m["turn_id"] == turn_id]


def labelled(run):
    return [(m["author"], m["label"], m["status"]) for m in run if m["role"] == "assistant"]


def test_brief_is_hidden_working_message_with_its_plan_stored(make_client):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        b, msgs = brief(client, cid, "How big is the market for oat milk?")
        assert b["label"] == "Research brief" and b["intermediate"] is True
        assert b["turn_mode"] == "research_brief" and b["turn_status"] == "complete"
        assert "research-plan" not in b["content"] and b["content"].startswith("Claude brief")
        assert [q["assignee"] for q in b["data"]["plan"]] == ["claude", "gpt", "claude", "gpt"]


def test_full_run_researches_cross_checks_and_reports(make_client):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        b, _ = brief(client, cid, "How big is the market for oat milk?")
        run = start(client, cid, b["id"])

        assert run[0]["role"] == "user" and run[0]["content"] == "Start research" and run[0]["intermediate"]
        assert labelled(run) == [
            ("claude", "Findings · Q1", "complete"), ("gpt", "Findings · Q2", "complete"),
            ("claude", "Findings · Q3", "complete"), ("gpt", "Findings · Q4", "complete"),
            ("claude", "Cross-check", "complete"), ("gpt", "Cross-check", "complete"),
            ("claude", "Research report", "complete"),
        ]
        report = run[-1]
        assert report["intermediate"] is False
        # The lead saw all four findings and both checks, at the research effort.
        assert "report on 4 findings and 2 checks" in report["content"] and "[effort=high]" in report["content"]
        # Each model checked only the other's two findings.
        assert all("checked 2 findings" in m["content"] for m in run if m["label"] == "Cross-check")
        assert "**How this was researched.** 4 sub-questions" in report["content"]
        assert "Each model cross-checked the other's key claims" in report["content"]
        assert run[1]["content"].startswith("**Q1.** Alpha?")
        # Research calls keep the CLI's token usage; the brief, a normal call, doesn't.
        assert run[1]["data"] == {"sub_question": 1, "usage": {"output_tokens": 7}}

        # A lookup inside an open page doesn't count as a page read.
        gpt_q2 = next(m for m in run if m["label"] == "Findings · Q2")
        assert sum(1 for a in gpt_q2["activity"] if a["kind"] == "fetch") == 4


def test_later_turns_see_the_report_but_not_the_brief_or_start(make_client, settings):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        b, _ = brief(client, cid, "How big is the market for oat milk?")
        start(client, cid, b["id"])
        transcript = render_transcript(Store(settings.db_path).list_messages(cid, include_text=True))
    assert "How big is the market for oat milk?" in transcript
    assert "Claude report on" in transcript
    for hidden in ("Claude brief", "research-plan", "Start research", "finding for Q1", "Confirmed"):
        assert hidden not in transcript


def test_shallow_findings_are_sent_back_once_and_the_report_uses_the_deeper_pass(make_client):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        b, _ = brief(client, cid, "SHALLOW question")
        run = start(client, cid, b["id"])
        labels = [m["label"] for m in run if m["role"] == "assistant"]
        assert labels[:8] == [f"Findings · Q{i}" for i in range(1, 5)] + [f"Findings · Q{i} · pass 2" for i in range(1, 5)]
        report = run[-1]["content"]
        assert "Pushed text seen: True" in report
        assert "4 of 4 sub-questions were sent back for more depth" in report
        assert "fell short" not in report


def test_pushes_stop_at_the_limit_and_the_note_says_so(make_client):
    with make_client(max_pushes=2) as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        b, _ = brief(client, cid, "ALWAYSSHALLOW question")
        run = start(client, cid, b["id"])
        q1 = [m["label"] for m in run if (m["label"] or "").startswith("Findings · Q1")]
        assert q1 == ["Findings · Q1", "Findings · Q1 · pass 2", "Findings · Q1 · pass 3"]
        assert "Q1, Q2, Q3, Q4 still fell short of the depth target" in run[-1]["content"]


def test_a_timed_out_call_is_retried_then_handed_to_the_other_model(make_client):
    with make_client(call_timeout=1) as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        b, _ = brief(client, cid, "HANGQ2 question")
        run = start(client, cid, b["id"])
        q2 = [(m["author"], m["label"], m["status"], m["error"]) for m in run if "Q2" in (m["label"] or "")]
        assert q2 == [
            ("gpt", "Findings · Q2", "error", "Timed out after 1 seconds"),
            ("gpt", "Findings · Q2 · pass 2", "error", "Timed out after 1 seconds"),
            ("claude", "Findings · Q2", "complete", None),
        ]
        # A timeout isn't a model failure: GPT still cross-checks, and the timed-out text is never used.
        assert ("gpt", "Cross-check", "complete") in labelled(run)
        assert "report on 4 findings" in run[-1]["content"]


def test_when_one_model_fails_the_other_finishes_and_self_checks(make_client):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        # GPT leads, then fails at every research step; Claude takes over and writes the report.
        b, _ = brief(client, cid, "GPTDOWN question", lead="gpt")
        run = start(client, cid, b["id"])
        done = [(a, l) for a, l, s in labelled(run) if s == "complete"]
        assert done == [("claude", "Findings · Q1"), ("claude", "Findings · Q3"), ("claude", "Findings · Q2"),
                        ("claude", "Findings · Q4"), ("claude", "Self-check"), ("claude", "Research report")]
        report = run[-1]["content"]
        assert "GPT failed during the run, so only Claude completed the research" in report
        assert "No independent cross-check took place" in report


def test_a_brief_without_a_plan_falls_back_to_the_whole_question(make_client):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        b, _ = brief(client, cid, "NOPLAN question")
        assert b["data"] == {"plan": None}
        run = start(client, cid, b["id"])
        assert [l for _, l, _ in labelled(run)][:2] == ["Findings · Q1", "Findings · Q2"]
        assert "researched the question as a whole" in run[-1]["content"]


def test_replying_to_a_brief_revises_it_and_only_the_latest_can_start(make_client):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        first, _ = brief(client, cid, "Oat milk market?")
        second, _ = brief(client, cid, "Focus on Australia")
        assert second["content"].startswith("Claude revised brief")
        r = client.post(f"/api/conversations/{cid}/research/start", json={"brief_id": first["id"]})
        assert r.status_code == 400
        assert start(client, cid, second["id"])[-1]["label"] == "Research report"
        # Once a report exists, typing in Research mode starts a fresh brief.
        third, _ = brief(client, cid, "Now soy milk?")
        assert third["content"].startswith("Claude brief")


def test_a_discarded_brief_cannot_start_and_the_next_message_starts_afresh(make_client):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        b, _ = brief(client, cid, "Oat milk market?")
        assert client.post(f"/api/conversations/{cid}/research/discard").status_code == 204
        detail = client.get(f"/api/conversations/{cid}").json()["messages"]
        assert detail[-1]["turn_status"] == "discarded"
        assert client.post(f"/api/conversations/{cid}/research/start", json={"brief_id": b["id"]}).status_code == 400
        assert client.post(f"/api/conversations/{cid}/research/discard").status_code == 400
        fresh, _ = brief(client, cid, "Soy milk market?")
        assert fresh["content"].startswith("Claude brief")


def test_regenerating_a_research_turn_reruns_it_from_the_same_brief(make_client):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        b, _ = brief(client, cid, "Oat milk market?")
        first = start(client, cid, b["id"])
        post_sse(client, f"/api/conversations/{cid}/regenerate")
        msgs = client.get(f"/api/conversations/{cid}").json()["messages"]
        again = [m for m in msgs if m["turn_id"] == first[0]["turn_id"]]
        assert labelled(again) == labelled(first)
        assert {m["id"] for m in again[1:]}.isdisjoint({m["id"] for m in first[1:]})
        assert sum(1 for m in msgs if m["label"] == "Research brief") == 1

        # Regenerating a brief writes a new brief in its place.
        cid2 = client.post("/api/conversations", json={}).json()["id"]
        brief(client, cid2, "Oat milk market?")
        post_sse(client, f"/api/conversations/{cid2}/regenerate")
        msgs = client.get(f"/api/conversations/{cid2}").json()["messages"]
        assert [m["label"] for m in msgs] == [None, "Research brief"]


def test_other_modes_cannot_start_a_brief(make_client):
    with make_client() as client:
        cid = client.post("/api/conversations", json={}).json()["id"]
        post_sse(client, f"/api/conversations/{cid}/turns", text="Hi", mode="independent", targets=["claude"])
        r = client.post(f"/api/conversations/{cid}/research/start", json={"brief_id": "nope"})
        assert r.status_code == 400


# the prompt budget


def test_folder_files_are_dropped_before_a_research_prompt_overflows(settings, tmp_path):
    orch = Orchestrator(Store(tmp_path / "db.sqlite3"), settings, str(tmp_path))
    turn = ActiveTurn(id="t", conversation_id="c", folder={
        "name": "F", "instructions": "", "attachments": [{"kind": "text", "name": "big.txt", "text": "x" * 5000}]})
    call = Call(speaker="claude", system="", prompt=lambda c, t: "body " * 100, budget=2000)
    assert orch._prompt(turn, call, [], []).startswith("<folder_files omitted=")
    roomy = Call(speaker="claude", system="", prompt=lambda c, t: "body", budget=100_000)
    assert "x" * 5000 in orch._prompt(turn, roomy, [], [])
    unbudgeted = Call(speaker="claude", system="", prompt=lambda c, t: "body " * 100)
    assert "x" * 5000 in orch._prompt(turn, unbudgeted, [], [])
    with pytest.raises(Exception, match="over the 10 the research budget allows"):
        orch._prompt(turn, Call(speaker="claude", system="", prompt=lambda c, t: "y" * 50, budget=10), [], [])


# the health check


def test_check_warns_when_page_reads_are_not_reported(settings, isolated_codex_home, monkeypatch):
    import io
    (isolated_codex_home / "config.toml").write_text('model = "gpt-fake"\n')
    out = io.StringIO()
    assert asyncio.run(run_check(settings, out=out)) == 0
    assert "✓ page reads reported" in out.getvalue()

    monkeypatch.setenv("FAKE_NO_FETCH", "1")
    out = io.StringIO()
    assert asyncio.run(run_check(settings, out=out)) == 0  # a warning, not a failure
    assert out.getvalue().count("! page reads reported") == 2
