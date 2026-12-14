import json
import threading


def read_sse(response):
    """Parse an SSE response into a list of (event, data) pairs."""
    events, event = [], None
    for line in response.iter_lines():
        if line.startswith("event: "):
            event = line[len("event: "):]
        elif line.startswith("data: "):
            events.append((event, json.loads(line[len("data: "):])))
    return events


def test_conversation_crud(client):
    conv = client.post("/api/conversations", json={}).json()
    assert client.get("/api/conversations").json()[0]["id"] == conv["id"]
    assert client.patch(f"/api/conversations/{conv['id']}", json={"title": "Garden"}).json()["title"] == "Garden"
    assert client.delete(f"/api/conversations/{conv['id']}").status_code == 204
    assert client.get(f"/api/conversations/{conv['id']}").status_code == 404


def test_turn_streams_both_models_and_persists(client):
    conv = client.post("/api/conversations", json={}).json()
    with client.stream("POST", f"/api/conversations/{conv['id']}/turns",
                       json={"text": "Ideas for a small garden", "targets": ["claude", "gpt"]}) as r:
        assert r.status_code == 200
        events = read_sse(r)

    kinds = [e for e, _ in events]
    assert kinds[0] == "turn_started" and kinds[-1] == "turn_done"
    started = [d["message"] for e, d in events if e == "message_started"]
    assert [m["author"] for m in started] == ["claude", "gpt"]

    done = {d["message_id"]: d for e, d in events if e == "message_done"}
    assert {d["status"] for d in done.values()} == {"complete"}
    assert sum(1 for e, _ in events if e == "delta") >= 5

    detail = client.get(f"/api/conversations/{conv['id']}").json()
    assert detail["title"] == "Ideas for a small garden"
    assert detail["running_turn_id"] is None
    assert [(m["author"], m["content"]) for m in detail["messages"]] == [
        ("user", "Ideas for a small garden"),
        ("claude", "Hello from fake Claude."),
        ("gpt", "Hello from fake GPT."),
    ]


def test_one_model_failing_does_not_break_the_other(client):
    conv = client.post("/api/conversations", json={}).json()
    with client.stream("POST", f"/api/conversations/{conv['id']}/turns",
                       json={"text": "please FAIL", "targets": ["claude", "gpt"]}) as r:
        events = read_sse(r)
    statuses = [d["status"] for e, d in events if e == "message_done"]
    assert statuses == ["error", "error"]

    # a normal follow-up works and the transcript skips the failed replies
    with client.stream("POST", f"/api/conversations/{conv['id']}/turns",
                       json={"text": "again", "targets": ["claude"]}) as r:
        events = read_sse(r)
    assert [d["status"] for e, d in events if e == "message_done"] == ["complete"]


def test_stop_keeps_partial_text(client):
    conv = client.post("/api/conversations", json={}).json()
    stop_result = {}

    with client.stream("POST", f"/api/conversations/{conv['id']}/turns",
                       json={"text": "SLOW please", "targets": ["claude", "gpt"]}) as r:
        events, event = [], None
        for line in r.iter_lines():
            if line.startswith("event: "):
                event = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
                events.append((event, data))
                if event == "turn_started":
                    turn_id = data["turn_id"]
                if event == "delta" and not stop_result:
                    # stop from another thread, as a second browser request would
                    t = threading.Thread(target=lambda: stop_result.update(
                        client.post(f"/api/turns/{turn_id}/stop").json()))
                    t.start()
                    t.join()

    assert stop_result == {"stopped": True}
    done = {d["message_id"]: d for e, d in events if e == "message_done"}
    assert {d["status"] for d in done.values()} == {"stopped"}
    assert events[-1] == ("turn_done", {"turn_id": turn_id, "status": "stopped"})

    messages = client.get(f"/api/conversations/{conv['id']}").json()["messages"]
    claude = next(m for m in messages if m["author"] == "claude")
    assert claude["status"] == "stopped"
    assert claude["content"].startswith("chunk0")


def test_second_turn_while_running_is_rejected(client, settings):
    conv = client.post("/api/conversations", json={}).json()
    with client.stream("POST", f"/api/conversations/{conv['id']}/turns",
                       json={"text": "SLOW", "targets": ["gpt"]}) as r:
        first = next(line for line in r.iter_lines() if line.startswith("data: "))
        turn_id = json.loads(first[len("data: "):])["turn_id"]
        conflict = client.post(f"/api/conversations/{conv['id']}/turns", json={"text": "hi", "targets": ["gpt"]})
        assert conflict.status_code == 409
        client.post(f"/api/turns/{turn_id}/stop")


def test_validation(client):
    conv = client.post("/api/conversations", json={}).json()
    url = f"/api/conversations/{conv['id']}/turns"
    assert client.post(url, json={"text": "hi", "targets": []}).status_code == 422
    assert client.post(url, json={"text": "hi", "targets": ["gemini"]}).status_code == 422
    assert client.post(url, json={"text": "hi", "mode": "chess"}).status_code == 422
    assert client.post(url, json={"text": ""}).status_code == 422


def test_serves_built_frontend_when_present(settings):
    from fastapi.testclient import TestClient

    from council.server import create_app

    settings.static_dir.mkdir()
    (settings.static_dir / "index.html").write_text("<!doctype html><title>AI Council</title>")
    with TestClient(create_app(settings)) as c:
        assert "AI Council" in c.get("/").text
        assert c.get("/api/conversations").json() == []


def test_no_frontend_mount_without_a_build(client):
    assert client.get("/").status_code == 404
