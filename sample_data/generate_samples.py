from __future__ import annotations

import random
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_EN = "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"
FONT_EN_BOLD = "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"
FONT_HI = "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"
FONT_HAND = "/usr/share/fonts/opentype/urw-base35/Z003-MediumItalic.otf"


def _load_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    if Path(path).exists():
        return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _create_page_image(
    lines: list[tuple[str, str, int]],
    *,
    width: int = 1240,
    height: int = 1754,
    bg_color: tuple[int, int, int] = (250, 249, 245),
    rotate_deg: float = 0.0,
    blur_radius: float = 0.0,
    add_stamp: str = "",
) -> Image.Image:
    img = Image.new("RGB", (width, height), bg_color)
    draw = ImageDraw.Draw(img)

    # Subtle page border
    draw.rectangle([45, 45, width - 45, height - 45], outline=(180, 180, 175), width=2)

    y = 95
    for text, style, size in lines:
        if style == "hi":
            # Draw mixed Latin/Devanagari segments cleanly using the matching font
            import re
            x = 85
            f_hi = _load_font(FONT_HI, size)
            f_en = _load_font(FONT_EN, size)
            for seg in re.findall(r"[\u0900-\u097F\s]+|[^\u0900-\u097F]+", text):
                if not seg:
                    continue
                is_dev = bool(re.search(r"[\u0900-\u097F]", seg))
                fnt = f_hi if is_dev else f_en
                draw.text((x, y), seg, font=fnt, fill=(24, 24, 28))
                bbox = draw.textbbox((x, y), seg, font=fnt)
                x = bbox[2] + 2
        else:
            if style == "bold":
                font = _load_font(FONT_EN_BOLD, size)
            elif style == "hand":
                font = _load_font(FONT_HAND, size)
            else:
                font = _load_font(FONT_EN, size)
            draw.text((85, y), text, font=font, fill=(24, 24, 28))
        y += int(size * 1.75)

    if add_stamp:
        stamp_font = _load_font(FONT_EN_BOLD, 24)
        draw.ellipse([width - 330, height - 320, width - 110, height - 100], outline=(30, 70, 160), width=3)
        draw.text((width - 295, height - 225), add_stamp, font=stamp_font, fill=(30, 70, 160))

    if abs(rotate_deg) > 0.1:
        img = img.rotate(rotate_deg, resample=Image.Resampling.BICUBIC, fillcolor=bg_color)
    if blur_radius > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    return img


def _save_scanned_pdf(images: list[Image.Image], out_path: Path) -> None:
    """Save PIL images inside a PDF with NO embedded text layer so real OCR is required."""
    doc = fitz.open()
    for im in images:
        page = doc.new_page(width=im.width * 0.5, height=im.height * 0.5)
        import io

        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=88)
        page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(str(out_path))
    doc.close()


def generate_sample_collection(out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []

    # 1. Bilingual Birth Certificate (PDF) - Rahul Sharma
    im1 = _create_page_image(
        [
            ("MUNICIPAL CORPORATION KANNOD / नगर पालिका कन्नौद", "hi", 34),
            ("BIRTH CERTIFICATE / जन्म प्रमाण पत्र", "hi", 38),
            ("Certificate No: BC-2012-88412", "bold", 28),
            ("Student Name: Rahul Sharma", "en", 30),
            ("छात्र का नाम: राहुल शर्मा", "hi", 32),
            ("Father's Name: Mahesh Sharma", "en", 30),
            ("Mother's Name: Sunita Sharma", "en", 30),
            ("Date of Birth: 14/08/2012", "en", 30),
            ("Address: Ward 4, Station Road, Kannod, Dewas, MP", "en", 28),
            ("Issue Date: 05/09/2012", "en", 26),
        ],
        rotate_deg=1.4,
        add_stamp="REGISTRAR\nKANNOD",
    )
    p1 = out_dir / "rahul_birth_certificate.pdf"
    _save_scanned_pdf([im1], p1)
    created.append(p1)

    # 2. Multi-page Admission Form (2-page PDF) - Rahul Sharma
    im2_p1 = _create_page_image(
        [
            ("SARASWATI VIDYA MANDIR HIGH SCHOOL, KANNOD", "bold", 34),
            ("ADMISSION FORM / प्रवेश आवेदन पत्र (2026-27)", "hi", 34),
            ("Admission No: ADM-2026-0142", "bold", 28),
            ("Student Name: Rahul Sharma", "en", 28),
            ("Father's Name: Mahesh Sharma", "en", 28),
            ("Mother's Name: Sunita Sharma", "en", 28),
            ("Date of Birth: 14/08/2012", "en", 28),
            ("Class: VIII", "en", 28),
            ("Phone: 9826101234", "en", 28),
            ("Address: Ward 4, Station Road, Kannod", "en", 28),
        ],
        add_stamp="PRINCIPAL\nAPPROVED",
    )
    im2_p2 = _create_page_image(
        [
            ("ADMISSION FORM - PAGE 2 (DECLARATION & DOCUMENTS)", "bold", 30),
            ("Student Name: Rahul Sharma", "en", 28),
            ("Admission No: ADM-2026-0142", "en", 28),
            ("Documents Attached: Birth Certificate, Aadhaar Card, TC", "en", 26),
            ("Guardian Declaration: All details submitted are true.", "en", 26),
            ("Signed: Mahesh Sharma   Date: 12/04/2026", "hand", 34),
        ]
    )
    p2 = out_dir / "rahul_admission_form_multipage.pdf"
    _save_scanned_pdf([im2_p1, im2_p2], p2)
    created.append(p2)

    # 3. Hindi Transfer Certificate (JPG) - Priya Verma
    im3 = _create_page_image(
        [
            ("शासकीय उच्चतर माध्यमिक विद्यालय, इंदौर", "hi", 38),
            ("स्थानांतरण प्रमाण पत्र / TRANSFER CERTIFICATE", "hi", 34),
            ("TC No: TC-2025-309", "bold", 28),
            ("छात्रा का नाम: प्रिया वर्मा", "hi", 32),
            ("Student Name: Priya Verma", "en", 28),
            ("पिता का नाम: राजेश वर्मा", "hi", 30),
            ("माता का नाम: मीना वर्मा", "hi", 30),
            ("जन्म तिथि: 22/11/2011", "hi", 30),
            ("Admission No: ADM-2025-0881", "en", 28),
            ("Promoted to Class IX. Character: Good.", "en", 28),
        ],
        rotate_deg=-1.8,
    )
    p3 = out_dir / "priya_transfer_certificate.jpg"
    im3.save(p3, quality=90)
    created.append(p3)

    # 4. Marksheet (PNG) - Aman Patel
    im4 = _create_page_image(
        [
            ("BOARD OF SECONDARY EDUCATION MADHYA PRADESH", "bold", 32),
            ("STATEMENT OF MARKS / अंक सूची", "hi", 34),
            ("Roll No: 26109452   Admission No: ADM-2026-0098", "en", 26),
            ("Student Name: Aman Patel", "en", 28),
            ("Father's Name: Suresh Patel", "en", 28),
            ("Date of Birth: 03/05/2011", "en", 28),
            ("Hindi: 88   English: 84   Mathematics: 92   Science: 89", "en", 26),
            ("Total Marks: 441 / 500   Result: PASSED FIRST DIVISION", "bold", 28),
        ]
    )
    p4 = out_dir / "aman_marksheet.png"
    im4.save(p4)
    created.append(p4)

    # 5. Handwritten-style Admission Note (WEBP) - Ananya Joshi
    im5 = _create_page_image(
        [
            ("Handwritten Application for Fee Concession", "hand", 40),
            ("To The Principal, Saraswati Vidya Mandir Kannod", "hand", 34),
            ("Student Name: Ananya Joshi   Class: VII", "hand", 34),
            ("Father Name: Ramesh Joshi   Phone: 9425011223", "hand", 34),
            ("Address: MG Road, Kannod", "hand", 34),
        ],
        bg_color=(244, 240, 232),
    )
    p5 = out_dir / "ananya_handwritten_note.webp"
    im5.save(p5, quality=90)
    created.append(p5)

    return created


if __name__ == "__main__":
    files = generate_sample_collection(Path(__file__).resolve().parent / "generated")
    print(f"Generated {len(files)} sample documents:")
    for f in files:
        print(" -", f)
