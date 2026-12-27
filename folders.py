"""Your folders and files in a drop of liquid glass: the status ring's companion.

It rests as a small disc. Point at it and it flows open into a list; click a name
and that folder or file opens, as a double-click would open it. A folder that is
already open comes to the front instead.

Drop folders or files on it to add them, or click "Add". Hold a name, or the grip at
its right, and it comes loose: drag it up or down to rearrange the list, or off the
glass to copy it wherever it is dropped. Right-click a name for the rest.

Drag the closed disc, or the handle at the top of the list, to place the widget.
Ctrl + wheel resizes it. A disc that is in the way when another widget opens glides
aside, and comes back when that has closed.

The glass, the springs and the window come from status_ring.py next to this file.
It runs as its own program because Windows lets each program watch the screen only
once, and so that neither widget can take the other down with it.
"""

import ctypes
import json
import math
import os
import sys
import threading
import time
import zlib
from ctypes import byref, wintypes as wt

sys.dont_write_bytecode = True                      # leave no cache folder behind

import status_ring as base
from status_ring import (AIR, AMBER, F, GREEN, GUID, I, INK, LIGHT, P, RED, SCALE_MIN,
                         SWEEP_S, TINT, U, Glass, GpuError, Ring, Spring, Surface,
                         Wallpaper, animations_on, argb, bind, clamp, com, cursor, dwm,
                         gp, guid, kernel, lerp, light_theme, mix, monitor_of, ole,
                         read_power, release, smooth, user, wide)

CFG = os.path.join(os.environ.get("APPDATA", "."), "FluentStatusRing", "folders.json")
MOST = 12                       # folders it holds
SCALE_MAX = 1.0
STEP = 1.09                     # one notch of resizing
OPEN_S, SHUT_S = 0.10, 0.35     # how long to point at it, or away, before it moves
HOLD_S, GRIP_S = 0.32, 0.14     # how long to hold a name, or its grip, to free it
NEWS = 0x8001                   # a message to itself: an errand is done
FAMILY = "FluentFolders", "FluentApps"          # those that open, and give way
VIOLET = ((190, 140, 255), (124, 70, 214))
TEAL = ((84, 214, 208), (0, 140, 142))
HUES = (AIR, AMBER, GREEN, VIOLET, RED, TEAL)

text = bind("gdiplus", """
    CreateFontFamilyFromName:iwpp CreateFont:ipfiip DeleteFont:ip DeleteFontFamily:ip
    CreateStringFormat:iiup SetStringFormatTrimming:ipi SetStringFormatLineAlign:ipi
    DeleteStringFormat:ip DrawString:ipwipppp MeasureString:ipwipppppp
    SetTextRenderingHint:ipi
""", "Gdip")
shell = bind("shell32", """
    ShellExecuteExW:ip DragQueryFileW:upupu SHGetKnownFolderPath:ipupp
    SHCreateItemFromParsingName:uwppp SHDoDragDrop:upppup
""")
desk = bind("user32", "PostMessageW:ipuzl AllowSetForegroundWindow:iu FindWindowW:pwp "
                      "GetWindowRect:ipp UnregisterClassW:iwp FindWindowExW:pppwp "
                      "SetPropW:ipwp GetPropW:ppw RegisterWindowMessageW:uw "
                      "GetAsyncKeyState:ii")
drag = bind("ole32", """
    OleInitialize:ip OleUninitialize:v RegisterDragDrop:ipp RevokeDragDrop:ip
    ReleaseStgMedium:vp OleSetClipboard:up OleFlushClipboard:u
""")


# --- The glass ----------------------------------------------------------------
# The ring's glass is a disc. Here it is a box with round corners, of which a disc is
# the special case, so that one can flow into the other. It also need not be in the
# middle of its window. The places in the shader that take either for granted are
# rewritten here; each has to be there exactly once.

SHAPE = b"""
#define mid (halfway + more.xy)

// A box with round corners: which way is out, and how far off the edge is.
float3 box(float2 p, float2 reach, float curve) {
    float2 q = abs(p) - reach + curve, m = max(q, 0);
    float l = length(m);
    float2 n = l > 1e-4 ? m / l : q.x > q.y ? float2(1, 0) : float2(0, 1);
    return float3(n * (p < 0 ? -1 : 1), l + min(max(q.x, q.y), 0) - curve);
}
float3 form(float2 p) { return box(p, whole.yz, whole.w); }
"""

# A row that has come loose is a small pane of its own, floating on the large one: it
# throws a shadow on it, is a little brighter, and its rim catches the same light.
LOOSE = b"""
    [branch] if (loose.x > 0.002) {
        float dots = R / dpr, high = loose.x;
        float3 rim = box(seat - row.xy, row.zw, loose.y);
        float e = rim.z * dots, within = saturate(0.5 - rim.z * R);
        float low = box(seat - row.xy - float2(0, 5 * high / dots), row.zw, loose.y).z * dots;
        col *= 1 - saturate(high) * (1 - within) * (0.42 * exp(-max(0, low) / 7) + 0.12 * bell(e));
        float3 pane = lerp(col * 1.22 + 0.10, lerp(col, 1, 0.62), tone);
        pane += (0.05 - 0.05 * tone) * saturate(-(seat.y - row.y) / row.w);
        float3 face = float3(dot(rim.xy, turn(light, -0.3)), dot(rim.xy, light),
                             dot(rim.xy, turn(light, 0.3)));
        float3 shine = (pow(saturate(face), 3) + 0.62 * pow(saturate(-face), 4)) * 1.5 + 0.18;
        pane = 1 - (1 - saturate(pane)) * (1 - saturate(shine * bell((e + 1.0) / 0.8)));
        col = lerp(col, pane, within * saturate(high));
    }
"""


def reshaped(code):
    for old, new in (
            (b"float2 mid, cen;", b"float2 halfway, cen;"),
            (b"float4 whole;  ", b"float4 whole, more, row, loose;  "),
            (b"float4 drop(float4 at) {", SHAPE + b"float4 drop(float4 at) {"),
            (b"float len = max(length(p), 1e-4), d = len - 1;\n    float2 n = p / len;",
             b"float3 outline = form(p); float d = outline.z; float2 n = outline.xy;"),
            (b"(length(below) - 1) / length(slope)", b"form(below).z / length(slope)"),
            (b"exp(-touch.w * 3.0) * smoothstep(0, 0.12, touch.w)",     # held, it rings more
             b"exp(-touch.w * (3.0 - 0.9 * loose.z)) * smoothstep(0, 0.12, touch.w)"
             b" * (1 + 1.5 * loose.z)"),
            (b"float2 part = drag * 0.10;", b"float2 part = drag * 0.10;" + LOOSE),
            (b"(side * 0.5 - R) * 0.42", b"max(14 * dpr, R * 0.42) * 0.42"),
            (b"p.y + 0.24 * p.x * p.x - front",
             b"p.y / whole.z + 0.24 * p.x * p.x / (whole.y * whole.y) - front")):
        if code.count(old) != 1:
            raise RuntimeError("status_ring.py has changed; folders.py needs to follow")
        code = code.replace(old, new)
    return code


base.SHADERS = reshaped(base.SHADERS.replace(b"\r\n", b"\n"))


class Pane(Glass):
    """Glass whose lens stays as thick as the small disc's, however big it opens."""
    unit = 1.0

    def __init__(self):
        super().__init__()
        self.values = (F * 64)()

    def fit(self, size, radius, inner):
        super().fit(size, radius, inner)
        self.radius = self.unit
        self.wipe = com(self.ctx, 50, "vpp")

    def only(self, x, y, w, h):
        """Draw just this much of the window: a long list leaves its sides empty."""
        n = self.size
        left, top = max(0, math.floor(x - w)), max(0, math.floor(y - h))
        self.canvas.port[:4] = (left, top, max(1, min(n, math.ceil(x + w)) - left),
                                max(1, min(n, math.ceil(y + h)) - top))

    def run(self, shader, target, *views):
        if target is self.canvas:
            self.wipe(target.target, (F * 4)())
        super().run(shader, target, *views)


# --- Windows ------------------------------------------------------------------

class SHELLEXEC(ctypes.Structure):
    _fields_ = [("size", U), ("mask", U), ("hwnd", P), ("verb", wt.LPCWSTR),
                ("file", wt.LPCWSTR), ("args", wt.LPCWSTR), ("dir", wt.LPCWSTR),
                ("show", I), ("inst", P), ("idl", P), ("cls", wt.LPCWSTR), ("key", P),
                ("hot", U), ("icon", P), ("proc", P)]


class FORMATETC(ctypes.Structure):
    _fields_ = [("format", wt.WORD), ("device", P), ("aspect", U), ("index", I), ("kind", U)]


class STGMEDIUM(ctypes.Structure):
    _fields_ = [("kind", U), ("handle", P), ("owner", P)]


def launch(path):
    """Open a folder or file as a double-click would. Runs on a thread of its own: a
    network drive that is away can take many seconds to say so."""
    ole.CoInitializeEx(None, 6)
    try:
        ask = SHELLEXEC(ctypes.sizeof(SHELLEXEC), 0x400 | 0x100, file=path, show=1)
        return bool(shell.ShellExecuteExW(byref(ask)))
    finally:
        ole.CoUninitialize()


def ask_for(what):
    """Windows' own picker, for "folders" or "files", in a program of its own. It
    brings along much of Explorer, which would otherwise never leave."""
    import subprocess
    done = subprocess.run([sys.executable, os.path.abspath(__file__), "--pick", what],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=0x08000000)
    return json.loads(done.stdout.decode("ascii") or "[]")


def pick(what):
    """The other end of ask_for: show the picker, print what was chosen."""
    user.SetProcessDpiAwarenessContext(P(-4))
    ole.CoInitializeEx(None, 2)
    box, found, out = P(), P(), []
    if ole.CoCreateInstance(byref(guid("{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}")), None, 1,
                            byref(guid("{D57C7288-D4AD-4768-BE02-9D969532D960}")), byref(box)):
        return 1
    # Real places on a disk, several at once, and only ones that exist.
    com(box.value, 9, "uu")(0x40 | 0x200 | 0x800 | (0x1000 if what == "files" else 0x20))
    com(box.value, 17, "uw")("Choose %s for the widget" % what)
    com(box.value, 18, "uw")("Add")
    if not com(box.value, 3, "up")(None) and not com(box.value, 27, "up")(byref(found)):
        n = U()
        com(found.value, 7, "up")(byref(n))
        for i in range(n.value):
            one, name = P(), P()
            com(found.value, 8, "uup")(i, byref(one))
            if not com(one.value, 5, "uup")(0x80058000, byref(name)):
                out.append(ctypes.wstring_at(name.value))
                ole.CoTaskMemFree(name)
            release(one.value)
        release(found.value)
    release(box.value)
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()
    return 0


def parcel(path):
    """A file or folder the way Windows hands them round: what a drag or a copy holds."""
    item, data = P(), P()
    if shell.SHCreateItemFromParsingName(
            path, None, byref(guid("{43826D1E-E718-42EE-BC55-A1E261C37BFE}")), byref(item)):
        return None
    com(item.value, 3, "upppp")(None, byref(guid("{B8C0BD9F-ED24-455C-83E6-D5390C4FE8C4}")),
                                byref(guid("{0000010E-0000-0000-C000-000000000046}")),
                                byref(data))
    release(item.value)
    return data.value


def downloads():
    """Where downloads go, which need not be the usual place."""
    name = P()
    if shell.SHGetKnownFolderPath(byref(guid("{374DE290-123F-4565-9164-39C4925E467B}")),
                                  0, None, byref(name)):
        return None
    out = ctypes.wstring_at(name.value)
    ole.CoTaskMemFree(name)
    return out


def packed(box):
    """Four whole numbers of a screen's size as one, to hang on a window."""
    out = 0
    for v in box:
        out = out << 16 | round(v) & 0xFFFF
    return out or 1


def unpacked(value):
    return tuple(ctypes.c_short(value >> n & 0xFFFF).value for n in (48, 32, 16, 0))


def shared(a, b):
    """How much of a screen two boxes (left, top, right, bottom) both cover."""
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


class Landing:
    """What Windows talks to when something is dragged over the widget: a COM object
    made of seven plain functions. It only ever takes files and folders."""

    WANT = FORMATETC(15, None, 1, -1, 1)            # a list of files, in memory
    QUERY = ctypes.WINFUNCTYPE(ctypes.c_long, P, P, ctypes.POINTER(P))
    COUNT = ctypes.WINFUNCTYPE(U, P)
    ENTER = ctypes.WINFUNCTYPE(ctypes.c_long, P, P, U, ctypes.c_longlong, ctypes.POINTER(U))
    OVER = ctypes.WINFUNCTYPE(ctypes.c_long, P, U, ctypes.c_longlong, ctypes.POINTER(U))
    LEAVE = ctypes.WINFUNCTYPE(ctypes.c_long, P)
    KNOWN = ("{00000000-0000-0000-C000-000000000046}", "{00000122-0000-0000-C000-000000000046}")

    def __init__(self, on_carry, on_drop):
        self.on_carry, self.on_drop, self.takes = on_carry, on_drop, False
        self.shut = False                           # while what is dragged is its own
        self.known = {bytes(guid(k).raw) for k in self.KNOWN}
        self.calls = (self.QUERY(self.query), self.COUNT(lambda me: 1), self.COUNT(lambda me: 1),
                      self.ENTER(self.enter), self.OVER(self.over), self.LEAVE(self.leave),
                      self.ENTER(self.drop))
        self.table = (P * 7)(*[ctypes.cast(c, P).value for c in self.calls])
        self.me = P(ctypes.addressof(self.table))
        self.address = ctypes.addressof(self.me)

    def query(self, me, iid, out):
        known = ctypes.string_at(iid, 16) in self.known
        out[0] = me if known else None
        return 0 if known else -2147467262

    def enter(self, me, data, keys, at, effect):
        self.takes = not self.shut and not com(data, 5, "up")(byref(self.WANT))
        self.on_carry(self.takes)
        return self.over(me, keys, at, effect)

    def over(self, me, keys, at, effect):
        # A link: nothing is copied or moved. Not every source offers one.
        offer = effect[0]
        effect[0] = 0 if not self.takes else 4 if offer & 4 else offer & 1
        return 0

    def leave(self, me):
        self.on_carry(False)
        return 0

    def drop(self, me, data, keys, at, effect):
        paths, got = [], STGMEDIUM()
        if self.takes and not com(data, 3, "upp")(byref(self.WANT), byref(got)):
            for i in range(shell.DragQueryFileW(got.handle, 0xFFFFFFFF, None, 0)):
                name = ctypes.create_unicode_buffer(
                    shell.DragQueryFileW(got.handle, i, None, 0) + 1)
                shell.DragQueryFileW(got.handle, i, name, len(name))
                paths.append(name.value)
            drag.ReleaseStgMedium(byref(got))
        self.over(me, keys, at, effect)
        self.on_carry(False)
        self.on_drop(paths)
        return 0


# --- The widget ---------------------------------------------------------------

class Folders(Ring):
    """Takes over the ring's window, springs and backdrop; brings its own shape,
    contents and manners."""

    def __init__(self):
        cfg = self.load_cfg()
        self.folders = [f for f in cfg.get("folders", []) if isinstance(f, dict)
                        and isinstance(f.get("path"), str)][:MOST]
        if "folders" not in cfg:
            first = downloads()
            self.folders = [{"path": first, "hue": 0}] if first else []
        self.pinned = bool(cfg.get("open", False))
        self.scale_f = clamp(cfg.get("scale", self.ring_size()), SCALE_MIN, SCALE_MAX)
        self.mode = "glass"
        self.hwnd = None
        self.unit = self.dpr = user.GetDpiForSystem() / 96.0
        self.theme_light = light_theme()
        Spring.instant = not animations_on()
        self.saver, self.saver_due = read_power()[1], 0.0

        # Motion. The two sides have springs of their own, the upright one slower:
        # the glass runs out sideways first and then down.
        self.pop = Spring(1.0, 0.38, 0.46)
        self.sx, self.sy = Spring(0.0, 0.36, 0.42), Spring(0.0, 0.36, 0.42)
        self.glow = Spring(0.0, 0.30, 0.90, 0.004)
        self.tone = Spring(1.0 if self.theme_light else 0.0, 0.50, 1.0, 0.004)
        self.fold = Spring(0.0, 0.66, 0.80)
        self.light = Spring(LIGHT, 0.85, 0.42, 0.007)
        self.px, self.hx = Spring(0.0, 0.34, 0.78, 0.2), Spring(0.0, 0.34, 0.78, 0.2)
        self.py, self.hy = Spring(0.0, 0.42, 0.76, 0.2), Spring(0.0, 0.42, 0.76, 0.2)
        self.open = Spring(0.0, 0.46, 1.0, 0.002)   # 0 a disc, 1 a list
        self.bar = Spring(0.0, 0.20, 0.86, 0.004)   # which row the highlight is on
        self.lit = Spring(0.0, 0.22, 1.0, 0.004)    # and how bright it is
        self.springs = [self.pop, self.sx, self.sy, self.glow, self.fold, self.light,
                        self.px, self.py, self.hx, self.hy]
        self.slots = []                             # where each row is, counted in rows
        self.loft = Spring(0.0, 0.30, 0.60, 0.004)  # how high a loose row has risen
        self.sway = Spring(0.0, 0.26, 0.80, 0.1)    # and how far it leans aside
        self.inks = [self.open, self.bar, self.lit, self.loft, self.sway]
        self.swept = self.rippled = -9.0

        self.glass, self.paper = Pane(), Wallpaper()
        self.surfaces = self.frame = self.covered = self.placed = self.seen_at = None
        self.roam = self.look_due = self.gpu_due = self.gpu_wait = 0.0
        self.look_gap = 0.1
        self.excluded, self.dirty = False, True
        self._tools()
        self.fonts, self.font_size = [], 0

        self.opened = False                         # a list, or on its way to be one
        self.anchor, self.loose = (0, 0), False     # the window's middle; is it oversized
        self.rest, self.back_at = None, 0.0         # its own place, while it gives way
        self.gx, self.gy = Spring(0.0, 0.42, 0.80, 0.2), Spring(0.0, 0.42, 0.80, 0.2)
        self.gliding = False
        self.pressed = self.moved = self.hover = self.closing = False
        self.wary = self.carried = self.held = self.picking = False
        self.open_at = self.shut_at = self.unfurled = self.save_at = 0.0
        self.row = self.press_row = None
        self.raised, self.lifted = None, False      # the loose row; is it still in hand
        self.gap, self.held_by, self.hold_at = 0, 0.0, 0.0
        self.stir = 0.0                             # 1 while the ripple is a held row's
        self.pane = (0.0, 0.0, 1.0, 1.0)            # where it is: middle, half its size
        self.reach = self.sent = None               # can it be copied; is it being so
        self.failed = None, 0.0                     # a path that would not open; until when
        self.news = []
        self.grip = self.press_at = (0, 0)
        self.trail = (0.0, 0.0)
        self.synced = False

        self._window()
        self.glass.hwnd = self.hwnd
        # Only widgets with the same settings are family; a second set is not.
        self.kin = zlib.crc32(os.path.dirname(CFG).lower().encode()) or 1
        desk.SetPropW(self.hwnd, "GlassKin", self.kin)
        self.ping = desk.RegisterWindowMessageW("GlassWidgetMoved")
        self.landing = Landing(self.carry, self.add)
        drag.RegisterDragDrop(self.hwnd, self.landing.address)
        self.place(cfg)
        self.opened = self.pinned
        self.open.jump(float(self.pinned))
        self.keep_on_screen()
        self.apply_mode()
        self.fold.to = 1.0
        self.light.x = LIGHT - 4.4
        self.last = time.perf_counter()
        self.step()
        user.ShowWindow(self.hwnd, 8)
        self.give_way()

    # -- settings ------------------------------------------------------------

    @staticmethod
    def ring_size():
        """As big as the ring, to begin with."""
        try:
            with open(base.CFG, encoding="utf-8") as f:
                return float(json.load(f)["scale"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0.5

    def load_cfg(self):
        try:
            with open(CFG, encoding="utf-8") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict) and isinstance(cfg.get("folders", []), list):
                return cfg
        except OSError:
            return {}
        except ValueError:
            pass
        try:
            os.replace(CFG, CFG + ".unreadable")    # never write over a list of folders
        except OSError:
            pass
        return {}

    def save_cfg(self):
        """Written whole beside the old one and then swapped, so that a power cut
        cannot leave half a list."""
        self.save_at = 0.0
        x, y = self.rest or self.home
        try:
            os.makedirs(os.path.dirname(CFG), exist_ok=True)
            with open(CFG + ".new", "w", encoding="utf-8") as f:
                json.dump({"x": round(x / self.unit, 1), "y": round(y / self.unit, 1),
                           "scale": round(self.scale_f, 4), "open": self.pinned,
                           "folders": self.folders}, f, ensure_ascii=False, indent=1)
            os.replace(CFG + ".new", CFG)
        except OSError:
            pass

    # -- window and shape ----------------------------------------------------

    def _window(self):
        self.proc = base.WNDPROC(self.on_message)
        inst = kernel.GetModuleHandleW(None)
        wc = base.WNDCLASS(proc=ctypes.cast(self.proc, P).value, inst=inst,
                           cursor=user.LoadCursorW(None, 32512), name="FluentFolders")
        user.RegisterClassW(byref(wc))
        self.hwnd = user.CreateWindowExW(0x80000 | 0x80 | 0x8 | 0x08000000,
                                         "FluentFolders", "Folders", 0x80000000,
                                         0, 0, 1, 1, None, None, inst, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

    @staticmethod
    def work_area(x, y):
        """The part of a monitor the taskbar leaves free."""
        info = base.MONITORINFO(ctypes.sizeof(base.MONITORINFO))
        user.GetMonitorInfoW(monitor_of(x, y)[0], byref(info))
        return tuple(info.work)

    def place(self, cfg):
        try:
            self.home = cfg["x"] * self.unit, cfg["y"] * self.unit
        except (KeyError, TypeError):
            self.home = self.beside_ring()
        self.home = self.on_screen(*self.home)

    def beside_ring(self):
        """Just under the ring, or above it when there is no room below."""
        r, gap = self.radius(self.scale_f), 14 * self.dpr
        box, ring = (ctypes.c_long * 4)(), desk.FindWindowW("FluentStatusRing", None)
        if not ring or not desk.GetWindowRect(ring, box):
            left, top, right, bottom = self.work_area(0, 0)
            return right - r - gap, (top + bottom) / 2
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        # The ring's window has room for a shadow around it that is not the ring.
        away = (box[3] - box[1]) / 2 / 1.42 + r + gap
        bottom = self.work_area(x, y)[3]
        return x, y + away if y + away + r < bottom else y - away

    def on_screen(self, x, y, w=None, h=None):
        r = self.radius(self.scale_f)
        gap, w, h = 2 * self.dpr, w or r, h or r
        left, top, right, bottom = monitor_of(x, y)[1] if w == r else self.work_area(x, y)
        return (round(clamp(x, left + w + gap, max(left + w + gap, right - w - gap))),
                round(clamp(y, top + h + gap, max(top + h + gap, bottom - h - gap))))

    def measure(self):
        """How big the list has to be, in whole pixels, for the names in it."""
        self.r0 = self.radius(self.scale_f)
        self.u = self.dpr * lerp(0.94, 1.45, (self.scale_f - SCALE_MIN) / (SCALE_MAX - SCALE_MIN))
        u = self.u
        if self.font_size != u:
            self.font_size = u
            self.drop_fonts()
            family = P()
            for name in ("Segoe UI Variable Text", "Segoe UI"):
                if not text.CreateFontFamilyFromName(name, None, byref(family)):
                    break
            font = P()
            text.CreateFont(family, 13.5 * u, 0, 2, byref(font))
            text.DeleteFontFamily(family)
            self.fonts = [font]
        self.names = self.labels()
        room = max([self.length(n) for n in self.names + [self.adding()]])
        self.tall, self.edge, self.head = round(35 * u), round(10 * u), round(16 * u)
        self.HX = math.ceil(clamp(room + 78 * u, 150 * u, 306 * u) / 2)
        self.HY = math.ceil((self.tall * self.rows() + self.head + self.edge) / 2)
        self.line_up()

    def length(self, words):
        box = (F * 4)()
        text.MeasureString(self.path_g(), words, -1, self.fonts[0], (F * 4)(0, 0, 4000, 200),
                           self.line, box, None, None)
        return box[2]

    def path_g(self):
        """Somewhere to measure text before there is anything to draw on."""
        if not self.scrap:
            self.scrap = Surface(1, 1)
        return self.scrap.g

    def labels(self):
        """The folders' names; two of the same name also say where they are."""
        out = []
        for f in self.folders:
            path = f["path"].rstrip("\\/")
            out.append(os.path.basename(path) or path)
        low = [n.lower() for n in out]
        return [n if low.count(n.lower()) == 1 else
                "%s \u2013 %s" % (n, os.path.basename(os.path.dirname(f["path"].rstrip("\\/")))
                                  or f["path"][:2])
                for n, f in zip(out, self.folders)]

    def adding(self):
        if self.carried:
            return "Drop to add"
        return "Add" if self.folders else "Add folders or files"

    def rows(self):
        return len(self.folders) + (len(self.folders) < MOST)

    def shape(self):
        """What the glass is, or is on its way to be: middle, half width and height."""
        if self.opened:
            return (*self.spot, self.HX, self.HY)
        return (*self.home, self.r0, self.r0)

    def widest(self):
        """The largest it gets from here, for its window to have room for."""
        return (*self.spot, self.HX, self.HY)

    def beside_home(self):
        """Where the list goes: over the disc, growing towards the open screen, but
        sooner another way than over the ring or a list that is open. A disc in the
        way counts for less, as it can move."""
        (x, y), r = self.home, self.r0
        left, top, right, bottom = self.work_area(x, y)
        across, down = 1 if x < (left + right) / 2 else -1, 1 if y < (top + bottom) / 2 else -1
        taken = [(box, 1.0 if kind == "disc" else 4.0) for _, box, kind in self.others()]
        best = None
        for i, (a, b) in enumerate(((1, 1), (1, -1), (-1, 1), (-1, -1))):
            mx, my = self.on_screen(x + (self.HX - r) * across * a, y + (self.HY - r) * down * b,
                                    self.HX, self.HY)
            box = mx - self.HX, my - self.HY, mx + self.HX, my + self.HY
            # From some places it cannot grow that way and still cover its disc.
            if abs(mx - x) > self.HX - r + 1 or abs(my - y) > self.HY - r + 1:
                continue
            cost = sum(shared(box, b) * weight for b, weight in taken)
            if best is None or cost < best[0] - 1:
                best = cost, (mx, my)
        return best[1] if best else self.on_screen(x, y, self.HX, self.HY)

    # -- the others ----------------------------------------------------------

    def others(self):
        """The other widgets on the screen, as (window, box, kind): a "disc" can give
        way, a "list" is open, and the "ring" stays where it is put."""
        out = []
        for name in FAMILY:
            hwnd = desk.FindWindowExW(None, None, name, None)
            while hwnd:
                if hwnd != self.hwnd and desk.GetPropW(hwnd, "GlassKin") == self.kin:
                    box = desk.GetPropW(hwnd, "GlassShape")
                    if box:
                        out.append((hwnd, unpacked(box),
                                    "list" if desk.GetPropW(hwnd, "GlassOpen") else "disc"))
                hwnd = desk.FindWindowExW(None, hwnd, name, None)
        ring, box = desk.FindWindowW("FluentStatusRing", None), (ctypes.c_long * 4)()
        if ring and desk.GetWindowRect(ring, box):
            x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            r = (box[2] - box[0]) / 2 / 1.42        # the rest is room for its shadow
            out.append((ring, (x - r, y - r, x + r, y + r), "ring"))
        return out

    def announce(self):
        """Let the others know where this one is, or will be in a moment."""
        x, y, w, h = self.shape()
        now = packed((x - w, y - h, x + w, y + h)), int(self.opened)
        if now == self.told:
            return
        self.told = now
        desk.SetPropW(self.hwnd, "GlassShape", now[0])
        desk.SetPropW(self.hwnd, "GlassOpen", now[1] or None)
        for hwnd, _, _ in self.others():
            desk.PostMessageW(hwnd, self.ping, 0, 0)

    told = ping = None

    def give_way(self):
        """Another widget opened, closed or moved. A disc that is under one makes room
        for it, and goes home when it can."""
        if self.opened or self.pressed or self.closing:
            return
        rest, r, gap = self.rest or self.home, self.r0, 10 * self.dpr
        others = self.others()
        lists = [box for _, box, kind in others if kind == "list"]
        meets = lambda x, y, boxes, g: any(
            shared((x - r - g, y - r - g, x + r + g, y + r + g), b) for b in boxes)
        if not meets(*rest, lists, 0):
            if self.rest and not self.gliding:      # its place is free again
                if time.perf_counter() >= self.back_at > 0:
                    self.glide(rest)
                elif not self.back_at:
                    self.back_at = time.perf_counter() + 0.30
            return
        if not meets(*self.home, lists, 0):
            return                                  # out of the way already
        places = []
        for left, top, right, bottom in lists:
            xs, ys = (left - gap - r, right + gap + r), (top - gap - r, bottom + gap + r)
            along = lambda at, a, b: [at] + [v for k in (1, 2, 3) for v in (at - 2 * k * r, at + 2 * k * r)] \
                + [a + r, b - r]
            places += [(x, y) for x in xs for y in along(rest[1], top, bottom)]
            places += [(x, y) for y in ys for x in along(rest[0], left, right)]
        taken = [box for _, box, _ in others]
        free = [p for p in {self.on_screen(*p) for p in places} if not meets(*p, taken, 4 * self.dpr)]
        if free:
            self.rest = rest
            self.glide(min(free, key=lambda p: math.dist(p, self.home)))

    def glide(self, to):
        self.gx.jump(self.home[0])
        self.gy.jump(self.home[1])
        self.gx.to, self.gy.to = map(float, to)
        self.gliding, self.back_at, self.open_at = True, 0.0, 0.0

    def go_along(self, dt):
        """One step of a glide: everything moves together, stretched a little by it."""
        was = self.gx.x, self.gy.x
        self.gx.step(dt)
        self.gy.step(dt)
        dx, dy = self.gx.x - was[0], self.gy.x - was[1]
        self.home, self.spot, self.anchor = (
            (x + dx, y + dy) for x, y in (self.home, self.spot, self.anchor))
        for spring, by in ((self.px, dx), (self.py, dy)):
            spring.x += by
            spring.to += by
        gain = 0.000062 / self.dpr
        self.sx.to, self.sy.to = (clamp(v * gain, -0.12, 0.12) for v in (self.gx.v, self.gy.v))
        if not self.gx.v and not self.gy.v:
            self.settle_down()

    def settle_down(self):
        """The glide is over, or something more important came up."""
        self.gliding, self.sx.to, self.sy.to = False, 0.0, 0.0
        was = [round(s - h) for s, h in zip(self.spot, self.home)]
        self.home = tuple(map(round, self.home))
        if self.home == self.rest:
            self.rest = None
        self.spot = self.beside_home()
        self.aim(jump=not self.opened)
        if [s - h for s, h in zip(self.spot, self.home)] != was:
            self.layout()
        else:
            self.anchor = tuple(map(round, self.anchor))

    def layout(self, scale=None):
        """Bitmaps for a given size of list; the only place they are replaced.

        The window has room for the disc, the list and everything the glass flows
        through in between, and it stays still meanwhile. Windows can show a window's
        new place or size and its new picture a frame apart, and that would flicker."""
        self.drop_surfaces()
        self.measure()
        now = self.px.x, self.py.x, self.hx.x, self.hy.x
        ends = (*self.home, self.r0, self.r0), self.widest()
        self.R = max(*self.widest()[2:], self.r0, self.hx.x, self.hy.x)
        self.anchor, half = self.around(*ends, now)
        self.loose = half > self.around(*ends)[1] + 1
        self.margin = math.ceil(max(14 * self.dpr, self.r0 * 0.42))
        self.inner = 2 * math.ceil(self.R)
        self.W = 2 * (math.ceil(half) + self.margin)
        self.C = self.W / 2.0
        self.ink = Surface(wide(self.inner), self.inner)
        text.SetTextRenderingHint(self.ink.g, 4)
        self.surfaces = [self.ink]
        self.glass.unit, self.glass.size = self.r0, None
        self.covered, self.dirty = None, True

    @staticmethod
    def around(*shapes):
        """The middle, in whole pixels, and half the side of a square that holds
        every (x, y, half width, half height)."""
        out = []
        for i in (0, 1):
            low, high = (min(s[i] - s[i + 2] for s in shapes), max(s[i] + s[i + 2] for s in shapes))
            middle = round((low + high) / 2)
            out.append((middle, max(high - middle, middle - low)))
        return (out[0][0], out[1][0]), max(out[0][1], out[1][1])

    def aim(self, jump=False):
        """Send the glass to the shape and place it should have."""
        for spring, to in zip((self.px, self.py, self.hx, self.hy), self.shape()):
            if jump:
                spring.jump(to)
            else:
                spring.to = float(to)
        self.announce()

    def refit(self):
        """The list or its size changed."""
        self.measure()
        self.spot = self.beside_home()
        self.layout()
        if self.opened:
            self.unfurled = min(self.unfurled, time.perf_counter() - 1)
        self.aim()

    def keep_on_screen(self, jump=False):
        """The screens changed: be where one is, at once."""
        self.measure()
        self.home, self.rest, self.gliding = self.on_screen(*(self.rest or self.home)), None, False
        self.spot = self.beside_home()
        self.aim(jump=True)
        self.layout()

    def unfurl(self):
        self.open_at = self.shut_at = 0.0
        if self.opened or self.closing:
            return
        if self.gliding:
            self.settle_down()
        self.look_round()
        self.opened = True
        user.SetWindowPos(self.hwnd, None, 0, 0, 0, 0, 0x13)    # over the other widgets
        for s, response, damping in ((self.px, 0.34, 0.78), (self.hx, 0.34, 0.78),
                                     (self.py, 0.42, 0.76), (self.hy, 0.42, 0.76),
                                     (self.open, 0.46, 1.0)):
            s.tune(response, damping)
        self.unfurled = time.perf_counter()
        self.open.to, self.pop.to = 1.0, 1.0
        self.aim()
        self.sweep()

    def look_round(self):
        """The others may have moved since: is this still the best way to open?"""
        spot = self.beside_home()
        if spot != self.spot:
            self.spot = spot
            self.layout()

    def furl(self):
        self.open_at = self.shut_at = 0.0
        if not self.opened or self.pinned:
            return
        self.opened = False
        for s in (self.px, self.hx, self.py, self.hy):
            s.tune(0.32, 0.84)
        self.open.tune(0.26, 1.0)
        self.open.to = self.lit.to = 0.0
        self.row = None
        self.pop.v += 0.8
        self.light.v -= 4.0
        self.aim()
        self.back_at = time.perf_counter() + 0.45   # is it in the way of another now?

    def linger(self, long=SHUT_S):
        """Close in a while, unless something keeps it open."""
        if self.opened and not self.pinned:
            self.shut_at = time.perf_counter() + long

    # -- backdrop ------------------------------------------------------------

    def chip(self, now, monitor):
        """As the ring does, but only a finished frame (see render) shortens the wait
        before the next try. A chip that starts and then fails would hold things up."""
        if now < self.gpu_due:
            return False
        try:
            self.glass.open(monitor, self.W, self.R, self.inner)
            return True
        except GpuError:
            self.no_chip(now)
            return False

    def corner(self):
        """The window's top left. The glass comes down into place as it arrives."""
        x, y = self.anchor
        return round(x - self.C), round(y - (1.0 - self.fold.x) * self.r0 * 0.55 - self.C)

    def off(self):
        """How far the glass is from the middle of its window."""
        return self.px.x - self.anchor[0], self.py.x - self.anchor[1]

    def look_behind(self, now, active):
        """As the ring does, but it keeps an eye on the whole stretch it may open over:
        asking Windows for more in mid-flow would cost a few frames."""
        if now < self.look_due and not active:
            return False
        monitor, bounds = monitor_of(self.px.x, self.py.x)
        if not self.chip(now, monitor):
            self.look_due = now + 0.25
            return False
        glass = self.glass
        if not self.excluded:
            self.look_due = now + 5.0
            new = self.paper.load(bounds[2] - bounds[0], bounds[3] - bounds[1])
            if self.paper.pic and (new or not glass.ready or glass.area != bounds):
                glass.hang(self.paper.pic, bounds)
                return True
            return False
        if self.pressed and self.moved or self.gliding:
            self.roam = now + 1.0
        need = bounds
        if now > self.roam:
            (x, y), (sx, sy, sw, sh) = self.home, self.widest()
            r, wide_r = 1.6 * self.r0, 1.55 * max(sw, sh)
            need = (max(bounds[0], math.floor(min(x - r, sx - wide_r))),
                    max(bounds[1], math.floor(min(y - 1.6 * r, sy - wide_r))),
                    min(bounds[2], math.ceil(max(x + r, sx + wide_r))),
                    min(bounds[3], math.ceil(max(y + r, sy + wide_r))))
        x, y = (v + self.C + o for v, o in zip(self.corner(), self.off()))
        around = lambda r: tuple(map(round, (x - r, y - r, x + r, y + r)))
        new = glass.look(bounds, need, around(1.3 * self.R), now)
        quick, slow = (0.066, 0.2) if self.saver else (0.0, 0.05)
        if new is None:
            quick, slow = 0.08, 0.5
            if base.desktop_available():
                new = glass.snap(bounds, around(1.5 * self.R))
                self.synced = True
        self.look_gap = quick if new else min(slow, max(0.012, self.look_gap * 1.3))
        self.look_due = now + self.look_gap
        return bool(new)

    # -- frame ---------------------------------------------------------------

    def step(self):
        now = time.perf_counter()
        dt = min(now - self.last, 1 / 30)
        self.last = now
        self.synced = False
        if self.pressed and self.moved:
            was = self.px.x, self.py.x
            self.follow(dt)
            dx, dy = self.px.x - was[0], self.py.x - was[1]
            self.home, self.spot, self.anchor = (
                (x + dx, y + dy) for x, y in (self.home, self.spot, self.anchor))
        if self.gliding:
            self.go_along(dt)
        while self.news:
            self.hear(*self.news.pop(0))
        if self.open_at and now >= self.open_at and not self.pressed:
            self.unfurl()
        if self.hold_at and now >= self.hold_at:
            self.lift()
        if self.lifted:
            self.guide()
        busy = self.hover and not self.wary or self.pressed or self.carried or self.held
        if self.shut_at and now >= self.shut_at and not busy:
            self.furl()
        if self.back_at and now >= self.back_at:
            if (self.opened or self.pressed or self.carried or self.hover
                    or desk.GetAsyncKeyState(1) & 0x8000):
                self.back_at = now + 0.30           # not from under a hand, or a dragged file
            else:
                self.give_way()
                if now >= self.back_at:
                    self.back_at = 0.0
        if self.failed[0] and now >= self.failed[1]:
            self.failed, self.dirty = (None, 0.0), True

        self.aim_light()
        active = False
        for s in self.springs:
            active |= s.step(dt)
        for s in self.inks + self.slots:
            self.dirty |= s.step(dt)
        if self.raised and not self.lifted and self.loft.x == 0.0:
            self.raised = None                      # it has settled back in
        if self.closing and self.fold.x < 0.06:
            user.DestroyWindow(self.hwnd)
            return 0.0
        if self.loose and not (self.hx.v or self.hy.v or self.px.v or self.py.v):
            self.layout()                           # settled: no larger than it need be
        active |= (now - self.swept < SWEEP_S or now - self.rippled < 1.2 or self.dirty
                   or self.gliding)
        if now >= self.saver_due and not active:
            self.saver, self.saver_due = read_power()[1], now + 5.0

        new = self.look_behind(now, active)
        self.aim_tone()
        if self.tone.step(dt):
            self.dirty = active = True
        if active or self.dirty or new:
            self.render(now, only_behind=not (active or self.dirty))
        if self.save_at and now >= self.save_at:
            self.save_cfg()
        if active or self.dirty or self.pressed and self.moved:
            return 0.0
        if new and not self.look_gap:
            return 0.0
        times = [t for t in (self.look_due, self.open_at, self.hold_at, self.save_at,
                             self.failed[1], self.back_at,
                             0.0 if busy else self.shut_at) if t]
        return max(0.002, min(times + [now + 1.0]) - time.perf_counter())

    def deform(self):
        """The 2x2 that swells and stretches the glass. A list only gives a little,
        so that its names stay readable while it is dragged."""
        f, o = self.fold.x, clamp(self.open.x)
        k, give = self.pop.x, lerp(1.0, 0.22, o)
        sx, sy = self.sx.x * give, self.sy.x * give
        pull = math.hypot(sx, sy)
        a = d = k
        b = 0.0
        if pull > 1e-4:
            along = 1.0 + min(0.16, pull)
            across = 1.0 / along
            c, s = sx / pull, sy / pull
            a, d = k * (along * c * c + across * s * s), k * (along * s * s + across * c * c)
            b = k * (along - across) * c * s
        a, b, d = a * lerp(0.90, 1.0, f), b * lerp(0.90, 1.0, f), d * lerp(1.12, 1.0, f)
        # Never spill past the window, whatever the springs add up to.
        (x, y), w, h, room = self.off(), self.hx.x, self.hy.x, self.C - 1
        most = max(1.0, (abs(a) * w + abs(b) * h) / max(1.0, room - abs(x)),
                   (abs(b) * w + abs(d) * h) / max(1.0, room - abs(y)))
        return a / most, b / most, d / most

    def outline(self):
        """Half the width and height at this moment, and how round the corners are."""
        w, h = max(8.0, self.hx.x), max(8.0, self.hy.x)
        return w, h, min(w, h, lerp(self.r0, max(24 * self.u, 0.5 * self.r0), clamp(self.open.x)))

    def render(self, now, only_behind=False):
        ink, c, t = None, self.C, self.tone.x
        if self.dirty:
            self.dirty, ink = False, self.ink
            gp.ResetWorldTransform(ink.g)
            gp.GraphicsClear(ink.g, 0)
            gp.SetMatrixElements(self.world, 1, 0, 0, 1, self.inner / 2, self.inner / 2)
            gp.SetWorldTransform(ink.g, self.world)
            self.draw_content(ink.g, now, t)
        a, b, d = self.deform()
        if not self.chip(now, monitor_of(self.px.x, self.py.x)[0]):
            return self.plain(a, b, d)
        glass, at, R, o = self.glass, self.corner(), self.r0, clamp(self.open.x)
        x, y = off = self.off()
        spot = at[0] + c + x, at[1] + c + y
        glass.values[52:54] = off
        glass.values[56:64] = (*[v / R for v in self.pane],
                               self.loft.x if self.raised else 0.0, 11 * self.u / R,
                               self.stir, 0.0)
        pull = math.hypot(self.sx.x, self.sy.x)
        trail = clamp(pull * 3.8, 0.0, 0.58) * (1 - smooth(o * 3))
        w, h, more = self.hx.x, self.hy.x, 1.4 * self.margin + trail * R
        glass.only(c + x, c + y, abs(a) * w + abs(b) * h + more, abs(b) * w + abs(d) * h + more)
        det = (a * d - b * b) * R
        k = -trail / max(pull, 1e-6)
        fight = lerp(glass.lum, 1.0 - glass.lum, t)
        p = (now - self.swept) / SWEEP_S
        front, force = lerp(-1.5, 1.7, 1 - (1 - clamp(p)) ** 1.8), 0.0
        if p < 1.0:
            force = 0.85 * smooth(p / 0.15) * (1 - smooth((p - 0.65) / 0.35))
        fold, coming = self.fold.x, self.fold.x < 0.999 or self.fold.v != 0.0
        if coming:
            front, force = lerp(-1.6, 1.8, fold), 1 - smooth((fold - 0.8) / 0.2)
        age = now - self.rippled
        energy = clamp(abs(self.light.v) * 0.10 + pull * 4)
        # Names need a calmer background than an icon does.
        shade = lerp(0.14, 0.34, o) + lerp(0.42, 0.40, o) * clamp(fight)
        w, h, corner = self.outline()
        try:
            new = glass.draw(
                ink or (None if glass.inked else self.ink),
                spot, spot != self.seen_at,
                (a * R, b * R, b * R, d * R, d / det, -b / det, -b / det, a / det), self.dpr,
                (self.sx.x * k, self.sy.x * k, 0.84 - 0.34 * trail, 0.75 * trail,
                 *[v / 255 for v in mix(*TINT, t)], shade,
                 math.cos(self.light.x), math.sin(self.light.x), energy, float(glass.ready),
                 self.trail[0] / R, self.trail[1] / R, clamp(self.glow.x),
                 age if age < 1.2 else -1.0,
                 self.inner, 0.0, t, 0.0,
                 front, force, float(coming), clamp((1 - fold) * 5, 0, 5),
                 clamp(fold * 5), w / R, h / R, corner / R), only_behind)
            self.seen_at = spot
            if not new:
                self.look_gap = 0.016
                self.look_due = now + 0.016
                return
            self.present(at)
            self.gpu_wait = 0.0
        except GpuError:
            self.no_chip(now)
            return self.plain(a, b, d)

    def plain(self, a, b, d):
        """Without the graphics chip: the same list on a flat plate."""
        if not self.frame:
            self.frame = Surface(wide(self.W), self.W, dc=True)
            self.surfaces.append(self.frame)
        g, c = self.frame.g, self.C
        gp.ResetWorldTransform(g)
        gp.GraphicsClear(g, 0)
        x, y = self.off()
        gp.SetMatrixElements(self.world, a, b, b, d, c + x, c + y)
        gp.SetWorldTransform(g, self.world)
        w, h, corner = self.outline()
        self.box(-w, -h, 2 * w, 2 * h, corner)
        gp.SetSolidFillColor(self.brush, argb(mix(*TINT, self.tone.x), 0.90))
        gp.FillPath(g, self.brush, self.path)
        n = self.inner
        self.frame.paint(self.ink, (-n / 2, -n / 2, n, n), (0, 0, n, n), over=True)
        self.seen_at = self.covered = None
        self.hand_over(self.frame, clamp(self.fold.x * 5))

    def present(self, at):
        """Show the glass and move the window in the same breath. What the mouse feels
        is a shape too faint to see, as big as the disc or the list will be."""
        x, y, w, h = self.shape()
        x, y = self.C + x - self.anchor[0], self.C + y - self.anchor[1]
        key = self.W, self.opened, w, h, round(x), round(y)
        if self.covered == key:
            self.glass.show()
            if at != self.placed:
                user.SetWindowPos(self.hwnd, None, *at, 0, 0, 0x1 | 0x4 | 0x10 | 0x100 | 0x400)
                self.placed = at
            return
        if self.frame:
            self.surfaces.remove(self.frame)
            self.frame.close()
            self.frame = None
        felt = Surface(wide(self.W), self.W, dc=True)
        gp.GraphicsClear(felt.g, 0)
        self.box(x - w, y - h, 2 * w, 2 * h, 24 * self.u if self.opened else w)
        gp.SetSolidFillColor(self.brush, 0x01000000)
        gp.FillPath(felt.g, self.brush, self.path)
        resized = self.covered is None
        if resized:
            # A new size and its picture have to land on the same refresh.
            self.glass.flush()
            dwm.DwmFlush()
        self.glass.show()
        self.hand_over(felt)
        felt.close()
        self.covered = key

    # -- contents ------------------------------------------------------------

    def box(self, x, y, w, h, r):
        """A box with round corners, as the current path."""
        r = max(0.1, min(r, w / 2, h / 2))
        gp.ResetPath(self.path)
        for cx, cy, turn in ((x + w - 2 * r, y, 270), (x + w - 2 * r, y + h - 2 * r, 0),
                             (x, y + h - 2 * r, 90), (x, y, 180)):
            gp.AddPathArc(self.path, cx, cy, 2 * r, 2 * r, turn, 90)
        gp.ClosePathFigure(self.path)

    def tabbed(self, x, y, w, h):
        """A folder's outline: a box with a tab at the top left."""
        r, step, tab = 0.13 * h, 0.17 * h, 0.44 * w
        add = lambda cx, cy, r, start, sweep: gp.AddPathArc(
            self.path, cx - r, cy - r, 2 * r, 2 * r, start, sweep)
        gp.ResetPath(self.path)
        add(x + r, y + r, r, 180, 90)
        add(x + tab - r, y + r, r, 270, 45)
        add(x + tab + 0.62 * r, y + step - r, r, 135, -45)
        add(x + w - r, y + step + r, r, 270, 90)
        add(x + w - r, y + h - r, r, 0, 90)
        add(x + r, y + h - r, r, 90, 90)
        gp.ClosePathFigure(self.path)

    def fill(self, g, colour, alpha=1.0):
        gp.SetSolidFillColor(self.brush, argb(colour, alpha))
        gp.FillPath(g, self.brush, self.path)

    def stroke(self, g, colour, width, alpha=1.0):
        gp.SetPenColor(self.pen, argb(colour, alpha))
        gp.SetPenWidth(self.pen, width)
        gp.DrawPath(g, self.pen, self.path)

    def write(self, g, words, x, y, w, h, colour, alpha=1.0):
        gp.SetSolidFillColor(self.brush, argb(colour, alpha))
        text.DrawString(g, words, -1, self.fonts[0], (F * 4)(x, y, w, h), self.line, self.brush)

    def draw_content(self, g, now, t):
        o, ink = clamp(self.open.x), mix(*INK, t)
        here = 1 - smooth(o / 0.30)
        if here > 0.004:
            self.draw_mark(g, ink, here, 1 + 0.25 * smooth(o / 0.30))
        if o <= 0.05:
            return
        # The names ride along with the top left corner while the glass flows, and
        # fade out before an edge can reach them.
        u, tall, low = self.u, self.tall, self.hy.x
        left, top, width = -self.hx.x, self.head - low, 2 * self.HX
        fits = smooth((self.hx.x / self.HX - 0.62) / 0.33)
        self.box(-15 * u, 6.2 * u - low, 30 * u, 3.6 * u, 1.8 * u)      # the handle
        self.fill(g, ink, 0.24 * fits * smooth((o - 0.3) / 0.5))
        if self.lit.x > 0.004:
            pad = 7 * u
            self.box(left + pad, top + self.bar.x * tall + 1 * u, width - 2 * pad,
                     tall - 2 * u, 11 * u)
            self.fill(g, ink, lerp(0.13, 0.10, t) * self.lit.x * fits)
        above = None
        for i in range(self.rows()):
            show = fits * smooth((o - 0.22 - 0.5 * i / (i + 9)) / 0.46)
            last = i == len(self.folders)
            y = top + (i if last else self.slots[i].x) * tall
            show *= smooth((low - y - 0.72 * tall) / (0.28 * tall + self.edge * 0.9))
            if show <= 0.004:
                continue
            y -= (1 - show) * 5 * u
            if last:
                self.draw_plus(g, ink, left + 26.5 * u, y + tall / 2,
                               (0.95 if self.carried else 0.60) * show)
                self.write(g, self.adding(), left + 41 * u, y, width - 52 * u, tall, ink,
                           (1.0 if self.carried else 0.66) * show)
            elif self.folders[i] is self.raised:
                above = i, y, show                  # over the others, so after them
            else:
                near = clamp(1 - 1.6 * abs(self.bar.x - self.slots[i].x)) * self.lit.x
                self.draw_row(g, i, left, y, width, ink, t, show, 0.50 * near)
        if above:
            i, y, show = above
            up, x = self.loft.x, left + self.HX + self.sway.x
            y += tall / 2 - 1.5 * u * up
            k = 1 + 0.035 * up
            self.pane = x, y, (self.HX - 7 * u) * k, (tall / 2 - u) * k
            gp.SetMatrixElements(self.world, k, 0, 0, k, self.inner / 2 + x, self.inner / 2 + y)
            gp.SetWorldTransform(g, self.world)
            self.box(7 * u - self.HX, u - tall / 2, width - 14 * u, tall - 2 * u, 11 * u)
            gp.SetCompositingMode(g, 1)             # it covers the names it passes over
            self.fill(g, ink, 0.0 if self.glass.dev else 0.16 * clamp(up))
            gp.SetCompositingMode(g, 0)
            self.draw_row(g, i, -self.HX, -tall / 2, width, ink, t, show, 0.50 + 0.35 * clamp(up))
            gp.SetMatrixElements(self.world, 1, 0, 0, 1, self.inner / 2, self.inner / 2)
            gp.SetWorldTransform(g, self.world)

    def draw_row(self, g, i, left, y, width, ink, t, show, grip):
        f, u, tall = self.folders[i], self.u, self.tall
        hue, mid = mix(*HUES[f.get("hue", 0) % len(HUES)], t), y + tall / 2
        if f is self.sent:
            show *= 0.45
        if f.get("file"):
            self.draw_page(g, hue, left + 20 * u, mid - 8 * u, show)
        else:
            self.draw_folder(g, hue, left + 18 * u, mid - 7 * u, 17 * u, 14 * u, show)
        gone = self.failed[0] == f["path"]
        self.write(g, "Can\u2019t find it" if gone else self.names[i], left + 41 * u, y,
                   width - 72 * u, tall, mix(*RED, t) if gone else ink, show)
        if grip > 0.004:
            x = left + width - 27 * u
            for dy in (-3.4 * u, 0, 3.4 * u):
                self.box(x, mid + dy - 0.75 * u, 10.5 * u, 1.5 * u, 0.75 * u)
                self.fill(g, ink, grip * show)

    def draw_mark(self, g, ink, alpha, grown):
        """The folder on the closed disc, in the ring's own line style."""
        r = self.r0 * grown
        w, h, pen = 0.86 * r, 0.68 * r, max(1.6 * self.dpr, 0.072 * r)
        self.tabbed(-w / 2, -h / 2 - 0.01 * r, w, h)
        self.fill(g, ink, 0.14 * alpha)
        self.stroke(g, ink, pen, alpha)
        gp.ResetPath(self.path)
        y = -h / 2 + 0.40 * h
        gp.AddPathBeziers(self.path, (F * 8)(*base.l8(-w / 2 + pen, y, w / 2 - pen, y)), 4)
        self.stroke(g, ink, pen * 0.8, 0.55 * alpha)

    def draw_folder(self, g, hue, x, y, w, h, alpha):
        self.tabbed(x, y, w, h)
        self.fill(g, hue, 0.52 * alpha)
        self.box(x, y + 0.34 * h, w, 0.66 * h, 0.15 * h)
        self.fill(g, hue, alpha)

    def draw_page(self, g, hue, x, y, alpha):
        u = self.u
        self.box(x, y, 13 * u, 16 * u, 2.6 * u)
        self.fill(g, hue, 0.52 * alpha)
        for i, long in enumerate((7, 7, 4.5)):
            self.box(x + 3 * u, y + (4 + 3.4 * i) * u, long * u, 1.5 * u, 0.7 * u)
            self.fill(g, hue, alpha)

    def draw_plus(self, g, ink, x, y, alpha):
        u = self.u
        for dx, dy in ((5.2 * u, 0), (0, 5.2 * u)):
            gp.ResetPath(self.path)
            gp.AddPathBeziers(self.path, (F * 8)(*base.l8(x - dx, y - dy, x + dx, y + dy)), 4)
            self.stroke(g, ink, 1.7 * u, alpha)

    # -- folders -------------------------------------------------------------

    def add(self, paths):
        """Put folders or files on the list. Nothing happens to them themselves."""
        known = {f["path"].lower().rstrip("\\/") for f in self.folders}
        before = len(self.folders)
        for path in paths:
            low = path.lower().rstrip("\\/")
            if low in known or len(self.folders) >= MOST:
                continue
            known.add(low)
            used = [f.get("hue", 0) for f in self.folders]
            hue = min(range(len(HUES)), key=lambda h: (used.count(h), h))
            entry = {"path": path, "hue": hue}
            if not os.path.isdir(path):
                entry["file"] = True
            self.folders.append(entry)
        if len(self.folders) > before:
            self.save_cfg()
            self.pop.v += 0.9
        elif paths:
            self.sx.v += 1.2                        # already there, or full: a shake
        self.refit()
        self.unfurl()
        if not self.hover:
            self.linger(1.8)

    def remove(self, i):
        del self.folders[i], self.slots[i]
        self.save_cfg()
        self.refit()

    def move(self, i, by):
        """One row to another place; the rows between make way."""
        for rows in (self.folders, self.slots):
            rows.insert(i + by, rows.pop(i))
        self.names, self.dirty = self.labels(), True
        self.line_up()
        if by:                                      # saved once all is still again
            self.save_at = time.perf_counter() + 0.6

    def line_up(self):
        """Send every row to its place, around a gap if one is out of it."""
        while len(self.slots) < len(self.folders):
            self.slots.append(Spring(len(self.slots), 0.30, 0.80, 0.002))
        out = self.where() if self.lifted else MOST
        for i, slot in enumerate(self.slots):
            if i != out:
                k = i - (i > out)
                slot.to = float(k + (self.lifted and k >= self.gap))

    def where(self):
        """The loose row's place in the list."""
        return next(i for i, f in enumerate(self.folders) if f is self.raised)

    def lift(self):
        """Held long enough: the ripple is running, and now the row comes loose."""
        i, self.hold_at = self.press_row, 0.0
        self.raised, self.lifted, self.gap, self.reach = self.folders[i], True, i, None
        self.held_by = (self.press_at[1] - self.py.to + self.HY - self.head) / self.tall - i
        self.slots[i].tune(0.07, 1.0)               # it keeps to the finger
        self.loft.to, self.glow.to = 1.0, 0.35
        self.loft.v += 3.0
        self.light.v += 2.5
        self.point(None)
        self.errand("reach", os.path.exists, self.raised["path"])

    def guide(self):
        """The loose row follows the pointer; the others make room where it is."""
        x, y = cursor()
        last = len(self.folders) - 1
        at = (y - self.py.to + self.HY - self.head) / self.tall - self.held_by
        at = clamp(at, -0.3, last + 0.3)
        self.slots[self.where()].to = at
        self.sway.to = clamp((x - self.press_at[0]) * 0.2, -9 * self.u, 9 * self.u)
        if abs(at - self.gap) > 0.58:
            self.gap = int(clamp(round(at), 0, last))
            self.line_up()

    def put_down(self, keep=True):
        """The loose row settles in where the gap is, or goes back to where it was."""
        i = self.where()
        self.slots[i].tune(0.30, 0.80)
        self.lifted = False
        self.loft.to = self.sway.to = self.glow.to = 0.0
        self.move(i, self.gap - i if keep else 0)

    def send_out(self):
        """The row has left the glass. From here Windows carries it, as it would from a
        folder's window. A copy is all that is on offer, so the original always stays."""
        if self.reach is None:
            return                                  # not known yet whether it is there
        entry = self.raised
        self.pressed = False
        user.ReleaseCapture()
        self.put_down(keep=False)
        self.pop.to = 1.0
        data = parcel(entry["path"]) if self.reach else None
        if not data:
            self.fail(entry["path"])
            return
        self.sent, self.landing.shut, self.hover = entry, True, False
        self.linger()                               # out of the way of what is below it
        try:
            user.SetTimer(self.hwnd, 1, 16, None)   # Windows runs its own loop meanwhile
            shell.SHDoDragDrop(self.hwnd, data, None, 1, byref(U()))
        finally:
            user.KillTimer(self.hwnd, 1)
            release(data)
            self.sent, self.landing.shut, self.dirty = None, False, True

    def copy(self, path):
        """Onto the clipboard, to be pasted in a folder or an email."""
        data = parcel(path)
        if data:
            drag.OleSetClipboard(data)
            drag.OleFlushClipboard()                # it lasts even if the widget closes
            release(data)
            self.pop.v += 0.5

    def carry(self, on):
        """Something is being dragged over the widget, or no longer is."""
        self.carried, self.dirty = on, True
        self.glow.to = 1.0 if on else 0.0
        self.trail = (0.0, 0.0)
        if on:
            self.unfurl()
            self.point(len(self.folders) if len(self.folders) < MOST else None)
        else:
            self.point(None)
            self.linger()

    def errand(self, what, work, *args):
        """Something that may take its time, off the thread that draws."""
        def run():
            try:
                out = work(*args)
            except (OSError, ValueError):
                out = None
            self.news.append((what, args, out))
            desk.PostMessageW(self.hwnd, NEWS, 0, 0)
        desk.AllowSetForegroundWindow(0xFFFFFFFF)   # what opens may come to the front
        threading.Thread(target=run, daemon=True).start()

    def hear(self, what, args, out):
        if what == "pick":
            self.picking = False
            if out:
                self.add(out)
        elif what == "reach":
            if self.raised and self.raised["path"] == args[0]:
                self.reach = bool(out)
        elif not out:
            self.fail(args[0])
        elif what == "copy":
            self.copy(args[0])

    def fail(self, path):
        """Say on its row that something is not where it was."""
        self.failed, self.dirty = (path, time.perf_counter() + 2.2), True
        self.sx.v += 1.2
        self.unfurl()
        self.linger(2.2)

    def choose(self, i):
        """A row was clicked."""
        if i < len(self.folders):
            self.errand("open", launch, self.folders[i]["path"])
        elif not self.picking:
            what = self.which()
            if not what:
                return
            self.picking = True
            self.errand("pick", ask_for, what)
        self.wary = not self.pinned                 # stay shut until the pointer has left
        self.hover = False
        self.linger(0.16)

    def which(self):
        """Windows can offer folders or files to pick from, but not both together."""
        n = self.ask([(1, 0, "Folders\u2026"), (2, 0, "Files\u2026")])
        return (None, "folders", "files")[n]

    # -- input ---------------------------------------------------------------

    def inside(self, x, y):
        mx, my, w, h = self.shape()
        if self.opened:
            return abs(x - mx) <= w and abs(y - my) <= h
        return math.hypot(x - mx, y - my) <= w

    def row_at(self, x, y):
        if not self.opened or not self.inside(x, y):
            return None
        i = math.floor((y - self.py.to + self.HY - self.head) / self.tall)
        return i if 0 <= i < self.rows() else None

    def point(self, row):
        """Glide the highlight to a row, or let it fade."""
        if row == self.row:
            return
        if row is not None:
            if self.lit.x < 0.05:
                self.bar.jump(row)
            self.bar.to = float(row)
        self.lit.to = 0.0 if row is None else 1.0
        self.row = row

    def hovered(self):
        x, y = cursor()
        if not self.hover:
            self.hover = True
            user.TrackMouseEvent(byref(base.TRACKMOUSE(ctypes.sizeof(base.TRACKMOUSE), 2,
                                                       self.hwnd, 0)))
        if self.pressed:
            if self.lifted:
                gap = 10 * self.dpr
                if (abs(x - self.px.to) > self.HX + gap or abs(y - self.py.to) > self.HY + gap):
                    self.send_out()
            elif not self.moved and (abs(x - self.press_at[0]) + abs(y - self.press_at[1])
                                     > 5 * self.dpr):
                if self.hold_at:
                    self.lift()                     # dragged: no need to hold it as well
                else:
                    self.moved = True
                    self.point(None)
            return
        if self.opened:
            self.shut_at = 0.0 if not self.wary else self.shut_at
            self.point(self.row_at(x, y))
        elif not self.wary and not self.open_at and self.inside(x, y):
            self.look_round()
            self.open_at = time.perf_counter() + OPEN_S
            self.pop.to = 1.03

    def left(self):
        self.hover = self.wary = False
        self.open_at = 0.0
        if not self.pressed:
            self.pop.to = 1.0
            self.point(None)
            self.linger()

    def press(self):
        x, y = cursor()
        if not self.inside(x, y) or self.closing:
            return
        if self.gliding:
            self.settle_down()
        self.pressed, self.moved, self.open_at = True, False, 0.0
        self.press_at, self.press_row, now = (x, y), self.row_at(x, y), time.perf_counter()
        self.stir = 0.0
        if now - self.unfurled < 0.25:
            self.press_row = None                   # just opening: it is still the disc
        elif self.press_row is not None and self.press_row < len(self.folders):
            on_grip = x > self.px.to + self.HX - 36 * self.u
            self.hold_at, self.stir = now + (GRIP_S if on_grip else HOLD_S), 1.0
        self.grip = self.trail = (x - self.px.x, y - self.py.x)
        if not Spring.instant:
            self.rippled = time.perf_counter()
        self.pop.to = 1.0 + 0.055 * self.r0 / max(self.hx.x, self.hy.x)
        self.glow.to = 1.0
        user.SetCapture(self.hwnd)

    def let_go(self, click):
        if not self.pressed:
            return
        self.pressed, self.hold_at = False, 0.0
        user.ReleaseCapture()
        self.sx.to = self.sy.to = self.glow.to = 0.0
        self.pop.to = 1.0
        if self.lifted:
            self.put_down(keep=click)
            self.point(self.row_at(*cursor()))
        elif self.moved:
            self.wary = not self.opened             # put down: do not spring open now
            self.rest = None                        # and this is its place from now on
            self.drop_here()
        elif click and not self.opened:
            self.wary = False
            self.unfurl()
        elif click:
            i = self.row_at(*cursor())
            if i is not None and i == self.press_row:
                self.choose(i)

    def drop_here(self):
        """Let go after a drag: stay put, as long as that is on the screen."""
        was = self.home, self.spot
        self.home = self.on_screen(*self.home)
        self.spot = (self.on_screen(*self.spot, self.HX, self.HY) if self.opened
                     else self.beside_home())
        self.aim()
        if (self.home, self.spot) != was:
            self.layout()                           # it opens the other way from here
        self.save_cfg()

    def zoom_by(self, notches):
        """Resize about the centre, a notch at a time."""
        self.owed += notches
        whole = int(self.owed)
        if not whole:
            return
        self.owed -= whole
        new = clamp(self.scale_f * STEP ** whole, SCALE_MIN, SCALE_MAX)
        if abs(new - self.scale_f) > 1e-4:
            self.set_size(new)

    def set_size(self, scale):
        self.scale_f = scale
        self.refit()
        self.save_at = time.perf_counter() + 0.6

    def pin(self):
        self.pinned = not self.pinned
        self.unfurl() if self.pinned else self.linger()
        self.save_cfg()

    def quit(self):
        self.closing = True
        self.save_cfg()
        if self.opened:                             # leave the others their places
            desk.SetPropW(self.hwnd, "GlassOpen", None)
            desk.SetPropW(self.hwnd, "GlassShape", None)
            for hwnd, _, _ in self.others():
                desk.PostMessageW(hwnd, self.ping, 0, 0)
        self.fold.tune(0.40, 1.0)
        self.fold.to = 0.0

    def ask(self, lines):
        """Show a menu of (number, 1 greyed or 8 ticked, words), or None for a rule.
        Returns the number chosen, or 0."""
        m = user.CreatePopupMenu()
        self.held = True
        try:
            for line in lines:
                n, state, words = line or (0, 0x800, None)
                user.AppendMenuW(m, state, n, words)
            # Windows runs its own loop while a menu is open; the timer keeps the
            # glass moving, and focus is what lets a click elsewhere close it.
            user.SetTimer(self.hwnd, 1, 16, None)
            user.SetForegroundWindow(self.hwnd)
            return user.TrackPopupMenu(m, 0x100 | 0x2, *cursor(), 0, self.hwnd, None)
        finally:
            user.KillTimer(self.hwnd, 1)
            user.DestroyMenu(m)
            self.held = False
            if not self.inside(*cursor()):
                self.left()

    def menu(self):
        i, n = self.row_at(*cursor()), len(self.folders)
        lines = [(5, 8 if self.pinned else 0, "Keep the list open"), None]
        lines += [(10 + k, 8 if abs(self.scale_f - val) < 0.01 else 0, label)
                  for k, (label, val) in enumerate(SIZES)]
        lines += [None, (30, 0, "Quit")]
        if i is not None and i < n:
            lines = [(1, 0, "Open"), (6, 0, "Copy"), None, (2, 0 if i else 1, "Move up"),
                     (3, 0 if i < n - 1 else 1, "Move down"),
                     (4, 0, "Remove from this list"), None] + lines
        chosen = self.ask(lines)
        if chosen == 1:
            self.choose(i)
        elif chosen in (2, 3):
            self.move(i, 1 if chosen == 3 else -1)
        elif chosen == 4:
            self.remove(i)
        elif chosen == 5:
            self.pin()
        elif chosen == 6:
            self.errand("copy", os.path.exists, self.folders[i]["path"])
        elif 10 <= chosen < 20:
            self.set_size(SIZES[chosen - 10][1])
        elif chosen == 30:
            self.quit()

    def on_message(self, hwnd, msg, wp, lp):
        if msg == 0x0200:                                           # mouse move
            self.hovered()
        elif msg == 0x02A3:                                         # mouse left
            self.left()
        elif msg == 0x0201:
            self.press()
        elif msg == 0x0202:
            self.let_go(click=True)
        elif msg == 0x0215 and self.pressed:                        # capture lost
            self.let_go(click=False)
        elif msg == 0x0205:
            self.menu()
        elif msg == 0x020A:
            if wp & 0x0008:
                self.zoom_by(ctypes.c_short(wp >> 16 & 0xFFFF).value / 120)
        elif msg == 0x0113:
            self.step()
        elif msg == NEWS:
            pass                                                    # step() reads it
        elif msg == self.ping:
            self.give_way()
        elif msg == 0x02E0:                                         # new DPI
            self.dpr = (wp & 0xFFFF) / 96.0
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
            drag.RevokeDragDrop(hwnd)
            user.PostQuitMessage(0)
        else:
            return user.DefWindowProcW(hwnd, msg, wp, lp)
        return 0

    # -- odds and ends -------------------------------------------------------

    scrap, owed = None, 0.0

    def _tools(self):
        super()._tools()
        self.line = P()
        text.CreateStringFormat(0x1000, 0, byref(self.line))        # never wrap
        text.SetStringFormatTrimming(self.line, 3)                  # end in dots instead
        text.SetStringFormatLineAlign(self.line, 1)

    def drop_fonts(self):
        for font in self.fonts:
            text.DeleteFont(font)
        self.fonts = []

    def close(self):
        self.drop_surfaces()
        self.drop_fonts()
        if self.scrap:
            self.scrap.close()
            self.scrap = None
        self.paper.close()
        self.glass.close()
        # Windows would go on calling this widget's on_message for the next one's window.
        desk.UnregisterClassW("FluentFolders", kernel.GetModuleHandleW(None))
        text.DeleteStringFormat(self.line)
        gp.DeletePen(self.pen)
        gp.DeleteBrush(self.brush)
        gp.DeletePath(self.path)
        gp.DeleteMatrix(self.world)


SIZES = (("Small", 0.38), ("Medium", 0.50), ("Large", 0.66))


def main():
    if "--pick" in sys.argv:
        return pick(sys.argv[-1])
    # One per settings file; a second launch just bows out.
    mutex = kernel.CreateMutexW(None, 0, "FluentFolders-%08x" % zlib.crc32(CFG.lower().encode()))
    if ctypes.get_last_error() == 183:
        return 0
    user.SetProcessDpiAwarenessContext(P(-4))
    try:
        theme = ctypes.WinDLL("uxtheme")            # a dark menu under the dark theme
        ctypes.WINFUNCTYPE(I, I)((135, theme))(1)
        ctypes.WINFUNCTYPE(None)((136, theme))()
    except (OSError, AttributeError):
        pass
    drag.OleInitialize(None)
    token = ctypes.c_size_t()
    gp.GdiplusStartup(byref(token), byref(base.STARTUP(1, None, 0, 0)), None)
    try:
        widget = Folders()
        widget.run()
        widget.close()
    finally:
        gp.GdiplusShutdown(token.value)
        drag.OleUninitialize()
        kernel.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    sys.exit(main())
