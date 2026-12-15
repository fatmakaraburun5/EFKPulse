"""EFKPulse marka logosu otomatik algılama ve pencere ikonu üretimi.

Proje klasörü ve alt klasörlerinde (öncelikle ``assets/``, ``images/``, ``img/``)
``logo``, ``efksoft``, ``efkpulse``, ``brand`` veya ``firma`` içeren görseller
aranır. Kullanıcının eklediği özel logo paketle gelen varsayılan görsellerin
önüne geçer. Uygun görsel yoksa paketlenmiş EFKSoft logosu kullanılır.
"""
from __future__ import annotations

import base64
import io
import logging
import threading
import time
from pathlib import Path
from typing import Any

from .util import file_to_data_uri

log = logging.getLogger("efkpulse.logo")

_IMAGE_EXTS = {".svg", ".png", ".webp", ".jpg", ".jpeg", ".ico", ".gif", ".bmp"}
_NAME_TOKENS = ("efksoft", "efkpulse", "logo", "brand", "firma")
_SKIP_DIRS = {
    "data", ".venv", "venv", "env", "node_modules", "__pycache__", ".git", ".idea", ".vscode",
    "tests", "core", "web", "dist", "build", "out", "tmp", "temp", "backup", "yedek",
}

# EFKSoft'un resmi marka görsellerinden üretilen/paketlenen varsayılanlar.
_BUNDLED_ICON_PNG = Path("assets") / "efkpulse.png"
_BUNDLED_MARK_PNG = Path("assets") / "efksoft-mark.png"
_BUNDLED_LOGO_PNG = Path("assets") / "efksoft-logo.png"
_BUNDLED_ICO = Path("assets") / "efkpulse.ico"


class LogoResolver:
    def __init__(self, root: Path, extra_roots: list[Path] | None = None, data_dir: Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.data_dir = Path(data_dir).resolve() if data_dir else (self.root / "data")
        self.extra_roots: list[Path] = []
        for candidate in extra_roots or []:
            try:
                resolved_root = Path(candidate).resolve()
            except Exception:
                continue
            if resolved_root.is_dir() and resolved_root != self.root and resolved_root not in self.extra_roots:
                self.extra_roots.append(resolved_root)
        self._scan_roots = [self.root] + self.extra_roots
        self._lock = threading.RLock()
        self._cache: dict[str, Any] | None = None
        self._bundled = {
            (self.root / rel).resolve()
            for rel in (_BUNDLED_ICON_PNG, _BUNDLED_MARK_PNG, _BUNDLED_LOGO_PNG, _BUNDLED_ICO)
        }

    # --------------------------------------------------------------- tarama
    def _candidates(self) -> list[tuple[int, Path]]:
        found: list[tuple[int, Path]] = []
        max_depth = 3
        for scan_root in self._scan_roots:
            for current, dirs, files in os_walk(scan_root):
                try:
                    rel_dir = Path(current).resolve().relative_to(scan_root)
                    depth = len(rel_dir.parts)
                except Exception:
                    continue
                dirs[:] = [d for d in dirs if d.lower() not in _SKIP_DIRS and not d.startswith(".") and depth < max_depth]
                if depth > max_depth:
                    continue
                for filename in files:
                    path = Path(current) / filename
                    ext = path.suffix.lower()
                    if ext not in _IMAGE_EXTS:
                        continue
                    lower = filename.lower()
                    lower_parts = [p.lower() for p in rel_dir.parts]
                    priority_dirs = ("assets", "images", "img", "logos", "logo", "brand", "media", "static", "public", "firma")
                    in_priority_dir = any(p in priority_dirs for p in lower_parts)
                    has_token = any(token in lower for token in _NAME_TOKENS)
                    # Kök dizindeki veya logo klasörlerindeki herhangi bir görsel de adaydır;
                    # marka adı içerenler daha yüksek puanla öne geçer.
                    if not has_token and depth > 0 and not in_priority_dir:
                        continue
                    try:
                        resolved = path.resolve()
                    except Exception:
                        continue
                    if resolved in self._bundled:
                        continue  # Paketlenmiş varsayılanlar özel adayların önüne geçmez.
                    score = 0
                    if has_token:
                        if "efksoft" in lower or "efkpulse" in lower:
                            score += 60
                        if "logo" in lower:
                            score += 40
                        if "brand" in lower or "firma" in lower:
                            score += 25
                    else:
                        score += 6
                    if in_priority_dir:
                        score += 18
                    elif depth == 0:
                        score += 22
                    score += {".svg": 8, ".png": 7, ".webp": 6, ".ico": 4, ".jpg": 3, ".jpeg": 3, ".gif": 2, ".bmp": 1}.get(ext, 0)
                    try:
                        size = path.stat().st_size
                        if size < 100:
                            continue
                        if size > 25 * 1024 * 1024:
                            continue
                        if size < 1000:
                            score -= 15
                    except OSError:
                        continue
                    found.append((score, resolved))
        found.sort(key=lambda item: (-item[0], str(item[1]).lower()))
        return found

    # --------------------------------------------------------------- dönüştürme
    def _raster_to_data_uri(self, path: Path, max_side: int = 512) -> str | None:
        try:
            from PIL import Image

            with Image.open(path) as img:
                img.seek(0)
                image = img.convert("RGBA")
                image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                buffer = io.BytesIO()
                image.save(buffer, format="PNG", optimize=True)
                return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
        except Exception as exc:
            log.debug("Logo raster dönüştürülemedi (%s): %s", path, exc)
            return None

    def _svg_to_data_uri(self, path: Path) -> str | None:
        try:
            if path.stat().st_size > 2 * 1024 * 1024:
                return None
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "<svg" not in text.lower():
                return None
            return file_to_data_uri(path, "image/svg+xml;charset=utf-8")
        except Exception:
            return None

    def _make_ico(self, path: Path) -> Path | None:
        """Özel raster logodan pencere ikonu üretir; başarısızsa None döndürür."""
        try:
            from PIL import Image

            data_dir = self.data_dir
            data_dir.mkdir(parents=True, exist_ok=True)
            out = data_dir / "window_icon.ico"
            with Image.open(path) as img:
                img.seek(0)
                image = img.convert("RGBA")
                # Kare tuvale ortala (pencere ikonu kare olmalı)
                side = max(image.size)
                canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
                canvas.paste(image, ((side - image.width) // 2, (side - image.height) // 2), image if image.mode == "RGBA" else None)
                canvas.save(out, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
            return out
        except Exception as exc:
            log.debug("Pencere ikonu üretilemedi: %s", exc)
            return None

    # --------------------------------------------------------------- çözümleme
    def _default_branding(self) -> dict[str, Any]:
        # Arayüzde resmi EFKSoft markasından üretilen kare EFKPulse ikonu gösterilir.
        candidates = [(_BUNDLED_ICON_PNG, "raster"), (_BUNDLED_MARK_PNG, "raster"), (_BUNDLED_LOGO_PNG, "raster"), (_BUNDLED_ICO, "raster")]
        ico = self.root / _BUNDLED_ICO
        icon_png = self.root / _BUNDLED_ICON_PNG
        data_uri = None
        source_file = ""
        for rel_path, _kind in candidates:
            candidate = self.root / rel_path
            if not candidate.is_file():
                continue
            data_uri = self._raster_to_data_uri(candidate)
            if data_uri:
                source_file = str(rel_path)
                break
        if not ico.is_file() and icon_png.is_file():
            ico = self._make_ico(icon_png) or ico
        if not data_uri:
            # Son çare: gömülü minimal SVG.
            fallback = (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
                '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
                '<stop offset="0" stop-color="#2563eb"/><stop offset="1" stop-color="#a855f7"/></linearGradient></defs>'
                '<rect width="64" height="64" rx="16" fill="#0b1030"/>'
                '<path d="M18 42 32 16l14 26-14 8z" fill="url(#g)"/></svg>'
            )
            data_uri = "data:image/svg+xml;base64," + base64.b64encode(fallback.encode("utf-8")).decode("ascii")
        return {
            "dataUri": data_uri,
            "iconPath": str(ico) if ico.is_file() else None,
            "source": "bundled",
            "sourceFile": source_file,
            "isCustom": False,
            "resolvedAt": int(time.time() * 1000),
        }

    def resolve(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._cache is not None and not force:
                return dict(self._cache)
            branding: dict[str, Any] | None = None
            for score, path in self._candidates():
                ext = path.suffix.lower()
                data_uri: str | None = None
                icon_path: str | None = None
                if ext == ".svg":
                    data_uri = self._svg_to_data_uri(path)
                    if not data_uri:
                        continue
                    # SVG'yi pencere ikonuna çeviremiyoruz; paketlenmiş .ico kullanılır.
                    bundled_ico = self.root / _BUNDLED_ICO
                    icon_path = str(bundled_ico) if bundled_ico.is_file() else None
                else:
                    data_uri = self._raster_to_data_uri(path)
                    if not data_uri:
                        continue
                    if ext == ".ico":
                        icon_path = str(path)
                    else:
                        made = self._make_ico(path)
                        icon_path = str(made) if made else (str(self.root / _BUNDLED_ICO) if (self.root / _BUNDLED_ICO).is_file() else None)
                try:
                    rel = str(path.relative_to(self.root))
                except Exception:
                    rel = str(path)  # exe yanına bırakılan özel logo (paket dışı)
                branding = {
                    "dataUri": data_uri,
                    "iconPath": icon_path,
                    "source": "custom",
                    "sourceFile": rel,
                    "isCustom": True,
                    "resolvedAt": int(time.time() * 1000),
                    "score": score,
                }
                log.info("Özel marka logosu algılandı: %s", rel)
                break
            if branding is None:
                branding = self._default_branding()
            self._cache = branding
            return dict(branding)

    def get_branding(self) -> dict[str, Any]:
        return self.resolve()

    def refresh(self) -> dict[str, Any]:
        return self.resolve(force=True)


def os_walk(root: Path):
    """os.walk sarmalayıcısı (testlerde kolay değiştirilebilir)."""
    import os

    return os.walk(root)
