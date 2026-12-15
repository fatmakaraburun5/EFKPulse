"""EFKPulse ortak yardımcıları."""
from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

IS_WINDOWS = os.name == "nt"


def is_admin() -> bool:
    """Sürecin yönetici yetkisiyle çalışıp çalışmadığını döndürür."""
    if not IS_WINDOWS:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # pragma: no cover - beklenmeyen platform hataları
        return False


def run_hidden(cmd: list[str], timeout: float = 15.0, cwd: str | None = None) -> tuple[int, bytes, bytes]:
    """Konsol penceresi açmadan bir komutu çalıştırır."""
    flags = 0
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            cwd=cwd,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
        )
        return proc.returncode, proc.stdout or b"", proc.stderr or b""
    except subprocess.TimeoutExpired:
        return 1, b"", b"timeout"
    except Exception as exc:
        return 1, b"", str(exc).encode("utf-8", "replace")


def _powershell_exe() -> str:
    """PATH'ten bağımsız olarak Windows PowerShell'in tam yolunu bulur."""
    if IS_WINDOWS:
        root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
        candidate = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            pass
    return "powershell.exe"


def run_ps(script: str, timeout: float = 15.0) -> str:
    """Windows PowerShell betiğini gizli pencerede çalıştırıp UTF-8 çıktısını döndürür."""
    if not IS_WINDOWS:
        return ""
    prefix = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$ProgressPreference = 'SilentlyContinue'; "
        "$ErrorActionPreference = 'SilentlyContinue'; "
    )
    code, out, err = run_hidden(
        [
            _powershell_exe(),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            prefix + script,
        ],
        timeout=timeout,
    )
    text = out.decode("utf-8", "replace").lstrip("\ufeff").strip()
    if not text and err:
        return ""
    return text


def parse_ps_json(text: str, default: Any = None) -> Any:
    """PowerShell ConvertTo-Json çıktısını güvenli biçimde ayrıştırır."""
    if not text:
        return default
    text = text.strip().lstrip("\ufeff")
    # Bazı ortamlarda stdout başına uyarı metni eklenebilir; ilk { veya [ karakterinden başla.
    start_obj = text.find("{")
    start_arr = text.find("[")
    starts = [s for s in (start_obj, start_arr) if s >= 0]
    if starts:
        text = text[min(starts):]
    try:
        return json.loads(text)
    except Exception:
        return default


_PS_DATE_RE = re.compile(r"/Date\((-?\d+)(?:[+-]\d+)?\)/")


def parse_ps_date(value: Any) -> float | None:
    """PowerShell /Date(...)/ veya ISO tarihini unix zaman damgasına çevirir."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # CIM bazen milisaniye cinsinden sayı döndürür.
        return float(value) / 1000.0 if value > 10_000_000_000 else float(value)
    text = str(value)
    match = _PS_DATE_RE.search(text)
    if match:
        return int(match.group(1)) / 1000.0
    try:
        from datetime import datetime

        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def as_list(value: Any) -> list:
    """PowerShell tek öğeyi dizi olarak döndürmediğinde listeye çevirir."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def file_to_data_uri(path: str | Path, mime: str | None = None) -> str | None:
    """Küçük bir görseli base64 data URI'ye dönüştürür."""
    try:
        path = Path(path)
        data = path.read_bytes()
        if mime is None:
            mime = {
                ".svg": "image/svg+xml",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
                ".ico": "image/x-icon",
                ".gif": "image/gif",
                ".bmp": "image/bmp",
            }.get(path.suffix.lower(), "application/octet-stream")
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    except Exception:
        return None


def data_dir(root: Path) -> Path:
    """Uygulama veri klasörünü (log, ayar, webview profili) hazırlar."""
    path = root / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_logging(data_path: Path, debug: bool = False) -> logging.Logger:
    """Dosya + konsol günlüklemesi kurar. ``data_path`` günlük klasörüdür."""
    data_path = Path(data_path)
    try:
        data_path.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    log_path = data_path / "efkpulse.log"
    logger = logging.getLogger("efkpulse")
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    if logger.handlers:
        return logger
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    try:
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setLevel(logging.DEBUG if debug else logging.INFO)
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except Exception:
        pass
    # pythonw altında sys.stderr None olabilir.
    if sys.stderr is not None:
        sh = logging.StreamHandler()
        sh.setLevel(logging.INFO if not debug else logging.DEBUG)
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except Exception:
        return default


def now_ts() -> float:
    return time.time()
