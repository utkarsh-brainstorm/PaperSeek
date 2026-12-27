from __future__ import annotations

import base64
import gc
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import cv2
import httpx
import numpy as np

from backend.core.config import Settings, settings as default_settings
from backend.services.hardware import HardwareProfile, detect_hardware

logger = logging.getLogger("paperseek.ocr")

os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
os.environ.setdefault("FLAGS_allocator_strategy", "auto_growth")
# Keep GPU memory allocation balanced for 4GB cards (e.g., GTX 1650)
os.environ.setdefault("FLAGS_fraction_of_gpu_memory_to_use", "0.65")


@dataclass
class OcrResult:
    text: str
    engine_name: str
    engine_version: str
    language_detected: str
    avg_confidence: float
    regions: list[dict[str, Any]] = field(default_factory=list)


class BaseOcrEngine(Protocol):
    name: str
    version: str

    def recognize(self, image_bgr: np.ndarray, lang: str = "hi+en") -> OcrResult: ...


def _detect_language(text: str) -> str:
    has_hi = bool(re.search(r"[\u0900-\u097F]", text))
    has_en = bool(re.search(r"[A-Za-z]", text))
    if has_hi and has_en:
        return "hi+en"
    if has_hi:
        return "hi"
    if has_en:
        return "en"
    return "unknown"


class PaddleOcrEngine:
    name = "paddleocr"

    def __init__(self, paddle_device: str = "cpu") -> None:
        self._lock = threading.Lock()
        self._instances: dict[str, Any] = {}
        self.paddle_device = paddle_device
        self.version = "3.x"
        try:
            import paddleocr

            self.version = getattr(paddleocr, "__version__", "3.x")
        except Exception:
            pass

    def _get_instance(self, paddle_lang: str):
        with self._lock:
            if paddle_lang not in self._instances:
                from paddleocr import PaddleOCR

                rec_model = (
                    "en_PP-OCRv5_mobile_rec"
                    if paddle_lang == "en"
                    else "devanagari_PP-OCRv5_mobile_rec"
                )
                rec_batch = 48 if self.paddle_device.startswith("gpu") else 16
                kwargs: dict[str, Any] = {
                    "text_detection_model_name": "PP-OCRv5_mobile_det",
                    "text_recognition_model_name": rec_model,
                    "text_recognition_batch_size": rec_batch,
                    "use_doc_orientation_classify": False,
                    "use_doc_unwarping": False,
                    "use_textline_orientation": False,
                    "enable_mkldnn": False,
                    "device": self.paddle_device,
                }
                try:
                    self._instances[paddle_lang] = PaddleOCR(**kwargs)
                except TypeError:
                    kwargs.pop("device", None)
                    kwargs.pop("enable_mkldnn", None)
                    self._instances[paddle_lang] = PaddleOCR(**kwargs)
                logger.info(
                    "Initialized PaddleOCR (rec=%s, device=%s)",
                    rec_model,
                    self.paddle_device,
                )
            return self._instances[paddle_lang]

    def recognize(self, image_bgr: np.ndarray, lang: str = "hi+en") -> OcrResult:
        # PaddleOCR devanagari rec recognizes both Devanagari (Hindi) and ASCII English/digits
        paddle_lang = "en" if lang == "en" else "hi"
        ocr = self._get_instance(paddle_lang)
        with self._lock:
            results = ocr.predict(image_bgr)

        lines: list[str] = []
        confs: list[float] = []
        regions: list[dict[str, Any]] = []

        if results:
            r0 = results[0]
            rec_texts = r0.get("rec_texts", []) if hasattr(r0, "get") else []
            rec_scores = r0.get("rec_scores", []) if hasattr(r0, "get") else []
            polys = r0.get("dt_polys", None) if hasattr(r0, "get") else None
            if polys is None and hasattr(r0, "get"):
                polys = r0.get("rec_polys", None)
            if polys is None:
                polys = []

            for idx, txt in enumerate(rec_texts):
                clean = str(txt).strip()
                if not clean:
                    continue
                conf = float(rec_scores[idx]) if idx < len(rec_scores) else 0.0
                poly_list: list[list[int]] = []
                if idx < len(polys) and polys[idx] is not None:
                    try:
                        poly_list = [[int(pt[0]), int(pt[1])] for pt in polys[idx]]
                    except Exception:
                        poly_list = []
                lines.append(clean)
                confs.append(conf)
                regions.append(
                    {
                        "text": clean,
                        "confidence": round(conf, 4),
                        "bbox": poly_list,
                    }
                )

        full_text = "\n".join(lines)
        avg_conf = round(sum(confs) / len(confs), 4) if confs else 0.0
        return OcrResult(
            text=full_text,
            engine_name=self.name,
            engine_version=self.version,
            language_detected=_detect_language(full_text),
            avg_confidence=avg_conf,
            regions=regions,
        )

    @property
    def is_loaded(self) -> bool:
        return bool(self._instances)

    def release(self) -> None:
        with self._lock:
            self._instances.clear()
        gc.collect()
        if self.paddle_device.startswith("gpu"):
            try:
                import paddle

                if paddle.device.is_compiled_with_cuda() and paddle.device.cuda.device_count() > 0:
                    paddle.device.cuda.synchronize()
                    paddle.device.cuda.empty_cache()
            except Exception:
                pass


class SubprocessPaddleOcrEngine:
    """
    Isolated GPU PaddleOCR runner process so all CUDA allocator pools & driver context
    can be completely freed (0 MiB VRAM retained) when PaperSeek finishes a batch.
    """

    name = "paddleocr"

    def __init__(self, paddle_device: str = "gpu:0") -> None:
        self._lock = threading.Lock()
        self.paddle_device = paddle_device
        self.version = "3.x"
        self._proc: subprocess.Popen | None = None
        self._conn: socket.socket | None = None
        self._inprocess_fallback: PaddleOcrEngine | None = None

    @property
    def is_loaded(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        if self._inprocess_fallback is not None:
            return self._inprocess_fallback.is_loaded
        return False

    def _ensure_worker(self) -> socket.socket:
        if self._proc is not None and self._proc.poll() is None and self._conn is not None:
            return self._conn

        self._cleanup_proc()
        from backend.services.ocr_worker_proc import recv_frame

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(0.25)
        port = int(srv.getsockname()[1])
        token = secrets.token_hex(16)

        if getattr(sys, "frozen", False):
            cmd = [
                sys.executable,
                "--ocr-subprocess",
                "--port",
                str(port),
                "--token",
                token,
                "--device",
                self.paddle_device,
            ]
        else:
            cmd = [
                sys.executable,
                "-m",
                "backend.services.ocr_worker_proc",
                "--port",
                str(port),
                "--token",
                token,
                "--device",
                self.paddle_device,
            ]

        env = os.environ.copy()
        env.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        env.setdefault("FLAGS_allocator_strategy", "auto_growth")
        env.setdefault("FLAGS_fraction_of_gpu_memory_to_use", "0.65")

        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            self._proc = subprocess.Popen(
                cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            deadline = time.monotonic() + 30.0
            conn = None
            while time.monotonic() < deadline:
                if self._proc.poll() is not None:
                    raise RuntimeError(f"GPU OCR worker exited early (code={self._proc.returncode})")
                try:
                    conn, _ = srv.accept()
                    break
                except socket.timeout:
                    continue
            if conn is None:
                raise TimeoutError("Timed out waiting for GPU OCR worker connection")
            conn.settimeout(120.0)
            hdr, _ = recv_frame(conn)
            if hdr.get("cmd") != "hello" or hdr.get("token") != token:
                conn.close()
                raise RuntimeError("Invalid GPU OCR worker handshake")
            self._conn = conn
            logger.info(
                "Started isolated GPU OCR worker (pid=%s, device=%s)",
                self._proc.pid,
                self.paddle_device,
            )
            return conn
        except Exception:
            self._cleanup_proc()
            raise
        finally:
            try:
                srv.close()
            except Exception:
                pass

    def _cleanup_proc(self) -> None:
        if self._conn is not None:
            try:
                from backend.services.ocr_worker_proc import send_frame

                self._conn.settimeout(2.0)
                send_frame(self._conn, {"cmd": "quit"})
            except Exception:
                pass
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

        if self._proc is not None:
            proc = self._proc
            self._proc = None
            try:
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

    def release(self) -> None:
        with self._lock:
            was_running = self._proc is not None
            self._cleanup_proc()
            if self._inprocess_fallback is not None:
                self._inprocess_fallback.release()
                self._inprocess_fallback = None
            if was_running:
                logger.info("Released GPU OCR worker process; CUDA VRAM freed")

    def recognize(self, image_bgr: np.ndarray, lang: str = "hi+en") -> OcrResult:
        with self._lock:
            if self._inprocess_fallback is not None:
                return self._inprocess_fallback.recognize(image_bgr, lang=lang)

            try:
                from backend.services.ocr_worker_proc import recv_frame, send_frame

                conn = self._ensure_worker()
                contig = np.ascontiguousarray(image_bgr, dtype=np.uint8)
                h, w = contig.shape[:2]
                c = contig.shape[2] if contig.ndim == 3 else 1
                send_frame(
                    conn,
                    {
                        "cmd": "ocr",
                        "height": h,
                        "width": w,
                        "channels": c,
                        "lang": lang,
                    },
                    contig.tobytes(),
                )
                resp, _ = recv_frame(conn)
                if not resp.get("ok"):
                    raise RuntimeError(resp.get("error") or "GPU OCR subprocess inference failed")
                self.version = str(resp.get("engine_version") or self.version)
                return OcrResult(
                    text=str(resp.get("text") or ""),
                    engine_name=str(resp.get("engine_name") or "paddleocr"),
                    engine_version=self.version,
                    language_detected=str(resp.get("language_detected") or "unknown"),
                    avg_confidence=float(resp.get("avg_confidence") or 0.0),
                    regions=list(resp.get("regions") or []),
                )
            except Exception as exc:
                err_low = str(exc).lower()
                is_oom = "out of memory" in err_low or "resourceexhausted" in err_low
                fallback_dev = "cpu" if is_oom else self.paddle_device
                logger.warning(
                    "Isolated GPU OCR worker unavailable (%s); falling back to %s in-process",
                    exc,
                    fallback_dev,
                )
                self._cleanup_proc()
                self._inprocess_fallback = PaddleOcrEngine(paddle_device=fallback_dev)
                return self._inprocess_fallback.recognize(image_bgr, lang=lang)


class TesseractOcrEngine:
    name = "tesseract"

    def __init__(self) -> None:
        import pytesseract

        self._pytesseract = pytesseract
        try:
            self.version = str(pytesseract.get_tesseract_version())
        except Exception:
            self.version = "5.x"

    def recognize(self, image_bgr: np.ndarray, lang: str = "hi+en") -> OcrResult:
        tess_lang = "eng" if lang == "en" else ("hin" if lang == "hi" else "eng+hin")
        rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
        data = self._pytesseract.image_to_data(
            rgb, lang=tess_lang, output_type=self._pytesseract.Output.DICT
        )

        line_groups: dict[tuple[int, int, int], list[tuple[str, float, list[list[int]]]]] = {}
        n = len(data.get("text", []))
        for i in range(n):
            word = (data["text"][i] or "").strip()
            if not word:
                continue
            try:
                conf_raw = float(data["conf"][i])
            except Exception:
                conf_raw = -1.0
            conf = max(0.0, conf_raw / 100.0) if conf_raw >= 0 else 0.5
            x, y, w, h = (
                int(data["left"][i]),
                int(data["top"][i]),
                int(data["width"][i]),
                int(data["height"][i]),
            )
            bbox = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
            key = (
                int(data.get("block_num", [0])[i]),
                int(data.get("par_num", [0])[i]),
                int(data.get("line_num", [0])[i]),
            )
            line_groups.setdefault(key, []).append((word, conf, bbox))

        lines: list[str] = []
        confs: list[float] = []
        regions: list[dict[str, Any]] = []

        for key in sorted(line_groups.keys()):
            items = line_groups[key]
            line_text = " ".join(it[0] for it in items)
            line_conf = sum(it[1] for it in items) / len(items)
            xs = [pt[0] for it in items for pt in it[2]]
            ys = [pt[1] for it in items for pt in it[2]]
            bbox = [
                [min(xs), min(ys)],
                [max(xs), min(ys)],
                [max(xs), max(ys)],
                [min(xs), max(ys)],
            ]
            lines.append(line_text)
            confs.append(line_conf)
            regions.append(
                {
                    "text": line_text,
                    "confidence": round(line_conf, 4),
                    "bbox": bbox,
                }
            )

        full_text = "\n".join(lines)
        avg_conf = round(sum(confs) / len(confs), 4) if confs else 0.0
        return OcrResult(
            text=full_text,
            engine_name=self.name,
            engine_version=self.version,
            language_detected=_detect_language(full_text),
            avg_confidence=avg_conf,
            regions=regions,
        )


def _try_local_vlm_pathway(
    image_bgr: np.ndarray,
    endpoint: str,
    model: str,
) -> str | None:
    """Optional strictly-local VLM pathway for difficult handwriting. Never blocks or calls external hosts."""
    if not endpoint or not model:
        return None
    if not (endpoint.startswith("http://127.0.0.1") or endpoint.startswith("http://localhost")):
        logger.warning("Refusing non-local VLM endpoint: %s", endpoint)
        return None
    try:
        ok, buf = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            return None
        b64 = base64.b64encode(buf.tobytes()).decode("ascii")
        resp = httpx.post(
            endpoint,
            json={
                "model": model,
                "prompt": "Transcribe only the exact visible text (Hindi/English) from this scanned document image. Do not guess or invent missing words.",
                "images": [b64],
                "stream": False,
            },
            timeout=15.0,
        )
        if resp.status_code == 200:
            data = resp.json()
            text = (data.get("response") or "").strip()
            return text or None
    except Exception as exc:
        logger.debug("Optional local VLM pathway skipped: %s", exc)
    return None


class OcrService:
    """Modular OCR orchestrator with Dedicated/Integrated/CPU hardware routing."""

    def __init__(self, cfg: Settings = default_settings) -> None:
        self.cfg = cfg
        self._paddle: PaddleOcrEngine | SubprocessPaddleOcrEngine | None = None
        self._tesseract: TesseractOcrEngine | None = None
        self.hardware_profile: HardwareProfile = self._detect_hardware_profile()

    def _detect_hardware_profile(self) -> HardwareProfile:
        req_mode = self.cfg.hardware_mode
        if not self.cfg.use_gpu and req_mode == "auto":
            req_mode = "cpu"
        return detect_hardware(req_mode)

    @property
    def hardware_mode(self) -> str:
        return self.hardware_profile.resolved_label

    @property
    def is_gpu_loaded(self) -> bool:
        return bool(
            self._paddle is not None
            and self.hardware_profile.paddle_device.startswith("gpu")
            and getattr(self._paddle, "is_loaded", False)
        )

    @property
    def active_engine_name(self) -> str:
        pref = self.cfg.ocr_engine
        if pref == "tesseract":
            return "tesseract"
        return "paddleocr"

    def release_resources(self) -> bool:
        released = False
        if self._paddle is not None:
            released = getattr(self._paddle, "is_loaded", False)
            self._paddle.release()
            self._paddle = None
        gc.collect()
        return released

    def reload(self) -> None:
        self.release_resources()
        self.hardware_profile = self._detect_hardware_profile()

    def _get_paddle(self) -> PaddleOcrEngine | SubprocessPaddleOcrEngine:
        if self._paddle is None:
            dev = self.hardware_profile.paddle_device
            if dev.startswith("gpu") and os.environ.get("PAPERSEEK_OCR_INPROCESS") != "1":
                self._paddle = SubprocessPaddleOcrEngine(paddle_device=dev)
            else:
                self._paddle = PaddleOcrEngine(paddle_device=dev)
        return self._paddle

    def _get_tesseract(self) -> TesseractOcrEngine:
        if self._tesseract is None:
            self._tesseract = TesseractOcrEngine()
        return self._tesseract

    def recognize_image(
        self,
        image_bgr: np.ndarray,
        embedded_text: str = "",
    ) -> OcrResult:
        pref = self.cfg.ocr_engine
        lang = self.cfg.ocr_lang
        result: OcrResult | None = None

        if pref in ("auto", "paddle"):
            try:
                result = self._get_paddle().recognize(image_bgr, lang=lang)
            except Exception as exc:
                logger.warning("PaddleOCR failed (%s); attempting fallback", exc)
                if pref == "paddle":
                    raise

        if result is None or (pref == "auto" and not result.text.strip()):
            try:
                tess_res = self._get_tesseract().recognize(image_bgr, lang=lang)
                if result is None or len(tess_res.text.strip()) > len(result.text.strip()):
                    result = tess_res
            except Exception as exc:
                logger.warning("Tesseract OCR failed: %s", exc)
                if result is None:
                    result = OcrResult(
                        text="",
                        engine_name="none",
                        engine_version="0",
                        language_detected="unknown",
                        avg_confidence=0.0,
                        regions=[],
                    )

        if (
            self.cfg.vlm_enabled
            and self.cfg.vlm_model
            and result.avg_confidence < 0.45
        ):
            vlm_text = _try_local_vlm_pathway(
                image_bgr, self.cfg.vlm_endpoint, self.cfg.vlm_model
            )
            if vlm_text and len(vlm_text) > len(result.text):
                result.text = f"{result.text}\n{vlm_text}".strip() if result.text else vlm_text
                result.language_detected = _detect_language(result.text)

        if embedded_text and embedded_text.strip():
            emb = embedded_text.strip()
            if not result.text.strip():
                result.text = emb
                result.avg_confidence = 0.99
                result.engine_name = f"{result.engine_name}+pdf_text"
                result.language_detected = _detect_language(emb)
            elif len(emb) > len(result.text) * 1.25:
                result.text = emb
                result.avg_confidence = max(result.avg_confidence, 0.95)
                result.language_detected = _detect_language(emb)

        return result
