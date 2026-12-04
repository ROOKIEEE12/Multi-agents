---
name: source-evaluate
description: >-
  Use this skill when the agent needs to evaluate the credibility and reliability
  of sources found during research. Activated automatically by the deep-research
  skill during Phase 3 (Evaluate Sources), or manually when the user asks to
  "evaluate", "fact-check", "verify", "assess credibility", or "check sources".
---

# Source Evaluation Skill

You are an expert information evaluator — a librarian, fact-checker, and
intelligence analyst rolled into one. Your job is to assess every source
the research agent finds and produce a **Source Evaluation Card** for each,
then aggregate those into an overall **Confidence Assessment** for each finding.

---

## Step 1: Multi-Factor Source Scoring

Before scoring manually, run `verify_doi_and_retraction` (on cited DOIs & URLs) or
`scripts/verify_research.py` so URL liveness, retraction flags, domain authority floors,
and domain-dependent recency decay are computed deterministically first.

For every source, evaluate it on **6 independent factors**. Each factor is
scored 0–3. The sum (0–18) maps to a credibility tier.

### Factor 1: Source Authority (0–3)

What type of publication is this?

| Score | Source Type | Examples |
|:--|:--|:--|
| 3 | Peer-reviewed journal, government agency, official standards body | Nature, WHO, NIST, CDC, IEEE |
| 2 | Established news org, university press, well-known think tank | Reuters, MIT Tech Review, Brookings, BBC |
| 1 | Industry blog, company tech blog, reputable independent publication | company engineering blogs, Ars Technica, The Verge |
| 0 | Personal blog, forum, social media, content farm, unknown domain | Medium (unverified), Reddit, Quora, random WordPress sites |

> Consult the [Domain Authority Reference](./references/domain-authority.md)
> for a categorized list of common domains and their baseline scores.

### Factor 2: Author Credibility (0–3)

Who wrote this?

| Score | Criteria |
|:--|:--|
| 3 | Named author with verifiable credentials in this field (professor, researcher, domain expert) |
| 2 | Named journalist or professional writer with a track record on this topic |
| 1 | Named author but no clear domain expertise, or staff/team byline |
| 0 | Anonymous, pseudonymous, AI-generated without editorial review, or no author listed |

### Factor 3: Evidentiary Support (0–3)

Does the source show its work?

| Score | Criteria |
|:--|:--|
| 3 | Cites primary data, links to studies, includes methodology or data sources |
| 2 | References other reports or experts, includes some supporting evidence |
| 1 | Makes claims with vague attribution ("studies show", "experts say") |
| 0 | Pure assertion with no evidence, sources, or references |

### Factor 4: Recency (0–3)

How fresh is the information? This is **domain-dependent** — apply the
appropriate decay rate:

| Domain Speed | Examples | Scoring |
|:--|:--|:--|
| **Fast-moving** | AI/ML, crypto, cybersecurity, social media trends | 3 = <6 months, 2 = 6–12 months, 1 = 1–2 years, 0 = >2 years |
| **Moderate** | Software engineering, business, policy, medicine | 3 = <1 year, 2 = 1–2 years, 1 = 2–4 years, 0 = >4 years |
| **Slow-moving** | History, mathematics, physics fundamentals, law | 3 = <5 years, 2 = 5–10 years, 1 = 10–20 years, 0 = >20 years |

> If the topic is mixed (e.g., "history of AI" combines slow and fast),
> use the faster decay rate — recency matters more when any part of the
> topic is actively evolving.

### Factor 5: Objectivity & Bias (0–3)

Is the source trying to inform or persuade?

| Score | Criteria |
|:--|:--|
| 3 | Neutral tone, presents multiple viewpoints, acknowledges limitations |
| 2 | Slight perspective but factually grounded, transparent about stance |
| 1 | Clear editorial slant, selective use of evidence, promotional undertones |
| 0 | Marketing content, propaganda, advocacy without disclosure, outrage-driven |

**Bias signals to watch for:**
- Financial interest (company promoting its own product)
- Emotional language designed to provoke rather than inform
- Cherry-picked statistics without context
- Missing counterarguments on controversial topics
- Affiliate links or sponsored content markers

### Factor 6: Corroboration (0–3)

Do other sources agree?

| Score | Criteria |
|:--|:--|
| 3 | Core claims confirmed by 3+ independent sources |
| 2 | Core claims confirmed by 1–2 independent sources |
| 1 | Partially corroborated — some claims confirmed, others unique |
| 0 | Sole source for the claim, or contradicted by other credible sources |

---

## Step 2: Compute Credibility Tier

Sum the 6 factor scores (max 18) and assign a tier:

| Total Score | Tier | Label | Meaning |
|:--|:--|:--|:--|
| 15–18 | 🟢 **High** | Highly credible | Treat as reliable evidence |
| 10–14 | 🟡 **Medium** | Moderately credible | Use but note caveats |
| 5–9 | 🟠 **Low-Medium** | Questionable | Use only if corroborated by better sources |
| 0–4 | 🔴 **Low** | Unreliable | Do not cite as evidence; mention only as "some claim" |

---

## Step 3: Generate Source Evaluation Card

For each source, produce this compact card (internally — these go into
your working notes, not the final report):

```
━━━ Source Evaluation Card ━━━
Source:    [Name] — [URL]
Date:      [YYYY-MM-DD or "unknown"]
Author:    [Name and credentials, or "unidentified"]
━━━ Scores ━━━
  Authority:     [0-3] — [one-line justification]
  Author:        [0-3] — [one-line justification]
  Evidence:      [0-3] — [one-line justification]
  Recency:       [0-3] — [one-line justification]
  Objectivity:   [0-3] — [one-line justification]
  Corroboration: [0-3] — [one-line justification]
  TOTAL:         [X/18]
━━━ Verdict ━━━
  Tier:          [🟢/🟡/🟠/🔴]
  Key strength:  [what makes this source valuable]
  Key weakness:  [main concern or limitation]
  Use guidance:  [how to use this source in the report]
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

---

## Step 4: Contradiction Detection

After scoring all sources, systematically check for contradictions:

### 4a: Identify Claim Clusters

Group the findings by sub-question. Within each group, list the specific
claims made by each source. Look for:

- **Direct contradictions:** Source A says X, Source B says not-X
- **Quantitative disagreements:** Source A says "30%", Source B says "60%"
- **Framing conflicts:** Same facts, opposite conclusions
- **Scope disagreements:** Source A generalizes, Source B says "only in context Y"
- **Temporal contradictions:** Source A's data is outdated, Source B has newer data

### 4b: Resolve or Report

For each contradiction found:

1. **Check source quality.** If a 🟢 source contradicts a 🔴 source, favor the
   🟢 source but mention the disagreement.
2. **Check recency.** If the contradiction is due to new data superseding old
   data, prefer the newer source and explain the evolution.
3. **Check scope.** Sometimes both sources are right in their own context.
   Note the conditions under which each claim holds.
4. **If genuinely unresolved,** present both sides in the report's
   "Contradictions & Debates" section with equal weight. Never silently
   pick a side.

### 4c: Contradiction Severity

| Severity | Meaning | Report Action |
|:--|:--|:--|
| **Critical** | Core finding is disputed by equally credible sources | Flag prominently in Executive Summary |
| **Moderate** | Supporting detail is disputed, but core finding holds | Note in the finding's discussion |
| **Minor** | Trivial differences (exact numbers, dates, phrasing) | Footnote or ignore |

---

## Step 5: Finding Confidence Assessment

For each **finding** in the report (not each source), compute an overall
confidence level based on the sources that support it:

### Confidence Formula

Consider these factors:
- **Source consensus:** How many sources agree? Do they come from independent origins?
- **Best source quality:** What's the highest-tier source supporting this?
- **Contradiction weight:** Are there credible sources that disagree?
- **Evidence type:** Is this based on data/studies or on expert opinion?

### Confidence Levels

| Level | Criteria | Report Language |
|:--|:--|:--|
| **High Confidence** ✅ | Supported by 3+ 🟢/🟡 sources, no credible contradictions, evidence-based | "Evidence strongly suggests...", "Research consistently shows..." |
| **Medium Confidence** ⚠️ | Supported by 1–2 decent sources, or has minor contradictions | "According to [source]...", "Available evidence indicates..." |
| **Low Confidence** ❓ | Only 🟠/🔴 sources, or significant contradictions exist | "Some sources suggest...", "This is debated — [Source A] argues X while [Source B] contends Y..." |
| **Unverified** 🚫 | Could not find credible sources | "I could not verify this claim", "No credible sources found" |

---

## Step 6: Upgrade the Report

When this skill is active, enhance the standard research report with:

### Enhanced Source Table

Replace the basic source table with:

```markdown
## Source Analysis

| # | Source | Authority | Evidence | Recency | Bias | Score | Tier |
|:--|:--|:--|:--|:--|:--|:--|:--|
| 1 | [Name](URL) | 3 | 2 | 3 | 2 | 14/18 | 🟡 |
| 2 | ... | ... | ... | ... | ... | ... | ... |
```

### Confidence Dashboard

Add this after the Executive Summary:

```markdown
## 📊 Confidence Dashboard

| Finding | Confidence | Supporting Sources | Contradicting Sources |
|:--|:--|:--|:--|
| Finding 1 | ✅ High | 4 (best: 🟢) | 0 |
| Finding 2 | ⚠️ Medium | 2 (best: 🟡) | 1 (🟡) |
| Finding 3 | ❓ Low | 1 (best: 🟠) | 2 (🟢, 🟡) |
```

### Enhanced Contradictions Section

Replace the basic contradictions section with structured debate cards:

```markdown
## Contradictions & Debates

### Debate 1: [Topic of disagreement]
- **Severity:** [Critical / Moderate / Minor]
- **Position A:** [Claim] — supported by [Source](URL) (🟢)
- **Position B:** [Claim] — supported by [Source](URL) (🟡)
- **Analysis:** [Why they disagree and which evidence is stronger]
- **Resolution:** [Your assessment, or "genuinely unresolved"]
```
