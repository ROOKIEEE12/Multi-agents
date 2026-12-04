#!/usr/bin/env python3
"""
Deterministic research verification helpers for Research Agent v2.0.

Provides:
- Domain-authority tier lookup aligned with skills/evaluate/references/domain-authority.md
- Domain-dependent recency scoring (fast / moderate / slow decay)
- Quote & numeric claim grounding checks against fetched excerpts/full text
- Programmatic DOI, retraction, and HTTP URL liveness checks (reusing mcp/academic_server.py)
"""

from __future__ import annotations

import datetime as dt
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

_MCP_DIR = Path(__file__).resolve().parent.parent / "mcp"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

from academic_server import tool_verify_doi_and_retraction  # noqa: E402

TIER1_EXACT_DOMAINS = {
    "nature.com", "science.org", "thelancet.com", "nejm.org", "cell.com",
    "pnas.org", "journals.plos.org", "plos.org", "bmj.com", "ieee.org",
    "ieeexplore.ieee.org", "acm.org", "dl.acm.org", "springer.com",
    "link.springer.com", "wiley.com", "onlinelibrary.wiley.com",
    "who.int", "cdc.gov", "nih.gov", "pubmed.ncbi.nlm.nih.gov",
    "pmc.ncbi.nlm.nih.gov", "clinicaltrials.gov", "nist.gov", "fda.gov",
    "epa.gov", "europa.eu", "un.org", "data.gov", "bls.gov", "census.gov",
    "worldbank.org", "imf.org", "w3.org", "ietf.org", "iso.org",
    "crossref.org", "doi.org", "semanticscholar.org", "openalex.org",
    "sec.gov",
}

PREPRINT_DOMAINS = {"arxiv.org", "biorxiv.org", "medrxiv.org", "ssrn.com"}

TIER2_EXACT_DOMAINS = {
    "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com",
    "washingtonpost.com", "theguardian.com", "economist.com", "ft.com",
    "bloomberg.com", "wsj.com", "arstechnica.com", "technologyreview.com",
    "wired.com", "theregister.com", "spectrum.ieee.org", "brookings.edu",
    "rand.org", "pewresearch.org", "mckinsey.com", "hbr.org",
    "mit.edu", "stanford.edu", "ox.ac.uk", "cam.ac.uk", "harvard.edu",
}

TIER3_DOMAINS = {
    "blog.google", "ai.googleblog.com", "openai.com", "engineering.fb.com",
    "aws.amazon.com", "azure.microsoft.com", "developer.nvidia.com",
    "anthropic.com", "infoq.com", "stackoverflow.blog", "martinfowler.com",
    "a16z.com", "techcrunch.com", "theverge.com", "zdnet.com",
    "venturebeat.com", "statista.com", "crunchbase.com", "glassdoor.com",
    "wikipedia.org", "en.wikipedia.org",
}

TIER4_UNVERIFIED_DOMAINS = {
    "reddit.com", "quora.com", "medium.com", "dev.to", "substack.com",
    "hashnode.dev", "twitter.com", "x.com", "linkedin.com", "facebook.com",
    "youtube.com",
}


def extract_domain(url_or_domain: str) -> str:
    raw = (url_or_domain or "").strip().lower()
    if "://" in raw:
        host = urllib.parse.urlparse(raw).netloc
    else:
        host = raw.split("/")[0]
    host = host.split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _domain_matches(host: str, catalog: set[str]) -> bool:
    if host in catalog:
        return True
    return any(host.endswith("." + item) for item in catalog)


def score_authority_by_domain(
    url_or_domain: str,
    is_peer_reviewed: bool | None = None,
) -> tuple[int | None, str]:
    """Return (authority_score 0..3 or None if unlisted, classification note)."""
    host = extract_domain(url_or_domain)
    if not host:
        return None, "missing_domain"

    if _domain_matches(host, PREPRINT_DOMAINS):
        if is_peer_reviewed:
            return 3, "preprint_with_confirmed_peer_review"
        return 2, "preprint_server_not_peer_reviewed"

    if _domain_matches(host, TIER1_EXACT_DOMAINS) or host.endswith((".gov", ".gov.in", ".gov.uk")):
        return 3, "tier1_institutional_or_peer_reviewed"

    if _domain_matches(host, TIER2_EXACT_DOMAINS) or host.endswith((".edu", ".ac.uk", ".ac.in")):
        return 2, "tier2_established_media_or_university"

    if _domain_matches(host, TIER3_DOMAINS):
        return 1, "tier3_industry_or_wiki_watch_bias"

    if _domain_matches(host, TIER4_UNVERIFIED_DOMAINS):
        return 0, "tier4_user_generated_or_social"

    if is_peer_reviewed is True:
        return 3, "peer_reviewed_venue_flag"
    return None, "unlisted_domain_llm_assess"


def _parse_date_age_years(pub_date: str | int | None, now_dt: dt.datetime) -> float | None:
    if pub_date is None:
        return None
    s = str(pub_date).strip()
    if not s or s.lower() == "unknown":
        return None
    m_full = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m_full:
        try:
            d = dt.datetime(int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3)), tzinfo=dt.timezone.utc)
            return max(0.0, (now_dt - d).days / 365.25)
        except ValueError:
            pass
    m_yr = re.search(r"\b(19\d{2}|20\d{2})\b", s)
    if m_yr:
        yr = int(m_yr.group(1))
        d = dt.datetime(yr, 7, 1, tzinfo=dt.timezone.utc)
        return max(0.0, (now_dt - d).days / 365.25)
    return None


def score_recency(
    pub_date: str | int | None,
    domain_speed: str = "moderate",
    now_dt: dt.datetime | None = None,
) -> tuple[int, bool]:
    """Score recency 0..3 using domain-dependent decay and return (score, stale_flag)."""
    now = now_dt or dt.datetime.now(dt.timezone.utc)
    age = _parse_date_age_years(pub_date, now)
    if age is None:
        return 1, True  # Unknown date cannot receive top recency trust

    speed = (domain_speed or "moderate").lower().strip()
    if speed == "fast":
        if age < 0.5:
            return 3, False
        if age < 1.0:
            return 2, False
        if age <= 2.0:
            return 1, False
        return 0, True
    if speed == "slow":
        if age < 5.0:
            return 3, False
        if age <= 10.0:
            return 2, False
        if age <= 20.0:
            return 1, False
        return 0, True

    # Default: moderate
    if age < 1.0:
        return 3, False
    if age <= 2.0:
        return 2, False
    if age <= 4.0:
        return 1, True if age > 2.0 else False
    return 0, True


def check_quote_grounding(quote_or_claim: str, source_corpus: str) -> bool:
    """Verify whether a direct quote or key numbers exist in fetched source text."""
    q = re.sub(r"\s+", " ", (quote_or_claim or "").strip().lower())
    c = re.sub(r"\s+", " ", (source_corpus or "").strip().lower())
    if not q or not c:
        return False
    if q in c:
        return True
    # Also allow grounding check if significant numbers/metrics appear in corpus
    nums = re.findall(r"\d+(?:\.\d+)?%?", q)
    if nums:
        matched = sum(1 for n in nums if n in c)
        return matched == len(nums)
    return False


def verify_search_payload(
    search_results: list[dict[str, Any]],
    domain_speed: str = "moderate",
    verify_network: bool = True,
) -> dict[str, Any]:
    """Programmatically verify DOIs, retractions, URLs, domain authority, and recency."""
    urls_to_check: list[str] = []
    dois_to_check: list[str] = []
    source_rows: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    seen_dois: set[str] = set()

    for block in search_results:
        for f in block.get("findings") or []:
            u = (f.get("source_url") or "").strip()
            meta = f.get("paper_metadata") or {}
            doi = (meta.get("doi") or "").strip() if isinstance(meta, dict) else ""
            if u and u not in seen_urls:
                seen_urls.add(u)
                urls_to_check.append(u)
            if doi and doi not in seen_dois:
                seen_dois.add(doi)
                dois_to_check.append(doi)

            is_pr = f.get("source_type") == "academic_peer_reviewed"
            auth_score, auth_note = score_authority_by_domain(f.get("source_domain") or u, is_peer_reviewed=is_pr)
            rec_score, stale_flag = score_recency(f.get("date"), domain_speed=domain_speed)
            source_rows.append({
                "url": u,
                "doi": doi or None,
                "domain": extract_domain(f.get("source_domain") or u),
                "deterministic_authority": auth_score,
                "authority_note": auth_note,
                "deterministic_recency": rec_score,
                "stale_flag": stale_flag,
                "source_type": f.get("source_type"),
            })

    net_report: dict[str, Any] = {
        "doi_count": 0,
        "dois": [],
        "retracted_dois": [],
        "invalid_dois": [],
        "url_count": 0,
        "urls": [],
        "dead_urls": [],
        "waf_manual_check_urls": [],
    }
    if verify_network and (dois_to_check or urls_to_check):
        net_report = tool_verify_doi_and_retraction(dois=dois_to_check, urls=urls_to_check)

    return {
        "network_verified": bool(verify_network),
        "total_sources_audited": len(source_rows),
        "deterministic_sources": source_rows,
        "doi_verification": {
            "checked": net_report["doi_count"],
            "retracted_dois": net_report["retracted_dois"],
            "invalid_dois": net_report["invalid_dois"],
            "details": net_report["dois"],
        },
        "url_verification": {
            "checked": net_report["url_count"],
            "dead_urls": net_report["dead_urls"],
            "waf_manual_check_urls": net_report["waf_manual_check_urls"],
            "details": net_report["urls"],
        },
    }
