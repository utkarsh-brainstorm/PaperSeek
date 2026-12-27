from __future__ import annotations

import argparse
import gc
import json
import os
import socket
import struct
import sys
from typing import Any

os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
os.environ.setdefault("FLAGS_allocator_strategy", "auto_growth")
os.environ.setdefault("FLAGS_fraction_of_gpu_memory_to_use", "0.65")

import numpy as np


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("Socket closed cleanly")
        buf.extend(chunk)
    return bytes(buf)


def send_frame(sock: socket.socket, header: dict[str, Any], payload: bytes = b"") -> None:
    hdr_bytes = json.dumps(header).encode("utf-8")
    sock.sendall(struct.pack("!II", len(hdr_bytes), len(payload)) + hdr_bytes + payload)


def recv_frame(sock: socket.socket) -> tuple[dict[str, Any], bytes]:
    hdr_len, pay_len = struct.unpack("!II", _recv_exact(sock, 8))
    hdr_bytes = _recv_exact(sock, hdr_len)
    payload = _recv_exact(sock, pay_len) if pay_len > 0 else b""
    return json.loads(hdr_bytes.decode("utf-8")), payload


def _release_cuda_cache() -> None:
    gc.collect()
    try:
        import paddle

        if paddle.device.is_compiled_with_cuda() and paddle.device.cuda.device_count() > 0:
            paddle.device.cuda.synchronize()
            paddle.device.cuda.empty_cache()
    except Exception:
        pass


def run_worker_client(port: int, token: str, device: str) -> int:
    from backend.services.ocr_service import PaddleOcrEngine

    engine = PaddleOcrEngine(paddle_device=device)
    sock = socket.create_connection(("127.0.0.1", port), timeout=120.0)
    pages_processed = 0

    try:
        send_frame(sock, {"cmd": "hello", "token": token, "pid": os.getpid()})
        while True:
            try:
                hdr, payload = recv_frame(sock)
            except EOFError:
                break

            cmd = hdr.get("cmd")
            if cmd == "quit":
                send_frame(sock, {"ok": True, "cmd": "bye"})
                break

            if cmd == "ping":
                send_frame(sock, {"ok": True, "cmd": "pong"})
                continue

            if cmd == "release":
                engine.release()
                _release_cuda_cache()
                send_frame(sock, {"ok": True, "cmd": "released"})
                continue

            if cmd == "ocr":
                try:
                    h = int(hdr["height"])
                    w = int(hdr["width"])
                    c = int(hdr["channels"])
                    lang = str(hdr.get("lang", "hi+en"))
                    arr = np.frombuffer(payload, dtype=np.uint8).reshape((h, w, c)).copy()
                    res = engine.recognize(arr, lang=lang)
                    del arr
                    pages_processed += 1
                    # Periodically trim cached CUDA workspace slabs to prevent 4GB VRAM creep
                    if pages_processed % 15 == 0:
                        _release_cuda_cache()
                    send_frame(
                        sock,
                        {
                            "ok": True,
                            "text": res.text,
                            "engine_name": res.engine_name,
                            "engine_version": res.engine_version,
                            "language_detected": res.language_detected,
                            "avg_confidence": res.avg_confidence,
                            "regions": res.regions,
                        },
                    )
                except Exception as exc:
                    send_frame(sock, {"ok": False, "error": str(exc)})
                continue
    finally:
        try:
            engine.release()
            _release_cuda_cache()
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="PaperSeek isolated GPU OCR worker subprocess")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", type=str, required=True)
    parser.add_argument("--device", type=str, default="gpu:0")
    args = parser.parse_args(argv)
    sys.exit(run_worker_client(args.port, args.token, args.device))


if __name__ == "__main__":
    main()
