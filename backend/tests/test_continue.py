"""Continue in a new chat: a fresh conversation seeded with a summary of the old one."""

from .test_api import read_sse


def chat(client, cid, text):
    with client.stream("POST", f"/api/conversations/{cid}/turns", json={"text": text, "targets": ["claude", "gpt"]}) as r:
        return read_sse(r)


def test_continue_creates_a_summarised_chat_in_the_same_folder(client):
    folder = client.post("/api/folders", json={"name": "Bakery"}).json()
    old = client.post("/api/conversations", json={"folder_id": folder["id"]}).json()
    chat(client, old["id"], "Ideas for a name")
    chat(client, old["id"], "And a logo?")
    old_title = client.get(f"/api/conversations/{old['id']}").json()["title"]

    r = client.post(f"/api/conversations/{old['id']}/continue")
    assert r.status_code == 201
    new = r.json()
    assert new["folder_id"] == folder["id"] and new["continued_from"] == old["id"]
    assert new["title"] == f"{old_title} (continued)"

    [summary] = client.get(f"/api/conversations/{new['id']}").json()["messages"]
    assert summary["author"] == "claude" and summary["label"] == "Summary of earlier chat"
    assert summary["content"] == "Claude summary of 2 user messages"
    assert len(client.get(f"/api/conversations/{old['id']}").json()["messages"]) == 6  # original untouched

    # the next message in the new chat sees the summary as the conversation so far
    events = chat(client, new["id"], "REPORT")
    assert [d["status"] for e, d in events if e == "message_done"] == ["complete", "complete"]

    # continuing again doesn't stack "(continued)"
    again = client.post(f"/api/conversations/{new['id']}/continue").json()
    assert again["title"] == new["title"]

    # the summary turn can't be regenerated
    assert client.post(f"/api/conversations/{again['id']}/regenerate").status_code == 400


def test_continue_falls_back_to_gpt_when_claude_is_down(client, monkeypatch):
    old = client.post("/api/conversations", json={}).json()
    chat(client, old["id"], "hello")
    monkeypatch.setenv("FAKE_CLAUDE_DOWN", "1")
    new = client.post(f"/api/conversations/{old['id']}/continue").json()
    [summary] = client.get(f"/api/conversations/{new['id']}").json()["messages"]
    assert summary["author"] == "gpt" and summary["content"] == "GPT summary of 1 user messages"


def test_continue_needs_something_to_carry_over(client):
    empty = client.post("/api/conversations", json={}).json()
    assert client.post(f"/api/conversations/{empty['id']}/continue").status_code == 400
    assert client.post("/api/conversations/nope/continue").status_code == 404
