"""A floating liquid-glass status ring for Windows.

A C-shaped arc reports battery. Four dots closing its gap report volume, borrowed by
brightness and the mic while those are in use. The centre glyph rests on Wi-Fi
and morphs -- strokes swinging round or drawing in and growing out, never crossing
or cross-fading -- to whichever control you just touched, then settles back.

A small dot above the Wi-Fi sign shows while any app is using the microphone.

Scroll to change the volume, drag with the left mouse button, click for Quick
Settings, Ctrl + wheel (or pinch) to resize, right-click for the menu.

Needs nothing but Python: the ring and icons are GDI+, the glass is a Direct3D
shader, and readings come straight from Windows. That is what keeps it small.
Everything runs on one thread, and every bitmap, brush, texture and COM pointer
has a single owner that frees it.
"""

import ctypes
import json
import math
import os
import time
import zlib
from ctypes import byref, wintypes as wt
from functools import partial

DEG = math.pi / 180
CX, CY = 130.0, 118.0
RING_R, RING_W = 86.0, 11.0
ARC_START, ARC_SWEEP = 140.6, 258.8
DOT_R = RING_W / 2
# The dots carry the ring on across its gap: same circle, same thickness, evenly
# spaced from one end of the arc round to the other.
DOTS = [(CX + RING_R * math.cos(a), CY + RING_R * math.sin(a))
        for a in ((ARC_START - (360 - ARC_SWEEP) * i / 5) * DEG for i in (1, 2, 3, 4))]
BOX = 220.0             # the content fits a circle this wide around (CX, CY)
CONTENT = 0.93          # leaves the glass rim room to bend light undisturbed
MIC_DOT = (CX, 74.0, 5.0)   # x, y, radius: just above the tallest glyph
SCROLL_STEP = 2         # percent of volume per wheel notch, as Windows' keys do
REST_S = 1.7
LIGHT = -2.2            # where light comes from at rest: over the left shoulder
SWEEP_S = 0.75          # a sweep of light down through the glass
GONE, GROW = 0.32, 0.45  # when old strokes have drawn in, and new ones start
SCALE_MIN, SCALE_MAX = 0.34, 1.70

CFG = os.path.join(os.environ.get("APPDATA", "."), "FluentStatusRing", "config.json")


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def lerp(a, b, t):
    return a + (b - a) * t


def mix(a, b, t):
    return tuple(p + (q - p) * t for p, q in zip(a, b))


def smooth(t):
    t = clamp(t)
    return t * t * (3 - 2 * t)


# --- Glyph geometry ---------------------------------------------------------
# A glyph is one filled body of six cubics, so any body can bend into any other,
# plus a few strokes. A stroke is [shape, root, extent, opacity]: an arc
# (cx, cy, r, from, to) or a line (x0, y0, x1, y1), the point along it that it
# grows from (0 start, 1 end), and how much of it is out.

def a8(cx, cy, r, a0, a1):
    t0, t1 = a0 * DEG, a1 * DEG
    k = 4 / 3 * math.tan((t1 - t0) / 4) * r
    ax, ay = cx + r * math.cos(t0), cy + r * math.sin(t0)
    bx, by = cx + r * math.cos(t1), cy + r * math.sin(t1)
    return [ax, ay,
            ax - k * math.sin(t0), ay + k * math.cos(t0),
            bx + k * math.sin(t1), by - k * math.cos(t1),
            bx, by]


def l8(x0, y0, x1, y1):
    return [x0, y0,
            x0 + (x1 - x0) / 3, y0 + (y1 - y0) / 3,
            x0 + 2 * (x1 - x0) / 3, y0 + 2 * (y1 - y0) / 3,
            x1, y1]


def arc(cx, cy, r, a0, a1, root=0.5, extent=1.0, opacity=1.0):
    return [(cx, cy, r, a0, a1), root, extent, opacity]


def line(x0, y0, x1, y1, root=0.0, extent=1.0):
    return [(x0, y0, x1, y1), root, extent, 1.0]


def grown(shape, root, extent):
    """The cubic for the part of a stroke that is out."""
    t0, t1 = root * (1 - extent), root + (1 - root) * extent
    if len(shape) == 5:
        cx, cy, r, a0, a1 = shape
        return a8(cx, cy, r, lerp(a0, a1, t0), lerp(a0, a1, t1))
    x0, y0, x1, y1 = shape
    return l8(lerp(x0, x1, t0), lerp(y0, y1, t0), lerp(x0, x1, t1), lerp(y0, y1, t1))


def segs(parts):
    out = [parts[0][0], parts[0][1]]
    for s in parts:
        out += s[2:8]
    return out


def circ_b(cx, cy, r):
    return segs([a8(cx, cy, r, i * 60, i * 60 + 60) for i in range(6)])


def cap_b(cx, y0, y1, r):
    return segs([l8(cx + r, y0 + r, cx + r, y1 - r),
                 a8(cx, y1 - r, r, 0, 90),
                 a8(cx, y1 - r, r, 90, 180),
                 l8(cx - r, y1 - r, cx - r, y0 + r),
                 a8(cx, y0 + r, r, 180, 270),
                 a8(cx, y0 + r, r, 270, 360)])


CONE_PTS = [(105, 110), (115, 110), (128, 97), (128, 139), (115, 126), (105, 126)]
CONE_B = segs([l8(*CONE_PTS[i], *CONE_PTS[(i + 1) % 6]) for i in range(6)])
MIC_B = cap_b(CX, 90, 126, 8)
AIR_B = cap_b(CX, 90, 152, 6)
DOT_B = circ_b(CX, 140, 5.5)


def line_up(body, onto):
    """The same outline, started from the corner that best matches `onto`.
    Otherwise a circle turning into a cone would fold through itself."""
    pts = [body[i:i + 6] for i in range(2, 38, 6)]
    mx, my = (sum(q[k] for q in pts) / 6 for k in (4, 5))
    ox, oy = sum(onto[6:38:6]) / 6, sum(onto[7:38:6]) / 6
    best = None
    for k in range(6):
        turn = pts[k:] + pts[:k]
        off = sum((q[4] - mx - onto[6 + 6 * i] + ox) ** 2 + (q[5] - my - onto[7 + 6 * i] + oy) ** 2
                  for i, q in enumerate(turn))
        if best is None or off < best[0]:
            best = off, turn
    turn = best[1]
    return turn[-1][4:] + [v for q in turn for v in q]


def wifi_n(bars):
    return [arc(CX, 139, r, -135, -45, opacity=1.0 if i <= bars - 2 else 0.22)
            for i, r in enumerate((20, 34, 48))]


def vol_n(v):
    n = 0 if v == 0 else 1 if v <= 33 else 2 if v <= 66 else 3
    return [arc(128, CY, r, -50, 50, extent=1.0 if i < n else 0.0)
            for i, r in enumerate((11, 19, 27))]


def mute_n():
    return [line(134, 111, 148, 125, 0.5), line(148, 111, 134, 125, 0.5)]


def bri_b(b):
    return circ_b(CX, CY, 8 + 2 * (b / 100))


def bri_n(b, slim):
    """Rays start a little further out on a small widget, clear of the core."""
    u = b / 100
    r0, r1 = 13 + 1.2 * slim, 13 + 14
    out = []
    for i in range(8):
        t = (i * 45 + 22.5 * u) * DEG
        c, s = math.cos(t), math.sin(t)
        out.append(line(CX + r0 * c, CY + r0 * s, CX + r1 * c, CY + r1 * s,
                        extent=clamp((u - 0.10) / 0.90)))
    return out


def air_n():
    """Swept wings and tailplane; the fuselage is the filled body."""
    return [line(CX, 112, 96, 132), line(CX, 112, 164, 132),
            line(CX, 144, 115, 153), line(CX, 144, 145, 153)]


def mic_n(on):
    return [arc(CX, CY, 18, 90, 155, 0.0), arc(CX, CY, 18, 25, 90, 1.0),
            line(CX, 136, CX, 146), line(120, 146, 140, 146, 0.5),
            line(106, 92, 154, 140, extent=0.0 if on else 1.0)]


# Glyphs whose strokes correspond one to one, and so can turn straight into each
# other. All other pairs draw one set in before the next grows out.
KIN = {"wifi": "arcs", "vol": "arcs", "micOn": "mic", "micOff": "mic", "bri": "sun",
       "mute": "cross", "air": "plane"}


# --- Windows ----------------------------------------------------------------

P, I, U, F = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_float
_CODES = {"p": P, "i": I, "u": U, "f": F, "z": ctypes.c_size_t,
          "w": wt.LPCWSTR, "v": None, "l": ctypes.c_ssize_t}


def bind(dll, table, prefix=""):
    """Declare signatures as 'name:result<args>' so a pointer never gets cut
    to 32 bits on the way through ctypes."""
    lib = ctypes.WinDLL(dll, use_last_error=True)
    for item in table.split():
        name, sig = item.split(":")
        fn = getattr(lib, prefix + name)
        fn.restype = _CODES[sig[0]]
        fn.argtypes = [_CODES[c] for c in sig[1:]]
        setattr(lib, name, fn)
    return lib


user = bind("user32", """
    GetDC:pp ReleaseDC:ipp OpenInputDesktop:puiu CloseDesktop:ip
    CreateWindowExW:puwwuiiiipppp DefWindowProcW:lpuzl DestroyWindow:ip
    RegisterClassW:up LoadCursorW:ppp PeekMessageW:ippuuu TranslateMessage:ip
    DispatchMessageW:lp PostQuitMessage:vi MsgWaitForMultipleObjectsEx:uupuuu
    UpdateLayeredWindow:ippppppupu SetWindowDisplayAffinity:ipu ShowWindow:ipi
    SystemParametersInfoW:iuupu GetCursorPos:ip SetCapture:pp
    ReleaseCapture:i SetTimer:zpzup KillTimer:ipz CreatePopupMenu:p
    AppendMenuW:ipuzw TrackPopupMenu:ipuiiipp DestroyMenu:ip SetForegroundWindow:ip
    MonitorFromPoint:plu GetMonitorInfoW:ipp GetDpiForSystem:u
    TrackMouseEvent:ip keybd_event:viiuz SetProcessDpiAwarenessContext:ip
    GetRawInputDeviceList:uppu GetRawInputDeviceInfoW:upupp
    SetWindowPos:ippiiiiu
""")
gdi = bind("gdi32", """
    CreateCompatibleDC:pp DeleteDC:ip CreateDIBSection:pppuppu SelectObject:ppp
    DeleteObject:ip BitBlt:ipiiiipiiu GdiFlush:i
""")
gp = bind("gdiplus", """
    CreateBitmapFromScan0:iiiiipp
    DisposeImage:ip GetImageGraphicsContext:ipp DeleteGraphics:ip
    SetSmoothingMode:ipi SetInterpolationMode:ipi SetPixelOffsetMode:ipi
    SetCompositingMode:ipi GraphicsClear:ipu SetWorldTransform:ipp
    ResetWorldTransform:ip CreateMatrix:ip SetMatrixElements:ipffffff
    DeleteMatrix:ip DrawImageRectRect:ippffffffffippp
    DeleteBrush:ip CreateSolidFill:iup SetSolidFillColor:ipu
    CreatePen1:iufip SetPenColor:ipu
    SetPenWidth:ipf SetPenLineCap197819:ipiii SetPenLineJoin:ipi DeletePen:ip
    CreatePath:iip ResetPath:ip DeletePath:ip AddPathArc:ipffffff
    AddPathBeziers:ippi ClosePathFigure:ip
    DrawPath:ippp FillPath:ippp FillEllipse:ippffff
    LoadImageFromFile:iwp GetImageWidth:ipp GetImageHeight:ipp
""", "Gdip")
gp.GdiplusStartup.argtypes = [P, P, P]
gp.GdiplusShutdown.argtypes = [ctypes.c_size_t]
gp.GdiplusShutdown.restype = None
kernel = bind("kernel32", """
    GetSystemPowerStatus:ip CreateFileW:pwuupuup DeviceIoControl:ipupupupp
    CloseHandle:ip CreateMutexW:ppiw GetModuleHandleW:pp FreeLibrary:ip
""")
dwm = bind("dwmapi", "DwmFlush:i")
dxgi = bind("dxgi", "CreateDXGIFactory1:ipp")
dcomp = bind("dcomp", "DCompositionCreateDevice:ippp")
nt = bind("ntdll", "memcmp:ippz")
d3d = bind("d3d11", "D3D11CreateDevice:ipipupuuppp")
ole = bind("ole32", """
    CoInitializeEx:ipu CoUninitialize:v CoCreateInstance:ippupp
    CLSIDFromString:iwp CoTaskMemFree:vp
""")


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("size", U), ("w", I), ("h", I), ("planes", wt.WORD),
                ("bits", wt.WORD), ("rest", U * 6)]


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", U), ("proc", P), ("ce", I), ("we", I), ("inst", P),
                ("icon", P), ("cursor", P), ("brush", P), ("menu", P),
                ("name", wt.LPCWSTR)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("size", U), ("full", ctypes.c_long * 4),
                ("work", ctypes.c_long * 4), ("flags", U)]


class TRACKMOUSE(ctypes.Structure):
    _fields_ = [("size", U), ("flags", U), ("hwnd", P), ("time", U)]


class POWER(ctypes.Structure):
    _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte),
                ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                ("life", U), ("full", U)]


class RAWDEVICE(ctypes.Structure):
    _fields_ = [("handle", P), ("kind", U)]


class MAPPED(ctypes.Structure):
    _fields_ = [("data", P), ("pitch", U), ("depth", U)]


class STARTUP(ctypes.Structure):
    _fields_ = [("version", U), ("cb", P), ("a", I), ("b", I)]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, P, ctypes.c_uint, ctypes.c_size_t,
                             ctypes.c_ssize_t)
SRCCOPY = 0x00CC0020
WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x00, 0x11
PARGB, ARGB, RGB32 = 0xE200B, 0x26200A, 0x22009
view_of = ctypes.pythonapi.PyMemoryView_FromMemory
view_of.restype, view_of.argtypes = ctypes.py_object, [P, ctypes.c_ssize_t, I]


class GUID(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_ubyte * 16)]



def guid(text):
    out = GUID()
    ole.CLSIDFromString(text, byref(out))
    return out


def argb(c, alpha=1.0):
    r, g, b = c[0], c[1], c[2]
    a = (c[3] if len(c) > 3 else 255) * alpha
    return (int(clamp(a, 0, 255)) << 24 | int(clamp(r, 0, 255)) << 16 |
            int(clamp(g, 0, 255)) << 8 | int(clamp(b, 0, 255)))


def monitor_of(x, y):
    """The monitor nearest a point, and its bounds (left, top, right, bottom)."""
    packed = (int(y) & 0xFFFFFFFF) << 32 | (int(x) & 0xFFFFFFFF)
    if packed >= 1 << 63:
        packed -= 1 << 64
    info = MONITORINFO(ctypes.sizeof(MONITORINFO))
    monitor = user.MonitorFromPoint(packed, 2)
    user.GetMonitorInfoW(monitor, byref(info))
    return monitor, tuple(info.full)


def monitor_at(x, y):
    return monitor_of(x, y)[1]


def cursor():
    p = POINT()
    user.GetCursorPos(byref(p))
    return p.x, p.y


def reg_dword(root, path, name):
    try:
        import winreg
        with winreg.OpenKey(getattr(winreg, root), path) as k:
            return int(winreg.QueryValueEx(k, name)[0])
    except (OSError, ValueError, TypeError):
        return None


def light_theme():
    return reg_dword("HKEY_CURRENT_USER",
                     r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                     "AppsUseLightTheme") == 1


def animations_on():
    """Windows' own 'Animation effects' switch."""
    on = I(1)
    user.SystemParametersInfoW(0x1042, 0, byref(on), 0)
    return bool(on.value)


def touchpad_reversed():
    """Windows' 'Down motion scrolls up', the default: moving two fingers up
    then arrives as scrolling down, the opposite of a mouse wheel."""
    return not reg_dword("HKEY_CURRENT_USER",
                         r"Software\Microsoft\Windows\CurrentVersion\PrecisionTouchPad",
                         "ScrollDirection")


def has_mouse():
    """True when a mouse is attached besides the pointer a touchpad provides."""
    n, size = U(), ctypes.sizeof(RAWDEVICE)
    user.GetRawInputDeviceList(None, byref(n), size)
    found = (RAWDEVICE * (n.value + 4))()
    n.value += 4
    count = user.GetRawInputDeviceList(found, byref(n), size)
    if count == 0xFFFFFFFF:
        return True
    mice, pads = set(), set()
    for d in found[:count]:
        name, length = ctypes.create_unicode_buffer(512), U(512)
        user.GetRawInputDeviceInfoW(d.handle, 0x20000007, name, byref(length))
        hardware = (name.value.upper().split("#") + ["", ""])[1].split("&COL")[0]
        if d.kind == 0:
            mice.add(hardware)
        elif d.kind == 2:
            info, length = ctypes.create_string_buffer(32), U(32)
            U.from_buffer(info).value = 32
            user.GetRawInputDeviceInfoW(d.handle, 0x2000000B, info, byref(length))
            if info.raw[20:24] == b"\x0d\x00\x05\x00":      # digitizer page, touchpad
                pads.add(hardware)
    return bool(mice - pads)


def desktop_available():
    """False while the screen is locked or on the secure desktop -- the times a
    grab cannot succeed, so there is no point trying."""
    h = user.OpenInputDesktop(0, 0, 0x0001)
    if h:
        user.CloseDesktop(h)
    return bool(h)


def open_quick_settings():
    """Tap Win+A."""
    for key, up in ((0x5B, 0), (0x41, 0), (0x41, 2), (0x5B, 2)):
        user.keybd_event(key, 0, up, 0)


# --- Readings ---------------------------------------------------------------

def read_power():
    """Returns (percent, battery_saver_on, charging)."""
    st = POWER()
    if not kernel.GetSystemPowerStatus(byref(st)):
        return 100, False, False
    pct = 100 if st.percent == 255 else min(100, st.percent)
    no_battery = st.flag != 255 and st.flag & 128
    charging = not no_battery and (bool(st.flag != 255 and st.flag & 8)
                                   or (st.ac == 1 and pct < 100))
    return pct, st.saver == 1, charging


def read_airplane():
    return reg_dword("HKEY_LOCAL_MACHINE",
                     r"SYSTEM\CurrentControlSet\Control\RadioManagement"
                     r"\SystemRadioState", "") == 1


class Brightness:
    """The built-in panel answers instantly. Only without one is an external
    monitor asked, over its slow control channel, and then rarely."""

    def __init__(self):
        self.external_at = 0.0
        self.external = -1

    def read(self, now, idle):
        h = kernel.CreateFileW(r"\\.\LCD", 0x80000000, 3, None, 3, 0, None)
        if h and h != P(-1).value:
            try:
                buf, n = (ctypes.c_ubyte * 3)(), U()
                if kernel.DeviceIoControl(h, 0x230498, None, 0, buf, 3, byref(n), None):
                    return buf[1] if buf[0] == 1 else buf[2]
            finally:
                kernel.CloseHandle(h)
        if idle and now >= self.external_at:
            self.external_at = now + 10.0
            self.external = self._ddc()
        return self.external

    @staticmethod
    def _ddc():
        try:
            dx = bind("dxva2", """GetNumberOfPhysicalMonitorsFromHMONITOR:ipp
                GetPhysicalMonitorsFromHMONITOR:ipup GetMonitorBrightness:ipppp
                DestroyPhysicalMonitors:iup""")
        except (OSError, AttributeError):
            return -1
        mon, n = user.MonitorFromPoint(0, 1), U()
        if not dx.GetNumberOfPhysicalMonitorsFromHMONITOR(mon, byref(n)) or not n.value:
            return -1
        # Each entry is a handle followed by a 128-character description.
        arr = ctypes.create_string_buffer(n.value * (ctypes.sizeof(P) + 256))
        if not dx.GetPhysicalMonitorsFromHMONITOR(mon, n.value, arr):
            return -1
        try:
            lo, cur, hi = U(), U(), U()
            if dx.GetMonitorBrightness(P.from_buffer(arr).value, byref(lo),
                                       byref(cur), byref(hi)) and hi.value > lo.value:
                return round(100 * (cur.value - lo.value) / (hi.value - lo.value))
            return -1
        finally:
            dx.DestroyPhysicalMonitors(n.value, arr)


class Wifi:
    """Asks the WLAN service directly: no netsh process every few seconds, and
    no dependence on the language Windows is set to."""

    STATES = {1: "connected", 5: "connecting", 6: "connecting", 7: "connecting"}

    def __init__(self):
        self.handle = None
        self.bars = 1
        try:
            self.api = bind("wlanapi", """WlanOpenHandle:uuppp WlanCloseHandle:upp
                WlanEnumInterfaces:uppp WlanFreeMemory:vp WlanQueryInterface:uppipppp
                WlanGetAvailableNetworkList:uppupp""")
        except (OSError, AttributeError):
            self.api = None

    def close(self):
        if self.handle:
            self.api.WlanCloseHandle(self.handle, None)
            self.handle = None

    def read(self):
        """Returns (state, bars); state is connected, connecting, available
        (networks in range but not joined), none or off."""
        if not self.api:
            return "off", 1
        if not self.handle:
            h, ver = P(), U()
            if self.api.WlanOpenHandle(2, None, byref(ver), byref(h)):
                return "off", 1
            self.handle = h.value
        lst = P()
        if self.api.WlanEnumInterfaces(self.handle, None, byref(lst)):
            self.close()
            return "off", 1
        try:
            count = U.from_address(lst.value).value
            found = [(ctypes.create_string_buffer(ctypes.string_at(at, 16), 16),
                      I.from_address(at + 528).value)
                     for at in (lst.value + 8 + i * 532 for i in range(count))]
        finally:
            self.api.WlanFreeMemory(lst)
        best = "off"
        for g, code in found:
            state = self.STATES.get(code)
            if state == "connected":
                return state, self._bars(g)
            if state:
                best = state
            elif code and best == "off":
                best = "available" if self._networks(g) else "none"
        return best, 1

    def _query(self, g, opcode, size):
        n, p = U(), P()
        if self.api.WlanQueryInterface(self.handle, g, opcode, None, byref(n),
                                       byref(p), None):
            return None
        try:
            return ctypes.string_at(p, n.value) if n.value >= size else None
        finally:
            self.api.WlanFreeMemory(p)

    def _bars(self, g):
        raw = self._query(g, 0x10000102, 4)             # signal in dBm
        if raw:
            dbm = int.from_bytes(raw[:4], "little", signed=True)
            level = lambda d: int(clamp(math.ceil((d + 100) / 12.5), 1, 4))
            # A signal hovering on a boundary should not make the glyph flicker.
            if not level(dbm - 1.5) <= self.bars <= level(dbm + 1.5):
                self.bars = level(dbm)
        else:
            raw = self._query(g, 7, 584)                # signal in percent
            if raw:
                pct = int.from_bytes(raw[576:580], "little")
                self.bars = int(clamp(math.ceil(pct / 25), 1, 4))
        return self.bars

    def _networks(self, g):
        p = P()
        if self.api.WlanGetAvailableNetworkList(self.handle, g, 0, None, byref(p)):
            return 0
        try:
            return U.from_address(p.value).value
        finally:
            self.api.WlanFreeMemory(p)


HR = ctypes.c_long
_release = ctypes.WINFUNCTYPE(ctypes.c_ulong, P)
_default = ctypes.WINFUNCTYPE(HR, P, I, I, P)
_activate = ctypes.WINFUNCTYPE(HR, P, P, U, P, P)
_getter = ctypes.WINFUNCTYPE(HR, P, P)
_listing = ctypes.WINFUNCTYPE(HR, P, I, U, P)
_indexed = ctypes.WINFUNCTYPE(HR, P, I, P)
_query = ctypes.WINFUNCTYPE(HR, P, P, P)
_set_level = ctypes.WINFUNCTYPE(HR, P, F, P)
_set_mute = ctypes.WINFUNCTYPE(HR, P, I, P)


def method(obj, index, proto):
    table = ctypes.cast(obj, ctypes.POINTER(P))[0]
    return proto(ctypes.cast(table, ctypes.POINTER(P))[index])


def release(obj):
    if obj:
        method(obj, 2, _release)(obj)


def fetch(obj, index, proto, *args):
    """Call a method that hands back an interface; the caller releases it."""
    out = P()
    return None if method(obj, index, proto)(obj, *args, byref(out)) else out.value


class Endpoint:
    """Level and mute of the default speaker (0) or microphone (1)."""

    IID = guid("{5CDF2C82-841E-4546-9722-0CF74078229A}")

    def __init__(self, enum, flow):
        self.enum, self.flow = enum, flow
        self.vol = self.id = None
        self.level, self.mute = F(), I()

    def close(self):
        release(self.vol)
        self.vol = self.id = None

    def refresh(self):
        """Follow Windows when the default device changes, say to headphones."""
        dev = P()
        if not self.enum or method(self.enum, 4, _default)(
                self.enum, self.flow, 1, byref(dev)) or not dev.value:
            self.close()
            return
        try:
            name = P()
            if method(dev.value, 5, _getter)(dev.value, byref(name)):
                return
            ident = ctypes.wstring_at(name.value)
            ole.CoTaskMemFree(name)
            if ident == self.id and self.vol:
                return
            self.close()
            out = P()
            if not method(dev.value, 3, _activate)(
                    dev.value, byref(self.IID), 23, None, byref(out)) and out.value:
                self.vol, self.id = out.value, ident
                self._level = method(self.vol, 9, _getter)
                self._mute = method(self.vol, 15, _getter)
        finally:
            release(dev.value)

    def read(self):
        """Returns (percent, muted), or None when there is no such device."""
        if not self.vol:
            return None
        if (self._level(self.vol, byref(self.level))
                or self._mute(self.vol, byref(self.mute))):
            self.close()
            return None
        return round(self.level.value * 100), bool(self.mute.value)

    def write(self, percent, muted):
        if self.vol:
            method(self.vol, 7, _set_level)(self.vol, clamp(percent / 100), None)
            method(self.vol, 14, _set_mute)(self.vol, int(muted), None)


class Audio:
    SESSIONS = guid("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")

    def __init__(self):
        ole.CoInitializeEx(None, 2)
        self.enum = None
        self.out, self.mic = Endpoint(None, 0), Endpoint(None, 1)
        self.refresh()

    def refresh(self):
        if not self.enum:
            # Sound may not be up yet when the widget starts with Windows.
            p = P()
            ole.CoCreateInstance(byref(guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")), None,
                                 23, byref(guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")),
                                 byref(p))
            self.enum = self.out.enum = self.mic.enum = p.value
        self.out.refresh()
        self.mic.refresh()

    def listening(self):
        """True while any app is recording from any microphone. This only asks
        Windows whether one is; no sound is ever opened or read."""
        mics, n = self.enum and fetch(self.enum, 3, _listing, 1, 1), U()
        if not mics:
            return False
        try:
            method(mics, 3, _getter)(mics, byref(n))
            return any(self._in_use(mics, i) for i in range(n.value))
        finally:
            release(mics)

    def _in_use(self, mics, i):
        mic = manager = sessions = None
        n, state = I(), I()
        try:
            mic = fetch(mics, 4, _indexed, i)
            manager = mic and fetch(mic, 3, _activate, byref(self.SESSIONS), 23, None)
            sessions = manager and fetch(manager, 5, _getter)
            if not sessions:
                return False
            method(sessions, 3, _getter)(sessions, byref(n))
            for k in range(n.value):
                one = fetch(sessions, 4, _indexed, k)
                if one:
                    method(one, 3, _getter)(one, byref(state))
                    release(one)
                    if state.value == 1:
                        return True
            return False
        finally:
            for obj in (sessions, manager, mic):
                release(obj)

    def close(self):
        self.out.close()
        self.mic.close()
        release(self.enum)
        self.enum = self.out.enum = self.mic.enum = None
        ole.CoUninitialize()


# --- Drawing ----------------------------------------------------------------

class Surface:
    """A 32-bit bitmap GDI+ draws on and Python can reach into. With `dc` it is
    also a GDI target, which the window itself needs."""

    def __init__(self, w, h, fmt=PARGB, dc=False):
        self.w, self.h = w, h
        self.dc = self.hbm = self.old = None
        size = w * h * 4
        if dc:
            bits = P()
            self.dc = gdi.CreateCompatibleDC(None)
            info = BITMAPINFO(40, w, -h, 1, 32)
            self.hbm = gdi.CreateDIBSection(self.dc, byref(info), 0, byref(bits), None, 0)
            if not self.hbm:
                gdi.DeleteDC(self.dc)
                raise MemoryError("no bitmap")
            self.old = gdi.SelectObject(self.dc, self.hbm)
            self.bits, self.buf = bits.value, None
        else:
            self.buf = ctypes.create_string_buffer(size)
            self.bits = ctypes.addressof(self.buf)
        self.size = size
        self.bytes = view_of(self.bits, size, 0x200)
        img, g = P(), P()
        gp.CreateBitmapFromScan0(w, h, w * 4, fmt, self.bits, byref(img))
        gp.GetImageGraphicsContext(img, byref(g))
        self.img, self.g = img.value, g.value
        gp.SetSmoothingMode(self.g, 4)
        gp.SetPixelOffsetMode(self.g, 4)
        gp.SetInterpolationMode(self.g, 6)

    def paint(self, src, dst=None, area=None, over=False, smooth=6):
        """Draw another surface, scaled to `dst`, from its `area`."""
        gp.SetCompositingMode(self.g, 0 if over else 1)
        gp.SetInterpolationMode(self.g, smooth)
        gp.DrawImageRectRect(self.g, src.img, *(dst or (0, 0, self.w, self.h)),
                             *(area or (0, 0, src.w, src.h)), 2, None, None, None)
        gp.SetCompositingMode(self.g, 0)

    def close(self):
        self.bytes.release()
        gp.DeleteGraphics(self.g)
        gp.DisposeImage(self.img)
        if self.dc:
            gdi.SelectObject(self.dc, self.old)
            gdi.DeleteObject(self.hbm)
            gdi.DeleteDC(self.dc)
        self.buf = None


SHADERS = b"""
cbuffer Drop : register(b0) {
    float4 fwd, inv;        // disc -> screen pixels and back, both 2x2
    float2 mid, cen;        // centre in the window; centre on the desktop
    float R, dpr, side, span;           // window size; width of the crop
    float2 org, scl;        // desktop pixel -> texture
    float4 edge;            // the part of that texture worth reading
    float4 tail;            // trailing drop: x, y, radius, how far it melts in
    float4 tint;            // colour, amount
    float2 light; float energy, clear;  // towards the light; 1 glass, 0 solid
    float4 touch;           // x, y, glow, ripple's age
    float inked, lod, tone, bare;       // width of the ink; crop size or blur level
    float front, force, forming, focus; // the edge that sweeps down; ink's blur
    float4 whole;           // how solid all of it is
};
Texture2D desk : register(t0);
Texture2D crop : register(t1);
Texture2D soft : register(t2);
Texture2D ink : register(t3);
SamplerState lin : register(s0);

static const float BEZEL = 0.46, DEPTH = 0.42, BASE = 0.20, INDEX = 1.5;
static const float SPLIT = 0.11;        // how far red and violet part
static const int RAYS = 14;
static const float RICH = 1.45;         // colour, as glass deepens it

float4 full(uint i : SV_VertexID) : SV_Position {
    return float4(i == 1 ? 3 : -1, i == 2 ? -3 : 1, 0, 1);
}

// What lies behind the widget, cut out of the desktop.
float4 cut(float4 at : SV_Position) : SV_Target {
    float2 p = cen + (at.xy / lod - 0.5) * span;
    return float4(desk.SampleLevel(lin, clamp((p - org) * scl, edge.xy, edge.zw), 0).rgb, 1);
}

float4 blur(Texture2D t, float2 at, float2 dir, float level) {
    float3 sum = 0; float total = 0;
    for (int i = -10; i <= 10; i++) {
        float w = exp(-i * i / 40.0);
        sum += w * t.SampleLevel(lin, (at + dir * i) / 128, level).rgb;
        total += w;
    }
    return float4(sum / total, 1);
}
float4 blur_x(float4 at : SV_Position) : SV_Target { return blur(crop, at.xy, float2(1, 0), lod); }
float4 blur_y(float4 at : SV_Position) : SV_Target { return blur(crop, at.xy, float2(0, 1), 0); }

// How strongly each of the eye's three colours sees a wavelength, 0 red - 1 violet.
float3 seen(float x) {
    float3 q = (x - float3(0.17, 0.47, 0.80)) / 0.19;
    float3 w = exp(-q * q);
    w.r += 0.32 * exp(-pow(abs(x - 1.0) / 0.13, 2));
    return w;
}
float2 turn(float2 v, float a) {
    float s, c; sincos(a, s, c);
    return float2(v.x * c - v.y * s, v.x * s + v.y * c);
}
float bell(float x) { return exp(-x * x); }

// The ring and icon, blurred while they come into focus.
float4 drawn(float2 uv) {
    float4 sum = ink.SampleLevel(lin, uv, focus);
    [branch] if (focus > 0.05) {
        float r = (exp2(focus) - 1) * 0.55 / inked;
        for (int i = 1; i < 12; i++) {
            float2 q = turn(float2(1, 0), i * 2.4) * sqrt(i / 11.0) * r;
            sum += ink.SampleLevel(lin, uv + q, max(0, focus - 1.2));
        }
        sum /= 12;
    }
    return sum;
}

// How bright the backdrop is, as a single pixel.
float4 mean(float4 at : SV_Position) : SV_Target {
    return float4(soft.SampleLevel(lin, 0.5, 5).rgb, 1);
}

float4 drop(float4 at) {
    // Shape: a disc, and a smaller drop that trails it and melts into it.
    float2x2 to = float2x2(inv), back = float2x2(fwd);
    float2 p = mul(to, at.xy - mid);
    float len = max(length(p), 1e-4), d = len - 1;
    float2 n = p / len;
    if (tail.w > 0.001) {
        float2 q = p - tail.xy;
        float l = max(length(q), 1e-4), e = l - tail.z;
        float h = saturate(0.5 + 0.5 * (e - d) / tail.w);
        n = normalize(lerp(q / l, n, h) + 1e-5);
        d = lerp(e, d, h) - tail.w * h * (1 - h);
    }
    float2 slope = mul(n, to);
    float2 ns = normalize(slope);               // outwards, on screen
    float px = d / length(slope);               // pixels from the edge
    float cover = saturate(0.5 - px);
    float fade = saturate(min(min(at.x, at.y), min(side - at.x, side - at.y)) / (5 * dpr));
    if (bare > 0.5) {
        float4 c = drawn(0.5 + p * R / inked);
        return max(c, float4(0, 0, 0, cover > 0.5 ? 1.01 / 255 : 0));
    }

    // The sweeping edge: above it the glass has formed, below it not yet.
    float ahead = p.y + 0.24 * p.x * p.x - front;
    float formed = lerp(1, smoothstep(0.10, -0.12, ahead), forming);

    // A soft shadow, falling slightly downwards, and a hairline to lift the edge.
    float2 below = mul(to, at.xy - mid - float2(0, 2.5 * dpr));
    float far1 = max(0, (length(below) - 1) / length(slope));
    far1 = min(far1, max(0, px) + 2.5 * dpr);
    float reach = (side * 0.5 - R) * 0.42;
    float shade = 0.20 * exp(-pow(far1 / reach, 1.4)) + 0.13 * bell(px / (0.8 * dpr));
    shade *= fade * (1 - cover) * formed;
    if (cover <= 0) return float4(0, 0, 0, shade);

    // A touch sends one ripple through the glass; the sweep bends what it passes.
    float2 wave = 0; float crest = 0;
    if (touch.w >= 0) {
        float2 r = p - touch.xy;
        float l = max(length(r), 1e-3), run = l - touch.w * 2.9;
        crest = bell(run * 4.2) * exp(-touch.w * 3.0) * smoothstep(0, 0.12, touch.w);
        wave = r / l * crest * sin(run * 9) * 0.16;
    }
    float roll = force * bell((ahead + 0.09) / 0.17);
    float2 drag = float2(p.x * 0.35, -1) * roll * 0.30;

    // Lens: light bends through a domed edge by Snell's law.
    float t = clamp(-d / BEZEL, 0.004, 1);
    float up = 1 - pow(1 - t, 4);
    float height = pow(up, 0.25), steep = pow(1 - t, 3) / pow(up, 0.75);
    float into = atan(steep * DEPTH / BEZEL);
    float bend = (DEPTH * height + BASE) * tan(into - asin(sin(into) / INDEX));
    float2 ray = mul(back, drag - n * bend), sway = mul(back, wave);
    float2 here = at.xy - mid + sway;

    // Each wavelength takes its own path, both through the glass and off its rim.
    float3 all3 = 0, bent = 0, glint = 0, pool = 0, lit = 0;
    float level = max(0, log2(lod / span)) + 1.45 * (1 - t);
    float inset = -px / dpr;
    // Past the rim's reach the middle is pure blur, unless a sweep is crossing it.
    bool plain = t > 0.85 && roll < 1e-4 && force * bell((ahead + 0.02) / 0.155) < 1e-4;
    [branch] if (!plain) for (int i = 0; i < RAYS; i++) {
        float x = (i + 0.5) / RAYS, off = x - 0.5;
        float3 w = seen(x);
        all3 += w;
        float2 uv = (here + ray * (1 + 2 * SPLIT * off)) / span + 0.5;
        bent += w * crop.SampleLevel(lin, uv, level).rgb;

        float a = dot(ns, turn(light, off * (0.50 + 0.40 * energy)));
        float lobe = pow(saturate(a), 3) + 0.62 * pow(saturate(-a), 4);
        glint += w * lobe * bell((inset - 1.15 - off * 1.1) / 0.85);

        // Light that went in on one side gathers inside the other.
        float f = dot(ns, turn(light, off * 1.15));
        float far2 = pow(saturate(-f), 6) + 0.38 * pow(saturate(f), 9);
        pool += w * far2 * bell((t - 0.25 - off * 0.34) / 0.085);
        lit += w * bell((ahead + 0.02 - off * 0.20) / 0.055);
    }
    all3 = max(all3, 1e-4);
    bent /= all3; glint /= all3; pool /= all3; lit *= force / all3;
    glint = lerp(glint, dot(glint, 0.4), 0.30);
    pool = lerp(pool, dot(pool, 0.4), 0.40) * (0.56 + 0.40 * energy);

    float3 haze = soft.SampleLevel(lin, (here + mul(back, drag)) / span + 0.5, 0).rgb;
    float3 col = lerp(bent, haze, smoothstep(0.10, 0.52, t) * (1 - 0.45 * saturate(roll)));
    float grey = dot(col, float3(0.2126, 0.7152, 0.0722));
    col = max(0, lerp(grey.xxx, col, RICH));

    // Seen edge-on, glass turns into a mirror of what is around it.
    float mirror = pow(1 - t, 3.2) * 0.42;
    float3 around = soft.SampleLevel(lin, (here + mul(back, n * 0.30)) / span + 0.5, 0).rgb;
    col = lerp(col, around * 1.12 + 0.03, mirror * clear);
    col = lerp(col, tint.rgb, lerp(0.90, tint.a * lerp(0.55, 1, smoothstep(0, 0.55, t)), clear));

    // The dome's own shading, then the light gathered inside it.
    col *= 1 - 0.20 * bell((inset - 3.4) / 2.6) * (1 - 0.6 * tone);
    col += (0.035 + 0.05 * saturate(-ns.y)) * pow(1 - t, 1.6);
    float power = max(pool.r, max(pool.g, pool.b));
    float much = saturate(power * 1.1);
    float3 dark = 1 - (1 - saturate(col)) * (1 - saturate(pool));
    col = lerp(dark, lerp(col, lerp(pool / max(power, 1e-4), 1, 0.25), much * 0.42), tone);

    // Touched, it lights up from under the finger outwards.
    float2 g = p - touch.xy;
    col += touch.z * 0.26 * exp(-dot(g, g) * lerp(6, 1.5, saturate(touch.z)));

    // The ring and its icon float in the glass, so they sway and split with it.
    float2 seat = p - wave * 0.28 - drag * 0.13 - tail.xy * 0.10;
    float2 part = drag * 0.10;
    float4 cg = drawn(0.5 + seat * R / inked);
    float3 paint = cg.rgb, over = cg.aaa;
    if (roll > 0.01) {
        float4 cr = drawn(0.5 + (seat + part) * R / inked);
        float4 cb = drawn(0.5 + (seat - part) * R / inked);
        paint = float3(cr.r, cg.g, cb.b); over = float3(cr.a, cg.a, cb.a);
    }
    col = saturate(col) * (1 - over) + paint;

    // Light on the surface, over everything.
    col = 1 - (1 - saturate(col)) * (1 - saturate(glint * (1.75 + 0.5 * energy)));
    power = max(lit.r, max(lit.g, lit.b));
    col = lerp(col, lerp(lit / max(power, 1e-4), 1, 0.55), saturate(power) * 0.50);
    col += 0.10 * bell((inset - 0.9) / 0.8) * clear;
    col += crest * (0.16 + 0.10 * dot(normalize(g + 1e-4), light));

    float grain = frac(52.9829189 * frac(dot(floor(at.xy), float2(0.06711056, 0.00583715))));
    col = saturate(col + (grain - 0.5) / 255);
    cover *= formed;
    return float4(col * cover, cover + shade);
}
float4 glass(float4 at : SV_Position) : SV_Target { return drop(at) * whole.x; }
"""

def com(obj, index, sig):
    """Method number `index` of a COM object, ready to call; `sig` as in bind()."""
    table = ctypes.cast(obj, ctypes.POINTER(P))[0]
    proto = ctypes.WINFUNCTYPE(*[_CODES[c] for c in sig[0] + "p" + sig[1:]])
    return partial(proto(ctypes.cast(table, ctypes.POINTER(P))[index]), obj)


def made(obj, index, sig, *args):
    """Call a method whose last argument hands back a new object."""
    out = P()
    hr = com(obj, index, "u" + sig + "p")(*args, byref(out))
    if hr or not out.value:
        raise GpuError("%08x" % hr)
    return out.value


class GpuError(Exception):
    """The graphics chip said no, or went away: a driver update, or a dock."""


def wide(n):
    return n + 63 & ~63


def across(to, to_row, at, at_row, rows):
    """Copy a picture between two places whose rows may differ in length."""
    if to_row == at_row:
        ctypes.memmove(to, at, to_row * rows)
    else:
        for y in range(rows):
            ctypes.memmove(to + y * to_row, at + y * at_row, min(to_row, at_row))


class Texture:
    """A picture on the graphics chip, with whatever views of it were asked for."""

    def __init__(self, dev, w, h, fmt=87, read=True, draw=False, mips=1, cpu=0):
        self.w, self.h = w, h
        self.view = self.target = None
        use = 0 if cpu else (8 if read else 0) | (32 if draw else 0)
        desc = (U * 11)(w, h, mips, 1, fmt, 1, 0, 3 if cpu else 0, use,
                        cpu, 1 if mips != 1 else 0)
        self.tex = made(dev, 5, "pp", desc, None)
        if read and not cpu:
            self.view = made(dev, 7, "pp", self.tex, None)
        if draw:
            self.target = made(dev, 9, "pp", self.tex, None)
            self.port = (F * 6)(0, 0, w, h, 0, 1)

    def close(self):
        for obj in (self.target, self.view, self.tex):
            release(obj)
        self.target = self.view = self.tex = None


class Glass:
    """The liquid glass, worked out per pixel on the graphics chip.

    Windows hands over each new picture of the desktop as it is shown, already on
    the chip. The part behind the widget is cut out, blurred for the interior, and
    bent through a domed rim. Fourteen wavelengths take the trip separately, which
    is where the spectrum comes from: they part in the lens and again in the light
    that glances off the edge.

    The finished disc stays on the chip and goes straight to the screen from there.
    It is only read back while nothing but the backdrop changes, to tell whether the
    picture came out any different. Should any of this be unavailable, `draw` says
    so and the widget falls back to a plain disc until it is.
    """

    def __init__(self):
        self.dev = self.ctx = self.dup = None
        self.kept, self.sized = [], []          # objects to release, textures to close
        self.desk = self.photo = None
        self.card = self.output = self.monitor = None
        self.area = self.need = (0, 0, 1, 1)    # part of the desktop held; and wanted
        self.scale = 1
        self.crc = None
        self.lum = 0.3
        self.ready = self.fresh = False         # a backdrop to show; a new one to blur
        self.retry = self.wait = 0.0            # when to ask for the desktop again
        self.values = (F * 52)()
        self.hwnd = self.chain = self.back = None
        self.last = None                        # the picture shown before
        self.sent = self.asked = False
        self.streak = 0                         # new pictures in a row
        self.info = ctypes.create_string_buffer(48)
        self.rects = (ctypes.c_long * 6 * 64)()

    # -- the chip ------------------------------------------------------------

    @staticmethod
    def find(monitor):
        """The graphics card that drives a monitor, its id, and the monitor's output."""
        factory, best = P(), (None, None, None)
        if dxgi.CreateDXGIFactory1(byref(guid("{770aae78-f26f-4dba-a829-253c83d1b387}")),
                                   byref(factory)):
            return best
        desc, i = ctypes.create_string_buffer(304), 0
        while not best[0]:
            card = fetch(factory.value, 12, _indexed, i)
            if not card:
                break
            i, j = i + 1, 0
            while True:
                out = fetch(card, 7, _indexed, j)
                if not out:
                    break
                j += 1
                com(out, 7, "up")(desc)
                if P.from_buffer(desc, 88).value == monitor:
                    com(card, 8, "up")(desc)
                    best = card, desc.raw[296:304], fetch(
                        out, 0, _query, byref(guid(
                            "{00cddea8-939b-4b83-a340-a685226666cc}")))
                release(out)
                if best[0]:
                    break
            if not best[0]:
                release(card)
        release(factory.value)
        return best

    def start(self, card):
        """A device and everything that does not depend on the widget's size."""
        dev, ctx = P(), P()
        # The card that drives this monitor; else any; else Windows' software one.
        for kind, on in ((0, card), (1, None), (5, None)):
            if (kind or on) and not d3d.D3D11CreateDevice(on, kind, None, 0x28, None, 0, 7,
                                                          byref(dev), None, byref(ctx)):
                break
        else:
            raise GpuError("no device")
        self.dev, self.ctx = dev.value, ctx.value
        lib = bind("d3dcompiler_47", "D3DCompile:ipzpppppuupp")
        try:
            vs = self.shader(lib, b"full", b"vs_5_0", 12)
            self.cut, self.blur_x, self.blur_y, self.mean, self.lens = (
                self.shader(lib, name, b"ps_5_0", 15)
                for name in (b"cut", b"blur_x", b"blur_y", b"mean", b"glass"))
        finally:
            kernel.FreeLibrary(lib._handle)
        sampler = (ctypes.c_uint32 * 13)(0x15, 3, 3, 3, 0, 1, 1)
        F.from_buffer(sampler, 48).value = 1e9
        self.kept.append(made(self.dev, 23, "p", sampler))
        self.block = made(self.dev, 3, "pp",
                          (U * 6)(ctypes.sizeof(self.values), 0, 4, 0, 0, 0), None)
        self.kept.append(self.block)
        self.tiny = [Texture(self.dev, 128, 128, 10, draw=True, mips=k) for k in (1, 6)]
        self.speck = Texture(self.dev, 1, 1, read=False, draw=True)
        self.sip = Texture(self.dev, 1, 1, cpu=0x20000)
        self.fixed = self.tiny + [self.speck, self.sip]
        self.sized += self.fixed

        c = self.ctx
        self.set_target, self.set_port = com(c, 33, "vupp"), com(c, 44, "vup")
        self.set_shader, self.set_views = com(c, 9, "vppu"), com(c, 8, "vuup")
        self.go, self.mips = com(c, 13, "vuu"), com(c, 54, "vp")
        self.copy, self.copy_part = com(c, 47, "vpp"), com(c, 46, "vpuuuupup")
        self.upload = com(c, 48, "vpuppuu")
        self.map, self.unmap = com(c, 14, "upuiup"), com(c, 15, "vpu")
        self.flush = com(c, 111, "v")
        com(c, 11, "vppu")(vs, None, 0)
        com(c, 24, "vu")(4)
        com(c, 10, "vuup")(0, 1, (P * 1)(self.kept[-2]))
        com(c, 16, "vuup")(0, 1, (P * 1)(self.block))
        self.join()

    def join(self):
        """Hang a chain of pictures on the window, which Windows shows from the chip."""
        card = adapter = factory = None
        try:
            card = made(self.dev, 0, "p", byref(guid("{54ec77fa-1377-44e6-8c32-88fd5f44c84c}")))
            adapter = made(card, 7, "")
            factory = made(adapter, 6, "p", byref(guid("{50c83a1c-e072-4c48-87b0-3630fa36a6d0}")))
            # BGRA, one sample, to draw on, two pictures, swapped, see-through.
            desc = (U * 12)(8, 8, 87, 0, 1, 0, 0x20, 2, 0, 4, 1, 0)
            self.chain = made(factory, 24, "ppp", self.dev, desc, None)
            self.kept.append(self.chain)
            comp = P()
            if dcomp.DCompositionCreateDevice(
                    card, byref(guid("{C37EA93A-E7AA-450D-B16F-9746CB0407F3}")), byref(comp)):
                raise GpuError("no composition")
            self.kept.append(comp.value)
            room = made(comp.value, 6, "pi", self.hwnd, 1)
            self.kept.append(room)
            visual = made(comp.value, 7, "")
            self.kept.append(visual)
            if (com(visual, 15, "up")(self.chain) or com(room, 3, "up")(visual)
                    or com(comp.value, 3, "u")()):
                raise GpuError("no visual")
        finally:
            for obj in (factory, adapter, card):
                release(obj)
        self.swap = com(self.chain, 8, "uuu")

    def shader(self, lib, name, target, slot):
        code, err = P(), P()
        hr = lib.D3DCompile(SHADERS, len(SHADERS), None, None, None, name, target,
                            0x8000, 0, byref(code), byref(err))
        try:
            if hr:
                raise GpuError(ctypes.string_at(com(err.value, 3, "p")()).decode())
            out = made(self.dev, slot, "pzp", com(code.value, 3, "p")(),
                       com(code.value, 4, "z")(), None)
            self.kept.append(out)
            return out
        finally:
            release(code.value)
            release(err.value)

    def fit(self, size, radius, inner):
        """Bitmaps for a given window size; the only place they are replaced."""
        self.size, self.radius = size, radius
        release(self.back)
        self.back = None
        for t in self.sized:
            if t not in self.fixed:
                t.close()
        self.sized = list(self.fixed)
        self.tidy()
        hr = com(self.chain, 13, "uuuuuu")(0, size, size, 0, 0)
        if hr:
            raise GpuError("%08x" % hr)
        self.back = made(self.chain, 9, "up", 0,
                         byref(guid("{6f15aaf2-d208-4e89-9ab4-489535d34f9c}")))
        self.last = ctypes.create_string_buffer(wide(size) * 4 * size)
        self.sent, self.streak = False, 0
        self.span = 3.0 * radius
        n = 256 if self.span <= 320 else 512
        self.crop = Texture(self.dev, n, n, draw=True, mips=0)
        self.sized.append(self.crop)
        # Rows a multiple of 64 pixels long can cross to and from the chip in one go.
        self.canvas = Texture(self.dev, wide(size), size, read=False, draw=True)
        self.staging = Texture(self.dev, wide(size), size, cpu=0x20000)
        self.ink = Texture(self.dev, inner, inner, draw=True, mips=0)
        # The ink goes over in one tray that is used again and again. Handing it to
        # the driver to deliver makes it keep a pile of copies of every size.
        self.tray = Texture(self.dev, wide(inner), inner, cpu=0x10000)
        self.sized += [self.canvas, self.staging, self.ink, self.tray]
        self.fresh, self.inked = True, False

    def open(self, monitor, size, radius, inner):
        """Make sure there is a device on the card that drives this monitor."""
        if self.dev and monitor == self.monitor:
            if size != self.size:
                self.fit(size, radius, inner)
            return
        card, ident, output = self.find(monitor)
        try:
            if not self.dev or ident != self.card:
                self.close()
                self.start(card)
                self.fit(size, radius, inner)
            elif size != self.size:
                self.fit(size, radius, inner)
            self.drop_desk()
            release(self.output)
            self.output, output = output, None
            self.card, self.monitor = ident, monitor
            self.retry = 0.0
        finally:
            release(card)
            release(output)

    def close(self):
        self.drop_desk()
        release(self.back)
        self.back = self.chain = self.last = None
        self.asked = False
        for t in self.sized:
            t.close()
        for obj in reversed(self.kept):
            release(obj)
        if self.ctx:
            com(self.ctx, 110, "v")()
            com(self.ctx, 111, "v")()
        release(self.output)
        release(self.ctx)
        release(self.dev)
        self.kept, self.sized = [], []
        self.dev = self.ctx = self.output = self.monitor = self.card = None

    # -- what is behind ------------------------------------------------------

    def forget(self):
        """The monitors changed: look up which one is whose afresh."""
        self.drop_desk()
        release(self.output)
        self.output = self.monitor = None

    def drop_desk(self):
        release(self.dup)
        self.dup = None
        if self.desk:
            self.desk.close()
        if self.photo:
            self.photo.close()
        self.desk = self.photo = self.crc = None
        self.ready = False
        self.tidy()

    def tidy(self):
        """Closed textures linger until the chip is told that nobody uses them."""
        if self.ctx:
            self.set_views(0, 4, (P * 4)())
            self.set_target(0, None, None)
            self.flush()

    def watch(self, bounds, now):
        """Ask Windows for the desktop picture by picture. None when it will not,
        as while the PC is locked; it is asked again after a while."""
        if now < self.retry:
            return None
        dup = P()
        if not self.output or com(self.output, 22, "upp")(self.dev, byref(dup)):
            self.wait = min(5.0, self.wait * 2 or 0.25)
            self.retry = now + self.wait
            return None
        desc = (U * 9)()
        com(dup.value, 7, "vp")(desc)
        if desc[7] > 1:                         # a turned screen arrives unturned
            release(dup.value)
            self.retry = now + 5.0
            return None
        self.dup = dup.value
        self.home, self.wait = bounds[:2], 0.0
        self.acquire = com(self.dup, 8, "uupp")
        self.dirt, self.moves = com(self.dup, 9, "uupp"), com(self.dup, 10, "uupp")
        self.done = com(self.dup, 14, "u")
        self.first = True                       # take everything in `need` once
        return True

    def keep(self, need):
        """Hold on to this part of the desktop from now on."""
        self.need = need
        if not self.dup or self.first or need == self.area:
            return
        a, b, c, d = need
        left, top, right, bottom = self.area
        if a < left or b < top or c > right or d > bottom:
            # More than we have. A new capture starts with a full picture; until it
            # comes the old part stays in use.
            release(self.dup)
            self.dup = None
            return
        part = Texture(self.dev, c - a, d - b)
        self.copy_part(part.tex, 0, 0, 0, 0, self.desk.tex, 0,
                       (U * 6)(a - left, b - top, 0, c - left, d - top, 1))
        self.desk.close()
        self.desk, self.area = part, need
        self.tidy()

    def look(self, bounds, need, box, now):
        """Take in the desktop's latest picture if there is one, or the `need` part
        of it. Returns whether it changed anything inside `box`, or None if the
        desktop is out of reach."""
        self.keep(need)
        if not self.dup and not self.watch(bounds, now):
            return None
        got = P()
        # The very first picture can take a moment; later ones are not waited for.
        hr = self.acquire(60 if self.first else 0, self.info, byref(got))
        if hr == 0x887A0027:                    # nothing new
            return False
        if hr:
            self.drop_desk()
            return None
        tex = None
        try:
            if not ctypes.c_int64.from_buffer(self.info).value and not self.first:
                return False                    # only the pointer moved
            tex = fetch(got.value, 0, _query,
                        byref(guid("{6f15aaf2-d208-4e89-9ab4-489535d34f9c}")))
            if not tex:
                return False
            return self.take(tex, box)
        finally:
            release(tex)
            release(got.value)
            self.done()

    def take(self, tex, box):
        """Copy over only what changed, and say whether any of it is in `box`."""
        need, parts, size = U(), [], ctypes.sizeof(self.rects)
        for ask, step, skip in ((self.moves, 6, 2), (self.dirt, 4, 0)):
            if self.first or ask(size, self.rects, byref(need)):
                parts = None                    # too many to list: take it all
                break
            flat = ctypes.cast(self.rects, ctypes.POINTER(ctypes.c_long))
            parts += [flat[i + skip:i + skip + 4] for i in range(0, need.value // 4, step)]
        x, y = self.home
        if self.first:
            if self.desk:
                self.desk.close()
            if self.photo:
                self.photo.close()
            a, b, c, d = self.area = self.need
            self.desk, self.photo, self.scale = Texture(self.dev, c - a, d - b), None, 1
            self.first, self.ready = False, True
            self.tidy()
        left, top, right, bottom = self.area
        if parts is None or len(parts) > 24:
            parts = [(left - x, top - y, right - x, bottom - y)]
        hit = False
        for a, b, c, d in parts:
            a, b = max(a + x, left), max(b + y, top)
            c, d = min(c + x, right), min(d + y, bottom)
            if a < c and b < d:
                self.copy_part(self.desk.tex, 0, a - left, b - top, 0, tex, 0,
                               (U * 6)(a - x, b - y, 0, c - x, d - y, 1))
                hit |= a < box[2] and c > box[0] and b < box[3] and d > box[1]
        self.fresh |= hit
        return hit

    def snap(self, bounds, box):
        """The slower way to see the desktop, for when Windows will not share it."""
        left, top = max(box[0], bounds[0]), max(box[1], bounds[1])
        w, h = min(box[2], bounds[2]) - left, min(box[3], bounds[3]) - top
        side = box[2] - box[0]
        if w <= 0 or h <= 0:
            return None
        if not self.photo or self.photo.w != side:
            self.drop_desk()
            self.photo = Surface(side, side, RGB32, dc=True)
            self.desk = Texture(self.dev, side, side)
        screen = user.GetDC(None)
        if not screen:
            return None
        ok = gdi.BitBlt(self.photo.dc, 0, 0, w, h, screen, left, top, SRCCOPY)
        user.ReleaseDC(None, screen)
        gdi.GdiFlush()
        if not ok:
            return None
        self.area, self.scale = (left, top, left + w, top + h), 1
        crc = zlib.crc32(self.photo.bytes)
        if crc == self.crc and self.ready:
            return False
        self.crc, self.ready, self.fresh = crc, True, True
        self.upload(self.desk.tex, 0, None, self.photo.bits, side * 4, 0)
        return True

    def hang(self, pic, bounds):
        """Use a still picture of the whole monitor, such as the wallpaper."""
        self.drop_desk()
        self.desk = Texture(self.dev, pic.w, pic.h)
        self.upload(self.desk.tex, 0, None, pic.bits, pic.w * 4, 0)
        self.area, self.scale = bounds, pic.w / max(1, bounds[2] - bounds[0])
        self.ready = self.fresh = True

    # -- drawing -------------------------------------------------------------

    def run(self, shader, target, *views):
        self.set_target(1, (P * 1)(target.target), None)
        self.set_port(1, target.port)
        self.set_views(0, 4, (P * 4)(*views))
        self.set_shader(shader, None, 0)
        self.go(3, 0)

    def draw(self, ink, centre, moved, shape, dpr, rest, check):
        """Render the glass. `ink` holds the ring and icon if they changed. `shape`
        and `rest` are the first and last rows of the shader's constants; `centre`
        is where the disc is on the desktop. With `check`, returns whether the
        picture is worth showing: False when it is the one already on screen."""
        v, desk, n, size = self.values, self.desk, self.crop.w, self.size
        area, k = self.area, self.scale
        v[0:8] = shape
        v[8:16] = (size / 2, size / 2, *centre, self.radius, dpr, size, self.span)
        if desk:
            v[16:24] = (*area[:2], k / desk.w, k / desk.h, 0.5 / desk.w, 0.5 / desk.h,
                        ((area[2] - area[0]) * k - 0.5) / desk.w,
                        ((area[3] - area[1]) * k - 0.5) / desk.h)
        v[24:52] = rest
        v[41] = n
        if self.ready and (self.fresh or moved):
            a, b = self.tiny
            self.upload(self.block, 0, None, v, 0, 0)
            self.run(self.cut, self.crop, desk.view, None, None, None)
            self.mips(self.crop.view)
            v[41] = math.log2(n / 128)
            self.upload(self.block, 0, None, v, 0, 0)
            self.run(self.blur_x, a, None, self.crop.view, None, None)
            self.run(self.blur_y, b, None, a.view, None, None)
            self.mips(b.view)
            self.fresh = False
            v[41] = n
            if not self.asked:
                self.run(self.mean, self.speck, None, None, b.view, None)
                self.copy(self.sip.tex, self.speck.tex)
                self.asked = True
        got = MAPPED()
        if ink or not self.inked:
            if self.map(self.tray.tex, 0, 2, 0, byref(got)):
                raise GpuError("no tray")
            across(got.data, got.pitch, ink.bits, ink.w * 4, ink.h)
            self.unmap(self.tray.tex, 0)
            self.copy_part(self.ink.tex, 0, 0, 0, 0, self.tray.tex, 0,
                           (U * 6)(0, 0, 0, ink.h, ink.h, 1))
            self.inked, self.misty = True, False
        if v[47] and not self.misty:            # only a blurred look needs these
            self.mips(self.ink.view)
            self.misty = True
        if check and self.sent and self.same(wait=False):
            self.streak = 0                     # the last one shown was nothing new
        # One change is checked before it is shown. A run of them, as with a video
        # behind, is shown at once and checked a frame later, so nothing waits.
        calm = self.streak < 3
        self.upload(self.block, 0, None, v, 0, 0)
        self.run(self.lens, self.canvas, None, self.crop.view, self.tiny[1].view, self.ink.view)
        self.sent = check and not calm
        if not check:
            self.streak = 0
            return True
        self.copy(self.staging.tex, self.canvas.tex)
        if calm:
            if self.same(wait=True):
                self.streak = 0
                return False
            self.streak += 1
        return True

    def same(self, wait):
        """Whether the picture just read back equals the one before it."""
        got = MAPPED()
        hr = self.map(self.staging.tex, 0, 1, 0 if wait else 0x100000, byref(got))
        if hr == 0x887A000A:                    # still on its way
            return False
        if hr:
            raise GpuError("%08x" % hr)
        row, rows = self.canvas.w * 4, self.size
        equal = got.pitch == row and not nt.memcmp(got.data, self.last, row * rows)
        if not equal:
            across(ctypes.addressof(self.last), row, got.data, got.pitch, rows)
        self.unmap(self.staging.tex, 0)
        return equal

    def show(self):
        """Put the picture on the screen."""
        n = self.size
        self.copy_part(self.back, 0, 0, 0, 0, self.canvas.tex, 0, (U * 6)(0, 0, 0, n, n, 1))
        hr = self.swap(0, 0)
        if hr >> 31:
            raise GpuError("%08x" % hr)

    def sense(self):
        """Pick up the backdrop's brightness once it has arrived."""
        if self.asked:
            got = MAPPED()
            hr = self.map(self.sip.tex, 0, 1, 0x100000, byref(got))
            if hr != 0x887A000A:
                self.asked = False
                if not hr:
                    b, g, r = ctypes.string_at(got.data, 3)
                    self.unmap(self.sip.tex, 0)
                    if self.ready:
                        self.lum = (0.0722 * b + 0.7152 * g + 0.2126 * r) / 255


class Wallpaper:
    """A quarter-size copy of the desktop picture, for the wallpaper backdrop."""

    def __init__(self):
        self.key = self.pic = None

    @staticmethod
    def find():
        themed = os.path.join(os.environ.get("APPDATA", ""),
                              r"Microsoft\Windows\Themes\TranscodedWallpaper")
        buf = ctypes.create_unicode_buffer(1024)
        user.SystemParametersInfoW(0x0073, 1024, buf, 0)
        for path in (themed, buf.value):
            try:
                return path, os.stat(path).st_mtime_ns
            except OSError:
                pass
        return None

    def load(self, w, h):
        """True when the picture changed since last time."""
        key = (self.find(), w, h)
        if key == self.key:
            return False
        self.close()
        self.key = key
        if not key[0]:
            return True
        img, iw, ih = P(), U(), U()
        if gp.LoadImageFromFile(key[0][0], byref(img)):
            return True
        try:
            gp.GetImageWidth(img, byref(iw))
            gp.GetImageHeight(img, byref(ih))
            if iw.value and ih.value:
                # Cover the screen the way Windows' "Fill" does.
                pic = Surface(max(1, w // 4), max(1, h // 4))
                k = min(iw.value / w, ih.value / h)
                sw, sh = w * k, h * k
                gp.DrawImageRectRect(pic.g, img, 0, 0, pic.w, pic.h,
                                     (iw.value - sw) / 2, (ih.value - sh) / 2,
                                     sw, sh, 2, None, None, None)
                self.pic = pic
        finally:
            gp.DisposeImage(img)
        return True

    def close(self):
        if self.pic:
            self.pic.close()
        self.pic = self.key = None


class Spring:
    """A damped spring. `response` is roughly how long it takes to arrive and
    `damping` below 1 lets it overshoot. Unlike a timed curve it can be sent
    somewhere new mid-flight without a jolt."""

    __slots__ = ("x", "v", "to", "w", "z", "eps")
    instant = False

    def __init__(self, x, response, damping, eps=0.0006):
        self.x, self.v, self.to, self.eps = float(x), 0.0, float(x), eps
        self.tune(response, damping)

    def tune(self, response, damping):
        self.w, self.z = 2 * math.pi / response, damping

    def jump(self, x):
        self.x, self.v, self.to = float(x), 0.0, float(x)

    def step(self, dt):
        if self.x == self.to and self.v == 0.0:
            return False
        if Spring.instant:
            self.jump(self.to)
            return True
        n = max(1, math.ceil(dt * 240))
        h = dt / n
        for _ in range(n):
            self.v += (self.w * self.w * (self.to - self.x)
                       - 2 * self.z * self.w * self.v) * h
            self.x += self.v * h
        if abs(self.to - self.x) < self.eps and abs(self.v) < self.eps * 12:
            self.x, self.v = self.to, 0.0
        return True


# Each colour as (on dark glass, on light glass).
GREEN = ((62, 214, 98), (30, 158, 66))
AMBER = ((255, 179, 46), (214, 128, 0))
RED = ((255, 82, 74), (219, 44, 38))
AIR = ((104, 184, 255), (0, 112, 220))
INK = ((248, 248, 250), (24, 24, 28))
TINT = ((20, 20, 25), (248, 248, 251))
TRACK = 52

MODES = (("Glass (live)", "glass"), ("Blurred wallpaper", "blur"),
         ("Solid", "solid"), ("None", "none"))
SIZES = (("Small", 0.50), ("Medium", 0.62), ("Large", 0.80))


class Ring:
    def __init__(self):
        cfg = self.load_cfg()
        self.scale_f = clamp(cfg.get("scale", 0.62), SCALE_MIN, SCALE_MAX)
        self.mode = cfg.get("blur", "glass")
        self.hwnd = None
        # `unit` converts saved positions and never changes; `dpr` follows the
        # monitor the widget is on.
        self.unit = self.dpr = user.GetDpiForSystem() / 96.0
        self.theme_light = light_theme()
        Spring.instant = not animations_on()

        # Readings
        self.audio, self.wifi, self.panel = Audio(), Wifi(), Brightness()
        self.vol, self.muted = self.audio.out.read() or (50, False)
        self.mic_off = (self.audio.mic.read() or (0, False))[1]
        self.bri = self.panel.read(0.0, True)
        self.batt, self.saver, self.charging = read_power()
        self.net, self.bars = self.wifi.read()
        self.airplane = read_airplane()
        self.due = {"audio": 0.0, "panel": 0.0, "system": 0.0, "wifi": 0.0,
                    "device": 0.0, "listen": 0.0}
        self.scroll = 0                             # part of a notch still owed
        self.scrolled = -9.0                        # when the wheel last turned
        self.flip = self.by_pad = False

        # Motion
        self.pop = Spring(1.0, 0.38, 0.46)          # the whole drop swelling
        self.sx = Spring(0.0, 0.36, 0.42)           # stretch along a drag
        self.sy = Spring(0.0, 0.36, 0.42)
        self.glow = Spring(0.0, 0.30, 0.90, 0.004)  # light under the finger
        self.zoom = Spring(self.scale_f, 0.34, 0.78, 0.0004)
        self.level = Spring(self.batt / 100, 0.70, 0.90)
        self.tone = Spring(1.0 if self.theme_light else 0.0, 0.50, 1.0, 0.004)
        self.fold = Spring(0.0, 0.66, 0.80)         # 0 not here yet, 1 all the way down
        self.morphing = Spring(1.0, 0.38, 0.68)
        self.px = Spring(0.0, 0.42, 0.72, 0.2)      # centre, in screen pixels
        self.py = Spring(0.0, 0.42, 0.72, 0.2)
        self.dot_pop = [Spring(1.0, 0.34, 0.42, 0.004) for _ in DOTS]
        self.mic_dot = Spring(float(self.audio.listening()), 0.40, 0.52, 0.004)
        self.direct = True
        self.light = Spring(LIGHT, 0.85, 0.42, 0.007)   # angle the light comes from
        self.swept = self.rippled = -9.0            # when each last set off
        self.springs = [self.pop, self.sx, self.sy, self.glow, self.zoom, self.fold,
                        self.px, self.py, self.light]
        self.inks = [self.level, self.morphing, self.mic_dot] + self.dot_pop

        # Glyph
        self.key = self.rest_key()
        w, col, body, acc = self.icon(self.key)
        # On screen now: outline, strokes (each with its own width) and colour.
        self.cb, self.ca = list(body), [s + [w] for s in acc]
        self.shown, self.colour, self.body_alpha = self.key, col, 1.0
        self.src = self.dst = (col, self.cb, self.ca)
        self.dot_from = [(None, 0.0)] * 4           # (colour pair, how lit)
        self.dot_to = [(None, 0.0)] * 4
        self.dot_t0 = [-9.0] * 4
        self.set_dots("vol", instant=True)
        self.rest_at = 0.0
        self.shine_t0 = -9.0

        # Glass
        self.glass, self.paper = Glass(), Wallpaper()
        self.surfaces = self.frame = None
        self.covered = self.placed = None           # the clickable disc: its size and spot
        self.seen_at = None                         # where the last frame was drawn
        self.roam = 0.0                             # until when it may be on the move
        self.look_due, self.look_gap = 0.0, 0.1
        self.gpu_due, self.gpu_wait = 0.0, 0.0
        self.excluded = False
        self.dirty = True                           # the ink needs drawing again
        self._tools()

        self.pressed = self.moved = self.hover = self.closing = False
        self.grip = self.press_at = (0, 0)
        self.trail = (0.0, 0.0)
        self.save_at = 0.0
        self.last = time.perf_counter()
        self.synced = False

        self._window()
        self.glass.hwnd = self.hwnd
        self.place(cfg)
        self.layout(self.scale_f)
        self.apply_mode()
        self.fold.to = 1.0
        self.light.x = LIGHT - 4.4                  # light runs round as it lands
        self.step()
        user.ShowWindow(self.hwnd, 8)               # show without taking focus

    def _tools(self):
        """Pens and brushes made once and recoloured, never made per frame."""
        self.pen, self.brush, self.path = P(), P(), P()
        self.world = P()
        gp.CreatePen1(0, 1.0, 0, byref(self.pen))       # 0: width scales too
        gp.SetPenLineCap197819(self.pen, 2, 2, 0)
        gp.SetPenLineJoin(self.pen, 2)
        gp.CreateSolidFill(0, byref(self.brush))
        gp.CreatePath(0, byref(self.path))
        gp.CreateMatrix(byref(self.world))

    # -- window --------------------------------------------------------------

    def _window(self):
        self.proc = WNDPROC(self.on_message)
        inst = kernel.GetModuleHandleW(None)
        wc = WNDCLASS(proc=ctypes.cast(self.proc, P).value, inst=inst,
                      cursor=user.LoadCursorW(None, 32512), name="FluentStatusRing")
        user.RegisterClassW(byref(wc))
        # layered | tool window | topmost | never takes focus
        self.hwnd = user.CreateWindowExW(0x80000 | 0x80 | 0x8 | 0x08000000,
                                         "FluentStatusRing", "Status ring", 0x80000000,
                                         0, 0, 1, 1, None, None, inst, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

    def load_cfg(self):
        try:
            with open(CFG, encoding="utf-8") as f:
                cfg = json.load(f)
            return cfg if isinstance(cfg, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_cfg(self):
        self.save_at = 0.0
        half = (int(BOX * self.scale_f) + 12) / 2
        try:
            os.makedirs(os.path.dirname(CFG), exist_ok=True)
            with open(CFG, "w", encoding="utf-8") as f:
                json.dump({"x": round(self.px.to / self.unit - half),
                           "y": round(self.py.to / self.unit - half),
                           "scale": self.scale_f, "blur": self.mode}, f)
        except OSError:
            pass

    def radius(self, scale):
        return (int((BOX * scale + 12) * self.dpr) - 12) / 2.0

    def place(self, cfg):
        half = (int(BOX * self.scale_f) + 12) / 2
        try:
            x, y = (cfg["x"] + half) * self.unit, (cfg["y"] + half) * self.unit
        except (KeyError, TypeError):
            left, top, right, bottom = monitor_at(0, 0)
            r = self.radius(self.scale_f) + 24 * self.dpr
            x, y = right - r, bottom - r - 40 * self.dpr
        self.px.jump(x)
        self.py.jump(y)
        self.keep_on_screen(jump=True)

    def keep_on_screen(self, jump=False):
        """A saved spot can vanish with a monitor or a change of scaling."""
        left, top, right, bottom = monitor_at(self.px.to, self.py.to)
        r = self.radius(self.scale_f) + 2 * self.dpr
        for spring, lo, hi in ((self.px, left + r, right - r), (self.py, top + r, bottom - r)):
            to = clamp(spring.to, lo, max(lo, hi))
            if jump:
                spring.jump(to)
            else:
                spring.to = to

    def drop_surfaces(self):
        for s in self.surfaces or ():
            s.close()
        self.surfaces = self.frame = None

    def layout(self, scale):
        """Bitmaps for a given size; the only place they are made or replaced."""
        self.drop_surfaces()
        self.built = scale
        self.R = self.radius(scale)
        # Room around the disc for its shadow, and for the drop it trails.
        self.margin = math.ceil(max(14 * self.dpr, self.R * 0.42))
        self.inner = int(2 * self.R)
        self.W = self.inner + 2 * self.margin
        self.C = self.W / 2.0
        self.ink = Surface(wide(self.inner), self.inner)
        self.surfaces = [self.ink]
        self.covered = None
        self.dirty = True

    def apply_mode(self):
        """Live glass has to leave the widget out of its own view of the screen,
        or it would see itself and feed back into the blur."""
        want = self.mode == "glass"
        self.excluded = bool(user.SetWindowDisplayAffinity(
            self.hwnd, WDA_EXCLUDEFROMCAPTURE if want else WDA_NONE)) and want
        self.glass.drop_desk()
        self.look_due = 0.0
        if self.mode != "blur" and self.excluded == want:
            self.paper.close()
        self.dirty = True

    # -- backdrop ------------------------------------------------------------

    def chip(self, now, monitor):
        """Have the graphics chip ready for this monitor and size, if it can be."""
        if now < self.gpu_due:
            return False
        try:
            self.glass.open(monitor, self.W, self.R, self.inner)
            self.gpu_wait = 0.0
            return True
        except GpuError:
            self.no_chip(now)
            return False

    def no_chip(self, now):
        """It went away, as in a driver update. A plain disc stands in meanwhile."""
        self.glass.close()
        self.gpu_wait = min(30.0, self.gpu_wait * 2 or 0.25)
        self.gpu_due = now + self.gpu_wait
        self.dirty = True

    def corner(self):
        """The window's top left. The disc comes down into place as it arrives."""
        high = (1.0 - self.fold.x) * self.R * 0.55
        return round(self.px.x - self.C), round(self.py.x - high - self.C)

    def look_behind(self, now, active):
        """Take in what is behind the glass. True when it changed. Looks at every
        frame while things move, and drifts to 20 times a second when none do."""
        if self.mode not in ("glass", "blur") or now < self.look_due and not active:
            return False
        monitor, bounds = monitor_of(self.px.x, self.py.x)
        if not self.chip(now, monitor):
            self.look_due = now + 0.25
            return False
        glass = self.glass
        if self.mode == "blur" or not self.excluded:
            self.look_due = now + 5.0
            new = self.paper.load(bounds[2] - bounds[0], bounds[3] - bounds[1])
            if self.paper.pic and (new or not glass.ready or glass.area != bounds):
                glass.hang(self.paper.pic, bounds)
                return True
            return False
        (x, at), r = self.corner(), 1.3 * self.R
        x, y = x + self.C, at + self.C
        box = lambda r: tuple(map(round, (x - r, y - r, x + r, y + r)))
        if self.pressed and self.moved or self.px.v or self.py.v:
            self.roam = now + 1.0
        need = bounds                               # dragged, it may end up anywhere
        if now > self.roam:
            # Otherwise only this much is seen, wherever it is on its way down.
            y += (1.0 - self.fold.x) * self.R * 0.55
            a, b, c, d = box(1.6 * self.R)
            b -= round(0.6 * self.R) if self.fold.x != 1.0 else 0
            need = (max(a, bounds[0]), max(b, bounds[1]), min(c, bounds[2]), min(d, bounds[3]))
        y = at + self.C
        new = glass.look(bounds, need, box(r), now)
        quick, slow = (0.066, 0.2) if self.saver else (0.0, 0.05)
        if new is None:
            quick, slow, r = 0.08, 0.5, 1.5 * self.R
            if desktop_available():
                new = glass.snap(bounds, box(r))
                self.synced = True                  # this way waits for the display
        self.look_gap = quick if new else min(slow, max(0.012, self.look_gap * 1.3))
        self.look_due = now + self.look_gap
        return bool(new)

    def aim_tone(self):
        """Dark glass or light, whichever the backdrop calls for. The gap
        between the two thresholds stops it wavering in between."""
        if self.mode in ("glass", "blur") and self.glass.ready:
            self.glass.sense()
            if self.glass.lum > 0.60:
                self.tone.to = 1.0
            elif self.glass.lum < 0.46:
                self.tone.to = 0.0
        else:
            self.tone.to = 1.0 if self.theme_light else 0.0

    def aim_light(self):
        """The light leans towards a pointer that comes near, and swings as the
        glass is moved, so its reflections travel round the edge."""
        x, y = (1e6, 1e6) if Spring.instant or self.saver else cursor()
        x, y = x - self.px.x, y - self.py.x
        far = math.hypot(x, y) / self.R
        near = smooth((5.0 - far) / 3.0) * smooth(far / 0.5)
        k = near / max(1e-6, far * self.R)
        angle = math.atan2(math.sin(LIGHT) * (1 - near) + y * k,
                           math.cos(LIGHT) * (1 - near) + x * k) + 5 * self.sx.x - 3 * self.sy.x
        turn = (angle - self.light.to + math.pi) % (2 * math.pi) - math.pi
        if abs(turn) > 0.02:
            self.light.to += turn

    def sweep(self):
        """Send a bent, light-splitting edge down through the glass."""
        if not Spring.instant:
            self.swept = time.perf_counter()
            self.light.v += 7.0

    # -- glyph ---------------------------------------------------------------

    def slim(self):
        """How much to thin crowded strokes so that a gap of about two screen
        pixels is left between them. Zero from the medium size upwards."""
        px = 2 * self.radius(self.scale_f) / (BOX + 4) * CONTENT
        return clamp(2.6 / px - 3.0, 0.0, 2.4)

    def icon(self, key):
        b, slim = max(self.bri, 0), self.slim()
        if key == "vol":
            return 5.5 - 0.8 * slim, GREEN, CONE_B, vol_n(self.vol)
        if key == "mute":
            return 5.5 - 0.5 * slim, RED, CONE_B, mute_n()
        if key == "bri":
            return 5 + 2 * (b / 100) - slim, AMBER, bri_b(b), bri_n(b, slim)
        if key == "micOn":
            return 5.5, GREEN, MIC_B, mic_n(True)
        if key == "micOff":
            return 5.5, RED, MIC_B, mic_n(False)
        if key == "air":
            return 5.5, AIR, AIR_B, air_n()
        return 6.5, INK, DOT_B, wifi_n(self.bars)

    def rest_key(self):
        # With the radios off there is no Wi-Fi to report, so the plane is the
        # honest resting state rather than a Wi-Fi glyph that means nothing.
        return "air" if self.airplane else "wifi"

    def silent(self):
        return self.muted or self.vol == 0

    def morph(self, key):
        same = key == self.key
        self.key = key
        w, col, body, acc = self.icon(key)
        self.src = (self.colour, list(self.cb), [list(s) for s in self.ca])
        self.dst = (col, line_up(body, self.cb), [s + [w] for s in acc])
        self.direct = KIN[self.shown] == KIN[key]
        self.morphing.jump(0.0)
        self.morphing.tune(*((0.20, 0.92) if same else (0.38, 0.68)))
        self.morphing.to = 1.0
        if not same:
            self.pop.v += 1.5                       # the drop swells as it turns

    def bend_glyph(self):
        e = self.morphing.x
        (fc, fb, fa), (tc, tb, ta) = self.src, self.dst
        k = e
        if not self.direct and self.key in ("wifi", "bri"):
            k = smooth(e / 0.6)     # settle first, clear of what grows around it
        self.cb = [a + (b - a) * k for a, b in zip(fb, tb)]
        if self.direct:
            # Arcs are blended as arcs, by centre, radius and angle. Blending
            # their points instead would pinch them together halfway.
            self.ca = [[mix(a[0], b[0], e), b[1], clamp(lerp(a[2], b[2], e), 0, 1.06),
                        lerp(a[3], b[3], e), lerp(a[4], b[4], e)] for a, b in zip(fa, ta)]
            self.shown = self.key
        elif e < GROW:
            k = 1.0 - smooth(e / GONE)
            self.ca = [[p, root, ext * k, a, w] for p, root, ext, a, w in fa]
        else:
            k = min(1.06, (e - GROW) / (1.0 - GROW))
            self.ca = [[p, root, ext * k, a, w] for p, root, ext, a, w in ta]
            self.shown = self.key
        k = clamp(e)
        self.colour = tuple(mix(a, b, k) for a, b in zip(fc, tc))

    def set_dots(self, mode, instant=False):
        if mode == "micOn":
            level, col = 4.0, GREEN
        elif mode == "micOff":
            level, col = 4.0, RED
        elif mode == "bri":
            level, col = max(self.bri, 0) / 25, AMBER
        elif self.silent():
            level, col = 4.0, RED
        else:
            level, col = self.vol / 25, GREEN
        now = time.perf_counter()
        for i in range(4):
            # The last dot fills by degrees, so 30% and 45% no longer look alike.
            part = clamp(level - i)
            to = (col, 0.30 + 0.70 * part) if part > 0 else (None, 0.0)
            if to != self.dot_to[i]:
                # A dot that only fills a little further glides; one that lights,
                # goes out or changes colour pops, each just after the last.
                turned = to[0] is not self.dot_to[i][0]
                self.dot_from[i] = self.dot_now(i, now)
                self.dot_to[i] = to
                self.dot_t0[i] = (-9.0 if instant or Spring.instant
                                  else now + i * 0.04 * turned)
                if turned and not instant:
                    self.dot_pop[i].v = 5.0

    def dot_now(self, i, now):
        """(colour pair or None for unlit, how lit) at this moment."""
        k = smooth((now - self.dot_t0[i]) / 0.22)
        (ca, la), (cb, lb) = self.dot_from[i], self.dot_to[i]
        if ca is None or cb is None:
            return cb or ca, lerp(la, lb, k)
        return tuple(mix(a, b, k) for a, b in zip(ca, cb)), lerp(la, lb, k)

    def flash(self, key, mode):
        new = key != self.key
        self.morph(key)
        self.set_dots(mode)
        self.rest_at = time.perf_counter() + REST_S
        if new:
            self.sweep()

    def wifi_pulse(self, t):
        """Arc opacities plus the dot's, or None when the glyph is still.
        Connecting climbs the arcs one by one; networks in range but unjoined
        breathe the whole glyph instead."""
        if self.key != "wifi" or self.morphing.x != 1.0:
            return None
        if self.net == "connecting":
            p = (t / 0.36) % 4.6
            return [0.20 + 0.80 * smooth(p - i) * (1 - smooth((p - 4.0) / 0.6))
                    for i in range(3)] + [1.0]
        if self.net == "available":
            return [0.24 + 0.76 * (0.5 + 0.5 * math.sin(t * 2.6))] * 4
        return None

    # -- readings ------------------------------------------------------------

    def is_due(self, what, now, gap):
        if now < self.due[what] - 0.012:            # near enough: one waking, not two
            return False
        self.due[what] = now + gap
        return True

    def poll(self, now, idle):
        changed = None
        if self.is_due("device", now, 2.0):
            self.audio.refresh()
        if self.is_due("audio", now, 0.1):
            mic = self.audio.mic.read()
            if mic and mic[1] != self.mic_off:
                self.mic_off = mic[1]
                changed = ("micOff",) * 2 if self.mic_off else ("micOn",) * 2
            out = self.audio.out.read()
            if out and out != (self.vol, self.muted):
                self.vol, self.muted = out
                changed = changed or ("mute" if self.silent() else "vol", "vol")
        if self.is_due("panel", now, 0.2):
            b = self.panel.read(now, idle)
            if b >= 0 and b != self.bri:
                first, self.bri = self.bri < 0, b
                if not first:
                    changed = changed or ("bri", "bri")
        if self.is_due("system", now, 1.0):
            batt, saver, charging = read_power()
            if (batt, saver, charging) != (self.batt, self.saver, self.charging):
                if charging and not self.charging:
                    self.shine_t0 = now
                    self.pop.v += 1.2
                self.batt, self.saver, self.charging = batt, saver, charging
                self.level.to = batt / 100
                self.dirty = True
            air = read_airplane()
            if air != self.airplane:
                self.airplane = air
                # Airplane mode outranks the rest: it explains why the radios went.
                changed = (self.rest_key(), "vol")
        # These two can take part of a frame to answer; never mid-animation.
        if idle and self.is_due("listen", now, 0.7):
            on = float(self.audio.listening())
            if on != self.mic_dot.to:
                self.mic_dot.to = on
                self.pop.v += 0.8
        if idle and self.is_due("wifi", now, 1.0 if self.net in ("connecting", "available")
                                else 4.0):
            net, bars = self.wifi.read()
            if (net, bars) != (self.net, self.bars):
                self.net, self.bars = net, bars
                if self.key == "wifi" and not changed:
                    self.morph("wifi")
        if changed:
            self.flash(*changed)

    # -- frame ---------------------------------------------------------------

    def step(self):
        """Advance to now and draw if anything changed. Returns how long the
        loop may sleep; 0 means another frame is wanted straight away."""
        now = time.perf_counter()
        dt = min(now - self.last, 1 / 30)
        self.last = now
        self.synced = False
        if self.pressed and self.moved:
            self.follow(dt)

        self.aim_light()
        active = False
        for s in self.springs:
            active |= s.step(dt)
        for s in self.inks:
            self.dirty |= s.step(dt)
        if self.rest_at and now >= self.rest_at:
            self.rest_at = 0.0
            self.morph(self.rest_key())
            self.set_dots("vol")
            self.light.v -= 4.0
        if self.src is not self.dst:
            self.bend_glyph()
            self.dirty = True
            if self.morphing.x == 1.0 and self.morphing.v == 0.0:
                self.src = self.dst
        self.dirty |= any(now - t < 0.24 for t in self.dot_t0) or now - self.shine_t0 < 1.3
        active |= now - self.swept < SWEEP_S or now - self.rippled < 1.2
        active |= self.dirty
        self.poll(now, not active and not self.pressed)

        if self.closing and self.fold.x < 0.06:
            user.DestroyWindow(self.hwnd)
            return 0.0
        self.resize_if_needed()
        new = self.look_behind(now, active)
        self.aim_tone()
        if self.tone.step(dt):
            self.dirty = active = True

        pulse = self.wifi_pulse(now)
        if pulse:
            for stroke, a in zip(self.ca, pulse):
                stroke[3] = a
            self.body_alpha = pulse[3]
            self.dirty = True
        elif self.body_alpha != 1.0:
            self.body_alpha = 1.0
            self.dirty = True

        if active or self.dirty or new:
            self.render(now, only_behind=not (active or self.dirty))
        if self.save_at and now >= self.save_at:
            self.save_cfg()

        if active or self.dirty or self.pressed and self.moved:
            return 0.0
        if pulse:
            return 1 / 30
        times = [self.due["audio"], self.due["panel"]]
        if self.rest_at:
            times.append(self.rest_at)
        if self.live():
            if new and not self.look_gap:
                return 0.0                          # keep pace with a moving backdrop
            times.append(self.look_due)
        return max(0.002, min(times) - time.perf_counter())

    def live(self):
        return self.mode == "glass" and self.excluded

    def resize_if_needed(self):
        """While the size changes, scale smoothly and settle on the exact size at
        the end. A pinch comes in dozens of small steps, so those leave some room
        to grow into rather than start afresh at every one."""
        z = self.zoom
        need = max(z.x, z.to)
        if z.v == 0.0 and z.x == z.to:
            if self.built != z.to:
                self.layout(z.to)
        elif need > self.built * 1.0001:
            jump = need > self.built * 1.2
            self.layout(need if jump else min(SCALE_MAX, need * 1.3))

    def deform(self):
        """The 2x2 that swells, stretches and folds the drop."""
        sx, sy = self.sx.x, self.sy.x
        pull = math.hypot(sx, sy)
        k = self.pop.x * self.zoom.x / self.built
        a = d = k
        b = 0.0
        if pull > 1e-4:
            # Longer along the pull and thinner across it, like a real droplet.
            along = 1.0 + min(0.16, pull)
            across = 1.0 / along
            c, s = sx / pull, sy / pull
            a, d = k * (along * c * c + across * s * s), k * (along * s * s + across * c * c)
            b = k * (along - across) * c * s
        f = self.fold.x
        if f != 1.0:
            wide, tall = lerp(0.90, 1.0, f), lerp(1.12, 1.0, f)
            a, b, d = a * wide, b * wide, d * tall
        # Never spill past the window, whatever the springs add up to.
        limit = (self.C - 1) / self.R
        most = max(abs(a) + abs(b), abs(d) + abs(b))
        if most > limit:
            a, b, d = a * limit / most, b * limit / most, d * limit / most
        return a, b, d

    def render(self, now, only_behind=False):
        """Draw a frame. When only the backdrop changed, and the glass came out the
        same all the same, there is nothing to show."""
        ink, c, t = None, self.C, self.tone.x
        if self.dirty:
            self.dirty, ink = False, self.ink
            gp.ResetWorldTransform(ink.g)
            gp.GraphicsClear(ink.g, 0)
            k = 2 * self.R / (BOX + 4) * CONTENT
            self.draw_content(ink.g, now, k, 0, 0, k, self.inner / 2, self.inner / 2)
        a, b, d = self.deform()
        if not self.chip(now, monitor_of(self.px.x, self.py.x)[0]):
            return self.plain(a, b, d)
        glass, at, R = self.glass, self.corner(), self.R
        det = (a * d - b * b) * R
        pull = math.hypot(self.sx.x, self.sy.x)
        trail = clamp(pull * 3.8, 0.0, 0.58)
        k = -trail / max(pull, 1e-6)
        fight = lerp(glass.lum, 1.0 - glass.lum, t)     # when the backdrop is no help
        p = (now - self.swept) / SWEEP_S
        front, force = lerp(-1.5, 1.7, 1 - (1 - clamp(p)) ** 1.8), 0.0
        if p < 1.0:
            force = 0.85 * smooth(p / 0.15) * (1 - smooth((p - 0.65) / 0.35))
        fold, coming = self.fold.x, self.fold.x < 0.999 or self.fold.v != 0.0
        if coming:
            front, force = lerp(-1.6, 1.8, fold), 1 - smooth((fold - 0.8) / 0.2)
        age = now - self.rippled
        k2 = 1 / max(1e-6, R * self.zoom.x / self.built)
        energy = clamp(abs(self.light.v) * 0.10 + pull * 4)
        try:
            new = glass.draw(
                ink or (None if glass.inked else self.ink),
                (at[0] + c, at[1] + c), at != self.seen_at,
                (a * R, b * R, b * R, d * R, d / det, -b / det, -b / det, a / det), self.dpr,
                (self.sx.x * k, self.sy.x * k, 0.84 - 0.34 * trail, 0.75 * trail,
                 *[v / 255 for v in mix(*TINT, t)], 0.14 + 0.42 * clamp(fight),
                 math.cos(self.light.x), math.sin(self.light.x), energy,
                 float(glass.ready and self.mode in ("glass", "blur")),
                 self.trail[0] * k2, self.trail[1] * k2, clamp(self.glow.x),
                 age if age < 1.2 else -1.0,
                 self.inner, 0.0, t, float(self.mode == "none"),
                 front, force, float(coming),
                 clamp(max((1 - fold) * 5, math.log2(self.built / self.zoom.x)), 0, 5),
                 clamp(fold * 5), 0.0, 0.0, 0.0), only_behind)
            self.seen_at = at
            if not new:
                self.look_gap = 0.016
                self.look_due = now + 0.016
                return
            self.present(at)
        except GpuError:
            self.no_chip(now)
            return self.plain(a, b, d)

    def plain(self, a, b, d):
        """Without the graphics chip: the same ring on a flat disc."""
        if not self.frame:
            self.frame = Surface(wide(self.W), self.W, dc=True)
            self.surfaces.append(self.frame)
        g, c, R = self.frame.g, self.C, self.R
        gp.ResetWorldTransform(g)
        gp.GraphicsClear(g, 0)
        gp.SetMatrixElements(self.world, a, b, b, d, c - a * c - b * c, c - b * c - d * c)
        gp.SetWorldTransform(g, self.world)
        gp.SetSolidFillColor(self.brush, argb(mix(*TINT, self.tone.x),
                                              0.005 if self.mode == "none" else 0.86))
        gp.FillEllipse(g, self.brush, c - R, c - R, 2 * R, 2 * R)
        n, m = self.inner, self.margin
        self.frame.paint(self.ink, (m, m, n, n), (0, 0, n, n), over=True)
        self.seen_at = self.covered = None
        self.hand_over(self.frame, clamp(self.fold.x * 5))

    def draw_content(self, g, now, m11, m12, m21, m22, tx, ty):
        t, pen, path = self.tone.x, self.pen, self.path
        gp.SetMatrixElements(self.world, m11, m12, m21, m22,
                             tx - m11 * CX - m21 * CY, ty - m12 * CX - m22 * CY)
        gp.SetWorldTransform(g, self.world)
        ink = mix(*INK, t)

        # Battery arc: an empty groove, then what is left in the tank.
        level = clamp(self.level.x)
        if self.charging:
            fill, groove = mix(*GREEN, t), mix(*GREEN, t) + (72,)
        else:
            low = self.batt < 10
            fill = mix(*(RED if low else AMBER if self.saver else INK), t)
            groove = ink + (TRACK,)
        self.arc(g, 0.0, 1.0, groove, RING_W)
        if level > 0.001:
            self.arc(g, 0.0, level, fill, RING_W)
        s = (now - self.shine_t0) / 1.2
        if 0.0 < s < 1.0 and level > 0.05:
            # Plugged in: one glint runs along the charge, then it is over.
            at = smooth(s) * level
            for i in range(10):
                half = 0.10 * (1 - i / 10)
                self.arc(g, max(0.0, at - half), min(level, at + half),
                         (255, 255, 255, 30 * math.sin(math.pi * s)),
                         RING_W * (0.9 - 0.05 * i))

        ink = mix(*self.colour, t)
        gp.ResetPath(path)
        gp.AddPathBeziers(path, (F * len(self.cb))(*self.cb), len(self.cb) // 2)
        gp.ClosePathFigure(path)
        gp.SetSolidFillColor(self.brush, argb(ink, clamp(self.body_alpha)))
        gp.FillPath(g, self.brush, path)
        for shape, root, extent, a, width in self.ca:
            if extent <= 0.01 or a <= 0.004:
                continue
            gp.ResetPath(path)
            gp.AddPathBeziers(path, (F * 8)(*grown(shape, root, extent)), 4)
            gp.SetPenColor(pen, argb(ink, clamp(a)))
            # The last quarter also thins, so a stroke ends as a vanishing dot.
            gp.SetPenWidth(pen, width * min(1.0, 4 * extent))
            gp.DrawPath(g, pen, path)

        x, y, r = MIC_DOT
        r *= clamp(self.mic_dot.x, 0.0, 1.4)
        if r > 0.1:
            gp.SetSolidFillColor(self.brush, argb(mix(*INK, t)))
            gp.FillEllipse(g, self.brush, x - r, y - r, 2 * r, 2 * r)

        off = mix(*INK, t) + (TRACK,)
        for i, (x, y) in enumerate(DOTS):
            pair, lit = self.dot_now(i, now)
            r = DOT_R * clamp(self.dot_pop[i].x, 0.4, 1.5)
            for col, a in ((off, 1.0 - lit), (pair and mix(*pair, t), lit)):
                if a > 0.004:
                    gp.SetSolidFillColor(self.brush, argb(col, a))
                    gp.FillEllipse(g, self.brush, x - r, y - r, 2 * r, 2 * r)

    def arc(self, g, start, end, colour, width):
        gp.ResetPath(self.path)
        gp.AddPathArc(self.path, CX - RING_R, CY - RING_R, 2 * RING_R, 2 * RING_R,
                      ARC_START + ARC_SWEEP * start, max(0.05, ARC_SWEEP * (end - start)))
        gp.SetPenColor(self.pen, argb(colour))
        gp.SetPenWidth(self.pen, width)
        gp.DrawPath(g, self.pen, self.path)

    def present(self, at):
        """Show the glass, moving the window in the same breath so that the glass
        and its position never disagree."""
        if self.covered != self.W:
            # What the mouse feels: a disc too faint to see, under the glass.
            if self.frame:
                self.surfaces.remove(self.frame)
                self.frame.close()
                self.frame = None
            disc = Surface(wide(self.W), self.W, dc=True)
            gp.GraphicsClear(disc.g, 0)
            gp.SetSolidFillColor(self.brush, 0x01000000)
            gp.FillEllipse(disc.g, self.brush, self.C - self.R, self.C - self.R,
                           2 * self.R, 2 * self.R)
            # A new size and its picture have to land on the same refresh, or the
            # glass jumps for a frame. So have both ready, then start with a fresh one.
            self.glass.flush()
            dwm.DwmFlush()
            self.glass.show()
            self.hand_over(disc)
            disc.close()
            self.covered = self.W
            return
        self.glass.show()
        if at != self.placed:
            # Same size and layer, no focus, nothing to redraw.
            user.SetWindowPos(self.hwnd, None, *at, 0, 0, 0x1 | 0x4 | 0x10 | 0x100 | 0x400)
            self.placed = at

    def hand_over(self, pic, solid=1.0):
        """Give Windows a picture, a size and a place all at once."""
        self.placed = self.corner()
        user.UpdateLayeredWindow(self.hwnd, None, byref(POINT(*self.placed)),
                                 byref(POINT(self.W, self.W)), pic.dc, byref(POINT(0, 0)), 0,
                                 byref(U(int(255 * solid) << 16 | 1 << 24)), 2)

    # -- input ---------------------------------------------------------------

    def inside(self, x, y):
        """The window is square but the widget is a disc."""
        return math.hypot(x - self.px.x, y - self.py.x) <= self.R * self.zoom.x / self.built

    def follow(self, dt):
        """Keep the disc under the pointer and stretch it by how fast it goes."""
        x, y = cursor()
        nx, ny = x - self.grip[0], y - self.grip[1]
        if dt > 0:
            gain = 0.000062 / self.dpr
            vx, vy = (nx - self.px.x) / dt * gain, (ny - self.py.x) / dt * gain
            pull = math.hypot(vx, vy)
            if pull > 0.15:
                vx, vy = vx * 0.15 / pull, vy * 0.15 / pull
            self.sx.to, self.sy.to = vx, vy
        self.px.jump(nx)
        self.py.jump(ny)

    def press(self):
        x, y = cursor()
        if not self.inside(x, y) or self.closing:
            return
        self.pressed, self.moved = True, False
        self.press_at = (x, y)
        self.grip = (x - self.px.x, y - self.py.x)
        self.trail = self.grip
        if not Spring.instant:
            self.rippled = time.perf_counter()
        self.pop.to, self.glow.to = 1.055, 1.0
        user.SetCapture(self.hwnd)

    def let_go(self, click):
        if not self.pressed:
            return
        self.pressed = False
        user.ReleaseCapture()
        self.sx.to = self.sy.to = self.glow.to = 0.0
        self.pop.to = 1.02 if self.hover else 1.0
        if self.moved:
            self.keep_on_screen()
            self.save_cfg()
        elif click:
            open_quick_settings()

    def scroll_volume(self, delta):
        """Up is louder, whether that is a wheel or two fingers. Touchpads send
        slivers of a notch, which add up until they are worth a whole percent."""
        now = self.audio.out.read()
        if not now or not self.inside(*cursor()):
            return
        t = time.perf_counter()
        if t - self.scrolled > 0.5:                 # a new scroll: from what?
            self.flip, self.by_pad = touchpad_reversed(), not has_mouse()
        self.scrolled = t
        self.by_pad |= delta % 120 != 0             # wheels turn in whole notches
        if self.by_pad and self.flip:
            delta = -delta
        if delta * self.scroll < 0:
            self.scroll = 0                         # turned round: start afresh
        self.scroll += delta
        whole = int(self.scroll * SCROLL_STEP / 120)
        if not whole:
            return
        self.scroll -= whole * 120 / SCROLL_STEP
        level, muted = now
        if whole > 0 or not muted:                  # up unmutes; down leaves it be
            self.audio.out.write(clamp(level + whole, 0, 100), False)
        before, (self.vol, self.muted) = level, self.audio.out.read() or now
        if self.vol == before and not muted:
            self.pop.v += 0.35 if whole > 0 else -0.35   # a nudge at either end
        self.flash("mute" if self.silent() else "vol", "vol")

    def zoom_by(self, factor):
        """Resize about the centre so the widget grows in place."""
        new = clamp(self.scale_f * factor, SCALE_MIN, SCALE_MAX)
        if abs(new - self.scale_f) < 1e-4:
            return
        before = self.slim()
        self.scale_f = self.zoom.to = new
        if self.slim() != before:
            self.morph(self.key)
        self.keep_on_screen()
        self.save_at = time.perf_counter() + 0.6    # once the pinch settles

    def set_mode(self, mode):
        self.mode = mode
        self.apply_mode()
        self.pop.v += 1.2
        self.save_cfg()

    def quit(self):
        self.closing = True
        self.save_cfg()
        self.fold.tune(0.40, 1.0)
        self.fold.to = 0.0

    def menu(self):
        x, y = cursor()
        m = user.CreatePopupMenu()
        try:
            for i, (label, val) in enumerate(SIZES):
                user.AppendMenuW(m, 8 if abs(self.scale_f - val) < 0.01 else 0, 10 + i, label)
            user.AppendMenuW(m, 0x800, 0, None)
            for i, (label, mode) in enumerate(MODES):
                user.AppendMenuW(m, 8 if self.mode == mode else 0, 20 + i, label)
            user.AppendMenuW(m, 0x800, 0, None)
            user.AppendMenuW(m, 0, 30, "Quit")
            # Windows runs its own loop while a menu is open; the timer keeps
            # the widget moving, and focus is what lets a click elsewhere close it.
            user.SetTimer(self.hwnd, 1, 16, None)
            user.SetForegroundWindow(self.hwnd)
            pick = user.TrackPopupMenu(m, 0x100 | 0x2, x, y, 0, self.hwnd, None)
        finally:
            user.KillTimer(self.hwnd, 1)
            user.DestroyMenu(m)
        if 10 <= pick < 20:
            self.zoom_by(SIZES[pick - 10][1] / self.scale_f)
        elif 20 <= pick < 30:
            self.set_mode(MODES[pick - 20][1])
        elif pick == 30:
            self.quit()

    def on_message(self, hwnd, msg, wp, lp):
        if msg == 0x0200:                                           # mouse move
            if not self.hover:
                self.hover = True
                user.TrackMouseEvent(byref(TRACKMOUSE(ctypes.sizeof(TRACKMOUSE), 2, hwnd, 0)))
                if not self.pressed:
                    self.pop.to = 1.02
            if self.pressed and not self.moved:
                x, y = cursor()
                self.moved = (abs(x - self.press_at[0]) + abs(y - self.press_at[1])
                              > 5 * self.dpr)
        elif msg == 0x02A3:                                         # mouse left
            self.hover = False
            if not self.pressed:
                self.pop.to = 1.0
        elif msg == 0x0201:
            self.press()
        elif msg == 0x0202:
            self.let_go(click=True)
        elif msg == 0x0215 and self.pressed:                        # capture lost
            self.let_go(click=False)
        elif msg == 0x0205:
            self.menu()
        elif msg == 0x020A:
            delta = ctypes.c_short(wp >> 16 & 0xFFFF).value     # 120 to a notch
            if wp & 0x0008:
                # A precision-touchpad pinch arrives as Ctrl + wheel on Windows.
                self.zoom_by(max(0.5, 1.0 + 0.10 * delta / 120))
            else:
                self.scroll_volume(delta)
        elif msg == 0x0113:
            self.step()
        elif msg == 0x02E0:                                         # new DPI
            self.dpr = (wp & 0xFFFF) / 96.0
            self.layout(self.built)
            self.morph(self.key)
            self.keep_on_screen()
        elif msg == 0x007E:                                         # displays changed
            self.keep_on_screen()
            self.glass.forget()
        elif msg == 0x001A:                                         # settings changed
            self.theme_light = light_theme()
            Spring.instant = not animations_on()
            self.look_due = 0.0
        elif msg == 0x0021:
            return 3                                                # click, no focus
        elif msg == 0x0010:
            self.quit()
        elif msg == 0x0016 and wp:                                  # signing out
            self.save_cfg()
        elif msg == 0x0002:
            user.PostQuitMessage(0)
        else:
            return user.DefWindowProcW(hwnd, msg, wp, lp)
        return 0

    def run(self):
        msg = ctypes.create_string_buffer(64)
        while True:
            while user.PeekMessageW(msg, None, 0, 0, 1):
                if U.from_buffer(msg, 8).value == 0x0012:
                    return
                user.TranslateMessage(msg)
                user.DispatchMessageW(msg)
            wait = self.step()
            if wait > 0:
                user.MsgWaitForMultipleObjectsEx(0, None, max(1, math.ceil(wait * 1000)),
                                                 0x04FF, 4)
            elif not self.synced:
                # In step with the display. With the display off this returns at
                # once, so make sure the loop still breathes.
                t = time.perf_counter()
                dwm.DwmFlush()
                if time.perf_counter() - t < 0.002:
                    user.MsgWaitForMultipleObjectsEx(0, None, 8, 0x04FF, 4)

    def close(self):
        self.drop_surfaces()
        self.paper.close()
        self.glass.close()
        self.wifi.close()
        self.audio.close()
        gp.DeletePen(self.pen)
        gp.DeleteBrush(self.brush)
        gp.DeletePath(self.path)
        gp.DeleteMatrix(self.world)


def main():
    # One ring per settings file; a second launch just bows out.
    name = "FluentStatusRing-%08x" % zlib.crc32(CFG.lower().encode())
    mutex = kernel.CreateMutexW(None, 0, name)
    if ctypes.get_last_error() == 183:
        return 0
    user.SetProcessDpiAwarenessContext(P(-4))
    try:
        # Lets the right-click menu follow the dark theme.
        theme = ctypes.WinDLL("uxtheme")
        ctypes.WINFUNCTYPE(I, I)((135, theme))(1)
        ctypes.WINFUNCTYPE(None)((136, theme))()
    except (OSError, AttributeError):
        pass
    token = ctypes.c_size_t()
    gp.GdiplusStartup(byref(token), byref(STARTUP(1, None, 0, 0)), None)
    try:
        ring = Ring()
        ring.run()
        ring.close()
    finally:
        gp.GdiplusShutdown(token.value)
        kernel.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
