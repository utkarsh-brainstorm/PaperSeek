from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from typing import Any

import psutil


@dataclass
class HardwareProfile:
    cpu_name: str
    cpu_cores: int
    ram_total_mb: int
    has_dedicated_gpu: bool
    dedicated_gpu_name: str
    dedicated_gpu_vram_mb: int
    has_integrated_gpu: bool
    integrated_gpu_name: str
    paddle_cuda_available: bool
    requested_mode: str  # auto | dedicated | integrated | cpu
    resolved_tier: str   # dedicated | integrated | cpu
    resolved_label: str
    paddle_device: str   # gpu:0 | cpu

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _probe_nvidia_gpu() -> tuple[bool, str, int]:
    if not shutil.which("nvidia-smi"):
        return False, "", 0
    try:
        kwargs: dict[str, object] = {
            "stderr": subprocess.DEVNULL,
            "text": True,
            "timeout": 3,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total",
                "--format=csv,noheader,nounits",
            ],
            **kwargs,
        ).strip()
        if not out:
            return False, "", 0
        first_line = out.splitlines()[0]
        parts = [p.strip() for p in first_line.split(",")]
        name = parts[0] if parts else "NVIDIA GPU"
        vram = int(float(parts[1])) if len(parts) > 1 and parts[1].isdigit() else 0
        return True, name, vram
    except Exception:
        return False, "", 0


def _probe_integrated_gpu() -> tuple[bool, str]:
    if platform.system().lower() != "linux":
        return False, ""
    try:
        if shutil.which("lspci"):
            out = subprocess.check_output(["lspci"], stderr=subprocess.DEVNULL, text=True, timeout=3)
            for line in out.splitlines():
                low = line.lower()
                if any(k in low for k in ("vga compatible controller", "display controller", "3d controller")):
                    if "intel" in low or ("amd" in low and any(x in low for x in ("renoir", "cezanne", "vega", "radeon graphics"))):
                        desc = line.split(":", 2)[-1].strip()
                        return True, desc
    except Exception:
        pass
    return False, ""


def _check_paddle_cuda() -> bool:
    try:
        import paddle

        return bool(paddle.device.is_compiled_with_cuda() and paddle.device.cuda.device_count() > 0)
    except Exception:
        return False


def detect_hardware(requested_mode: str = "auto") -> HardwareProfile:
    mode = (requested_mode or "auto").lower()
    if mode not in ("auto", "dedicated", "integrated", "cpu"):
        mode = "auto"

    cpu_cores = os.cpu_count() or 4
    ram_mb = int(psutil.virtual_memory().total / (1024 * 1024))
    cpu_name = platform.processor() or platform.machine()

    has_ded, ded_name, ded_vram = _probe_nvidia_gpu()
    has_igpu, igpu_name = _probe_integrated_gpu()
    paddle_cuda = _check_paddle_cuda()

    # Resolve effective execution tier
    if mode == "cpu":
        resolved_tier = "cpu"
        paddle_device = "cpu"
        label = f"CPU Only ({cpu_cores} cores)"
    elif mode == "integrated":
        resolved_tier = "integrated"
        paddle_device = "cpu"  # PaddleOCR executes on optimized CPU threads when targeting iGPU host
        label = (
            f"Integrated GPU / Host ({igpu_name})"
            if has_igpu
            else f"Integrated / Host CPU Fallback ({cpu_cores} cores)"
        )
    elif mode == "dedicated":
        if has_ded and paddle_cuda:
            resolved_tier = "dedicated"
            paddle_device = "gpu:0"
            label = f"Dedicated GPU: {ded_name} ({ded_vram} MB VRAM)"
        else:
            resolved_tier = "cpu"
            paddle_device = "cpu"
            label = (
                f"CPU Fallback (Dedicated GPU CUDA unavailable: {ded_name})"
                if has_ded
                else f"CPU Fallback (No Dedicated GPU detected)"
            )
    else:
        # auto: Dedicated GPU > Integrated GPU > CPU
        if has_ded and paddle_cuda:
            resolved_tier = "dedicated"
            paddle_device = "gpu:0"
            label = f"Dedicated GPU: {ded_name} ({ded_vram} MB VRAM)"
        elif has_igpu:
            resolved_tier = "integrated"
            paddle_device = "cpu"
            label = f"Integrated GPU / Host ({igpu_name})"
        else:
            resolved_tier = "cpu"
            paddle_device = "cpu"
            label = f"CPU Only ({cpu_cores} cores)"

    return HardwareProfile(
        cpu_name=cpu_name,
        cpu_cores=cpu_cores,
        ram_total_mb=ram_mb,
        has_dedicated_gpu=has_ded,
        dedicated_gpu_name=ded_name,
        dedicated_gpu_vram_mb=ded_vram,
        has_integrated_gpu=has_igpu,
        integrated_gpu_name=igpu_name,
        paddle_cuda_available=paddle_cuda,
        requested_mode=mode,
        resolved_tier=resolved_tier,
        resolved_label=label,
        paddle_device=paddle_device,
    )
