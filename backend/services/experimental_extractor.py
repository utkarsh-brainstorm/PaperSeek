from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

import numpy as np

from backend.core.config import Settings, settings as default_settings
from backend.services.experimental_features import (
    AADHAR_LINE_LABELS,
    SAMAGRA_LINE_LABELS,
    STUDENT_AADHAR_SIM_THRESHOLD,
    compute_name_similarity_first_priority,
    featurize_ocr_line,
)

logger = logging.getLogger("paperseek.exp_extractor")


_AADHAR_BOILERPLATE = re.compile(
    r"government\s*of\s*india|भारत\s*सरकार|unique\s*identification|uidai|भारतीय\s*विशिष्ट|मेरा\s*आधार|मेरी\s*पहचान|"
    r"your\s*aadhaar|आधार\s*क्रमांक|enrol|नामांकन|address|पता|c/o|s/o|d/o|w/o|to,?|signature|valid|"
    r"download|issue\s*date|print\s*date|madhya\s*pradesh|dewas|kannod|khategaon|help|1947|www\.|"
    r"father|mother|पिता|माता|husband|wife|roll\s*no|samagra|समग्र|dise|scholar|mobile|mob\b|"
    r"information|सूचना|aapka|your\s*aadhar",
    re.I,
)


def _box_metrics(bbox: list[list[float]], width: int, height: int) -> tuple[float, float, float, float, float]:
    xs = [float(p[0]) for p in bbox]
    ys = [float(p[1]) for p in bbox]
    w = max(1.0, float(width or max(xs, default=1.0) or 1000.0))
    h = max(1.0, float(height or max(ys, default=1.0) or 1000.0))
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    cy = sum(ys) / len(ys)
    return x0 / w, y0 / h, x1 / w, y1 / h, cy


def _normalize_dob(raw: str) -> str:
    s = raw.translate(str.maketrans("०१२३४५६७८९", "0123456789"))
    m = re.search(r"(\d{1,2})[/\-\.](\d{1,2})[/\-\.](\d{4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{d:02d}/{mo:02d}/{y:04d}"
    y4 = re.search(r"\b(19\d\d|20[01]\d)\b", s)
    return y4.group(1) if y4 else s.strip()


def _extract_clean_12d_aadhar(text: str) -> list[str]:
    s = re.sub(r"VID\s*[:\-\.]?\s*(?:\d[\s.\-]*){14,18}", " ", text, flags=re.I)
    s = re.sub(r"\d{4}/\d{5}/\d{5}", " ", s)
    lines = [
        ln.strip()
        for ln in s.splitlines()
        if ln.strip() and not re.search(r"अनुक्रमांक|Roll\s*No|DISE|Account\s*No|APAAR", ln, re.I)
    ]
    clean_txt = "\n".join(lines)
    solid = re.sub(r"[\s.\-]", "", clean_txt)
    out: list[str] = []
    for m in re.findall(r"(?<!\d)(\d{4}[\s.\-]?\d{4}[\s.\-]?\d{4})(?!\d)", clean_txt):
        d = re.sub(r"\D", "", m)
        if len(d) != 12 or d.startswith(("2582", "2682", "2602", "1126", "0000", "2323")):
            continue
        if re.search(rf"\d{d}|{d}\d", solid):
            continue
        if d not in out:
            out.append(d)
    return out


class ExperimentalExtractorService:
    """
    OCR-dependent Structured Data Extraction service for Aadhar & Samagra documents.
    Uses GPU-trained ONNX line/row neural models on CPU alongside domain validation
    and first-name-prioritized similarity matching, returning clean JSON/dict records.
    """

    def __init__(self, cfg: Settings = default_settings) -> None:
        self.cfg = cfg
        self._lock = threading.Lock()
        self._aadhar_sess: Any = None
        self._aadhar_meta: dict[str, Any] = {}
        self._samagra_sess: Any = None
        self._samagra_meta: dict[str, Any] = {}

    def _model_dir(self) -> Path:
        return self.cfg.experimental_models_dir

    def is_available(self) -> dict[str, bool]:
        d = self._model_dir()
        return {
            "aadhar_onnx": (d / "extractor_aadhar.onnx").exists() and (d / "extractor_aadhar_meta.json").exists(),
            "samagra_onnx": (d / "extractor_samagra.onnx").exists() and (d / "extractor_samagra_meta.json").exists(),
        }

    def get_metadata(self) -> dict[str, Any]:
        d = self._model_dir()
        out: dict[str, Any] = {}
        for name in ("extractor_aadhar_meta.json", "extractor_samagra_meta.json"):
            p = d / name
            if p.exists():
                try:
                    out[name] = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    pass
        return out

    def reload(self) -> None:
        with self._lock:
            self._aadhar_sess = None
            self._aadhar_meta = {}
            self._samagra_sess = None
            self._samagra_meta = {}

    def _ensure_session(self, kind: str) -> tuple[Any, dict[str, Any]]:
        d = self._model_dir()
        onnx_p = d / f"extractor_{kind}.onnx"
        meta_p = d / f"extractor_{kind}_meta.json"
        with self._lock:
            if kind == "aadhar" and self._aadhar_sess is not None:
                return self._aadhar_sess, self._aadhar_meta
            if kind == "samagra" and self._samagra_sess is not None:
                return self._samagra_sess, self._samagra_meta
            if not onnx_p.exists() or not meta_p.exists():
                return None, {}
            try:
                import onnxruntime as ort

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 2
                opts.inter_op_num_threads = 1
                sess = ort.InferenceSession(str(onnx_p), sess_options=opts, providers=["CPUExecutionProvider"])
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                if kind == "aadhar":
                    self._aadhar_sess, self._aadhar_meta = sess, meta
                else:
                    self._samagra_sess, self._samagra_meta = sess, meta
                return sess, meta
            except Exception as exc:
                logger.warning("Failed to load experimental %s ONNX extractor: %s", kind, exc)
                return None, {}

    def _score_lines_onnx(self, sess: Any, meta: dict[str, Any], line_items: list[dict[str, Any]]) -> np.ndarray | None:
        if sess is None or not line_items:
            return None
        feats = np.stack(
            [
                featurize_ocr_line(
                    it["text"],
                    prev_text=line_items[i - 1]["text"] if i > 0 else "",
                    next_text=line_items[i + 1]["text"] if i + 1 < len(line_items) else "",
                    x0=it.get("x0", 0.0),
                    y0=it.get("y0", 0.0),
                    x1=it.get("x1", 1.0),
                    y1=it.get("y1", 1.0),
                    line_idx_norm=i / max(1, len(line_items) - 1),
                )
                for i, it in enumerate(line_items)
            ],
            axis=0,
        ).astype(np.float32)

        mean = np.asarray(meta.get("struct_mean", []), dtype=np.float32)
        std = np.asarray(meta.get("struct_std", []), dtype=np.float32)
        off = int(meta.get("struct_offset", feats.shape[1] - len(mean)))
        if len(mean) > 0 and len(mean) == len(std) and off + len(mean) == feats.shape[1]:
            feats[:, off:] = (feats[:, off:] - mean) / np.maximum(std, 1e-5)

        in_name = sess.get_inputs()[0].name
        logits = sess.run(None, {in_name: feats})[0]
        logits = logits - np.max(logits, axis=1, keepdims=True)
        ex = np.exp(logits)
        return ex / np.sum(ex, axis=1, keepdims=True)

    def extract_aadhar(
        self,
        *,
        sequence_code: str,
        page_id: str,
        document_id: str,
        project_id: str,
        batch_id: str,
        original_filename: str,
        cluster_name: str,
        cluster_id: str = "",
        effective_text: str,
        regions_json: str = "[]",
        width: int = 0,
        height: int = 0,
    ) -> dict[str, Any]:
        """Scan an Aadhar OCR document and return structured JSON dictionary."""
        raw_lines = [ln.strip() for ln in (effective_text or "").splitlines() if ln.strip()]
        line_items: list[dict[str, Any]] = []
        try:
            regions = json.loads(regions_json or "[]")
        except Exception:
            regions = []

        if regions:
            for r in regions:
                txt = (r.get("text") or "").strip()
                if not txt:
                    continue
                bbox = r.get("bbox")
                if bbox:
                    x0, y0, x1, y1, _ = _box_metrics(bbox, width, height)
                else:
                    x0, y0, x1, y1 = 0.0, 0.5, 1.0, 0.55
                line_items.append({"text": txt, "x0": x0, "y0": y0, "x1": x1, "y1": y1})
        if not line_items:
            for idx, ln in enumerate(raw_lines):
                y = idx / max(1, len(raw_lines))
                line_items.append({"text": ln, "x0": 0.0, "y0": y, "x1": 1.0, "y1": min(1.0, y + 0.03)})

        sess, meta = self._ensure_session("aadhar")
        probs = self._score_lines_onnx(sess, meta, line_items)

        # Extract Aadhar number (all spaces removed per requirement!)
        nums = _extract_clean_12d_aadhar(effective_text or "")
        if not nums and probs is not None:
            idx_num = AADHAR_LINE_LABELS.index("AADHAR_NO")
            ranked = sorted(range(len(line_items)), key=lambda i: float(probs[i, idx_num]), reverse=True)
            for i in ranked[:5]:
                cand_nums = _extract_clean_12d_aadhar(line_items[i]["text"])
                if cand_nums:
                    nums = cand_nums
                    break
        aadhar_number = nums[0] if nums else ""

        # Extract DOB
        dob = ""
        dob_line_idx = -1
        for i, ln in enumerate(raw_lines):
            m = re.search(
                r"(?:DOB|D0B|D\.O\.B|जन्म\s*तिथि|जन्म\s*तिथी|Year\s*of\s*Birth|YOB)[^0-9]{0,14}(\d{1,2}[/\-\.]\d{1,2}[/\-\.](?:19\d\d|20[01]\d|202[0-2])|(?:19\d\d|20[01]\d))",
                ln,
                re.I,
            )
            if m:
                dob = _normalize_dob(m.group(1))
                dob_line_idx = i
                break
        if not dob:
            for i, ln in enumerate(raw_lines):
                if re.search(r"issue|download|print|valid|scan", ln, re.I):
                    continue
                m = re.search(r"\b(\d{2}[/\-]\d{2}[/\-](?:19\d\d|20[01]\d|202[0-2]))\b", ln)
                if m:
                    dob = _normalize_dob(m.group(1))
                    dob_line_idx = i
                    break

        # Extract Gender
        gender = ""
        low = (effective_text or "").lower()
        if re.search(r"\bfemale\b|महिला|femaie|femak", low):
            gender = "Female"
        elif re.search(r"\bmale\b|पुरुष|परुष", low):
            gender = "Male"

        # Extract Name using ONNX NAME score + proximity to DOB/cluster
        name_candidates: list[tuple[float, str]] = []
        if probs is not None:
            idx_name = AADHAR_LINE_LABELS.index("NAME")
            for i, it in enumerate(line_items):
                t = it["text"].strip()
                if _AADHAR_BOILERPLATE.search(t) or re.search(r"\d{3,}", t) or len(t) < 3 or len(t) > 45:
                    continue
                if re.search(r"[A-Za-z]{2,}", t):
                    sc = float(probs[i, idx_name]) * 100.0
                    if cluster_name:
                        sc += 0.35 * compute_name_similarity_first_priority(cluster_name, t)["combined_similarity"]
                    name_candidates.append((sc, t))

        if dob_line_idx >= 0:
            for j in range(max(0, dob_line_idx - 6), dob_line_idx):
                cand = raw_lines[j]
                if _AADHAR_BOILERPLATE.search(cand) or re.search(r"\d{3,}", cand) or len(cand) < 3 or len(cand) > 45:
                    continue
                if re.search(r"[A-Za-z]{2,}", cand):
                    sc = 75.0
                    if cluster_name:
                        sc += 0.4 * compute_name_similarity_first_priority(cluster_name, cand)["combined_similarity"]
                    name_candidates.append((sc, cand))

        extracted_name = ""
        if name_candidates:
            name_candidates.sort(key=lambda x: x[0], reverse=True)
            extracted_name = name_candidates[0][1].strip(" :;-|.,'\"")

        sim = (
            compute_name_similarity_first_priority(cluster_name, extracted_name)["combined_similarity"]
            if (cluster_name and extracted_name)
            else 0.0
        )
        person_role = "student" if (not cluster_name or sim >= STUDENT_AADHAR_SIM_THRESHOLD) else "parent_or_family"
        is_outlier = 0
        outlier_reason = ""
        if not aadhar_number:
            is_outlier = 1
            outlier_reason = "Missing 12-digit Aadhaar number"
        elif cluster_name and extracted_name and sim < STUDENT_AADHAR_SIM_THRESHOLD:
            is_outlier = 1
            outlier_reason = f"Parent / Other Person ({sim:.0f}% match vs {cluster_name})"

        conf = 0.0
        conf += 35.0 if aadhar_number else 0.0
        conf += 25.0 if extracted_name else 0.0
        conf += 20.0 if dob else 0.0
        conf += 20.0 if gender else 0.0

        return {
            "doc_type": "Aadhar",
            "sequence_code": sequence_code,
            "page_id": page_id,
            "document_id": document_id,
            "project_id": project_id,
            "batch_id": batch_id,
            "original_filename": original_filename,
            "cluster_id": cluster_id,
            "cluster_name": cluster_name,
            "person_role": person_role,
            "name": extracted_name,
            "dob": dob,
            "gender": gender,
            "aadhar_number": aadhar_number,
            "name_similarity": round(sim, 2),
            "confidence_score": round(conf, 2),
            "is_outlier": is_outlier,
            "outlier_reason": outlier_reason,
            "used_onnx": bool(sess is not None),
        }

    def extract_samagra(
        self,
        *,
        sequence_code: str,
        page_id: str,
        document_id: str,
        project_id: str,
        batch_id: str,
        original_filename: str,
        cluster_name: str,
        cluster_id: str = "",
        effective_text: str,
        regions_json: str = "[]",
        width: int = 0,
        height: int = 0,
    ) -> dict[str, Any]:
        """
        Scan a Samagra OCR document, extract all family members' names, compare cluster_name
        against ONLY this document's members prioritizing first-name similarity, and flag
        the best match as 'student' and all others as 'family_member'.
        """
        txt = effective_text or ""
        m_fam = re.search(
            r"(?:प?रिवार\s*(?:आई\s*डी|आईडी|आईंडी)|सम[गग्रव]\s*(?:परिवार\s*)?(?:आई\s*डी|आईडी)|Family\s*ID)\s*[:ः]?\s*(\d{7,9})"
            r"|^\s*[:ः]\s*(\d{8})\s*$",
            txt,
            re.I | re.M,
        )
        family_id = (m_fam.group(1) or m_fam.group(2)) if m_fam else ""

        try:
            regions = json.loads(regions_json or "[]")
        except Exception:
            regions = []

        members: list[dict[str, Any]] = []
        seen_names: set[str] = set()

        def _clean_row_name(parts: list[str]) -> str:
            tokens = []
            for seg in re.split(r"\|", " | ".join(parts)):
                t = seg.strip()
                if not t or re.fullmatch(r"\d+", t):
                    continue
                t = re.sub(r"उपल[ब्बवपय][्]?(?:ध|य)?\s*(?:नहीं\s*)?है[।]?\s*", "", t).strip()
                if not t or re.fullmatch(r"[\[\(\{]?\s*नहीं\s*है\s*[\]\)\}]?", t):
                    continue
                if re.search(
                    r"आधार|पंजीयन|दिनांक|समग्र\s*आई|सदस्य\s*का|Janpad|Nagar\s*Pra|Nagar\s*Par|"
                    r"Kannod|Dewas|samagra\.gov|Print\s*Card|General|Registered",
                    t,
                    re.I,
                ):
                    continue
                # Drop registrar/date cells like "Paritarika Chouchan [19/01/2013]" or "[08/03/2013]"
                if re.search(r"[\[\(\{][^\]\)\}]*\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4}[^\]\)\}]*[\]\)\}]?$", t):
                    continue
                if re.fullmatch(r"[\[\(\{]?\d{1,2}[\]\)\}]?\s*[पुमपमA-Za-z\.]{0,4}", t):
                    continue
                if re.fullmatch(r"\d{2}/\d{2}/\d{4}.*", t):
                    continue
                # Strip bracketed or unmatched trailing Devanagari translation / dot markers
                t = re.sub(r"\s*[\[\(\{][^\]\)\}]*[\]\)\}]?\s*$", "", t).strip()
                t = re.sub(r"\s*[\]\)\}]\s*$", "", t).strip()
                # If mixed Latin + Devanagari in same name cell (e.g. "Rajendra Kumar Sharma राजेनद्र ..."), keep Latin name
                if re.search(r"[A-Za-z]{2,}", t) and re.search(r"[\u0900-\u097f]", t):
                    latin_only = re.sub(r"[\u0900-\u097f]+", " ", t)
                    latin_only = re.sub(r"\s+", " ", latin_only).strip(" ,.-[]()")
                    if len(latin_only) >= 3:
                        t = latin_only
                if t:
                    tokens.append(t)
            joined = " ".join(tokens).strip()
            joined = re.sub(r"\s+(?:नहीं है|महिला|पु\.?|म\.?|न\.?|प|क|b|NA)$", "", joined).strip()
            return joined.strip(" .,-|:;")

        # 1) Individual Samagra card format ("समग्र कार्ड" + "नाम: ...")
        if ("समग्र कार्ड" in txt or "समग्र सदस्य" in txt) and "परिवार के सदस्य" not in txt:
            m_sid = re.search(r"समग्र\s*आईडी\s*[:ः]?\s*(\d{9})", txt)
            m_nm = re.search(r"(?:सदस्य\s*का\s*नाम|का\s*नाम|नाम)\s*[:ः]\s*([^\n]+)", txt)
            if m_nm:
                nm = _clean_row_name([m_nm.group(1)])
                if nm:
                    members.append(
                        {
                            "member_name": nm,
                            "samagra_member_id": m_sid.group(1) if m_sid else "",
                            "model_score": 95.0,
                        }
                    )

        # 2) Family card table via bounding-box y-bands + optional ONNX line scoring
        if regions and not members:
            items = []
            for r in regions:
                t = (r.get("text") or "").strip()
                bbox = r.get("bbox")
                if not t or not bbox:
                    continue
                x0, y0, x1, y1, cy = _box_metrics(bbox, width, height)
                items.append({"text": t, "x0": x0, "y0": y0, "x1": x1, "y1": y1, "cy": cy})

            sess, meta = self._ensure_session("samagra")
            probs = self._score_lines_onnx(sess, meta, items)
            idx_row = SAMAGRA_LINE_LABELS.index("MEMBER_ROW")

            # Cluster by y-bands around 9-digit member IDs (or high MEMBER_ROW ONNX items)
            id_anchors = [
                (i, it)
                for i, it in enumerate(items)
                if re.search(r"(?<!\d)\d{9}(?!\d)", it["text"])
            ]
            for i, it in id_anchors:
                sid = re.findall(r"(?<!\d)\d{9}(?!\d)", it["text"])[0]
                band = [o for o in items if abs(o["cy"] - it["cy"]) <= 22 and o["x0"] < 0.68]
                band.sort(key=lambda o: o["x0"])
                nm = _clean_row_name([o["text"] for o in band])
                if not nm or len(nm) < 2:
                    continue
                key_n = nm.lower()
                if key_n in seen_names:
                    continue
                seen_names.add(key_n)
                m_sc = float(probs[i, idx_row]) * 100.0 if probs is not None else 85.0
                members.append({"member_name": nm, "samagra_member_id": sid, "model_score": round(m_sc, 2)})

        # 3) Fallback plain-text row extraction if regions missing
        if not members:
            for ln in txt.splitlines():
                ln_s = ln.strip()
                m_9 = re.search(r"(?<!\d)(\d{9})(?!\d)", ln_s)
                if m_9:
                    nm = _clean_row_name([ln_s.replace(m_9.group(1), " ")])
                    if nm and len(nm) >= 3 and nm.lower() not in seen_names:
                        seen_names.add(nm.lower())
                        members.append({"member_name": nm, "samagra_member_id": m_9.group(1), "model_score": 70.0})

        # Compare cluster_name ONLY against members of THIS Samagra document, prioritizing first name!
        best_idx = -1
        best_sim = -1.0
        for idx, m in enumerate(members):
            if cluster_name:
                sims = compute_name_similarity_first_priority(cluster_name, m["member_name"])
            else:
                sims = {"first_name_similarity": 0.0, "full_name_similarity": 0.0, "combined_similarity": 0.0}
            m.update(sims)
            m["member_index"] = idx + 1
            if sims["combined_similarity"] > best_sim:
                best_sim = sims["combined_similarity"]
                best_idx = idx

        for idx, m in enumerate(members):
            if idx == best_idx and best_sim >= 45.0:
                m["role"] = "student"
            else:
                m["role"] = "family_member"

        return {
            "doc_type": "Samagra",
            "sequence_code": sequence_code,
            "page_id": page_id,
            "document_id": document_id,
            "project_id": project_id,
            "batch_id": batch_id,
            "original_filename": original_filename,
            "cluster_id": cluster_id,
            "cluster_name": cluster_name,
            "family_id": family_id,
            "members": members,
        }
