#!/usr/bin/env python3
"""Unit and integration tests for Research Agent v2.0 upgrades."""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "mcp"))
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

import academic_server as acad  # noqa: E402
import memory_server as mem  # noqa: E402
import verify_research as ver  # noqa: E402


class TestAcademicV2Tools(unittest.TestCase):
    def test_mcp_initialize_and_tools_list(self) -> None:
        init_resp = acad._handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], "2.0.0")

        list_resp = acad._handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = {t["name"] for t in list_resp["result"]["tools"]}
        expected = {
            "search_arxiv",
            "search_papers",
            "get_citation_graph",
            "get_paper_details",
            "format_bibliography",
            "get_paper_full_text",
            "search_pubmed",
            "search_clinical_trials",
            "verify_doi_and_retraction",
        }
        self.assertEqual(names, expected)

        unk = acad._handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "bogus"}})
        self.assertEqual(unk["error"]["code"], -32601)

    def test_invalid_url_scheme_rejected(self) -> None:
        status, body, _ = acad._http_get_bytes("file:///etc/passwd")
        self.assertEqual(status, 400)
        self.assertIn(b"Unsupported", body)

    def test_html_parser_and_sections(self) -> None:
        sample_html = """
        <html><head><style>.x{color:red}</style><script>alert(1)</script></head>
        <body>
          <nav>Home | Menu</nav>
          <h1>Abstract</h1><p>We evaluate deterministic verification.</p>
          <h2>2. Methodology</h2><p>Cohort size was 142 patients over 12 weeks.</p>
          <h2>3. Results</h2><p>Accuracy improved from 71.0% to 94.2%.</p>
          <h2>4. Limitations</h2><p>Limited to English corpora.</p>
        </body></html>
        """
        p = acad._VisibleHTMLTextParser()
        p.feed(sample_html)
        txt = p.get_text()
        self.assertNotIn("alert(1)", txt)
        self.assertNotIn("Home | Menu", txt)
        self.assertIn("Cohort size was 142 patients", txt)
        secs = acad._detect_sections(txt)
        self.assertIn("abstract", secs)
        self.assertIn("methodology", secs)
        self.assertIn("results", secs)
        self.assertIn("limitations", secs)

    def test_pubmed_xml_parsing_mocked(self) -> None:
        esearch_json = {"esearchresult": {"count": "1", "idlist": ["12345678"]}}
        pubmed_xml = """<?xml version="1.0"?>
        <PubmedArticleSet>
          <PubmedArticle>
            <MedlineCitation>
              <PMID>12345678</PMID>
              <Article>
                <Journal>
                  <JournalIssue><PubDate><Year>2025</Year></PubDate></JournalIssue>
                  <Title>The Lancet Digital Health</Title>
                </Journal>
                <ArticleTitle>Randomized Evaluation of Clinical AI Triage</ArticleTitle>
                <Abstract>
                  <AbstractText Label="METHODS">Multicenter RCT with 450 participants.</AbstractText>
                  <AbstractText Label="RESULTS">Sensitivity reached 91.5%.</AbstractText>
                </Abstract>
                <AuthorList>
                  <Author><LastName>Patel</LastName><ForeName>Asha</ForeName></Author>
                </AuthorList>
                <PublicationTypeList>
                  <PublicationType>Randomized Controlled Trial</PublicationType>
                </PublicationTypeList>
              </Article>
            </MedlineCitation>
            <PubmedData>
              <ArticleIdList>
                <ArticleId IdType="doi">10.1016/s2589-7500(25)00001-1</ArticleId>
                <ArticleId IdType="pmc">PMC9988776</ArticleId>
              </ArticleIdList>
            </PubmedData>
          </PubmedArticle>
        </PubmedArticleSet>"""

        with mock.patch.object(acad, "_http_get_json", return_value=(200, esearch_json)), \
             mock.patch.object(acad, "_http_get", return_value=(200, pubmed_xml)), \
             mock.patch.object(acad.time, "sleep", return_value=None):
            res = acad.tool_search_pubmed("clinical AI triage", max_results=5, min_year=2024)

        self.assertEqual(res["returned"], 1)
        paper = res["papers"][0]
        self.assertEqual(paper["pmid"], "12345678")
        self.assertEqual(paper["pmcid"], "PMC9988776")
        self.assertEqual(paper["year"], 2025)
        self.assertTrue(paper["peer_reviewed"])
        self.assertIn("METHODS: Multicenter RCT", paper["abstract"])
        self.assertEqual(paper["open_access_pdf"], "https://pmc.ncbi.nlm.nih.gov/articles/PMC9988776/pdf/")

    def test_clinical_trials_parsing_mocked(self) -> None:
        ct_json = {
            "studies": [
                {
                    "hasResults": True,
                    "protocolSection": {
                        "identificationModule": {"nctId": "NCT05551234", "briefTitle": "Trial X"},
                        "statusModule": {"overallStatus": "COMPLETED", "startDateStruct": {"date": "2024-01-10"}},
                        "designModule": {"phases": ["PHASE3"], "studyType": "INTERVENTIONAL", "enrollmentInfo": {"count": 320}},
                        "conditionsModule": {"conditions": ["Type 2 Diabetes"]},
                        "armsInterventionsModule": {"interventions": [{"name": "Drug A"}]},
                        "descriptionModule": {"briefSummary": "Double-blind study."},
                    },
                }
            ]
        }
        with mock.patch.object(acad, "_http_get_json", return_value=(200, ct_json)):
            res = acad.tool_search_clinical_trials("diabetes", status="completed")
        self.assertEqual(res["returned"], 1)
        st = res["studies"][0]
        self.assertEqual(st["nct_id"], "NCT05551234")
        self.assertTrue(st["has_results"])
        self.assertEqual(st["enrollment"], 320)

    def test_verify_doi_and_retraction_mocked(self) -> None:
        def fake_json(url: str, **kwargs):
            if "crossref.org/works/10.1000%2Fretracted" in url:
                return 200, {"message": {"title": ["Bad Paper"], "update-to": [{"type": "retraction", "DOI": "10.1000/notice"}]}}
            if "openalex.org/works/https://doi.org/10.1000/retracted" in url:
                return 200, {"id": "https://openalex.org/W1", "is_retracted": True, "title": "Bad Paper"}
            if "crossref.org/works/10.9999%2Fmissing" in url:
                return 404, {"error": "not found"}
            if "openalex.org" in url:
                return 404, {"error": "not found"}
            return 200, {}

        def fake_bytes(url: str, **kwargs):
            if "good.example" in url:
                return 200, b"ok", url
            if "waf.example" in url:
                return 403, b"blocked", url
            if "dead.example" in url:
                return 404, b"missing", url
            return 0, b"timeout", url

        with mock.patch.object(acad, "_http_get_json", side_effect=fake_json), \
             mock.patch.object(acad, "_http_get_bytes", side_effect=fake_bytes):
            out = acad.tool_verify_doi_and_retraction(
                dois=["10.1000/retracted", "10.9999/missing"],
                urls=["https://good.example/a", "https://waf.example/b", "https://dead.example/c"],
            )
        self.assertEqual(out["retracted_dois"], ["10.1000/retracted"])
        self.assertEqual(out["invalid_dois"], ["10.9999/missing"])
        self.assertEqual(out["dead_urls"], ["https://dead.example/c"])
        self.assertEqual(out["waf_manual_check_urls"], ["https://waf.example/b"])

    def test_full_text_paywalled_fallback_mocked(self) -> None:
        fake_meta = {"title": "Paywalled Paper", "abstract": "Only abstract here.", "open_access_pdf": None, "arxiv_id": None}
        with mock.patch.object(acad, "tool_get_paper_details", return_value=fake_meta):
            res = acad.tool_get_paper_full_text("10.1109/fake.123")
        self.assertFalse(res["is_full_text"])
        self.assertEqual(res["abstract_fallback"], "Only abstract here.")


class TestDeterministicVerifier(unittest.TestCase):
    def test_domain_authority_tiers(self) -> None:
        self.assertEqual(ver.score_authority_by_domain("https://ieeexplore.ieee.org/document/123")[0], 3)
        self.assertEqual(ver.score_authority_by_domain("https://arxiv.org/abs/2409.12186", is_peer_reviewed=False)[0], 2)
        self.assertEqual(ver.score_authority_by_domain("https://arxiv.org/abs/2409.12186", is_peer_reviewed=True)[0], 3)
        self.assertEqual(ver.score_authority_by_domain("https://www.reuters.com/tech/1")[0], 2)
        self.assertEqual(ver.score_authority_by_domain("https://techcrunch.com/post")[0], 1)
        self.assertEqual(ver.score_authority_by_domain("https://www.reddit.com/r/MachineLearning")[0], 0)
        self.assertIsNone(ver.score_authority_by_domain("https://some-unknown-site.io/abc")[0])

    def test_recency_decay_by_domain_speed(self) -> None:
        now = dt.datetime(2026, 11, 30, tzinfo=dt.timezone.utc)
        self.assertEqual(ver.score_recency("2026-09-01", "fast", now_dt=now), (3, False))
        self.assertEqual(ver.score_recency("2023-01-01", "fast", now_dt=now), (0, True))
        self.assertEqual(ver.score_recency("2023-01-01", "slow", now_dt=now), (3, False))
        self.assertEqual(ver.score_recency("unknown", "moderate", now_dt=now), (1, True))

    def test_quote_grounding(self) -> None:
        corpus = "Field trials across 120 engineers showed a 26.08% lift in completed tasks."
        self.assertTrue(ver.check_quote_grounding("26.08% lift in completed tasks", corpus))
        self.assertTrue(ver.check_quote_grounding("26.08% across 120 engineers", corpus))
        self.assertFalse(ver.check_quote_grounding("89.5% faster deployment", corpus))

    def test_verify_search_payload_offline(self) -> None:
        payload = [{
            "sub_question": "What accuracy?",
            "findings": [{
                "source_url": "https://arxiv.org/abs/2501.00001",
                "source_domain": "arxiv.org",
                "claim": "Test finding",
                "date": "2026-06-01",
                "source_type": "academic_preprint",
                "paper_metadata": {"doi": "10.48550/arxiv.2501.00001"},
            }],
        }]
        res = ver.verify_search_payload(payload, domain_speed="fast", verify_network=False)
        self.assertEqual(res["total_sources_audited"], 1)
        row = res["deterministic_sources"][0]
        self.assertEqual(row["deterministic_authority"], 2)
        self.assertEqual(row["deterministic_recency"], 3)


class TestMemoryMigrationBackwardCompatibility(unittest.TestCase):
    def test_additive_v2_migration_preserves_v1_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.environ.get("RESEARCH_MEMORY_DIR")
            os.environ["RESEARCH_MEMORY_DIR"] = tmp
            try:
                db_path = Path(tmp) / "memory.db"
                conn = sqlite3.connect(str(db_path))
                # Create legacy v1 schema WITHOUT v2 columns
                conn.executescript("""
                    CREATE TABLE sessions (
                        id TEXT PRIMARY KEY,
                        topic TEXT NOT NULL,
                        scope TEXT DEFAULT 'standard',
                        mode TEXT DEFAULT 'auto',
                        status TEXT DEFAULT 'completed',
                        overall_confidence TEXT,
                        research_brief_json TEXT,
                        sub_questions_json TEXT,
                        tags_json TEXT DEFAULT '[]',
                        report_markdown TEXT,
                        report_path TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE findings (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        finding_index INTEGER NOT NULL,
                        statement TEXT NOT NULL,
                        details TEXT DEFAULT '',
                        confidence TEXT DEFAULT '',
                        supporting_urls_json TEXT DEFAULT '[]',
                        contradicting_urls_json TEXT DEFAULT '[]',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE sources (
                        url TEXT PRIMARY KEY,
                        title TEXT DEFAULT '',
                        domain TEXT DEFAULT '',
                        author TEXT DEFAULT '',
                        pub_date TEXT DEFAULT '',
                        tier TEXT DEFAULT '',
                        score INTEGER,
                        scores_json TEXT,
                        bias_note TEXT,
                        bookmarked INTEGER DEFAULT 0,
                        notes TEXT DEFAULT '',
                        tags_json TEXT DEFAULT '[]',
                        first_seen_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL
                    );
                    CREATE TABLE session_sources (
                        session_id TEXT NOT NULL,
                        source_url TEXT NOT NULL,
                        PRIMARY KEY (session_id, source_url)
                    );
                    CREATE TABLE topic_links (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        from_session_id TEXT NOT NULL,
                        to_session_id TEXT NOT NULL,
                        relationship TEXT NOT NULL,
                        note TEXT DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    CREATE VIRTUAL TABLE kb_fts USING fts5(entity_type, entity_id, session_id, title, body);
                    INSERT INTO sessions (id, topic, created_at, updated_at) VALUES ('v1-sess', 'Legacy Topic', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
                    INSERT INTO sources (url, title, bookmarked, notes, first_seen_at, last_seen_at) VALUES ('https://ieee.org/x', 'Keep Me', 1, 'Important note', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
                """)
                conn.commit()
                conn.close()

                # Now save a new v2 session and inspect legacy + new records
                saved = mem.tool_save_research_session(
                    topic="Verified v2 Study",
                    verification_summary={"verified_urls": 1, "dead_urls": 0},
                    sources=[{
                        "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
                        "title": "Clinical Trial",
                        "score": 16,
                        "is_verified": True,
                        "is_retracted": False,
                        "doi": "10.1000/clinical",
                    }],
                )
                self.assertTrue(saved["saved"])
                loaded_v2 = mem.tool_load_research_session(saved["session_id"])
                self.assertEqual(loaded_v2["verification_summary"]["verified_urls"], 1)
                self.assertEqual(loaded_v2["sources"][0]["doi"], "10.1000/clinical")
                self.assertEqual(loaded_v2["sources"][0]["is_verified"], 1)

                # Confirm legacy v1 session + bookmark note were NOT disturbed
                loaded_v1 = mem.tool_load_research_session("v1-sess")
                self.assertEqual(loaded_v1["topic"], "Legacy Topic")
                bms = mem.tool_list_bookmarks()
                self.assertEqual(bms["bookmarks"][0]["notes"], "Important note")
            finally:
                if old_env is None:
                    os.environ.pop("RESEARCH_MEMORY_DIR", None)
                else:
                    os.environ["RESEARCH_MEMORY_DIR"] = old_env


if __name__ == "__main__":
    unittest.main()
