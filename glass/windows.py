"""What the widgets need of Windows, called directly: there is no package to install."""

import ctypes
from ctypes import byref, wintypes as wt
from functools import partial

from .motion import clamp

P, I, U, F = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_float
_CODES = {"p": P, "i": I, "u": U, "f": F, "z": ctypes.c_size_t, "n": ctypes.POINTER(U),
          "w": wt.LPCWSTR, "v": None, "l": ctypes.c_ssize_t}


def bind(dll, table, prefix=""):
    """Declare signatures as 'name:result<args>' so a pointer never gets cut to 32 bits
    on the way through ctypes. `dll` is a name, or a library that is to know more."""
    lib = ctypes.WinDLL(dll, use_last_error=True) if isinstance(dll, str) else dll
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
    RegisterClassW:up UnregisterClassW:iwp LoadCursorW:ppp PeekMessageW:ippuuu
    TranslateMessage:ip DispatchMessageW:lp MsgWaitForMultipleObjectsEx:uupuuu
    PostMessageW:ipuzl RegisterWindowMessageW:uw
    UpdateLayeredWindow:ippppppupu SetWindowDisplayAffinity:ipu ShowWindow:ipi
    SetWindowPos:ippiiiiu SetForegroundWindow:ip AllowSetForegroundWindow:iu
    FindWindowExW:pppwp IsWindow:ip
    SetPropW:ipwp GetPropW:ppw SystemParametersInfoW:iuupu
    GetCursorPos:ip SetCapture:pp ReleaseCapture:i TrackMouseEvent:ip
    GetAsyncKeyState:ii keybd_event:viiuz
    CreatePopupMenu:p AppendMenuW:ipuzw TrackPopupMenu:ipuiiipp DestroyMenu:ip
    MonitorFromPoint:plu GetMonitorInfoW:ipp GetDpiForSystem:u
    SetProcessDpiAwarenessContext:ip RegisterClipboardFormatW:uw
    GetRawInputDeviceList:uppu GetRawInputDeviceInfoW:upupp
    EnumWindows:ipp IsWindowVisible:ip GetWindowTextLengthW:ip GetWindowLongPtrW:lpi
    GetForegroundWindow:p GetWindowRect:ipp GetClassNameW:ippi
    OpenClipboard:ip GetClipboardData:pu CloseClipboard:i LockWorkStation:i
""")
gdi = bind("gdi32", """
    CreateCompatibleDC:pp DeleteDC:ip CreateDIBSection:pppuppu SelectObject:ppp
    DeleteObject:ip BitBlt:ipiiiipiiu GdiFlush:i
""")
gp = bind("gdiplus", """
    CreateBitmapFromScan0:iiiiipp DisposeImage:ip GetImageGraphicsContext:ipp
    DeleteGraphics:ip SetSmoothingMode:ipi SetInterpolationMode:ipi
    SetPixelOffsetMode:ipi SetCompositingMode:ipi GraphicsClear:ipu
    SetWorldTransform:ipp ResetWorldTransform:ip CreateMatrix:ip
    SetMatrixElements:ipffffff DeleteMatrix:ip DrawImageRectRect:ippffffffffippp
    CreateSolidFill:iup SetSolidFillColor:ipu DeleteBrush:ip
    CreatePen1:iufip SetPenColor:ipu SetPenWidth:ipf SetPenLineCap197819:ipiii
    SetPenLineJoin:ipi DeletePen:ip CreatePath:iip ResetPath:ip DeletePath:ip
    AddPathArc:ipffffff AddPathBeziers:ippi ClosePathFigure:ip
    DrawPath:ippp FillPath:ippp FillEllipse:ippffff SetClipRect:ipffffi ResetClip:ip
    LoadImageFromFile:iwp GetImageWidth:ipp GetImageHeight:ipp
    CreateFontFamilyFromName:iwpp DeleteFontFamily:ip CreateFont:ipfiip DeleteFont:ip
    CreateStringFormat:iiup DeleteStringFormat:ip SetStringFormatTrimming:ipi
    SetStringFormatLineAlign:ipi SetStringFormatAlign:ipi SetTextRenderingHint:ipi
    DrawString:ipwipppp MeasureString:ipwipppppp
""", "Gdip")
gp.GdiplusStartup.argtypes = [P, P, P]
gp.GdiplusShutdown.argtypes = [ctypes.c_size_t]
gp.GdiplusShutdown.restype = None
kernel = bind("kernel32", """
    GetSystemPowerStatus:ip CreateFileW:pwuupuup DeviceIoControl:ipupupupp
    CloseHandle:ip CreateMutexW:ppiw GetModuleHandleW:pp FreeLibrary:ip
    CreateEventW:ppiip WaitForSingleObject:upu GlobalLock:pp GlobalUnlock:ip
""")
dwm = bind("dwmapi", "DwmFlush:i DwmGetWindowAttribute:upupu")
ole = bind("ole32", """
    CoInitializeEx:ipu CoUninitialize:v CoCreateInstance:ippupp CLSIDFromString:iwp
    CoTaskMemFree:vp OleInitialize:ip OleUninitialize:v RegisterDragDrop:ipp
    RevokeDragDrop:ip ReleaseStgMedium:vp OleSetClipboard:up OleFlushClipboard:u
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


class STARTUP(ctypes.Structure):
    _fields_ = [("version", U), ("cb", P), ("a", I), ("b", I)]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, P, ctypes.c_uint, ctypes.c_size_t,
                             ctypes.c_ssize_t)
SRCCOPY = 0x00CC0020
WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x00, 0x11
PARGB, RGB32 = 0xE200B, 0x22009
view_of = ctypes.pythonapi.PyMemoryView_FromMemory
view_of.restype, view_of.argtypes = ctypes.py_object, [P, ctypes.c_ssize_t, I]


# --- COM ------------------------------------------------------------------------

class GUID(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_ubyte * 16)]


def guid(text):
    out = GUID()
    ole.CLSIDFromString(text, byref(out))
    return out


_protos = {}


def com(obj, index, sig):
    """Method number `index` of a COM object, ready to call; `sig` as in bind()."""
    proto = _protos.get(sig)
    if not proto:
        proto = _protos[sig] = ctypes.WINFUNCTYPE(*[_CODES[c] for c in sig[0] + "p" + sig[1:]])
    table = ctypes.cast(obj, ctypes.POINTER(P))[0]
    return partial(proto(ctypes.cast(table, ctypes.POINTER(P))[index]), obj)


def fetch(obj, index, sig, *args):
    """Call a method that hands back an interface, or None; the caller releases it."""
    out = P()
    return None if com(obj, index, "u" + sig + "p")(*args, byref(out)) else out.value


def release(obj):
    if obj:
        com(obj, 2, "u")()


def listener(iid, *methods):
    """A COM object made of plain functions, for Windows to call. Returns its address and
    what has to be held on to for as long as anyone may call it. Each method is a pair:
    the letters of its arguments, and what to do."""
    kinds = [ctypes.WINFUNCTYPE(ctypes.c_long, P, *[_CODES[c] for c in sig]) for sig, _ in methods]
    table = (P * (3 + len(methods)))()
    me = P(ctypes.addressof(table))
    known = bytes(guid(iid).raw), bytes(guid("{00000000-0000-0000-C000-000000000046}").raw)

    def query(this, wanted, out):
        good = ctypes.string_at(wanted, 16) in known
        P.from_address(out).value = this if good else None
        return 0 if good else -2147467262
    calls = [ctypes.WINFUNCTYPE(ctypes.c_long, P, P, P)(query)]
    calls += [ctypes.WINFUNCTYPE(U, P)(lambda this: 1) for _ in range(2)]
    calls += [kind(do) for kind, (_, do) in zip(kinds, methods)]
    table[:] = [ctypes.cast(c, P).value for c in calls]
    return ctypes.addressof(me), (me, table, calls)


# --- Odds and ends ----------------------------------------------------------------

def argb(c, alpha=1.0):
    r, g, b = c[0], c[1], c[2]
    a = (c[3] if len(c) > 3 else 255) * alpha
    return (int(clamp(a, 0, 255)) << 24 | int(clamp(r, 0, 255)) << 16 |
            int(clamp(g, 0, 255)) << 8 | int(clamp(b, 0, 255)))


def monitor_of(x, y):
    """The monitor nearest a point, its bounds (left, top, right, bottom), and the part of
    it that the taskbar leaves free."""
    packed = (int(y) & 0xFFFFFFFF) << 32 | (int(x) & 0xFFFFFFFF)
    if packed >= 1 << 63:
        packed -= 1 << 64
    info = MONITORINFO(ctypes.sizeof(MONITORINFO))
    monitor = user.MonitorFromPoint(packed, 2)
    user.GetMonitorInfoW(monitor, byref(info))
    return monitor, tuple(info.full), tuple(info.work)


EACH = ctypes.WINFUNCTYPE(I, P, ctypes.c_ssize_t)


def each_window(see):
    """Show `see` every window, front to back, until it has seen enough and says True."""
    each = EACH(lambda hwnd, _: not see(hwnd))
    user.EnumWindows(ctypes.cast(each, P), None)


def window_box(hwnd):
    """Where a window is: left, top, right, bottom."""
    box = wt.RECT()
    user.GetWindowRect(hwnd, byref(box))
    return box.left, box.top, box.right, box.bottom


def asleep(hwnd):
    """Whether a window is there but not shown, as on another desktop."""
    hidden = U()
    dwm.DwmGetWindowAttribute(hwnd, 14, byref(hidden), 4)
    return bool(hidden.value)


def class_of(hwnd):
    name = ctypes.create_unicode_buffer(80)
    user.GetClassNameW(hwnd, name, 80)
    return name.value


def pasted(hwnd):
    """The text on the clipboard, in one line."""
    if not user.OpenClipboard(hwnd):
        return ""
    try:
        held = user.GetClipboardData(13)
        at = held and kernel.GlobalLock(held)
        if not at:
            return ""
        try:
            return " ".join(ctypes.wstring_at(at).split())
        finally:
            kernel.GlobalUnlock(held)
    finally:
        user.CloseClipboard()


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


def desktop_available():
    """False while the screen is locked or on the secure desktop -- the times a
    grab cannot succeed, so there is no point trying."""
    h = user.OpenInputDesktop(0, 0, 0x0001)
    if h:
        user.CloseDesktop(h)
    return bool(h)


def wide(n):
    """Rows of a multiple of 64 pixels can cross to and from the chip in one go."""
    return n + 63 & ~63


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
        gp.SetTextRenderingHint(self.g, 4)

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
