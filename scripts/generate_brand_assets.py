from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent

# Clean Swiss-grid geometric PaperSeek SVG (no gradients, no AI clichés)
LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" fill="none">
  <rect x="8" y="8" width="240" height="240" rx="54" fill="#18181B"/>
  <rect x="9.5" y="9.5" width="237" height="237" rx="52.5" stroke="#3F3F46" stroke-width="3"/>
  <!-- Precision Document Sheet with Folded Top-Right Corner -->
  <path d="M68 48H146L184 86V194C184 201.732 177.732 208 170 208H68C60.268 208 54 201.732 54 194V62C54 54.268 60.268 48 68 48Z" fill="#FAFAFA"/>
  <path d="M146 48V76C146 81.5228 150.477 86 156 86H184L146 48Z" fill="#D4D4D8"/>
  <!-- Structured Index Lines -->
  <rect x="76" y="102" width="62" height="10" rx="5" fill="#18181B"/>
  <rect x="76" y="124" width="84" height="10" rx="5" fill="#52525B"/>
  <rect x="76" y="146" width="52" height="10" rx="5" fill="#52525B"/>
  <!-- Precision Search Lens Badge -->
  <circle cx="176" cy="176" r="36" fill="#18181B"/>
  <circle cx="173" cy="173" r="19" stroke="#10B981" stroke-width="9"/>
  <path d="M187 187L200 200" stroke="#10B981" stroke-width="10" stroke-linecap="round"/>
</svg>
"""


def render_logo_png(size: int, out_path: Path, round_mask: bool = False) -> None:
    """Render supersampled 4x crisp anti-aliased PNG of the geometric PaperSeek mark."""
    s = 1024
    scale = s / 256.0
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    def sc(v: float) -> float:
        return v * scale

    # Outer squircle or circle
    if round_mask:
        draw.ellipse([sc(8), sc(8), sc(248), sc(248)], fill=(24, 24, 27, 255), outline=(63, 63, 70, 255), width=int(sc(3)))
    else:
        draw.rounded_rectangle(
            [sc(8), sc(8), sc(248), sc(248)],
            radius=sc(54),
            fill=(24, 24, 27, 255),
            outline=(63, 63, 70, 255),
            width=int(sc(3)),
        )

    # Document sheet polygon with rounded bottom/left corners (rendered cleanly at 4x)
    # Main rect + top-right cut
    sheet_poly = [
        (sc(66), sc(48)),
        (sc(146), sc(48)),
        (sc(184), sc(86)),
        (sc(184), sc(196)),
        (sc(172), sc(208)),
        (sc(66), sc(208)),
        (sc(54), sc(196)),
        (sc(54), sc(60)),
    ]
    draw.polygon(sheet_poly, fill=(250, 250, 250, 255))
    # Smooth corners with circles
    for cx, cy in [(66, 60), (66, 196), (172, 196)]:
        draw.ellipse([sc(cx - 12), sc(cy - 12), sc(cx + 12), sc(cy + 12)], fill=(250, 250, 250, 255))
    draw.rectangle([sc(54), sc(60), sc(68), sc(196)], fill=(250, 250, 250, 255))
    draw.rectangle([sc(66), sc(48), sc(146), sc(208)], fill=(250, 250, 250, 255))
    draw.rectangle([sc(146), sc(86), sc(184), sc(196)], fill=(250, 250, 250, 255))

    # Folded corner triangle
    draw.polygon(
        [(sc(146), sc(48)), (sc(184), sc(86)), (sc(146), sc(86))],
        fill=(212, 212, 216, 255),
    )

    # Index lines
    draw.rounded_rectangle([sc(76), sc(102), sc(138), sc(112)], radius=sc(5), fill=(24, 24, 27, 255))
    draw.rounded_rectangle([sc(76), sc(124), sc(160), sc(134)], radius=sc(5), fill=(82, 82, 91, 255))
    draw.rounded_rectangle([sc(76), sc(146), sc(128), sc(156)], radius=sc(5), fill=(82, 82, 91, 255))

    # Precision Search Lens Badge
    draw.ellipse([sc(140), sc(140), sc(212), sc(212)], fill=(24, 24, 27, 255))
    draw.ellipse([sc(154), sc(154), sc(192), sc(192)], outline=(16, 185, 129, 255), width=int(sc(9)))
    draw.line([(sc(187), sc(187)), (sc(200), sc(200))], fill=(16, 185, 129, 255), width=int(sc(11)))
    draw.ellipse([sc(194.5), sc(194.5), sc(205.5), sc(205.5)], fill=(16, 185, 129, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    final = img.resize((size, size), Image.Resampling.LANCZOS)
    final.save(out_path, format="PNG", optimize=True)


def main() -> None:
    # 1) Frontend SVG favicon & Sidebar logo
    fe_pub = ROOT / "frontend" / "public"
    fe_pub.mkdir(parents=True, exist_ok=True)
    (fe_pub / "paperseek-logo.svg").write_text(LOGO_SVG, encoding="utf-8")

    # 2) Desktop app & Linux .desktop icon assets
    desk_assets = ROOT / "desktop" / "assets"
    desk_assets.mkdir(parents=True, exist_ok=True)
    (desk_assets / "paperseek.svg").write_text(LOGO_SVG, encoding="utf-8")
    for sz in (64, 128, 256, 512):
        render_logo_png(sz, desk_assets / f"paperseek_{sz}.png")
    render_logo_png(256, desk_assets / "paperseek.png")

    # 3) Android mipmap PNGs (for launchers across all API levels)
    android_res = ROOT / "android" / "app" / "src" / "main" / "res"
    for density, sz in [
        ("mdpi", 48),
        ("hdpi", 72),
        ("xhdpi", 96),
        ("xxhdpi", 144),
        ("xxxhdpi", 192),
    ]:
        render_logo_png(sz, android_res / f"mipmap-{density}" / "ic_launcher.png", round_mask=False)
        render_logo_png(sz, android_res / f"mipmap-{density}" / "ic_launcher_round.png", round_mask=True)

    print("Generated PaperSeek geometric logo assets for Web, Linux Desktop, and Android.")


if __name__ == "__main__":
    main()
