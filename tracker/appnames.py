"""
appnames.py – Resolve an exe path to a human-friendly application name.

Resolution order:
1. config ``app_name_overrides`` (keyed by lower-case exe filename).
2. FileDescription from the exe's version-info resource (via version.dll).
3. Fallback: capitalised exe stem, e.g. "chrome" → "Chrome".

A per-process LRU-style cache prevents redundant version.dll calls.

Browser processes are merged: "Google Chrome", "Microsoft Edge", "Mozilla Firefox",
"Opera" etc. all stay as-is (their FileDescriptions are already distinct).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# version.dll structures
# ---------------------------------------------------------------------------
_ver = ctypes.windll.version


def _get_file_description(path: str) -> Optional[str]:
    """Extract the FileDescription string from a PE version-info resource."""
    try:
        # Step 1: get required buffer size
        dummy_handle = ctypes.wintypes.DWORD(0)
        size = _ver.GetFileVersionInfoSizeW(path, ctypes.byref(dummy_handle))
        if not size:
            return None

        # Step 2: read raw version block
        buf = ctypes.create_string_buffer(size)
        if not _ver.GetFileVersionInfoW(path, 0, size, buf):
            return None

        # Step 3: query the FileDescription for the first language/codepage
        # First, enumerate available translations
        lang_buf = ctypes.c_void_p()
        lang_size = ctypes.wintypes.UINT()
        ok = _ver.VerQueryValueW(
            buf,
            r"\VarFileInfo\Translation",
            ctypes.byref(lang_buf),
            ctypes.byref(lang_size),
        )
        if ok and lang_size.value >= 4:
            # First WORD = language id, second WORD = code page
            lang = ctypes.cast(lang_buf, ctypes.POINTER(ctypes.c_uint16))
            lang_id = lang[0]
            code_page = lang[1]
            sub_block = f"\\StringFileInfo\\{lang_id:04X}{code_page:04X}\\FileDescription"
        else:
            # Try the common English/Unicode block
            sub_block = r"\StringFileInfo\040904B0\FileDescription"

        str_buf = ctypes.c_void_p()
        str_len = ctypes.wintypes.UINT()
        ok = _ver.VerQueryValueW(
            buf,
            sub_block,
            ctypes.byref(str_buf),
            ctypes.byref(str_len),
        )
        if ok and str_len.value:
            result = ctypes.wstring_at(str_buf.value, str_len.value).rstrip("\x00")
            return result or None

        # Fallback sub-block if first attempt failed
        sub_block2 = r"\StringFileInfo\040904E4\FileDescription"
        ok = _ver.VerQueryValueW(
            buf, sub_block2, ctypes.byref(str_buf), ctypes.byref(str_len)
        )
        if ok and str_len.value:
            result = ctypes.wstring_at(str_buf.value, str_len.value).rstrip("\x00")
            return result or None

        return None
    except Exception as exc:
        logger.debug("_get_file_description(%s): %s", path, exc)
        return None


# ---------------------------------------------------------------------------
# Name cache  {lower_exe_path: friendly_name}
# ---------------------------------------------------------------------------
_cache: dict[str, str] = {}
_MAX_CACHE = 512


def resolve(
    exe_path: Optional[str],
    overrides: dict[str, str],
    ignored_lower: frozenset[str],
) -> str:
    """Return the friendly app name for an exe path.

    Returns ``"Other"`` for ignored processes or when path is None.
    """
    if not exe_path:
        return "Other"

    exe_name = os.path.basename(exe_path)
    exe_lower = exe_name.lower()

    # Ignored list
    if exe_lower in ignored_lower:
        return "Other"

    # User override (keyed by lower-case exe filename)
    if exe_lower in overrides:
        return overrides[exe_lower]

    # Cache hit
    path_lower = exe_path.lower()
    cached = _cache.get(path_lower)
    if cached is not None:
        return cached

    # FileDescription from version resources
    name = _get_file_description(exe_path)

    if not name:
        # Fallback: capitalise exe stem
        stem = os.path.splitext(exe_name)[0]
        name = stem.capitalize()

    # Trim cache if it grows too large (simple eviction: clear half)
    if len(_cache) >= _MAX_CACHE:
        keys = list(_cache.keys())[: _MAX_CACHE // 2]
        for k in keys:
            del _cache[k]

    _cache[path_lower] = name
    return name


def clear_cache() -> None:
    _cache.clear()
