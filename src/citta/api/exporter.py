"""Episode summary & transcript exporter (Markdown, Plain Text, and clean plain-minutes PDF).

Produces shareable exports of any stored Citta Episode with selectable scope:
- `both`: Summary (overview, action items, waiting-on, memories) AND full transcript
- `summary`: Summary, action items, waiting-on deliverables, and memories only
- `transcript`: Full transcript (and English reading when present) only
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

VALID_EXPORT_FORMATS = frozenset({"md", "txt", "pdf"})
VALID_EXPORT_SCOPES = frozenset({"both", "summary", "transcript"})

_UMLAUT_MAP = str.maketrans(
    {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "ß": "ss",
        "Ä": "Ae",
        "Ö": "Oe",
        "Ü": "Ue",
    }
)

_FONT_CANDIDATES: list[tuple[str, str]] = [
    (
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ),
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ),
    (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ),
    (
        "/Library/Fonts/Arial Unicode.ttf",
        "/Library/Fonts/Arial Unicode.ttf",
    ),
]

_FALLBACK_SCRIPT_FONTS: list[tuple[str, str]] = [
    ("NotoMalayalam", "/usr/share/fonts/truetype/noto/NotoSerifMalayalam-Regular.ttf"),
    ("NotoMalayalam", "/usr/share/fonts/truetype/noto/NotoSansMalayalam-Regular.ttf"),
    ("NotoDevanagari", "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"),
    ("NotoTamil", "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf"),
]


def _fmt_local_dt(utc_sec: Any, tz_name: str, fmt: str) -> str:
    try:
        ts = float(utc_sec or 0)
        if ts <= 0:
            return ""
        dt = datetime.fromtimestamp(ts, tz=UTC).astimezone(ZoneInfo(tz_name))
        return dt.strftime(fmt)
    except Exception:
        return ""


def _fmt_duration(start_utc: Any, end_utc: Any) -> str:
    try:
        s = int(float(start_utc or 0))
        e = int(float(end_utc or 0))
        if s <= 0 or e <= s:
            return ""
        mins = round((e - s) / 60.0)
        if mins < 1:
            return f"{e - s}s"
        if mins < 60:
            return f"{mins} min"
        hrs, rem = divmod(mins, 60)
        return f"{hrs}h {rem}m" if rem else f"{hrs}h"
    except Exception:
        return ""


def _episode_title(detail: dict[str, Any]) -> str:
    explicit = str(detail.get("title") or "").strip()
    if explicit:
        return explicit[:120]
    summary = str(detail.get("summary") or "").strip()
    if summary:
        first = summary.splitlines()[0].strip()
        if first:
            return first[:120]
    transcript = str(detail.get("transcript") or "").strip()
    if transcript:
        return transcript.splitlines()[0].strip()[:80]
    return "Recorded Episode"


def _parse_overview_sections(overview: str) -> list[tuple[str | None, list[str], bool]]:
    """Split plain-text structured overview into `(heading, lines, is_bullet_list)` blocks."""
    blocks: list[tuple[str | None, list[str], bool]] = []
    raw = (overview or "").strip()
    if not raw:
        return blocks
    for chunk in re.split(r"\n\s*\n", raw):
        lines = [line.strip() for line in chunk.splitlines() if line.strip()]
        if not lines:
            continue
        if (
            len(lines) > 1
            and lines[0].endswith(":")
            and all(ln.startswith(("•", "-", "*")) for ln in lines[1:])
        ):
            heading = lines[0][:-1].strip()
            bullets = [re.sub(r"^[•\-\*]+\s*", "", ln).strip() for ln in lines[1:]]
            blocks.append((heading, [b for b in bullets if b], True))
        else:
            blocks.append((None, ["\n".join(lines)], False))
    return blocks


def _active_todos(detail: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in detail.get("todos") or []:
        st = str(t.get("status") or "").strip().lower()
        if st in ("dismissed", "cancelled"):
            continue
        out.append(t)
    return out


def _meta_parts(detail: dict[str, Any], tz_name: str) -> list[str]:
    start_utc = detail.get("started_at") or 0
    end_utc = detail.get("ended_at") or 0
    date_str = _fmt_local_dt(start_utc, tz_name, "%Y-%m-%d %H:%M")
    end_clock = _fmt_local_dt(end_utc, tz_name, "%H:%M")
    if date_str and end_clock and float(end_utc or 0) > float(start_utc or 0):
        date_display = f"{date_str}-{end_clock}"
    else:
        date_display = date_str or str(detail.get("created_at_utc") or "")[:16].replace("T", " ")

    parts: list[str] = []
    if date_display:
        parts.append(date_display)
    lang = str(detail.get("language") or "").strip().upper()
    if lang:
        parts.append(lang)
    src = str(detail.get("source") or "").strip()
    if src:
        parts.append(src)
    dur = _fmt_duration(start_utc, end_utc)
    if dur:
        parts.append(dur)
    speakers = [str(s).strip() for s in (detail.get("speakers") or []) if str(s).strip()]
    if speakers:
        parts.append(", ".join(speakers))
    return parts


def build_export_filename(
    title: str,
    start_utc: Any,
    ext: str,
    include: str = "both",
    tz_name: str = "UTC",
) -> str:
    """Create a safe, human-readable ASCII download filename."""
    clean_ext = ext.lower().lstrip(".")
    if clean_ext not in VALID_EXPORT_FORMATS:
        clean_ext = "md"
    date_prefix = _fmt_local_dt(start_utc, tz_name, "%Y-%m-%d") or "episode"
    translated = (title or "Episode").translate(_UMLAUT_MAP)
    slug = re.sub(r"[^A-Za-z0-9]+", "_", translated).strip("_")[:56] or "Episode"
    scope_suffix = ""
    if include == "summary":
        scope_suffix = "_summary"
    elif include == "transcript":
        scope_suffix = "_transcript"
    return f"{date_prefix}_{slug}{scope_suffix}.{clean_ext}"


def render_episode_markdown(
    detail: dict[str, Any],
    *,
    include: str = "both",
    tz_name: str = "UTC",
) -> str:
    title = _episode_title(detail)
    summary = str(detail.get("summary") or "").strip()
    transcript = str(detail.get("transcript") or "").strip()
    english = str(detail.get("english_reading") or "").strip()
    lang = str(detail.get("language") or "en").strip().upper()
    todos = _active_todos(detail)
    waiting = detail.get("waiting_on") or []
    memories = detail.get("memories") or []
    meta = " · ".join(_meta_parts(detail, tz_name))

    lines: list[str] = [f"# {title}"]
    if meta:
        lines.append(f"*{meta}*")
    lines.append("")

    if include in ("both", "summary"):
        lines.append("## Summary")
        lines.append("")
        if summary:
            for heading, block_lines, is_bullets in _parse_overview_sections(summary):
                if heading:
                    lines.append(f"### {heading}")
                    lines.append("")
                if is_bullets:
                    for item in block_lines:
                        lines.append(f"- {item}")
                else:
                    for para in block_lines:
                        lines.append(para)
                lines.append("")
        else:
            lines.append("_No summary recorded yet._")
            lines.append("")

        if todos:
            lines.append("## Action Items")
            lines.append("")
            for t in todos:
                done = str(t.get("status") or "").strip().lower() == "done"
                box = "[x]" if done else "[ ]"
                due = str(t.get("due_hint") or "").strip()
                due_suffix = f" *(Due: {due})*" if due else ""
                lines.append(f"- {box} {str(t.get('title') or '').strip()}{due_suffix}")
            lines.append("")

        if waiting:
            lines.append("## Waiting On")
            lines.append("")
            for w in waiting:
                person = str(w.get("person") or "Contact").strip()
                item = str(w.get("item") or "").strip()
                lines.append(f"- **{person}**: {item}")
            lines.append("")

        if memories:
            lines.append("## Memories")
            lines.append("")
            for m in memories:
                cat = str(m.get("category") or "fact").strip()
                content = str(m.get("content") or "").strip()
                if content:
                    lines.append(f"- [{cat}] {content}")
            lines.append("")

    if include in ("both", "transcript"):
        lines.append("## Transcript")
        lines.append("")
        if not transcript and not english:
            lines.append("_No transcript stored._")
            lines.append("")
        else:
            has_en = bool(english and english != transcript)
            lines.append(english if has_en else transcript)
            if has_en and transcript:
                lines.append("")
                lines.append(f"> Original ({lang}): {transcript}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_episode_text(
    detail: dict[str, Any],
    *,
    include: str = "both",
    tz_name: str = "UTC",
) -> str:
    title = _episode_title(detail)
    summary = str(detail.get("summary") or "").strip()
    transcript = str(detail.get("transcript") or "").strip()
    english = str(detail.get("english_reading") or "").strip()
    lang = str(detail.get("language") or "en").strip().upper()
    todos = _active_todos(detail)
    waiting = detail.get("waiting_on") or []
    memories = detail.get("memories") or []
    meta = " | ".join(_meta_parts(detail, tz_name))

    lines: list[str] = [title]
    if meta:
        lines.append(meta)
    lines.append("=" * min(72, max(24, len(title))))
    lines.append("")

    if include in ("both", "summary"):
        lines.append("SUMMARY")
        lines.append("")
        if summary:
            for heading, block_lines, is_bullets in _parse_overview_sections(summary):
                if heading:
                    lines.append(f"{heading}:")
                if is_bullets:
                    for item in block_lines:
                        lines.append(f"- {item}")
                else:
                    for para in block_lines:
                        lines.append(para)
                lines.append("")
        else:
            lines.append("No summary recorded yet.")
            lines.append("")

        if todos:
            lines.append("ACTION ITEMS")
            for t in todos:
                done = str(t.get("status") or "").strip().lower() == "done"
                mark = "[x]" if done else "[ ]"
                due = str(t.get("due_hint") or "").strip()
                due_suffix = f" (Due: {due})" if due else ""
                lines.append(f"{mark} {str(t.get('title') or '').strip()}{due_suffix}")
            lines.append("")

        if waiting:
            lines.append("WAITING ON")
            for w in waiting:
                person = str(w.get("person") or "Contact").strip()
                item = str(w.get("item") or "").strip()
                lines.append(f"- {person}: {item}")
            lines.append("")

        if memories:
            lines.append("MEMORIES")
            for m in memories:
                cat = str(m.get("category") or "fact").strip()
                content = str(m.get("content") or "").strip()
                if content:
                    lines.append(f"- [{cat}] {content}")
            lines.append("")

    if include in ("both", "transcript"):
        lines.append("TRANSCRIPT")
        lines.append("")
        if not transcript and not english:
            lines.append("No transcript stored.")
            lines.append("")
        else:
            has_en = bool(english and english != transcript)
            lines.append(english if has_en else transcript)
            if has_en and transcript:
                lines.append("")
                lines.append(f"Original ({lang}): {transcript}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _soft_break_long_tokens(text: str, max_token_len: int = 64) -> str:
    """Prevent FPDF line-wrap overflow on unspaced URLs or long identifiers."""
    parts = re.split(r"(\s+)", text or "")
    out: list[str] = []
    for p in parts:
        if len(p) > max_token_len and not p.isspace():
            chunks = [p[i : i + max_token_len] for i in range(0, len(p), max_token_len)]
            out.append(" ".join(chunks))
        else:
            out.append(p)
    return "".join(out)


def _latin1_safe(text: str) -> str:
    return (
        (text or "")
        .replace("\u2013", "-")
        .replace("\u2014", "--")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u201e", '"')
        .replace("\u2026", "...")
        .replace("\u2022", "-")
        .encode("latin-1", "replace")
        .decode("latin-1")
    )


def render_episode_pdf(
    detail: dict[str, Any],
    *,
    include: str = "both",
    tz_name: str = "UTC",
) -> bytes:
    """Render a crisp, plain-minutes A4 PDF with orphan-header page-break protection."""
    from fpdf import FPDF

    title = _episode_title(detail)
    summary = str(detail.get("summary") or "").strip()
    transcript = str(detail.get("transcript") or "").strip()
    english = str(detail.get("english_reading") or "").strip()
    lang = str(detail.get("language") or "en").strip().upper()
    todos = _active_todos(detail)
    waiting = detail.get("waiting_on") or []
    memories = detail.get("memories") or []
    meta = "  |  ".join(_meta_parts(detail, tz_name))

    class _MinutesPdf(FPDF):
        def __init__(self, doc_title: str, font_name: str, is_unicode: bool) -> None:
            super().__init__(orientation="P", unit="mm", format="A4")
            self._doc_title = doc_title
            self._font_name = font_name
            self._is_unicode = is_unicode

        def footer(self) -> None:
            self.set_y(-14)
            self.set_draw_color(215, 215, 215)
            self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
            self.ln(2)
            self.set_font(self._font_name, "", 8)
            self.set_text_color(120, 120, 120)
            short_t = self._doc_title[:70] + ("..." if len(self._doc_title) > 70 else "")
            if not self._is_unicode:
                short_t = _latin1_safe(short_t)
            self.cell(0, 5, short_t, align="L")
            self.set_x(self.l_margin)
            self.cell(0, 5, f"Page {self.page_no()} / {{nb}}", align="R")

    regular_ttf: str | None = None
    bold_ttf: str | None = None
    for reg_p, bold_p in _FONT_CANDIDATES:
        if Path(reg_p).is_file():
            regular_ttf = reg_p
            bold_ttf = bold_p if Path(bold_p).is_file() else reg_p
            break

    is_unicode = regular_ttf is not None
    font_family = "CittaSans" if is_unicode else "Helvetica"

    pdf = _MinutesPdf(title, font_family, is_unicode)
    pdf.alias_nb_pages()
    pdf.set_margins(18, 18, 18)
    pdf.set_auto_page_break(auto=True, margin=20)

    if is_unicode and regular_ttf and bold_ttf:
        pdf.add_font(font_family, "", regular_ttf)
        pdf.add_font(font_family, "B", bold_ttf)
        fallbacks: list[str] = []
        seen_fb: set[str] = set()
        for fb_name, fb_path in _FALLBACK_SCRIPT_FONTS:
            if fb_name not in seen_fb and Path(fb_path).is_file():
                pdf.add_font(fb_name, "", fb_path)
                fallbacks.append(fb_name)
                seen_fb.add(fb_name)
        if fallbacks:
            pdf.set_fallback_fonts(fallbacks)

    def _clean(s: str) -> str:
        s_br = _soft_break_long_tokens(s)
        return s_br if is_unicode else _latin1_safe(s_br)

    def _section_heading(label: str) -> None:
        if pdf.get_y() > pdf.h - pdf.b_margin - 34:
            pdf.add_page()
        pdf.ln(3)
        pdf.set_x(pdf.l_margin)
        pdf.set_font(font_family, "B", 11)
        pdf.set_text_color(30, 30, 30)
        pdf.cell(0, 6.5, _clean(label), new_x="LMARGIN", new_y="NEXT")
        pdf.set_draw_color(210, 210, 210)
        y_line = pdf.get_y()
        pdf.line(pdf.l_margin, y_line, pdf.w - pdf.r_margin, y_line)
        pdf.ln(2.5)

    pdf.add_page()

    pdf.set_font(font_family, "B", 15)
    pdf.set_text_color(20, 20, 20)
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(0, 7.5, _clean(title))
    if meta:
        pdf.ln(1)
        pdf.set_font(font_family, "", 9)
        pdf.set_text_color(105, 105, 105)
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(0, 5, _clean(meta))
    pdf.ln(2)
    pdf.set_draw_color(180, 180, 180)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(3)

    if include in ("both", "summary"):
        _section_heading("Summary")
        if summary:
            for heading, block_lines, is_bullets in _parse_overview_sections(summary):
                if heading:
                    if pdf.get_y() > pdf.h - pdf.b_margin - 18:
                        pdf.add_page()
                    pdf.ln(1)
                    pdf.set_x(pdf.l_margin)
                    pdf.set_font(font_family, "B", 9.5)
                    pdf.set_text_color(55, 55, 55)
                    pdf.multi_cell(0, 5.5, _clean(heading))
                pdf.set_font(font_family, "", 10)
                pdf.set_text_color(30, 30, 30)
                if is_bullets:
                    for item in block_lines:
                        pdf.set_x(pdf.l_margin + 3)
                        pdf.multi_cell(0, 5.5, _clean(f"- {item}"))
                else:
                    for para in block_lines:
                        pdf.set_x(pdf.l_margin)
                        pdf.multi_cell(0, 5.5, _clean(para))
                pdf.ln(1.5)
        else:
            pdf.set_font(font_family, "", 9.5)
            pdf.set_text_color(110, 110, 110)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(0, 5.5, "No summary recorded yet.")

        if todos:
            _section_heading("Action Items")
            pdf.set_font(font_family, "", 9.8)
            pdf.set_text_color(30, 30, 30)
            for t in todos:
                done = str(t.get("status") or "").strip().lower() == "done"
                mark = "[x]" if done else "[ ]"
                due = str(t.get("due_hint") or "").strip()
                due_suffix = f" (Due: {due})" if due else ""
                pdf.set_x(pdf.l_margin + 2)
                pdf.multi_cell(0, 5.5, _clean(f"{mark} {str(t.get('title') or '').strip()}{due_suffix}"))
                pdf.ln(0.6)

        if waiting:
            _section_heading("Waiting On")
            pdf.set_font(font_family, "", 9.8)
            pdf.set_text_color(30, 30, 30)
            for w in waiting:
                person = str(w.get("person") or "Contact").strip()
                item = str(w.get("item") or "").strip()
                pdf.set_x(pdf.l_margin + 2)
                pdf.multi_cell(0, 5.5, _clean(f"- {person}: {item}"))
                pdf.ln(0.6)

        if memories:
            _section_heading("Memories")
            pdf.set_font(font_family, "", 9.8)
            pdf.set_text_color(30, 30, 30)
            for m in memories:
                cat = str(m.get("category") or "fact").strip()
                content = str(m.get("content") or "").strip()
                if content:
                    pdf.set_x(pdf.l_margin + 2)
                    pdf.multi_cell(0, 5.5, _clean(f"- [{cat}] {content}"))
                    pdf.ln(0.6)

    if include in ("both", "transcript"):
        _section_heading("Transcript")
        if not transcript and not english:
            pdf.set_font(font_family, "", 9.5)
            pdf.set_text_color(110, 110, 110)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(0, 5.5, "No transcript stored.")
        else:
            has_en = bool(english and english != transcript)
            body_text = english if has_en else transcript
            for para in body_text.splitlines():
                line = para.strip()
                if not line:
                    continue
                if pdf.get_y() > pdf.h - pdf.b_margin - 14:
                    pdf.add_page()
                pdf.set_x(pdf.l_margin)
                pdf.set_font(font_family, "", 9.6)
                pdf.set_text_color(25, 25, 25)
                pdf.multi_cell(0, 5.2, _clean(line))
                pdf.ln(1.2)
            if has_en and transcript:
                if pdf.get_y() > pdf.h - pdf.b_margin - 18:
                    pdf.add_page()
                pdf.set_x(pdf.l_margin)
                pdf.set_font(font_family, "B", 8.8)
                pdf.set_text_color(75, 75, 75)
                pdf.cell(0, 4.8, _clean(f"Original ({lang}):"), new_x="LMARGIN", new_y="NEXT")
                pdf.set_x(pdf.l_margin + 3)
                pdf.set_font(font_family, "", 8.8)
                pdf.set_text_color(105, 105, 105)
                pdf.multi_cell(0, 4.8, _clean(transcript))

    return bytes(pdf.output())


def export_episode_bytes(
    detail: dict[str, Any],
    *,
    fmt: str = "md",
    include: str = "both",
    tz_name: str = "UTC",
) -> tuple[bytes, str, str]:
    """Export an episode detail dict into `(bytes, media_type, download_filename)`."""
    norm_fmt = (fmt or "md").strip().lower()
    if norm_fmt not in VALID_EXPORT_FORMATS:
        raise ValueError(f"Unsupported export format: {fmt!r}. Choose one of: md, txt, pdf")
    norm_inc = (include or "both").strip().lower()
    if norm_inc not in VALID_EXPORT_SCOPES:
        raise ValueError(f"Unsupported export scope: {include!r}. Choose one of: both, summary, transcript")

    title = _episode_title(detail)
    start_utc = detail.get("started_at") or 0
    filename = build_export_filename(title, start_utc, norm_fmt, include=norm_inc, tz_name=tz_name)

    if norm_fmt == "md":
        content = render_episode_markdown(detail, include=norm_inc, tz_name=tz_name).encode("utf-8")
        return content, "text/markdown; charset=utf-8", filename
    if norm_fmt == "txt":
        content = render_episode_text(detail, include=norm_inc, tz_name=tz_name).encode("utf-8")
        return content, "text/plain; charset=utf-8", filename
    content = render_episode_pdf(detail, include=norm_inc, tz_name=tz_name)
    return content, "application/pdf", filename
