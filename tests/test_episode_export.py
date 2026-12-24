"""TDD tests for episode summary & transcript export (Markdown, Plain Text, and PDF)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from citta.api.exporter import (
    build_export_filename,
    export_episode_bytes,
    render_episode_markdown,
    render_episode_pdf,
    render_episode_text,
)
from citta.api.server import create_app
from citta.config import RuntimePaths
from citta.memory import CittaStore


def test_export_filename_sanitization_and_scope_suffixes() -> None:
    assert build_export_filename("Ärzte & Steuer / Rückblick!", 1765792800, "pdf", include="both", tz_name="UTC").endswith(
        "_Aerzte_Steuer_Rueckblick.pdf"
    )
    assert build_export_filename("Standup", 1765792800, "md", include="summary", tz_name="UTC").endswith(
        "_Standup_summary.md"
    )
    assert build_export_filename("Standup", 1765792800, "txt", include="transcript", tz_name="UTC").endswith(
        "_Standup_transcript.txt"
    )


def test_render_markdown_text_and_pdf_respect_scopes_and_skip_dismissed_todos() -> None:
    detail = {
        "id": "ep_test01",
        "started_at": 1765792800.0,
        "ended_at": 1765793400.0,
        "source": "omi_ble",
        "language": "de",
        "speakers": ["Maya", "Dr. Weber"],
        "summary": "Dental follow-up scheduled.\n\nKey Dates & Actions:\n• Jan 8: Visit Praxis Weber",
        "transcript": "Wir treffen uns am achten Januar in der Praxis Weber.",
        "english_reading": "We meet on January 8 at Weber practice.",
        "todos": [
            {"title": "Bring insurance card", "status": "open", "due_hint": "Jan 8"},
            {"title": "Confirm appointment", "status": "done", "due_hint": ""},
            {"title": "Dismissed chatter item", "status": "dismissed", "due_hint": ""},
        ],
        "waiting_on": [{"person": "Dr. Weber", "item": "X-ray results", "status": "open"}],
        "memories": [{"content": "Dentist is Praxis Weber at Marienplatz 8.", "category": "health"}],
    }

    md_both = render_episode_markdown(detail, include="both", tz_name="UTC")
    assert "## Summary" in md_both
    assert "## Action Items" in md_both
    assert "- [ ] Bring insurance card" in md_both
    assert "- [x] Confirm appointment" in md_both
    assert "Dismissed chatter item" not in md_both
    assert "## Waiting On" in md_both
    assert "**Dr. Weber**: X-ray results" in md_both
    assert "## Transcript" in md_both
    assert "We meet on January 8 at Weber practice." in md_both
    assert "Original (DE):" in md_both

    md_summary_only = render_episode_markdown(detail, include="summary", tz_name="UTC")
    assert "## Summary" in md_summary_only
    assert "## Transcript" not in md_summary_only

    txt_transcript_only = render_episode_text(detail, include="transcript", tz_name="UTC")
    assert "TRANSCRIPT" in txt_transcript_only
    assert "SUMMARY" not in txt_transcript_only

    pdf_bytes = render_episode_pdf(detail, include="both", tz_name="UTC")
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 800

    # Long transcript forces multi-page PDF without crashing
    long_detail = {**detail, "transcript": "\n".join(f"Line {i}: Detailed meeting note about release milestones." for i in range(120))}
    long_pdf = render_episode_pdf(long_detail, include="both", tz_name="UTC")
    assert long_pdf.startswith(b"%PDF-")
    assert len(long_pdf) > len(pdf_bytes)


def test_episode_export_http_endpoint_auth_formats_and_errors(tmp_path: Path) -> None:
    paths = RuntimePaths(data_dir=tmp_path, db_path=tmp_path / "citta.db", models_dir=tmp_path / "models")
    app = create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)
    with TestClient(app) as client:
        code = app.state.bootstrap_challenge["challenge"].code
        admin_tok = client.post("/v1/pair/claim", json={"code": code, "device_name": "Export Admin"}).json()["token"]
        admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

        dev_tok = client.post(
            "/v1/devices/tokens",
            headers=admin_hdr,
            json={"device_name": "Reader Device", "scopes": ["device"]},
        ).json()["token"]
        dev_hdr = {"Authorization": f"Bearer {dev_tok}"}

        store: CittaStore = app.state.store
        ep = store.add_episode(
            transcript="Sam promised to send the test vector tomorrow.",
            summary="Test vector follow-up",
            source="omi_ble",
            language="en",
            speakers=["Maya", "Sam"],
        )
        store.add_todo(title="Review test vector", episode_id=ep["id"])
        store.add_waiting_on(person="Sam", item="Test vector", episode_id=ep["id"])

        # Unauthenticated denied
        assert client.get(f"/v1/episodes/{ep['id']}/export").status_code == 401

        # Markdown export (device scope sufficient)
        r_md = client.get(f"/v1/episodes/{ep['id']}/export", headers=dev_hdr, params={"format": "md", "include": "both"})
        assert r_md.status_code == 200
        assert r_md.headers["content-type"].startswith("text/markdown")
        assert r_md.headers["cache-control"] == "no-store"
        assert 'attachment; filename="' in r_md.headers["content-disposition"]
        assert "Review test vector" in r_md.text
        assert "Test vector follow-up" in r_md.text

        # Plain text export
        r_txt = client.get(f"/v1/episodes/{ep['id']}/export", headers=dev_hdr, params={"format": "txt", "include": "summary"})
        assert r_txt.status_code == 200
        assert r_txt.headers["content-type"].startswith("text/plain")
        assert "SUMMARY" in r_txt.text
        assert "TRANSCRIPT" not in r_txt.text

        # PDF export
        r_pdf = client.get(f"/v1/episodes/{ep['id']}/export", headers=dev_hdr, params={"format": "pdf", "include": "both"})
        assert r_pdf.status_code == 200
        assert r_pdf.headers["content-type"] == "application/pdf"
        assert r_pdf.content.startswith(b"%PDF-")

        # 404 on unknown episode, 400 on invalid format/include
        assert client.get("/v1/episodes/ep_missing/export", headers=dev_hdr).status_code == 404
        assert client.get(f"/v1/episodes/{ep['id']}/export", headers=dev_hdr, params={"format": "docx"}).status_code == 400
        assert client.get(f"/v1/episodes/{ep['id']}/export", headers=dev_hdr, params={"include": "invalid"}).status_code == 400

        # Direct helper validation
        payload, mime, fname = export_episode_bytes(store.get_episode_detail(ep["id"]), fmt="pdf", include="summary")
        assert payload.startswith(b"%PDF-")
        assert mime == "application/pdf"
        assert fname.endswith("_summary.pdf")


def test_render_pdf_latin1_fallback_without_system_ttf_fonts(monkeypatch) -> None:
    from citta.api import exporter

    monkeypatch.setattr(exporter, "_FONT_CANDIDATES", [])
    detail = {
        "id": "ep_notf01",
        "started_at": 1765792800.0,
        "summary": "„Ärzte“-Rückblick & മലയാളം note",
        "transcript": "Überprüfung abgeschlossen – നാളെ കാണാം.",
        "language": "de",
        "source": "omi_ble",
    }
    pdf_bytes = render_episode_pdf(detail, include="both", tz_name="UTC")
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 600
