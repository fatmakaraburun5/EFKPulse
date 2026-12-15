"""Windows GPU performans sayaçları (PDH) ile ekran kartı kullanımı.

NVIDIA/AMD/Intel ayrımı yapmadan Windows'un yerleşik ``GPU Engine`` ve
``GPU Adapter Memory`` sayaçlarını okur. Harici bir bağımlılık veya
yönetici yetkisi gerektirmez; sayaçlar mevcut değilse sessizce devre dışı kalır.
"""
from __future__ import annotations

import ctypes
import re
import threading
from ctypes import wintypes
from typing import Any

from .util import IS_WINDOWS

PDH_FMT_DOUBLE = 0x00000200
PDH_MORE_DATA = 0x800007D2
ERROR_SUCCESS = 0

_ENGINE_COUNTER = r"\GPU Engine(*)\Utilization Percentage"
_MEMORY_COUNTER = r"\GPU Adapter Memory(*)\Dedicated Usage"
_DISK_COUNTER = r"\PhysicalDisk(_Total)\% Disk Time"
_PID_PREFIX_RE = re.compile(r"^pid_\d+_(.+)$", re.IGNORECASE)


class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _PdhValue)]


class GpuCollector:
    """PDH sorgusunu tek bir arka plan iş parçacığından örnekler."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._query: ctypes.c_void_p | None = None
        self._engine: ctypes.c_void_p | None = None
        self._memory: ctypes.c_void_p | None = None
        self._disk: ctypes.c_void_p | None = None
        self._pdh: Any = None
        self.available = False
        self.last_error: str | None = None
        self._last: dict[str, Any] = {"usage": None, "memoryUsed": None, "engine": None, "diskBusy": None}
        if not IS_WINDOWS:
            self.last_error = "Windows GPU sayaçları yalnızca Windows'ta kullanılabilir."
            return
        try:
            self._init_pdh()
        except Exception as exc:  # pragma: no cover - sürücüye özgü hatalar
            self.last_error = str(exc)
            self.close()

    # ------------------------------------------------------------------ PDH
    def _init_pdh(self) -> None:
        pdh = ctypes.WinDLL("pdh.dll")
        pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        pdh.PdhOpenQueryW.restype = wintypes.LONG
        pdh.PdhAddEnglishCounterW.argtypes = [
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        pdh.PdhAddEnglishCounterW.restype = wintypes.LONG
        pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
        pdh.PdhCollectQueryData.restype = wintypes.LONG
        pdh.PdhGetFormattedCounterArrayW.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        pdh.PdhGetFormattedCounterArrayW.restype = wintypes.LONG
        pdh.PdhGetFormattedCounterValue.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(_PdhValue),
        ]
        pdh.PdhGetFormattedCounterValue.restype = wintypes.LONG
        pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
        pdh.PdhCloseQuery.restype = wintypes.LONG
        self._pdh = pdh

        query = ctypes.c_void_p()
        status = pdh.PdhOpenQueryW(None, None, ctypes.byref(query)) & 0xFFFFFFFF
        if status != ERROR_SUCCESS:
            raise OSError(f"PDH sorgusu açılamadı (0x{status:08X})")
        self._query = query

        engine = ctypes.c_void_p()
        st = pdh.PdhAddEnglishCounterW(query, _ENGINE_COUNTER, None, ctypes.byref(engine)) & 0xFFFFFFFF
        if st == ERROR_SUCCESS:
            self._engine = engine
        else:
            self.last_error = f"GPU Engine sayacı yok (0x{st:08X})"

        memory = ctypes.c_void_p()
        st = pdh.PdhAddEnglishCounterW(query, _MEMORY_COUNTER, None, ctypes.byref(memory)) & 0xFFFFFFFF
        if st == ERROR_SUCCESS:
            self._memory = memory
        else:
            self.last_error = (self.last_error + "; " if self.last_error else "") + f"GPU bellek sayacı yok (0x{st:08X})"

        disk = ctypes.c_void_p()
        st = pdh.PdhAddEnglishCounterW(query, _DISK_COUNTER, None, ctypes.byref(disk)) & 0xFFFFFFFF
        if st == ERROR_SUCCESS:
            self._disk = disk
        else:
            self.last_error = (self.last_error + "; " if self.last_error else "") + f"Disk performans sayacı yok (0x{st:08X})"

        if self._engine is None and self._memory is None and self._disk is None:
            raise OSError(self.last_error or "GPU/disk performans sayaçları bulunamadı")
        self.available = True
        # İlk örneklem baz değerini oluşturur; wildcard sayaçlar ikinci toplamada geçerli olur.
        pdh.PdhCollectQueryData(query)

    def _read_array(self, counter: ctypes.c_void_p | None) -> list[tuple[str, float]]:
        """Formatted counter array sonucunu (isim, değer) listesine çevirir."""
        if counter is None or self._pdh is None:
            return []
        pdh = self._pdh
        size = wintypes.DWORD(0)
        count = wintypes.DWORD(0)
        st = pdh.PdhGetFormattedCounterArrayW(counter, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None) & 0xFFFFFFFF
        if st != PDH_MORE_DATA or size.value == 0 or count.value == 0:
            return []
        if size.value > 64 * 1024 * 1024:  # beklenmeyen büyük tamponlara karşı koruma
            return []
        buffer = ctypes.create_string_buffer(size.value)
        st = pdh.PdhGetFormattedCounterArrayW(counter, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buffer) & 0xFFFFFFFF
        if st != ERROR_SUCCESS:
            return []
        items = ctypes.cast(buffer, ctypes.POINTER(_PdhItem))
        result: list[tuple[str, float]] = []
        for index in range(int(count.value)):
            item = items[index]
            if item.FmtValue.CStatus in (0, 1) and item.szName:  # PDH_CSTATUS_VALID_DATA / NEW_DATA
                result.append((item.szName, float(item.FmtValue.doubleValue)))
        return result

    def _read_scalar(self, counter: ctypes.c_void_p | None) -> float | None:
        """Tek değerli PDH sayacını okur (ör. toplam disk meşguliyeti)."""
        if counter is None or self._pdh is None:
            return None
        try:
            value = _PdhValue()
            st = self._pdh.PdhGetFormattedCounterValue(counter, PDH_FMT_DOUBLE, None, ctypes.byref(value)) & 0xFFFFFFFF
            if st == ERROR_SUCCESS and value.CStatus in (0, 1):
                return float(value.doubleValue)
        except Exception:
            return None
        return None

    def sample(self) -> dict[str, Any]:
        """Güncel GPU kullanım yüzdesini, ayrılmış belleği ve disk meşguliyetini döndürür."""
        if not self.available or self._query is None or self._pdh is None:
            return dict(self._last)
        with self._lock:
            try:
                st = self._pdh.PdhCollectQueryData(self._query) & 0xFFFFFFFF
                if st != ERROR_SUCCESS:
                    return dict(self._last)
                usage: float | None = None
                engine_name: str | None = None
                if self._engine is not None:
                    engines: dict[str, float] = {}
                    labels: dict[str, str] = {}
                    for raw_name, value in self._read_array(self._engine):
                        match = _PID_PREFIX_RE.match(raw_name)
                        key = match.group(1) if match else raw_name
                        engines[key] = engines.get(key, 0.0) + max(0.0, value)
                        if "engtype_" in key:
                            labels[key] = key.split("engtype_", 1)[1]
                        else:
                            labels[key] = "GPU"
                    if engines:
                        top_key = max(engines, key=lambda k: engines[k])
                        usage = max(0.0, min(100.0, engines[top_key]))
                        engine_name = labels.get(top_key, "GPU")
                memory_used: int | None = None
                if self._memory is not None:
                    values = self._read_array(self._memory)
                    if values:
                        memory_used = int(sum(max(0.0, v) for _, v in values))
                if usage is not None:
                    self._last["usage"] = round(usage, 1)
                    self._last["engine"] = engine_name
                if memory_used is not None:
                    self._last["memoryUsed"] = memory_used
                if self._disk is not None:
                    busy = self._read_scalar(self._disk)
                    if busy is not None:
                        self._last["diskBusy"] = round(max(0.0, min(100.0, busy)), 1)
                self.last_error = None
            except Exception as exc:  # pragma: no cover
                self.last_error = str(exc)
            return dict(self._last)

    def close(self) -> None:
        try:
            if self._pdh is not None and self._query is not None:
                self._pdh.PdhCloseQuery(self._query)
        except Exception:
            pass
        self._query = None
        self._engine = None
        self._memory = None
        self._disk = None
        self.available = False

    def __del__(self) -> None:  # pragma: no cover
        self.close()
