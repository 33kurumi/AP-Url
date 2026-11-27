"""把 .ico 写进 exe 自己的图标资源（替换 RT_GROUP_ICON / RT_ICON）。

为什么需要：runtime\\AP-Url.exe 是 pythonw.exe 的原样副本，进程名已经是自己的，
但任务管理器「详细信息」那一列的图标读的是 exe 的 PE 资源 —— 还是 Python 的。
Win32 自带 UpdateResource，不用 rcedit、不用重写 PE，直接原地替换。

用法：
    python scripts/set_exe_icon.py assets\\icon.ico runtime\\AP-Url.exe
"""

from __future__ import annotations

import ctypes
import struct
import sys
from ctypes import wintypes
from pathlib import Path

RT_ICON = 3
RT_GROUP_ICON = 14
LOAD_LIBRARY_AS_DATAFILE = 0x00000002

kernel32 = ctypes.windll.kernel32
ENUMRESNAMEPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HMODULE, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p
)
ENUMRESLANGPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HMODULE, wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.WORD, ctypes.c_void_p
)

# lpType / lpName 既可以是整数 id（MAKEINTRESOURCE）也可以是指针，
# 所以必须用 c_void_p，不能用 LPCWSTR —— 否则 3 会被当成字符串地址。
kernel32.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
kernel32.BeginUpdateResourceW.restype = wintypes.HANDLE
kernel32.UpdateResourceW.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD, ctypes.c_void_p, wintypes.DWORD
]
kernel32.UpdateResourceW.restype = wintypes.BOOL
kernel32.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
kernel32.EndUpdateResourceW.restype = wintypes.BOOL
kernel32.EnumResourceNamesW.argtypes = [
    wintypes.HMODULE, ctypes.c_void_p, ENUMRESNAMEPROC, ctypes.c_void_p
]
kernel32.EnumResourceNamesW.restype = wintypes.BOOL
kernel32.EnumResourceLanguagesW.argtypes = [
    wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ENUMRESLANGPROC, ctypes.c_void_p
]
kernel32.EnumResourceLanguagesW.restype = wintypes.BOOL


def parse_ico(path: Path) -> list[tuple[int, int, int, int, bytes]]:
    """返回 [(width, height, colorcount, planes_bitcount, raw_image_bytes)]。"""
    data = path.read_bytes()
    reserved, ico_type, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or ico_type != 1:
        raise ValueError(f"不是合法的 ico：{path}")
    out = []
    for i in range(count):
        off = 6 + i * 16
        w, h, colors, _r, planes, bits, size, img_off = struct.unpack_from("<BBBBHHII", data, off)
        out.append((w, h, colors, (planes << 16) | bits, data[img_off:img_off + size]))
    return out


def build_group_dir(entries) -> bytes:
    """GRPICONDIR + GRPICONDIRENTRY（nID 从 1 开始，与 RT_ICON 的 id 对应）。"""
    buf = struct.pack("<HHH", 0, 1, len(entries))
    for idx, (w, h, colors, planes_bits, raw) in enumerate(entries, start=1):
        planes = planes_bits >> 16
        bits = planes_bits & 0xFFFF
        buf += struct.pack("<BBBBHHIH", w, h, colors, 0, planes, bits, len(raw), idx)
    return buf


def group_icon_ids(exe: Path) -> list[int]:
    """列出 exe 里现有 RT_GROUP_ICON 的整数 id。"""
    h = kernel32.LoadLibraryExW(str(exe), None, LOAD_LIBRARY_AS_DATAFILE)
    if not h:
        return []
    found: list[int] = []

    def _cb(_mod, _type, name, _param):
        if not (name >> 16):        # IS_INTRESOURCE：低 16 位就是 id
            found.append(int(name) & 0xFFFF)
        return True

    try:
        kernel32.EnumResourceNamesW(h, ctypes.c_void_p(RT_GROUP_ICON), ENUMRESNAMEPROC(_cb), None)
    finally:
        kernel32.FreeLibrary(h)
    return sorted(found)


def group_icon_langs(exe: Path, gid: int) -> list[int]:
    h = kernel32.LoadLibraryExW(str(exe), None, LOAD_LIBRARY_AS_DATAFILE)
    if not h:
        return [0]
    langs: list[int] = []

    def _cb(_mod, _type, _name, lang, _param):
        langs.append(int(lang) & 0xFFFF)
        return True

    try:
        kernel32.EnumResourceLanguagesW(
            h, ctypes.c_void_p(RT_GROUP_ICON), ctypes.c_void_p(gid), ENUMRESLANGPROC(_cb), None
        )
    finally:
        kernel32.FreeLibrary(h)
    return langs or [0]


def apply_icon(exe: Path, ico: Path) -> int:
    entries = parse_ico(ico)
    if not entries:
        raise ValueError("ico 里没有图像")
    group = build_group_dir(entries)
    gids = group_icon_ids(exe) or [1]
    gid = gids[0]
    langs = group_icon_langs(exe, gid)

    handle = kernel32.BeginUpdateResourceW(str(exe), False)
    if not handle:
        raise OSError(f"BeginUpdateResource 失败：{exe}（文件被占用或没有写权限）")
    ok = True
    try:
        for lang in langs:
            for idx, (_w, _h, _c, _pb, raw) in enumerate(entries, start=1):
                if not kernel32.UpdateResourceW(
                    handle, ctypes.c_void_p(RT_ICON), ctypes.c_void_p(idx),
                    lang, raw, len(raw)
                ):
                    ok = False
            if not kernel32.UpdateResourceW(
                handle, ctypes.c_void_p(RT_GROUP_ICON), ctypes.c_void_p(gid),
                lang, group, len(group)
            ):
                ok = False
    finally:
        # 第二个参数 False = 真的写回去
        if not kernel32.EndUpdateResourceW(handle, not ok):
            ok = False
    if not ok:
        raise OSError("UpdateResource 有一步失败（检查 exe 是否被占用、是否 32/64 位兼容）")
    return gid


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    ico = Path(argv[1])
    exe = Path(argv[2])
    if not ico.exists():
        print(f"[ERROR] ico 不存在：{ico}")
        return 2
    if not exe.exists():
        print(f"[ERROR] exe 不存在：{exe}")
        return 2
    gid = apply_icon(exe, ico)
    print(f"OK: {exe.name} 的图标资源已替换（group id={gid}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
