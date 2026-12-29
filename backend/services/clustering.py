from __future__ import annotations

import json
import sqlite3
import uuid
from collections import defaultdict
from typing import Any

from rapidfuzz import fuzz

from backend.core.database import utc_now


def _page_entity_map(conn: sqlite3.Connection, project_id: str) -> dict[str, dict[str, list[str]]]:
    rows = conn.execute(
        """
        SELECT page_id, field_name, original_value, normalized_value
        FROM entities
        WHERE project_id = ?
        """,
        (project_id,),
    ).fetchall()
    out: dict[str, dict[str, list[str]]] = {}
    for r in rows:
        out.setdefault(r["page_id"], {}).setdefault(r["normalized_value"] and r["field_name"], []).append(
            r["normalized_value"]
        )
    return out


def _name_sim(a: str, b: str) -> float:
    return max(
        fuzz.token_sort_ratio(a, b),
        fuzz.ratio(a.replace(" ", ""), b.replace(" ", "")),
    )


def _score_page_pair(
    a_fields: dict[str, set[str]],
    b_fields: dict[str, set[str]],
) -> tuple[float, list[str]]:
    score = 0.0
    signals: list[str] = []

    for strong_field, weight in (
        ("admission_number", 0.55),
        ("roll_number", 0.50),
        ("id_number", 0.50),
        ("family_id", 0.35),
        ("date_of_birth", 0.30),
        ("phone_number", 0.25),
    ):
        if a_fields.get(strong_field) and b_fields.get(strong_field):
            if a_fields[strong_field] & b_fields[strong_field]:
                score += weight
                signals.append(strong_field)

    a_names = a_fields.get("student_name", set()) | a_fields.get("person_name", set())
    b_names = b_fields.get("student_name", set()) | b_fields.get("person_name", set())
    if a_names and b_names:
        best_name = max(_name_sim(x, y) for x in a_names for y in b_names)
        if best_name >= 92:
            score += 0.35
            signals.append("student_name")
        elif best_name >= 80:
            score += 0.20
            signals.append("student_name_fuzzy")

    if a_fields.get("father_name") and b_fields.get("father_name"):
        best_f = max(
            _name_sim(x, y)
            for x in a_fields["father_name"]
            for y in b_fields["father_name"]
        )
        if best_f >= 90:
            score += 0.25
            signals.append("father_name")
        elif best_f >= 80:
            score += 0.15
            signals.append("father_name_fuzzy")

    if a_fields.get("mother_name") and b_fields.get("mother_name"):
        best_m = max(
            _name_sim(x, y)
            for x in a_fields["mother_name"]
            for y in b_fields["mother_name"]
        )
        if best_m >= 90:
            score += 0.25
            signals.append("mother_name")
        elif best_m >= 80:
            score += 0.15
            signals.append("mother_name_fuzzy")

    return min(0.99, round(score, 2)), signals


def attach_manual_cluster_for_document(
    conn: sqlite3.Connection,
    project_id: str,
    document_id: str,
    cluster_name: str,
) -> None:
    """Attach all pages of a manually-named bundle document to its named student cluster."""
    cname = cluster_name.strip()
    if not cname:
        return
    now = utc_now()
    norm = cname.lower()
    existing = conn.execute(
        "SELECT id FROM student_clusters WHERE project_id = ? AND normalized_name = ?",
        (project_id, norm),
    ).fetchone()
    if existing:
        cluster_id = existing["id"]
        conn.execute(
            "UPDATE student_clusters SET updated_at = ? WHERE id = ?",
            (now, cluster_id),
        )
    else:
        cluster_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO student_clusters (
                id, project_id, cluster_name, normalized_name,
                admission_number, father_name, mother_name, date_of_birth,
                confidence, needs_verification, created_at, updated_at
            ) VALUES (?, ?, ?, ?, '', '', '', '', 1.0, 0, ?, ?)
            """,
            (cluster_id, project_id, cname, norm, now, now),
        )

    page_rows = conn.execute(
        "SELECT id FROM pages WHERE document_id = ? AND project_id = ?",
        (document_id, project_id),
    ).fetchall()
    for pr in page_rows:
        conn.execute(
            """
            INSERT OR IGNORE INTO cluster_members (
                id, cluster_id, project_id, document_id, page_id,
                match_signals, confidence, created_at
            ) VALUES (?, ?, ?, ?, ?, '["manual_cluster"]', 1.0, ?)
            """,
            (str(uuid.uuid4()), cluster_id, project_id, document_id, pr["id"], now),
        )


def rebuild_project_clusters(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    """
    Build page-level & document-level student clusters across a project.
    Preserves manually-named clusters from Android bundles while auto-clustering remaining pages.
    """
    now = utc_now()
    conn.execute("DELETE FROM cluster_members WHERE project_id = ?", (project_id,))
    conn.execute("DELETE FROM student_clusters WHERE project_id = ?", (project_id,))

    # First attach manually-named documents from Android capture bundles
    manual_docs = conn.execute(
        """
        SELECT id, manual_cluster_name
        FROM documents
        WHERE project_id = ? AND TRIM(COALESCE(manual_cluster_name, '')) != ''
        """,
        (project_id,),
    ).fetchall()
    manual_doc_ids = {r["id"] for r in manual_docs}
    for md in manual_docs:
        attach_manual_cluster_for_document(conn, project_id, md["id"], md["manual_cluster_name"])

    page_rows = conn.execute(
        """
        SELECT p.id AS page_id, p.document_id, p.page_number, p.doc_type
        FROM pages p
        WHERE p.project_id = ?
        ORDER BY p.document_id, p.page_number
        """,
        (project_id,),
    ).fetchall()
    page_rows = [r for r in page_rows if r["document_id"] not in manual_doc_ids]
    if not page_rows:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM student_clusters WHERE project_id = ?", (project_id,)
        ).fetchone()[0]
        mcnt = conn.execute(
            "SELECT COUNT(*) FROM cluster_members WHERE project_id = ?", (project_id,)
        ).fetchone()[0]
        return {"student_clusters": cnt, "clustered_pages": mcnt}

    ent_rows = conn.execute(
        """
        SELECT page_id, field_name, original_value, normalized_value
        FROM entities
        WHERE project_id = ?
        """,
        (project_id,),
    ).fetchall()

    norm_by_page: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    orig_by_page: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for er in ent_rows:
        norm_by_page[er["page_id"]][er["field_name"]].add(er["normalized_value"])
        orig_by_page[er["page_id"]][er["field_name"]].append(er["original_value"])

    page_ids = [r["page_id"] for r in page_rows]
    doc_of_page = {r["page_id"]: r["document_id"] for r in page_rows}

    # Union-Find over pages that share strong multi-signal student identity
    parent = {pid: pid for pid in page_ids}
    edge_signals: dict[tuple[str, str], tuple[float, list[str]]] = {}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(len(page_ids)):
        pa = page_ids[i]
        fa = norm_by_page.get(pa)
        if not fa:
            continue
        for j in range(i + 1, len(page_ids)):
            pb = page_ids[j]
            fb = norm_by_page.get(pb)
            if not fb:
                continue
            conf, signals = _score_page_pair(fa, fb)
            has_strong_id = bool({"admission_number", "roll_number", "id_number"} & set(signals))
            if conf >= 0.50 and (len(signals) >= 2 or has_strong_id):
                union(pa, pb)
                edge_signals[(pa, pb)] = (conf, signals)

    groups: dict[str, list[str]] = defaultdict(list)
    for pid in page_ids:
        groups[find(pid)].append(pid)

    created_clusters = 0
    clustered_pages = 0

    for root, members in groups.items():
        # Include any cluster with >= 2 pages OR a single page that has an identifiable student/person name
        sample_orig = orig_by_page.get(members[0], {})
        has_identity = any(
            orig_by_page.get(m, {}).get("student_name")
            or orig_by_page.get(m, {}).get("person_name")
            for m in members
        )
        if len(members) < 2 and not has_identity:
            continue

        # Aggregate representative student metadata for cluster label
        names: list[str] = []
        adms: list[str] = []
        fathers: list[str] = []
        mothers: list[str] = []
        dobs: list[str] = []
        for m in members:
            om = orig_by_page.get(m, {})
            names.extend(om.get("student_name", []) or om.get("person_name", []))
            adms.extend(om.get("admission_number", []) or om.get("roll_number", []))
            fathers.extend(om.get("father_name", []))
            mothers.extend(om.get("mother_name", []))
            dobs.extend(om.get("date_of_birth", []))

        cluster_name = names[0] if names else (adms[0] if adms else f"Student Cluster {created_clusters + 1}")
        all_sigs: set[str] = set()
        confs: list[float] = []
        for (a, b), (c, sigs) in edge_signals.items():
            if find(a) == root:
                all_sigs.update(sigs)
                confs.append(c)

        avg_conf = round(sum(confs) / len(confs), 2) if confs else 0.85
        needs_verif = 1 if (len(members) >= 2 and avg_conf < 0.75) else 0
        cluster_id = str(uuid.uuid4())

        conn.execute(
            """
            INSERT INTO student_clusters (
                id, project_id, cluster_name, normalized_name,
                admission_number, father_name, mother_name, date_of_birth,
                confidence, needs_verification, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cluster_id,
                project_id,
                cluster_name,
                cluster_name.lower(),
                adms[0] if adms else "",
                fathers[0] if fathers else "",
                mothers[0] if mothers else "",
                dobs[0] if dobs else "",
                avg_conf,
                needs_verif,
                now,
                now,
            ),
        )

        for m in members:
            conn.execute(
                """
                INSERT INTO cluster_members (
                    id, cluster_id, project_id, document_id, page_id,
                    match_signals, confidence, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    cluster_id,
                    project_id,
                    doc_of_page[m],
                    m,
                    json.dumps(sorted(all_sigs)),
                    avg_conf,
                    now,
                ),
            )
            clustered_pages += 1

        created_clusters += 1

    return {
        "student_clusters": created_clusters,
        "clustered_pages": clustered_pages,
    }


def _matching_page_ids_for_query(conn: sqlite3.Connection, project_id: str, raw_query: str) -> set[str]:
    """Find all page IDs in a project whose OCR content, entities, filename, sequence, or doc_type match q."""
    q = (raw_query or "").strip()
    if not q:
        return set()
    q_low = q.lower()
    terms = [t for t in q_low.split() if len(t) >= 2] or [q_low]
    like_pat = f"%{q_low}%"

    matched: set[str] = set()
    # Direct metadata + filename + sequence + OCR text + entity match
    rows = conn.execute(
        """
        SELECT DISTINCT p.id
        FROM pages p
        JOIN documents d ON d.id = p.document_id
        JOIN batches b ON b.id = d.batch_id
        LEFT JOIN ocr_results o ON o.page_id = p.id
        WHERE p.project_id = ?
          AND (
              LOWER(d.original_filename) LIKE ?
              OR LOWER(COALESCE(p.sequence_code, '')) LIKE ?
              OR LOWER(COALESCE(p.doc_type, '')) LIKE ?
              OR LOWER(REPLACE(COALESCE(p.doc_type, ''), '_', ' ')) LIKE ?
              OR LOWER(COALESCE(d.manual_cluster_name, '')) LIKE ?
              OR LOWER(b.name) LIKE ?
              OR LOWER(COALESCE(o.effective_text, '')) LIKE ?
          )
        """,
        (project_id, like_pat, like_pat, like_pat, like_pat, like_pat, like_pat, like_pat),
    ).fetchall()
    matched.update(r["id"] for r in rows)

    ent_rows = conn.execute(
        """
        SELECT DISTINCT page_id
        FROM entities
        WHERE project_id = ?
          AND (LOWER(original_value) LIKE ? OR LOWER(normalized_value) LIKE ?)
        """,
        (project_id, like_pat, like_pat),
    ).fetchall()
    matched.update(r["page_id"] for r in ent_rows)

    # Multi-word token matching across combined OCR + metadata
    if len(terms) > 1:
        extra_rows = conn.execute(
            """
            SELECT p.id, d.original_filename, COALESCE(p.sequence_code, '') AS seq_code,
                   COALESCE(o.effective_text, '') AS effective_text
            FROM pages p
            JOIN documents d ON d.id = p.document_id
            LEFT JOIN ocr_results o ON o.page_id = p.id
            WHERE p.project_id = ?
            """,
            (project_id,),
        ).fetchall()
        for r in extra_rows:
            if r["id"] in matched:
                continue
            hay = f"{r['original_filename']} {r['seq_code']} {r['effective_text']}".lower()
            if all(t in hay for t in terms):
                matched.add(r["id"])

    return matched


def get_project_clusters_data(
    conn: sqlite3.Connection,
    project_id: str,
    q: str = "",
) -> dict[str, Any]:
    """Return student-linked clusters and document-type groups, optionally filtered by name/content query."""
    clean_q = (q or "").strip()
    q_low = clean_q.lower()
    matched_page_ids = _matching_page_ids_for_query(conn, project_id, clean_q) if clean_q else set()
    clusters_rows = conn.execute(
        """
        SELECT * FROM student_clusters
        WHERE project_id = ?
        ORDER BY (SELECT COUNT(*) FROM cluster_members cm WHERE cm.cluster_id = student_clusters.id) DESC,
                 cluster_name ASC
        """,
        (project_id,),
    ).fetchall()

    member_rows = conn.execute(
        """
        SELECT
            cm.cluster_id, cm.document_id, cm.page_id, cm.match_signals, cm.confidence,
            p.page_number, p.doc_type, p.experimental_doc_type, p.sequence_number, p.sequence_code, p.source_timestamp,
            d.original_filename,
            b.name AS batch_name
        FROM cluster_members cm
        JOIN pages p ON p.id = cm.page_id
        JOIN documents d ON d.id = cm.document_id
        JOIN batches b ON b.id = d.batch_id
        WHERE cm.project_id = ?
        ORDER BY CASE WHEN p.sequence_number > 0 THEN 0 ELSE 1 END ASC, p.sequence_number ASC, d.original_filename ASC, p.page_number ASC
        """,
        (project_id,),
    ).fetchall()

    members_by_cluster: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for mr in member_rows:
        try:
            sigs = json.loads(mr["match_signals"] or "[]")
        except Exception:
            sigs = []
        members_by_cluster[mr["cluster_id"]].append(
            {
                "document_id": mr["document_id"],
                "page_id": mr["page_id"],
                "page_number": mr["page_number"],
                "doc_type": mr["doc_type"],
                "experimental_doc_type": str(mr["experimental_doc_type"] or ""),
                "sequence_number": int(mr["sequence_number"] or 0),
                "sequence_code": str(mr["sequence_code"] or ""),
                "source_timestamp": str(mr["source_timestamp"] or ""),
                "original_filename": mr["original_filename"],
                "batch_name": mr["batch_name"],
                "thumbnail_url": f"/api/pages/{mr['page_id']}/thumbnail",
                "match_signals": sigs,
                "confidence": mr["confidence"],
            }
        )

    aadhar_by_page: dict[str, dict[str, Any]] = {}
    aadhar_by_cluster: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ar in conn.execute(
        """
        SELECT page_id, cluster_id, person_role, name_similarity
        FROM extracted_aadhar_records
        WHERE project_id = ?
        """,
        (project_id,),
    ).fetchall():
        info = dict(ar)
        aadhar_by_page[ar["page_id"]] = info
        if ar["cluster_id"]:
            aadhar_by_cluster[ar["cluster_id"]].append(info)

    student_clusters = []
    for cr in clusters_rows:
        mems = members_by_cluster.get(cr["id"], [])
        if clean_q:
            meta_hay = " ".join(
                [
                    cr["cluster_name"] or "",
                    cr["admission_number"] or "",
                    cr["father_name"] or "",
                    cr["mother_name"] or "",
                    cr["date_of_birth"] or "",
                ]
            ).lower()
            meta_match = q_low in meta_hay or all(t in meta_hay for t in q_low.split() if t)
            matched_in_cl = [m for m in mems if m["page_id"] in matched_page_ids]
            if not meta_match and not matched_in_cl:
                continue
            matched_ids = [m["page_id"] for m in matched_in_cl]
        else:
            matched_ids = []

        checklist = {"Aadhar": False, "TC": False, "Marksheet": False, "Samagra": False}
        aadhar_extracted_seen = False
        student_aadhar_found = False
        unextracted_aadhar_present = False
        for m in mems:
            edt = (m.get("experimental_doc_type") or "").strip().lower()
            cdt = (m.get("doc_type") or "").strip().lower()
            ext_a = aadhar_by_page.get(m["page_id"])
            if ext_a is not None:
                aadhar_extracted_seen = True
                if ext_a.get("person_role") == "student":
                    student_aadhar_found = True
            elif edt == "aadhar" or cdt == "identity_document":
                unextracted_aadhar_present = True
            elif edt == "tc" or cdt == "transfer_certificate":
                checklist["TC"] = True
            elif edt == "marksheet" or cdt == "marksheet":
                checklist["Marksheet"] = True
            elif edt == "samagra" or cdt == "samagra_id":
                checklist["Samagra"] = True

        # Also check any records linked directly to cluster_id
        for ext_c in aadhar_by_cluster.get(cr["id"], []):
            aadhar_extracted_seen = True
            if ext_c.get("person_role") == "student":
                student_aadhar_found = True

        # Mark Aadhar green ONLY when a matching student Aadhar exists (if extracted), or fallback for legacy non-extracted pages
        if aadhar_extracted_seen:
            checklist["Aadhar"] = student_aadhar_found
        else:
            checklist["Aadhar"] = unextracted_aadhar_present

        student_clusters.append(
            {
                "id": cr["id"],
                "cluster_name": cr["cluster_name"],
                "admission_number": cr["admission_number"],
                "father_name": cr["father_name"],
                "mother_name": cr["mother_name"],
                "date_of_birth": cr["date_of_birth"],
                "confidence": cr["confidence"],
                "needs_verification": bool(cr["needs_verification"]),
                "page_count": len(mems),
                "matched_page_ids": matched_ids,
                "doc_checklist": checklist,
                "members": mems,
            }
        )

    # Document-type groups across all children in the project (by per-page doc_type)
    type_rows = conn.execute(
        """
        SELECT
            p.id AS page_id, p.document_id, p.page_number, p.doc_type,
            p.sequence_number, p.sequence_code, p.source_timestamp,
            d.original_filename, b.name AS batch_name
        FROM pages p
        JOIN documents d ON d.id = p.document_id
        JOIN batches b ON b.id = d.batch_id
        WHERE p.project_id = ?
        ORDER BY p.doc_type, CASE WHEN p.sequence_number > 0 THEN 0 ELSE 1 END ASC, p.sequence_number ASC, d.original_filename, p.page_number
        """,
        (project_id,),
    ).fetchall()

    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tr in type_rows:
        if clean_q:
            dt_label = (tr["doc_type"] or "").replace("_", " ").lower()
            if q_low not in dt_label and tr["page_id"] not in matched_page_ids:
                continue
        by_type[tr["doc_type"]].append(
            {
                "page_id": tr["page_id"],
                "document_id": tr["document_id"],
                "page_number": tr["page_number"],
                "doc_type": tr["doc_type"],
                "sequence_number": int(tr["sequence_number"] or 0),
                "sequence_code": str(tr["sequence_code"] or ""),
                "source_timestamp": str(tr["source_timestamp"] or ""),
                "original_filename": tr["original_filename"],
                "batch_name": tr["batch_name"],
                "thumbnail_url": f"/api/pages/{tr['page_id']}/thumbnail",
            }
        )

    doc_type_groups = [
        {"doc_type": dt, "count": len(items), "pages": items}
        for dt, items in sorted(by_type.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]

    return {
        "project_id": project_id,
        "query": clean_q,
        "student_clusters": student_clusters,
        "doc_type_groups": doc_type_groups,
    }
