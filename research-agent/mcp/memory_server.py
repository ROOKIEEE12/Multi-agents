#!/usr/bin/env python3
"""
Research Agent Memory & Knowledge Base MCP Server (Zero-Dependency Stdio JSON-RPC 2.0)

Persists research sessions, findings, evaluated sources, bookmarks, and
cross-topic knowledge graph links in SQLite (with FTS5 full-text search)
plus readable Markdown report files under:
  ~/.gemini/antigravity/plugin_data/research-agent/

Tools exposed:
  - save_research_session : Create/update a research session (supports checkpointing)
  - list_research_sessions: List saved/in-progress sessions
  - load_research_session : Load full session state, findings, sources, and graph links
  - search_knowledge_base : Full-text BM25 search across past sessions, findings & sources
  - bookmark_source       : Bookmark and annotate a key source URL
  - list_bookmarks        : List/filter bookmarked sources
  - link_topics           : Connect two research sessions in the knowledge graph
"""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

def _configure_stdio() -> None:
    if hasattr(sys.stdin, "buffer"):
        sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n", write_through=True)
    if hasattr(sys.stderr, "buffer"):
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", newline="\n", write_through=True)


def _data_dir() -> Path:
    override = os.environ.get("RESEARCH_MEMORY_DIR")
    if override:
        base = Path(override).expanduser()
    else:
        base = Path.home() / ".gemini" / "antigravity" / "plugin_data" / "research-agent"
    base.mkdir(parents=True, exist_ok=True)
    (base / "reports").mkdir(parents=True, exist_ok=True)
    return base


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _slugify(text: str, max_len: int = 48) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return (cleaned[:max_len].strip("-")) or "research"


def _connect() -> sqlite3.Connection:
    db_path = _data_dir() / "memory.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    _init_schema(conn)
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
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

        CREATE TABLE IF NOT EXISTS findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            finding_index INTEGER NOT NULL,
            statement TEXT NOT NULL,
            details TEXT DEFAULT '',
            confidence TEXT DEFAULT '',
            supporting_urls_json TEXT DEFAULT '[]',
            contradicting_urls_json TEXT DEFAULT '[]',
            created_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS sources (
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

        CREATE TABLE IF NOT EXISTS session_sources (
            session_id TEXT NOT NULL,
            source_url TEXT NOT NULL,
            PRIMARY KEY (session_id, source_url),
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (source_url) REFERENCES sources(url) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS topic_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_session_id TEXT NOT NULL,
            to_session_id TEXT NOT NULL,
            relationship TEXT NOT NULL,
            note TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (from_session_id, to_session_id, relationship),
            FOREIGN KEY (from_session_id) REFERENCES sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (to_session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(
            entity_type,
            entity_id,
            session_id,
            title,
            body
        );
        """
    )
    # Additive, backward-compatible v2.0 schema columns
    sess_cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    if "verification_summary_json" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN verification_summary_json TEXT")
    src_cols = {r[1] for r in conn.execute("PRAGMA table_info(sources)").fetchall()}
    if "is_verified" not in src_cols:
        conn.execute("ALTER TABLE sources ADD COLUMN is_verified INTEGER DEFAULT 0")
    if "is_retracted" not in src_cols:
        conn.execute("ALTER TABLE sources ADD COLUMN is_retracted INTEGER DEFAULT 0")
    if "doi" not in src_cols:
        conn.execute("ALTER TABLE sources ADD COLUMN doi TEXT DEFAULT ''")
    conn.commit()


def _refresh_session_fts(conn: sqlite3.Connection, session_id: str) -> None:
    conn.execute("DELETE FROM kb_fts WHERE session_id = ?", (session_id,))
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not row:
        return
    tags = json.loads(row["tags_json"] or "[]")
    brief = row["research_brief_json"] or ""
    report = row["report_markdown"] or ""
    conn.execute(
        "INSERT INTO kb_fts (entity_type, entity_id, session_id, title, body) VALUES (?, ?, ?, ?, ?)",
        ("session", session_id, session_id, row["topic"], f"{' '.join(tags)}\n{brief}\n{report[:12000]}"),
    )
    findings = conn.execute("SELECT * FROM findings WHERE session_id = ?", (session_id,)).fetchall()
    for f in findings:
        conn.execute(
            "INSERT INTO kb_fts (entity_type, entity_id, session_id, title, body) VALUES (?, ?, ?, ?, ?)",
            ("finding", str(f["id"]), session_id, f["statement"], f"{f['confidence']} {f['details']}"),
        )


def _refresh_source_fts(conn: sqlite3.Connection, url: str) -> None:
    conn.execute("DELETE FROM kb_fts WHERE entity_type = 'source' AND entity_id = ?", (url,))
    row = conn.execute("SELECT * FROM sources WHERE url = ?", (url,)).fetchone()
    if not row:
        return
    tags = json.loads(row["tags_json"] or "[]")
    conn.execute(
        "INSERT INTO kb_fts (entity_type, entity_id, session_id, title, body) VALUES (?, ?, ?, ?, ?)",
        ("source", url, "", row["title"] or row["domain"] or url, f"{row['domain']} {row['author']} {' '.join(tags)} {row['notes']}"),
    )


def _extract_domain(url: str) -> str:
    m = re.match(r"https?://([^/]+)", url.strip(), re.I)
    if not m:
        return ""
    host = m.group(1).lower()
    return host[4:] if host.startswith("www.") else host


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def tool_save_research_session(
    topic: str,
    status: str = "completed",
    scope: str = "standard",
    mode: str = "auto",
    research_brief: dict[str, Any] | str | None = None,
    sub_questions: list[Any] | None = None,
    findings: list[dict[str, Any]] | None = None,
    sources: list[dict[str, Any]] | None = None,
    report_markdown: str | None = None,
    overall_confidence: str | None = None,
    tags: list[str] | None = None,
    session_id: str | None = None,
    verification_summary: dict[str, Any] | str | None = None,
) -> dict[str, Any]:
    if status not in {"planned", "in_progress", "completed"}:
        status = "completed"

    now = _now_iso()
    conn = _connect()
    try:
        if not session_id:
            date_prefix = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            session_id = f"{date_prefix}-{_slugify(topic)}"

        existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        created_at = existing["created_at"] if existing else now

        brief_json = (
            json.dumps(research_brief, ensure_ascii=False)
            if isinstance(research_brief, dict)
            else (research_brief if research_brief is not None else (existing["research_brief_json"] if existing else None))
        )
        sq_json = (
            json.dumps(sub_questions, ensure_ascii=False)
            if sub_questions is not None
            else (existing["sub_questions_json"] if existing else "[]")
        )
        tags_list = tags if tags is not None else (json.loads(existing["tags_json"]) if existing else [])
        tags_json = json.dumps([t.lower().strip() for t in tags_list if str(t).strip()], ensure_ascii=False)
        report_md = report_markdown if report_markdown is not None else (existing["report_markdown"] if existing else None)
        conf = overall_confidence if overall_confidence is not None else (existing["overall_confidence"] if existing else None)
        ver_json = (
            json.dumps(verification_summary, ensure_ascii=False)
            if isinstance(verification_summary, dict)
            else (verification_summary if verification_summary is not None else (existing["verification_summary_json"] if existing else None))
        )

        report_path = existing["report_path"] if existing else None
        if report_md:
            rpt_file = _data_dir() / "reports" / f"{session_id}.md"
            rpt_file.write_text(report_md, encoding="utf-8")
            report_path = str(rpt_file)

        conn.execute(
            """
            INSERT INTO sessions (
                id, topic, scope, mode, status, overall_confidence,
                research_brief_json, sub_questions_json, tags_json,
                report_markdown, report_path, verification_summary_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                topic = excluded.topic,
                scope = excluded.scope,
                mode = excluded.mode,
                status = excluded.status,
                overall_confidence = COALESCE(excluded.overall_confidence, sessions.overall_confidence),
                research_brief_json = COALESCE(excluded.research_brief_json, sessions.research_brief_json),
                sub_questions_json = COALESCE(excluded.sub_questions_json, sessions.sub_questions_json),
                tags_json = excluded.tags_json,
                report_markdown = COALESCE(excluded.report_markdown, sessions.report_markdown),
                report_path = COALESCE(excluded.report_path, sessions.report_path),
                verification_summary_json = COALESCE(excluded.verification_summary_json, sessions.verification_summary_json),
                updated_at = excluded.updated_at
            """,
            (
                session_id, topic, scope, mode, status, conf,
                brief_json, sq_json, tags_json,
                report_md, report_path, ver_json, created_at, now,
            ),
        )

        # Replace findings if provided
        if findings is not None:
            conn.execute("DELETE FROM findings WHERE session_id = ?", (session_id,))
            for idx, f in enumerate(findings, start=1):
                conn.execute(
                    """
                    INSERT INTO findings (
                        session_id, finding_index, statement, details, confidence,
                        supporting_urls_json, contradicting_urls_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        idx,
                        f.get("statement") or f.get("title") or f"Finding {idx}",
                        f.get("details") or f.get("summary") or "",
                        f.get("confidence") or "",
                        json.dumps(f.get("supporting_sources") or f.get("supporting_urls") or [], ensure_ascii=False),
                        json.dumps(f.get("contradicting_sources") or f.get("contradicting_urls") or [], ensure_ascii=False),
                        now,
                    ),
                )

        # Upsert sources while preserving existing bookmark/notes
        if sources is not None:
            for s in sources:
                url = (s.get("url") or s.get("source_url") or "").strip()
                if not url:
                    continue
                domain = s.get("domain") or s.get("source_domain") or _extract_domain(url)
                title = s.get("title") or s.get("name") or s.get("source_name") or domain or url
                scores_obj = s.get("scores")
                score_val = s.get("score")
                if score_val is None and isinstance(scores_obj, dict):
                    score_val = scores_obj.get("total")
                conn.execute(
                    """
                    INSERT INTO sources (
                        url, title, domain, author, pub_date, tier, score, scores_json,
                        bias_note, is_verified, is_retracted, doi,
                        bookmarked, notes, tags_json, first_seen_at, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', '[]', ?, ?)
                    ON CONFLICT(url) DO UPDATE SET
                        title = CASE WHEN excluded.title != '' THEN excluded.title ELSE sources.title END,
                        domain = CASE WHEN excluded.domain != '' THEN excluded.domain ELSE sources.domain END,
                        author = CASE WHEN excluded.author != '' THEN excluded.author ELSE sources.author END,
                        pub_date = CASE WHEN excluded.pub_date != '' THEN excluded.pub_date ELSE sources.pub_date END,
                        tier = CASE WHEN excluded.tier != '' THEN excluded.tier ELSE sources.tier END,
                        score = COALESCE(excluded.score, sources.score),
                        scores_json = COALESCE(excluded.scores_json, sources.scores_json),
                        bias_note = COALESCE(excluded.bias_note, sources.bias_note),
                        is_verified = MAX(COALESCE(sources.is_verified, 0), excluded.is_verified),
                        is_retracted = MAX(COALESCE(sources.is_retracted, 0), excluded.is_retracted),
                        doi = CASE WHEN excluded.doi != '' THEN excluded.doi ELSE sources.doi END,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (
                        url,
                        title,
                        domain,
                        s.get("author") or "",
                        s.get("date") or s.get("pub_date") or "",
                        s.get("tier") or "",
                        score_val,
                        json.dumps(scores_obj, ensure_ascii=False) if scores_obj is not None else None,
                        s.get("bias_note"),
                        1 if s.get("is_verified") else 0,
                        1 if s.get("is_retracted") else 0,
                        (s.get("doi") or "").strip(),
                        now,
                        now,
                    ),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO session_sources (session_id, source_url) VALUES (?, ?)",
                    (session_id, url),
                )
                _refresh_source_fts(conn, url)

        _refresh_session_fts(conn, session_id)

        # Auto-suggest related existing sessions (same tags or shared topic words)
        related = []
        stop = {"what", "when", "where", "which", "about", "research", "deep", "with", "from", "into", "their", "current", "state"}
        words = [w for w in re.findall(r"[a-zA-Z]{4,}", topic.lower()) if w not in stop]
        others = conn.execute(
            "SELECT id, topic, tags_json, updated_at FROM sessions WHERE id != ? ORDER BY updated_at DESC LIMIT 50",
            (session_id,),
        ).fetchall()
        cur_tags = set(json.loads(tags_json))
        for o in others:
            o_tags = set(json.loads(o["tags_json"] or "[]"))
            o_words = set(re.findall(r"[a-zA-Z]{4,}", o["topic"].lower())) - stop
            shared_tags = cur_tags & o_tags
            shared_words = set(words) & o_words
            if shared_tags or len(shared_words) >= 2:
                related.append({
                    "session_id": o["id"],
                    "topic": o["topic"],
                    "shared_tags": sorted(shared_tags),
                    "shared_keywords": sorted(shared_words)[:5],
                })

        conn.commit()
        f_count = conn.execute("SELECT COUNT(*) FROM findings WHERE session_id = ?", (session_id,)).fetchone()[0]
        s_count = conn.execute("SELECT COUNT(*) FROM session_sources WHERE session_id = ?", (session_id,)).fetchone()[0]

        return {
            "saved": True,
            "session_id": session_id,
            "topic": topic,
            "status": status,
            "findings_count": f_count,
            "sources_count": s_count,
            "report_path": report_path,
            "potentially_related_sessions": related[:5],
        }
    finally:
        conn.close()


def tool_list_research_sessions(
    status: str | None = None,
    tag: str | None = None,
    limit: int = 15,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 50))
    conn = _connect()
    try:
        sql = """
            SELECT s.id, s.topic, s.scope, s.mode, s.status, s.overall_confidence,
                   s.tags_json, s.report_path, s.created_at, s.updated_at,
                   (SELECT COUNT(*) FROM findings f WHERE f.session_id = s.id) AS findings_count,
                   (SELECT COUNT(*) FROM session_sources ss WHERE ss.session_id = s.id) AS sources_count
            FROM sessions s
        """
        clauses = []
        params: list[Any] = []
        if status:
            clauses.append("s.status = ?")
            params.append(status)
        if tag:
            clauses.append("LOWER(s.tags_json) LIKE ?")
            params.append(f"%{tag.lower().strip()}%")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY s.updated_at DESC LIMIT ?"
        params.append(limit)

        rows = conn.execute(sql, params).fetchall()
        sessions = []
        for r in rows:
            sessions.append({
                "session_id": r["id"],
                "topic": r["topic"],
                "scope": r["scope"],
                "mode": r["mode"],
                "status": r["status"],
                "overall_confidence": r["overall_confidence"],
                "tags": json.loads(r["tags_json"] or "[]"),
                "findings_count": r["findings_count"],
                "sources_count": r["sources_count"],
                "report_path": r["report_path"],
                "updated_at": r["updated_at"],
            })
        return {"count": len(sessions), "sessions": sessions}
    finally:
        conn.close()


def tool_load_research_session(session_id: str, include_report: bool = True) -> dict[str, Any]:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            # Allow convenient partial match on id or topic
            row = conn.execute(
                "SELECT * FROM sessions WHERE id LIKE ? OR LOWER(topic) LIKE ? ORDER BY updated_at DESC LIMIT 1",
                (f"%{session_id}%", f"%{session_id.lower()}%"),
            ).fetchone()
        if not row:
            return {"error": f"No research session found matching '{session_id}'"}

        sid = row["id"]
        findings = [
            {
                "finding_index": f["finding_index"],
                "statement": f["statement"],
                "confidence": f["confidence"],
                "details": f["details"],
                "supporting_sources": json.loads(f["supporting_urls_json"] or "[]"),
                "contradicting_sources": json.loads(f["contradicting_urls_json"] or "[]"),
            }
            for f in conn.execute(
                "SELECT * FROM findings WHERE session_id = ? ORDER BY finding_index ASC", (sid,)
            ).fetchall()
        ]
        sources = [
            {
                "url": s["url"],
                "title": s["title"],
                "domain": s["domain"],
                "tier": s["tier"],
                "score": s["score"],
                "pub_date": s["pub_date"],
                "is_verified": bool(s["is_verified"]) if "is_verified" in s.keys() else False,
                "is_retracted": bool(s["is_retracted"]) if "is_retracted" in s.keys() else False,
                "doi": s["doi"] if "doi" in s.keys() else "",
                "bookmarked": bool(s["bookmarked"]),
                "notes": s["notes"],
            }
            for s in conn.execute(
                """
                SELECT s.* FROM sources s
                JOIN session_sources ss ON ss.source_url = s.url
                WHERE ss.session_id = ?
                ORDER BY COALESCE(s.score, 0) DESC
                """,
                (sid,),
            ).fetchall()
        ]
        links_out = [
            dict(r)
            for r in conn.execute(
                """
                SELECT tl.to_session_id AS target_id, s.topic AS target_topic, tl.relationship, tl.note
                FROM topic_links tl
                JOIN sessions s ON s.id = tl.to_session_id
                WHERE tl.from_session_id = ?
                """,
                (sid,),
            ).fetchall()
        ]
        links_in = [
            dict(r)
            for r in conn.execute(
                """
                SELECT tl.from_session_id AS source_id, s.topic AS source_topic, tl.relationship, tl.note
                FROM topic_links tl
                JOIN sessions s ON s.id = tl.from_session_id
                WHERE tl.to_session_id = ?
                """,
                (sid,),
            ).fetchall()
        ]

        brief_val = row["research_brief_json"]
        try:
            if brief_val:
                brief_val = json.loads(brief_val)
        except Exception:
            pass

        ver_sum_val = row["verification_summary_json"] if "verification_summary_json" in row.keys() else None
        try:
            if ver_sum_val:
                ver_sum_val = json.loads(ver_sum_val)
        except Exception:
            pass

        result: dict[str, Any] = {
            "session_id": sid,
            "topic": row["topic"],
            "scope": row["scope"],
            "mode": row["mode"],
            "status": row["status"],
            "overall_confidence": row["overall_confidence"],
            "verification_summary": ver_sum_val,
            "tags": json.loads(row["tags_json"] or "[]"),
            "research_brief": brief_val,
            "sub_questions": json.loads(row["sub_questions_json"] or "[]"),
            "findings": findings,
            "sources": sources,
            "links_outgoing": links_out,
            "links_incoming": links_in,
            "report_path": row["report_path"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_report and row["report_markdown"]:
            result["report_markdown"] = row["report_markdown"]
        return result
    finally:
        conn.close()


def tool_search_knowledge_base(query: str, limit: int = 10) -> dict[str, Any]:
    limit = max(1, min(int(limit), 30))
    q = query.strip()
    if not q:
        return {"error": "Query cannot be empty"}

    conn = _connect()
    try:
        results = []
        # Sanitize FTS5 token characters so punctuation doesn't cause syntax errors
        tokens = re.findall(r"[a-zA-Z0-9_]+", q)
        fts_query = " OR ".join(f'"{t}"' for t in tokens) if tokens else ""

        if fts_query:
            try:
                rows = conn.execute(
                    """
                    SELECT entity_type, entity_id, session_id, title,
                           snippet(kb_fts, 4, '[', ']', '...', 24) AS snippet,
                           bm25(kb_fts) AS rank
                    FROM kb_fts
                    WHERE kb_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (fts_query, limit),
                ).fetchall()
                for r in rows:
                    results.append({
                        "type": r["entity_type"],
                        "id": r["entity_id"],
                        "session_id": r["session_id"] or None,
                        "title": r["title"],
                        "snippet": r["snippet"],
                    })
            except sqlite3.OperationalError:
                results = []

        if not results:
            like = f"%{q}%"
            for r in conn.execute(
                "SELECT id, topic, status, updated_at FROM sessions WHERE topic LIKE ? OR report_markdown LIKE ? LIMIT ?",
                (like, like, limit),
            ).fetchall():
                results.append({
                    "type": "session",
                    "id": r["id"],
                    "session_id": r["id"],
                    "title": r["topic"],
                    "snippet": f"status={r['status']}, updated={r['updated_at']}",
                })

        return {"query": query, "count": len(results), "matches": results}
    finally:
        conn.close()


def tool_bookmark_source(
    url: str,
    title: str | None = None,
    domain: str | None = None,
    tier: str | None = None,
    score: int | None = None,
    notes: str | None = None,
    tags: list[str] | None = None,
    bookmarked: bool = True,
) -> dict[str, Any]:
    clean_url = url.strip()
    if not clean_url:
        return {"error": "URL cannot be empty"}
    now = _now_iso()
    conn = _connect()
    try:
        existing = conn.execute("SELECT * FROM sources WHERE url = ?", (clean_url,)).fetchone()
        dom = domain or (existing["domain"] if existing else "") or _extract_domain(clean_url)
        ttl = title or (existing["title"] if existing else "") or dom or clean_url
        merged_notes = notes if notes is not None else (existing["notes"] if existing else "")
        merged_tags = json.dumps(tags, ensure_ascii=False) if tags is not None else (existing["tags_json"] if existing else "[]")

        conn.execute(
            """
            INSERT INTO sources (
                url, title, domain, tier, score, bookmarked, notes, tags_json, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                title = CASE WHEN excluded.title != '' THEN excluded.title ELSE sources.title END,
                domain = CASE WHEN excluded.domain != '' THEN excluded.domain ELSE sources.domain END,
                tier = COALESCE(NULLIF(excluded.tier, ''), sources.tier),
                score = COALESCE(excluded.score, sources.score),
                bookmarked = excluded.bookmarked,
                notes = excluded.notes,
                tags_json = excluded.tags_json,
                last_seen_at = excluded.last_seen_at
            """,
            (
                clean_url, ttl, dom, tier or "", score,
                1 if bookmarked else 0, merged_notes, merged_tags, now, now,
            ),
        )
        _refresh_source_fts(conn, clean_url)
        conn.commit()
        return {
            "url": clean_url,
            "title": ttl,
            "domain": dom,
            "bookmarked": bool(bookmarked),
            "notes": merged_notes,
            "tags": json.loads(merged_tags),
        }
    finally:
        conn.close()


def tool_list_bookmarks(query: str | None = None, limit: int = 25) -> dict[str, Any]:
    limit = max(1, min(int(limit), 100))
    conn = _connect()
    try:
        sql = "SELECT * FROM sources WHERE bookmarked = 1"
        params: list[Any] = []
        if query:
            like = f"%{query.strip()}%"
            sql += " AND (title LIKE ? OR domain LIKE ? OR notes LIKE ? OR tags_json LIKE ?)"
            params.extend([like, like, like, like])
        sql += " ORDER BY last_seen_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        items = [
            {
                "url": r["url"],
                "title": r["title"],
                "domain": r["domain"],
                "tier": r["tier"],
                "score": r["score"],
                "notes": r["notes"],
                "tags": json.loads(r["tags_json"] or "[]"),
                "last_seen_at": r["last_seen_at"],
            }
            for r in rows
        ]
        return {"count": len(items), "bookmarks": items}
    finally:
        conn.close()


def tool_link_topics(
    from_session_id: str,
    to_session_id: str,
    relationship: str = "related_to",
    note: str = "",
) -> dict[str, Any]:
    valid_rels = {"builds_on", "contradicts", "related_to", "drills_down_into"}
    if relationship not in valid_rels:
        relationship = "related_to"
    now = _now_iso()
    conn = _connect()
    try:
        a = conn.execute("SELECT id, topic FROM sessions WHERE id = ?", (from_session_id,)).fetchone()
        b = conn.execute("SELECT id, topic FROM sessions WHERE id = ?", (to_session_id,)).fetchone()
        if not a or not b:
            return {"error": f"Both sessions must exist. Found from={bool(a)}, to={bool(b)}"}
        conn.execute(
            """
            INSERT INTO topic_links (from_session_id, to_session_id, relationship, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(from_session_id, to_session_id, relationship) DO UPDATE SET
                note = excluded.note
            """,
            (from_session_id, to_session_id, relationship, note, now),
        )
        conn.commit()
        return {
            "linked": True,
            "from": {"session_id": a["id"], "topic": a["topic"]},
            "relationship": relationship,
            "to": {"session_id": b["id"], "topic": b["topic"]},
            "note": note,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# MCP Protocol Schema & Dispatch
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "save_research_session",
        "description": (
            "Persist a research session (status: 'planned', 'in_progress', or 'completed'), "
            "including its brief, sub-questions, evaluated findings, sources, and final markdown report. "
            "Also writes a readable .md report and returns potentially related past sessions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Research topic or question"},
                "status": {"type": "string", "enum": ["planned", "in_progress", "completed"], "default": "completed"},
                "scope": {"type": "string", "default": "standard"},
                "mode": {"type": "string", "default": "auto"},
                "research_brief": {"type": ["object", "string"], "description": "Research Brief metadata"},
                "sub_questions": {"type": "array", "items": {"type": ["string", "object"]}},
                "findings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "statement": {"type": "string"},
                            "confidence": {"type": "string"},
                            "details": {"type": "string"},
                            "supporting_sources": {"type": "array", "items": {"type": "string"}},
                            "contradicting_sources": {"type": "array", "items": {"type": "string"}},
                        },
                    },
                },
                "sources": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string"},
                            "title": {"type": "string"},
                            "domain": {"type": "string"},
                            "author": {"type": "string"},
                            "date": {"type": "string"},
                            "tier": {"type": "string"},
                            "score": {"type": "integer"},
                            "scores": {"type": "object"},
                            "bias_note": {"type": ["string", "null"]},
                            "is_verified": {"type": "boolean"},
                            "is_retracted": {"type": "boolean"},
                            "doi": {"type": "string"},
                        },
                    },
                },
                "report_markdown": {"type": "string"},
                "overall_confidence": {"type": "string"},
                "verification_summary": {"type": "object"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "session_id": {"type": "string", "description": "Pass existing session_id to update/resume a session"},
            },
            "required": ["topic"],
        },
    },
    {
        "name": "list_research_sessions",
        "description": "List saved and in-progress research sessions from the persistent knowledge base.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["planned", "in_progress", "completed"]},
                "tag": {"type": "string"},
                "limit": {"type": "integer", "default": 15},
            },
        },
    },
    {
        "name": "load_research_session",
        "description": (
            "Load a saved research session by session_id or partial topic match. Returns brief, "
            "sub-questions, numbered findings (for interactive drill-down), sources, and graph links."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Exact session_id or topic substring"},
                "include_report": {"type": "boolean", "default": True},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "search_knowledge_base",
        "description": (
            "Full-text BM25 search across all past research sessions, findings, and annotated sources. "
            "Use before starting new research to check what is already known."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "bookmark_source",
        "description": "Bookmark (or unbookmark) a key source URL with personal notes and tags.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "title": {"type": "string"},
                "domain": {"type": "string"},
                "tier": {"type": "string"},
                "score": {"type": "integer"},
                "notes": {"type": "string", "description": "User annotation or why this source matters"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "bookmarked": {"type": "boolean", "default": True},
            },
            "required": ["url"],
        },
    },
    {
        "name": "list_bookmarks",
        "description": "List or filter bookmarked sources and annotations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 25},
            },
        },
    },
    {
        "name": "link_topics",
        "description": (
            "Connect two research sessions in the personal knowledge graph "
            "(relationships: 'builds_on', 'contradicts', 'related_to', 'drills_down_into')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "from_session_id": {"type": "string"},
                "to_session_id": {"type": "string"},
                "relationship": {
                    "type": "string",
                    "enum": ["builds_on", "contradicts", "related_to", "drills_down_into"],
                    "default": "related_to",
                },
                "note": {"type": "string"},
            },
            "required": ["from_session_id", "to_session_id"],
        },
    },
]

TOOL_DISPATCH = {
    "save_research_session": tool_save_research_session,
    "list_research_sessions": tool_list_research_sessions,
    "load_research_session": tool_load_research_session,
    "search_knowledge_base": tool_search_knowledge_base,
    "bookmark_source": tool_bookmark_source,
    "list_bookmarks": tool_list_bookmarks,
    "link_topics": tool_link_topics,
}


def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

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
                "serverInfo": {"name": "research-agent-memory", "version": "2.0.0"},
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
            is_err = isinstance(output, dict) and "error" in output and len(output) <= 2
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
