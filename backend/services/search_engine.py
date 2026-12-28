from __future__ import annotations

import html
import json
import re
import sqlite3
import time
from typing import Any

from rapidfuzz import fuzz

from backend.models.schemas import SearchResponse, SearchResultItem


def _tokenize_query(query: str) -> list[str]:
    # Extract word tokens (supports Devanagari, ASCII, numbers)
    tokens = re.findall(r"[\w\u0900-\u097F]+", query, flags=re.UNICODE)
    return [t for t in tokens if t]


def _build_fts_or_query(tokens: list[str], prefix: bool = True) -> str:
    parts = []
    for tok in tokens:
        safe_tok = tok.replace('"', "")
        if not safe_tok:
            continue
        if prefix and len(safe_tok) >= 2:
            parts.append(f'"{safe_tok}"*')
        else:
            parts.append(f'"{safe_tok}"')
    return " OR ".join(parts)


def _build_fts_and_query(tokens: list[str], prefix: bool = True) -> str:
    parts = []
    for tok in tokens:
        safe_tok = tok.replace('"', "")
        if not safe_tok:
            continue
        if prefix and len(safe_tok) >= 2:
            parts.append(f'"{safe_tok}"*')
        else:
            parts.append(f'"{safe_tok}"')
    return " AND ".join(parts)


def _make_highlighted_snippet(text: str, query: str, tokens: list[str], max_len: int = 240) -> str:
    if not text:
        return ""
    clean_text = re.sub(r"\s+", " ", text).strip()
    if not clean_text:
        return ""

    # Find best anchor position (prefer exact phrase, then first token)
    idx = -1
    lower_text = clean_text.lower()
    q_clean = query.strip().lower()
    if q_clean:
        idx = lower_text.find(q_clean)
    if idx == -1:
        for tok in tokens:
            pos = lower_text.find(tok.lower())
            if pos != -1:
                idx = pos
                break

    if idx == -1:
        excerpt = clean_text[:max_len]
        if len(clean_text) > max_len:
            excerpt += "..."
    else:
        start = max(0, idx - 70)
        end = min(len(clean_text), idx + max_len - 70)
        excerpt = clean_text[start:end]
        if start > 0:
            excerpt = "..." + excerpt
        if end < len(clean_text):
            excerpt = excerpt + "..."

    escaped = html.escape(excerpt)
    # Highlight phrase or tokens safely
    terms = sorted(set(([query.strip()] if len(query.strip()) >= 2 else []) + tokens), key=len, reverse=True)
    terms = [t for t in terms if len(t) >= 2]
    if not terms:
        return escaped

    pattern = re.compile("(" + "|".join(re.escape(html.escape(t)) for t in terms) + ")", re.IGNORECASE)
    return pattern.sub(r'<mark class="ps-highlight">\1</mark>', escaped)


def search_pages(
    conn: sqlite3.Connection,
    *,
    query: str,
    project_id: str | None = None,
    batch_id: str | None = None,
    doc_type: str | None = None,
    status: str | None = None,
    limit: int = 40,
    offset: int = 0,
) -> SearchResponse:
    t0 = time.perf_counter()
    raw_query = query.strip()

    if not raw_query:
        return SearchResponse(
            query="",
            total=0,
            limit=limit,
            offset=offset,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            results=[],
        )

    tokens = _tokenize_query(raw_query)
    q_lower = raw_query.lower()

    # Build strict scope filter (never cross project boundary when project_id is provided)
    where_clauses: list[str] = []
    scope_params: list[Any] = []
    if project_id:
        where_clauses.append("p.project_id = ?")
        scope_params.append(project_id)
    if batch_id:
        where_clauses.append("p.batch_id = ?")
        scope_params.append(batch_id)
    if doc_type and doc_type != "all":
        where_clauses.append("COALESCE(NULLIF(p.doc_type, 'other'), d.doc_type) = ?")
        scope_params.append(doc_type)
    if status and status != "all":
        if status == "needs_review":
            where_clauses.append("d.needs_review = 1")
        else:
            where_clauses.append("d.status = ?")
            scope_params.append(status)

    scope_sql = (" AND " + " AND ".join(where_clauses)) if where_clauses else ""

    candidates: dict[str, dict[str, Any]] = {}

    # 1) FTS5 primary candidate retrieval (AND first, then OR prefix)
    if tokens:
        fts_queries = []
        and_q = _build_fts_and_query(tokens, prefix=True)
        or_q = _build_fts_or_query(tokens, prefix=True)
        if and_q:
            fts_queries.append((and_q, 1.35))
        if or_q and or_q != and_q:
            fts_queries.append((or_q, 1.0))

        for fts_expr, tier_mult in fts_queries:
            sql = f"""
                SELECT
                    p.id AS page_id,
                    p.document_id,
                    p.project_id,
                    pr.name AS project_name,
                    p.batch_id,
                    b.name AS batch_name,
                    d.original_filename,
                    COALESCE(NULLIF(p.doc_type, 'other'), d.doc_type) AS doc_type,
                    d.page_count AS total_pages,
                    p.page_number,
                    p.sequence_number,
                    p.sequence_code,
                    COALESCE(NULLIF(p.source_timestamp, ''), d.source_timestamp, '') AS source_timestamp,
                    p.quality_flags,
                    COALESCE(o.effective_text, '') AS effective_text,
                    COALESCE(o.avg_confidence, 0.0) AS avg_confidence,
                    bm25(pages_fts, 2.0, 3.0, 1.0) AS bm25_rank
                FROM pages_fts
                JOIN pages p ON p.id = pages_fts.page_id
                JOIN documents d ON d.id = p.document_id
                JOIN projects pr ON pr.id = p.project_id
                JOIN batches b ON b.id = p.batch_id
                LEFT JOIN ocr_results o ON o.page_id = p.id
                WHERE pages_fts MATCH ? {scope_sql}
                ORDER BY bm25_rank ASC
                LIMIT 250
            """
            try:
                rows = conn.execute(sql, [fts_expr, *scope_params]).fetchall()
            except sqlite3.OperationalError:
                rows = []

            for r in rows:
                pid = r["page_id"]
                bm25_pos = abs(float(r["bm25_rank"] or 0.0))
                base = min(45.0, 18.0 + bm25_pos * 4.5) * tier_mult
                if pid not in candidates:
                    candidates[pid] = dict(r)
                    candidates[pid]["_fts_score"] = base
                    candidates[pid]["_reasons"] = ["keyword_match"]
                else:
                    candidates[pid]["_fts_score"] = max(candidates[pid]["_fts_score"], base)

    # 2) Entity table lookup (boosts exact/prefix entity values such as admission numbers, names, DOB)
    ent_sql = f"""
        SELECT
            e.page_id,
            e.field_name,
            e.original_value,
            e.normalized_value
        FROM entities e
        JOIN pages p ON p.id = e.page_id
        JOIN documents d ON d.id = p.document_id
        WHERE (e.normalized_value LIKE ? OR e.original_value LIKE ?) {scope_sql}
        LIMIT 200
    """
    like_pat = f"%{q_lower}%"
    ent_rows = conn.execute(ent_sql, [like_pat, like_pat, *scope_params]).fetchall()
    matched_entities_by_page: dict[str, list[str]] = {}
    for er in ent_rows:
        pid = er["page_id"]
        label = f"{er['field_name'].replace('_', ' ')}: {er['original_value']}"
        matched_entities_by_page.setdefault(pid, []).append(label)

    # Fetch any entity-matched pages not already in FTS candidates
    missing_pids = [pid for pid in matched_entities_by_page if pid not in candidates]
    if missing_pids:
        placeholders = ",".join("?" for _ in missing_pids)
        extra_sql = f"""
            SELECT
                p.id AS page_id,
                p.document_id,
                p.project_id,
                pr.name AS project_name,
                p.batch_id,
                b.name AS batch_name,
                d.original_filename,
                COALESCE(NULLIF(p.doc_type, 'other'), d.doc_type) AS doc_type,
                d.page_count AS total_pages,
                p.page_number,
                p.sequence_number,
                p.sequence_code,
                COALESCE(NULLIF(p.source_timestamp, ''), d.source_timestamp, '') AS source_timestamp,
                p.quality_flags,
                COALESCE(o.effective_text, '') AS effective_text,
                COALESCE(o.avg_confidence, 0.0) AS avg_confidence
            FROM pages p
            JOIN documents d ON d.id = p.document_id
            JOIN projects pr ON pr.id = p.project_id
            JOIN batches b ON b.id = p.batch_id
            LEFT JOIN ocr_results o ON o.page_id = p.id
            WHERE p.id IN ({placeholders}) {scope_sql}
        """
        for r in conn.execute(extra_sql, [*missing_pids, *scope_params]).fetchall():
            pid = r["page_id"]
            candidates[pid] = dict(r)
            candidates[pid]["_fts_score"] = 0.0
            candidates[pid]["_reasons"] = []

    # 3) Fuzzy fallback layer for OCR errors / partial typos (when candidates < 25 and query has word tokens)
    # Treat tokens with >=2 digits as strict IDs/numbers; allow single-digit OCR confusions like 'Rahu1'
    strict_digit_tokens = [t.lower() for t in tokens if sum(ch.isdigit() for ch in t) >= 2]
    fuzzy_word_tokens = [t.lower() for t in tokens if len(t) >= 4 and sum(ch.isdigit() for ch in t) <= 1]
    if len(candidates) < 25 and fuzzy_word_tokens:
        scan_sql = f"""
            SELECT
                p.id AS page_id,
                p.document_id,
                p.project_id,
                pr.name AS project_name,
                p.batch_id,
                b.name AS batch_name,
                d.original_filename,
                COALESCE(NULLIF(p.doc_type, 'other'), d.doc_type) AS doc_type,
                d.page_count AS total_pages,
                p.page_number,
                p.sequence_number,
                p.sequence_code,
                COALESCE(NULLIF(p.source_timestamp, ''), d.source_timestamp, '') AS source_timestamp,
                p.quality_flags,
                COALESCE(o.effective_text, '') AS effective_text,
                COALESCE(o.avg_confidence, 0.0) AS avg_confidence
            FROM pages p
            JOIN documents d ON d.id = p.document_id
            JOIN projects pr ON pr.id = p.project_id
            JOIN batches b ON b.id = p.batch_id
            LEFT JOIN ocr_results o ON o.page_id = p.id
            WHERE 1=1 {scope_sql}
            LIMIT 1200
        """
        for r in conn.execute(scan_sql, scope_params).fetchall():
            pid = r["page_id"]
            if pid in candidates:
                continue
            haystack = f"{r['original_filename']} {r['effective_text']}".lower()
            if not haystack.strip():
                continue
            if strict_digit_tokens and not all(dt in haystack for dt in strict_digit_tokens):
                continue

            doc_words = set(re.findall(r"[\w\u0900-\u097F]{3,}", haystack[:4000], flags=re.UNICODE))
            if not doc_words:
                continue
            tok_sims = [
                max((fuzz.ratio(qt, dw) for dw in doc_words), default=0.0)
                for qt in fuzzy_word_tokens
            ]
            avg_sim = sum(tok_sims) / len(tok_sims)
            if min(tok_sims) >= 75 and avg_sim >= 80:
                candidates[pid] = dict(r)
                candidates[pid]["_fts_score"] = 0.0
                candidates[pid]["_fuzzy_sim"] = avg_sim
                candidates[pid]["_reasons"] = ["fuzzy_match"]

    # 4) Hybrid ranking across all candidates
    scored_results: list[SearchResultItem] = []
    for pid, item in candidates.items():
        text = item.get("effective_text") or ""
        text_lower = text.lower()
        title_lower = (item.get("original_filename") or "").lower()
        reasons = list(item.get("_reasons", []))

        score = float(item.get("_fts_score", 0.0))

        # Exact phrase match boost (also matches sequence code)
        seq_lower = (item.get("sequence_code") or "").lower()
        if len(q_lower) >= 2 and (q_lower in text_lower or q_lower in title_lower or (seq_lower and q_lower in seq_lower)):
            score += 38.0
            if "exact_phrase" not in reasons:
                reasons.insert(0, "exact_phrase")

        # Token coverage & proximity
        if tokens:
            matched_toks = sum(1 for t in tokens if t.lower() in text_lower or t.lower() in title_lower)
            coverage = matched_toks / len(tokens)
            score += coverage * 20.0
            if coverage == 1.0 and len(tokens) > 1:
                # Check proximity between tokens
                positions = [text_lower.find(t.lower()) for t in tokens if t.lower() in text_lower]
                if len(positions) >= 2 and (max(positions) - min(positions)) <= 120:
                    score += 10.0
                    reasons.append("token_proximity")

        # Entity boost
        ent_matches = matched_entities_by_page.get(pid, [])
        if ent_matches:
            score += min(32.0, 22.0 + 5.0 * len(ent_matches))
            if "entity_match" not in reasons:
                reasons.append("entity_match")

        # Fuzzy similarity contribution
        fuzzy_sim = item.get("_fuzzy_sim")
        if fuzzy_sim is None and text_lower:
            fuzzy_sim = fuzz.partial_ratio(q_lower, text_lower[:2500])
        if fuzzy_sim and fuzzy_sim >= 70:
            score += (fuzzy_sim - 65.0) * 0.45

        if score <= 5.0:
            continue

        # Normalize to intuitive 1..99 display percentage
        display_score = max(12, min(99, int(round(score))))
        snippet = _make_highlighted_snippet(text or item.get("original_filename", ""), raw_query, tokens)

        try:
            q_flags = json.loads(item.get("quality_flags") or "[]")
        except Exception:
            q_flags = []

        scored_results.append(
            SearchResultItem(
                page_id=pid,
                document_id=item["document_id"],
                project_id=item["project_id"],
                project_name=item["project_name"],
                batch_id=item["batch_id"],
                batch_name=item["batch_name"],
                original_filename=item["original_filename"],
                doc_type=item["doc_type"],
                page_number=item["page_number"],
                total_pages=item["total_pages"],
                sequence_number=int(item.get("sequence_number") or 0),
                sequence_code=str(item.get("sequence_code") or ""),
                source_timestamp=str(item.get("source_timestamp") or ""),
                thumbnail_url=f"/api/pages/{pid}/thumbnail",
                image_url=f"/api/pages/{pid}/image",
                snippet=snippet,
                match_score=display_score,
                raw_score=round(score, 3),
                match_reasons=reasons,
                matched_entities=ent_matches[:4],
                quality_flags=q_flags,
                avg_confidence=round(float(item.get("avg_confidence") or 0.0), 3),
            )
        )

    scored_results.sort(key=lambda r: (-r.raw_score, r.original_filename, r.page_number))
    total = len(scored_results)
    paged = scored_results[offset : offset + limit]

    if paged:
        pids = [item.page_id for item in paged]
        ph = ",".join("?" for _ in pids)
        cm_rows = conn.execute(
            f"""
            SELECT cm.page_id, sc.id AS cluster_id, sc.cluster_name
            FROM cluster_members cm
            JOIN student_clusters sc ON sc.id = cm.cluster_id
            WHERE cm.page_id IN ({ph})
            ORDER BY cm.confidence DESC
            """,
            pids,
        ).fetchall()
        cluster_by_page: dict[str, tuple[str, str]] = {}
        for cm in cm_rows:
            cluster_by_page.setdefault(cm["page_id"], (cm["cluster_id"], cm["cluster_name"]))
        for item in paged:
            cl = cluster_by_page.get(item.page_id)
            if cl:
                item.student_cluster_id = cl[0]
                item.student_cluster_name = cl[1]

    latency_ms = round((time.perf_counter() - t0) * 1000, 2)

    return SearchResponse(
        query=raw_query,
        total=total,
        limit=limit,
        offset=offset,
        latency_ms=latency_ms,
        results=paged,
    )
