#!/usr/bin/env python3
"""
Phase 3 & 4 — GPU Experimentation, Hyperparameter Optimization, Recursive Training,
Temperature Calibration & ONNX Export for PaperSeek (runs in Conda `ds_env` on GPU).

Outputs into `--models-dir` (default `data/models/experimental/`):
  - doc_classifier.onnx + doc_classifier_meta.json
  - extractor_aadhar.onnx + extractor_aadhar_meta.json
  - extractor_samagra.onnx + extractor_samagra_meta.json
  - training_report.json (also mirrored to ml_pipeline/reports/training_report.json)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import torch
import torch.nn as nn
import torch.nn.functional as F
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
from torch.utils.data import DataLoader, TensorDataset

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.services.experimental_features import (
    AADHAR_LINE_LABELS,
    DOC_CLASSES,
    DOC_FEAT_DIM,
    LINE_FEAT_DIM,
    SAMAGRA_LINE_LABELS,
)
from ml_pipeline.models_gpu import LineSequenceClassifierNet, ResidualDocumentClassifierNet


def _standardize_struct_block(
    X_train: np.ndarray,
    X_val: np.ndarray,
    X_test: np.ndarray,
    struct_offset: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    mean = X_train[:, struct_offset:].mean(axis=0).astype(np.float32)
    std = np.maximum(X_train[:, struct_offset:].std(axis=0), 1e-5).astype(np.float32)
    X_tr = X_train.copy()
    X_va = X_val.copy()
    X_te = X_test.copy()
    for arr in (X_tr, X_va, X_te):
        if len(arr) > 0:
            arr[:, struct_offset:] = (arr[:, struct_offset:] - mean) / std
    return X_tr, X_va, X_te, mean, std


def _calibrate_temperature(logits_val: np.ndarray, y_val: np.ndarray) -> float:
    """Find optimal scalar temperature T > 0 minimizing validation NLL."""
    logits_t = torch.tensor(logits_val, dtype=torch.float32)
    targets_t = torch.tensor(y_val, dtype=torch.long)
    log_temp = torch.nn.Parameter(torch.zeros(1, dtype=torch.float32))
    opt = torch.optim.LBFGS([log_temp], lr=0.1, max_iter=60)

    def _closure():
        opt.zero_grad()
        temp = torch.exp(log_temp).clamp(0.85, 4.0)
        loss = F.cross_entropy(logits_t / temp, targets_t)
        loss.backward()
        return loss

    opt.step(_closure)
    return float(torch.exp(log_temp).clamp(0.85, 4.0).item())


def _export_single_file_onnx(
    model: nn.Module,
    input_dim: int,
    onnx_path: Path,
) -> None:
    onnx_path.parent.mkdir(parents=True, exist_ok=True)
    model_cpu = model.to("cpu").eval()
    dummy = torch.randn(1, input_dim, dtype=torch.float32)
    tmp_path = onnx_path.with_suffix(".tmp.onnx")
    if tmp_path.exists():
        tmp_path.unlink()
    torch.onnx.export(
        model_cpu,
        dummy,
        str(tmp_path),
        export_params=True,
        opset_version=17,
        do_constant_folding=True,
        input_names=["features"],
        output_names=["logits"],
        dynamic_axes={"features": {0: "batch_size"}, "logits": {0: "batch_size"}},
        dynamo=False,
    )
    proto = onnx.load(str(tmp_path), load_external_data=True)
    onnx.save_model(proto, str(onnx_path), save_as_external_data=False)
    if tmp_path.exists():
        tmp_path.unlink()
    data_sidecar = onnx_path.with_suffix(".tmp.onnx.data")
    if data_sidecar.exists():
        data_sidecar.unlink()


def _train_torch_model(
    *,
    task_name: str,
    model: nn.Module,
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    X_va: np.ndarray,
    y_va: np.ndarray,
    device: torch.device,
    batch_size: int,
    lr: float,
    weight_decay: float,
    epochs: int,
    label_smoothing: float,
    class_weights: np.ndarray | None = None,
    verbose: bool = True,
) -> tuple[nn.Module, dict[str, Any]]:
    model = model.to(device)
    ds_tr = TensorDataset(torch.from_numpy(X_tr), torch.from_numpy(y_tr))
    dl_tr = DataLoader(ds_tr, batch_size=batch_size, shuffle=True, drop_last=False)

    wt_t = torch.tensor(class_weights, dtype=torch.float32, device=device) if class_weights is not None else None
    criterion = nn.CrossEntropyLoss(weight=wt_t, label_smoothing=label_smoothing)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=weight_decay)
    scheduler = torch.optim.lr_scheduler.OneCycleLR(
        optimizer,
        max_lr=lr,
        epochs=epochs,
        steps_per_epoch=max(1, len(dl_tr)),
        pct_start=0.15,
    )

    best_f1 = -1.0
    best_acc = 0.0
    best_val_loss = 999.0
    best_state: dict[str, torch.Tensor] | None = None
    best_epoch = 0
    history: list[dict[str, float]] = []

    X_va_t = torch.from_numpy(X_va).to(device)
    y_va_t = torch.from_numpy(y_va).to(device)

    t0 = time.perf_counter()
    for ep in range(1, epochs + 1):
        model.train()
        tr_loss = 0.0
        n_seen = 0
        ep_start = time.perf_counter()
        for bx, by in dl_tr:
            bx = bx.to(device, non_blocking=True)
            by = by.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            logits = model(bx)
            loss = criterion(logits, by)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            optimizer.step()
            scheduler.step()
            tr_loss += float(loss.item()) * len(by)
            n_seen += len(by)

        ep_dt = max(1e-4, time.perf_counter() - ep_start)
        model.eval()
        with torch.no_grad():
            va_logits = model(X_va_t)
            va_loss = float(F.cross_entropy(va_logits, y_va_t).item())
            va_preds = va_logits.argmax(dim=1).cpu().numpy()

        va_acc = float(accuracy_score(y_va, va_preds))
        va_f1 = float(f1_score(y_va, va_preds, average="macro", zero_division=0))
        rec = {
            "epoch": ep,
            "train_loss": round(tr_loss / max(1, n_seen), 5),
            "val_loss": round(va_loss, 5),
            "val_acc": round(va_acc, 4),
            "val_macro_f1": round(va_f1, 4),
            "samples_per_sec": round(n_seen / ep_dt, 1),
        }
        history.append(rec)

        improved = (va_f1 > best_f1 + 1e-4) or (abs(va_f1 - best_f1) <= 1e-4 and va_loss < best_val_loss)
        if improved:
            best_f1 = va_f1
            best_acc = va_acc
            best_val_loss = va_loss
            best_epoch = ep
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}

        if verbose and (ep == 1 or ep % max(1, epochs // 6) == 0 or ep == epochs):
            vram = f"{torch.cuda.memory_allocated() / 1e6:.1f}MB" if device.type == "cuda" else "cpu"
            print(
                f"  [{task_name}] ep {ep:02d}/{epochs} | "
                f"tr_loss={rec['train_loss']:.4f} val_loss={rec['val_loss']:.4f} | "
                f"val_acc={va_acc*100:.2f}% val_f1={va_f1*100:.2f}% | "
                f"{rec['samples_per_sec']:.0f} samp/s | vram={vram}",
                flush=True,
            )

    if best_state is not None:
        model.load_state_dict(best_state)
    total_s = round(time.perf_counter() - t0, 3)
    return model, {
        "best_epoch": best_epoch,
        "best_val_acc": round(best_acc, 4),
        "best_val_macro_f1": round(best_f1, 4),
        "best_val_loss": round(best_val_loss, 5),
        "train_seconds": total_s,
        "history": history,
    }


def _eval_xgb_gpu(
    task_name: str,
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    X_va: np.ndarray,
    y_va: np.ndarray,
    *,
    max_depth: int,
    learning_rate: float,
    n_estimators: int,
    use_cuda: bool,
) -> dict[str, Any]:
    import xgboost as xgb

    t0 = time.perf_counter()
    clf = xgb.XGBClassifier(
        n_estimators=n_estimators,
        max_depth=max_depth,
        learning_rate=learning_rate,
        subsample=0.85,
        colsample_bytree=0.75,
        tree_method="hist",
        device="cuda" if use_cuda else "cpu",
        eval_metric="mlogloss",
        random_state=42,
    )
    clf.fit(X_tr, y_tr, eval_set=[(X_va, y_va)], verbose=False)
    preds = clf.predict(X_va)
    dt = round(time.perf_counter() - t0, 3)
    acc = float(accuracy_score(y_va, preds))
    f1 = float(f1_score(y_va, preds, average="macro", zero_division=0))
    print(
        f"  [XGB-GPU {task_name}] depth={max_depth} lr={learning_rate} est={n_estimators} | "
        f"val_acc={acc*100:.2f}% val_f1={f1*100:.2f}% | {dt:.2f}s",
        flush=True,
    )
    return {
        "model": "XGBoost-GPU",
        "max_depth": max_depth,
        "learning_rate": learning_rate,
        "n_estimators": n_estimators,
        "val_acc": round(acc, 4),
        "val_macro_f1": round(f1, 4),
        "seconds": dt,
    }


def run_sweep(artifacts_dir: Path, device: torch.device) -> dict[str, Any]:
    print("\n================ PHASE 3: GPU HYPERPARAMETER EXPERIMENTATION ================", flush=True)
    d_cls = np.load(artifacts_dir / "classifier_dataset.npz", allow_pickle=False)
    X, y, sp = d_cls["X"], d_cls["y"], d_cls["split"]
    X_tr, X_va, X_te, _, _ = _standardize_struct_block(X[sp == 0], X[sp == 1], X[sp == 2], 3584)
    y_tr, y_va = y[sp == 0], y[sp == 1]

    cls_configs = [
        {"batch_size": 16, "lr": 1e-3, "hidden_dim": 192, "num_blocks": 2, "dropout": 0.30, "weight_decay": 2e-2, "label_smoothing": 0.03},
        {"batch_size": 32, "lr": 1.5e-3, "hidden_dim": 256, "num_blocks": 2, "dropout": 0.35, "weight_decay": 2.5e-2, "label_smoothing": 0.04},
        {"batch_size": 32, "lr": 8e-4, "hidden_dim": 320, "num_blocks": 3, "dropout": 0.35, "weight_decay": 2e-2, "label_smoothing": 0.05},
        {"batch_size": 64, "lr": 2.2e-3, "hidden_dim": 256, "num_blocks": 2, "dropout": 0.32, "weight_decay": 2e-2, "label_smoothing": 0.03},
    ]

    cls_trials: list[dict[str, Any]] = []
    for idx, cfg in enumerate(cls_configs, start=1):
        torch.manual_seed(42 + idx)
        net = ResidualDocumentClassifierNet(
            feat_dim=DOC_FEAT_DIM,
            struct_offset=3584,
            num_classes=len(DOC_CLASSES),
            hidden_dim=cfg["hidden_dim"],
            num_blocks=cfg["num_blocks"],
            dropout=cfg["dropout"],
        )
        print(f"\n[Sweep Classifier Trial {idx}/{len(cls_configs)}] {cfg}", flush=True)
        _, stats = _train_torch_model(
            task_name=f"cls-t{idx}",
            model=net,
            X_tr=X_tr,
            y_tr=y_tr,
            X_va=X_va,
            y_va=y_va,
            device=device,
            batch_size=cfg["batch_size"],
            lr=cfg["lr"],
            weight_decay=cfg["weight_decay"],
            epochs=22,
            label_smoothing=cfg["label_smoothing"],
            verbose=True,
        )
        cls_trials.append({**cfg, **stats})

    # GPU XGBoost comparison on Classifier
    xgb_cls_trials = [
        _eval_xgb_gpu("doc_cls", X_tr, y_tr, X_va, y_va, max_depth=4, learning_rate=0.08, n_estimators=220, use_cuda=(device.type == "cuda")),
        _eval_xgb_gpu("doc_cls", X_tr, y_tr, X_va, y_va, max_depth=6, learning_rate=0.05, n_estimators=320, use_cuda=(device.type == "cuda")),
    ]

    # Sweep Extractor Aadhar
    d_ea = np.load(artifacts_dir / "extractor_aadhar_dataset.npz", allow_pickle=False)
    Xa, ya, spa = d_ea["X"], d_ea["y"], d_ea["split"]
    Xa_tr, Xa_va, _, _, _ = _standardize_struct_block(Xa[spa == 0], Xa[spa == 1], Xa[spa == 2], 256)
    ya_tr, ya_va = ya[spa == 0], ya[spa == 1]

    # Balanced inverse-power class weights (0.42) so rare line fields keep strong recall + sharper precision
    counts_a = np.bincount(ya_tr, minlength=len(AADHAR_LINE_LABELS)).astype(np.float32)
    wts_a = (counts_a.max() / np.maximum(counts_a, 1.0)) ** 0.42
    wts_a = np.clip(wts_a, 1.0, 3.8)

    ext_configs = [
        {"batch_size": 64, "lr": 1.5e-3, "hidden_dim": 128, "num_blocks": 2, "dropout": 0.20, "weight_decay": 1e-2},
        {"batch_size": 128, "lr": 2.5e-3, "hidden_dim": 192, "num_blocks": 2, "dropout": 0.25, "weight_decay": 1e-2},
        {"batch_size": 256, "lr": 3.5e-3, "hidden_dim": 192, "num_blocks": 3, "dropout": 0.30, "weight_decay": 2e-2},
    ]

    ext_trials: list[dict[str, Any]] = []
    for idx, cfg in enumerate(ext_configs, start=1):
        torch.manual_seed(100 + idx)
        net = LineSequenceClassifierNet(
            feat_dim=LINE_FEAT_DIM,
            struct_offset=256,
            num_classes=len(AADHAR_LINE_LABELS),
            hidden_dim=cfg["hidden_dim"],
            num_blocks=cfg["num_blocks"],
            dropout=cfg["dropout"],
        )
        print(f"\n[Sweep Extractor Trial {idx}/{len(ext_configs)}] {cfg}", flush=True)
        _, stats = _train_torch_model(
            task_name=f"extA-t{idx}",
            model=net,
            X_tr=Xa_tr,
            y_tr=ya_tr,
            X_va=Xa_va,
            y_va=ya_va,
            device=device,
            batch_size=cfg["batch_size"],
            lr=cfg["lr"],
            weight_decay=cfg["weight_decay"],
            epochs=20,
            label_smoothing=0.02,
            class_weights=wts_a,
            verbose=True,
        )
        ext_trials.append({**cfg, **stats})

    best_cls = max(cls_trials, key=lambda r: (r["best_val_macro_f1"], r["best_val_acc"], -r["best_val_loss"]))
    best_ext = max(ext_trials, key=lambda r: (r["best_val_macro_f1"], r["best_val_acc"], -r["best_val_loss"]))

    out = {
        "best_classifier_hparams": {k: best_cls[k] for k in ("batch_size", "lr", "hidden_dim", "num_blocks", "dropout", "weight_decay", "label_smoothing")},
        "best_extractor_hparams": {k: best_ext[k] for k in ("batch_size", "lr", "hidden_dim", "num_blocks", "dropout", "weight_decay")},
        "classifier_trials": [{k: v for k, v in t.items() if k != "history"} for t in cls_trials],
        "classifier_xgb_gpu_trials": xgb_cls_trials,
        "extractor_trials": [{k: v for k, v in t.items() if k != "history"} for t in ext_trials],
    }
    (artifacts_dir / "best_hparams.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("\nBest Sweep Configs:", json.dumps({k: out[k] for k in ("best_classifier_hparams", "best_extractor_hparams")}, indent=2), flush=True)
    return out


def train_final_models(
    artifacts_dir: Path,
    models_dir: Path,
    reports_dir: Path,
    device: torch.device,
    rounds_tag: str = "final",
) -> dict[str, Any]:
    print(f"\n================ PHASE 4: FINAL GPU MODEL TRAINING ({rounds_tag}) ================", flush=True)
    models_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    hp_path = artifacts_dir / "best_hparams.json"
    if hp_path.exists():
        hp = json.loads(hp_path.read_text(encoding="utf-8"))
        cls_cfg = hp["best_classifier_hparams"]
        ext_cfg = hp["best_extractor_hparams"]
    else:
        cls_cfg = {"batch_size": 32, "lr": 1.5e-3, "hidden_dim": 256, "num_blocks": 2, "dropout": 0.30, "weight_decay": 1.5e-2, "label_smoothing": 0.04}
        ext_cfg = {"batch_size": 128, "lr": 2.5e-3, "hidden_dim": 192, "num_blocks": 2, "dropout": 0.25, "weight_decay": 1e-2}

    # --- MODEL 1: 4-Class Document Classifier ---
    d_cls = np.load(artifacts_dir / "classifier_dataset.npz", allow_pickle=False)
    X, y, sp, seqs = d_cls["X"], d_cls["y"], d_cls["split"], d_cls["sequence_codes"]
    X_tr, X_va, X_te, mean_c, std_c = _standardize_struct_block(X[sp == 0], X[sp == 1], X[sp == 2], 3584)
    y_tr, y_va, y_te = y[sp == 0], y[sp == 1], y[sp == 2]
    seq_va, seq_te = seqs[sp == 1], seqs[sp == 2]

    torch.manual_seed(42)
    cls_net = ResidualDocumentClassifierNet(
        feat_dim=DOC_FEAT_DIM,
        struct_offset=3584,
        num_classes=len(DOC_CLASSES),
        hidden_dim=cls_cfg["hidden_dim"],
        num_blocks=cls_cfg["num_blocks"],
        dropout=cls_cfg["dropout"],
    )
    print("\n--- Training Model 1: Experimental 4-Class Document Classifier ---", flush=True)
    cls_net, cls_stats = _train_torch_model(
        task_name="DocClassifier",
        model=cls_net,
        X_tr=X_tr,
        y_tr=y_tr,
        X_va=X_va,
        y_va=y_va,
        device=device,
        batch_size=cls_cfg["batch_size"],
        lr=cls_cfg["lr"],
        weight_decay=cls_cfg["weight_decay"],
        epochs=32,
        label_smoothing=cls_cfg.get("label_smoothing", 0.04),
        verbose=True,
    )
    cls_net.eval()
    with torch.no_grad():
        va_logits = cls_net(torch.from_numpy(X_va).to(device)).cpu().numpy()
        te_logits = cls_net(torch.from_numpy(X_te).to(device)).cpu().numpy()

    temperature = _calibrate_temperature(va_logits, y_va)
    te_probs = F.softmax(torch.tensor(te_logits) / temperature, dim=1).numpy()
    te_preds = te_probs.argmax(axis=1)
    cls_test_acc = float(accuracy_score(y_te, te_preds))
    cls_test_f1 = float(f1_score(y_te, te_preds, average="macro", zero_division=0))
    cls_cm = confusion_matrix(y_te, te_preds, labels=list(range(len(DOC_CLASSES)))).tolist()
    cls_rep = classification_report(y_te, te_preds, target_names=DOC_CLASSES, output_dict=True, zero_division=0)

    print(
        f"\n[Model 1 TEST RESULT] Acc={cls_test_acc*100:.2f}% | Macro-F1={cls_test_f1*100:.2f}% | "
        f"Calibrated T={temperature:.3f}\nConfusion Matrix {DOC_CLASSES}:\n{np.array(cls_cm)}",
        flush=True,
    )

    # Audit misclassifications & low-confidence (<75%) on Val+Test
    va_probs = F.softmax(torch.tensor(va_logits) / temperature, dim=1).numpy()
    va_preds = va_probs.argmax(axis=1)
    low_conf_audit: list[dict[str, Any]] = []
    for split_lbl, seq_arr, y_true_arr, pred_arr, prob_arr in [
        ("val", seq_va, y_va, va_preds, va_probs),
        ("test", seq_te, y_te, te_preds, te_probs),
    ]:
        for seq_code, yt, yp, pr in zip(seq_arr, y_true_arr, pred_arr, prob_arr):
            conf = float(np.max(pr) * 100.0)
            if int(yt) != int(yp) or conf < 75.0:
                low_conf_audit.append(
                    {
                        "split": split_lbl,
                        "sequence_code": str(seq_code),
                        "true_label": DOC_CLASSES[int(yt)],
                        "pred_label": DOC_CLASSES[int(yp)],
                        "confidence": round(conf, 2),
                        "correct": bool(int(yt) == int(yp)),
                    }
                )
    (artifacts_dir / "low_confidence_audit.json").write_text(json.dumps(low_conf_audit, indent=2), encoding="utf-8")

    cls_onnx_p = models_dir / "doc_classifier.onnx"
    _export_single_file_onnx(cls_net, DOC_FEAT_DIM, cls_onnx_p)
    cls_meta = {
        "model_version": f"exp-cls-resmlp-{rounds_tag}",
        "classes": DOC_CLASSES,
        "feat_dim": DOC_FEAT_DIM,
        "struct_offset": 3584,
        "struct_mean": [float(v) for v in mean_c],
        "struct_std": [float(v) for v in std_c],
        "temperature": round(temperature, 5),
        "hparams": cls_cfg,
        "val_acc": cls_stats["best_val_acc"],
        "val_macro_f1": cls_stats["best_val_macro_f1"],
        "test_acc": round(cls_test_acc, 4),
        "test_macro_f1": round(cls_test_f1, 4),
        "confusion_matrix": cls_cm,
    }
    (models_dir / "doc_classifier_meta.json").write_text(json.dumps(cls_meta, indent=2), encoding="utf-8")

    # --- MODEL 2A: Aadhar Structured Line Extractor ---
    d_ea = np.load(artifacts_dir / "extractor_aadhar_dataset.npz", allow_pickle=False)
    Xa, ya, spa = d_ea["X"], d_ea["y"], d_ea["split"]
    Xa_tr, Xa_va, Xa_te, mean_a, std_a = _standardize_struct_block(Xa[spa == 0], Xa[spa == 1], Xa[spa == 2], 256)
    ya_tr, ya_va, ya_te = ya[spa == 0], ya[spa == 1], ya[spa == 2]
    cnt_a = np.bincount(ya_tr, minlength=len(AADHAR_LINE_LABELS)).astype(np.float32)
    wts_a = np.clip((cnt_a.max() / np.maximum(cnt_a, 1.0)) ** 0.42, 1.0, 3.8)

    torch.manual_seed(142)
    ext_a_net = LineSequenceClassifierNet(
        feat_dim=LINE_FEAT_DIM,
        struct_offset=256,
        num_classes=len(AADHAR_LINE_LABELS),
        hidden_dim=ext_cfg["hidden_dim"],
        num_blocks=ext_cfg["num_blocks"],
        dropout=ext_cfg["dropout"],
    )
    print("\n--- Training Model 2A: Structured Aadhar Line Extractor ---", flush=True)
    ext_a_net, ext_a_stats = _train_torch_model(
        task_name="ExtAadhar",
        model=ext_a_net,
        X_tr=Xa_tr,
        y_tr=ya_tr,
        X_va=Xa_va,
        y_va=ya_va,
        device=device,
        batch_size=ext_cfg["batch_size"],
        lr=ext_cfg["lr"],
        weight_decay=ext_cfg["weight_decay"],
        epochs=28,
        label_smoothing=0.02,
        class_weights=wts_a,
        verbose=True,
    )
    ext_a_net.eval()
    with torch.no_grad():
        te_a_preds = ext_a_net(torch.from_numpy(Xa_te).to(device)).argmax(dim=1).cpu().numpy()
    ext_a_test_acc = float(accuracy_score(ya_te, te_a_preds))
    ext_a_test_f1 = float(f1_score(ya_te, te_a_preds, average="macro", zero_division=0))
    ext_a_rep = classification_report(ya_te, te_a_preds, target_names=AADHAR_LINE_LABELS, output_dict=True, zero_division=0)
    print(f"[Model 2A Aadhar TEST] Acc={ext_a_test_acc*100:.2f}% | Macro-F1={ext_a_test_f1*100:.2f}%", flush=True)

    _export_single_file_onnx(ext_a_net, LINE_FEAT_DIM, models_dir / "extractor_aadhar.onnx")
    ext_a_meta = {
        "model_version": f"exp-ext-aadhar-{rounds_tag}",
        "labels": AADHAR_LINE_LABELS,
        "feat_dim": LINE_FEAT_DIM,
        "struct_offset": 256,
        "struct_mean": [float(v) for v in mean_a],
        "struct_std": [float(v) for v in std_a],
        "hparams": ext_cfg,
        "test_acc": round(ext_a_test_acc, 4),
        "test_macro_f1": round(ext_a_test_f1, 4),
    }
    (models_dir / "extractor_aadhar_meta.json").write_text(json.dumps(ext_a_meta, indent=2), encoding="utf-8")

    # --- MODEL 2B: Samagra Structured Row Extractor ---
    d_es = np.load(artifacts_dir / "extractor_samagra_dataset.npz", allow_pickle=False)
    Xs, ys, sps = d_es["X"], d_es["y"], d_es["split"]
    Xs_tr, Xs_va, Xs_te, mean_s, std_s = _standardize_struct_block(Xs[sps == 0], Xs[sps == 1], Xs[sps == 2], 256)
    ys_tr, ys_va, ys_te = ys[sps == 0], ys[sps == 1], ys[sps == 2]
    cnt_s = np.bincount(ys_tr, minlength=len(SAMAGRA_LINE_LABELS)).astype(np.float32)
    wts_s = np.clip((cnt_s.max() / np.maximum(cnt_s, 1.0)) ** 0.42, 1.0, 3.8)

    torch.manual_seed(242)
    ext_s_net = LineSequenceClassifierNet(
        feat_dim=LINE_FEAT_DIM,
        struct_offset=256,
        num_classes=len(SAMAGRA_LINE_LABELS),
        hidden_dim=ext_cfg["hidden_dim"],
        num_blocks=ext_cfg["num_blocks"],
        dropout=ext_cfg["dropout"],
    )
    print("\n--- Training Model 2B: Structured Samagra Row Extractor ---", flush=True)
    ext_s_net, ext_s_stats = _train_torch_model(
        task_name="ExtSamagra",
        model=ext_s_net,
        X_tr=Xs_tr,
        y_tr=ys_tr,
        X_va=Xs_va,
        y_va=ys_va,
        device=device,
        batch_size=ext_cfg["batch_size"],
        lr=ext_cfg["lr"],
        weight_decay=ext_cfg["weight_decay"],
        epochs=28,
        label_smoothing=0.02,
        class_weights=wts_s,
        verbose=True,
    )
    ext_s_net.eval()
    with torch.no_grad():
        te_s_preds = ext_s_net(torch.from_numpy(Xs_te).to(device)).argmax(dim=1).cpu().numpy()
    ext_s_test_acc = float(accuracy_score(ys_te, te_s_preds))
    ext_s_test_f1 = float(f1_score(ys_te, te_s_preds, average="macro", zero_division=0))
    ext_s_rep = classification_report(ys_te, te_s_preds, target_names=SAMAGRA_LINE_LABELS, output_dict=True, zero_division=0)
    print(f"[Model 2B Samagra TEST] Acc={ext_s_test_acc*100:.2f}% | Macro-F1={ext_s_test_f1*100:.2f}%", flush=True)

    _export_single_file_onnx(ext_s_net, LINE_FEAT_DIM, models_dir / "extractor_samagra.onnx")
    ext_s_meta = {
        "model_version": f"exp-ext-samagra-{rounds_tag}",
        "labels": SAMAGRA_LINE_LABELS,
        "feat_dim": LINE_FEAT_DIM,
        "struct_offset": 256,
        "struct_mean": [float(v) for v in mean_s],
        "struct_std": [float(v) for v in std_s],
        "hparams": ext_cfg,
        "test_acc": round(ext_s_test_acc, 4),
        "test_macro_f1": round(ext_s_test_f1, 4),
    }
    (models_dir / "extractor_samagra_meta.json").write_text(json.dumps(ext_s_meta, indent=2), encoding="utf-8")

    manifest = json.loads((artifacts_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
    report = {
        "rounds_tag": rounds_tag,
        "device": torch.cuda.get_device_name(0) if device.type == "cuda" else "cpu",
        "dataset_summary": manifest,
        "sweep_summary": hp if hp_path.exists() else {},
        "classifier": {
            "test_acc": round(cls_test_acc, 4),
            "test_macro_f1": round(cls_test_f1, 4),
            "temperature": round(temperature, 5),
            "confusion_matrix": cls_cm,
            "per_class": cls_rep,
            "train_seconds": cls_stats["train_seconds"],
            "best_epoch": cls_stats["best_epoch"],
            "onnx_size_kb": round(cls_onnx_p.stat().st_size / 1024.0, 1),
            "low_conf_or_error_count": len(low_conf_audit),
        },
        "extractor_aadhar": {
            "test_acc": round(ext_a_test_acc, 4),
            "test_macro_f1": round(ext_a_test_f1, 4),
            "per_class": ext_a_rep,
            "train_seconds": ext_a_stats["train_seconds"],
            "best_epoch": ext_a_stats["best_epoch"],
            "onnx_size_kb": round((models_dir / "extractor_aadhar.onnx").stat().st_size / 1024.0, 1),
        },
        "extractor_samagra": {
            "test_acc": round(ext_s_test_acc, 4),
            "test_macro_f1": round(ext_s_test_f1, 4),
            "per_class": ext_s_rep,
            "train_seconds": ext_s_stats["train_seconds"],
            "best_epoch": ext_s_stats["best_epoch"],
            "onnx_size_kb": round((models_dir / "extractor_samagra.onnx").stat().st_size / 1024.0, 1),
        },
    }
    (models_dir / "training_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (reports_dir / "training_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="PaperSeek GPU Sweep & Train Pipeline")
    parser.add_argument("--mode", choices=["sweep", "train", "all"], default="all")
    parser.add_argument("--artifacts-dir", type=Path, default=ROOT_DIR / "ml_pipeline" / "artifacts")
    parser.add_argument("--models-dir", type=Path, default=ROOT_DIR / "data" / "models" / "experimental")
    parser.add_argument("--reports-dir", type=Path, default=ROOT_DIR / "ml_pipeline" / "reports")
    parser.add_argument("--tag", type=str, default="v1")
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"Using device: {device}" + (f" ({torch.cuda.get_device_name(0)})" if device.type == "cuda" else ""), flush=True)

    if args.mode in ("sweep", "all"):
        run_sweep(args.artifacts_dir, device)
    if args.mode in ("train", "all"):
        train_final_models(args.artifacts_dir, args.models_dir, args.reports_dir, device, rounds_tag=args.tag)


if __name__ == "__main__":
    main()
