from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass
class PageQualityMetrics:
    blur_score: float
    brightness_score: float
    contrast_std: float
    quality_flags: list[str]
    deskew_angle: float = 0.0


def analyze_page_quality(image_bgr: np.ndarray) -> PageQualityMetrics:
    """Evaluate blur, brightness, and empty-page metrics without modifying the source."""
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    brightness = float(np.mean(gray))
    contrast_std = float(np.std(gray))
    laplacian_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    flags: list[str] = []
    if contrast_std < 8.0 and laplacian_var < 15.0:
        flags.append("empty_page")
    else:
        if laplacian_var < 45.0:
            flags.append("blurry")
        if brightness < 60.0:
            flags.append("dark")
        elif brightness > 246.0 and contrast_std < 18.0:
            flags.append("overexposed")

    return PageQualityMetrics(
        blur_score=round(laplacian_var, 2),
        brightness_score=round(brightness, 2),
        contrast_std=round(contrast_std, 2),
        quality_flags=flags,
    )


def _estimate_small_skew(gray: np.ndarray) -> float:
    """Estimate small skew angle (-12..+12 deg) using Hough lines or foreground moments."""
    h, w = gray.shape[:2]
    # Downsample for fast angle estimation
    scale = min(1.0, 1000.0 / max(h, w, 1))
    small = cv2.resize(gray, (0, 0), fx=scale, fy=scale) if scale < 1.0 else gray
    blur = cv2.GaussianBlur(small, (5, 5), 0)
    thresh = cv2.adaptiveThreshold(
        blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 11
    )
    # Dilate horizontally to join characters into text lines
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 3))
    dilated = cv2.dilate(thresh, kernel, iterations=1)
    coords = np.column_stack(np.where(dilated > 0))
    if len(coords) < 200:
        return 0.0

    lines = cv2.HoughLinesP(
        dilated, 1, np.pi / 180.0, threshold=80, minLineLength=max(40, small.shape[1] // 8), maxLineGap=15
    )
    if lines is None or len(lines) < 3:
        return 0.0

    angles: list[float] = []
    for line in lines[:80]:
        x1, y1, x2, y2 = line[0]
        dx = x2 - x1
        dy = y2 - y1
        if abs(dx) < 10:
            continue
        angle = float(np.degrees(np.arctan2(dy, dx)))
        if -12.0 <= angle <= 12.0:
            angles.append(angle)

    if len(angles) < 3:
        return 0.0
    median_angle = float(np.median(angles))
    if abs(median_angle) < 0.4 or abs(median_angle) > 12.0:
        return 0.0
    return median_angle


def _rotate_bound(image: np.ndarray, angle: float) -> np.ndarray:
    h, w = image.shape[:2]
    center = (w / 2.0, h / 2.0)
    mat = cv2.getRotationMatrix2D(center, angle, 1.0)
    return cv2.warpAffine(
        image,
        mat,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def preprocess_for_ocr(
    image_path: Path,
    enable_enhancement: bool = True,
) -> tuple[np.ndarray, PageQualityMetrics]:
    """
    Load an image safely and apply non-destructive preprocessing for OCR.
    Returns (preprocessed_bgr_image, quality_metrics).
    """
    image_bgr = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if image_bgr is None:
        raise ValueError(f"Failed to read image for preprocessing: {image_path}")

    metrics = analyze_page_quality(image_bgr)
    if not enable_enhancement or "empty_page" in metrics.quality_flags:
        return image_bgr, metrics

    work = image_bgr
    h, w = work.shape[:2]

    # Upscale very small images so text height is legible for OCR
    if max(h, w) < 1000:
        scale = 1200.0 / float(max(h, w))
        work = cv2.resize(work, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    # Mild deskew if text lines are tilted
    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    skew_angle = _estimate_small_skew(gray)
    if abs(skew_angle) >= 0.4:
        work = _rotate_bound(work, skew_angle)
        metrics.deskew_angle = round(skew_angle, 2)

    # Gentle local contrast enhancement (CLAHE on L channel) for uneven lighting / smartphone scans
    lab = cv2.cvtColor(work, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clip = 2.4 if "dark" in metrics.quality_flags else 1.5
    clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8))
    l_enhanced = clahe.apply(l_chan)
    enhanced_bgr = cv2.cvtColor(cv2.merge((l_enhanced, a_chan, b_chan)), cv2.COLOR_LAB2BGR)

    return enhanced_bgr, metrics
