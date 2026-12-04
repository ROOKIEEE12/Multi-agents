# Side-by-Side Comparison Report Template

Use this structure whenever the user asks to compare 2 or more options:

```markdown
# ⚖️ Comparison Report: [Option A] vs. [Option B] (vs. [Option C])

> **Research Date:** [YYYY-MM-DD]
> **Overall Confidence:** [High ✅ / Medium ⚠️ / Low ❓]

## Decision TL;DR
- **Best Overall / Default Choice:** [Option] — [1-sentence reason]
- **Best for [Scenario 1]:** [Option] — [1-sentence reason]
- **Best for [Scenario 2]:** [Option] — [1-sentence reason]

## Side-by-Side Matrix

| Criterion | [Option A] | [Option B] | [Option C] | Confidence |
|:--|:--|:--|:--|:--|
| **Core Strength** | ... | ... | ... | ✅ High |
| **Performance / Quality** | ... | ... | ... | ⚠️ Medium |
| **Cost / Resource Overhead** | ... | ... | ... | ✅ High |
| **Maturity & Ecosystem** | ... | ... | ... | ✅ High |
| **Main Limitation / Risk** | ... | ... | ... | ⚠️ Medium |

## Decision Flowchart

```mermaid
flowchart TD
    Start["What is your primary priority?"] --> P1["Priority 1"]
    Start --> P2["Priority 2"]
    P1 --> ChoiceA["Choose Option A"]
    P2 --> ChoiceB["Choose Option B"]
```

## Detailed Trade-Off Analysis
[2-3 paragraphs per criterion with inline citations and source tiers]

## Contradictions & Benchmark Caveats
[Call out vendor-sponsored benchmarks or conflicting evaluations]
```
