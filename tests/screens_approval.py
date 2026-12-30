"""Screenshots of every state of the 1.3 approval window, light and dark.

Run by hand on Windows (not collected by pytest):

    .venv\\Scripts\\python tests\\screens_approval.py

Fake data only. The unlock step is a stand-in that sleeps; Windows Hello is
never called. Each window closes itself within 5 seconds. Writes PNGs to
build/screens/, a grayscale copy of the odd moment (BRAND-05) and
summary.json with the fonts Tk used (BRAND-06) and the count of exact `odd`
pixels per shot (BRAND-02).
"""

from __future__ import annotations

import ctypes
import json
import struct
import sys
import time
import zlib
from ctypes import wintypes
from pathlib import Path

from keybox.core import brand
from keybox.platform.base import ApprovalRequest, KeyAsk
from keybox.platform.windows import approval, dialogs

OUT = Path(__file__).resolve().parent.parent / "build" / "screens"
CLOSE_BY_MS = 4500  # every window is gone within 5 s, whatever happens

BASE = dict(
    agent="Claude Code", agent_detail="claude.exe (pid 1234)",
    keys=(KeyAsk("OPENAI_API_KEY", False, ("OPENAI_API_KEY",)),),
    command="npm start", program=r"C:\Program Files\nodejs\npm.cmd",
    folder=r"C:\code\corner-bookshop",
)


def request(**changes) -> ApprovalRequest:
    return ApprovalRequest(**{**BASE, **changes})


NEW = (KeyAsk("OPENAI_API_KEY", True, ("OPENAI_API_KEY",)),)
STATES = {
    "everyday": (request(), []),
    "everyday-long-command": (request(command="node scripts/build.js --env production --out dist/app "
                                       "--minify --sourcemap --report reports/size.json"), []),
    "waiting-for-hello": (request(), ["wait"]),
    "odd-first-time": (request(keys=NEW), []),
    "odd-mistyped": (request(keys=NEW), ["type:corner-bookhsop"]),
    "odd-typed": (request(keys=NEW), ["type:corner-bookshop"]),
    "program-in-project": (request(
        program=r"C:\code\corner-bookshop\node_modules\.bin\vite.cmd", command="vite",
        program_inside=True,
        notes=("This program is a file inside this project, where anything can put one: "
               r"C:\code\corner-bookshop\node_modules\.bin\vite.cmd",)), []),
    "odd-masking-off": (request(no_scrub=True), []),
    "odd-public-build": (request(
        keys=(KeyAsk("OPENAI_API_KEY", False, ("NEXT_PUBLIC_OPENAI_KEY",)),),
        public_names=("NEXT_PUBLIC_OPENAI_KEY",),
        notes=("NEXT_PUBLIC_OPENAI_KEY: this name gets baked into a public website build. "
               "The value of OPENAI_API_KEY would be published.",)), []),
    "new-address": (request(notes=(
        "New or changed here: OPENAI_BASE_URL. If you didn't expect that, press Esc.",)), []),
}


# --- screen capture (GDI) and a tiny PNG writer --------------------------------

class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def grab(hwnd: int) -> tuple[int, int, bytes]:
    """(width, height, RGB bytes) of the window as it is on screen."""
    user32, gdi32, dwm = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.dwmapi
    rect = wintypes.RECT()
    if dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)):
        user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    user32.GetDC.restype = wintypes.HDC
    screen = user32.GetDC(None)
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    memory = gdi32.CreateCompatibleDC(wintypes.HDC(screen))
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    bitmap = gdi32.CreateCompatibleBitmap(wintypes.HDC(screen), width, height)
    gdi32.SelectObject(wintypes.HDC(memory), wintypes.HBITMAP(bitmap))
    gdi32.BitBlt(wintypes.HDC(memory), 0, 0, width, height, wintypes.HDC(screen),
                 rect.left, rect.top, 0x00CC0020)  # SRCCOPY
    header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    buffer = ctypes.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(wintypes.HDC(memory), wintypes.HBITMAP(bitmap), 0, height, buffer,
                    ctypes.byref(header), 0)
    gdi32.DeleteObject(wintypes.HBITMAP(bitmap))
    gdi32.DeleteDC(wintypes.HDC(memory))
    user32.ReleaseDC(None, wintypes.HDC(screen))
    bgra = buffer.raw
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
    return width, height, bytes(rgb)


def write_png(path: Path, width: int, height: int, rgb: bytes, gray: bool = False) -> None:
    if gray:
        rgb = bytes(round(0.2126 * rgb[i] + 0.7152 * rgb[i + 1] + 0.0722 * rgb[i + 2])
                    for i in range(0, len(rgb), 3))
    channels = 1 if gray else 3
    stride = width * channels
    raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 0 if gray else 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def count_color(rgb: bytes, color: str) -> int:
    target = bytes.fromhex(color.lstrip("#"))
    return sum(1 for i in range(0, len(rgb), 3) if rgb[i:i + 3] == target)


# --- drive each state ---------------------------------------------------------

def shoot(name: str, req: ApprovalRequest, steps: list[str], mode: str) -> dict:
    shot: dict = {}
    started = time.monotonic()

    def fake_unlock(hwnd):  # stands in for Windows Hello, which is never called
        time.sleep(1.2)
        return b"fake-signature"

    def hook(kind, parts):
        root, finish = parts["root"], parts["finish"]
        root.after(CLOSE_BY_MS, lambda: finish("denied"))  # the 5 s promise
        delay = 500
        for step in steps:
            if step.startswith("type:"):
                text = step[5:]

                def type_it(text=text):
                    parts["entry"].insert(0, text)
                    parts["entry"].event_generate("<Return>")
                root.after(300, type_it)
                delay = 700
            elif step == "wait":
                delay = 1500  # Hello (the stand-in) has started by now

        def capture():
            root.update()
            width, height, rgb = grab(dialogs._hwnd(root))
            path = OUT / f"{name}-{mode}.png"
            write_png(path, width, height, rgb)
            shot.update(file=path.name, size=[width, height],
                        odd_pixels=count_color(rgb, brand.colors(mode)["odd"]),
                        footer=parts["status"].get(), message=parts["message"].get(),
                        sentence=parts["moment"].sentence, kind=parts["moment"].kind)
            if name == "odd-first-time":
                gray = OUT / f"{name}-{mode}-grayscale.png"
                write_png(gray, width, height, rgb, gray=True)
                shot["grayscale"] = gray.name
            root.after(100, lambda: finish("denied"))

        root.after(delay, capture)

    dialogs._test_hook = hook
    result = approval.show(req, fake_unlock, mode=mode)
    shot["closed_after_s"] = round(time.monotonic() - started, 2)
    shot["decision"] = result.decision
    return shot


def main() -> int:
    if sys.platform != "win32":
        print("Windows only.")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    summary = {"fonts_used": {}, "shots": {}}
    for mode in ("light", "dark"):
        for name, (req, steps) in STATES.items():
            summary["shots"][f"{name}-{mode}"] = shoot(name, req, steps, mode)
    summary["fonts_used"] = dict(approval.FONTS_USED)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
