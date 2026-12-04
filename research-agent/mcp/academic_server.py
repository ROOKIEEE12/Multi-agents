#!/usr/bin/env python3
"""
Research Agent Academic MCP Server (Zero-Dependency Stdio JSON-RPC 2.0)

Exposes academic research tools over the Model Context Protocol (MCP):
  - search_arxiv:       Search arXiv preprints via the official Atom API
  - search_papers:      Search academic papers via Semantic Scholar (with OpenAlex fallback)
  - get_citation_graph: Traverse backward references & forward citations of a paper
  - get_paper_details:  Fetch full metadata, abstract, and BibTeX by DOI/arXiv/S2 ID
  - format_bibliography: Format paper metadata into APA, IEEE, MLA, or BibTeX

Uses only Python 3.10+ standard library so no pip install is required.
"""

from __future__ import annotations

from html.parser import HTMLParser
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

# UTF-8 stdio wrapper is configured only in main() so importing helpers stays side-effect free.
def _configure_stdio() -> None:
    if hasattr(sys.stdin, "buffer"):
        sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n", write_through=True)
    if hasattr(sys.stderr, "buffer"):
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", newline="\n", write_through=True)

USER_AGENT = "ResearchAgent-AcademicMCP/0.4.0 (mailto:research-agent@local)"
REQUEST_TIMEOUT = 20

ARXIV_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
    "opensearch": "http://a9.com/-/spec/opensearch/1.1/",
}

S2_BASE = "https://api.semanticscholar.org/graph/v1"
OPENALEX_BASE = "https://api.openalex.org"
CROSSREF_BASE = "https://api.crossref.org"
PUBMED_EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CLINICALTRIALS_BASE = "https://clinicaltrials.gov/api/v2"
MAX_FETCH_BYTES = 15 * 1024 * 1024  # 15 MB safety limit for open-access PDFs


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _curl_schannel_fallback(
    url: str,
    headers: dict[str, str],
    timeout: int,
    max_bytes: int,
    method: str,
) -> tuple[int, bytes, str] | None:
    """Fallback to Windows Schannel curl when OpenSSL lacks system Root CA updates (strict TLS)."""
    curl_bin = shutil.which("curl.exe") or shutil.which("curl")
    if not curl_bin:
        return None
    sentinel = b"\n__CURL_META__:"
    cmd = [
        curl_bin,
        "-sS",
        "-L",
        "--max-time",
        str(max(1, int(timeout))),
        "--max-filesize",
        str(max(1024, int(max_bytes))),
        "-w",
        "\n__CURL_META__:%{http_code} %{url_effective}",
    ]
    if method == "HEAD":
        cmd.append("-I")
    for k, v in headers.items():
        cmd.extend(["-H", f"{k}: {v}"])
    cmd.append(url)
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=max(2, int(timeout)) + 5)
    except Exception:
        return None
    raw = proc.stdout or b""
    idx = raw.rfind(sentinel)
    if idx == -1:
        err = (proc.stderr or b"curl failed").decode("utf-8", errors="replace").strip()
        return 0, err.encode("utf-8", errors="replace"), url
    body = raw[:idx] if method != "HEAD" else b""
    meta = raw[idx + len(sentinel):].decode("utf-8", errors="replace").strip().split(" ", 1)
    try:
        status = int(meta[0])
    except ValueError:
        status = 0
    final_url = meta[1].strip() if len(meta) > 1 and meta[1].strip() else url
    return status, body[:max_bytes], final_url


def _http_get_bytes(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = REQUEST_TIMEOUT,
    max_bytes: int = MAX_FETCH_BYTES,
    method: str = "GET",
) -> tuple[int, bytes, str]:
    """Perform an HTTP request returning (status_code, body_bytes, final_url)."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return 400, b"Unsupported or invalid URL scheme", url
    req_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)
    s2_key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
    if s2_key and "semanticscholar.org" in url:
        req_headers["x-api-key"] = s2_key

    req = urllib.request.Request(url, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if method == "HEAD":
                return resp.status, b"", resp.geturl()
            chunks: list[bytes] = []
            total = 0
            while total < max_bytes:
                chunk = resp.read(min(65536, max_bytes - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            return resp.status, b"".join(chunks), resp.geturl()
    except urllib.error.HTTPError as e:
        try:
            body = e.read(65536) if e.fp else str(e).encode("utf-8", errors="replace")
        except Exception:
            body = str(e).encode("utf-8", errors="replace")
        return e.code, body, e.geturl() if hasattr(e, "geturl") else url
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        reason_str = str(e)
        if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in reason_str:
            fb = _curl_schannel_fallback(url, req_headers, timeout=timeout, max_bytes=max_bytes, method=method)
            if fb is not None:
                return fb
        return 0, reason_str.encode("utf-8", errors="replace"), url


def _http_get(url: str, headers: dict[str, str] | None = None, timeout: int = REQUEST_TIMEOUT) -> tuple[int, str]:
    """Perform a GET request and return (status_code, body_text)."""
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    status, body_bytes, _ = _http_get_bytes(url, headers=req_headers, timeout=timeout)
    return status, body_bytes.decode("utf-8", errors="replace")


def _http_get_json(
    url: str,
    headers: dict[str, str] | None = None,
    retries: int = 1,
    timeout: int = REQUEST_TIMEOUT,
) -> tuple[int, Any]:
    """GET JSON with brief backoff on transient 429/5xx errors."""
    for attempt in range(retries + 1):
        status, body = _http_get(url, headers=headers, timeout=timeout)
        if status == 200:
            return status, json.loads(body)
        if status in (429, 502, 503, 504) and attempt < retries:
            time.sleep(0.8 * (attempt + 1))
            continue
        try:
            return status, json.loads(body)
        except Exception:
            return status, {"error": body}
    return 500, {"error": "Exhausted retries"}


def _clean_whitespace(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _reconstruct_openalex_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    """OpenAlex stores abstracts as word -> [positions] inverted index."""
    if not inverted_index:
        return ""
    words: dict[int, str] = {}
    for word, positions in inverted_index.items():
        for pos in positions:
            words[pos] = word
    if not words:
        return ""
    return " ".join(words[i] for i in sorted(words.keys()))


# ---------------------------------------------------------------------------
# BibTeX / Citation formatting helpers
# ---------------------------------------------------------------------------

def _make_bibtex_key(authors: list[str], year: str | int | None, title: str) -> str:
    first_author = authors[0] if authors else "unknown"
    last_name = re.sub(r"[^a-zA-Z]", "", first_author.split()[-1]).lower() or "author"
    yr = str(year or "nd")
    first_word = ""
    for w in re.findall(r"[a-zA-Z]+", title.lower()):
        if w not in {"a", "an", "the", "on", "of", "for", "in", "with", "to", "and"}:
            first_word = w
            break
    return f"{last_name}{yr}{first_word or 'paper'}"


def _to_bibtex(paper: dict[str, Any]) -> str:
    authors = paper.get("authors") or []
    author_str = " and ".join(authors) if authors else "Unknown"
    title = paper.get("title") or "Untitled"
    year = str(paper.get("year") or "")
    venue = paper.get("venue") or ""
    doi = paper.get("doi") or ""
    arxiv_id = paper.get("arxiv_id") or ""
    url = paper.get("url") or ""
    key = _make_bibtex_key(authors, year, title)

    if arxiv_id and not venue:
        entry_type = "misc"
        lines = [
            f"@{entry_type}{{{key},",
            f"  title = {{{title}}},",
            f"  author = {{{author_str}}},",
            f"  year = {{{year or 'n.d.'}}},",
            f"  eprint = {{{arxiv_id}}},",
            "  archivePrefix = {arXiv},",
        ]
        if paper.get("primary_category"):
            lines.append(f"  primaryClass = {{{paper['primary_category']}}},")
        if url:
            lines.append(f"  url = {{{url}}},")
        lines.append("}")
        return "\n".join(lines)

    entry_type = "article" if venue else "misc"
    lines = [
        f"@{entry_type}{{{key},",
        f"  title = {{{title}}},",
        f"  author = {{{author_str}}},",
    ]
    if venue:
        lines.append(f"  journal = {{{venue}}},")
    if year:
        lines.append(f"  year = {{{year}}},")
    if doi:
        lines.append(f"  doi = {{{doi}}},")
    if url:
        lines.append(f"  url = {{{url}}},")
    lines.append("}")
    return "\n".join(lines)


def _format_author_apa(name: str) -> str:
    parts = name.strip().split()
    if len(parts) <= 1:
        return name.strip()
    last = parts[-1]
    initials = " ".join(f"{p[0].upper()}." for p in parts[:-1] if p)
    return f"{last}, {initials}"


def _format_author_ieee(name: str) -> str:
    parts = name.strip().split()
    if len(parts) <= 1:
        return name.strip()
    last = parts[-1]
    initials = " ".join(f"{p[0].upper()}." for p in parts[:-1] if p)
    return f"{initials} {last}"


def _format_single_citation(paper: dict[str, Any], style: str, index: int = 1) -> str:
    style = style.lower().strip()
    if style == "bibtex":
        return _to_bibtex(paper)

    authors = paper.get("authors") or []
    title = paper.get("title") or "Untitled"
    year = str(paper.get("year") or "n.d.")
    venue = paper.get("venue") or ("arXiv preprint" if paper.get("arxiv_id") else "")
    doi = paper.get("doi") or ""
    arxiv_id = paper.get("arxiv_id") or ""
    url = paper.get("url") or (f"https://doi.org/{doi}" if doi else "")

    if style == "apa":
        if not authors:
            auth_str = "Unknown."
        elif len(authors) == 1:
            auth_str = _format_author_apa(authors[0])
        elif len(authors) <= 20:
            formatted = [_format_author_apa(a) for a in authors]
            auth_str = ", ".join(formatted[:-1]) + ", & " + formatted[-1]
        else:
            formatted = [_format_author_apa(a) for a in authors[:19]]
            auth_str = ", ".join(formatted) + ", ... " + _format_author_apa(authors[-1])
        venue_part = f" *{venue}*." if venue else ""
        if arxiv_id and "arxiv" in venue.lower():
            venue_part = f" *arXiv preprint arXiv:{arxiv_id}*."
        id_part = f" https://doi.org/{doi}" if doi else (f" {url}" if url else "")
        return f"{auth_str} ({year}). {title}.{venue_part}{id_part}".strip()

    if style == "ieee":
        if not authors:
            auth_str = "Unknown"
        elif len(authors) <= 6:
            formatted = [_format_author_ieee(a) for a in authors]
            auth_str = ", ".join(formatted[:-1]) + (", and " + formatted[-1] if len(formatted) > 1 else formatted[0])
        else:
            auth_str = f"{_format_author_ieee(authors[0])} et al."
        venue_part = f", *{venue}*" if venue else ""
        id_part = f", doi: {doi}" if doi else (f", arXiv:{arxiv_id}" if arxiv_id else "")
        return f"[{index}] {auth_str}, \"{title}\"{venue_part}, {year}{id_part}."

    if style == "mla":
        if not authors:
            auth_str = "Unknown."
        elif len(authors) == 1:
            parts = authors[0].split()
            auth_str = f"{parts[-1]}, {' '.join(parts[:-1])}." if len(parts) > 1 else f"{authors[0]}."
        elif len(authors) == 2:
            p0 = authors[0].split()
            first = f"{p0[-1]}, {' '.join(p0[:-1])}" if len(p0) > 1 else authors[0]
            auth_str = f"{first}, and {authors[1]}."
        else:
            p0 = authors[0].split()
            first = f"{p0[-1]}, {' '.join(p0[:-1])}" if len(p0) > 1 else authors[0]
            auth_str = f"{first}, et al."
        venue_part = f" *{venue}*," if venue else ""
        loc_part = f" https://doi.org/{doi}." if doi else (f" {url}." if url else ".")
        return f"{auth_str} \"{title}.\"{venue_part} {year},{loc_part}".strip()

    raise ValueError(f"Unsupported citation style '{style}'. Choose from: apa, ieee, mla, bibtex.")


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def tool_search_arxiv(
    query: str,
    max_results: int = 5,
    sort_by: str = "relevance",
    category: str | None = None,
) -> dict[str, Any]:
    max_results = max(1, min(int(max_results), 25))
    valid_sorts = {"relevance", "lastUpdatedDate", "submittedDate"}
    if sort_by not in valid_sorts:
        sort_by = "relevance"

    # Build arXiv query string: if user didn't pass field prefixes, search all:
    q = query.strip()
    if ":" not in q:
        search_expr = f"all:{q}"
    else:
        search_expr = q
    if category:
        search_expr = f"({search_expr}) AND cat:{category.strip()}"

    params = urllib.parse.urlencode({
        "search_query": search_expr,
        "start": 0,
        "max_results": max_results,
        "sortBy": sort_by,
        "sortOrder": "descending",
    })
    url = f"https://export.arxiv.org/api/query?{params}"
    status, xml_text = _http_get(url, headers={"Accept": "application/atom+xml"})
    if status != 200:
        return {"error": f"arXiv API returned HTTP {status}", "details": xml_text[:500]}

    root = ET.fromstring(xml_text)
    total_el = root.find("opensearch:totalResults", ARXIV_NS)
    total_results = int(total_el.text) if total_el is not None and total_el.text else 0

    papers = []
    for entry in root.findall("atom:entry", ARXIV_NS):
        id_url = _clean_whitespace(entry.findtext("atom:id", default="", namespaces=ARXIV_NS))
        arxiv_id = id_url.split("/abs/")[-1] if "/abs/" in id_url else id_url
        # Strip version suffix for clean arXiv ID display while keeping full URL
        arxiv_id_clean = re.sub(r"v\d+$", "", arxiv_id)

        title = _clean_whitespace(entry.findtext("atom:title", default="", namespaces=ARXIV_NS))
        summary = _clean_whitespace(entry.findtext("atom:summary", default="", namespaces=ARXIV_NS))
        published = _clean_whitespace(entry.findtext("atom:published", default="", namespaces=ARXIV_NS))[:10]
        updated = _clean_whitespace(entry.findtext("atom:updated", default="", namespaces=ARXIV_NS))[:10]

        authors = [
            _clean_whitespace(a.findtext("atom:name", default="", namespaces=ARXIV_NS))
            for a in entry.findall("atom:author", ARXIV_NS)
        ]
        categories = [
            c.attrib.get("term", "")
            for c in entry.findall("atom:category", ARXIV_NS)
            if c.attrib.get("term")
        ]
        prim_el = entry.find("arxiv:primary_category", ARXIV_NS)
        primary_category = prim_el.attrib.get("term", "") if prim_el is not None else (categories[0] if categories else "")

        doi_el = entry.find("arxiv:doi", ARXIV_NS)
        doi = _clean_whitespace(doi_el.text) if doi_el is not None and doi_el.text else ""
        journal_el = entry.find("arxiv:journal_ref", ARXIV_NS)
        journal_ref = _clean_whitespace(journal_el.text) if journal_el is not None and journal_el.text else ""

        pdf_url = ""
        for link in entry.findall("atom:link", ARXIV_NS):
            if link.attrib.get("title") == "pdf" or link.attrib.get("type") == "application/pdf":
                pdf_url = link.attrib.get("href", "")
                break
        if not pdf_url and arxiv_id:
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"

        paper = {
            "arxiv_id": arxiv_id_clean,
            "title": title,
            "authors": authors,
            "year": published[:4] if published else "",
            "published": published,
            "updated": updated,
            "primary_category": primary_category,
            "categories": categories,
            "venue": journal_ref or "arXiv preprint (not peer-reviewed unless journal_ref present)",
            "peer_reviewed": bool(journal_ref),
            "doi": doi or None,
            "url": id_url or f"https://arxiv.org/abs/{arxiv_id_clean}",
            "pdf_url": pdf_url,
            "abstract": summary,
        }
        paper["bibtex"] = _to_bibtex(paper)
        papers.append(paper)

    return {
        "source": "arXiv",
        "query": query,
        "total_results": total_results,
        "returned": len(papers),
        "papers": papers,
    }


def _normalize_s2_paper(raw: dict[str, Any]) -> dict[str, Any]:
    ext = raw.get("externalIds") or {}
    oa = raw.get("openAccessPdf") or {}
    authors = [a.get("name", "") for a in (raw.get("authors") or []) if a.get("name")]
    pub_venue = raw.get("publicationVenue") or {}
    venue = pub_venue.get("name") or raw.get("venue") or ""
    arxiv_id = ext.get("ArXiv")
    doi = ext.get("DOI")
    paper_id = raw.get("paperId") or (f"DOI:{doi}" if doi else f"ARXIV:{arxiv_id}" if arxiv_id else "")

    paper = {
        "paper_id": paper_id,
        "title": raw.get("title") or "",
        "authors": authors,
        "year": raw.get("year"),
        "publication_date": raw.get("publicationDate"),
        "venue": venue or ("arXiv preprint" if arxiv_id else ""),
        "publication_types": raw.get("publicationTypes") or [],
        "citation_count": raw.get("citationCount", 0),
        "influential_citation_count": raw.get("influentialCitationCount", 0),
        "reference_count": raw.get("referenceCount", 0),
        "doi": doi,
        "arxiv_id": arxiv_id,
        "url": raw.get("url") or (f"https://doi.org/{doi}" if doi else ""),
        "open_access_pdf": oa.get("url"),
        "abstract": _clean_whitespace(raw.get("abstract")),
        "tldr": (raw.get("tldr") or {}).get("text") if isinstance(raw.get("tldr"), dict) else None,
        "fields_of_study": raw.get("fieldsOfStudy") or [],
        "source_api": "Semantic Scholar",
    }
    paper["bibtex"] = _to_bibtex(paper)
    return paper


def _normalize_openalex_work(raw: dict[str, Any]) -> dict[str, Any]:
    oa_id = (raw.get("id") or "").split("/")[-1]
    doi_url = raw.get("doi") or ""
    doi = doi_url.replace("https://doi.org/", "").replace("http://doi.org/", "") if doi_url else None
    authors = [
        (a.get("author") or {}).get("display_name", "")
        for a in (raw.get("authorships") or [])
        if (a.get("author") or {}).get("display_name")
    ]
    primary_loc = raw.get("primary_location") or {}
    source_obj = primary_loc.get("source") or {}
    venue = source_obj.get("display_name") or ""
    oa_info = raw.get("open_access") or {}
    pdf_url = oa_info.get("oa_url") or primary_loc.get("pdf_url")

    paper = {
        "paper_id": oa_id,
        "title": raw.get("title") or raw.get("display_name") or "",
        "authors": authors,
        "year": raw.get("publication_year"),
        "publication_date": raw.get("publication_date"),
        "venue": venue,
        "publication_types": [raw.get("type")] if raw.get("type") else [],
        "citation_count": raw.get("cited_by_count", 0),
        "influential_citation_count": None,
        "reference_count": len(raw.get("referenced_works") or []),
        "doi": doi,
        "arxiv_id": None,
        "url": doi_url or primary_loc.get("landing_page_url") or raw.get("id") or "",
        "open_access_pdf": pdf_url,
        "abstract": _reconstruct_openalex_abstract(raw.get("abstract_inverted_index")),
        "tldr": None,
        "fields_of_study": [c.get("display_name") for c in (raw.get("concepts") or [])[:5] if c.get("display_name")],
        "source_api": "OpenAlex",
    }
    paper["bibtex"] = _to_bibtex(paper)
    return paper


def tool_search_papers(
    query: str,
    limit: int = 5,
    year: str | None = None,
    fields_of_study: str | None = None,
    min_citations: int | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 20))

    # 1. Try Semantic Scholar first
    s2_fields = (
        "paperId,title,authors,year,publicationDate,venue,publicationVenue,"
        "publicationTypes,citationCount,influentialCitationCount,referenceCount,"
        "externalIds,url,openAccessPdf,abstract,fieldsOfStudy"
    )
    params: dict[str, Any] = {
        "query": query,
        "limit": limit,
        "fields": s2_fields,
    }
    if year:
        params["year"] = str(year)
    if fields_of_study:
        params["fieldsOfStudy"] = fields_of_study
    if min_citations is not None:
        params["minCitationCount"] = int(min_citations)

    s2_url = f"{S2_BASE}/paper/search?{urllib.parse.urlencode(params)}"
    status, data = _http_get_json(s2_url)

    if status == 200 and isinstance(data, dict) and "data" in data:
        papers = [_normalize_s2_paper(p) for p in data["data"]]
        return {
            "source": "Semantic Scholar",
            "query": query,
            "total": data.get("total", len(papers)),
            "returned": len(papers),
            "papers": papers,
        }

    # 2. Fallback to OpenAlex (great rate limits, no key required)
    oa_params: dict[str, Any] = {
        "search": query,
        "per-page": limit,
    }
    filters = []
    if year:
        y = str(year).strip()
        if y.endswith("-"):
            filters.append(f"publication_year:>{int(y[:-1]) - 1}")
        elif "-" in y:
            filters.append(f"publication_year:{y}")
        else:
            filters.append(f"publication_year:{y}")
    if min_citations is not None:
        filters.append(f"cited_by_count:>{max(0, int(min_citations) - 1)}")
    if filters:
        oa_params["filter"] = ",".join(filters)

    oa_url = f"{OPENALEX_BASE}/works?{urllib.parse.urlencode(oa_params)}"
    oa_status, oa_data = _http_get_json(oa_url)
    if oa_status == 200 and isinstance(oa_data, dict) and "results" in oa_data:
        papers = [_normalize_openalex_work(w) for w in oa_data["results"]]
        return {
            "source": "OpenAlex (fallback after Semantic Scholar status " + str(status) + ")",
            "query": query,
            "total": (oa_data.get("meta") or {}).get("count", len(papers)),
            "returned": len(papers),
            "papers": papers,
        }

    return {
        "error": "Both Semantic Scholar and OpenAlex requests failed",
        "s2_status": status,
        "s2_response": data,
        "openalex_status": oa_status,
        "openalex_response": oa_data,
    }


def _resolve_openalex_work_id(identifier: str) -> str | None:
    ident = identifier.strip()
    if re.fullmatch(r"W\d+", ident):
        return ident
    if ident.upper().startswith("DOI:"):
        doi = ident[4:]
        status, data = _http_get_json(f"{OPENALEX_BASE}/works/https://doi.org/{urllib.parse.quote(doi)}")
        if status == 200 and isinstance(data, dict) and data.get("id"):
            return data["id"].split("/")[-1]
    if ident.upper().startswith("ARXIV:"):
        arxiv_id = re.sub(r"v\d+$", "", ident[6:].strip())
        # 1. Try DataCite arXiv DOI (10.48550/arXiv.<id>)
        doi_url = f"{OPENALEX_BASE}/works/https://doi.org/10.48550/arXiv.{urllib.parse.quote(arxiv_id)}"
        status, data = _http_get_json(doi_url)
        if status == 200 and isinstance(data, dict) and data.get("id"):
            return data["id"].split("/")[-1]
        # 2. Fetch exact title from arXiv and match title in OpenAlex
        ax = tool_search_arxiv(f"id:{arxiv_id}", max_results=1)
        papers = ax.get("papers") or []
        if papers and papers[0].get("title"):
            exact_title = papers[0]["title"]
            t_url = (
                f"{OPENALEX_BASE}/works?filter=title.search:{urllib.parse.quote(exact_title)}"
                f"&sort=cited_by_count:desc&per-page=3"
            )
            ts, td = _http_get_json(t_url)
            if ts == 200 and isinstance(td, dict) and td.get("results"):
                norm_target = re.sub(r"\W+", "", exact_title.lower())
                for candidate in td["results"]:
                    cand_title = re.sub(r"\W+", "", (candidate.get("title") or "").lower())
                    if cand_title == norm_target:
                        return candidate["id"].split("/")[-1]
                return td["results"][0]["id"].split("/")[-1]
    return None


def tool_get_citation_graph(
    paper_id: str,
    direction: str = "both",
    limit: int = 10,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 25))
    direction = direction.lower().strip()
    if direction not in {"citations", "references", "both"}:
        direction = "both"

    ident = paper_id.strip()
    fields = "paperId,title,authors,year,venue,citationCount,influentialCitationCount,externalIds,url,openAccessPdf,abstract"
    result: dict[str, Any] = {"paper_id": ident, "direction": direction}

    used_s2 = False
    if not re.fullmatch(r"W\d+", ident):
        # Fetch root paper + requested edges from Semantic Scholar
        root_status, root_data = _http_get_json(
            f"{S2_BASE}/paper/{urllib.parse.quote(ident, safe=':')}?fields={fields}"
        )
        if root_status == 200 and isinstance(root_data, dict) and root_data.get("paperId"):
            used_s2 = True
            result["source"] = "Semantic Scholar"
            result["paper"] = _normalize_s2_paper(root_data)

            if direction in ("citations", "both"):
                c_status, c_data = _http_get_json(
                    f"{S2_BASE}/paper/{urllib.parse.quote(ident, safe=':')}/citations"
                    f"?fields={fields},contexts,intents&limit={limit}"
                )
                if c_status == 200 and isinstance(c_data, dict):
                    cites = []
                    for item in c_data.get("data") or []:
                        cp = item.get("citingPaper")
                        if cp and cp.get("title"):
                            norm = _normalize_s2_paper(cp)
                            norm["citation_intents"] = item.get("intents") or []
                            cites.append(norm)
                    result["cited_by"] = cites

            if direction in ("references", "both"):
                r_status, r_data = _http_get_json(
                    f"{S2_BASE}/paper/{urllib.parse.quote(ident, safe=':')}/references"
                    f"?fields={fields},contexts,intents&limit={limit}"
                )
                if r_status == 200 and isinstance(r_data, dict):
                    refs = []
                    for item in r_data.get("data") or []:
                        rp = item.get("citedPaper")
                        if rp and rp.get("title"):
                            norm = _normalize_s2_paper(rp)
                            norm["citation_intents"] = item.get("intents") or []
                            refs.append(norm)
                    result["references"] = refs

    if not used_s2:
        oa_id = _resolve_openalex_work_id(ident)
        if not oa_id:
            return {"error": f"Could not resolve paper_id '{ident}' in Semantic Scholar or OpenAlex."}
        w_status, w_data = _http_get_json(f"{OPENALEX_BASE}/works/{oa_id}")
        if w_status != 200 or not isinstance(w_data, dict):
            return {"error": f"OpenAlex lookup failed for {oa_id}", "status": w_status}

        result["source"] = "OpenAlex"
        result["paper"] = _normalize_openalex_work(w_data)

        if direction in ("citations", "both"):
            c_url = f"{OPENALEX_BASE}/works?filter=cites:{oa_id}&sort=cited_by_count:desc&per-page={limit}"
            cs, cd = _http_get_json(c_url)
            if cs == 200 and isinstance(cd, dict):
                result["cited_by"] = [_normalize_openalex_work(w) for w in cd.get("results") or []]

        if direction in ("references", "both"):
            ref_ids = [r.split("/")[-1] for r in (w_data.get("referenced_works") or [])[:limit]]
            if ref_ids:
                r_url = f"{OPENALEX_BASE}/works?filter=openalex:{'|'.join(ref_ids)}&per-page={limit}"
                rs, rd = _http_get_json(r_url)
                if rs == 200 and isinstance(rd, dict):
                    result["references"] = [_normalize_openalex_work(w) for w in rd.get("results") or []]
            else:
                result["references"] = []

    return result


def tool_get_paper_details(identifier: str) -> dict[str, Any]:
    ident = identifier.strip()
    # Normalize common prefixes
    if re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", ident):
        clean_id = re.sub(r"v\d+$", "", ident)
        ident = f"ARXIV:{clean_id}"
    elif ident.startswith("10.") and "/" in ident:
        ident = f"DOI:{ident}"

    fields = (
        "paperId,title,authors,year,publicationDate,venue,publicationVenue,"
        "publicationTypes,citationCount,influentialCitationCount,referenceCount,"
        "externalIds,url,openAccessPdf,abstract,tldr,fieldsOfStudy"
    )
    if not re.fullmatch(r"W\d+", ident):
        status, data = _http_get_json(
            f"{S2_BASE}/paper/{urllib.parse.quote(ident, safe=':')}?fields={fields}"
        )
        if status == 200 and isinstance(data, dict) and data.get("paperId"):
            return _normalize_s2_paper(data)

    # Fallback: if ARXIV, query arXiv directly
    if ident.upper().startswith("ARXIV:"):
        ax = ident[6:]
        res = tool_search_arxiv(f"id:{ax}", max_results=1)
        if res.get("papers"):
            return res["papers"][0]

    oa_id = _resolve_openalex_work_id(ident)
    if oa_id:
        os_, od = _http_get_json(f"{OPENALEX_BASE}/works/{oa_id}")
        if os_ == 200 and isinstance(od, dict):
            return _normalize_openalex_work(od)

    return {"error": f"Paper not found for identifier '{identifier}'"}


def tool_format_bibliography(papers: list[dict[str, Any]], style: str = "apa") -> dict[str, Any]:
    formatted = []
    for idx, paper in enumerate(papers, start=1):
        formatted.append(_format_single_citation(paper, style=style, index=idx))
    separator = "\n\n" if style.lower().strip() == "bibtex" else "\n"
    return {
        "style": style.lower().strip(),
        "count": len(formatted),
        "bibliography": separator.join(formatted),
    }


class _VisibleHTMLTextParser(HTMLParser):
    """Extract readable body text from academic HTML pages (skipping scripts/nav)."""

    _SKIP_TAGS = {"script", "style", "nav", "header", "footer", "noscript", "svg"}
    _BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "section", "article", "li", "tr", "div", "br"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
        elif t in self._BLOCK_TAGS and self._skip_depth == 0:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t in self._BLOCK_TAGS and self._skip_depth == 0:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        cleaned = [ln for ln in lines if ln]
        return "\n".join(cleaned)


def _extract_pdf_bytes_text(pdf_bytes: bytes, max_chars: int) -> tuple[str, int]:
    """Extract text from PDF bytes using pymupdf (fitz) or pypdf fallback."""
    if not pdf_bytes.lstrip().startswith(b"%PDF"):
        return "", 0
    try:
        import pymupdf  # type: ignore
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        pages_text: list[str] = []
        total = 0
        page_count = len(doc)
        for page in doc:
            txt = page.get_text("text") or ""
            pages_text.append(txt.strip())
            total += len(txt)
            if total >= max_chars + 2000:
                break
        doc.close()
        return "\n\n".join(p for p in pages_text if p), page_count
    except Exception:
        pass
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(io.BytesIO(pdf_bytes))
        pages_text = []
        total = 0
        page_count = len(reader.pages)
        for page in reader.pages:
            txt = page.extract_text() or ""
            pages_text.append(txt.strip())
            total += len(txt)
            if total >= max_chars + 2000:
                break
        return "\n\n".join(p for p in pages_text if p), page_count
    except Exception:
        return "", 0


def _detect_sections(text: str) -> list[str]:
    candidates = [
        "abstract", "introduction", "related work", "background",
        "methodology", "methods", "experimental", "experiments",
        "results", "evaluation", "discussion", "limitations", "conclusion",
    ]
    lower = text.lower()
    found: list[str] = []
    for sec in candidates:
        if re.search(rf"(?m)^(?:\d+\.?\s*)?{re.escape(sec)}\b", lower):
            found.append(sec)
    return found


def tool_get_paper_full_text(identifier: str, max_chars: int = 24000) -> dict[str, Any]:
    """Fetch open-access HTML/PDF full text for arXiv/DOI/OpenAlex/PMC papers or local PDF."""
    ident = identifier.strip()
    max_chars = max(2000, min(int(max_chars), 60000))

    # Allow explicit existing local PDF inspection when user supplies a file path
    local_path = Path(ident)
    if local_path.suffix.lower() == ".pdf" and local_path.is_file():
        pdf_bytes = local_path.read_bytes()[:MAX_FETCH_BYTES]
        txt, pages = _extract_pdf_bytes_text(pdf_bytes, max_chars)
        if txt:
            truncated = len(txt) > max_chars
            out_txt = txt[:max_chars]
            return {
                "identifier": ident,
                "source_url": str(local_path),
                "is_full_text": True,
                "format": "local_pdf",
                "page_count": pages,
                "char_count": len(out_txt),
                "truncated": truncated,
                "sections_detected": _detect_sections(out_txt),
                "text": out_txt,
            }
        return {"identifier": ident, "is_full_text": False, "reason": "Could not extract text from local PDF"}

    candidate_urls: list[tuple[str, str]] = []
    paper_meta: dict[str, Any] = {}
    clean_arxiv = None

    m_arx = re.match(r"^(?:https?://arxiv\.org/(?:abs|pdf|html)/|ARXIV:)?(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?$", ident, re.I)
    if m_arx:
        clean_arxiv = m_arx.group(1)
    else:
        paper_meta = tool_get_paper_details(ident)
        if not paper_meta.get("error"):
            clean_arxiv = paper_meta.get("arxiv_id")
            oa_pdf = paper_meta.get("open_access_pdf") or paper_meta.get("pdf_url")
            if oa_pdf:
                candidate_urls.append(("pdf", str(oa_pdf)))

    if clean_arxiv:
        # arXiv HTML preserves sections & math structure cleanly; PDF is reliable fallback
        candidate_urls.insert(0, ("html", f"https://arxiv.org/html/{clean_arxiv}"))
        candidate_urls.append(("pdf", f"https://arxiv.org/pdf/{clean_arxiv}"))

    # Deduplicate candidate URLs while keeping priority order
    seen_urls: set[str] = set()
    ordered_urls: list[tuple[str, str]] = []
    for kind, u in candidate_urls:
        if u and u not in seen_urls:
            seen_urls.add(u)
            ordered_urls.append((kind, u))

    if not ordered_urls and ident.lower().startswith(("http://", "https://")):
        ordered_urls.append(("auto", ident))

    for kind, url in ordered_urls:
        accept = "text/html,application/xhtml+xml" if kind == "html" else "application/pdf,text/html,*/*"
        status, body, final_url = _http_get_bytes(url, headers={"Accept": accept}, timeout=25)
        if status != 200 or not body:
            continue
        is_pdf = body.lstrip().startswith(b"%PDF") or final_url.lower().endswith(".pdf")
        if is_pdf:
            txt, pages = _extract_pdf_bytes_text(body, max_chars)
            if len(txt.strip()) >= 200:
                truncated = len(txt) > max_chars
                out_txt = txt[:max_chars]
                return {
                    "identifier": ident,
                    "title": paper_meta.get("title") or "",
                    "source_url": final_url,
                    "is_full_text": True,
                    "format": "pdf",
                    "page_count": pages,
                    "char_count": len(out_txt),
                    "truncated": truncated,
                    "sections_detected": _detect_sections(out_txt),
                    "text": out_txt,
                }
        else:
            parser = _VisibleHTMLTextParser()
            parser.feed(body.decode("utf-8", errors="replace"))
            txt = parser.get_text()
            if len(txt.strip()) >= 400:
                truncated = len(txt) > max_chars
                out_txt = txt[:max_chars]
                return {
                    "identifier": ident,
                    "title": paper_meta.get("title") or "",
                    "source_url": final_url,
                    "is_full_text": True,
                    "format": "html",
                    "char_count": len(out_txt),
                    "truncated": truncated,
                    "sections_detected": _detect_sections(out_txt),
                    "text": out_txt,
                }

    return {
        "identifier": ident,
        "title": paper_meta.get("title") or "",
        "is_full_text": False,
        "abstract_fallback": paper_meta.get("abstract") or "",
        "reason": "No open-access HTML or PDF full text available (paywalled or unreachable); use abstract_fallback only.",
    }


def tool_search_pubmed(
    query: str,
    max_results: int = 8,
    min_year: int | None = None,
) -> dict[str, Any]:
    """Search peer-reviewed biomedical literature via official NCBI PubMed E-utilities."""
    max_results = max(1, min(int(max_results), 20))
    term = query.strip()
    if min_year is not None:
        term = f"({term}) AND ({int(min_year)}:3000[dp])"

    esearch_params = urllib.parse.urlencode({
        "db": "pubmed",
        "term": term,
        "retmax": max_results,
        "retmode": "json",
        "sort": "relevance",
    })
    s_status, s_data = _http_get_json(f"{PUBMED_EUTILS_BASE}/esearch.fcgi?{esearch_params}")
    if s_status != 200 or not isinstance(s_data, dict):
        return {"error": f"PubMed ESearch failed with status {s_status}", "details": s_data}

    es_res = s_data.get("esearchresult") or {}
    id_list = es_res.get("idlist") or []
    total = int(es_res.get("count") or len(id_list) or 0)
    if not id_list:
        return {"source": "PubMed (NCBI E-utilities)", "query": query, "total": 0, "returned": 0, "papers": []}

    # Respect NCBI 3 req/s unauthenticated guideline
    time.sleep(0.35)
    efetch_params = urllib.parse.urlencode({
        "db": "pubmed",
        "id": ",".join(id_list),
        "retmode": "xml",
    })
    f_status, xml_text = _http_get(f"{PUBMED_EUTILS_BASE}/efetch.fcgi?{efetch_params}", headers={"Accept": "application/xml"})
    if f_status != 200:
        return {"error": f"PubMed EFetch failed with HTTP {f_status}", "details": xml_text[:400]}

    root = ET.fromstring(xml_text)
    papers = []
    for art in root.findall(".//PubmedArticle"):
        pmid = _clean_whitespace(art.findtext("./MedlineCitation/PMID", default=""))
        title = _clean_whitespace("".join(el.itertext()) if (el := art.find("./MedlineCitation/Article/ArticleTitle")) is not None else "")
        venue = _clean_whitespace(art.findtext("./MedlineCitation/Article/Journal/Title", default=""))
        year = _clean_whitespace(
            art.findtext("./MedlineCitation/Article/Journal/JournalIssue/PubDate/Year", default="")
            or art.findtext("./MedlineCitation/Article/Journal/JournalIssue/PubDate/MedlineDate", default="")[:4]
        )

        abstract_parts = []
        for ab_el in art.findall("./MedlineCitation/Article/Abstract/AbstractText"):
            lbl = ab_el.attrib.get("Label")
            txt = _clean_whitespace("".join(ab_el.itertext()))
            if txt:
                abstract_parts.append(f"{lbl}: {txt}" if lbl else txt)
        abstract = " ".join(abstract_parts)

        authors = []
        for au in art.findall("./MedlineCitation/Article/AuthorList/Author"):
            last = _clean_whitespace(au.findtext("LastName", default=""))
            fore = _clean_whitespace(au.findtext("ForeName", default=""))
            coll = _clean_whitespace(au.findtext("CollectiveName", default=""))
            if last:
                authors.append(f"{fore} {last}".strip())
            elif coll:
                authors.append(coll)

        doi = ""
        pmcid = ""
        for aid in art.findall("./PubmedData/ArticleIdList/ArticleId"):
            id_type = aid.attrib.get("IdType")
            val = _clean_whitespace(aid.text)
            if id_type == "doi" and val:
                doi = val
            elif id_type == "pmc" and val:
                pmcid = val

        pub_types = [_clean_whitespace(pt.text) for pt in art.findall("./MedlineCitation/Article/PublicationTypeList/PublicationType") if _clean_whitespace(pt.text)]
        oa_pdf = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/pdf/" if pmcid else None
        paper = {
            "pmid": pmid,
            "pmcid": pmcid or None,
            "doi": doi or None,
            "title": title,
            "authors": authors,
            "year": int(year) if year.isdigit() else year,
            "venue": venue,
            "peer_reviewed": True,
            "publication_types": pub_types,
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else (f"https://doi.org/{doi}" if doi else ""),
            "open_access_pdf": oa_pdf,
            "abstract": abstract,
            "source_api": "PubMed",
        }
        paper["bibtex"] = _to_bibtex(paper)
        papers.append(paper)

    return {
        "source": "PubMed (NCBI E-utilities)",
        "query": query,
        "total": total,
        "returned": len(papers),
        "papers": papers,
    }


def tool_search_clinical_trials(
    query: str,
    status: str | None = None,
    max_results: int = 8,
) -> dict[str, Any]:
    """Search ClinicalTrials.gov API v2 for registered clinical studies and outcomes."""
    max_results = max(1, min(int(max_results), 20))
    params: dict[str, Any] = {
        "query.term": query.strip(),
        "pageSize": max_results,
        "format": "json",
    }
    if status:
        params["filter.overallStatus"] = status.strip().upper()

    url = f"{CLINICALTRIALS_BASE}/studies?{urllib.parse.urlencode(params)}"
    http_status, data = _http_get_json(url)
    if http_status != 200 or not isinstance(data, dict):
        return {"error": f"ClinicalTrials.gov API returned status {http_status}", "details": data}

    studies = []
    for st in data.get("studies") or []:
        proto = st.get("protocolSection") or {}
        ident = proto.get("identificationModule") or {}
        st_mod = proto.get("statusModule") or {}
        des = proto.get("designModule") or {}
        cond_mod = proto.get("conditionsModule") or {}
        arms = proto.get("armsInterventionsModule") or {}
        desc = proto.get("descriptionModule") or {}

        nct_id = ident.get("nctId") or ""
        studies.append({
            "nct_id": nct_id,
            "title": ident.get("briefTitle") or ident.get("officialTitle") or "",
            "status": st_mod.get("overallStatus") or "",
            "phases": des.get("phases") or [],
            "study_type": des.get("studyType") or "",
            "enrollment": (des.get("enrollmentInfo") or {}).get("count"),
            "start_date": (st_mod.get("startDateStruct") or {}).get("date"),
            "completion_date": (st_mod.get("completionDateStruct") or {}).get("date"),
            "conditions": cond_mod.get("conditions") or [],
            "interventions": [iv.get("name") for iv in (arms.get("interventions") or []) if iv.get("name")][:8],
            "brief_summary": _clean_whitespace(desc.get("briefSummary")),
            "has_results": bool(st.get("hasResults")),
            "url": f"https://clinicaltrials.gov/study/{nct_id}" if nct_id else "",
        })

    return {
        "source": "ClinicalTrials.gov API v2",
        "query": query,
        "returned": len(studies),
        "studies": studies,
    }


def _check_single_doi(doi: str) -> dict[str, Any]:
    clean_doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi.strip(), flags=re.I)
    clean_doi = re.sub(r"^DOI:\s*", "", clean_doi, flags=re.I).strip()
    cr_status, cr_data = _http_get_json(f"{CROSSREF_BASE}/works/{urllib.parse.quote(clean_doi, safe='')}", timeout=12)
    msg = (cr_data.get("message") or {}) if cr_status == 200 and isinstance(cr_data, dict) else {}

    oa_status, oa_data = _http_get_json(f"{OPENALEX_BASE}/works/https://doi.org/{urllib.parse.quote(clean_doi)}", timeout=12)
    oa_ok = oa_status == 200 and isinstance(oa_data, dict) and bool(oa_data.get("id"))

    exists = (cr_status == 200 and bool(msg)) or oa_ok
    is_retracted = bool(oa_data.get("is_retracted")) if oa_ok else False
    retraction_notice = None

    for upd in msg.get("update-to") or []:
        u_type = str(upd.get("type") or "").lower()
        if "retract" in u_type or "withdraw" in u_type:
            is_retracted = True
            retraction_notice = upd
            break
    if str(msg.get("type") or "").lower() == "retraction-notice":
        is_retracted = True

    titles = msg.get("title") or []
    title = titles[0] if titles else (oa_data.get("title") if oa_ok else "")
    return {
        "doi": clean_doi,
        "exists": exists,
        "is_retracted": is_retracted,
        "retraction_notice": retraction_notice,
        "title": _clean_whitespace(title),
        "crossref_status": cr_status,
        "openalex_status": oa_status,
        "url": f"https://doi.org/{clean_doi}",
    }


def _check_single_url(url: str) -> dict[str, Any]:
    clean_url = url.strip()
    status, _, final_url = _http_get_bytes(clean_url, timeout=8, max_bytes=1024, method="HEAD")
    if status in (403, 405, 501, 0):
        get_status, _, get_final = _http_get_bytes(clean_url, timeout=8, max_bytes=2048, method="GET")
        if get_status != 0:
            status, final_url = get_status, get_final

    if 200 <= status < 400:
        verdict = "redirect_200" if final_url != clean_url else "verified_200"
    elif status in (401, 403, 429):
        verdict = "waf_403_manual_check"
    elif status == 0:
        verdict = "network_error"
    else:
        verdict = f"unreachable_{status}"

    return {
        "url": clean_url,
        "http_status": status,
        "final_url": final_url,
        "verification_status": verdict,
        "reachable": verdict in ("verified_200", "redirect_200"),
    }


def tool_verify_doi_and_retraction(
    dois: list[str] | None = None,
    urls: list[str] | None = None,
) -> dict[str, Any]:
    """Programmatically validate DOIs via Crossref/OpenAlex, check retractions, and probe URLs."""
    doi_list = [str(d).strip() for d in (dois or []) if str(d).strip()][:25]
    url_list = [str(u).strip() for u in (urls or []) if str(u).strip()][:25]

    doi_results = [_check_single_doi(d) for d in doi_list]
    url_results = [_check_single_url(u) for u in url_list]

    return {
        "doi_count": len(doi_results),
        "dois": doi_results,
        "retracted_dois": [r["doi"] for r in doi_results if r["is_retracted"]],
        "invalid_dois": [r["doi"] for r in doi_results if not r["exists"]],
        "url_count": len(url_results),
        "urls": url_results,
        "dead_urls": [r["url"] for r in url_results if not r["reachable"] and r["verification_status"] != "waf_403_manual_check"],
        "waf_manual_check_urls": [r["url"] for r in url_results if r["verification_status"] == "waf_403_manual_check"],
    }


# ---------------------------------------------------------------------------
# MCP Protocol Schema & Dispatch
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "search_arxiv",
        "description": (
            "Search arXiv preprints (computer science, AI/ML, physics, math, quantitative biology). "
            "Returns titles, authors, abstracts, dates, categories, PDF URLs, and BibTeX entries."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (keywords, author, or arXiv syntax like 'ti:transformer')"},
                "max_results": {"type": "integer", "description": "Number of papers to return (1-25, default 5)", "default": 5},
                "sort_by": {
                    "type": "string",
                    "enum": ["relevance", "lastUpdatedDate", "submittedDate"],
                    "description": "Sort order (default relevance)",
                    "default": "relevance",
                },
                "category": {"type": "string", "description": "Optional arXiv category filter, e.g. 'cs.AI', 'cs.LG', 'quant-ph'"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_papers",
        "description": (
            "Search peer-reviewed journals, conferences, and academic literature across all fields "
            "via Semantic Scholar (with automatic OpenAlex fallback). Returns citation counts, venues, "
            "DOIs, open-access PDFs, abstracts, and BibTeX."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Academic search query"},
                "limit": {"type": "integer", "description": "Max results (1-20, default 5)", "default": 5},
                "year": {"type": "string", "description": "Filter by year or range, e.g. '2024', '2023-', '2020-2025'"},
                "fields_of_study": {"type": "string", "description": "Comma-separated fields, e.g. 'Computer Science,Medicine'"},
                "min_citations": {"type": "integer", "description": "Minimum citation count to filter for influential papers"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_citation_graph",
        "description": (
            "Traverse the citation graph of a paper: find newer papers that cite it (forward citations) "
            "and foundational papers it cites (backward references). Accepts Semantic Scholar paper_id, "
            "'DOI:...', 'ARXIV:...', or OpenAlex 'W...' ID."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string", "description": "Paper identifier (Semantic Scholar ID, 'DOI:10....', 'ARXIV:2301....', or 'W...')"},
                "direction": {
                    "type": "string",
                    "enum": ["both", "citations", "references"],
                    "description": "'citations' = papers citing this work; 'references' = papers cited by it; 'both' = both",
                    "default": "both",
                },
                "limit": {"type": "integer", "description": "Max items per direction (1-25, default 10)", "default": 10},
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "get_paper_details",
        "description": (
            "Fetch full metadata, abstract, TL;DR, open-access PDF link, and BibTeX for a specific "
            "paper by DOI (e.g. '10.1038/...'), arXiv ID (e.g. '1706.03762'), or Semantic Scholar/OpenAlex ID."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "identifier": {"type": "string", "description": "DOI, arXiv ID, Semantic Scholar ID, or OpenAlex ID"},
            },
            "required": ["identifier"],
        },
    },
    {
        "name": "format_bibliography",
        "description": (
            "Generate a cleanly formatted bibliography from paper metadata objects in APA, IEEE, MLA, or BibTeX style."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "papers": {
                    "type": "array",
                    "description": "List of paper objects (must include title; authors, year, venue, doi, arxiv_id, url recommended)",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "authors": {"type": "array", "items": {"type": "string"}},
                            "year": {"type": ["integer", "string"]},
                            "venue": {"type": "string"},
                            "doi": {"type": "string"},
                            "arxiv_id": {"type": "string"},
                            "url": {"type": "string"},
                        },
                        "required": ["title"],
                    },
                },
                "style": {
                    "type": "string",
                    "enum": ["apa", "ieee", "mla", "bibtex"],
                    "description": "Citation style (default 'apa')",
                    "default": "apa",
                },
            },
            "required": ["papers"],
        },
    },
    {
        "name": "get_paper_full_text",
        "description": (
            "Fetch clean full-text sections from open-access HTML (arxiv.org/html), open-access PDFs "
            "(arXiv/OpenAlex/PMC), or a local PDF file path so findings come from methods/results rather than abstracts alone."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "identifier": {"type": "string", "description": "DOI, arXiv ID/URL, Semantic Scholar/OpenAlex ID, or local .pdf path"},
                "max_chars": {"type": "integer", "description": "Maximum characters to extract (2000-60000, default 24000)", "default": 24000},
            },
            "required": ["identifier"],
        },
    },
    {
        "name": "search_pubmed",
        "description": (
            "Search peer-reviewed biomedical and clinical studies via the official NCBI PubMed E-utilities API. "
            "Returns PMIDs, PMCIDs, DOIs, structured abstracts, publication types, and BibTeX entries."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Biomedical search query"},
                "max_results": {"type": "integer", "description": "Max articles (1-20, default 8)", "default": 8},
                "min_year": {"type": "integer", "description": "Optional earliest publication year filter (e.g. 2022)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_clinical_trials",
        "description": (
            "Search registered clinical studies and trial statuses on ClinicalTrials.gov API v2."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Condition, drug, intervention, or keyword query"},
                "status": {"type": "string", "description": "Optional overall status (e.g. COMPLETED, RECRUITING, ACTIVE_NOT_RECRUITING)"},
                "max_results": {"type": "integer", "description": "Max studies (1-20, default 8)", "default": 8},
            },
            "required": ["query"],
        },
    },
    {
        "name": "verify_doi_and_retraction",
        "description": (
            "Programmatically verify DOIs via Crossref and OpenAlex, check retraction flags/notices, "
            "and test HTTP reachability of cited URLs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dois": {"type": "array", "items": {"type": "string"}, "description": "List of DOIs to verify (max 25)"},
                "urls": {"type": "array", "items": {"type": "string"}, "description": "List of HTTP/HTTPS URLs to verify (max 25)"},
            },
        },
    },
]

TOOL_DISPATCH = {
    "search_arxiv": tool_search_arxiv,
    "search_papers": tool_search_papers,
    "get_citation_graph": tool_get_citation_graph,
    "get_paper_details": tool_get_paper_details,
    "format_bibliography": tool_format_bibliography,
    "get_paper_full_text": tool_get_paper_full_text,
    "search_pubmed": tool_search_pubmed,
    "search_clinical_trials": tool_search_clinical_trials,
    "verify_doi_and_retraction": tool_verify_doi_and_retraction,
}


def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    # Notifications have no id and expect no response
    if req_id is None:
        return None

    if method == "initialize":
        client_proto = params.get("protocolVersion") or "2024-11-05"
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "research-agent-academic",
                    "version": "2.0.0",
                },
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        fn = TOOL_DISPATCH.get(tool_name)
        if not fn:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            }
        try:
            output = fn(**arguments)
            is_err = isinstance(output, dict) and "error" in output and len(output) <= 4
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(output, indent=2, ensure_ascii=False)}],
                    "isError": bool(is_err),
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:
    _configure_stdio()
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            _send({
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            })
            continue

        resp = _handle_request(msg)
        if resp is not None:
            _send(resp)


if __name__ == "__main__":
    main()
