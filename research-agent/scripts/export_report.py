#!/usr/bin/env python3
"""
Research Agent Report Exporter (Zero-Dependency)

Converts a Markdown research report (file path or saved session_id from
plugin_data/research-agent/reports/) into:
  - Standalone HTML (.html) with publication-grade typography & inline SVG diagrams
  - PDF (.pdf) via headless Microsoft Edge or Google Chrome
  - Word (.docx) generated directly as a valid Office Open XML package (with embedded images)

Supports:
  - Headings, paragraphs, blockquotes, lists, task checkboxes, tables, code blocks
  - Markdown images ![alt](path) (embedded as base64 in HTML/PDF and word/media in DOCX)
  - Mermaid flowchart LR / flowchart TD blocks rendered directly to crisp vector SVG
    (and rasterized via headless Edge for DOCX when available)

Usage:
  python export_report.py --input report.md --format pdf --output report.pdf
  python export_report.py --session 20261125-quantum --format html
  python export_report.py --input report.md --format all
"""

from __future__ import annotations

import argparse
import base64
import html
import mimetypes
import re
import shutil
import struct
import subprocess
import tempfile
import textwrap
import zipfile
from collections import defaultdict, deque
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape


# ---------------------------------------------------------------------------
# Pure-Python Mermaid Flowchart (LR / TD) -> Crisp Vector SVG Renderer
# ---------------------------------------------------------------------------

def _parse_mermaid_flowchart(code: str) -> tuple[str, dict[str, str], list[tuple[str, str, str]]] | None:
    """Parse Mermaid flowchart LR/TD/TB into (direction, nodes_dict, edges_list)."""
    lines = [l.strip() for l in code.strip().splitlines() if l.strip() and not l.strip().startswith("%%")]
    if not lines:
        return None
    header = lines[0]
    m = re.match(r"^(?:flowchart|graph)\s+(LR|RL|TD|TB|BT)\b", header, re.I)
    if not m:
        return None
    direction = m.group(1).upper()
    if direction == "TB":
        direction = "TD"

    nodes: dict[str, str] = {}
    edges: list[tuple[str, str, str]] = []

    node_pat = re.compile(
        r'^([A-Za-z0-9_]+)\s*(?:\["([^"]*)"\]|\[([^\]]*)\]|\("([^"]*)"\)|\(([^)]*)\)|\{\{"([^"]*)"\}\}|\{"([^"]*)"\}|\{([^}]*)\})?$'
    )

    def _register_node(token: str) -> str:
        token = token.strip()
        nm = node_pat.match(token)
        if not nm:
            clean_id = re.sub(r"[^A-Za-z0-9_]", "_", token) or "node"
            nodes.setdefault(clean_id, token)
            return clean_id
        nid = nm.group(1)
        label = next((g for g in nm.groups()[1:] if g is not None), None)
        if label is not None:
            nodes[nid] = label.replace("<br/>", "\n").replace("<br>", "\n").strip()
        else:
            nodes.setdefault(nid, nid)
        return nid

    # Split edges on -->, ---, -.->, ==> with optional |label|
    edge_splitter = re.compile(r"\s*(?:-->|==>|-.->|---)\s*(?:\|([^|]*)\|\s*)?")

    for line in lines[1:]:
        if line.startswith(("style ", "classDef ", "class ", "subgraph ", "end", "linkStyle ")):
            continue
        # Handle chained or single edges while ignoring brackets when splitting
        parts: list[str] = []
        edge_labels: list[str] = []
        pos = 0
        bracket_depth = 0
        quote_char: str | None = None
        i = 0
        while i < len(line):
            ch = line[i]
            if quote_char:
                if ch == quote_char:
                    quote_char = None
                i += 1
                continue
            if ch in ('"', "'"):
                quote_char = ch
                i += 1
                continue
            if ch in "([{":
                bracket_depth += 1
                i += 1
                continue
            if ch in ")]}":
                bracket_depth = max(0, bracket_depth - 1)
                i += 1
                continue
            if bracket_depth == 0:
                em = edge_splitter.match(line, i)
                if em:
                    parts.append(line[pos:i].strip())
                    edge_labels.append((em.group(1) or "").strip())
                    i = em.end()
                    pos = i
                    continue
            i += 1
        parts.append(line[pos:].strip())

        if len(parts) == 1 and parts[0]:
            _register_node(parts[0])
        else:
            def _split_amp(expr: str) -> list[str]:
                res, buf = [], []
                bd, qc = 0, None
                for ch in expr:
                    if qc:
                        if ch == qc:
                            qc = None
                        buf.append(ch)
                    elif ch in ('"', "'"):
                        qc = ch
                        buf.append(ch)
                    elif ch in "([{":
                        bd += 1
                        buf.append(ch)
                    elif ch in ")]}":
                        bd = max(0, bd - 1)
                        buf.append(ch)
                    elif ch == "&" and bd == 0:
                        item = "".join(buf).strip()
                        if item:
                            res.append(item)
                        buf = []
                    else:
                        buf.append(ch)
                tail = "".join(buf).strip()
                if tail:
                    res.append(tail)
                return res

            # Also support '&' fan-in/fan-out outside quotes/brackets like A & B --> C
            for idx in range(len(parts) - 1):
                src_group = _split_amp(parts[idx])
                dst_group = _split_amp(parts[idx + 1])
                lbl = edge_labels[idx]
                for sg in src_group:
                    u = _register_node(sg)
                    for dg in dst_group:
                        v = _register_node(dg)
                        edges.append((u, v, lbl))

    if not nodes:
        return None
    return direction, nodes, edges


def render_mermaid_svg(code: str) -> str | None:
    """Render a Mermaid flowchart LR/TD into a clean, IEEE-friendly vector SVG."""
    parsed = _parse_mermaid_flowchart(code)
    if not parsed:
        return None
    direction, nodes, edges = parsed

    # Longest-path topological layering so DAGs lay out cleanly
    adj: dict[str, list[str]] = defaultdict(list)
    indeg: dict[str, int] = {nid: 0 for nid in nodes}
    for u, v, _ in edges:
        if v not in adj[u]:
            adj[u].append(v)
            indeg[v] = indeg.get(v, 0) + 1

    layer: dict[str, int] = {nid: 0 for nid in nodes}
    q = deque([nid for nid, deg in indeg.items() if deg == 0])
    visited = 0
    while q:
        u = q.popleft()
        visited += 1
        for v in adj[u]:
            layer[v] = max(layer[v], layer[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    # Handle cycles gracefully if any nodes weren't reached
    if visited < len(nodes):
        for nid in nodes:
            if nid not in layer:
                layer[nid] = 0

    layers: dict[int, list[str]] = defaultdict(list)
    for nid in nodes:
        layers[layer[nid]].append(nid)

    # Wrap text & size each box
    wrap_width = 24 if direction in ("LR", "RL") else 34
    box_info: dict[str, dict[str, object]] = {}
    for nid, label in nodes.items():
        wrapped_lines: list[str] = []
        for raw_ln in label.splitlines():
            wrapped_lines.extend(textwrap.wrap(raw_ln, width=wrap_width) or [""])
        max_chars = max((len(l) for l in wrapped_lines), default=8)
        w = max(130, min(250, max_chars * 7 + 28))
        h = max(48, len(wrapped_lines) * 16 + 22)
        box_info[nid] = {"lines": wrapped_lines, "w": w, "h": h}

    pad_x = 24
    pad_y = 24
    gap_main = 56
    gap_cross = 26

    # Compute coordinates
    coords: dict[str, tuple[float, float, float, float]] = {}
    sorted_layer_ids = sorted(layers.keys())

    if direction in ("LR", "RL"):
        if direction == "RL":
            sorted_layer_ids.reverse()
        col_widths = {lid: max(float(box_info[n]["w"]) for n in layers[lid]) for lid in sorted_layer_ids}
        col_heights = {
            lid: sum(float(box_info[n]["h"]) for n in layers[lid]) + gap_cross * max(0, len(layers[lid]) - 1)
            for lid in sorted_layer_ids
        }
        max_col_h = max(col_heights.values(), default=100.0)
        cur_x = float(pad_x)
        for lid in sorted_layer_ids:
            cw = col_widths[lid]
            ch = col_heights[lid]
            cur_y = float(pad_y) + (max_col_h - ch) / 2.0
            for nid in layers[lid]:
                bw = float(box_info[nid]["w"])
                bh = float(box_info[nid]["h"])
                bx = cur_x + (cw - bw) / 2.0
                coords[nid] = (bx, cur_y, bw, bh)
                cur_y += bh + gap_cross
            cur_x += cw + gap_main
        total_w = cur_x - gap_main + pad_x
        total_h = max_col_h + 2 * pad_y
    else:
        if direction == "BT":
            sorted_layer_ids.reverse()
        row_heights = {lid: max(float(box_info[n]["h"]) for n in layers[lid]) for lid in sorted_layer_ids}
        row_widths = {
            lid: sum(float(box_info[n]["w"]) for n in layers[lid]) + gap_cross * max(0, len(layers[lid]) - 1)
            for lid in sorted_layer_ids
        }
        max_row_w = max(row_widths.values(), default=200.0)
        cur_y = float(pad_y)
        for lid in sorted_layer_ids:
            rh = row_heights[lid]
            rw = row_widths[lid]
            cur_x = float(pad_x) + (max_row_w - rw) / 2.0
            for nid in layers[lid]:
                bw = float(box_info[nid]["w"])
                bh = float(box_info[nid]["h"])
                by = cur_y + (rh - bh) / 2.0
                coords[nid] = (cur_x, by, bw, bh)
                cur_x += bw + gap_cross
            cur_y += rh + gap_main
        total_w = max_row_w + 2 * pad_x
        total_h = cur_y - gap_main + pad_y

    # Build crisp IEEE-friendly vector SVG
    svg: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {int(total_w)} {int(total_h)}" '
        f'width="100%" style="max-width:{int(total_w)}px;height:auto;display:block;margin:0 auto;'
        f'font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Arial,sans-serif;">',
        "<defs>",
        '<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">',
        '<path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#334155"/>',
        "</marker>",
        '<filter id="shadow" x="-5%" y="-5%" width="110%" height="115%">',
        '<feDropShadow dx="0" dy="1" stdDeviation="1.5" flood-color="#0f172a" flood-opacity="0.08"/>',
        "</filter>",
        "</defs>",
    ]

    # Draw edges first so boxes sit cleanly above lines
    for u, v, lbl in edges:
        ux, uy, uw, uh = coords[u]
        vx, vy, vw, vh = coords[v]
        if direction in ("LR", "RL"):
            if ux <= vx:
                x1, y1 = ux + uw, uy + uh / 2.0
                x2, y2 = vx - 2, vy + vh / 2.0
            else:
                x1, y1 = ux, uy + uh / 2.0
                x2, y2 = vx + vw + 2, vy + vh / 2.0
            cx1 = x1 + (x2 - x1) * 0.5
            cx2 = x2 - (x2 - x1) * 0.5
            d = f"M {x1:.1f} {y1:.1f} C {cx1:.1f} {y1:.1f}, {cx2:.1f} {y2:.1f}, {x2:.1f} {y2:.1f}"
        else:
            if uy <= vy:
                x1, y1 = ux + uw / 2.0, uy + uh
                x2, y2 = vx + vw / 2.0, vy - 2
            else:
                x1, y1 = ux + uw / 2.0, uy
                x2, y2 = vx + vw / 2.0, vy + vh + 2
            cy1 = y1 + (y2 - y1) * 0.5
            cy2 = y2 - (y2 - y1) * 0.5
            d = f"M {x1:.1f} {y1:.1f} C {x1:.1f} {cy1:.1f}, {x2:.1f} {cy2:.1f}, {x2:.1f} {y2:.1f}"

        svg.append(f'<path d="{d}" fill="none" stroke="#475569" stroke-width="1.7" marker-end="url(#arrow)"/>')
        if lbl:
            mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0 - 5
            svg.append(
                f'<text x="{mx:.1f}" y="{my:.1f}" text-anchor="middle" font-size="10.5" '
                f'fill="#475569" font-weight="600">{html.escape(lbl)}</text>'
            )

    # Subtle color palette per layer for visual clarity while staying print-friendly
    layer_styles = [
        ("#eff6ff", "#2563eb", "#1e3a8a"),  # Blue
        ("#f0fdf4", "#16a34a", "#14532d"),  # Green
        ("#fff7ed", "#ea580c", "#7c2d12"),  # Amber/Orange
        ("#f8fafc", "#475569", "#0f172a"),  # Slate
        ("#eef2ff", "#4f46e5", "#312e81"),  # Indigo
    ]

    for nid, (bx, by, bw, bh) in coords.items():
        fill_c, stroke_c, text_c = layer_styles[layer[nid] % len(layer_styles)]
        lines_list: list[str] = box_info[nid]["lines"]  # type: ignore[assignment]
        svg.append(
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="7" ry="7" '
            f'fill="{fill_c}" stroke="{stroke_c}" stroke-width="1.6" filter="url(#shadow)"/>'
        )
        start_y = by + (bh - len(lines_list) * 15.5) / 2.0 + 12.0
        for idx, ln in enumerate(lines_list):
            ty = start_y + idx * 15.5
            weight = "600" if idx == 0 else "500"
            svg.append(
                f'<text x="{bx + bw / 2.0:.1f}" y="{ty:.1f}" text-anchor="middle" '
                f'font-size="11.5" font-weight="{weight}" fill="{text_c}">{html.escape(ln)}</text>'
            )

    svg.append("</svg>")
    return "\n".join(svg)


# ---------------------------------------------------------------------------
# Image Resolution Helpers
# ---------------------------------------------------------------------------

def _resolve_image_path(src: str, base_dir: Path | None) -> Path | None:
    if src.startswith("file:///"):
        p = Path(src[8:])
        return p if p.exists() else None
    p = Path(src)
    if p.is_absolute() and p.exists():
        return p
    if base_dir is not None:
        rel = (base_dir / src).resolve()
        if rel.exists():
            return rel
    return None


def _image_to_data_uri(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    if not mime:
        mime = "image/png"
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{data}"


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return w, h
    return 900, 320


def _find_browser() -> str | None:
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    return None


def _render_svg_to_png_bytes(svg_markup: str) -> bytes | None:
    """Use headless Edge/Chrome to rasterize an inline SVG into a crisp PNG for DOCX."""
    browser = _find_browser()
    if not browser:
        return None
    m = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg_markup)
    vw = int(m.group(1)) if m else 900
    vh = int(m.group(2)) if m else 320
    scale_w = max(800, min(1400, vw * 2))
    scale_h = max(240, int(scale_w * (vh / max(1, vw))) + 24)

    with tempfile.TemporaryDirectory(prefix="ra_svg_") as tmpdir:
        tmp = Path(tmpdir)
        html_file = tmp / "diagram.html"
        png_file = tmp / "diagram.png"
        html_file.write_text(
            f"<!DOCTYPE html><html><body style='margin:0;padding:12px;background:#fff;'>"
            f"{svg_markup.replace('max-width:', 'width:100%;max-width:')}"
            f"</body></html>",
            encoding="utf-8",
        )
        cmd = [
            browser,
            "--headless",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            f"--window-size={scale_w},{scale_h}",
            f"--screenshot={png_file}",
            html_file.resolve().as_uri(),
        ]
        subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if png_file.exists() and png_file.stat().st_size > 0:
            return png_file.read_bytes()
    return None


# ---------------------------------------------------------------------------
# Markdown -> HTML Parser
# ---------------------------------------------------------------------------

def _inline_md_to_html(text: str) -> str:
    code_spans: list[str] = []

    def _save_code(m: re.Match[str]) -> str:
        code_spans.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00CODE{len(code_spans) - 1}\x00"

    text = re.sub(r"`([^`]+)`", _save_code, text)
    escaped = html.escape(text)

    escaped = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+|file:///[^)\s]+)\)",
        r'<a href="\2" target="_blank" rel="noopener">\1</a>',
        escaped,
    )
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)

    for idx, span in enumerate(code_spans):
        escaped = escaped.replace(f"\x00CODE{idx}\x00", span)
    return escaped


def markdown_to_html_body(md: str, base_dir: Path | None = None) -> tuple[str, str]:
    """Convert Markdown text into (title, html_body)."""
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    title = "Research Report"
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Standalone Markdown image ![alt](src)
        img_m = re.fullmatch(r"!\[([^\]]*)\]\(([^)]+)\)", stripped)
        if img_m:
            alt, src = img_m.group(1), img_m.group(2).strip()
            resolved = _resolve_image_path(src, base_dir)
            img_src = _image_to_data_uri(resolved) if resolved else html.escape(src)
            caption = f"<figcaption>{html.escape(alt)}</figcaption>" if alt else ""
            out.append(f'<figure class="diagram-figure"><img src="{img_src}" alt="{html.escape(alt)}" />{caption}</figure>')
            i += 1
            continue

        # Fenced code block (render mermaid flowcharts directly to SVG)
        if stripped.startswith("```"):
            lang = stripped[3:].strip().lower()
            i += 1
            block_lines: list[str] = []
            while i < n and not lines[i].strip().startswith("```"):
                block_lines.append(lines[i])
                i += 1
            i += 1
            raw_code = "\n".join(block_lines)
            if lang == "mermaid":
                svg_markup = render_mermaid_svg(raw_code)
                if svg_markup:
                    out.append(f'<div class="mermaid-svg-wrap">{svg_markup}</div>')
                else:
                    out.append(
                        f'<div class="mermaid-block"><div class="mermaid-label">Diagram (Mermaid)</div>'
                        f'<pre class="mermaid">{html.escape(raw_code)}</pre></div>'
                    )
            else:
                out.append(f'<pre><code class="lang-{html.escape(lang)}">{html.escape(raw_code)}</code></pre>')
            continue

        if re.fullmatch(r"[-*_]{3,}", stripped):
            out.append("<hr />")
            i += 1
            continue

        hm = re.match(r"^(#{1,6})\s+(.*)$", line)
        if hm:
            lvl = len(hm.group(1))
            txt = hm.group(2).strip()
            if lvl == 1 and title == "Research Report":
                title = re.sub(r"^[^\w]+", "", txt).strip() or txt
            out.append(f"<h{lvl}>{_inline_md_to_html(txt)}</h{lvl}>")
            i += 1
            continue

        if stripped.startswith(">"):
            q_lines = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(re.sub(r"^>\s?", "", lines[i].strip()))
                i += 1
            inner = "<br />".join(_inline_md_to_html(ql) for ql in q_lines)
            out.append(f"<blockquote>{inner}</blockquote>")
            continue

        if "|" in stripped and i + 1 < n and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            def _split_row(row_str: str) -> list[str]:
                r = row_str.strip()
                if r.startswith("|"):
                    r = r[1:]
                if r.endswith("|"):
                    r = r[:-1]
                return [c.strip() for c in r.split("|")]

            headers = _split_row(lines[i])
            i += 2
            rows: list[list[str]] = []
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(_split_row(lines[i]))
                i += 1

            tbl = ["<table><thead><tr>"]
            for h in headers:
                tbl.append(f"<th>{_inline_md_to_html(h)}</th>")
            tbl.append("</tr></thead><tbody>")
            for row in rows:
                tbl.append("<tr>")
                for col_idx in range(len(headers)):
                    cell = row[col_idx] if col_idx < len(row) else ""
                    tbl.append(f"<td>{_inline_md_to_html(cell)}</td>")
                tbl.append("</tr>")
            tbl.append("</tbody></table>")
            out.append("".join(tbl))
            continue

        if re.match(r"^[-*+]\s+", stripped):
            items = []
            while i < n and re.match(r"^\s*[-*+]\s+", lines[i]):
                item_txt = re.sub(r"^\s*[-*+]\s+", "", lines[i])
                item_txt = re.sub(r"^\[x\]\s+", "✅ ", item_txt, flags=re.I)
                item_txt = re.sub(r"^\[\s\]\s+", "☐ ", item_txt)
                items.append(f"<li>{_inline_md_to_html(item_txt)}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue

        if re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                item_txt = re.sub(r"^\s*\d+\.\s+", "", lines[i])
                items.append(f"<li>{_inline_md_to_html(item_txt)}</li>")
                i += 1
            out.append("<ol>" + "".join(items) + "</ol>")
            continue

        para_lines = []
        while i < n and lines[i].strip() and not (
            lines[i].strip().startswith(("#", ">", "```", "!["))
            or re.match(r"^[-*+]\s+", lines[i].strip())
            or re.match(r"^\d+\.\s+", lines[i].strip())
            or re.fullmatch(r"[-*_]{3,}", lines[i].strip())
        ):
            para_lines.append(lines[i].strip())
            i += 1
        # Keep manual line breaks (trailing two spaces) in author/affiliation blocks
        joined = "<br />".join(_inline_md_to_html(pl) for pl in para_lines) if any(
            lines[k].endswith("  ") for k in range(max(0, i - len(para_lines)), i)
        ) else _inline_md_to_html(" ".join(para_lines))
        out.append(f"<p>{joined}</p>")

    return title, "\n".join(out)


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{title}</title>
<style>
  @page {{
    size: A4;
    margin: 18mm 17mm 18mm 17mm;
  }}
  :root {{
    --bg: #ffffff;
    --fg: #1e293b;
    --muted: #64748b;
    --accent: #2563eb;
    --border: #e2e8f0;
    --surface: #f8fafc;
    --quote-bg: #eff6ff;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    line-height: 1.62;
    color: var(--fg);
    background: var(--bg);
    max-width: 860px;
    margin: 0 auto;
    padding: 36px 28px;
    font-size: 14.5px;
  }}
  h1 {{
    font-size: 1.75rem;
    line-height: 1.25;
    margin: 0 0 12px 0;
    padding-bottom: 10px;
    border-bottom: 2px solid var(--accent);
    color: #0f172a;
  }}
  h2 {{
    font-size: 1.22rem;
    margin-top: 26px;
    margin-bottom: 10px;
    padding-bottom: 5px;
    border-bottom: 1px solid var(--border);
    color: #0f172a;
    page-break-after: avoid;
  }}
  h3 {{
    font-size: 1.05rem;
    margin-top: 18px;
    margin-bottom: 6px;
    color: #1e293b;
    page-break-after: avoid;
  }}
  p {{ margin: 0 0 11px 0; }}
  a {{ color: var(--accent); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  blockquote {{
    margin: 14px 0;
    padding: 10px 14px;
    background: var(--quote-bg);
    border-left: 4px solid var(--accent);
    border-radius: 0 6px 6px 0;
    color: #1e3a8a;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 14px 0 20px 0;
    font-size: 0.9rem;
    page-break-inside: avoid;
  }}
  th, td {{
    border: 1px solid var(--border);
    padding: 7px 10px;
    text-align: left;
    vertical-align: top;
  }}
  thead th {{
    background: var(--surface);
    font-weight: 600;
    color: #0f172a;
  }}
  tbody tr:nth-child(even) {{ background: #fbfdff; }}
  ul, ol {{ margin: 0 0 12px 0; padding-left: 22px; }}
  li {{ margin-bottom: 4px; }}
  code {{
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    background: var(--surface);
    padding: 2px 5px;
    border-radius: 4px;
    font-size: 0.88em;
  }}
  pre {{
    background: #0f172a;
    color: #e2e8f0;
    padding: 14px 16px;
    border-radius: 8px;
    overflow-x: auto;
    font-size: 0.86rem;
    line-height: 1.5;
  }}
  pre code {{ background: transparent; padding: 0; color: inherit; }}
  .mermaid-svg-wrap {{
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #ffffff;
    padding: 12px;
    margin: 14px 0 8px 0;
    page-break-inside: avoid;
  }}
  .diagram-figure {{
    margin: 16px 0;
    text-align: center;
    page-break-inside: avoid;
  }}
  .diagram-figure img {{
    max-width: 100%;
    height: auto;
    border: 1px solid var(--border);
    border-radius: 6px;
  }}
  .diagram-figure figcaption {{
    margin-top: 6px;
    font-size: 0.88rem;
    font-style: italic;
    color: var(--muted);
  }}
  .mermaid-block {{
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    padding: 12px;
    margin: 16px 0;
  }}
  .mermaid-label {{
    font-size: 0.75rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--muted);
    margin-bottom: 6px;
  }}
  hr {{ border: 0; border-top: 1px solid var(--border); margin: 20px 0; }}
  .footer {{
    margin-top: 32px;
    padding-top: 10px;
    border-top: 1px solid var(--border);
    font-size: 0.78rem;
    color: var(--muted);
    text-align: center;
  }}
  @media print {{
    body {{ padding: 0; max-width: none; font-size: 10.5pt; }}
    a {{ color: #1d4ed8; }}
  }}
</style>
</head>
<body>
{body}
<div class="footer">Generated by Research Agent</div>
</body>
</html>
"""


def export_html(md_text: str, out_path: Path, base_dir: Path | None = None) -> Path:
    title, body = markdown_to_html_body(md_text, base_dir=base_dir)
    full_html = HTML_TEMPLATE.format(title=html.escape(title), body=body)
    out_path.write_text(full_html, encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# PDF Export via Headless Edge / Chrome
# ---------------------------------------------------------------------------

def export_pdf(md_text: str, out_path: Path, base_dir: Path | None = None) -> Path:
    browser = _find_browser()
    if not browser:
        raise RuntimeError("No Chromium browser (msedge/chrome) found for PDF export.")

    with tempfile.TemporaryDirectory(prefix="ra_pdf_") as tmpdir:
        tmp_html = Path(tmpdir) / "report.html"
        export_html(md_text, tmp_html, base_dir=base_dir)
        file_uri = tmp_html.resolve().as_uri()
        cmd = [
            browser,
            "--headless",
            "--disable-gpu",
            "--no-sandbox",
            "--no-pdf-header-footer",
            f"--print-to-pdf={out_path.resolve()}",
            file_uri,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if not out_path.exists() or out_path.stat().st_size == 0:
            raise RuntimeError(f"PDF export failed (code {proc.returncode}): {proc.stderr or proc.stdout}")
    return out_path


# ---------------------------------------------------------------------------
# Pure-Python DOCX Export (Office Open XML with Embedded PNG Images)
# ---------------------------------------------------------------------------

def _clean_md_plain(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return text.strip()


def _docx_paragraph(text: str, style: str | None = None, bold: bool = False) -> str:
    p_pr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    r_pr = "<w:rPr><w:b/></w:rPr>" if bold else ""
    return f'<w:p>{p_pr}<w:r>{r_pr}<w:t xml:space="preserve">{xml_escape(text)}</w:t></w:r></w:p>'


def _docx_image_paragraph(rel_id: str, doc_pr_id: int, width_px: int, height_px: int, alt: str = "Diagram") -> str:
    # Fit image nicely inside 6.2 inch page width (~5,669,280 EMUs)
    max_cx = 5669280
    emu_per_px = 9525
    cx = min(max_cx, max(1, width_px) * emu_per_px)
    cy = int(cx * (max(1, height_px) / max(1, width_px)))
    name_esc = xml_escape(alt or f"image{doc_pr_id}")
    return (
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:drawing>'
        '<wp:inline distT="0" distB="0" distL="0" distR="0" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
        f'<wp:extent cx="{cx}" cy="{cy}"/>'
        f'<wp:docPr id="{doc_pr_id}" name="{name_esc}"/>'
        '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:nvPicPr><pic:cNvPr id="{doc_pr_id}" name="{name_esc}"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rel_id}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/>'
        '<a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'
    )


def _docx_table(headers: list[str], rows: list[list[str]]) -> str:
    parts = [
        '<w:tbl><w:tblPr><w:tblBorders>'
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:left w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:right w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '</w:tblBorders></w:tblPr>'
    ]
    all_rows = [(headers, True)] + [(r, False) for r in rows]
    for r, is_hdr in all_rows:
        parts.append("<w:tr>")
        for idx in range(len(headers)):
            val = _clean_md_plain(r[idx]) if idx < len(r) else ""
            shade = '<w:shd w:val="clear" w:color="auto" w:fill="F1F5F9"/>' if is_hdr else ""
            parts.append(
                f'<w:tc><w:tcPr>{shade}</w:tcPr>'
                f'{_docx_paragraph(val, bold=is_hdr)}</w:tc>'
            )
        parts.append("</w:tr>")
    parts.append("</w:tbl>")
    return "".join(parts)


def export_docx(md_text: str, out_path: Path, base_dir: Path | None = None) -> Path:
    lines = md_text.replace("\r\n", "\n").split("\n")
    body_xml: list[str] = []
    media_files: list[tuple[str, str, bytes]] = []  # (rel_id, filename, bytes)
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue

        img_m = re.fullmatch(r"!\[([^\]]*)\]\(([^)]+)\)", stripped)
        if img_m:
            alt, src = img_m.group(1), img_m.group(2).strip()
            resolved = _resolve_image_path(src, base_dir)
            if resolved and resolved.suffix.lower() == ".png":
                img_bytes = resolved.read_bytes()
                w, h = _png_dimensions(img_bytes)
                img_idx = len(media_files) + 1
                rel_id = f"rIdImg{img_idx}"
                media_files.append((rel_id, f"image{img_idx}.png", img_bytes))
                body_xml.append(_docx_image_paragraph(rel_id, img_idx, w, h, alt))
                if alt:
                    body_xml.append(_docx_paragraph(alt))
            elif alt:
                body_xml.append(_docx_paragraph(f"[Figure: {alt}]"))
            i += 1
            continue

        if stripped.startswith("```"):
            lang = stripped[3:].strip().lower()
            i += 1
            block = []
            while i < n and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            i += 1
            raw_code = "\n".join(block)
            if lang == "mermaid":
                svg_markup = render_mermaid_svg(raw_code)
                png_bytes = _render_svg_to_png_bytes(svg_markup) if svg_markup else None
                if png_bytes:
                    w, h = _png_dimensions(png_bytes)
                    img_idx = len(media_files) + 1
                    rel_id = f"rIdImg{img_idx}"
                    media_files.append((rel_id, f"image{img_idx}.png", png_bytes))
                    body_xml.append(_docx_image_paragraph(rel_id, img_idx, w, h, f"Diagram {img_idx}"))
                    continue
            for bl in block:
                body_xml.append(_docx_paragraph(bl))
            continue

        hm = re.match(r"^(#{1,3})\s+(.*)$", line)
        if hm:
            lvl = len(hm.group(1))
            style = f"Heading{lvl}"
            body_xml.append(_docx_paragraph(_clean_md_plain(hm.group(2)), style=style))
            i += 1
            continue

        if "|" in stripped and i + 1 < n and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            def _split(s: str) -> list[str]:
                s = s.strip().strip("|")
                return [c.strip() for c in s.split("|")]
            headers = _split(lines[i])
            i += 2
            rows = []
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(_split(lines[i]))
                i += 1
            body_xml.append(_docx_table(headers, rows))
            continue

        if stripped.startswith(">"):
            body_xml.append(_docx_paragraph(_clean_md_plain(stripped.lstrip("> "))))
            i += 1
            continue

        if re.match(r"^[-*+]\s+", stripped):
            item = re.sub(r"^[-*+]\s+", "• ", stripped)
            body_xml.append(_docx_paragraph(_clean_md_plain(item)))
            i += 1
            continue

        body_xml.append(_docx_paragraph(_clean_md_plain(stripped)))
        i += 1

    png_ct = '<Default Extension="png" ContentType="image/png"/>' if media_files else ""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f"{png_ct}"
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    img_rels = "".join(
        f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{fname}"/>'
        for rid, fname, _ in media_files
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        f"{img_rels}"
        '</Relationships>'
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
        '<w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:sz w:val="22"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:spacing w:before="240" w:after="120"/></w:pPr><w:rPr><w:b/><w:color w:val="1D4ED8"/><w:sz w:val="34"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:spacing w:before="200" w:after="80"/></w:pPr><w:rPr><w:b/><w:color w:val="0F172A"/><w:sz w:val="26"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:spacing w:before="160" w:after="60"/></w:pPr><w:rPr><w:b/><w:sz w:val="24"/></w:rPr></w:style>'
        '</w:styles>'
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(body_xml)}<w:sectPr/></w:body></w:document>'
    )

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/_rels/document.xml.rels", doc_rels)
        zf.writestr("word/styles.xml", styles_xml)
        zf.writestr("word/document.xml", document_xml)
        for _, fname, data in media_files:
            zf.writestr(f"word/media/{fname}", data)
    return out_path


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def _resolve_input(input_path: str | None, session_id: str | None) -> tuple[str, Path]:
    if input_path:
        p = Path(input_path).expanduser().resolve()
        return p.read_text(encoding="utf-8"), p
    if session_id:
        reports_dir = Path.home() / ".gemini" / "antigravity" / "plugin_data" / "research-agent" / "reports"
        exact = reports_dir / f"{session_id}.md"
        if exact.exists():
            return exact.read_text(encoding="utf-8"), exact
        matches = sorted(reports_dir.glob(f"*{session_id}*.md"))
        if matches:
            return matches[-1].read_text(encoding="utf-8"), matches[-1]
        raise FileNotFoundError(f"No saved report found for session '{session_id}' in {reports_dir}")
    raise ValueError("Provide either --input <markdown-file> or --session <session-id>.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Export Research Agent Markdown reports to HTML, PDF, or DOCX.")
    parser.add_argument("--input", "-i", help="Path to Markdown report file")
    parser.add_argument("--session", "-s", help="Saved session_id (reads from plugin_data/research-agent/reports/)")
    parser.add_argument("--format", "-f", choices=["html", "pdf", "docx", "all"], default="html")
    parser.add_argument("--output", "-o", help="Output file path (or base path when --format all)")
    args = parser.parse_args()

    md_text, src_path = _resolve_input(args.input, args.session)
    base_dir = src_path.parent
    formats = ["html", "pdf", "docx"] if args.format == "all" else [args.format]

    for fmt in formats:
        if args.output and args.format != "all":
            out = Path(args.output).expanduser().resolve()
        elif args.output and args.format == "all":
            out = Path(args.output).expanduser().resolve().with_suffix(f".{fmt}")
        else:
            out = src_path.with_suffix(f".{fmt}")
        out.parent.mkdir(parents=True, exist_ok=True)

        if fmt == "html":
            export_html(md_text, out, base_dir=base_dir)
        elif fmt == "pdf":
            export_pdf(md_text, out, base_dir=base_dir)
        elif fmt == "docx":
            export_docx(md_text, out, base_dir=base_dir)
        print(f"Exported {fmt.upper()}: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
