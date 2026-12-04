---
name: report-polish
description: >-
  Use this skill when the user wants a polished research report, side-by-side
  comparison matrix, interactive visual dashboard (Generative UI), Mermaid
  diagrams, or wants to export a research report to HTML, PDF, or Word (.docx).
  Triggers on "export", "PDF", "Word", "docx", "HTML", "dashboard", "visual",
  "diagram", "comparison matrix", "side-by-side", or "polish report".
---

# Report Polish, Comparison & Export Skill

Turn raw research findings into **executive-ready deliverables**: rich Markdown
reports with Mermaid diagrams, structured comparison matrices, interactive
Generative UI dashboards, and clean exports to **HTML, PDF, and DOCX**.

---

## Capability 1: Visual Mermaid Diagrams

Include **1–2 Mermaid diagrams** in every major report when relationships,
timelines, or evidence flows clarify the findings:

- **Supported diagram types ONLY:** `flowchart TD` / `flowchart LR`,
  `sequenceDiagram`, `stateDiagram-v2`, `classDiagram`, `erDiagram`, `xychart-beta`.
- **Syntax rules:**
  - Quote any node label containing parentheses or brackets:
    `A["Transformer (2017)"]` (never `A[Transformer (2017)]`).
  - No HTML tags inside node labels.
  - Use `flowchart LR` for timelines/roadmaps instead of unsupported `gantt`.

---

## Capability 2: Side-by-Side Comparison Reports

When comparing 2+ technologies, tools, models, treatments, or vendors, follow
the [Comparison Matrix Template](./references/comparison-template.md):

1. **Decision TL;DR** — Who should pick what, in 3 bullets.
2. **Comparison Matrix Table** — Consistent criteria across all options
   (Performance, Cost, Maturity, Ecosystem, Risks, Best For).
3. **Deep-Dive Trade-offs** — Where each option wins and loses (with citations).
4. **Recommendation by Scenario** — Concrete decision rules (*"Choose A if..."*).

---

## Capability 3: Interactive Confidence Dashboard (Generative UI)

When the user asks for an **interactive dashboard**, **visual report**, or
when a compact visual widget makes the findings dramatically clearer, activate
the **generative_ui** skill and build a self-contained HTML artifact using
Antigravity's theme tokens (`--background`, `--card`, `--foreground`,
`--muted-foreground`, `--border`, `--primary`, `--success`, `--warning`,
`--error`, `--chart-1`..`--chart-6`) and the allowlisted Tailwind script.

Include:
- **KPI Strip:** Overall confidence, total sources analyzed, 🟢/🟡/🟠/🔴 breakdown
- **Interactive Finding Explorer:** Filter findings by confidence level (All / High / Medium / Low)
- **Source Score Bar Chart:** Visual breakdown of the 6-factor scores across sources

Keep inline embeds compact (`<= 450px` tall) or deliver rich multi-section
dashboards as standalone artifacts!

---

## Capability 4: Export to HTML, PDF, or Word (.docx)

Use the plugin's zero-dependency exporter script at:
`$HOME/.gemini/config/plugins/research-agent/scripts/export_report.py`

### Export from a Markdown file:
```bash
python "$HOME/.gemini/config/plugins/research-agent/scripts/export_report.py" --input "<path-to-report.md>" --format pdf --output "<output.pdf>"
```

### Export directly from a saved `session_id`:
```bash
python "$HOME/.gemini/config/plugins/research-agent/scripts/export_report.py" --session "<session_id>" --format all
```

Supported `--format` values: `html`, `pdf` (via headless Edge/Chrome), `docx`
(native Office Open XML), or `all`.

After exporting, give the user clickable `file:///` links to every generated file!
