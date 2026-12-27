# PaperSeek Capture — Android Companion App

**PaperSeek Capture** is the mobile brother of PaperSeek Desktop, built with Kotlin + CameraX for rapid physical document digitization on Android (Android 8.0+ / API 26+).

## Capture Modes
1. **Manual Cluster Mode** (default):
   - Tap **`+ New`** to name a cluster (e.g., a student's name like `Rahul Sharma`).
   - Capture all pages for that person/group continuously — the app will **not** prompt for a new name until you tap **`+ New`** again.
   - Switch between or rename clusters anytime by tapping the active cluster bar.
2. **Auto Index Mode**:
   - Captures pages sequentially into an ungrouped batch (`Auto_Index`) with zero prompts.

## Image Quality & Anti-Blur Engine
- **3:4 Full-Page Frame**: Uses CameraX `RATIO_4_3_FALLBACK_AUTO_STRATEGY` + `CAPTURE_MODE_MAXIMIZE_QUALITY` inside a 3:4 viewfinder so document pages are never cropped by wide aspect ratios.
- **1–3 MB Clarity-Preserving JPEG**: Fixes EXIF orientation upright, preserves high resolution (up to 4032px long edge), and adaptively adjusts JPEG quality (`Q92 -> Q80`) so files stay compact (`1–3 MB` ceiling) without hurting Hindi/English OCR legibility.
- **Anti-Blur / Anti-Shake Best Shot**: Real-time `<2ms` Y-plane Laplacian sharpness + motion-delta meter (`Sharp & Steady` vs `Hold Still`), plus `2x Best Shot` burst selection that captures two rapid frames and automatically keeps the sharper shot.

## Exporting & Importing into PaperSeek Desktop
1. Tap **Complete** when finished scanning.
2. Enter a batch name and tap **Create & Share** — PaperSeek Capture saves `PaperSeek_<Batch>_<Timestamp>.zip` (containing `manifest.json` + organized images) to `Downloads/PaperSeek/` and opens the Android Share Sheet.
3. Transfer or drop that `.zip` into any batch in **PaperSeek Desktop** (`Add Documents`). PaperSeek Desktop automatically unpacks all pages, runs GPU/CPU OCR, and preserves your manually-named **Student Clusters** in **Clusters & Links**.
