#!/usr/bin/env python3
"""
Phase 2 Dataset Curation Script (Strictly OCR-dependent, Target 3 Batches Only).

Selects a high-confidence (~80-90%) clean subset from the three target batches:
  1. Saint_Jeromes 26-27  / Fist scan
  2. Adarsh Vidhya mandir 26-27 / First_batch
  3. Anything / Second Scholar Other school std

Filters out noisy / corrupted / non-target documents (migration certificates, fee
receipts, caste/income/domicile certificates, bank passbooks, admission forms,
garbled upside-down OCR) while logging rejected/ambiguous cases for recursive audit.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.services.experimental_features import (
    AADHAR_LINE_LABELS,
    DOC_CLASSES,
    DOC_FEAT_DIM,
    LINE_FEAT_DIM,
    SAMAGRA_LINE_LABELS,
    compute_name_similarity_first_priority,
    featurize_document,
    featurize_ocr_line,
)

DEFAULT_SCRATCH_DIR = Path(
    "/home/heisenberg/.gemini/antigravity/brain/b78516d9-224e-4b0c-b1da-25ebc0d1b3ee/scratch"
)

DB_TO_4CLASS = {
    "identity_document": "Aadhar",
    "transfer_certificate": "TC",
    "samagra_id": "Samagra",
    "marksheet": "Marksheet",
}


def fetch_target_pages(db_path: Path) -> list[dict[str, Any]]:
    uri = f"file:{db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT p.name AS project_name, b.name AS batch_name,
                   d.id AS document_id, d.original_filename, d.doc_type,
                   d.doc_type_confidence, d.manual_cluster_name,
                   d.sequence_code AS doc_sequence_code,
                   pg.id AS page_id, pg.page_number, pg.width, pg.height,
                   pg.sequence_code AS page_sequence_code, pg.blur_score, pg.brightness_score,
                   o.effective_text, o.original_text, o.avg_confidence, o.regions_json
            FROM pages pg
            JOIN documents d ON d.id = pg.document_id
            JOIN projects p ON p.id = d.project_id
            JOIN batches b ON b.id = d.batch_id
            JOIN ocr_results o ON o.page_id = pg.id
            WHERE (p.name = 'Saint_Jeromes 26-27' AND b.name = 'Fist scan')
               OR (p.name = 'Adarsh Vidhya mandir 26-27' AND b.name = 'First_batch')
               OR (p.name = 'Anything' AND b.name = 'Second Scholar Other school std')
            ORDER BY p.name, b.name, d.sequence_code, pg.page_number
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _load_verified_csv_refs(scratch_dir: Path) -> tuple[dict[tuple[str, str], dict[str, str]], dict[tuple[str, str], dict[str, str]]]:
    aadhar_refs: dict[tuple[str, str], dict[str, str]] = {}
    samagra_refs: dict[tuple[str, str], dict[str, str]] = {}
    af = scratch_dir / "aadhar_final.csv"
    if af.exists():
        with af.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                key = (row.get("Project", "").strip(), row.get("Cluster Name", "").strip().lower())
                if key[0] and key[1]:
                    aadhar_refs[key] = row
    sf = scratch_dir / "samagra_table_clean.csv"
    if sf.exists():
        with sf.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                key = (row.get("Project", "").strip(), row.get("Cluster Name", "").strip().lower())
                if key[0] and key[1]:
                    samagra_refs[key] = row
    return aadhar_refs, samagra_refs


def score_document_4class(row: dict[str, Any]) -> tuple[str | None, float, dict[str, float], str]:
    """
    Domain-informed multi-signal consensus scorer for selecting the clean ~80-90%
    training/testing set across {Aadhar, TC, Samagra, Marksheet}.
    Distinguishes real Samagra cards from Marksheets ('समग्र प्रगति पत्रक') and TCs
    (which contain 'समग्र आईडी' / 'APAAR 12-digit ID' fields).
    """
    text = (row.get("effective_text") or "").strip()
    t = text.lower()
    db_type = (row.get("doc_type") or "").strip()
    mapped_db = DB_TO_4CLASS.get(db_type)
    avg_conf = float(row.get("avg_confidence") or 0.0)

    if len(t) < 45:
        return None, 0.0, {}, "too_short_ocr"
    alpha_ratio = sum(1 for ch in text if ch.isalpha() or ("\u0900" <= ch <= "\u097f")) / max(1, len(text))
    if alpha_ratio < 0.22:
        return None, 0.0, {}, "garbled_low_alpha"

    # Explicit non-target document exclusions (not in our 4 target classes)
    non_target_hits = 0
    if re.search(r"migration\s*certificate|प्रव्रजन\s*प्रमाण", t):
        non_target_hits += 5
    if re.search(r"birth\s*certificate|जन्म\s*(?:एवं\s*मृत्यु|प्रमाण\s*पत्र)", t):
        non_target_hits += 5
    if re.search(
        r"caste\s*certificate|जाति\s*प्रमाण|पि[छण][डड़][ेै]\s*वर्ग|domicile|मूल\s*निवासी|स्थानीय\s*निवासी|"
        r"income\s*certificate|आय\s*प्रमाण|लोक\s*सेवा\s*क[ेंे]न्?[द्रद]|पदाभ[ि]?हित\s*अधिकारी|बी[\-\s]?121",
        t,
    ):
        non_target_hits += 5
    if re.search(r"pass\s*book|ifsc|bank\s*of\s*india|state\s*bank|bank\s*account|cif\s*no|account\s*opening", t):
        non_target_hits += 5
    if re.search(r"fee\s*receipt|late\s*fee|tuition\s*fee|rs\.?\s*\d+.*adm\s*ser|प्रवेश\s*पत्र|admit\s*card", t):
        non_target_hits += 5
    if db_type in ("migration_certificate", "birth_certificate", "admission_form"):
        non_target_hits += 4

    scores = {"Aadhar": 0.0, "TC": 0.0, "Samagra": 0.0, "Marksheet": 0.0}

    # Strong TC anchors (checked early so Samagra ID / APAAR / Aadhar column fields inside TC don't confuse)
    is_tc_header = bool(
        re.search(
            r"transfer\s*certificate|transfercertificate|स्थानान्तरण|स्थानांतरण|रथानान्तरण|पनान्तरण|र्थानान्तरण|"
            r"सथानान्तरण|स्कूल\s*लीविंग|school\s*leaving|साला\s*त्याग|शिक्षा\s*संहिता\s*भाग|sbs[\-\s]?613",
            t,
        )
    )
    if is_tc_header:
        scores["TC"] += 5.5
    if re.search(r"date\s*of\s*leaving|promotion\s*to\s*higher|conduct\s*(?:and|&)\s*character|scholar\s*register|last\s*attended", t):
        scores["TC"] += 2.5
    if mapped_db == "TC":
        scores["TC"] += 1.5

    # Strong Marksheet anchors (including 'समग्र प्रगति पत्रक' & Class report cards, but NEVER overwrite an explicit TC!)
    is_marksheet_header = (not is_tc_header) and bool(
        re.search(
            r"mark\s*sheet|marksheet|statement\s*of\s*marks|progress\s*report|प्रगति\s*पत्रक|अंक\s*सूची|अंकसूची|"
            r"report\s*card|annual\s*exam\s*result|वार्षिक\s*परीक्षा|राज्य\s*शिक्षा\s*केन्द्र|rajya\s*shiksha\s*kendra|"
            r"class[\-\s]+(?:ix|x|xi|xii|\d{1,2}th)\s+session",
            t,
        )
    )
    if is_marksheet_header:
        scores["Marksheet"] += 5.5
    if re.search(r"obtained\s*marks|maximum\s*marks|percentage|कुल\s*योग|प्राप्तांक|पूर्णाक|ग्रेड|promoted\s*to\s*class", t):
        scores["Marksheet"] += 2.0
    if mapped_db == "Marksheet":
        scores["Marksheet"] += 1.5

    # Strong Samagra Family/Member Portal Card anchors (distinguish from 'समग्र प्रगति पत्रक' or TC Samagra col)
    is_samagra_card = bool(
        re.search(
            r"समग्र\s*पोर्टल|समग्र\s*सामाजिक\s*सुरक्षा|samagra\s*social\s*security|परिवार\s*आईडी|परिवार\s*कार्ड|"
            r"samagra\.gov|spr\.samagra|sssmid|मुखिया\s*का\s*नाम|मुख्य\s*पृष्ठ",
            t,
        )
    )
    has_samagra_word = bool(re.search(r"samagra|समग्र|सम्र|समत्र", t))
    if is_samagra_card and not is_tc_header and not is_marksheet_header:
        scores["Samagra"] += 5.5
    elif has_samagra_word and not is_tc_header and not is_marksheet_header:
        scores["Samagra"] += 2.5
    if re.search(r"सदस्य\s*आईडी|member\s*id|पंजीकृत\s*सदस्य|परिवार\s*के\s*पंजीकृत|आयु\s*के\s*परिवार\s*सदस्य|सदस्यों\s*की\s*जानक[ा]?री", t) and not is_tc_header and not is_marksheet_header:
        scores["Samagra"] += 6.0
    if mapped_db == "Samagra" and not is_tc_header and not is_marksheet_header:
        scores["Samagra"] += 1.5

    # Strong Aadhar anchors (UIDAI / Aadhaar header + DOB/Gender + non-APAAR 12-digit number)
    has_uidai_unique = bool(
        re.search(r"uidai|unique\s*identification|मेरा\s*आधार|मेरी\s*पहचान|my\s*aadhaar|enrolment\s*no|enr0iment", t)
    )
    has_aadhar_word = bool(re.search(r"aadhaar|aadhar|आधार|जाधार", t))
    has_12d = bool(re.search(r"(?<!\d)\d{4}[\s.\-]?\d{4}[\s.\-]?\d{4}(?!\d)", t))
    has_apaar = bool(re.search(r"apaar|abc\s*id|2582\s*\d{4}\s*\d{4}|2682\s*\d{4}\s*\d{4}", t))
    if has_uidai_unique:
        scores["Aadhar"] += 5.5
    elif has_aadhar_word and not is_tc_header and not is_marksheet_header and not is_samagra_card:
        scores["Aadhar"] += 4.5
    if has_12d and not has_apaar and not is_tc_header and not is_marksheet_header and not is_samagra_card:
        scores["Aadhar"] += 3.0
    if re.search(r"government\s*of\s*india|भारत\s*सरकार", t) and not is_tc_header and not is_marksheet_header:
        scores["Aadhar"] += 2.0
    if mapped_db == "Aadhar" and not is_tc_header and not is_samagra_card and not is_marksheet_header:
        scores["Aadhar"] += 1.0

    best_cls = max(scores, key=lambda k: scores[k])
    sorted_vals = sorted(scores.values(), reverse=True)
    best_val = sorted_vals[0]
    margin = best_val - sorted_vals[1]

    if non_target_hits >= 5 and not has_uidai_unique:
        return None, best_val, scores, "non_target_doc_type"
    if non_target_hits >= 4 and best_val < 7.5:
        return None, best_val, scores, "non_target_doc_type"

    if best_val >= 4.5 and margin >= 2.0 and avg_conf >= 0.45:
        return best_cls, best_val, scores, "high_conf_clean"

    return None, best_val, scores, "ambiguous_or_low_conf"


def _extract_lines_and_bboxes(row: dict[str, Any]) -> list[dict[str, Any]]:
    width = int(row.get("width") or 1000)
    height = int(row.get("height") or 1000)
    text = row.get("effective_text") or ""
    try:
        regions = json.loads(row.get("regions_json") or "[]")
    except Exception:
        regions = []

    items: list[dict[str, Any]] = []
    if regions:
        for r in regions:
            txt = (r.get("text") or "").strip()
            if not txt:
                continue
            bbox = r.get("bbox")
            if bbox:
                xs = [float(p[0]) for p in bbox]
                ys = [float(p[1]) for p in bbox]
                x0 = min(xs) / max(1.0, width)
                x1 = max(xs) / max(1.0, width)
                y0 = min(ys) / max(1.0, height)
                y1 = max(ys) / max(1.0, height)
                cy = sum(ys) / len(ys)
            else:
                x0, y0, x1, y1, cy = 0.0, 0.5, 1.0, 0.55, 0.52 * height
            items.append({"text": txt, "x0": x0, "y0": y0, "x1": x1, "y1": y1, "cy": cy})
    if not items:
        raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for i, ln in enumerate(raw_lines):
            y0 = i / max(1, len(raw_lines))
            items.append({"text": ln, "x0": 0.0, "y0": y0, "x1": 1.0, "y1": min(1.0, y0 + 0.03), "cy": y0 * height})
    return items


def _label_aadhar_lines(
    row: dict[str, Any],
    items: list[dict[str, Any]],
    ref: dict[str, str] | None,
) -> list[int]:
    """Produce high-confidence weak+verified labels in AADHAR_LINE_LABELS for each OCR line."""
    label_to_idx = {lbl: i for i, lbl in enumerate(AADHAR_LINE_LABELS)}
    labels = [label_to_idx["O"]] * len(items)

    ref_name = (ref.get("Name as per Aadhaar") or "").strip() if ref else ""
    ref_dob = (ref.get("DOB") or "").strip() if ref else ""
    ref_gender = (ref.get("Gender") or "").strip().lower() if ref else ""
    ref_num = re.sub(r"\D", "", (ref.get("Aadhaar Number") or "")) if ref else ""

    boilerplate_re = re.compile(
        r"government|भारत\s*सरकार|uidai|unique|आधार|मेरा|पहचान|address|पता|c/o|s/o|d/o|w/o|"
        r"enrol|नामांकन|download|issue|madhya\s*pradesh|dewas|kannod|help@|1947|www|signature",
        re.I,
    )

    for i, it in enumerate(items):
        ln = it["text"].strip()
        low = ln.lower()
        digits = re.sub(r"\D", "", ln)

        # 1. AADHAR_NO
        if ref_num and ref_num in digits and len(digits) <= 14:
            labels[i] = label_to_idx["AADHAR_NO"]
            continue
        if (
            not ref_num
            and re.search(r"(?<!\d)\d{4}[\s.\-]?\d{4}[\s.\-]?\d{4}(?!\d)", ln)
            and not re.search(r"vid|enrol|issue|2582|2682", low)
        ):
            labels[i] = label_to_idx["AADHAR_NO"]
            continue

        # 2. DOB
        if ref_dob and (ref_dob in ln or (len(ref_dob) == 4 and ref_dob in ln)):
            labels[i] = label_to_idx["DOB"]
            continue
        if re.search(r"(?:dob|d\.o\.b|जन्म\s*तिथि|year\s*of\s*birth)[^0-9]{0,12}\d", low):
            labels[i] = label_to_idx["DOB"]
            continue

        # 3. GENDER
        if ref_gender and (ref_gender in low or ("female" in ref_gender and "महिला" in low) or (ref_gender == "male" and "पुरुष" in low)):
            labels[i] = label_to_idx["GENDER"]
            continue
        if re.search(r"\b(male|female)\b|महिला|पुरुष", low) and len(ln) <= 32:
            labels[i] = label_to_idx["GENDER"]
            continue

        # 4. NAME
        if not boilerplate_re.search(ln) and not re.search(r"\d{3,}", ln):
            if ref_name and ref_name not in ("NOT_FOUND", ""):
                sim = compute_name_similarity_first_priority(ref_name, ln)["combined_similarity"]
                if sim >= 75.0:
                    labels[i] = label_to_idx["NAME"]
            else:
                cluster_name = (row.get("manual_cluster_name") or "").strip()
                if cluster_name and compute_name_similarity_first_priority(cluster_name, ln)["combined_similarity"] >= 82.0:
                    labels[i] = label_to_idx["NAME"]

    return labels


def _label_samagra_lines(items: list[dict[str, Any]]) -> list[int]:
    """Label OCR lines/cells into SAMAGRA_LINE_LABELS = ['O', 'MEMBER_ROW', 'FAMILY_ID_HEADER']."""
    label_to_idx = {lbl: i for i, lbl in enumerate(SAMAGRA_LINE_LABELS)}
    labels = [label_to_idx["O"]] * len(items)

    # Identify 9-digit member ID y-centers (vertical table bands for member rows)
    member_id_cys: list[float] = []
    for i, it in enumerate(items):
        ln = it["text"].strip()
        if re.search(r"(?:परिवार\s*(?:आईडी|आईंडी|कार्ड)|family\s*id|समग्र\s*(?:परिवार|आईडी)|^:?)\s*[:ः]?\s*\d{7,9}\b", ln, re.I):
            if not re.search(r"\b\d{9}\b", ln) or re.search(r"परिवार|family|\b\d{8}\b", ln, re.I):
                labels[i] = label_to_idx["FAMILY_ID_HEADER"]
                continue
        if re.search(r"(?<!\d)\d{9}(?!\d)", ln):
            member_id_cys.append(float(it.get("cy", 0.0)))

    header_noise = re.compile(
        r"परिवार\s*के\s*सदस्य|क्रमांक|सदस्य\s*का\s*नाम|आधार\s*न|समग्र\s*आई\s*डी|पंजीयन\s*कर्ता|portal|mission|शासन|"
        r"वर्तमान\s*निवास|मुखिया\s*का\s*नाम|logo\s*of",
        re.I,
    )

    for i, it in enumerate(items):
        if labels[i] != label_to_idx["O"]:
            continue
        ln = it["text"].strip()
        if header_noise.search(ln):
            continue
        cy = float(it.get("cy", -9999.0))
        in_member_band = any(abs(cy - mcy) <= 24.0 for mcy in member_id_cys)
        has_9d = bool(re.search(r"(?<!\d)\d{9}(?!\d)", ln))
        has_member_cell = bool(
            re.search(r"\[[^\]]{1,25}\]|\b(male|female|पुरुष|महिला|पुत्र|पुत्री|पत्नी|स्वयं|मुखिया)\b", ln, re.I)
            or (re.search(r"[A-Za-z]{2,}\s+[A-Za-z]{2,}", ln) and it.get("y0", 0.0) >= 0.35 and not re.search(r"janpad|nagar|praishad|parishad|dewas|kannod|madhya", ln, re.I))
        )
        if has_9d or in_member_band or (has_member_cell and it.get("y0", 0.0) >= 0.38):
            labels[i] = label_to_idx["MEMBER_ROW"]
    return labels


def _stratified_group_split(
    keys: list[str],
    strata: list[str],
    *,
    train_frac: float = 0.70,
    val_frac: float = 0.15,
    seed: int = 42,
) -> np.ndarray:
    """
    Assign split IDs (0=train, 1=val, 2=test) preserving strata balance while keeping
    identical groups (e.g., same sequence_code document) strictly together.
    """
    rng = np.random.default_rng(seed)
    group_to_indices: dict[str, list[int]] = defaultdict(list)
    group_stratum: dict[str, str] = {}
    for idx, (g, s) in enumerate(zip(keys, strata)):
        group_to_indices[g].append(idx)
        group_stratum.setdefault(g, s)

    stratum_groups: dict[str, list[str]] = defaultdict(list)
    for g, s in group_stratum.items():
        stratum_groups[s].append(g)

    split_arr = np.zeros(len(keys), dtype=np.int64)
    for s, glist in sorted(stratum_groups.items()):
        perm = list(rng.permutation(len(glist)))
        n = len(perm)
        n_train = max(1, int(round(n * train_frac)))
        n_val = max(1 if n >= 3 else 0, int(round(n * val_frac)))
        if n_train + n_val >= n and n >= 3:
            n_val = max(1, n - n_train - 1)
        for pos, p_idx in enumerate(perm):
            sp = 0 if pos < n_train else (1 if pos < n_train + n_val else 2)
            for idx in group_to_indices[glist[p_idx]]:
                split_arr[idx] = sp
    return split_arr


def build_datasets(
    *,
    db_path: Path,
    out_dir: Path,
    scratch_dir: Path = DEFAULT_SCRATCH_DIR,
    overrides_path: Path | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = fetch_target_pages(db_path)
    aadhar_refs, samagra_refs = _load_verified_csv_refs(scratch_dir)

    overrides: dict[str, str | None] = {}
    if overrides_path and overrides_path.exists():
        overrides = json.loads(overrides_path.read_text(encoding="utf-8"))

    # 1) Classifier clean dataset (~80-90% selection from target 3 batches)
    cls_X: list[np.ndarray] = []
    cls_y: list[int] = []
    cls_seq: list[str] = []
    cls_proj: list[str] = []
    cls_strata: list[str] = []
    cls_rows_clean: list[dict[str, Any]] = []
    outliers: list[dict[str, Any]] = []
    reason_counts = Counter()

    for r in rows:
        seq = (r["doc_sequence_code"] or r["page_sequence_code"] or r["page_id"]).strip()
        if seq in overrides:
            ov = overrides[seq]
            if ov is None or ov not in DOC_CLASSES:
                reason_counts["override_excluded"] += 1
                outliers.append({
                    "sequence_code": seq,
                    "project": r["project_name"],
                    "filename": r["original_filename"],
                    "db_doc_type": r["doc_type"],
                    "reason": "override_excluded",
                    "text_preview": (r["effective_text"] or "").replace("\n", " ")[:180],
                })
                continue
            lbl, score, scores, reason = ov, 10.0, {}, "manual_override"
        else:
            lbl, score, scores, reason = score_document_4class(r)

        reason_counts[reason] += 1
        if lbl is None:
            outliers.append({
                "sequence_code": seq,
                "project": r["project_name"],
                "batch": r["batch_name"],
                "filename": r["original_filename"],
                "db_doc_type": r["doc_type"],
                "avg_conf": r["avg_confidence"],
                "reason": reason,
                "scores": scores,
                "text_preview": (r["effective_text"] or "").replace("\n", " ")[:220],
            })
            continue

        feat = featurize_document(r["effective_text"] or "", r["original_filename"] or "")
        cls_X.append(feat)
        cls_y.append(DOC_CLASSES.index(lbl))
        cls_seq.append(seq)
        cls_proj.append(r["project_name"])
        cls_strata.append(f"{r['project_name']}::{lbl}")
        cls_rows_clean.append({**r, "clean_label": lbl, "sequence_code": seq})

    X_cls = np.stack(cls_X, axis=0).astype(np.float32)
    y_cls = np.asarray(cls_y, dtype=np.int64)
    split_cls = _stratified_group_split(cls_seq, cls_strata, seed=seed)

    np.savez_compressed(
        out_dir / "classifier_dataset.npz",
        X=X_cls,
        y=y_cls,
        split=split_cls,
        sequence_codes=np.asarray(cls_seq),
        projects=np.asarray(cls_proj),
        classes=np.asarray(DOC_CLASSES),
    )

    # 2) Extractor datasets (clean Aadhar & Samagra pages ONLY, 80-90% selection)
    ext_a_X: list[np.ndarray] = []
    ext_a_y: list[int] = []
    ext_a_seq: list[str] = []
    ext_a_strata: list[str] = []

    ext_s_X: list[np.ndarray] = []
    ext_s_y: list[int] = []
    ext_s_seq: list[str] = []
    ext_s_strata: list[str] = []

    aadhar_docs_used = 0
    samagra_docs_used = 0

    for r in cls_rows_clean:
        lbl = r["clean_label"]
        items = _extract_lines_and_bboxes(r)
        if not items:
            continue
        seq = r["sequence_code"]
        proj = r["project_name"]
        cname = (r["manual_cluster_name"] or "").strip().lower()

        if lbl == "Aadhar":
            ref = aadhar_refs.get((proj, cname))
            line_labels = _label_aadhar_lines(r, items, ref)
            # Require at least one signal field (Name/DOB/Gender/Aadhar) to avoid noisy empty reverse scans
            if sum(1 for v in line_labels if v > 0) == 0:
                continue
            aadhar_docs_used += 1
            for i, (it, ly) in enumerate(zip(items, line_labels)):
                fv = featurize_ocr_line(
                    it["text"],
                    prev_text=items[i - 1]["text"] if i > 0 else "",
                    next_text=items[i + 1]["text"] if i + 1 < len(items) else "",
                    x0=it["x0"],
                    y0=it["y0"],
                    x1=it["x1"],
                    y1=it["y1"],
                    line_idx_norm=i / max(1, len(items) - 1),
                )
                ext_a_X.append(fv)
                ext_a_y.append(ly)
                ext_a_seq.append(seq)
                ext_a_strata.append(proj)

        elif lbl == "Samagra":
            line_labels = _label_samagra_lines(items)
            if sum(1 for v in line_labels if v > 0) == 0:
                continue
            samagra_docs_used += 1
            for i, (it, ly) in enumerate(zip(items, line_labels)):
                fv = featurize_ocr_line(
                    it["text"],
                    prev_text=items[i - 1]["text"] if i > 0 else "",
                    next_text=items[i + 1]["text"] if i + 1 < len(items) else "",
                    x0=it["x0"],
                    y0=it["y0"],
                    x1=it["x1"],
                    y1=it["y1"],
                    line_idx_norm=i / max(1, len(items) - 1),
                )
                ext_s_X.append(fv)
                ext_s_y.append(ly)
                ext_s_seq.append(seq)
                ext_s_strata.append(proj)

    X_ext_a = np.stack(ext_a_X, axis=0).astype(np.float32)
    y_ext_a = np.asarray(ext_a_y, dtype=np.int64)
    sp_ext_a = _stratified_group_split(ext_a_seq, ext_a_strata, seed=seed)
    np.savez_compressed(
        out_dir / "extractor_aadhar_dataset.npz",
        X=X_ext_a,
        y=y_ext_a,
        split=sp_ext_a,
        sequence_codes=np.asarray(ext_a_seq),
        labels=np.asarray(AADHAR_LINE_LABELS),
    )

    X_ext_s = np.stack(ext_s_X, axis=0).astype(np.float32)
    y_ext_s = np.asarray(ext_s_y, dtype=np.int64)
    sp_ext_s = _stratified_group_split(ext_s_seq, ext_s_strata, seed=seed)
    np.savez_compressed(
        out_dir / "extractor_samagra_dataset.npz",
        X=X_ext_s,
        y=y_ext_s,
        split=sp_ext_s,
        sequence_codes=np.asarray(ext_s_seq),
        labels=np.asarray(SAMAGRA_LINE_LABELS),
    )

    cls_counts = {DOC_CLASSES[i]: int(np.sum(y_cls == i)) for i in range(len(DOC_CLASSES))}
    summary = {
        "total_target_pages": len(rows),
        "clean_selected_pages": int(len(y_cls)),
        "clean_selection_pct": round(100.0 * len(y_cls) / max(1, len(rows)), 2),
        "reason_counts": dict(reason_counts),
        "classifier_class_counts": cls_counts,
        "classifier_splits": {
            "train": int(np.sum(split_cls == 0)),
            "val": int(np.sum(split_cls == 1)),
            "test": int(np.sum(split_cls == 2)),
        },
        "classifier_feat_dim": DOC_FEAT_DIM,
        "extractor_aadhar": {
            "docs_used": aadhar_docs_used,
            "total_lines": int(len(y_ext_a)),
            "label_counts": {AADHAR_LINE_LABELS[i]: int(np.sum(y_ext_a == i)) for i in range(len(AADHAR_LINE_LABELS))},
            "splits": {"train": int(np.sum(sp_ext_a == 0)), "val": int(np.sum(sp_ext_a == 1)), "test": int(np.sum(sp_ext_a == 2))},
            "line_feat_dim": LINE_FEAT_DIM,
        },
        "extractor_samagra": {
            "docs_used": samagra_docs_used,
            "total_lines": int(len(y_ext_s)),
            "label_counts": {SAMAGRA_LINE_LABELS[i]: int(np.sum(y_ext_s == i)) for i in range(len(SAMAGRA_LINE_LABELS))},
            "splits": {"train": int(np.sum(sp_ext_s == 0)), "val": int(np.sum(sp_ext_s == 1)), "test": int(np.sum(sp_ext_s == 2))},
            "line_feat_dim": LINE_FEAT_DIM,
        },
    }
    (out_dir / "dataset_manifest.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "classifier_outliers.json").write_text(json.dumps(outliers, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare clean 80-90% OCR datasets for PaperSeek ML")
    parser.add_argument("--db", type=Path, default=ROOT_DIR / "data" / "database" / "paperseek.db")
    parser.add_argument("--out-dir", type=Path, default=ROOT_DIR / "ml_pipeline" / "artifacts")
    parser.add_argument("--overrides", type=Path, default=ROOT_DIR / "ml_pipeline" / "artifacts" / "label_overrides.json")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    summary = build_datasets(db_path=args.db, out_dir=args.out_dir, overrides_path=args.overrides, seed=args.seed)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
