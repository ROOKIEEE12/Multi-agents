---
name: swarm-research
description: >-
  Use this skill when the user asks for deep, thorough, or comprehensive
  research that benefits from parallel multi-agent investigation. Triggers
  on words like "deep research", "thorough investigation", "comprehensive
  report", "full analysis", or when the user explicitly asks for multi-agent
  or parallel research. Also activate when the topic is complex enough to
  warrant 4+ sub-questions. For quick or simple research questions, use the
  standard deep-research skill instead.
---

# Swarm Research Skill (Multi-Agent)

This skill orchestrates a **team of parallel research agents** using the
`run_workflow` tool. Instead of one agent doing everything sequentially,
it fans out multiple searchers simultaneously and then aggregates their
findings.

## When to Use This vs. Standard Research

| Scenario | Use Standard Research | Use Swarm Research |
|:--|:--|:--|
| Simple factual question | ✅ | ❌ |
| "Quick" or "brief" research | ✅ | ❌ |
| Complex multi-faceted topic | ❌ | ✅ |
| User says "deep" or "thorough" | ❌ | ✅ |
| Comparison of 3+ things | ❌ | ✅ |
| Survey of a whole field | ❌ | ✅ |
| User wants the fastest result | ✅ | ❌ |

## How to Use

### Step 1: Plan with the User

Before launching the swarm, present the Research Brief (same as standard
research) and confirm the scope:

```
## 📋 Research Brief
- **Core Question:** [one sentence]
- **Scope:** [quick / standard / deep]
- **Domain:** [the field(s)]
- **Constraints:** [any user constraints]
- **Estimated Sub-Questions:** [quick: 2-3 / standard: 4-6 / deep: 6-8]
- **Mode:** 🔬 Multi-Agent Swarm (parallel search)
```

### Step 2: Launch the Workflow

After user confirmation, run the research workflow:

```python
run_workflow(
    ScriptPath="<path-to-plugin>/scripts/research_workflow.py",
    Description="Deep research: <topic>",
    Args={
        "topic": "<the research question>",
        "scope": "standard",          # "quick" | "standard" | "deep"
        "mode": "auto",               # "auto" | "web" | "academic" | "hybrid"
        "citation_style": "apa",      # "apa" | "ieee" | "mla" | "bibtex"
        "constraints": "<any user constraints or 'none specified'>"
    }
)
```

The script path is:
`$HOME/.gemini/config/plugins/research-agent/scripts/research_workflow.py`
(Expand `$HOME` or `~` to the active user home directory when calling `run_workflow`.)

### Step 3: Deliver & Persist the Report

The workflow's output contains the complete research report as markdown.
Create it as an **artifact** for the user, and save the completed session to
the persistent knowledge base via `save_research_session` (`status="completed"`,
`report_markdown`, `tags`, etc.). If related past sessions are returned, link
them with `link_topics`. After delivery:

1. Highlight key findings briefly (don't repeat the whole report)
2. Flag any low-confidence findings or unresolved contradictions
3. Share the saved `session_id` so the user can drill down later (*"tell me more about Finding 2"*)
4. Suggest the follow-up questions from the report

## Architecture

The workflow runs 4 phases with specialized agents:

```
Phase 1: PLAN      →  1 Planner agent breaks topic into sub-questions
Phase 2: SEARCH    →  N Searcher agents run IN PARALLEL (one per sub-question)
Phase 3: EVALUATE  →  1 Evaluator agent scores sources & detects contradictions
Phase 4: SYNTHESIZE → 1 Report Writer agent produces the final report
```

```mermaid
flowchart LR
    A["🧠 Planner"] --> B1["🔍 Searcher 1"]
    A --> B2["🔍 Searcher 2"]
    A --> B3["🔍 Searcher 3"]
    A --> B4["🔍 Searcher N"]
    B1 & B2 & B3 & B4 --> C["📊 Evaluator"]
    C --> D["📝 Report Writer"]
```

### Why Parallel?

- **Speed:** N sub-questions searched simultaneously instead of sequentially
- **Depth:** Each searcher can focus deeply on its sub-question
- **Independence:** One slow or failed search doesn't block the others
- **Diversity:** Different searchers naturally find different sources

## Scope Settings

| Scope | Sub-Questions | Searches per Q | Best For |
|:--|:--|:--|:--|
| `quick` | 2-3 | 2 | Time-sensitive, narrow topics |
| `standard` | 4-6 | 3 | Most research questions |
| `deep` | 6-8 | 4 | Comprehensive surveys, important decisions |
