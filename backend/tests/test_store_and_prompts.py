from council.prompts import build_prompt, system_prompt
from council.store import Store


def test_store_crud_and_cascade(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    conv = store.create_conversation()
    assert conv["title"] == "New chat"

    turn = store.create_turn(conv["id"], "independent", ["claude"])
    store.add_message(conv["id"], turn["id"], role="user", author="user", content="hi")
    reply = store.add_message(conv["id"], turn["id"], role="assistant", author="claude", status="streaming")
    store.update_message(reply["id"], content="hello", status="complete", duration_ms=12)

    messages = store.list_messages(conv["id"])
    assert [m["author"] for m in messages] == ["user", "claude"]
    assert messages[1]["content"] == "hello"

    assert store.rename_conversation(conv["id"], "Renamed")["title"] == "Renamed"
    assert store.delete_conversation(conv["id"])
    assert store.list_messages(conv["id"]) == []


def test_recover_marks_interrupted_messages_stopped(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    conv = store.create_conversation()
    turn = store.create_turn(conv["id"], "independent", ["claude"])
    msg = store.add_message(conv["id"], turn["id"], role="assistant", author="claude", status="streaming")
    assert store.recover_interrupted() == 1
    assert store.get_message(msg["id"])["status"] == "stopped"


def test_transcript_labels_speakers_and_skips_failures():
    history = [
        {"author": "user", "content": "Ideas for a garden?", "status": "complete"},
        {"author": "gpt", "content": "Grow herbs.", "status": "complete"},
        {"author": "claude", "content": "", "status": "error"},
        {"author": "claude", "content": "Try a pond", "status": "stopped"},
    ]
    prompt = build_prompt(history, "claude")
    assert "[User]\nIdeas for a garden?" in prompt
    assert "[GPT]\nGrow herbs." in prompt
    assert "[reply was stopped before it finished]" in prompt
    assert prompt.count("[Claude]") == 1
    assert prompt.rstrip().endswith("as Claude.")


def test_system_prompt_names_both_models():
    text = system_prompt("gpt", "independent")
    assert text.startswith("You are GPT.")
    assert "Claude" in text
    assert "no tools" in text
