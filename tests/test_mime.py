"""Unit tests for strict MIME dispatching and input normalization."""

from __future__ import annotations

from pathlib import Path

import pytest
from google.genai._gaos.types.interactions import (
    audiocontent,
    documentcontent,
    imagecontent,
    textcontent,
    videocontent,
)
from mcp.server.mcpserver.exceptions import ToolError

from gemini_decisions_mcp.mime import (
    STRICT_MIME_REGISTRY,
    normalize_input,
    normalize_input_item,
    plan_input,
    validate_remote_uri,
)


def test_strict_mime_office_and_media_files(tmp_path: Path) -> None:
    xlsx = tmp_path / "report.xlsx"
    xlsx.write_bytes(b"PK\x03\x04dummy")
    doc_item = normalize_input_item(str(xlsx))
    assert isinstance(doc_item, documentcontent.DocumentContent)
    assert doc_item.mime_type == STRICT_MIME_REGISTRY[".xlsx"]

    docx = tmp_path / "spec.docx"
    docx.write_bytes(b"PK\x03\x04dummy")
    docx_item = normalize_input_item(docx)
    assert isinstance(docx_item, documentcontent.DocumentContent)
    assert docx_item.mime_type == STRICT_MIME_REGISTRY[".docx"]

    pptx = tmp_path / "deck.pptx"
    pptx.write_bytes(b"PK\x03\x04dummy")
    pptx_item = normalize_input_item(pptx)
    assert isinstance(pptx_item, documentcontent.DocumentContent)
    assert pptx_item.mime_type == STRICT_MIME_REGISTRY[".pptx"]

    pdf = tmp_path / "manual.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    pdf_item = normalize_input_item(pdf)
    assert isinstance(pdf_item, documentcontent.DocumentContent)
    assert pdf_item.mime_type == "application/pdf"

    png = tmp_path / "screen.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")
    img_item = normalize_input_item(png)
    assert isinstance(img_item, imagecontent.ImageContent)
    assert img_item.mime_type == "image/png"

    wav = tmp_path / "clip.wav"
    wav.write_bytes(b"RIFF")
    audio_item = normalize_input_item(wav)
    assert isinstance(audio_item, audiocontent.AudioContent)
    assert audio_item.mime_type == "audio/wav"

    mp4 = tmp_path / "demo.mp4"
    mp4.write_bytes(b"ftyp")
    video_item = normalize_input_item(mp4)
    assert isinstance(video_item, videocontent.VideoContent)
    assert video_item.mime_type == "video/mp4"

    flv = tmp_path / "demo.flv"
    flv.write_bytes(b"FLV\x01")
    flv_item = normalize_input_item(flv)
    assert isinstance(flv_item, videocontent.VideoContent)
    assert flv_item.mime_type == "video/x-flv"

    weba = tmp_path / "voice.weba"
    weba.write_bytes(b"\x1aE\xdf\xa3")
    weba_item = normalize_input_item(weba)
    assert isinstance(weba_item, audiocontent.AudioContent)
    assert weba_item.mime_type == "audio/webm"


def test_text_file_and_raw_string(tmp_path: Path) -> None:
    py_file = tmp_path / "app.py"
    py_file.write_text("TIMEOUT = 15\n", encoding="utf-8")

    file_item = normalize_input_item(str(py_file))
    assert isinstance(file_item, textcontent.TextContent)
    assert file_item.text == "TIMEOUT = 15\n"

    tsx_file = tmp_path / "App.tsx"
    tsx_file.write_text("export const App = () => <div />;\n", encoding="utf-8")
    tsx_item = normalize_input_item(tsx_file)
    assert isinstance(tsx_item, textcontent.TextContent)
    assert "<div />" in tsx_item.text

    raw_item = normalize_input_item("plain text state")
    assert isinstance(raw_item, textcontent.TextContent)
    assert raw_item.text == "plain text state"


def test_unknown_binary_extension_is_rejected(tmp_path: Path) -> None:
    unknown = tmp_path / "archive.bin"
    unknown.write_bytes(b"\x00\x01\x02")
    with pytest.raises(ToolError, match="Unsupported file extension"):
        normalize_input_item(unknown)


def test_dict_media_with_missing_mime_raises(tmp_path: Path) -> None:
    unknown = tmp_path / "blob.xyz"
    unknown.write_bytes(b"\x00\x01")
    with pytest.raises(ToolError, match="Missing or unknown MIME type"):
        normalize_input_item({"type": "document", "data": str(unknown)})


def test_dict_media_preserves_resolution_and_processing(tmp_path: Path) -> None:
    mp4 = tmp_path / "clip.mp4"
    mp4.write_bytes(b"ftyp")
    vid = normalize_input_item({"type": "video", "data": str(mp4), "resolution": "low"})
    assert isinstance(vid, videocontent.VideoContent)
    assert vid.mime_type == "video/mp4"
    assert vid.resolution == "low"

    png = tmp_path / "shot.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")
    img = normalize_input_item({"type": "image", "data": str(png), "resolution": "high"})
    assert isinstance(img, imagecontent.ImageContent)
    assert img.resolution == "high"

    pdf = tmp_path / "contract.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    doc = normalize_input_item(
        {
            "type": "document",
            "data": str(pdf),
            "resolution": "low",
        }
    )
    assert isinstance(doc, documentcontent.DocumentContent)
    assert doc.mime_type == "application/pdf"
    assert doc.resolution == "low"


def test_normalize_input_list(tmp_path: Path) -> None:
    md_file = tmp_path / "spec.md"
    md_file.write_text("# Spec", encoding="utf-8")
    items = normalize_input(["Header", md_file, {"key": "value"}])
    assert len(items) == 3
    assert all(isinstance(elem, textcontent.TextContent) for elem in items)


def test_rejects_empty_files_and_blank_state(tmp_path: Path) -> None:
    empty_pdf = tmp_path / "empty.pdf"
    empty_pdf.write_bytes(b"")
    with pytest.raises(ToolError, match="empty \\(0 bytes\\)"):
        normalize_input_item(empty_pdf)

    blank_txt = tmp_path / "blank.txt"
    blank_txt.write_text("   \n\t  ", encoding="utf-8")
    with pytest.raises(ToolError, match="empty or whitespace-only"):
        normalize_input_item(blank_txt)

    with pytest.raises(ToolError, match="empty or whitespace-only"):
        normalize_input("   \n")

    with pytest.raises(ToolError, match="list cannot be empty"):
        normalize_input([])

    with pytest.raises(ToolError, match="dict cannot be empty"):
        normalize_input({})

    with pytest.raises(ToolError, match="empty or whitespace-only"):
        normalize_input({"type": "text", "text": "  "})


def test_enforces_inline_byte_budget_and_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    img_a = tmp_path / "a.png"
    img_b = tmp_path / "b.png"
    img_a.write_bytes(b"\x89PNG" + b"x" * 600)
    img_b.write_bytes(b"\x89PNG" + b"y" * 600)

    # Single file base64 size (~808 bytes) fits under 1000, but two files (~1616 bytes) exceed it
    assert normalize_input(img_a, max_inline_bytes=1000) is not None
    with pytest.raises(ToolError, match="exceeds the inline payload limit"):
        normalize_input([img_a, img_b], max_inline_bytes=1000)

    # Environment variable override
    monkeypatch.setenv("GEMINI_DECISION_MAX_INLINE_BYTES", "500")
    with pytest.raises(ToolError, match="exceeds the inline payload limit"):
        normalize_input(img_a)

    # Setting 0 disables the cap
    monkeypatch.setenv("GEMINI_DECISION_MAX_INLINE_BYTES", "0")
    assert normalize_input([img_a, img_b]) is not None


def test_long_multiline_text_and_inline_base64_do_not_raise_enametoolong() -> None:
    long_text = "Phase 1 specification summary:\n" + ("requirement detail " * 80)
    text_item = normalize_input_item(long_text)
    assert isinstance(text_item, textcontent.TextContent)
    assert text_item.text == long_text

    # Inline base64 string > 255 bytes in a structured media dict must not trigger OSError(ENAMETOOLONG)
    inline_b64 = "A" * 500
    media_dict = {"type": "image", "data": inline_b64, "mime_type": "image/png"}
    normalized = normalize_input_item(media_dict)
    assert normalized == media_dict


def test_hybrid_remote_input_disambiguation_and_https_uri_validation() -> None:
    # Bare https:// URLs stay plain TextContent (safe for phishing/link evaluation)
    bare_url = "https://phishing.example.com/login.png?token=abc"
    bare_plan = plan_input(bare_url)
    assert bare_plan.items[0].transport == "inline_text"
    assert isinstance(bare_plan.materialize_sync(), textcontent.TextContent)

    # Standalone files/<id> and structured file dicts become files_api_ref
    ref_plan = plan_input(
        [
            "files/abc_123",
            {"type": "file", "name": "files/def-456"},
            {
                "type": "file",
                "uri": "https://generativelanguage.googleapis.com/v1beta/files/ghi789",
            },
            {"type": "video", "uri": "files/vid001", "resolution": "low"},
        ]
    )
    assert [it.transport for it in ref_plan.items] == [
        "files_api_ref",
        "files_api_ref",
        "files_api_ref",
        "files_api_ref",
    ]
    assert [it.file_name for it in ref_plan.items] == [
        "files/abc_123",
        "files/def-456",
        "files/ghi789",
        "files/vid001",
    ]
    assert ref_plan.items[3].extra_kwargs == {"resolution": "low"}

    # Structured HTTPS media dicts infer strict MIME from extension and redact signed query params
    remote_plan = plan_input(
        [
            {
                "type": "document",
                "uri": "https://storage.googleapis.com/bucket/sheet.xlsx?X-Goog-Signature=secret123",
                "resolution": "low",
            },
            {
                "type": "image",
                "uri": "https://cdn.example.com/opaque-asset-id?sig=topsecret",
            },
        ]
    )
    assert [it.transport for it in remote_plan.items] == ["remote_uri", "remote_uri"]
    assert remote_plan.items[0].mime_type == STRICT_MIME_REGISTRY[".xlsx"]
    assert "secret123" not in (remote_plan.items[0].display_uri or "")
    assert remote_plan.items[0].display_uri == "https://storage.googleapis.com/bucket/sheet.xlsx?[REDACTED]"
    assert remote_plan.items[1].mime_type is None
    assert "topsecret" not in (remote_plan.items[1].display_uri or "")

    materialized = remote_plan.materialize_sync()
    assert isinstance(materialized[0], documentcontent.DocumentContent)
    assert materialized[0].uri.startswith("https://storage.googleapis.com/bucket/sheet.xlsx?")
    assert materialized[0].mime_type == STRICT_MIME_REGISTRY[".xlsx"]
    assert isinstance(materialized[1], imagecontent.ImageContent)
    assert materialized[1].mime_type is None


@pytest.mark.parametrize(
    "bad_uri",
    [
        "http://example.com/image.png",
        "file:///etc/passwd",
        "ftp://example.com/doc.pdf",
        "https://user:pass@example.com/doc.pdf",
        "https://localhost/secret.png",
        "https://127.0.0.1/secret.png",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/internal.pdf",
        "https://[::1]/secret.png",
        "https://service.internal/report.pdf",
    ],
)
def test_validate_remote_uri_rejects_unsafe_urls(bad_uri: str) -> None:
    with pytest.raises(ToolError):
        validate_remote_uri(bad_uri)


def test_remote_media_dict_rejects_conflicting_fields_and_mime_mismatch() -> None:
    with pytest.raises(ToolError, match="cannot specify both"):
        plan_input({"type": "image", "data": "abc", "uri": "https://example.com/a.png"})

    with pytest.raises(ToolError, match="requires either 'data' or 'uri'"):
        plan_input({"type": "image"})

    with pytest.raises(ToolError, match="does not match content type 'image'"):
        plan_input({"type": "image", "uri": "https://example.com/report.pdf"})

    with pytest.raises(ToolError, match="Invalid Files API reference"):
        plan_input({"type": "file", "name": "not-a-file-ref"})


def test_plan_input_promotes_largest_local_files_to_auto_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    small_png = tmp_path / "small.png"
    big_pdf = tmp_path / "big.pdf"
    small_png.write_bytes(b"\x89PNG" + b"a" * 200)  # ~272B base64
    big_pdf.write_bytes(b"%PDF" + b"b" * 900)  # ~1208B base64

    plan = plan_input([small_png, big_pdf], max_inline_bytes=1000, auto_upload=True)
    assert plan.items[0].transport == "inline_media"
    assert plan.items[1].transport == "auto_upload"
    assert plan.total_inline_bytes <= 1000
    assert len(plan.auto_upload_items) == 1
    assert plan.auto_upload_items[0].local_path == big_pdf

    # Disabling auto-upload via env raises inline budget error
    monkeypatch.setenv("GEMINI_DECISION_AUTO_UPLOAD", "false")
    with pytest.raises(ToolError, match="exceeds the inline payload limit"):
        plan_input([small_png, big_pdf], max_inline_bytes=1000)

    # Enforces Files API maximum upload size guard
    monkeypatch.setenv("GEMINI_DECISION_AUTO_UPLOAD", "true")
    monkeypatch.setattr("gemini_decisions_mcp.mime.DEFAULT_MAX_UPLOAD_BYTES", 500)
    with pytest.raises(ToolError, match="maximum upload size"):
        plan_input(big_pdf, max_inline_bytes=100)
