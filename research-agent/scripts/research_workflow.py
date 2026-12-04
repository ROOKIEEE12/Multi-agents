# Research Swarm Workflow
#
# This workflow orchestrates a team of parallel research agents:
#
#   Phase 1 (Plan):       A planner agent breaks the topic into sub-questions
#   Phase 2 (Search):     One searcher agent per sub-question runs in PARALLEL
#   Phase 3 (Evaluate):   An evaluator agent scores all sources and detects contradictions
#   Phase 4 (Synthesize): A synthesizer agent merges everything into the final report
#
# Args:
#   topic (str):          The user's research question or topic
#   scope (str):          "standard" | "quick" | "deep"
#   mode (str):           "auto" | "web" | "academic" | "hybrid" (default "auto")
#   citation_style (str): "apa" | "ieee" | "mla" | "bibtex" (default "apa")
#   constraints (str):    Any user-specified constraints (optional)

import json
from pathlib import Path
import sys

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from verify_research import verify_search_payload  # noqa: E402

topic = args.get("topic", "")
scope = args.get("scope", "standard")
mode = args.get("mode", "auto")
citation_style = args.get("citation_style", "apa")
constraints = args.get("constraints", "none specified")
domain_speed = args.get("domain_speed", "moderate")  # "fast" | "moderate" | "slow"

if not topic:
    raise ValueError("Missing required arg: 'topic'")

if scope not in {"quick", "standard", "deep"}:
    scope = "standard"
if mode not in {"auto", "web", "academic", "hybrid"}:
    mode = "auto"

# Determine how many sub-questions based on scope
sub_q_range = {
    "quick": "2-3",
    "standard": "4-6",
    "deep": "6-8",
}[scope]

searches_per_q = {
    "quick": 2,
    "standard": 3,
    "deep": 4,
}[scope]

# ═══════════════════════════════════════════════════════════════════════
# PHASE 1: PLAN — Break the topic into sub-questions
# ═══════════════════════════════════════════════════════════════════════

phase("Plan")
log(f"Planning research on: {topic}")
log(f"Scope: {scope} ({sub_q_range} sub-questions, {searches_per_q} searches each) | Mode: {mode} | Style: {citation_style}")

plan = await agent(
    f"""You are a research planning expert. Break the following research topic
into {sub_q_range} focused, independently-searchable sub-questions.

**Research Topic:** {topic}
**Scope:** {scope}
**Research Mode:** {mode} ("auto" = use academic tools when topic is scientific/technical/medical; "academic" = papers & citation graphs; "hybrid" = both web & papers; "web" = web only)
**Constraints:** {constraints}

For each sub-question:
1. Make it specific enough to search for directly
2. Make it independent — answering one shouldn't require answering another first
3. Together, the sub-questions should comprehensively cover the topic
4. Include at least one sub-question about recent developments/trends
5. Include at least one sub-question about challenges/limitations/debates
6. Decide "channel": "web", "academic", or "both" depending on whether peer-reviewed
   studies / arXiv preprints or live web reporting best answer that sub-question.

Return a JSON array of objects, each with:
- "question": the sub-question text
- "search_queries": an array of {searches_per_q} different search query strings
  (vary phrasing: technical, plain language, comparison)
- "channel": "web" | "academic" | "both"
- "priority": "high" | "medium" (high = core to answering the topic)
""",
    schema={
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "search_queries": {
                    "type": "array",
                    "items": {"type": "string"}
                },
                "channel": {
                    "type": "string",
                    "enum": ["web", "academic", "both"]
                },
                "priority": {
                    "type": "string",
                    "enum": ["high", "medium"]
                }
            },
            "required": ["question", "search_queries", "channel", "priority"]
        }
    },
    role="Research Planner",
    model="flash",
)

log(f"Planner produced {len(plan)} sub-questions:")
for i, sq in enumerate(plan):
    log(f"  {i+1}. [{sq['priority'].upper()} | {sq['channel']}] {sq['question']}")
    log(f"     Queries: {sq['search_queries']}")

# ═══════════════════════════════════════════════════════════════════════
# PHASE 2: SEARCH — Fan out one searcher per sub-question (PARALLEL)
# ═══════════════════════════════════════════════════════════════════════

phase("Search")
log(f"Launching {len(plan)} parallel searcher agents...")

search_results = await parallel(plan, lambda sq: agent(
    f"""You are a research searcher. Your job is to find the best available
information for ONE specific sub-question.

**Sub-Question:** {sq['question']}
**Suggested Search Queries:** {json.dumps(sq['search_queries'])}
**Preferred Channel:** {sq.get('channel', 'both')} (overall workflow mode: {mode})
**Priority:** {sq['priority']}

Instructions:
1. Choose your search tools based on Preferred Channel & workflow mode:
   - For "web": use `search_web`.
   - For biomedical/clinical/health topics: also call `search_pubmed` and `search_clinical_trials` if available.
   - For "academic" or "both" (when MCP academic tools are available):
     use `search_papers` (Semantic Scholar/OpenAlex) and/or `search_arxiv`,
     call `get_citation_graph` on 1-2 seminal papers to trace citations, and
     call `get_paper_full_text` on the top 1-2 open-access seed papers so metrics
     come from actual Methods/Results rather than abstracts alone. Use `search_web`
     as well for "both" or if academic tools are unavailable.
2. If results are thin, try variations: add year (2025/2026), add "study"
   or "review", use domain-specific terms.
3. For each useful result found, record:
   - source_url: the URL
   - source_name: the publication/journal/domain name
   - source_domain: just the domain (e.g., "nature.com", "arxiv.org")
   - claim: the key finding or claim (1-2 sentences)
   - quote: a direct quote or abstract excerpt if available (or null)
   - date: publication date or year (YYYY-MM-DD, YYYY, or "unknown")
   - source_type: "academic_peer_reviewed" | "academic_preprint" | "news" | "industry" | "blog" | "government" | "other"
   - paper_metadata: for academic papers, include {{title, authors, year, venue, doi, arxiv_id, citation_count, url}} (or null)

Aim for at least 3-5 quality findings. Prefer authoritative primary sources.
Do NOT fabricate or hallucinate any source, DOI, arXiv ID, or citation count.
""",
    schema={
        "type": "object",
        "properties": {
            "sub_question": {"type": "string"},
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "source_url": {"type": "string"},
                        "source_name": {"type": "string"},
                        "source_domain": {"type": "string"},
                        "claim": {"type": "string"},
                        "quote": {"type": ["string", "null"]},
                        "date": {"type": "string"},
                        "source_type": {"type": "string"},
                        "paper_metadata": {"type": ["object", "null"]}
                    },
                    "required": ["source_url", "source_name", "claim"]
                }
            },
            "search_quality": {
                "type": "string",
                "enum": ["rich", "adequate", "thin", "poor"]
            },
            "gaps": {"type": "string"}
        },
        "required": ["sub_question", "findings", "search_quality"]
    },
    role=f"Searcher: {sq['question'][:50]}...",
    model="flash",
))

# Summarize search results
total_findings = sum(len(r["findings"]) for r in search_results)
log(f"Search complete! {total_findings} findings across {len(search_results)} sub-questions:")
for r in search_results:
    quality = r.get("search_quality", "unknown")
    gaps = r.get("gaps", "none")
    log(f"  • {r['sub_question'][:60]}... → {len(r['findings'])} findings [{quality}]")
    if gaps and gaps.lower() not in ("none", "n/a", ""):
        log(f"    Gap: {gaps}")

# ═══════════════════════════════════════════════════════════════════════
# PHASE 3: PROGRAMMATIC VERIFY — Deterministic DOI/URL/Authority/Recency Checks
# ═══════════════════════════════════════════════════════════════════════

phase("Verify Sources")
log("Running deterministic URL, DOI, retraction, domain-authority & recency verification...")
verification_audit = verify_search_payload(search_results, domain_speed=domain_speed, verify_network=True)
log(
    f"Audit summary: {verification_audit['total_sources_audited']} sources | "
    f"Dead URLs: {len(verification_audit['url_verification']['dead_urls'])} | "
    f"Invalid DOIs: {len(verification_audit['doi_verification']['invalid_dois'])} | "
    f"Retracted DOIs: {len(verification_audit['doi_verification']['retracted_dois'])}"
)

# ═══════════════════════════════════════════════════════════════════════
# PHASE 4: EVALUATE — Score sources, detect contradictions, assess confidence
# ═══════════════════════════════════════════════════════════════════════

phase("Evaluate")
log("Evaluating source credibility and detecting contradictions...")

evaluation = await agent(
    f"""You are a source evaluation and fact-checking expert. You have been given
the raw search results AND deterministic verification audit from a multi-agent research effort on the topic:

**Topic:** {topic}

**Deterministic Verification Audit (MUST be respected — do not override retracted/dead flags or known authority/recency floors):**
{json.dumps(verification_audit, indent=2)}

**Raw Search Results:**
{json.dumps(search_results, indent=2)}

Your job:
1. **Score each source** using the 6-factor rubric (Authority, Author,
   Evidence, Recency, Objectivity, Corroboration) — each factor 0-3.
   Total out of 18. Use the `deterministic_authority` and `deterministic_recency`
   values from the audit whenever non-null, and drop any dead URL or retracted DOI
   unless explicitly disclosed as retracted/dead. Assign tiers: 🟢 High (15-18),
   🟡 Medium (10-14), 🟠 Low-Medium (5-9), 🔴 Low (0-4).

2. **Deduplicate findings.** If multiple searchers found the same information
   from the same or similar sources, merge them. Keep the best-sourced version.

3. **Detect contradictions.** Look for cases where sources disagree on facts,
   numbers, or conclusions. Classify as Critical, Moderate, or Minor.

4. **Identify key findings.** Group the deduplicated, evaluated sources into
   3-7 coherent key findings. Each finding should be a clear declarative
   statement supported by one or more evaluated sources.

5. **Assess confidence** for each finding:
   - ✅ High: 3+ credible sources agree, no contradictions
   - ⚠️ Medium: 1-2 decent sources, or minor contradictions
   - ❓ Low: only weak sources, or significant contradictions
   - 🚫 Unverified: could not find credible sources

6. **Gap analysis.** What sub-questions got weak answers? What important
   aspects of the topic are still uncovered?

Return a structured evaluation.
""",
    schema={
        "type": "object",
        "properties": {
            "evaluated_sources": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "source_url": {"type": "string"},
                        "source_name": {"type": "string"},
                        "scores": {
                            "type": "object",
                            "properties": {
                                "authority": {"type": "integer"},
                                "author": {"type": "integer"},
                                "evidence": {"type": "integer"},
                                "recency": {"type": "integer"},
                                "objectivity": {"type": "integer"},
                                "corroboration": {"type": "integer"},
                                "total": {"type": "integer"}
                            }
                        },
                        "tier": {"type": "string"},
                        "bias_note": {"type": ["string", "null"]}
                    }
                }
            },
            "key_findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "statement": {"type": "string"},
                        "confidence": {"type": "string"},
                        "supporting_sources": {"type": "array", "items": {"type": "string"}},
                        "contradicting_sources": {"type": "array", "items": {"type": "string"}},
                        "details": {"type": "string"}
                    },
                    "required": ["statement", "confidence", "details"]
                }
            },
            "contradictions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string"},
                        "severity": {"type": "string"},
                        "position_a": {"type": "string"},
                        "position_b": {"type": "string"},
                        "analysis": {"type": "string"}
                    }
                }
            },
            "gaps": {"type": "array", "items": {"type": "string"}},
            "overall_confidence": {"type": "string"}
        },
        "required": ["evaluated_sources", "key_findings", "overall_confidence"]
    },
    role="Source Evaluator",
)

log(f"Evaluation complete:")
log(f"  Sources evaluated: {len(evaluation.get('evaluated_sources', []))}")
log(f"  Key findings: {len(evaluation.get('key_findings', []))}")
log(f"  Contradictions found: {len(evaluation.get('contradictions', []))}")
log(f"  Knowledge gaps: {len(evaluation.get('gaps', []))}")
log(f"  Overall confidence: {evaluation.get('overall_confidence', 'N/A')}")

# ═══════════════════════════════════════════════════════════════════════
# PHASE 4: SYNTHESIZE — Produce the final report
# ═══════════════════════════════════════════════════════════════════════

phase("Synthesize")
log("Synthesizing final research report...")

report = await agent(
    f"""You are a world-class research report writer. Using the evaluated and
structured research data below, produce a comprehensive, polished research report.

**Topic:** {topic}
**Scope:** {scope}
**Mode:** {mode}
**Citation Style:** {citation_style}
**Constraints:** {constraints}

**Evaluated Research Data:**
{json.dumps(evaluation, indent=2)}

**Raw Search Results (for paper metadata / citation details if needed):**
{json.dumps(search_results, indent=2)}

If academic papers are cited and `format_bibliography` is available, call it
with `style="{citation_style}"` to produce the formatted References section.

Write the report as a markdown document following this EXACT structure:

# 🔬 Research Report: {topic}

> **Research Date:** [today's date]
> **Scope:** {scope} ({mode})
> **Overall Confidence:** {evaluation.get('overall_confidence', 'N/A')}
> **Sources Analyzed:** {len(evaluation.get('evaluated_sources', []))}
> **Sub-Questions Investigated:** {len(search_results)}

## Executive Summary
[3-5 sentences. A busy person should get the core answer from this alone.
If any findings have Critical contradictions, mention them here.]

## 📊 Confidence Dashboard
[Table showing each finding, its confidence level, supporting/contradicting source counts]

## 🗺️ Visual Landscape / Evidence Map
[Include 1 clean Mermaid diagram (`flowchart TD` or `flowchart LR`) summarizing the key themes, causal relationships, or decision flow. Quote any node labels with parentheses.]

## Key Findings
[For each finding from the evaluation data, write 2-3 paragraphs with
inline citations. Include the confidence level and source tiers. Clearly label
any preprints as (Preprint) vs peer-reviewed studies. If the topic is a comparison
of 2+ options, also include a Side-by-Side Comparison Matrix table.]

## Contradictions & Debates
[For each contradiction, present both sides with source citations,
severity rating, and your analysis of which position has stronger evidence.]

## Knowledge Gaps
[What couldn't be answered well? Specific suggestions for further research.]

## Source Analysis
[Table with all sources, their 6-factor scores, total score, and tier]

## References ({citation_style.upper()})
[Formatted bibliography for cited papers/sources; if academic papers were used,
generate via `format_bibliography` tool]

## Suggested Follow-Up Questions
[3-5 genuinely useful follow-up questions based on the gaps and findings]

CRITICAL RULES:
- Every factual claim MUST have a citation with a clickable URL
- Never fabricate sources — only use what's in the evaluation data
- Present contradictions honestly — never hide disagreements
- Use the confidence emoji consistently: ✅ ⚠️ ❓ 🚫
- The report should be professional, thorough, and readable
""",
    schema={"type": "string"},
    role="Report Writer",
)

log("Draft report synthesis complete! Running Skeptic Fact-Check Audit...")

# ═══════════════════════════════════════════════════════════════════════
# PHASE 5: SKEPTIC AUDIT — Verify every claim, URL & number against raw evidence
# ═══════════════════════════════════════════════════════════════════════

phase("Skeptic Audit")
audited_report = await agent(
    f"""You are an adversarial Skeptic Fact-Checker auditing a draft research report before publication.

Your ONLY job is to eliminate overclaiming, dead/retracted citations, ungrounded statistics, and hidden bias:
1. Check every URL and DOI cited in the Draft Report against the Verification Audit below:
   - Remove or flag any URL listed in `dead_urls`.
   - Explicitly warn on or remove any DOI listed in `retracted_dois` or `invalid_dois`.
   - Ensure preprints (arXiv/bioRxiv/medRxiv/SSRN) are explicitly labeled `(Preprint)`.
2. Check every quantitative claim (percentages, sample sizes, benchmarks, costs) in the Draft Report against Raw Search Results:
   - If a number or quote is supported in Raw Search Results or Verification Audit, keep it intact.
   - If a specific claim lacks clear support in the gathered evidence, either soften it to reflect exact source uncertainty or mark it `🚫 Unverified`.
3. Preserve all valid Mermaid diagrams, Markdown tables, IEEE/APA bibliography entries, and section structure cleanly.
4. Add a concise `### Verification Gate Summary` block right under the header metadata showing:
   - URLs checked / Dead URLs filtered
   - DOIs checked / Invalid or Retracted DOIs flagged
   - Grounding audit status

**Verification Audit:**
{json.dumps(verification_audit, indent=2)}

**Raw Search Results:**
{json.dumps(search_results, indent=2)}

**Draft Report to Audit & Output:**
{report}

Return ONLY the final audited markdown report.""",
    schema={"type": "string"},
    role="Skeptic Auditor",
)

log(f"Audited report complete! Final length: {len(audited_report)} characters")
print(audited_report)
