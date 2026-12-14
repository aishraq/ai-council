"""Folders: shared instructions and files for every conversation in them."""

from .test_api import read_sse
from .test_attachments import tiny_png, upload


def new_folder(client, name="Bakery business"):
    r = client.post("/api/folders", json={"name": name})
    assert r.status_code == 201
    return r.json()


def test_folder_crud_and_moving_conversations(client):
    folder = new_folder(client)
    assert folder["instructions"] == "" and folder["attachments"] == []

    updated = client.patch(f"/api/folders/{folder['id']}", json={"instructions": "We are opening in Perth."}).json()
    assert updated["instructions"] == "We are opening in Perth."
    assert client.patch(f"/api/folders/{folder['id']}", json={"name": "Bakery"}).json()["name"] == "Bakery"

    inside = client.post("/api/conversations", json={"folder_id": folder["id"]}).json()
    outside = client.post("/api/conversations", json={}).json()
    assert inside["folder_id"] == folder["id"] and outside["folder_id"] is None

    moved = client.patch(f"/api/conversations/{outside['id']}", json={"folder_id": folder["id"]}).json()
    assert moved["folder_id"] == folder["id"]
    renamed = client.patch(f"/api/conversations/{outside['id']}", json={"title": "Supplier list"}).json()
    assert renamed["folder_id"] == folder["id"]  # renaming doesn't move it
    unfiled = client.patch(f"/api/conversations/{outside['id']}", json={"folder_id": None}).json()
    assert unfiled["folder_id"] is None

    assert client.post("/api/conversations", json={"folder_id": "nope"}).status_code == 404
    assert client.get("/api/folders").json()[0]["name"] == "Bakery"


def test_deleting_a_folder_keeps_its_chats_and_removes_its_files(client, settings):
    folder = new_folder(client)
    aid = upload(client, "menu.md", b"Croissants", "text/markdown").json()["id"]
    client.post(f"/api/folders/{folder['id']}/files", json={"attachment_id": aid})
    conv = client.post("/api/conversations", json={"folder_id": folder["id"]}).json()
    assert len(list(settings.attachments_dir.iterdir())) == 1

    assert client.delete(f"/api/folders/{folder['id']}").status_code == 204
    assert client.get(f"/api/conversations/{conv['id']}").json()["folder_id"] is None
    assert list(settings.attachments_dir.iterdir()) == []
    assert client.get("/api/folders").json() == []


def test_folder_context_reaches_both_models_in_every_turn(client):
    folder = new_folder(client)
    client.patch(f"/api/folders/{folder['id']}", json={"instructions": "Always think about cash flow."})
    for name, data, mime in [("plan.md", b"# Plan\nOpen in May", "text/markdown"), ("logo.png", tiny_png(), "image/png")]:
        aid = upload(client, name, data, mime).json()["id"]
        r = client.post(f"/api/folders/{folder['id']}/files", json={"attachment_id": aid})
        assert r.status_code == 201
    assert [a["name"] for a in r.json()["attachments"]] == ["plan.md", "logo.png"]

    conv = client.post("/api/conversations", json={"folder_id": folder["id"]}).json()
    for _ in range(2):  # the second turn gets the folder context too
        with client.stream("POST", f"/api/conversations/{conv['id']}/turns",
                           json={"text": "FOLDERREPORT", "targets": ["claude", "gpt"]}) as resp:
            replies = [d["content"] for e, d in read_sse(resp) if e == "message_done"]
        assert replies == ["instructions=True files=1 images=1"] * 2

    # an unfiled conversation gets none of it
    plain = client.post("/api/conversations", json={}).json()
    with client.stream("POST", f"/api/conversations/{plain['id']}/turns",
                       json={"text": "FOLDERREPORT", "targets": ["gpt"]}) as resp:
        assert [d["content"] for e, d in read_sse(resp) if e == "message_done"] == ["instructions=False files=0 images=0"]


def test_folder_text_is_capped_and_files_are_not_shared(client):
    folder = new_folder(client)
    big = b"x" * 99_000
    for i in range(2):
        aid = upload(client, f"part{i}.txt", big, "text/plain").json()["id"]
        assert client.post(f"/api/folders/{folder['id']}/files", json={"attachment_id": aid}).status_code == 201
    aid = upload(client, "part2.txt", big, "text/plain").json()["id"]
    too_much = client.post(f"/api/folders/{folder['id']}/files", json={"attachment_id": aid})
    assert too_much.status_code == 413 and "at most 250,000 characters" in too_much.json()["detail"]

    # a folder file can't be claimed by a message, and vice versa
    folder_file = client.get(f"/api/folders/{folder['id']}").json()["attachments"][0]["id"]
    conv = client.post("/api/conversations", json={}).json()
    with client.stream("POST", f"/api/conversations/{conv['id']}/turns",
                       json={"text": "hi", "targets": ["gpt"], "attachment_ids": [folder_file]}) as resp:
        assert read_sse(resp)[0][1]["user_message"]["attachments"] == []
    assert client.post(f"/api/folders/{folder['id']}/files", json={"attachment_id": folder_file}).status_code == 404

    removed = client.delete(f"/api/folders/{folder['id']}/files/{folder_file}").json()
    assert len(removed["attachments"]) == 1
