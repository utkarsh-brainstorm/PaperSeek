from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass
class ExtractedEntity:
    field_name: str
    original_value: str
    normalized_value: str
    source_text: str
    confidence: float


# Weighted document type classification rules: (doc_type, [(keyword, weight), ...])
DOC_TYPE_RULES: list[tuple[str, list[tuple[str, int]]]] = [
    (
        "transfer_certificate",
        [
            ("transfer certificate", 4),
            ("school leaving certificate", 4),
            ("leaving certificate", 3),
            ("स्थानांतरण प्रमाण", 4),
            ("स्थानान्तरण प्रमाण", 4),
            ("tc no", 2),
            ("t.c.", 2),
            ("reasons for leaving", 2),
            ("promoted to higher class", 2),
        ],
    ),
    (
        "migration_certificate",
        [
            ("migration certificate", 5),
            ("no objection in his/her joining", 3),
            ("प्रवजन प्रमाण", 4),
        ],
    ),
    (
        "marksheet",
        [
            ("marks statement cum certificate", 5),
            ("statement of marks", 4),
            ("marks statement", 4),
            ("अंक विवरणिका", 4),
            ("अंक सूची", 4),
            ("अंकपत्र", 4),
            ("marksheet", 4),
            ("mark sheet", 4),
            ("grade card", 3),
            ("report card", 3),
            ("secondary school examination", 2),
            ("marks obtained", 2),
            ("total marks", 2),
        ],
    ),
    (
        "birth_certificate",
        [
            ("birth certificate", 5),
            ("certificate of birth", 5),
            ("जन्म प्रमाण पत्र", 5),
            ("जन्म प्रमाणपत्र", 5),
            ("जन्म एवं मृत्यु", 4),
            ("registrar of births", 3),
            ("birth registration", 3),
        ],
    ),
    (
        "admission_form",
        [
            ("admission form", 5),
            ("application for admission", 4),
            ("admission application", 4),
            ("प्रवेश पत्र", 4),
            ("प्रवेश आवेदन", 4),
            ("प्रवेश फार्म", 4),
            ("scholar register", 3),
        ],
    ),
    (
        "samagra_id",
        [
            ("समग्र परिवार", 5),
            ("समग्र सामाजिक सुरक्षा", 5),
            ("samagra samajik suraksha", 5),
            ("परिवार आईडी", 3),
            ("samagra", 3),
        ],
    ),
    (
        "identity_document",
        [
            ("unique identification authority", 4),
            ("भारतीय विशिष्ट पहचान प्राधिकरण", 4),
            ("aadhaar", 4),
            ("aadhar", 4),
            ("आधार", 4),
            ("uidai", 4),
            ("pan card", 4),
            ("voter id", 4),
            ("identity card", 3),
            ("पहचान पत्र", 3),
        ],
    ),
    (
        "address_proof",
        [
            ("domicile certificate", 4),
            ("residence certificate", 4),
            ("ration card", 4),
            ("निवास प्रमाण", 4),
            ("मूल निवास", 4),
            ("राशन कार्ड", 4),
            ("electricity bill", 3),
        ],
    ),
]


# Form labels / boilerplate phrases that must NEVER be captured as entity values
_NOISE_VALUES = {
    "name",
    "naam",
    "का नाम",
    "नाम",
    "माता का नाम",
    "पिता का नाम",
    "father name",
    "father's name",
    "mother name",
    "mother's name",
    "guardian name",
    "school",
    "विद्यालय",
    "teacher",
    "class",
    "class teacher",
    "section",
    "session",
    "adm no",
    "adm",
    "principal",
    "date of birth",
    "date",
    "in words",
    "in figures",
    "failed",
    "passed",
    "yes",
    "no",
    "indian",
    "hindu",
    "obc",
    "gen",
    "sc",
    "st",
    "sub caste",
    "nationality",
    "remarks",
    "signature",
    "roll no",
    "roll",
    "regn no",
    "admission no",
    "tc no",
    "male",
    "female",
    "english",
    "hindi",
    "maths",
    "science",
    "sanskrit",
    "social science",
}

_FORM_QUESTION_LINE_RE = re.compile(
    r"^\s*(?:\d{1,2}\s*[.)]\s*)?(?:Whether|Reason|Reasons|Month\s+up|School/Board|Date\s+of\s+first|Class\s+in\s+which|Subjects\s+studied|Total\s+working|Number\s+of|General\s+conduct|Any\s+fee|NCC|Games\s+played|If\s+so|Nationality|Schedule\s+Caste|Sub\s+Caste|Guardian\s+Declaration|This\s+is\s+to\s+certify\s+that\s*$)",
    re.IGNORECASE,
)


def normalize_text(text: str) -> str:
    if not text:
        return ""
    cleaned = unicodedata.normalize("NFC", text)
    cleaned = re.sub(r"[ \t\r\f\v]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def normalize_entity_value(value: str) -> str:
    v = unicodedata.normalize("NFC", value).strip().lower()
    v = re.sub(r"[._!]+", " ", v)
    v = re.sub(r"\s+", " ", v)
    return v.strip(" .,:;-|/\\!")


def classify_document(text: str, filename: str = "") -> tuple[str, float]:
    combined = f"{filename}\n{text}".lower()
    best_type = "other"
    best_score = 0

    for doc_type, weighted_keywords in DOC_TYPE_RULES:
        score = sum(w for kw, w in weighted_keywords if kw in combined)
        if score > best_score:
            best_score = score
            best_type = doc_type

    if best_score < 2:
        return "other", 0.3
    confidence = min(0.98, 0.55 + 0.06 * best_score)
    return best_type, round(confidence, 2)


def _is_noise_value(val: str) -> bool:
    norm = normalize_entity_value(val)
    if not norm or len(norm) < 2:
        return True
    if norm in _NOISE_VALUES:
        return True
    if any(
        frag in norm
        for frag in (
            "in which the pupil",
            "annual examination",
            "last taken with result",
            "school dues",
            "reasons for",
            "first admission",
            "class teacher",
            "sub caste",
            "schedule caste",
            "in figures",
            "in words",
            "father's/guardian's",
            "mother's name",
            "student name",
            "name of pupil",
        )
    ):
        return True
    return False


def _clean_captured_value(val: str) -> str:
    val = re.sub(r"\.{2,}", " ", val)
    val = re.sub(r"\s+", " ", val).strip(" :;-|.\t\n…·•,")
    # Cut trailing common label starts if line wrapped multiple fields
    val = re.split(
        r"\s+(?:Father'?s?|Mother'?s?|Guardian'?s?|DOB|Date\s+of\s+Birth|Class|Adm\.?|Admission|Roll\s+No|Phone|Mobile|Address|Nationality|पिता|माता|जन्म|पता|कक्षा)\b",
        val,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip(" :;-|.…·•,")
    return val


def _looks_like_person_name(val: str) -> bool:
    if _is_noise_value(val):
        return False
    if any(ch.isdigit() for ch in val):
        return False
    words = [w for w in val.split() if len(w) >= 2]
    if not words or len(words) > 5:
        return False
    # Reject single short lowercase/all-caps noise words like "YES", "NO", "VII"
    if len(words) == 1 and len(words[0]) < 4:
        return False
    # Must contain mostly letters (English or Devanagari)
    alpha_count = sum(1 for ch in val if ch.isalpha() or ("\u0900" <= ch <= "\u097F"))
    return alpha_count >= max(3, int(len(val.replace(" ", "")) * 0.7))


def _normalize_date(raw: str) -> str:
    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", raw)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000 if y < 35 else 1900
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return normalize_entity_value(raw)


def _preprocess_ocr_line(line: str) -> str:
    """Fix common OCR spacing merges like 'Mother's NameSunita' -> 'Mother's Name: Sunita'."""
    line = re.sub(
        r"(Mother'?s?\s*Name|(?<![A-Za-z])(?:Fa)?ther'?s?(?:/Guardian'?s?)?\s*Name|Name\s*of\s*Pupil)\s*(?=[A-Z\u0900-\u097F])",
        r"\1: ",
        line,
        flags=re.IGNORECASE,
    )
    return line


def extract_entities(text: str) -> list[ExtractedEntity]:
    if not text or not text.strip():
        return []

    norm_text = normalize_text(text)
    entities: list[ExtractedEntity] = []
    seen: set[tuple[str, str]] = set()

    def add_entity(field_name: str, raw_val: str, source_line: str, conf: float, norm_fn=None) -> None:
        val = _clean_captured_value(raw_val)
        if not val or len(val) < 2 or len(val) > 130:
            return
        if _is_noise_value(val):
            return
        if field_name in ("student_name", "person_name", "father_name", "mother_name"):
            # Split merged CamelCase names like "RupeshAshapure" -> "Rupesh Ashapure" (require 3+ lowercase letters before Upper)
            val = re.sub(r"([a-z]{3,})([A-Z])", r"\1 \2", val)
            if not _looks_like_person_name(val):
                return
        norm_val = norm_fn(val) if norm_fn else normalize_entity_value(val)
        if not norm_val:
            return
        key = (field_name, norm_val)
        if key in seen:
            return
        seen.add(key)
        entities.append(
            ExtractedEntity(
                field_name=field_name,
                original_value=val,
                normalized_value=norm_val,
                source_text=source_line.strip()[:200],
                confidence=conf,
            )
        )

    raw_lines = [ln.strip() for ln in norm_text.splitlines() if ln.strip()]
    lines = [_preprocess_ocr_line(ln) for ln in raw_lines]

    # Single-line label patterns
    label_patterns: list[tuple[str, str, float]] = [
        (
            "student_name",
            r"(?:Name\s+of\s+(?:the\s+)?(?:Student|Child|Candidate|Applicant|Pupil)|Student'?s?\s*Name|Candidate'?s?\s*Name|This\s+is\s+to\s+certify\s+that(?:\s+Mast\.?/?\s*Miss\.?\s*[:\-–]*)?|छात्र/छात्रा\s+का\s+नाम|छात्र\s+का\s+नाम|छात्रा\s+का\s+नाम|विद्यार्थी\s+का\s+नाम|बच्चे\s+का\s+नाम|आवेदक\s+का\s+नाम)\s*[:\-–.]*\s*(.+)",
            0.90,
        ),
        (
            "person_name",
            r"^(?:Name|नाम)\s*[:\-–]\s*(.+)",
            0.80,
        ),
        (
            "father_name",
            r"(?:(?<![A-Za-z])(?:Fa)?ther'?s?(?:/Guardian'?s?)?\s*Name|Father\s*Name|S/O|D/O|and\s+Shri|पिता\s*(?:/संरक्षक)?\s*का\s*नाम|पिता\s*:)\s*[:\-–.]*\s*(.+)",
            0.88,
        ),
        (
            "mother_name",
            r"(?:Mother'?s?\s*Name|Mother\s*Name|Son/Daughter\s+of\s+Smt\.?|माता\s*का\s*नाम|माता\s*:)\s*[:\-–.]*\s*(.+)",
            0.88,
        ),
        (
            "admission_number",
            r"(?:Admission\s*(?:No\.?|Number|#)|Adm\.?\s*(?:No\.?|Ser\.?\s*No\.?)|Scholar\s*(?:No\.?|Register\s*No\.?)|Enrollment\s*No\.?|प्रवेश\s*(?:क्रमांक|संख्या)|नामांकन\s*(?:क्रमांक|संख्या))\s*[:\-–.]*\s*([A-Za-z0-9/\-]{2,32})",
            0.92,
        ),
        (
            "roll_number",
            r"(?:Roll\s*(?:No\.?|Number)|अनुक्रमांक)\s*[:\-–.]*\s*([A-Za-z0-9/\-]{4,24})",
            0.90,
        ),
        (
            "certificate_number",
            r"(?:Certificate\s*(?:No\.?|Number)|Cert\.?\s*No\.?|TC\s*No\.?|T\.C\.\s*No\.?|Regn\.?\s*No\.?|Registration\s*No\.?|प्रमाण\s*पत्र\s*(?:क्रमांक|संख्या)|पंजीयन\s*(?:क्रमांक|संख्या))\s*[:\-–.,]*\s*([A-Za-z0-9/\-]{3,36})",
            0.89,
        ),
        (
            "family_id",
            r"(?:(?:परिवार\s*)?आईडी|Family\s*ID|Samagra\s*ID)\s*[:\-–.]*\s*(\d{6,14})",
            0.88,
        ),
        (
            "class_grade",
            r"^(?:Class|Grade|Standard|Std\.?|कक्षा)\s*[:\-–.]*\s*(Nursery|LKG|UKG|KG|[0-9]{1,2}(?:st|nd|rd|th)?|[IVX]{1,4})\b",
            0.84,
        ),
        (
            "address",
            r"(?:Permanent\s*Address|Residential\s*Address|Address|पता|निवासी|स्थायी\s*पता)\s*[:\-–]\s*(.+)",
            0.84,
        ),
        (
            "date_of_birth",
            r"(?:Date\s*of\s*Birth|D\.?O\.?B\.?|Birth\s*Date|जन्म\s*(?:तिथि|दिनांक))[^0-9\n]{0,45}([0-9]{1,2}[./\-][0-9]{1,2}[./\-][0-9]{2,4}|[0-9]{4}[./\-][0-9]{1,2}[./\-][0-9]{1,2}|[0-9]{1,2}\s+[A-Za-z]{3,9}\s+[0-9]{4})",
            0.93,
        ),
        (
            "document_date",
            r"(?:Issue\s*Date|Date\s*of\s*Issue|Date)\s*[:\-–]\s*([0-9]{1,2}[./\-][0-9]{1,2}[./\-][0-9]{2,4})",
            0.82,
        ),
    ]

    # Multi-line standalone label triggers (label on line i, value on line i+1 or i+2)
    multiline_labels: list[tuple[str, re.Pattern[str], float]] = [
        ("student_name", re.compile(r"^(?:(?:Th)?is\s+is\s+to\s+certify\s+that(?:\s+Mast\.?/?\s*Miss\.?\s*[:\-–]*)?|Name\s+of\s+Pupil|Student'?s?\s*Name|छात्र/?छात्रा\s+का\s+नाम)\s*[:\-–.]*$", re.I), 0.88),
        ("mother_name", re.compile(r"^(?:Mother'?s?\s*Name|माता\s*का\s*नाम)\s*[:\-–.]*$", re.I), 0.87),
        ("father_name", re.compile(r"^(?:(?<![A-Za-z])(?:Fa)?ther'?s?(?:/Guardian'?s?)?\s*Name|पिता(?:/संरक्षक)?\s*का\s*नाम)\s*[:\-–.]*$", re.I), 0.87),
        ("roll_number", re.compile(r"^(?:Roll\s*No\.?|अनुक्रमांक)\s*[:\-–.]*$", re.I), 0.88),
        ("school_name", re.compile(r"^(?:School|विद्यालय)\s*[:\-–.]*$", re.I), 0.82),
    ]

    for idx, line in enumerate(lines):
        # Skip numbered form question lines for label-value extraction unless it has an explicit date/number field
        is_form_question = bool(_FORM_QUESTION_LINE_RE.match(line))

        if not is_form_question:
            for field_name, pattern, conf in label_patterns:
                m = re.search(pattern, line, flags=re.IGNORECASE)
                if m:
                    raw_val = m.group(1)
                    if field_name in ("date_of_birth", "document_date"):
                        add_entity(field_name, raw_val, line, conf, norm_fn=_normalize_date)
                    else:
                        add_entity(field_name, raw_val, line, conf)

        # Multi-line lookahead (for CBSE marksheets & TCs where label sits above value)
        for field_name, pat, conf in multiline_labels:
            if pat.match(line):
                for look in range(1, 4):
                    if idx + look >= len(lines):
                        break
                    cand = lines[idx + look]
                    # Skip intermediate English/Hindi duplicate label or single-digit OCR artifact
                    if len(cand) <= 2 or any(p.match(cand) for _, p, _ in multiline_labels):
                        continue
                    if field_name == "roll_number":
                        if re.fullmatch(r"[A-Za-z0-9/\-]{4,20}", cand):
                            add_entity(field_name, cand, f"{line} -> {cand}", conf)
                        break
                    elif field_name == "school_name":
                        if len(cand) >= 5 and not _is_noise_value(cand):
                            add_entity(field_name, cand, f"{line} -> {cand}", conf)
                        break
                    else:
                        if _looks_like_person_name(cand):
                            add_entity(field_name, cand, f"{line} -> {cand}", conf)
                        break

        # Clean school name detection (exclude form prompts, exam titles, and bare 'School')
        if not is_form_question and re.search(
            r"\b(?:Vidya\s+Mandir|Academy|Convent|Public\s+School|High\s+School|Higher\s+Secondary|English\s+Medium\s+School|Vidyalaya)\b|उच्चतर\s+माध्यमिक\s+विद्यालय",
            line,
            flags=re.IGNORECASE,
        ):
            if len(line) <= 95 and not re.search(r"examination|परीक्षा|board|बोर्ड|reasons|dues|admission\s+in", line, re.I):
                cleaned_school = re.sub(r"^(?:S?tudent\s+of|To\s+The\s+Principal,?\s*)", "", line, flags=re.I).strip()
                add_entity("school_name", cleaned_school, line, 0.80)

        # Phone numbers (Indian 10-digit)
        for pm in re.finditer(r"(?:\+91[\s\-]?)?([6-9]\d{9})\b", line):
            add_entity("phone_number", pm.group(1), line, 0.91)

        # Aadhaar-style 12-digit grouped number
        for am in re.finditer(r"\b(\d{4}[\s\-]\d{4}[\s\-]\d{4})\b", line):
            digits = re.sub(r"\D", "", am.group(1))
            add_entity("id_number", am.group(1), line, 0.86, norm_fn=lambda _: digits)

    return entities
