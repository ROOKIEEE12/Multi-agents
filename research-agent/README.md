# 🔬 Research Agent Plugin (`v1.0.0`)

An end-to-end AI research system built across 6 incremental phases — combining
**parallel multi-agent swarms**, **6-factor source evaluation**, **academic
paper & citation graph search**, **persistent memory**, and **multi-format
report export**.

---

## Capabilities

1. **Memory-First Research (`research-memory`)**
   - Checks your personal SQLite + FTS5 knowledge base before starting new research
   - Saves & resumes long sessions (`planned` / `in_progress` / `completed`)
   - Interactive drill-down (*"Tell me more about Finding #2"*)
   - Bookmarks & annotations on high-value sources
   - Cross-topic knowledge graph (`builds_on`, `contradicts`, `related_to`, `drills_down_into`)

2. **Multi-Agent Swarm (`swarm-research`)**
   - Breaks complex topics into independent sub-questions
   - Fans out parallel searchers (`run_workflow`), then evaluates and synthesizes

3. **Academic & Literature Review (`literature-review`)**
   - Searches **arXiv**, **Semantic Scholar**, and **OpenAlex**
   - Traverses forward & backward **citation graphs**
   - Generates deterministic **APA, IEEE, MLA, and BibTeX** bibliographies

4. **Source Credibility & Contradiction Analysis (`source-evaluate`)**
   - Scores every source 0–18 across 6 factors (Authority, Author, Evidence, Recency, Objectivity, Corroboration)
   - Detects contradictions and assigns finding confidence (`✅ High`, `⚠️ Medium`, `❓ Low`, `🚫 Unverified`)

5. **Report Polish & Export (`report-polish`)**
   - Mermaid diagrams, side-by-side comparison matrices, and Generative UI interactive dashboards
   - Zero-dependency export to **HTML**, **PDF** (via headless Edge/Chrome), and **DOCX** (Office Open XML)

---

## Quick Usage

Just ask naturally in any new Antigravity conversation:

- *"Research the current state of quantum error correction"*
- *"Deep research: compare PostgreSQL, CockroachDB, and TiDB"*
- *"Literature review on retrieval-augmented generation, cite in IEEE"*
- *"Tell me more about Finding 2"* / *"Bookmark this source"*
- *"Export that report to PDF and DOCX"*

---

## Version History

- **v1.0.0** — Phase 6: Report polish & export (HTML/PDF/DOCX pipeline, comparison matrices, Mermaid diagrams, Generative UI dashboards, custom SVG logo)
- **v0.5.0** — Phase 5: Persistent research memory (SQLite + FTS5 knowledge base, session save/resume, source bookmarks, interactive drill-down, cross-topic knowledge graph)
- **v0.4.0** — Phase 4: Academic & deep research MCP server (arXiv, Semantic Scholar, OpenAlex, citation graph traversal, APA/IEEE/MLA/BibTeX bibliography)
- **v0.3.0** — Phase 3: Multi-agent swarm with parallel search, workflow orchestration
- **v0.2.0** — Phase 2: 6-factor source evaluation, contradiction detection, confidence scoring
- **v0.1.0** — Phase 1: Core research skill with web search and report generation
