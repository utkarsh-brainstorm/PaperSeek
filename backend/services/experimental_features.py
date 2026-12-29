from __future__ import annotations

import math
import re
import unicodedata
import zlib
from typing import Any

import numpy as np
from rapidfuzz import fuzz

DOC_CLASSES = ["Aadhar", "TC", "Samagra", "Marksheet"]
AADHAR_LINE_LABELS = ["O", "NAME", "DOB", "GENDER", "AADHAR_NO"]
SAMAGRA_LINE_LABELS = ["O", "MEMBER_ROW", "FAMILY_ID_HEADER"]
STUDENT_AADHAR_SIM_THRESHOLD = 65.0

WORD_HASH_DIM = 1536
CHAR_HASH_DIM = 2048
STRUCT_DIM = 40
DOC_FEAT_DIM = WORD_HASH_DIM + CHAR_HASH_DIM + STRUCT_DIM  # 3624

LINE_HASH_DIM = 256
LINE_STRUCT_DIM = 48
LINE_FEAT_DIM = LINE_HASH_DIM + LINE_STRUCT_DIM  # 304


_ANCHOR_PHRASES = [
    ("aadhar", "unique identification authority of india"),
    ("aadhar", "government of india aadhaar"),
    ("aadhar", "मेरा आधार मेरी पहचान"),
    ("aadhar", "भारतीय विशिष्ट पहचान प्राधिकरण"),
    ("aadhar", "your aadhaar no"),
    ("tc", "transfer certificate"),
    ("tc", "school leaving certificate"),
    ("tc", "स्थानान्तरण प्रमाण पत्र"),
    ("tc", "स्थानांतरण प्रमाण पत्र"),
    ("tc", "शिक्षा संहिता भाग 3 फार्म 4"),
    ("samagra", "समग्र परिवार कार्ड"),
    ("samagra", "समग्र सामाजिक सुरक्षा मिशन"),
    ("samagra", "परिवार के सदस्यों की जानकारी"),
    ("samagra", "samagra samajik suraksha"),
    ("marksheet", "marks statement cum certificate"),
    ("marksheet", "वार्षिक परीक्षा समग्र प्रगति पत्रक"),
    ("marksheet", "annual exam result"),
    ("marksheet", "high school certificate examination"),
    ("marksheet", "performance card session"),
]

_SUBJECT_WORDS = (
    "english",
    "hindi",
    "mathematics",
    "maths",
    "science",
    "social science",
    "sanskrit",
    "अंग्रेजी",
    "हिंदी",
    "गणित",
    "विज्ञान",
    "संस्कृत",
    "सामाजिक",
)


def _hash_idx(token: str, dim: int, salt: int = 0) -> tuple[int, float]:
    h = zlib.crc32(f"{salt}:{token}".encode("utf-8", errors="ignore"))
    idx = h % dim
    sign = 1.0 if ((h >> 31) & 1) == 0 else -1.0
    return idx, sign


def normalize_ocr_for_ml(text: str) -> str:
    if not text:
        return ""
    s = unicodedata.normalize("NFC", text).lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _l2_norm(vec: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(vec))
    if n > 1e-8:
        return vec / n
    return vec


def featurize_document(text: str, filename: str = "") -> np.ndarray:
    """
    Deterministic, pure-NumPy OCR feature extractor shared identically between
    GPU training (ds_env) and CPU ONNX runtime inference (.venv).
    """
    raw = text or ""
    norm = normalize_ocr_for_ml(raw)
    combined = f"{normalize_ocr_for_ml(filename)} {norm}".strip()
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]

    # 1. Word 1-2 grams (hashed TF with sublinear log scaling + L2 normalization)
    w_vec = np.zeros(WORD_HASH_DIM, dtype=np.float32)
    tokens = re.findall(r"[a-z\u0900-\u097f0-9]{2,}", combined)
    for i, tok in enumerate(tokens):
        idx, sgn = _hash_idx(tok, WORD_HASH_DIM, salt=11)
        w_vec[idx] += sgn
        if i + 1 < len(tokens):
            bg = f"{tok}_{tokens[i + 1]}"
            b_idx, b_sgn = _hash_idx(bg, WORD_HASH_DIM, salt=29)
            w_vec[b_idx] += 0.85 * b_sgn
    w_vec = np.sign(w_vec) * np.log1p(np.abs(w_vec))
    w_vec = _l2_norm(w_vec)

    # 2. Character 3-5 grams inside word boundaries (handles Devanagari/English OCR typos)
    c_vec = np.zeros(CHAR_HASH_DIM, dtype=np.float32)
    for tok in tokens[:450]:
        padded = f"<{tok}>"
        tlen = len(padded)
        for n in (3, 4, 5):
            if tlen < n:
                continue
            for pos in range(tlen - n + 1):
                cg = padded[pos : pos + n]
                idx, sgn = _hash_idx(cg, CHAR_HASH_DIM, salt=53 + n)
                c_vec[idx] += sgn
    c_vec = np.sign(c_vec) * np.log1p(np.abs(c_vec))
    c_vec = _l2_norm(c_vec)

    # 3. Structural & domain cues (40 dims)
    s_vec = np.zeros(STRUCT_DIM, dtype=np.float32)
    n_chars = max(1, len(norm))
    n_digits = sum(ch.isdigit() for ch in raw)
    n_dev = sum("\u0900" <= ch <= "\u097f" for ch in raw)
    n_lat = sum("a" <= ch <= "z" or "A" <= ch <= "Z" for ch in raw)
    n_upper = sum("A" <= ch <= "Z" for ch in raw)

    s_vec[0] = math.log1p(len(norm)) / 10.0
    s_vec[1] = math.log1p(len(tokens)) / 7.0
    s_vec[2] = math.log1p(len(lines)) / 6.0
    s_vec[3] = n_digits / n_chars
    s_vec[4] = n_dev / n_chars
    s_vec[5] = n_lat / n_chars
    s_vec[6] = n_upper / max(1, n_lat)
    s_vec[7] = min(1.0, len(re.findall(r"(?<!\d)\d{4}[\s.\-]?\d{4}[\s.\-]?\d{4}(?!\d)", raw)) / 3.0)
    s_vec[8] = min(1.0, len(re.findall(r"\bvid\b", norm)) / 2.0)
    s_vec[9] = min(1.0, len(re.findall(r"(?<!\d)\d{9}(?!\d)", raw)) / 6.0)
    s_vec[10] = min(1.0, len(re.findall(r"(?<!\d)\d{8}(?!\d)", raw)) / 3.0)
    s_vec[11] = min(1.0, raw.count("[") / 6.0)
    s_vec[12] = min(1.0, len(re.findall(r"\b\d{1,2}/\d{1,2}/(?:19|20)\d{2}\b", raw)) / 5.0)
    s_vec[13] = min(1.0, raw.count("%") / 4.0)
    s_vec[14] = min(1.0, sum(1 for sw in _SUBJECT_WORDS if sw in norm) / 5.0)
    s_vec[15] = min(1.0, len(re.findall(r"\b(?:a\+|b\+|c\+|a1|a2|b1|b2|c1|c2|pass|distn)\b", norm)) / 5.0)
    s_vec[16] = min(1.0, len(re.findall(r"समग्र|samagra|samgra|परिवार|सदस्य|आईडी", norm)) / 5.0)
    s_vec[17] = min(1.0, len(re.findall(r"आधार|aadhaar|aadhar|uidai|enrol|नामांकन|पहचान", norm)) / 5.0)
    s_vec[18] = min(1.0, len(re.findall(r"स्थाना|रथाना|transfer|leaving|चरित्र|चेचक|टीका|स्कॉलर|scholar|conduct", norm)) / 5.0)
    s_vec[19] = min(1.0, len(re.findall(r"marks|marksheet|प्रगति|अंक|पूर्णांक|प्राप्तांक|लिखित|अर्धवार्षिक|प्रोजेक्ट|examination|session", norm)) / 5.0)
    s_vec[20] = 1.0 if ("sssm" in norm or "samagra" in norm or "समग्र" in norm) and ("परिवार" in norm or "सदस्य" in norm) else 0.0

    # Anchor fuzzy similarities (indices 21..39)
    probe = norm[:1600]
    for k, (_grp, anchor) in enumerate(_ANCHOR_PHRASES):
        if 21 + k >= STRUCT_DIM:
            break
        s_vec[21 + k] = fuzz.partial_ratio(anchor, probe) / 100.0

    return np.concatenate([w_vec, c_vec, s_vec]).astype(np.float32)


def featurize_ocr_line(
    line_text: str,
    *,
    prev_text: str = "",
    next_text: str = "",
    x0: float = 0.0,
    y0: float = 0.0,
    x1: float = 1.0,
    y1: float = 1.0,
    line_idx_norm: float = 0.5,
) -> np.ndarray:
    """
    Pure-NumPy featurizer for individual OCR lines / layout regions used by
    the structured extraction ONNX models (Aadhar & Samagra).
    """
    raw = (line_text or "").strip()
    low = normalize_ocr_for_ml(raw)
    prev_low = normalize_ocr_for_ml(prev_text)
    next_low = normalize_ocr_for_ml(next_text)

    h_vec = np.zeros(LINE_HASH_DIM, dtype=np.float32)
    tokens = re.findall(r"[a-z\u0900-\u097f0-9]{2,}", low)
    for tok in tokens:
        idx, sgn = _hash_idx(tok, LINE_HASH_DIM, salt=101)
        h_vec[idx] += sgn
        padded = f"<{tok}>"
        for pos in range(max(0, len(padded) - 2)):
            c_idx, c_sgn = _hash_idx(padded[pos : pos + 3], LINE_HASH_DIM, salt=131)
            h_vec[c_idx] += 0.6 * c_sgn
    for ptok in re.findall(r"[a-z\u0900-\u097f]{3,}", prev_low)[:6]:
        idx, sgn = _hash_idx(f"PREV:{ptok}", LINE_HASH_DIM, salt=151)
        h_vec[idx] += 0.5 * sgn
    for ntok in re.findall(r"[a-z\u0900-\u097f]{3,}", next_low)[:6]:
        idx, sgn = _hash_idx(f"NEXT:{ntok}", LINE_HASH_DIM, salt=167)
        h_vec[idx] += 0.5 * sgn
    h_vec = _l2_norm(np.sign(h_vec) * np.log1p(np.abs(h_vec)))

    s_vec = np.zeros(LINE_STRUCT_DIM, dtype=np.float32)
    n_ch = max(1, len(raw))
    n_dig = sum(c.isdigit() for c in raw)
    n_dev = sum("\u0900" <= c <= "\u097f" for c in raw)
    n_alpha = sum(c.isalpha() and not ("\u0900" <= c <= "\u097f") for c in raw)
    words = raw.split()

    s_vec[0] = float(np.clip(x0, 0.0, 1.0))
    s_vec[1] = float(np.clip(y0, 0.0, 1.0))
    s_vec[2] = float(np.clip(x1, 0.0, 1.0))
    s_vec[3] = float(np.clip(y1, 0.0, 1.0))
    s_vec[4] = float(np.clip(line_idx_norm, 0.0, 1.0))
    s_vec[5] = min(1.0, len(raw) / 60.0)
    s_vec[6] = min(1.0, len(words) / 10.0)
    s_vec[7] = n_dig / n_ch
    s_vec[8] = n_dev / n_ch
    s_vec[9] = n_alpha / n_ch
    s_vec[10] = 1.0 if re.search(r"(?<!\d)\d{4}[\s.\-]?\d{4}[\s.\-]?\d{4}(?!\d)", raw) else 0.0
    s_vec[11] = 1.0 if re.search(r"\bvid\b|(?:\d[\s.\-]*){15,18}", low) else 0.0
    s_vec[12] = 1.0 if re.search(r"(?<!\d)\d{9}(?!\d)", raw) else 0.0
    s_vec[13] = 1.0 if re.search(r"(?<!\d)\d{8}(?!\d)", raw) else 0.0
    s_vec[14] = 1.0 if re.search(r"(?:dob|d0b|जन्म|year\s*of\s*birth|yob)", low) else 0.0
    s_vec[15] = 1.0 if re.search(r"\d{1,2}[/\-\.]\d{1,2}[/\-\.](?:19|20)\d{2}", raw) else 0.0
    s_vec[16] = 1.0 if re.search(r"\b(?:male|female|femak|femaie)\b|पुरुष|महिला|परुष", low) else 0.0
    s_vec[17] = 1.0 if re.search(r"government|भारत\s*सरकार|uidai|unique\s*identification|आधार|aadhaar|aadhar|मेरा", low) else 0.0
    s_vec[18] = 1.0 if re.search(r"\b(?:s/o|d/o|w/o|c/o|to)\b|आत्मज|आत्मजा|पुत्र|पुत्री|पिता|माता|father|mother|address|पता", low) else 0.0
    s_vec[19] = 1.0 if re.search(r"enrol|नामांकन|issue|download|print|valid|help@|1947|www\.", low) else 0.0
    s_vec[20] = 1.0 if re.search(r"dob|d0b|जन्म|year\s*of\s*birth", next_low) else 0.0
    s_vec[21] = 1.0 if re.search(r"dob|d0b|जन्म", prev_low) else 0.0
    s_vec[22] = 1.0 if re.search(r"^to[,:\.]?$|भारत\s*सरकार|government", prev_low) else 0.0
    s_vec[23] = 1.0 if re.search(r"your\s*aadhaar|आधार\s*क्रमांक", prev_low) else 0.0
    s_vec[24] = 1.0 if "[" in raw or "]" in raw else 0.0
    s_vec[25] = 1.0 if re.search(r"उपल[ब्बपय]|आधार\s*न", low) else 0.0
    s_vec[26] = 1.0 if re.search(r"janpad|nagar\s*praishad|kannod|dewas", low) else 0.0
    s_vec[27] = 1.0 if re.search(r"परिवार\s*आईडी|family\s*id|मुखिया", low) else 0.0
    s_vec[28] = 1.0 if 1 <= len(words) <= 4 and n_dig == 0 and n_alpha >= 3 else 0.0
    s_vec[29] = 1.0 if re.search(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3}$", raw) else 0.0
    s_vec[30] = 1.0 if re.search(r"^[A-Z\s]{3,35}$", raw) else 0.0
    s_vec[31] = 1.0 if re.search(r"\b(?:2582|2682|2602|1126)\d{6,}", raw.replace(" ", "")) else 0.0

    return np.concatenate([h_vec, s_vec]).astype(np.float32)


# ---------------------------------------------------------------------------
# First-name-prioritized phonetic Devanagari/Latin Name Similarity
# ---------------------------------------------------------------------------

_CONS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "k", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f",
}
_VOWELS_INDEP = {"अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au"}
_MATRAS = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ं": "n", "ँ": "n", "ः": "h", "्": "", "़": ""}


def devanagari_to_latin(text: str) -> str:
    out: list[str] = []
    for i, ch in enumerate(text):
        if ch in _CONS:
            out.append(_CONS[ch])
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if nxt not in _MATRAS and nxt != "्" and nxt.isalpha():
                out.append("a")
        elif ch in _VOWELS_INDEP:
            out.append(_VOWELS_INDEP[ch])
        elif ch in _MATRAS:
            out.append(_MATRAS[ch])
        else:
            out.append(ch)
    return "".join(out)


def normalize_person_name_phonetic(name: str) -> str:
    s = re.sub(r"\[.*?\]|\(.*?\)|\{.*?\}", " ", name or "")
    s = devanagari_to_latin(s).lower()
    s = (
        s.replace("w", "v")
        .replace("ee", "i")
        .replace("oo", "u")
        .replace("aa", "a")
        .replace("sh", "s")
        .replace("ph", "f")
        .replace("z", "j")
    )
    s = re.sub(r"[^a-z\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def compute_name_similarity_first_priority(cluster_name: str, candidate_name: str) -> dict[str, float]:
    """
    Calculate similarity between cluster name and member name, prioritizing first-name matching
    so students listed with father's name / nickname / spelling variants on Samagra outscore parents/siblings.
    Returns percentages (0..100).
    """
    # Strip bracketed Hindi for primary Latin compare, but also score full phonetic Hindi if Latin missing
    cl_norm = normalize_person_name_phonetic(cluster_name)
    # Extract both main text and bracketed text for candidate
    cand_main = normalize_person_name_phonetic(candidate_name)
    brackets = " ".join(re.findall(r"\[([^\]]+)\]|\(([^\)]+)\)", candidate_name or "")) if False else ""
    bracket_parts = [m[0] or m[1] for m in re.findall(r"\[([^\]]+)\]|\(([^\)]+)\)", candidate_name or "")]
    cand_bracket = normalize_person_name_phonetic(" ".join(bracket_parts))

    cands = [c for c in (cand_main, cand_bracket) if c]
    if not cl_norm or not cands:
        return {"first_name_similarity": 0.0, "full_name_similarity": 0.0, "combined_similarity": 0.0}

    cl_tokens = cl_norm.split()
    cl_first = cl_tokens[0]

    best_first = 0.0
    best_full = 0.0
    best_comb = 0.0

    for c_norm in cands:
        c_tokens = c_norm.split()
        if not c_tokens:
            continue
        c_first = c_tokens[0]
        fn_sim = float(max(fuzz.ratio(cl_first, c_first), fuzz.partial_ratio(cl_first, c_first) if len(cl_first) >= 4 and len(c_first) >= 4 else 0.0))
        # Also handle merged FirstLast like "AtharvVijay" or "GopiLovanshi"
        if len(c_tokens) == 1 and len(c_first) > len(cl_first) + 2:
            fn_sim = max(fn_sim, float(fuzz.ratio(cl_first, c_first[: len(cl_first) + 1])))

        full_sim = float(
            max(
                fuzz.token_sort_ratio(cl_norm, c_norm),
                fuzz.token_set_ratio(cl_norm, c_norm),
            )
        )
        # Strict 80% first-name weight + 20% full-name weight so shared parent surnames don't dominate
        combined = min(100.0, round(0.80 * fn_sim + 0.20 * full_sim, 2))
        if combined > best_comb:
            best_comb = combined
            best_first = round(fn_sim, 2)
            best_full = round(full_sim, 2)

    return {
        "first_name_similarity": best_first,
        "full_name_similarity": best_full,
        "combined_similarity": best_comb,
    }
