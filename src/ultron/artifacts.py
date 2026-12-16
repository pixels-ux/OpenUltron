"""Documents, slides, spreadsheets, dashboards, whiteboards, designs and PDFs.

Artifacts are stored under the Ultron config directory, one folder per
artifact, and served by an unguessable share token. Text inputs are escaped
before they are put into HTML or SVG. PDF and image editing use Pillow when it
is installed and report a clear error when it is missing.
"""

from __future__ import annotations

import csv
import html
import io
import ipaddress
import math
import os
import re
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ultron.core.paths import get_config_dir

KINDS = ("doc", "slides", "sheets", "dashboard", "whiteboard", "design", "pdf", "image")
MIME = {
    "doc": "text/html; charset=utf-8",
    "slides": "text/html; charset=utf-8",
    "sheets": "text/csv; charset=utf-8",
    "dashboard": "text/html; charset=utf-8",
    "whiteboard": "image/svg+xml; charset=utf-8",
    "design": "image/svg+xml; charset=utf-8",
    "pdf": "application/pdf",
    "image": "image/png",
}
EXT = {
    "doc": "html",
    "slides": "html",
    "sheets": "csv",
    "dashboard": "html",
    "whiteboard": "svg",
    "design": "svg",
    "pdf": "pdf",
    "image": "png",
}
_SLUG = re.compile(r"[^a-z0-9]+")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HEX_COLOR = re.compile(
    r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})"
)
_FORMULA_START = re.compile(r"[=+\-@]")
_NEGATIVE_NUMBER = re.compile(r"[+-]\d+(?:\.\d+)?")
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _csv_cell(value: Any) -> str:
    """Stop spreadsheet formulas in user cell text (CSV injection)."""
    text = str(value)
    stripped = text.lstrip()
    if stripped and _FORMULA_START.match(stripped):
        if not _NEGATIVE_NUMBER.fullmatch(stripped):
            return "'" + text
    return text


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _slug(value: str) -> str:
    text = _SLUG.sub("-", re.sub(r"[^A-Za-z0-9]+", "-", value.lower())).strip("-")
    return (text or "artifact")[:60]


def _title(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()[:200]
    if not text:
        raise ValueError("An artifact needs a title.")
    return text


def _ascii_host(host: str) -> str:
    if ":" in host:
        try:
            return f"[{ipaddress.IPv6Address(host)}]"
        except ValueError:
            return ""
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return ""
    if len(ascii_host) > 253:
        return ""
    if not all(_HOST_LABEL.fullmatch(label) for label in ascii_host.split(".")):
        return ""
    return ascii_host


def _trusted_public_base(raw: str) -> str:
    """Validate ULTRON_PUBLIC_URL as an absolute http(s) base, or return ''."""
    text = str(raw or "").strip()
    if not text or any(ch.isspace() or ord(ch) < 32 for ch in text):
        return ""
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        return ""
    if parts.username is not None or parts.password is not None:
        return ""
    if parts.query or parts.fragment:
        return ""
    if parts.path not in {"", "/"} and not parts.path.startswith("/"):
        return ""
    host = _ascii_host(parts.hostname)
    if not host:
        return ""
    if port is not None and not 1 <= port <= 65535:
        return ""
    path = parts.path.rstrip("/")
    if ".." in path.split("/"):
        return ""
    netloc = f"{host}:{port}" if port is not None else host
    return f"{scheme}://{netloc}{path}"


def _local_port() -> int:
    raw = os.environ.get("ULTRON_API_PORT", "").strip()
    if raw.isdigit():
        port = int(raw)
        if 1 <= port <= 65535:
            return port
    return 8000


def share_base_url() -> str:
    base = _trusted_public_base(os.environ.get("ULTRON_PUBLIC_URL", ""))
    return base or f"http://localhost:{_local_port()}"


def share_url(token: str) -> str:
    return f"{share_base_url()}/v1/artifacts/{token}"


def _page(title: str, body: str, extra_css: str = "") -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(title)}</title>
<style>
:root {{ color-scheme: dark; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  background: #101218; color: #eef1f7; line-height: 1.55; }}
main {{ max-width: 900px; margin: 0 auto; padding: 48px 28px 72px; }}
h1 {{ font-size: 2rem; margin: 0 0 24px; letter-spacing: -0.02em; }}
h2 {{ font-size: 1.35rem; margin: 32px 0 12px; }}
p, li {{ font-size: 1rem; }}
ul {{ padding-left: 1.3em; }}
a {{ color: #ff7a6b; }}
{extra_css}
</style>
</head>
<body><main>{body}</main></body>
</html>
"""


def _doc_html(title: str, content: Any, sections: Any = None) -> str:
    raw_parts: list[str] = []
    if isinstance(content, str) and content.strip():
        raw_parts.append(content)
    if isinstance(sections, list):
        for section in sections:
            if isinstance(section, dict):
                heading = str(
                    section.get("heading") or section.get("title") or ""
                ).strip()
                text = str(section.get("content") or section.get("body") or "").strip()
                if heading:
                    raw_parts.append(f"## {heading}")
                if text:
                    raw_parts.append(text)
            elif section is not None:
                raw_parts.append(str(section))
    if not raw_parts:
        raise ValueError("A document needs content or sections.")
    out: list[str] = [f"<h1>{_e(title)}</h1>"]
    in_list = False
    for line in "\n\n".join(raw_parts).splitlines():
        stripped = line.strip()
        if stripped.startswith(("- ", "* ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_e(stripped[2:])}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if not stripped:
            continue
        if stripped.startswith("#"):
            text = stripped.lstrip("#").strip()
            level = 2 if len(stripped) - len(stripped.lstrip("#")) >= 2 else 1
            out.append(f"<h{level}>{_e(text)}</h{level}>")
        else:
            out.append(f"<p>{_e(stripped)}</p>")
    if in_list:
        out.append("</ul>")
    return _page(title, "\n".join(out))


def _slides_html(title: str, slides: Any, content: Any = None) -> str:
    items: list[dict[str, Any]] = []
    if isinstance(slides, list) and slides:
        for slide in slides:
            if isinstance(slide, dict):
                items.append(
                    {
                        "title": str(slide.get("title") or slide.get("heading") or ""),
                        "bullets": slide.get("bullets") or slide.get("content") or [],
                    }
                )
            elif slide is not None:
                items.append({"title": "", "bullets": [str(slide)]})
    elif isinstance(content, str) and content.strip():
        blocks = [b.strip() for b in re.split(r"\n-{3,}\n", content) if b.strip()]
        for block in blocks:
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines:
                continue
            items.append(
                {
                    "title": lines[0].lstrip("#").strip(),
                    "bullets": [ln.lstrip("-* ").strip() for ln in lines[1:]],
                }
            )
    if not items:
        raise ValueError("A slide deck needs at least one slide.")
    items = items[:60]
    sections = []
    for index, slide in enumerate(items):
        bullets = slide["bullets"]
        if isinstance(bullets, str):
            bullets = [ln.strip() for ln in bullets.splitlines() if ln.strip()]
        if not isinstance(bullets, list):
            bullets = [str(bullets)]
        lis = "".join(f"<li>{_e(b)}</li>" for b in bullets[:20])
        heading = f"<h2>{_e(slide['title'])}</h2>" if slide["title"] else ""
        sections.append(
            f'<section class="slide{" active" if index == 0 else ""}">'
            f"<div>{heading}<ul>{lis}</ul></div>"
            f'<span class="counter">{index + 1} / {len(items)}</span></section>'
        )
    body = (
        f'<div class="deck" data-title="{_e(title)}">{"".join(sections)}</div>'
        "<script>"
        "const s=[...document.querySelectorAll('.slide')];let i=0;"
        "function go(n){i=(n+s.length)%s.length;s.forEach((el,k)=>el.classList.toggle('active',k===i));}"
        "addEventListener('keydown',e=>{if(['ArrowRight',' ','PageDown'].includes(e.key))go(i+1);"
        "if(['ArrowLeft','PageUp'].includes(e.key))go(i-1);});"
        "addEventListener('click',e=>{if(e.clientX>innerWidth*0.65)go(i+1);"
        "else if(e.clientX<innerWidth*0.35)go(i-1);});"
        "</script>"
    )
    css = """
main { max-width: 1100px; }
.deck { position: relative; min-height: 70vh; background: #171a24; border: 1px solid #2a2f3f;
  border-radius: 20px; padding: 56px 64px; box-shadow: 0 20px 60px rgba(0,0,0,.35); }
.slide { display: none; flex-direction: column; justify-content: center; min-height: 60vh; }
.slide.active { display: flex; }
.slide h2 { font-size: 2.2rem; margin: 0 0 24px; }
.slide li { font-size: 1.25rem; margin: 10px 0; }
.counter { position: absolute; right: 28px; bottom: 20px; color: #8e96ad; font-size: .85rem; }
"""
    return _page(title, body, css)


def _sheets_csv(rows: Any, columns: Any = None) -> str:
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows:
        raise ValueError("A spreadsheet needs rows.")
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    if columns and isinstance(columns, list):
        headers = [str(c) for c in columns]
    elif isinstance(rows[0], dict):
        headers = [str(k) for k in rows[0].keys()]
    else:
        headers = []
    if headers:
        writer.writerow([_csv_cell(h) for h in headers])
    for row in rows[:5000]:
        if isinstance(row, dict):
            writer.writerow([_csv_cell(row.get(h, "")) for h in headers])
        elif isinstance(row, (list, tuple)):
            writer.writerow([_csv_cell(c) for c in row[:60]])
        else:
            writer.writerow([_csv_cell(row)])
    return out.getvalue()


def _dashboard_html(title: str, metrics: Any, content: Any = "") -> str:
    if isinstance(metrics, dict):
        metrics = [{"label": k, "value": v} for k, v in metrics.items()]
    if not isinstance(metrics, list):
        metrics = []
    clean: list[dict[str, Any]] = []
    numbers: list[float] = []
    for item in metrics[:40]:
        if isinstance(item, dict):
            label = str(item.get("label") or item.get("name") or "")
            value = item.get("value")
            unit = str(item.get("unit") or "")
            delta = item.get("delta")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            label, value, unit, delta = str(item[0]), item[1], "", None
        else:
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            numeric = None
        if numeric is not None and math.isfinite(numeric):
            numbers.append(abs(numeric))
        clean.append(
            {"label": label, "value": value, "unit": unit, "delta": delta, "n": numeric}
        )
    if not clean:
        raise ValueError("A dashboard needs metrics.")
    top = max(numbers) if numbers else 1.0
    cards = []
    for item in clean:
        pct = (
            int(round(abs(item["n"]) / top * 100))
            if item["n"] is not None and top
            else 0
        )
        delta = (
            f'<span class="delta">{_e(item["delta"])}</span>'
            if item["delta"] not in (None, "")
            else ""
        )
        cards.append(
            '<div class="card">'
            f'<div class="label">{_e(item["label"])}</div>'
            f'<div class="value">{_e(item["value"])}{_e(item["unit"])}{delta}</div>'
            f'<div class="bar"><span style="width:{pct}%"></span></div>'
            "</div>"
        )
    note = f"<p>{_e(content)}</p>" if content else ""
    body = f'<h1>{_e(title)}</h1>{note}<div class="grid">{"".join(cards)}</div>'
    css = """
main { max-width: 1100px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 18px; }
.card { background: #171a24; border: 1px solid #2a2f3f; border-radius: 16px; padding: 20px; }
.label { color: #aab2c5; font-size: .85rem; text-transform: uppercase; letter-spacing: .06em; }
.value { font-size: 1.8rem; font-weight: 700; margin: 8px 0 14px; }
.delta { font-size: .85rem; margin-left: 8px; color: #7fd6a8; }
.bar { height: 6px; background: #252b3a; border-radius: 99px; overflow: hidden; }
.bar span { display: block; height: 100%; background: #ff6a5c; border-radius: 99px; }
"""
    return _page(title, body, css)


def _whiteboard_svg(title: str, nodes: Any, edges: Any = None) -> str:
    if not nodes:
        raise ValueError("A whiteboard needs nodes.")
    if isinstance(nodes, list) and all(isinstance(n, str) for n in nodes):
        nodes = [{"label": n} for n in nodes]
    if not isinstance(nodes, list):
        raise ValueError("nodes must be a list.")
    clean_nodes: list[dict[str, Any]] = []
    ids: dict[str, int] = {}
    for index, node in enumerate(nodes[:200]):
        if isinstance(node, dict):
            raw_id = str(node.get("id") or f"n{index + 1}")
            label = str(node.get("label") or node.get("text") or raw_id)[:120]
            try:
                x = float(node.get("x", 60 + (index % 4) * 240))
                y = float(node.get("y", 60 + (index // 4) * 160))
            except (TypeError, ValueError):
                x = 60 + (index % 4) * 240
                y = 60 + (index // 4) * 160
            color = str(node.get("color") or "#171a24")[:20]
            if not _HEX_COLOR.fullmatch(color):
                color = "#171a24"
        else:
            raw_id, label = f"n{index + 1}", str(node)[:120]
            x, y, color = 60 + (index % 4) * 240, 60 + (index // 4) * 160, "#171a24"
        x, y = min(max(x, 0), 4000), min(max(y, 0), 3000)
        ids[raw_id] = len(clean_nodes)
        clean_nodes.append(
            {"id": raw_id, "label": label, "x": x, "y": y, "color": color}
        )
    w, h = 260, 96
    layout_w = max((n["x"] + w for n in clean_nodes), default=800) + 60
    layout_h = max((n["y"] + h for n in clean_nodes), default=500) + 60
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{layout_w}" height="{layout_h}"'
        f' viewBox="0 0 {layout_w} {layout_h}">',
        '<defs><marker id="arrow" markerWidth="10" markerHeight="10" refX="8"'
        ' refY="3" orient="auto"><path d="M0,0 L0,6 L9,3 z" fill="#ff6a5c"/></marker></defs>',
        '<rect width="100%" height="100%" fill="#0e1016"/>',
        f'<text x="24" y="32" fill="#eef1f7" font-family="sans-serif"'
        f' font-size="18" font-weight="700">{_e(title)}</text>',
    ]
    if isinstance(edges, list):
        for edge in edges[:400]:
            if isinstance(edge, dict):
                a, b = str(edge.get("from") or ""), str(edge.get("to") or "")
            elif isinstance(edge, (list, tuple)) and len(edge) >= 2:
                a, b = str(edge[0]), str(edge[1])
            else:
                continue
            if a not in ids or b not in ids or a == b:
                continue
            na, nb = clean_nodes[ids[a]], clean_nodes[ids[b]]
            x1, y1 = na["x"] + w / 2, na["y"] + h / 2
            x2, y2 = nb["x"] + w / 2, nb["y"] + h / 2
            parts.append(
                f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" y2="{y2:.0f}"'
                ' stroke="#ff6a5c" stroke-width="2" marker-end="url(#arrow)"/>'
            )
    for node in clean_nodes:
        parts.append(
            f'<g><rect x="{node["x"]:.0f}" y="{node["y"]:.0f}" width="{w}" height="{h}"'
            f' rx="14" fill="{node["color"]}" stroke="#ff6a5c" stroke-width="2"/>'
            f'<text x="{node["x"] + w / 2:.0f}" y="{node["y"] + h / 2 + 5:.0f}"'
            ' fill="#eef1f7" text-anchor="middle" font-family="sans-serif"'
            f' font-size="16">{_e(node["label"])}</text></g>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _design_svg(
    title: str, subtitle: str = "", accent: str = "#ff6a5c", background: str = "#101218"
) -> str:
    accent = accent if _HEX_COLOR.fullmatch(accent) else "#ff6a5c"
    background = background if _HEX_COLOR.fullmatch(background) else "#101218"
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630"'
        ' viewBox="0 0 1200 630">'
        '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{background}"/>'
        f'<stop offset="1" stop-color="{accent}" stop-opacity="0.35"/></linearGradient>'
        '</defs><rect width="1200" height="630" fill="url(#bg)"/>'
        f'<circle cx="1040" cy="120" r="210" fill="{accent}" opacity="0.22"/>'
        f'<circle cx="150" cy="560" r="170" fill="{accent}" opacity="0.16"/>'
        f'<text x="90" y="290" fill="#fff" font-family="sans-serif" font-size="76"'
        f' font-weight="800">{_e(title[:70])}</text>'
        f'<text x="92" y="365" fill="#e6e9f2" font-family="sans-serif" font-size="30"'
        f' opacity="0.85">{_e(subtitle[:120])}</text>'
        "</svg>"
    )


def _pdf_bytes(title: str, content: Any) -> bytes:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError(
            "PDF creation needs Pillow. Install with: pip install pillow"
        ) from exc
    if not isinstance(content, str) or not content.strip():
        raise ValueError("A PDF needs content.")
    W, H = 1240, 1754
    margin = 90
    max_width = W - margin * 2

    def font(size: int):
        for path in (
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/Library/Fonts/Arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
        ):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    def new_page():
        page = Image.new("RGB", (W, H), "white")
        return page, ImageDraw.Draw(page)

    title_font, body_font = font(46), font(25)
    pages: list[Any] = []
    img, draw = new_page()
    draw.text((margin, margin), title[:120], fill="#111111", font=title_font)
    y = margin + 90
    line_h = 36
    for raw_line in content.splitlines():
        text = raw_line.rstrip()
        if not text:
            y += line_h // 2
            continue
        words = text.split()
        line = ""
        for word in words:
            trial = f"{line} {word}".strip()
            try:
                width = draw.textlength(trial, font=body_font)
            except AttributeError:
                width = len(trial) * 13
            if width > max_width and line:
                if y + line_h > H - margin:
                    pages.append(img)
                    img, draw = new_page()
                    y = margin
                draw.text((margin, y), line, fill="#222222", font=body_font)
                y += line_h
                line = word
            else:
                line = trial
        if line:
            if y + line_h > H - margin:
                pages.append(img)
                img, draw = new_page()
                y = margin
            draw.text((margin, y), line, fill="#222222", font=body_font)
            y += line_h
    pages.append(img)
    out = io.BytesIO()
    first, rest = pages[0], pages[1:]
    first.save(out, "PDF", save_all=True, append_images=rest, resolution=150.0)
    return out.getvalue()


def _edit_image(source_path: str, operations: list[dict[str, Any]]) -> bytes:
    try:
        from PIL import Image, ImageEnhance, ImageFilter, ImageOps
    except ImportError as exc:
        raise RuntimeError(
            "Image editing needs Pillow. Install with: pip install pillow"
        ) from exc
    src = Path(str(source_path)).expanduser()
    if not src.is_file():
        raise ValueError(f"Image not found: {source_path}")
    if src.stat().st_size > 40 * 1024 * 1024:
        raise ValueError("Image is too large to edit (max 40 MB).")
    if not isinstance(operations, list) or not operations:
        raise ValueError("Give at least one edit operation.")
    if len(operations) > 40:
        raise ValueError("Too many edit operations (max 40).")

    def factor(step: dict[str, Any], name: str) -> float:
        value = float(step.get("factor", 1.0))
        if not math.isfinite(value) or value < 0 or value > 4:
            raise ValueError(f"{name} factor must be 0..4.")
        return value

    with Image.open(src) as opened:
        img = (
            opened.convert("RGBA")
            if opened.mode in ("RGBA", "LA", "P")
            else opened.convert("RGB")
        )
        for step in operations:
            if not isinstance(step, dict):
                raise ValueError("Each edit operation must be an object.")
            op = str(step.get("op") or step.get("action") or "").strip().lower()
            if op == "crop":
                x, y = int(step.get("x", 0)), int(step.get("y", 0))
                w, h = (
                    int(step.get("w") or step.get("width") or 0),
                    int(step.get("h") or step.get("height") or 0),
                )
                if x < 0 or y < 0 or w <= 0 or h <= 0:
                    raise ValueError("crop needs x, y, w and h (positive).")
                img = img.crop((x, y, x + w, y + h))
            elif op == "resize":
                w = int(step.get("width") or step.get("w") or 0)
                h = int(step.get("height") or step.get("h") or 0)
                if w <= 0 or h <= 0 or w > 8000 or h > 8000:
                    raise ValueError("resize needs width and height (1..8000).")
                if w * h > 25_000_000:
                    raise ValueError("resize is too large (max 25 megapixels).")
                img = img.resize((w, h), Image.LANCZOS)
            elif op == "rotate":
                deg = float(step.get("degrees", step.get("angle", 0)))
                if not math.isfinite(deg):
                    raise ValueError("rotate needs finite degrees.")
                img = img.rotate(deg, expand=True)
            elif op == "grayscale":
                img = ImageOps.grayscale(img)
            elif op == "blur":
                radius = float(step.get("radius", 2))
                if not math.isfinite(radius) or radius < 0 or radius > 100:
                    raise ValueError("blur radius must be 0..100.")
                img = img.filter(ImageFilter.GaussianBlur(radius))
            elif op == "brightness":
                img = ImageEnhance.Brightness(img).enhance(factor(step, "brightness"))
            elif op == "contrast":
                img = ImageEnhance.Contrast(img).enhance(factor(step, "contrast"))
            elif op == "flip":
                direction = str(step.get("direction") or "horizontal").lower()
                if direction in {"horizontal", "h"}:
                    img = ImageOps.mirror(img)
                elif direction in {"vertical", "v"}:
                    img = ImageOps.flip(img)
                else:
                    raise ValueError("flip direction must be horizontal or vertical.")
            elif op == "text":
                text = str(step.get("text") or "")[:200]
                if not text:
                    raise ValueError("text operation needs text.")
                x, y = int(step.get("x", 20)), int(step.get("y", 20))
                size = max(8, min(int(step.get("size", 32)), 400))
                color = str(step.get("color") or "white")
                from PIL import ImageDraw, ImageFont

                try:
                    fnt = ImageFont.load_default(size=size)
                except TypeError:
                    fnt = ImageFont.load_default()
                ImageDraw.Draw(img).text((x, y), text, fill=color, font=fnt)
            else:
                raise ValueError(f"Unknown image edit '{op}'.")
    out = io.BytesIO()
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    img.save(out, "PNG")
    return out.getvalue()


class ArtifactStore:
    """SQLite index plus files on disk for generated artifacts."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root else get_config_dir() / "artifacts"
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "artifacts.db"
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS artifacts (
                id TEXT PRIMARY KEY,
                token TEXT UNIQUE NOT NULL,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                filename TEXT NOT NULL,
                mime TEXT NOT NULL,
                size INTEGER NOT NULL,
                created_at REAL NOT NULL
            )"""
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def _row(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        meta = dict(row)
        meta["share_url"] = share_url(meta["token"])
        return meta

    def save(
        self, kind: str, title: str, data: bytes, filename: str = ""
    ) -> dict[str, Any]:
        if kind not in KINDS:
            raise ValueError(f"Unknown artifact kind '{kind}'.")
        title = _title(title)
        artifact_id = uuid.uuid4().hex[:12]
        token = secrets.token_urlsafe(18)
        name = filename or f"{_slug(title)}.{EXT[kind]}"
        if "/" in name or "\\" in name or name.startswith("."):
            raise ValueError("Invalid artifact filename.")
        folder = self.root / artifact_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        now = time.time()
        self._conn.execute(
            "INSERT INTO artifacts (id, token, kind, title, filename, mime, size, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (artifact_id, token, kind, title, name, MIME[kind], len(data), now),
        )
        self._conn.commit()
        return self.get(artifact_id) or {}

    def get(self, artifact_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM artifacts WHERE id = ?", (str(artifact_id),)
        ).fetchone()
        return self._row(row)

    def by_token(self, token: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM artifacts WHERE token = ?", (str(token),)
        ).fetchone()
        return self._row(row)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM artifacts ORDER BY created_at DESC LIMIT ?",
            (max(1, min(int(limit or 50), 200)),),
        ).fetchall()
        return [self._row(r) or {} for r in rows]

    def file_path(self, meta: dict[str, Any]) -> Path:
        folder = (self.root / meta["id"]).resolve()
        path = (folder / meta["filename"]).resolve()
        if path.parent != folder:
            raise ValueError("Invalid artifact path.")
        return path

    def read(self, token: str) -> tuple[dict[str, Any], bytes]:
        meta = self.by_token(token)
        if meta is None:
            raise KeyError("Artifact not found")
        path = self.file_path(meta)
        if not path.is_file():
            raise FileNotFoundError("Artifact file is missing")
        return meta, path.read_bytes()


def create_artifact(kind: str, title: str, **fields: Any) -> dict[str, Any]:
    """Render and store an artifact of the given kind."""
    kind_key = str(kind or "").strip().lower()
    if kind_key not in KINDS:
        raise ValueError(
            "kind must be one of: " + ", ".join(k for k in KINDS if k != "image")
        )
    if kind_key == "image":
        raise ValueError("Use edit_image to make an image artifact.")
    title_text = _title(title)
    if kind_key == "doc":
        data = _doc_html(
            title_text, fields.get("content"), fields.get("sections")
        ).encode()
    elif kind_key == "slides":
        data = _slides_html(
            title_text, fields.get("slides"), fields.get("content")
        ).encode()
    elif kind_key == "sheets":
        data = _sheets_csv(fields.get("rows"), fields.get("columns")).encode()
    elif kind_key == "dashboard":
        data = _dashboard_html(
            title_text, fields.get("metrics"), fields.get("content") or ""
        ).encode()
    elif kind_key == "whiteboard":
        data = _whiteboard_svg(
            title_text, fields.get("nodes"), fields.get("edges")
        ).encode()
    elif kind_key == "design":
        data = _design_svg(
            title_text,
            str(fields.get("subtitle") or ""),
            str(fields.get("accent") or "#ff6a5c"),
            str(fields.get("background") or "#101218"),
        ).encode()
    else:  # pdf
        data = _pdf_bytes(title_text, fields.get("content"))
    store = ArtifactStore()
    try:
        return store.save(kind_key, title_text, data)
    finally:
        store.close()


def edit_image(
    source_path: str, operations: list[dict[str, Any]], title: str = ""
) -> dict[str, Any]:
    data = _edit_image(source_path, operations)
    title_text = _title(title or Path(str(source_path)).stem)
    store = ArtifactStore()
    try:
        return store.save("image", title_text, data, f"{_slug(title_text)}.png")
    finally:
        store.close()


def email_valid(address: str) -> bool:
    return bool(_EMAIL_RE.fullmatch(str(address or "").strip()))


__all__ = [
    "ArtifactStore",
    "EXT",
    "KINDS",
    "MIME",
    "create_artifact",
    "edit_image",
    "email_valid",
    "share_base_url",
    "share_url",
]
