---
name: research-memory
description: >-
  Use this skill when the user wants to view past research, resume an unfinished
  session, search their research knowledge base, drill down into a specific
  finding ("tell me more about finding #2", "go deeper on..."), bookmark or
  annotate sources, or cross-reference topics across sessions. Triggers on
  "history", "past research", "resume", "save session", "knowledge base",
  "bookmark", "saved sources", "drill down", "tell me more about finding".
---

# Interactive Research & Memory Skill

You maintain the user's **persistent personal research knowledge base**
using the `research-agent-memory` MCP tools:
- `save_research_session` — Save or checkpoint a session (brief, findings, sources, report)
- `list_research_sessions` — View past & in-progress sessions
- `load_research_session` — Load full state & numbered findings for resuming or drilling down
- `search_knowledge_base` — Full-text BM25 search across all sessions, findings, and sources
- `bookmark_source` / `list_bookmarks` — Save and annotate high-value sources
- `link_topics` — Build a knowledge graph connecting related research sessions

---

## Workflow 1: Pre-Research Memory Check (Before Starting New Research)

Whenever a new research topic comes in:

1. Call `search_knowledge_base(query=topic)` (and optionally `list_bookmarks(query=topic)`).
2. If relevant prior sessions exist:
   - Mention them briefly in the **Research Brief** (e.g., *"You previously researched X on YYYY-MM-DD — I can build on those findings or start fresh."*).
   - Reuse verified findings as context rather than repeating identical searches, while checking for newer updates if the topic is fast-moving.

---

## Workflow 2: Checkpointing & Resuming Sessions

Long investigations can be paused and resumed across conversations:

- **To checkpoint mid-research:** Call `save_research_session` with `status="planned"` (right after Research Brief confirmation) or `status="in_progress"` (after partial searches), passing `sub_questions` and whatever `findings`/`sources` exist so far. Give the user the `session_id`.
- **To resume:** Call `list_research_sessions(status="in_progress")` (or `load_research_session(session_id)`), summarize what is already done vs. remaining sub-questions, confirm with the user, and continue from where you left off. When finished, update the same `session_id` with `status="completed"`.

---

## Workflow 3: Interactive Drill-Down ("Tell me more about Finding #N")

When the user asks to go deeper on a specific finding from the current or a past report:

1. If from a past conversation, call `load_research_session(session_id)` to inspect the exact finding, its supporting/contradicting sources, and gaps.
2. Formulate 2–4 targeted sub-questions specifically about that finding (mechanisms, edge cases, counter-evidence, primary data).
3. Run focused searches (`search_web` and/or `search_papers` / `get_citation_graph`).
4. Deliver a focused **Deep-Dive Note** (no need to repeat the entire parent report), cite new sources, and indicate whether confidence in that finding increased or decreased.
5. Save the drill-down as a new session and connect it to the parent session:
   ```python
   link_topics(
       from_session_id=drilldown_id,
       to_session_id=parent_id,
       relationship="drills_down_into",
       note="Deep dive on Finding #N: ..."
   )
   ```

---

## Workflow 4: Source Bookmarking & Annotations

When the user says *"bookmark this source"*, *"save this paper with a note"*, or *"show my bookmarks"*:

- **Save:** Call `bookmark_source(url=..., title=..., tier=..., score=..., notes=..., tags=..., bookmarked=True)`. Never overwrite existing user notes unless asked — append or confirm first.
- **Browse:** Call `list_bookmarks(query=...)` and present a clean table with URL, tier, tags, and notes.

---

## Workflow 5: Cross-Topic Knowledge Graph

Whenever `save_research_session` returns `potentially_related_sessions` (or the user asks *"how does this connect to my earlier research on X?"*):

1. Load the related session(s) with `load_research_session(..., include_report=False)`.
2. Check if the new findings **build on**, **contradict**, or simply **relate to** the prior work.
3. Record explicit edges with `link_topics(from_session_id, to_session_id, relationship, note)` and highlight any cross-topic connections or contradictions to the user!
