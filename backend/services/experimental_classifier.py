from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from backend.core.config import Settings, settings as default_settings
from backend.services.experimental_features import DOC_CLASSES, featurize_document

logger = logging.getLogger("paperseek.exp_classifier")


EXPERIMENTAL_TO_CORE_DOC_TYPE = {
    "Aadhar": "identity_document",
    "TC": "transfer_certificate",
    "Samagra": "samagra_id",
    "Marksheet": "marksheet",
}


@dataclass
class ExperimentalClassPrediction:
    predicted_label: str
    confidence_score: float  # 0.0 .. 100.0
    probs: dict[str, float]
    model_version: str
    used_onnx: bool = True


def _softmax(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    scaled = logits / max(0.05, float(temperature))
    scaled = scaled - np.max(scaled)
    ex = np.exp(scaled)
    return ex / np.sum(ex)


class ExperimentalClassifierService:
    """
    Lightweight CPU-only experimental 4-class document classifier (Aadhar / TC / Samagra / Marksheet).
    Uses ONNX Runtime with pure-NumPy feature extraction trained on GPU in ds_env.
    """

    def __init__(self, cfg: Settings = default_settings) -> None:
        self.cfg = cfg
        self._lock = threading.Lock()
        self._session: Any = None
        self._meta: dict[str, Any] = {}
        self._loaded_path: Path | None = None

    def model_paths(self) -> tuple[Path, Path]:
        base = self.cfg.experimental_models_dir
        return base / "doc_classifier.onnx", base / "doc_classifier_meta.json"

    def is_available(self) -> bool:
        onnx_p, meta_p = self.model_paths()
        return onnx_p.exists() and meta_p.exists()

    def get_metadata(self) -> dict[str, Any]:
        onnx_p, meta_p = self.model_paths()
        if meta_p.exists():
            try:
                return json.loads(meta_p.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _ensure_loaded(self) -> bool:
        onnx_p, meta_p = self.model_paths()
        if not onnx_p.exists() or not meta_p.exists():
            return False
        with self._lock:
            if self._session is not None and self._loaded_path == onnx_p:
                return True
            try:
                import onnxruntime as ort

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 2
                opts.inter_op_num_threads = 1
                self._session = ort.InferenceSession(
                    str(onnx_p),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                self._meta = json.loads(meta_p.read_text(encoding="utf-8"))
                self._loaded_path = onnx_p
                logger.info("Loaded experimental ONNX document classifier from %s", onnx_p)
                return True
            except Exception as exc:
                logger.warning("Failed to load experimental ONNX classifier: %s", exc)
                self._session = None
                return False

    def reload(self) -> None:
        with self._lock:
            self._session = None
            self._meta = {}
            self._loaded_path = None

    def predict(self, text: str, filename: str = "") -> ExperimentalClassPrediction | None:
        if not self._ensure_loaded() or self._session is None:
            return None

        feat = featurize_document(text, filename=filename)
        mean = np.asarray(self._meta.get("struct_mean", []), dtype=np.float32)
        std = np.asarray(self._meta.get("struct_std", []), dtype=np.float32)
        struct_offset = int(self._meta.get("struct_offset", feat.shape[0] - len(mean)))
        if len(mean) > 0 and len(mean) == len(std) and struct_offset + len(mean) == feat.shape[0]:
            feat[struct_offset:] = (feat[struct_offset:] - mean) / np.maximum(std, 1e-5)

        input_name = self._session.get_inputs()[0].name
        logits = self._session.run(None, {input_name: feat.reshape(1, -1)})[0][0]
        temp = float(self._meta.get("temperature", 1.0))
        probs_arr = _softmax(np.asarray(logits, dtype=np.float64), temperature=temp)
        labels = list(self._meta.get("classes", DOC_CLASSES))
        best_idx = int(np.argmax(probs_arr))
        probs_dict = {
            labels[i]: round(float(probs_arr[i]) * 100.0, 2)
            for i in range(min(len(labels), len(probs_arr)))
        }
        return ExperimentalClassPrediction(
            predicted_label=labels[best_idx],
            confidence_score=round(float(probs_arr[best_idx]) * 100.0, 2),
            probs=probs_dict,
            model_version=str(self._meta.get("model_version", "exp-cls-v1")),
            used_onnx=True,
        )
