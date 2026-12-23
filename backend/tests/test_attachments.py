import json
import struct
import zlib

import pytest

from council.attachments import MAX_TEXT_CHARS, UnsupportedAttachment, extract
from council.config import ProviderConfig
from council.prompts import build_prompt
from council.providers import claude_input, codex_command

from .test_api import read_sse


def tiny_png() -> bytes:
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\xd0\x20\x20" * 4 for _ in range(4))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def tiny_pdf(text: str) -> bytes:
    """A minimal one-page PDF with a line of text, built by hand."""
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


# extraction


def test_extract_text_pdf_and_image():
    assert extract("notes.md", b"# Plan\nShip it", "text/markdown").text == "# Plan\nShip it"
    pdf = extract("brief.pdf", tiny_pdf("Quarterly bakery plan"), "application/pdf")
    assert pdf.kind == "text" and "Quarterly bakery plan" in pdf.text and pdf.text.startswith("[Page 1]")
    img = extract("photo.PNG", tiny_png(), "image/png")
    assert img.kind == "image" and img.mime == "image/png" and img.text is None


def test_extract_truncates_long_text():
    out = extract("big.txt", b"x" * (MAX_TEXT_CHARS + 10), "text/plain")
    assert out.truncated and len(out.text) == MAX_TEXT_CHARS


@pytest.mark.parametrize("name,data,message", [
    ("deck.pptx", b"PK\x03\x04", "aren't supported"),
    ("empty.txt", b"", "empty"),
    ("huge.png", b"\x89PNG" + b"0" * (6 * 1024 * 1024), "under 5 MB"),
    ("broken.pdf", b"%PDF-1.4 not really", "PDF"),
])
def test_extract_rejects_with_a_readable_reason(name, data, message):
    with pytest.raises(UnsupportedAttachment, match=message):
        extract(name, data, None)


# how attachments reach the models


def test_transcript_includes_attachment_text_and_image_notes():
    history = [{"author": "user", "content": "Thoughts?", "status": "complete", "attachments": [
        {"kind": "text", "name": "plan.md", "text": "Open in May", "truncated": True},
        {"kind": "image", "name": "shopfront.png"},
    ]}]
    prompt = build_prompt(history, "claude")
    assert '<attachment name="plan.md" truncated="true">\nOpen in May\n</attachment>' in prompt
    assert "[Image attached: shopfront.png]" in prompt


def test_claude_gets_images_as_blocks_and_codex_as_files(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(tiny_png())
    msg = json.loads(claude_input("hello", [(img, "image/png")]))
    blocks = msg["message"]["content"]
    assert [b["type"] for b in blocks] == ["image", "text"]
    assert blocks[0]["source"]["media_type"] == "image/png" and blocks[1]["text"] == "hello"

    cmd = codex_command(ProviderConfig(command="codex"), "/tmp/s", images=[(img, "image/png")])
    assert cmd[cmd.index("-i") + 1] == str(img)
    assert cmd[-2:] == ["--", "-"]


# end to end through the API


def upload(client, name, data, mime):
    return client.post("/api/attachments", files={"file": (name, data, mime)})


def test_attachments_reach_both_models_and_later_turns(client, settings):
    cid = client.post("/api/conversations", json={}).json()["id"]
    doc = upload(client, "plan.md", b"# Plan\nOpen in May", "text/markdown")
    img = upload(client, "shop.png", tiny_png(), "image/png")
    assert doc.status_code == 201 and img.status_code == 201
    assert doc.json()["kind"] == "text" and img.json()["kind"] == "image"
    assert "text" not in doc.json() and "filename" not in doc.json()

    ids = [doc.json()["id"], img.json()["id"]]
    with client.stream("POST", f"/api/conversations/{cid}/turns",
                       json={"text": "REPORT", "targets": ["claude", "gpt"], "attachment_ids": ids}) as r:
        events = read_sse(r)
    started = events[0][1]["user_message"]
    assert [a["name"] for a in started["attachments"]] == ["plan.md", "shop.png"]
    replies = [d["content"] for e, d in events if e == "message_done"]
    assert replies == ["images=1 attachments=1", "images=1 attachments=1"]

    # a later turn still sees the document and the image
    with client.stream("POST", f"/api/conversations/{cid}/turns", json={"text": "REPORT", "targets": ["gpt"]}) as r:
        later = [d["content"] for e, d in read_sse(r) if e == "message_done"]
    assert later == ["images=1 attachments=1"]

    # the browser gets names and kinds, never the extracted text
    detail = client.get(f"/api/conversations/{cid}").json()
    atts = detail["messages"][0]["attachments"]
    assert [a["kind"] for a in atts] == ["text", "image"] and all("text" not in a for a in atts)

    served = client.get(f"/api/attachments/{img.json()['id']}/content")
    assert served.status_code == 200 and served.headers["content-type"] == "image/png"

    # an attachment belongs to one message only
    with client.stream("POST", f"/api/conversations/{cid}/turns",
                       json={"text": "REPORT", "targets": ["gpt"], "attachment_ids": ids}) as r:
        reused = read_sse(r)
    assert reused[0][1]["user_message"]["attachments"] == []

    # deleting the conversation deletes the files
    assert len(list(settings.attachments_dir.iterdir())) == 2
    client.delete(f"/api/conversations/{cid}")
    assert list(settings.attachments_dir.iterdir()) == []


def test_attachment_only_message_and_validation(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    url = f"/api/conversations/{cid}/turns"
    assert client.post(url, json={"text": "  ", "targets": ["gpt"]}).status_code == 422

    aid = upload(client, "notes.txt", b"hello", "text/plain").json()["id"]
    with client.stream("POST", url, json={"text": "", "targets": ["gpt"], "attachment_ids": [aid]}) as r:
        assert r.status_code == 200
        read_sse(r)
    assert client.get(f"/api/conversations/{cid}").json()["title"] == "notes.txt"

    bad = upload(client, "deck.pptx", b"PK\x03\x04", "application/octet-stream")
    assert bad.status_code == 415 and "aren't supported" in bad.json()["detail"]


def test_an_attached_web_page_is_served_as_plain_text(client):
    # Served as text/html, its script would run on the app's own origin and could use the API.
    page = upload(client, "saved.html", b"<script>fetch('/api/conversations')</script>", "text/html")
    assert page.status_code == 201
    served = client.get(f"/api/attachments/{page.json()['id']}/content")
    assert served.headers["content-type"] == "text/plain; charset=utf-8"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["content-security-policy"] == "sandbox"
