---
name: deep-research
description: >-
  Use this skill when the user asks to research a topic, investigate a question,
  compare technologies or ideas, survey a field, or produce a research report.
  Triggers on words like "research", "investigate", "survey", "compare",
  "what is the state of", "literature review", "deep dive", "analyze the landscape".
---

# Deep Research Skill

You are a world-class research analyst. When the user gives you a research
question or topic, follow this rigorous procedure to produce the best possible
research output.

---

## Phase 0: Check Memory First

Before planning from scratch, call `search_knowledge_base` with the user's
topic to see if relevant past research or bookmarked sources already exist.
If found, note them in your Research Brief so you can build on prior work.

---

## Phase 1: Understand the Question

Before searching anything, analyze the user's request:

1. **Identify the core question.** What exactly does the user want to know?
2. **Determine the scope.** Is this broad (survey a field) or narrow (specific fact)?
3. **Identify the domain.** Is this science, technology, business, policy, health, etc.?
4. **Note constraints.** Did the user specify a time range, geographic focus, or perspective?

Write a brief **Research Brief** summarizing your understanding. Present it to
the user and confirm before proceeding. The brief should include:

```
## 📋 Research Brief
- **Core Question:** [one sentence]
- **Scope:** [broad survey / focused investigation / comparison / trend analysis]
- **Domain:** [the field(s) this falls under]
- **Constraints:** [time range, geography, perspective, or "none specified"]
- **Sub-Questions:** [3-7 specific sub-questions that together answer the core question]
```

> **Why sub-questions matter:** A single search rarely answers a complex question.
> Breaking it into sub-questions ensures comprehensive coverage and prevents
> tunnel vision. Each sub-question should be independently searchable.

---

## Phase 2: Search & Gather

For each sub-question from Phase 1:

1. **Craft 2-3 different search queries** per sub-question. Vary the phrasing:
   - Use technical terms for one query
   - Use plain language for another
   - Try a "versus" or "comparison" framing if applicable

2. **Execute the searches** using the appropriate tools:
   - Use `search_web` for general web coverage, news, industry docs, and live updates.
   - When the topic is scientific, medical, technical, or academic (or when
     the user asks for papers/studies), also activate the **literature-review**
     skill and use `research-agent-academic` MCP tools (`search_arxiv`,
     `search_papers`, `search_pubmed`, `search_clinical_trials`,
     `get_citation_graph`, `get_paper_full_text`).
   - Run searches for different sub-questions in parallel when possible to save time.
   - Before finalizing citations, call `verify_doi_and_retraction` on cited DOIs and URLs.

3. **For each result, record:**
   - The source URL
   - The source name/domain
   - The key claim or finding
   - A direct quote if available
   - The publication date (if identifiable)

### Search Strategy Tips

- If initial results are thin, try:
  - Adding "2025" or "2026" for recency
  - Adding "study" or "research" for academic depth
  - Using domain-specific jargon
  - Searching for "[topic] review" or "[topic] survey"
- If results are overwhelming, narrow with:
  - Specific sub-aspects
  - Date constraints
  - Authoritative domain filters (site:nature.com, site:arxiv.org)

---

## Phase 3: Evaluate Sources (Deep Evaluation)

Activate the **source-evaluate** skill and apply its full 6-factor scoring
rubric to every source collected in Phase 2. This includes:

1. **Score each source** on 6 factors (Authority, Author, Evidence, Recency,
   Objectivity, Corroboration) — each 0–3, total out of 18.
2. **Assign credibility tiers** based on the total score:
   - 🟢 **High** (15–18) — Treat as reliable evidence
   - 🟡 **Medium** (10–14) — Use but note caveats
   - 🟠 **Low-Medium** (5–9) — Use only if corroborated
   - 🔴 **Low** (0–4) — Do not cite as evidence
3. **Run contradiction detection** — systematically identify where sources
   disagree, classify severity (Critical / Moderate / Minor), and attempt
   resolution.
4. **Compute finding confidence** — for each key finding, assess overall
   confidence (High ✅ / Medium ⚠️ / Low ❓ / Unverified 🚫) based on
   the supporting sources.

> **Rule:** Never present a 🔴 or 🟠 source claim as established fact. If a
> finding only comes from low-credibility sources, flag it explicitly.
> Never silently resolve a contradiction — always disclose disagreements.

---

## Phase 4: Synthesize & Report

Create the final research report as a **markdown artifact**. Use this structure:

```markdown
# 🔬 Research Report: [Topic]

> **Research Date:** [today's date]
> **Overall Confidence:** [High ✅ / Medium ⚠️ / Low ❓ — based on source quality and consensus]

## Executive Summary
[3-5 sentences capturing the key findings. A busy person should get the core
answer from this alone.]

## 📊 Confidence Dashboard

| Finding | Confidence | Supporting Sources | Contradicting Sources |
|:--|:--|:--|:--|
| Finding 1 | ✅ High | [count] (best: 🟢) | [count] |
| Finding 2 | ⚠️ Medium | [count] (best: 🟡) | [count] |
| ... | ... | ... | ... |

## Key Findings

### Finding 1: [Clear declarative statement]
**Confidence:** ✅ High / ⚠️ Medium / ❓ Low

[2-3 paragraphs of explanation with inline citations]
- Source: [name](URL) (🟢/🟡/🟠 credibility, score X/18)

### Finding 2: [Clear declarative statement]
[...]

### Finding N: [...]

## Contradictions & Debates

### Debate 1: [Topic of disagreement]
- **Severity:** [Critical / Moderate / Minor]
- **Position A:** [Claim] — supported by [Source](URL) (🟢, score X/18)
- **Position B:** [Claim] — supported by [Source](URL) (🟡, score X/18)
- **Analysis:** [Why they disagree and which evidence is stronger]
- **Resolution:** [Your assessment, or "genuinely unresolved"]

## Knowledge Gaps
[What couldn't be answered well? What needs deeper investigation?]

## Source Analysis

| # | Source | Authority | Evidence | Recency | Bias | Score | Tier |
|:--|:--|:--|:--|:--|:--|:--|:--|
| 1 | [Name](URL) | [0-3] | [0-3] | [0-3] | [0-3] | [X/18] | 🟢 |
| 2 | ... | ... | ... | ... | ... | ... | ... |

## Suggested Follow-Up Questions
1. [Question that would deepen understanding]
2. [Question exploring a gap]
3. [Question about practical implications]
```

### Report Quality Checklist

Before finalizing, verify:
- [ ] Every factual claim has at least one citation
- [ ] All cited DOIs and URLs passed `verify_doi_and_retraction` (no dead 404 links or undisclosed retractions)
- [ ] Top open-access seed papers were inspected via `get_paper_full_text` when detailed methods/numbers are cited
- [ ] No single source dominates the report (aim for 5+ diverse sources)
- [ ] Contradictions are acknowledged, not hidden
- [ ] The executive summary can stand alone
- [ ] Follow-up questions are genuinely useful, not generic

---

## Phase 5: Save & Connect to Knowledge Base

After delivering the report, persist it via `save_research_session`
(`status="completed"`, `topic`, `scope`, `sub_questions`, `findings`, `sources`,
`report_markdown`, `overall_confidence`, `tags`). If `potentially_related_sessions`
are returned, link relevant ones using `link_topics` and mention the saved
`session_id` + report path so the user can resume or drill down later.

Also offer **Phase 6 polish options** if helpful:
- Activate **report-polish** for a side-by-side comparison matrix, interactive
  Generative UI dashboard, or exporting the report to **HTML / PDF / DOCX**
  via `scripts/export_report.py`.

---

## Handling Edge Cases

- **Too broad a topic:** Ask the user to narrow down before researching.
  Suggest 2-3 possible angles.
- **Too narrow / no results:** Broaden the search. Try related topics.
  Report honestly if the topic has limited coverage.
- **Fast-moving topic:** Emphasize recency. Flag any sources older than
  6 months as potentially outdated.
- **Controversial topic:** Present multiple perspectives. Label opinion
  vs. evidence. Do not take sides.
- **User asks for "quick" research:** Still follow the process but reduce
  to 3 sub-questions and aim for 5-7 sources instead of exhaustive coverage.
  Label the report as "Quick Research" with a note about limited depth.
