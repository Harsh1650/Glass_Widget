"""Your apps in a drop of liquid glass: the third of the family, and a stand-in for the
taskbar.

It rests as a small disc. Point at it and it flows open into squares, one for each app
you keep in it and one for each other app that is open. A click starts an app, or
brings it to the front if it is open; once more goes through its windows, or puts its
only one away. The mark under an icon says that it is open, a long one that it is in
front. Point for a moment at an app with several windows and the dock shows them, live
and small, to choose from.

Drop a file on a square to open it with that app, or anywhere else to keep it here. Hold
it there instead and the app's window comes forward, for the file to be dropped in that;
of several windows it shows the previews, to be held over in the same way.
Click + to choose from all installed apps. Hold a square and it comes loose, to be put
somewhere else. Right-click one for its windows and the rest.

Everything but the squares comes from folders.py and status_ring.py next to this file.
Like those it is a program of its own.
"""

import ctypes
import json
import math
import os
import queue
import sys
import threading
import time
from ctypes import byref, wintypes as wt

sys.dont_write_bytecode = True

import folders as shelf
import status_ring as base
from folders import (F, GUID, HOLD_S, I, INK, NEWS, P, RED, U, Folders, Landing, Pane, Spring,
                     Surface, argb, bind, clamp, com, cursor, desk, gp, guid, kernel, lerp,
                     mix, ole, release, shell, smooth, text, user)

shelf.CFG = os.path.join(os.path.dirname(shelf.CFG), "apps.json")
shelf.MOST = MOST = 30
APPS = "shell:AppsFolder\\"
CALM, KEEN = 2.0, 0.4           # seconds between looks at what is open: shut, and open
PEEK_S, NEXT_S, HOLD_ON_S = 0.45, 0.28, 0.55    # before previews show, change, or a window
                                                # comes forward for a file held over it

draw2 = bind("gdiplus", """
    CreateLineBrush:ippuuip CreateImageAttributes:ip DisposeImageAttributes:ip
    SetImageAttributesColorMatrix:ipiippi SetStringFormatAlign:ipi
""", "Gdip")
wins = bind("user32", """
    EnumWindows:ipp IsWindowVisible:ip GetWindow:ppu GetWindowTextLengthW:ip
    GetWindowTextW:ippi GetWindowThreadProcessId:upp GetWindowLongPtrW:lpi IsIconic:ip
    ShowWindowAsync:ipi GetForegroundWindow:p IsWindow:ip
""")
proc = bind("kernel32", """
    OpenProcess:puiu CloseHandle:ip QueryFullProcessImageNameW:iuupp
    GetApplicationUserModelId:uppp
""")
proc.QueryFullProcessImageNameW.argtypes = [P, U, P, P]
look = bind("dwmapi", """
    DwmGetWindowAttribute:upupu DwmRegisterThumbnail:uppp DwmUnregisterThumbnail:up
    DwmUpdateThumbnailProperties:upp DwmQueryThumbnailSourceSize:upp
""")
pics = bind("gdi32", "GetDIBits:ippuuppu DeleteObject:ip CreateCompatibleDC:pp DeleteDC:ip")
store = bind("shell32", """
    SHCreateItemFromParsingName:uwppp SHGetPropertyStoreForWindow:uppp
    SHCreateShellItemArrayFromShellItem:uppp SHAssocEnumHandlers:uwip
""")
EACH = ctypes.WINFUNCTYPE(I, P, ctypes.c_ssize_t)


# --- What Windows knows about apps ----------------------------------------------

class KEY(ctypes.Structure):
    _fields_ = [("set", GUID), ("id", U)]


class VARIANT(ctypes.Structure):
    _fields_ = [("kind", wt.WORD), ("rest", wt.WORD * 3), ("a", P), ("b", P)]


APP_ID = KEY(guid("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"), 5)
TARGET = KEY(guid("{B9B4B3FC-2B51-4A42-B5D8-324146AFCF25}"), 2)
ARGS = KEY(guid("{436F2667-14E2-4FEB-B30A-146C53B5B674}"), 100)
ABOUT = KEY(guid("{0CEF7D53-FA64-11D1-A203-0000F81FEDEE}"), 3)
ITEM = guid("{7E9FB0D3-919F-4307-AB2E-9B1860310C93}")
IMAGES = guid("{BCC18B79-BA16-442F-80C4-8A59C30C463B}")
STORE = guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")


def item_of(path, kind=ITEM):
    out = P()
    return None if store.SHCreateItemFromParsingName(path, None, byref(kind), byref(out)) else out.value


def words(item, index, sig, *args):
    """A piece of text that a method hands back, or nothing."""
    out = P()
    if com(item, index, sig)(*args, byref(out)) or not out.value:
        return ""
    found = ctypes.wstring_at(out.value)
    ole.CoTaskMemFree(out)
    return found


def picture(path, n):
    """Its icon as n x n pixels, blue green red alpha, or None."""
    item, bmp = item_of(path, IMAGES), P()
    if not item:
        return None
    ask = ctypes.WINFUNCTYPE(ctypes.c_long, P, ctypes.c_longlong, U, P)
    table = ctypes.cast(item, ctypes.POINTER(P))[0]
    hr = ask(ctypes.cast(table, ctypes.POINTER(P))[3])(item, n << 32 | n, 0x4, byref(bmp))
    release(item)
    if hr:
        return None
    dc, out = pics.CreateCompatibleDC(None), ctypes.create_string_buffer(n * n * 4)
    info = base.BITMAPINFO(40, n, -n, 1, 32)
    good = pics.GetDIBits(dc, bmp, 0, n, out, byref(info), 0)
    pics.DeleteDC(dc)
    pics.DeleteObject(bmp)
    if not good:
        return None
    raw = bytearray(out.raw)
    if not any(raw[3::4]):                          # an old icon without transparency
        raw[3::4] = b"\xff" * (n * n)
    return raw


def shade_of(raw):
    """The colour that an icon is remembered by: its vivid parts count for most."""
    total, sums = 1e-6, [0.0, 0.0, 0.0]
    for i in range(0, len(raw), 12):
        b, g, r, a = raw[i:i + 4]
        if a > 40:
            weight = (max(r, g, b) - min(r, g, b)) ** 2 / 255 + 0.5
            total += weight * a / 255
            for k, v in enumerate((r, g, b)):
                sums[k] += v * weight
    return tuple(min(255.0, s / total) for s in sums)


def describe(path, n):
    """All there is to know about something to put in a square. None if it is gone."""
    item = item_of(path)
    if not item:
        return None
    try:
        name = words(item, 5, "uup", 0)
        app = words(item, 17, "upp", byref(APP_ID))
        exe = os.path.expandvars(words(item, 17, "upp", byref(TARGET)))
        args = words(item, 17, "upp", byref(ARGS))
        low = path.lower()
        if low.startswith(APPS.lower()):
            app = app or path[len(APPS):]
            if app == "Microsoft.Windows.Explorer":  # the one that does not say
                exe = os.path.expandvars(r"%WINDIR%\explorer.exe")
        elif low.endswith(".exe"):
            exe, name = path, words(item, 17, "upp", byref(ABOUT)) or name
        for end in (".lnk", ".exe", ".url"):
            if name.lower().endswith(end):
                name = name[:-len(end)]
        raw = picture(path, n)
        return {"path": path, "name": name, "app": app, "exe": exe, "args": args, "raw": raw, "n": n,
                "shade": shade_of(raw) if raw else (128.0, 128.0, 128.0)}
    finally:
        release(item)


def lasting(path):
    """The best way to remember an app. A shortcut can be deleted, for one when it is
    taken off the taskbar; the list of installed apps goes on."""
    if not path.lower().endswith((".lnk", ".exe")):
        return path
    item = item_of(path)
    if not item:
        return path
    app = words(item, 17, "upp", byref(APP_ID))
    release(item)
    if app:
        found = item_of(APPS + app)
        if found:
            release(found)
            return APPS + app
    return path


def from_taskbar():
    """What to begin with: File Explorer, and what is pinned to the taskbar."""
    place = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Internet Explorer"
                         r"\Quick Launch\User Pinned\TaskBar")
    try:
        links = [os.path.join(place, n) for n in sorted(os.listdir(place)) if n.endswith(".lnk")]
    except OSError:
        links = []
    out = []
    for path in [APPS + "Microsoft.Windows.Explorer"] + [lasting(p) for p in links]:
        if path.lower() not in (p["path"].lower() for p in out):
            out.append({"path": path})
    return out


class Watcher:
    """Finds the windows that a taskbar would show, front to back, and whose they are."""

    def __init__(self):
        self.known = {}                             # window: (its app's id, its program)

    def owner(self, hwnd):
        process, app, exe = U(), "", ""
        wins.GetWindowThreadProcessId(hwnd, byref(process))
        props = P()
        if not store.SHGetPropertyStoreForWindow(hwnd, byref(STORE), byref(props)):
            value = VARIANT()
            if not com(props.value, 5, "upp")(byref(APP_ID), byref(value)) and value.kind == 31:
                app = ctypes.wstring_at(value.a)
                ole.CoTaskMemFree(value.a)
            release(props.value)
        handle = proc.OpenProcess(0x1000, 0, process.value)
        if handle:
            path, n = ctypes.create_unicode_buffer(1024), U(1024)
            if proc.QueryFullProcessImageNameW(handle, 0, path, byref(n)):
                exe = path.value
            n = U(1024)
            if not app and not proc.GetApplicationUserModelId(handle, byref(n), path):
                app = path.value
            proc.CloseHandle(handle)
        return app, exe

    def __call__(self):
        found, hidden = [], U()

        def see(hwnd, _):
            if not wins.IsWindowVisible(hwnd) or not wins.GetWindowTextLengthW(hwnd):
                return 1
            style = wins.GetWindowLongPtrW(hwnd, -20)
            if style & 0x80 or not style & 0x40000 and (
                    style & 0x08000000 or wins.GetWindow(hwnd, 4)):
                return 1        # a tool, a pop-up that is never used itself, or a dialog
            look.DwmGetWindowAttribute(hwnd, 14, byref(hidden), 4)
            if not hidden.value:                    # asleep, or on another desktop
                found.append(hwnd)
            return 1
        each = EACH(see)
        wins.EnumWindows(ctypes.cast(each, P), None)
        self.known = {h: self.known.get(h) or self.owner(h) for h in found}
        # The widgets' own pickers are not apps.
        return [(h, *self.known[h]) for h in found if not (
            self.known[h][1].lower() == sys.executable.lower()
            and title(h).endswith((" for the dock", " for the widget")))], wins.GetForegroundWindow()


def title(hwnd):
    out = ctypes.create_unicode_buffer(300)
    wins.GetWindowTextW(hwnd, out, 300)
    return out.value


def open_with(tile, paths):
    """Open files with an app, as dropping them on its icon would. On a thread."""
    ole.CoInitializeEx(None, 6)
    try:
        if "!" in tile.app and tile.path.lower().startswith(APPS.lower()):
            return all([hand_over(tile, p) or hand_file(tile.app, p) for p in paths])
        args = " ".join([tile.args] * bool(tile.args) + ['"%s"' % p for p in paths])
        ask = shelf.SHELLEXEC(ctypes.sizeof(shelf.SHELLEXEC), 0x400 | 0x100, file=tile.exe,
                              args=args, show=1)
        return bool(shell.ShellExecuteExW(byref(ask)))
    finally:
        ole.CoUninitialize()


def hand_over(tile, path):
    """A file to a Store app, the way "Open with" does it: Windows lists the programs
    that take this kind of file, and the right one is asked."""
    listing, one, n, done = P(), P(), U(), False
    if store.SHAssocEnumHandlers(os.path.splitext(path)[1] or ".", 0, byref(listing)):
        return False
    # Its program lies in a folder named after it: Maker.App_version_..._key.
    maker, key = tile.app.split("!")[0].rsplit("_", 1)
    while not done and not com(listing.value, 3, "uupp")(1, byref(one), byref(n)) and n.value:
        place = words(one.value, 3, "up").lower()
        if (("\\%s_" % maker).lower() in place and ("_%s\\" % key).lower() in place
                or words(one.value, 4, "up") == tile.name):
            data = shelf.parcel(path)
            done = bool(data) and not com(one.value, 8, "up")(data)
            release(data)
        release(one.value)
    release(listing.value)
    return done


def hand_file(app, path):
    """The same for apps that Windows starts itself and hands the file to."""
    item, many, manager = item_of(path), P(), P()
    try:
        return bool(
            item and not store.SHCreateShellItemArrayFromShellItem(
                item, byref(guid("{B63EA76D-1F85-456F-A19C-48159EFA858B}")), byref(many))
            and not ole.CoCreateInstance(
                byref(guid("{45BA127D-10A8-46EA-8AB7-56EA9078943C}")), None, 4,
                byref(guid("{2E941141-7F97-4756-BA1D-9DECDE894A3D}")), byref(manager))
            and not com(manager.value, 4, "uwpwp")(app, many, "open", byref(U())))
    finally:
        for obj in (manager.value, many.value, item):
            release(obj)


def ask_for(what):
    """Windows' picker for "apps" or "files", in a program of its own."""
    import subprocess
    done = subprocess.run([sys.executable, os.path.abspath(__file__), "--pick", what],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=0x08000000)
    return json.loads(done.stdout.decode("ascii") or "[]")


def pick_apps():
    """The other end: Windows' picker, looking at the list of installed apps."""
    user.SetProcessDpiAwarenessContext(P(-4))
    ole.CoInitializeEx(None, 2)
    box, found, out = P(), P(), []
    if ole.CoCreateInstance(byref(guid("{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}")), None, 1,
                            byref(guid("{D57C7288-D4AD-4768-BE02-9D969532D960}")), byref(box)):
        return 1
    apps = item_of(APPS[:-1])
    com(box.value, 9, "uu")(0x80 | 0x200 | 0x8)     # things that are not files; several
    # Remember its size and place apart from the ordinary picker's.
    com(box.value, 24, "up")(byref(guid("{5B0C7C1E-3C55-4E0B-9D0A-6A1F0C7B9E21}")))
    com(box.value, 12, "up")(apps)
    com(box.value, 17, "uw")("Choose apps for the dock")
    com(box.value, 18, "uw")("Add")
    if not com(box.value, 3, "up")(None) and not com(box.value, 27, "up")(byref(found)):
        n = U()
        com(found.value, 7, "up")(byref(n))
        for i in range(n.value):
            one = P()
            com(found.value, 8, "uup")(i, byref(one))
            path = words(one.value, 5, "uup", 0x80058000)       # a file, if it is one
            out.append(path or APPS + words(one.value, 5, "uup", 0x80018001))
            release(one.value)
        release(found.value)
    release(apps)
    release(box.value)
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()
    return 0


# --- The dock -------------------------------------------------------------------

class Tile:
    """One square. `kept` ones stay; the others are there while their app is open."""

    def __init__(self, path, kept):
        self.path, self.kept = path, kept
        self.name, self.app, self.exe, self.args = "", "", "", ""
        self.shade, self.icon, self.asked = (128.0, 128.0, 128.0), None, 0
        self.windows, self.front = [], False
        self.x, self.y = Spring(0.0, 0.32, 0.80, 0.002), Spring(0.0, 0.32, 0.80, 0.002)
        self.size = Spring(0.0, 0.40, 0.66, 0.004)  # grows in when it is new
        self.near = Spring(0.0, 0.26, 0.62, 0.004)  # swells under the pointer
        self.mark = Spring(0.0, 0.30, 0.80, 0.004)  # its mark: 0 none, 1 open, 2 in front
        self.size.to = 1.0
        self.placed = False
        self.springs = (self.x, self.y, self.size, self.near, self.mark)

    def is_app(self):
        return self.exe.lower().endswith(".exe") or "!" in self.app

    def learn(self, facts):
        # What its windows said of themselves stands; the rest is filled in.
        self.name, self.args, self.shade = facts["name"], facts["args"], facts["shade"]
        self.app, self.exe = self.app or facts["app"], self.exe or facts["exe"]
        if not self.kept:
            self.path = facts["path"]
        if facts["raw"]:
            self.drop_icon()
            self.icon = Surface(facts["n"], facts["n"])
            self.icon.bytes[:] = facts["raw"]

    def drop_icon(self):
        if self.icon:
            self.icon.close()
            self.icon = None


class PREVIEW(ctypes.Structure):
    _fields_ = [("flags", U), ("to", ctypes.c_long * 4), ("part", ctypes.c_long * 4),
                ("alpha", ctypes.c_ubyte), ("seen", I), ("inside", I)]


class Peek:
    """Live pictures of other windows. Windows draws them itself, straight on the
    graphics chip, on an empty sheet that lies on the glass; the mouse and the glass's own
    view of the screen both go through it. It exists only while it is needed."""

    def __init__(self, owner):
        self.hwnd = user.CreateWindowExW(0x80000 | 0x80 | 0x8 | 0x08000000 | 0x20, "Static", "",
                                         0x80000000, 0, 0, 1, 1, owner, None, None, None)
        user.SetWindowDisplayAffinity(self.hwnd, base.WDA_EXCLUDEFROMCAPTURE)
        self.pictures, self.alpha = [], -1

    def show(self, x, y, w, h, spots):
        """`spots` are (window, box on this sheet) pairs."""
        self.clear()
        sheet = Surface(base.wide(w), h, dc=True)
        gp.GraphicsClear(sheet.g, 0)
        user.UpdateLayeredWindow(self.hwnd, None, byref(base.POINT(x, y)), byref(base.POINT(w, h)),
                                 sheet.dc, byref(base.POINT(0, 0)), 0,
                                 byref(U(255 << 16 | 1 << 24)), 2)
        sheet.close()
        for hwnd, (left, top, right, bottom) in spots:
            picture, size = P(), (I * 2)()
            if look.DwmRegisterThumbnail(self.hwnd, hwnd, byref(picture)):
                continue
            look.DwmQueryThumbnailSourceSize(picture, size)
            k = min((right - left) / max(1, size[0]), (bottom - top) / max(1, size[1]))
            pw, ph = round(size[0] * k), round(size[1] * k)
            left, top = left + (right - left - pw) // 2, top + (bottom - top - ph) // 2
            self.pictures.append((picture, (left, top, left + pw, top + ph)))
        user.ShowWindow(self.hwnd, 8)

    def fade(self, alpha):
        if alpha != self.alpha:
            self.alpha = alpha
            for picture, box in self.pictures:
                look.DwmUpdateThumbnailProperties(picture, byref(PREVIEW(
                    1 | 4 | 8, (ctypes.c_long * 4)(*box), (ctypes.c_long * 4)(), alpha, alpha > 0, 0)))

    def clear(self):
        for picture, _ in self.pictures:
            look.DwmUnregisterThumbnail(picture)
        self.pictures, self.alpha = [], -1

    def close(self):
        self.clear()
        user.DestroyWindow(self.hwnd)


class Spot(Landing):
    """Where things are dropped: here it matters on which square."""
    on_over = staticmethod(lambda: True)

    def over(self, me, keys, at, effect):
        welcome = self.takes and self.on_over()
        super().over(me, keys, at, effect)
        if not welcome:
            effect[0] = 0
        return 0


class Lens(Pane):
    """The same glass; the small pane that rises from it is the square pointed at."""
    raised = staticmethod(lambda: None)

    def draw(self, *args):
        pane = self.raised()
        if pane:
            self.values[56:62] = pane
        return super().draw(*args)


shelf.Landing, shelf.Pane = Spot, Lens


class Apps(Folders):
    """The folder widget with squares instead of rows."""

    tiles = ()
    cols = 4

    # The list as folders.py knows it: what is kept, and every spring there is to turn.
    @property
    def folders(self):
        return [{"path": t.path} for t in self.tiles if t.kept]

    @folders.setter
    def folders(self, entries):
        self.tiles = [Tile(e["path"], True) for e in entries]

    @property
    def slots(self):
        return [s for t in self.tiles for s in t.springs] + [self.bar_y]

    @slots.setter
    def slots(self, _):
        pass

    def __init__(self):
        self.bar_y = Spring(0.0, 0.20, 0.86, 0.004)
        self.jobs, self.watcher = queue.SimpleQueue(), Watcher()
        self.scan_at, self.scanning, self.target = 0.0, False, None
        self.peek, self.peeking = None, None        # the previews, and whose they are
        self.next, self.next_at = None, 0.0         # whose they will be, and when
        self.shown = Spring(0.0, 0.26, 1.0, 0.004)  # how clearly they are seen
        self.slot = self.press_slot = None          # the one pointed at, or pressed
        self.glints = [Spring(0.0, 0.20, 1.0, 0.004) for _ in range(6)]
        self.above, self.reserve = False, 0         # which side they open on; room kept
        self.dwell_at, self.brought = 0.0, None     # a file is held over a window: until
        self.said = ""                              # what the top line says, as it fades
        self.asking = Spring(0.0, 0.22, 1.0, 0.004)
        self.ghost, self.see_through = P(), (F * 25)()
        draw2.CreateImageAttributes(byref(self.ghost))
        for i in (0, 6, 12, 24):
            self.see_through[i] = 1.0
        super().__init__()
        self.inks += [self.asking, self.shown] + self.glints
        self.glass.raised = self.lens
        self.landing.on_over = self.hover_with
        threading.Thread(target=self.work, daemon=True).start()
        self.fetch()

    # -- settings and place --------------------------------------------------

    def load_cfg(self):
        cfg = super().load_cfg()
        if "folders" not in cfg:
            cfg["folders"] = from_taskbar()
        return cfg

    @staticmethod
    def beside():
        """The folder widget's place and size, to sit next to and to match."""
        try:
            with open(os.path.join(os.path.dirname(shelf.CFG), "folders.json"),
                      encoding="utf-8") as f:
                cfg = json.load(f)
            return cfg["x"], cfg["y"], cfg["scale"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def ring_size():
        beside = Apps.beside()
        return beside[2] if beside else Folders.ring_size()

    def beside_ring(self):
        beside, r = self.beside(), self.radius(self.scale_f)
        if beside:
            x, y = beside[0] * self.unit, beside[1] * self.unit
        else:
            x, y = super().beside_ring()            # where it is on its first day, too
        left, top, right, bottom = self.work_area(x, y)
        away = 2 * r + 14 * self.dpr
        return (x - away if x - away - r > left else x + away), y

    def _window(self):
        self.proc = base.WNDPROC(self.on_message)
        inst = kernel.GetModuleHandleW(None)
        wc = base.WNDCLASS(proc=ctypes.cast(self.proc, P).value, inst=inst,
                           cursor=user.LoadCursorW(None, 32512), name="FluentApps")
        user.RegisterClassW(byref(wc))
        self.hwnd = user.CreateWindowExW(0x80000 | 0x80 | 0x8 | 0x08000000,
                                         "FluentApps", "Apps", 0x80000000,
                                         0, 0, 1, 1, None, None, inst, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

    def labels(self):
        return []

    def adding(self):
        return ""

    def rows(self):
        return len(self.tiles) + 1                  # and the + at the end

    def measure(self):
        """As many squares side by side as makes a pleasant shape."""
        n = self.rows()
        self.cols = min(n, int(clamp(math.ceil(math.sqrt(n * 1.7)), 4, 7)))
        super().measure()
        u = self.u
        if len(self.fonts) == 1:
            family, font = P(), P()
            for name in ("Segoe UI Variable Text", "Segoe UI"):
                if not text.CreateFontFamilyFromName(name, None, byref(family)):
                    break
            text.CreateFont(family, 12.5 * u, 0, 2, byref(font))
            small = P()
            text.CreateFont(family, 11.0 * u, 0, 2, byref(small))
            text.DeleteFontFamily(family)
            self.fonts += [font, small]
        self.square, self.pitch = 2 * round(25 * u), 2 * round(25 * u) + round(8 * u)
        self.side, self.head = round(14 * u), round(30 * u)
        self.art = 2 * round(16.5 * u)              # an icon's width, exact to the pixel
        lines = math.ceil(n / self.cols)
        gap = self.pitch - self.square
        self.HX = math.ceil((self.cols * self.pitch - gap + 2 * self.side) / 2)
        self.HY = math.ceil((lines * self.pitch - gap + self.head + self.side) / 2)
        most = max([len(t.windows) for t in self.tiles] + [2])
        self.reserve = self.strip(most)[3]

    def strip(self, n):
        """The previews of n windows: how many side by side, the size of each, and how
        much taller they make the dock."""
        u = self.u
        n = min(n, len(self.glints))
        cols = n if n <= 3 else 3
        w = min((2 * self.HX - 2 * self.side - (cols - 1) * 8 * u) / cols, 190 * u)
        h = 0.60 * w + 21 * u                       # a line for its title under each
        return cols, w, h, round(math.ceil(n / cols) * (h + 7 * u) + 4 * u)

    def taller(self):
        """How much is added for the previews that are open."""
        return self.strip(len(self.peeking.windows))[3] if self.peeking else 0

    def shape(self):
        x, y, w, h = super().shape()
        more = self.taller() if self.opened else 0
        return x, y + (-more if self.above else more) / 2, w, h + more / 2

    def widest(self):
        """The squares never move for the previews: these open on whichever side of the
        dock there is room."""
        x, y = self.spot
        top, bottom = self.work_area(x, y)[1::2]
        if not self.peeking:
            self.above = bottom - (y + self.HY) < self.reserve + 4 * self.dpr \
                and y - self.HY - top > bottom - (y + self.HY)
        return x, y + (-self.reserve if self.above else self.reserve) / 2, self.HX, \
            self.HY + self.reserve / 2

    def lead(self):
        """How far down the squares are in the glass, with previews opening above."""
        return max(0.0, 2 * (self.hy.x - self.HY)) if self.above else 0.0

    def slots_of(self, tile):
        """Where its previews are, on the screen: (window, box) pairs."""
        there = tile.windows[:len(self.glints)]
        cols, w, h, more = self.strip(len(there))
        u, (x, y) = self.u, self.spot
        top = y - self.HY - more + 9 * u if self.above else y + self.HY - 5 * u
        out = []
        for i, hwnd in enumerate(there):
            row, col = divmod(i, cols)
            wide_ = min(cols, len(there) - row * cols) * (w + 8 * u) - 8 * u
            left, at = x - wide_ / 2 + col * (w + 8 * u), top + row * (h + 7 * u)
            out.append((hwnd, (left, at, left + w, at + h)))
        return out

    def slot_at(self, x, y):
        if not self.peeking or not self.opened:
            return None
        return next((i for i, (_, (a, b, c, d)) in enumerate(self.slots_of(self.peeking))
                     if a <= x < c and b <= y < d), None)

    # -- what is open --------------------------------------------------------

    def work(self):
        """The thread that asks Windows things, so that drawing never waits for it."""
        ole.CoInitializeEx(None, 6)
        while True:
            what, job, args = self.jobs.get()
            try:
                out = job(*args)
            except (OSError, ValueError):
                out = None
            self.news.append((what, args, out))
            desk.PostMessageW(self.hwnd, NEWS, 0, 0)

    def fetch(self):
        """Ask for the icons that are missing or were made for another size."""
        for t in self.tiles:
            if t.asked != self.art:
                t.asked = self.art
                self.jobs.put(("facts", self.facts, (t, self.art)))

    @staticmethod
    def facts(tile, n):
        """Not every app is on the list of installed ones; then its program tells."""
        return describe(tile.path, n) or (describe(tile.exe, n) if tile.exe else None)

    def step(self):
        now = time.perf_counter()
        if now >= self.scan_at and not self.scanning and self.fold.x > 0.9:
            self.scanning = True
            self.jobs.put(("scan", self.watcher, ()))
        if self.dwell_at and now >= self.dwell_at:
            self.bring_up()
        if self.next_at and now >= self.next_at:
            self.peek_at(self.next)
        if self.peeking and self.pressed and self.moved:
            self.peek_at(None)
        wait = super().step()
        if self.peek:
            # They come up once the glass has made room, and go before it closes.
            room = clamp(2 * (self.hy.x - self.HY) / max(1, self.taller())) if self.peeking else 0
            self.shown.to = float(room > 0.86)
            self.peek.fade(round(255 * clamp(self.shown.x)) if self.peeking else 0)
        for at in (self.dwell_at, self.next_at):
            if at:
                wait = min(wait, max(0.002, at - time.perf_counter()))
        if self.scanning:
            return wait
        return min(wait, max(0.002, self.scan_at - time.perf_counter()))

    def hear(self, what, args, out):
        if what == "scan":
            self.scanning = False
            self.scan_at = time.perf_counter() + (KEEN if self.opened else CALM)
            if out:
                self.sort_out(*out)
        elif what == "facts":
            t = args[0]
            if out and t in self.tiles:
                t.learn(out)
                self.scan_at = 0.0                  # now its windows can be told
            elif not t.name:
                t.name = os.path.basename(t.path)
            self.dirty = True
        elif what == "pick":
            self.picking, self.target = False, None
            if out:
                self.add(out)
        elif what == "keep":
            args[0].path = out or args[0].path
            self.save_cfg()
        elif not out:
            self.fail(args[0] if what == "open" else args[0].path)

    @staticmethod
    def belongs(window, tile, claimed):
        _, app, exe = window
        if app and app == tile.app:
            return True
        # Else by program, unless the window says that it is something of its own, as a
        # web app does that runs in the browser's program.
        return bool(exe) and exe.lower() == tile.exe.lower() and app not in claimed \
            and ("_crx_" in app) == ("_crx_" in tile.app)

    def sort_out(self, windows, front):
        """Give every window to its square, and squares to windows that have none."""
        claimed, before = {t.app for t in self.tiles if t.app}, len(self.tiles)
        groups = {id(t): [] for t in self.tiles}
        for w in windows:
            t = next((t for t in self.tiles if self.belongs(w, t, claimed)), None)
            if not t:
                path = APPS + w[1] if w[1] else w[2]
                if not path or len(self.tiles) >= MOST:
                    continue
                t = Tile(path, False)
                t.app, t.exe = w[1], w[2]
                self.tiles.append(t)
                claimed.add(t.app)
                groups[id(t)] = []
            groups[id(t)].append(w[0])
        for t in self.tiles:
            if t is not self.peeking or set(t.windows) != set(groups[id(t)]):
                t.windows = groups[id(t)]           # else they keep their order
            t.front = front in groups[id(t)]
            t.mark.to = 2.0 if t.front else float(bool(t.windows))
        for t in [t for t in self.tiles if not t.kept and not t.windows and t is not self.raised]:
            t.drop_icon()
            self.tiles.remove(t)
            before = -1
        if self.peeking and self.peeking.windows != self.peek_of:
            self.peek_at(self.peeking if len(self.peeking.windows) > 1 else None)
        if len(self.tiles) != before:
            self.fetch()
            self.reshape()
        elif self.strip(max([len(t.windows) for t in self.tiles] + [2]))[3] > self.reserve:
            self.measure()
            self.layout()                           # more previews than there was room for

    def reshape(self):
        """There are more squares, or fewer."""
        was = self.HX, self.HY
        self.measure()
        if (self.HX, self.HY) != was:
            self.refit()
        if self.opened and self.hover and not self.pressed:
            self.row = -1
            self.point(self.row_at(*cursor()))
        self.dirty = True

    # -- squares: where they are ---------------------------------------------

    def line_up(self):
        """Send each square to its place, around a gap if one is out of it."""
        out = self.tiles.index(self.raised) if self.lifted else len(self.tiles)
        for i, t in enumerate(self.tiles):
            if i == out:
                continue
            k = i - (i > out)
            y, x = divmod(k + (self.lifted and k >= self.gap), self.cols)
            for spring, to in ((t.x, x), (t.y, y)):
                spring.to = float(to)
                if not t.placed:
                    spring.jump(to)
            t.placed = True

    def middle(self, x, y):
        """The middle of a place in the grid, from the glass's top left."""
        return (self.side + x * self.pitch + self.square / 2,
                self.head + y * self.pitch + self.square / 2)

    def grid_at(self, x, y):
        """The other way round, for a point on the screen. Whole numbers are middles."""
        return ((x - self.spot[0] + self.HX - self.side - self.square / 2) / self.pitch,
                (y - self.spot[1] + self.HY - self.head - self.square / 2) / self.pitch)

    def row_at(self, x, y):
        """The square under a point; the + counts as the last."""
        if not self.opened or not self.inside(x, y):
            return None
        gx, gy = self.grid_at(x, y)
        cx, cy = round(gx), round(gy)
        near = 0.5 * self.square / self.pitch + 0.03
        if abs(gx - cx) > near or abs(gy - cy) > near or not 0 <= cx < self.cols or cy < 0:
            return None
        i = cy * self.cols + cx
        return i if i < self.rows() else None

    def point(self, row):
        """The pane of glass glides to a square, and its icon swells a little."""
        if row == self.row:
            return
        for i, t in enumerate(self.tiles):
            t.near.to = float(i == row)
        if row is not None and row >= 0:
            y, x = divmod(row, self.cols)
            if self.lit.x < 0.05:
                self.bar.jump(x)
                self.bar_y.jump(y)
            self.bar.to, self.bar_y.to = float(x), float(y)
        self.lit.to = float(row is not None and row >= 0)
        self.row = row

    def lens(self):
        """The raised pane, for the shader: middle, half its size, height, corners."""
        R, x, y = self.r0, -self.hx.x, self.lead() - self.hy.x
        half, up = self.square / 2 + 2.5 * self.u, 0.62 * self.lit.x * smooth(self.open.x * 2 - 1)
        if self.raised:
            up, half = self.loft.x, half + 2 * self.u * self.loft.x
            mx, my = self.middle(self.raised.x.x, self.raised.y.x)
            my -= 2 * self.u * self.loft.x
        else:
            mx, my = self.middle(self.bar.x, self.bar_y.x)
        return (x + mx) / R, (y + my) / R, half / R, half / R, max(0.0, up), 15 * self.u / R

    # -- squares: how they look ----------------------------------------------

    def caption(self):
        """What the top line has to say, if anything."""
        if self.failed[0]:
            bad = next((t for t in self.tiles if t.path == self.failed[0]), None)
            return "Can\u2019t open %s" % (bad.name if bad else "it")
        if self.slot is not None and self.peeking:
            if not self.carried:
                return self.titles[self.slot] if self.slot < len(self.titles) else ""
            there = self.peeking.windows
            return ("Drop it in the window" if self.slot < len(there) and self.brought == there[self.slot]
                    else "Hold it here")
        if self.row is None or self.row < 0 or self.lifted:
            return ""
        if self.row >= len(self.tiles):
            return "Keep it here" if self.carried else "Add an app"
        t = self.tiles[self.row]
        if self.carried and (t is self.brought or t is self.peeking):
            return "Drop it in the window" if t is self.brought else "Hold it over a window"
        if self.carried:
            return "Open with %s" % t.name if t.is_app() else "Keep it here"
        return "%s  \u00b7  %d" % (t.name, len(t.windows)) if len(t.windows) > 1 else t.name

    def draw_content(self, g, now, t):
        o, ink, u = clamp(self.open.x), mix(*INK, t), self.u
        here = 1 - smooth(o / 0.30)
        if here > 0.004:
            self.draw_mark(g, ink, here, 1 + 0.25 * smooth(o / 0.30))
        if o <= 0.05:
            return
        left, top, wide_, low = -self.hx.x, self.lead() - self.hy.x, 2 * self.HX, self.hy.x
        come = smooth((o - 0.3) / 0.5) * smooth((self.hx.x / self.HX - 0.62) / 0.33)
        say = self.caption()
        self.asking.to = float(bool(say))
        self.said = say or self.said
        talk = self.asking.x
        if talk < 0.996:                            # the handle, when there is nothing to say
            self.box(-15 * u * (1 - 0.4 * talk), top + 13 * u, 30 * u * (1 - 0.4 * talk), 3.6 * u,
                     1.8 * u)
            self.fill(g, ink, 0.24 * come * (1 - talk))
        if talk > 0.004 and self.said:
            red = self.failed[0] and say
            gp.SetSolidFillColor(self.brush, argb(mix(*RED, t) if red else ink, talk * come))
            draw2.SetStringFormatAlign(self.line, 1)
            text.DrawString(g, self.said, -1, self.fonts[1],
                            (F * 4)(left + 10 * u, top + 3 * u, wide_ - 20 * u, self.head - 4 * u),
                            self.line, self.brush)
            draw2.SetStringFormatAlign(self.line, 0)
        n = self.rows()
        for i in range(n):
            tile = self.tiles[i] if i < n - 1 else None
            if tile and tile is self.raised:
                continue
            show = smooth((o - 0.20 - 0.5 * i / (i + 12)) / 0.48)
            y, x = (tile.y.x, tile.x.x) if tile else divmod(i, self.cols)
            mx, my = self.middle(x, y)
            # It fades before the edge of the flowing glass can reach it.
            room = min(2 * self.hx.x - mx, low - top - my) - self.square / 2
            show *= smooth(1 + (room - self.side) / (0.35 * self.square))
            if show > 0.004:
                self.draw_square(g, tile, left + mx, top + my, show, ink, t)
        if self.peeking and self.shown.x > 0.004:
            self.draw_slots(g, ink, t, clamp(self.shown.x))
        if self.raised:
            mx, my = self.middle(self.raised.x.x, self.raised.y.x)
            self.draw_square(g, self.raised, left + mx, top + my - 2 * u * self.loft.x, 1.0, ink, t)

    def draw_slots(self, g, ink, t, show):
        """A frame for each preview, set into the glass, and its window's title."""
        u, draw = self.u, self.line
        draw2.SetStringFormatAlign(draw, 1)
        for i, (hwnd, (a, b, c, d)) in enumerate(self.slots_of(self.peeking)):
            a, b, c, d = a - self.px.x, b - self.py.x, c - self.px.x, d - self.py.x
            lit = self.glints[i].x
            self.box(a, b, c - a, d - b, 10 * u)
            self.fill(g, ink, lerp(0.07, 0.20, lit) * show)
            self.stroke(g, (255, 255, 255), 1.0 * u, lerp(0.16, 0.62, lit) * show)
            self.write(g, self.titles[i], a + 5 * u, d - 21 * u, c - a - 10 * u, 20 * u, ink,
                       lerp(0.72, 1.0, lit) * show, 2)
        draw2.SetStringFormatAlign(draw, 0)

    def write(self, g, words_, x, y, w, h, colour, alpha=1.0, font=0):
        gp.SetSolidFillColor(self.brush, argb(colour, alpha))
        text.DrawString(g, words_, -1, self.fonts[font], (F * 4)(x, y, w, h), self.line, self.brush)

    def draw_square(self, g, tile, x, y, show, ink, t):
        u, half = self.u, self.square / 2
        grown = (tile.size.x if tile else 1.0) * lerp(0.72, 1.0, show)
        lift = tile.near.x if tile else float(self.row == self.rows() - 1) * self.lit.x
        if tile and tile is self.raised:
            lift = max(lift, self.loft.x)
        a = half * grown
        shade = tile.shade if tile else ink
        if tile:
            # Tinted glass: the icon's own colour, lighter at the top.
            bright = mix(shade, (255, 255, 255), lerp(0.42, 0.72, t))
            deep = mix(shade, (255, 255, 255), lerp(0.05, 0.45, t))
            self.wash(g, x - a, y - a, 2 * a, 2 * a, 13 * u * grown, bright, deep,
                      lerp(0.30, 0.62, t) * show, lerp(0.17, 0.42, t) * show)
        else:
            self.box(x - a, y - a, 2 * a, 2 * a, 13 * u * grown)
            self.fill(g, ink, 0.07 * show)
        self.box(x - a + 0.5 * u, y - a + 0.5 * u, 2 * a - u, 2 * a - u, 12.5 * u * grown)
        self.stroke(g, (255, 255, 255), 1.0 * u, lerp(0.20, 0.50, t) * show)
        if not tile:
            self.draw_plus(g, ink, x, y, lerp(0.55, 0.95, clamp(lift)) * show)
            return
        k = grown * (1 + 0.10 * lift)
        mark = clamp(tile.mark.x, 0, 2)
        raise_ = 2.6 * u * clamp(mark)              # makes room for the mark
        if tile.icon:
            w = self.art * k
            if abs(w - self.art) < 0.3:             # at rest: pixel for pixel
                w, px, py = self.art, round(x - self.art / 2), round(y - self.art / 2 - raise_)
            else:
                px, py = x - w / 2, y - w / 2 - raise_
            self.see_through[18] = clamp(show)
            draw2.SetImageAttributesColorMatrix(self.ghost, 0, 1, self.see_through, None, 0)
            gp.SetInterpolationMode(g, 7)
            gp.DrawImageRectRect(g, tile.icon.img, px, py, w, w, 0, 0, tile.icon.w, tile.icon.h,
                                 2, self.ghost, None, None)
        elif tile.name:
            draw2.SetStringFormatAlign(self.line, 1)
            self.write(g, tile.name[:2], x - half, y - half, 2 * half, 2 * half, ink, show)
            draw2.SetStringFormatAlign(self.line, 0)
        if mark > 0.02:
            w = (4 + 9 * clamp(mark - 1)) * u * clamp(mark)
            self.box(x - w / 2, y + a - 5.6 * u, w, 2.6 * u, 1.3 * u)
            self.fill(g, ink, lerp(0.62, 0.95, clamp(mark - 1)) * clamp(mark) * show)

    def wash(self, g, x, y, w, h, r, top, bottom, a, b):
        """A square with a colour that deepens downwards."""
        brush = P()
        draw2.CreateLineBrush((F * 2)(x, y - 1), (F * 2)(x, y + h + 1), argb(top, a),
                              argb(bottom, b), 3, byref(brush))
        self.box(x, y, w, h, r)
        gp.FillPath(g, brush, self.path)
        gp.DeleteBrush(brush)

    def draw_mark(self, g, ink, alpha, grown):
        """Four squares on the closed disc, in the family's line style."""
        r = self.r0 * grown
        a, gap, pen = 0.33 * r, 0.15 * r, max(1.6 * self.dpr, 0.072 * r)
        for i, (sx, sy) in enumerate(((-1, -1), (1, -1), (-1, 1), (1, 1))):
            x, y = sx * (a + gap) / 2 - a / 2, sy * (a + gap) / 2 - a / 2
            self.box(x, y, a, a, 0.10 * r)
            self.fill(g, ink, (0.14, 0.14, 0.14, 0.90)[i] * alpha)
            self.stroke(g, ink, pen, alpha)

    # -- keeping, moving, leaving --------------------------------------------

    def add(self, paths):
        """Files dropped on an app are opened with it; all else is kept."""
        on, self.target = self.target, None
        apps = (".lnk", ".exe", ".url")
        if (on and on in self.tiles and on.is_app() and paths
                and not any(p.lower().endswith(apps) for p in paths)):
            on.near.v += 6.0
            self.errand("with", open_with, on, paths)
            self.linger(0.5)
            return
        kept = {t.path.lower() for t in self.tiles if t.kept}
        at = sum(t.kept for t in self.tiles)
        fresh = False
        for path in paths:
            open_one = next((t for t in self.tiles if t.path.lower() == path.lower()), None)
            if path.lower() in kept or at >= MOST - 1:
                continue
            kept.add(path.lower())
            tile = open_one or Tile(path, True)
            if open_one:
                self.tiles.remove(open_one)
            tile.kept = fresh = True
            self.tiles.insert(at, tile)
            at += 1
            self.jobs.put(("keep", lambda t: lasting(t.path), (tile,)))
        if fresh:
            self.save_cfg()
            self.pop.v += 0.9
            self.fetch()
        elif paths:
            self.sx.v += 1.2                        # already there, or full: a shake
        self.refit()
        self.unfurl()
        if not self.hover:
            self.linger(1.8)

    def keep(self, i):
        """An open app is to stay in the dock when it is closed."""
        tile = self.tiles.pop(i)
        tile.kept = True
        self.tiles.insert(sum(t.kept for t in self.tiles), tile)
        self.jobs.put(("keep", lambda t: lasting(t.path), (tile,)))
        self.line_up()
        self.save_at = time.perf_counter() + 0.6

    def remove(self, i):
        tile = self.tiles.pop(i)
        tile.kept = False
        if tile.windows:                            # still open: it stays while it is
            self.tiles.append(tile)
        else:
            tile.drop_icon()
        self.save_at = time.perf_counter() + 0.6
        self.line_up()
        self.reshape()

    def where(self):
        return self.tiles.index(self.raised)

    def lift(self):
        i, self.hold_at = self.press_row, 0.0
        t = self.raised = self.tiles[i]
        self.lifted, self.gap = True, i
        gx, gy = self.grid_at(*self.press_at)
        self.held_by = gx - t.x.x, gy - t.y.x
        for s in (t.x, t.y):
            s.tune(0.07, 1.0)
        self.loft.to, self.glow.to = 1.0, 0.35
        self.loft.v += 3.0
        self.light.v += 2.5
        self.point(None)

    def guide(self):
        """The loose square follows the pointer; the others make room for it."""
        t, kept = self.raised, sum(t.kept for t in self.tiles)
        gx, gy = self.grid_at(*cursor())
        lines = (kept - 1) // self.cols
        x = clamp(gx - self.held_by[0], -0.15, self.cols - 0.85)
        y = clamp(gy - self.held_by[1], -0.15, lines + 0.15)
        t.x.to, t.y.to = x, y
        oy, ox = divmod(self.gap, self.cols)
        if max(abs(x - ox), abs(y - oy)) > 0.58:
            self.gap = int(clamp(round(y) * self.cols + round(x), 0, kept - 1))
            self.line_up()

    def put_down(self, keep=True):
        t, i = self.raised, self.where()
        for s in (t.x, t.y):
            s.tune(0.32, 0.80)
        self.lifted = False
        self.loft.to = self.glow.to = 0.0
        if keep and self.gap != i:
            self.tiles.insert(self.gap, self.tiles.pop(i))
            self.save_at = time.perf_counter() + 0.6
        self.line_up()
        self.dirty = True

    def send_out(self):
        """An app has nowhere to go: it waits at the edge for the pointer to return."""

    # -- opening -------------------------------------------------------------

    def choose(self, i):
        if i < len(self.tiles):
            self.wake(self.tiles[i])
        elif not self.picking:
            what = self.which()
            if not what:
                return
            self.picking = True
            self.errand("pick", ask_for, what)
        self.wary = not self.pinned
        self.hover = False
        self.scan_at = time.perf_counter() + 0.25
        self.linger(0.22)

    def which(self):
        n = self.ask([(1, 0, "Apps\u2026"), (2, 0, "Files\u2026")])
        return (None, "apps", "files")[n]

    def wake(self, tile):
        """Start it; or if it is open bring it forward; or if it is there already go on
        to its next window, or put its only one away."""
        tile.near.v += 5.0
        there = [h for h in tile.windows if wins.IsWindow(h)]
        if not there:
            self.errand("open", shelf.launch, tile.path)
        elif wins.GetForegroundWindow() not in there:
            self.show(there[0])
        elif len(there) > 1:
            self.show(there[-1])                    # the one furthest back, so all get a turn
        else:
            wins.ShowWindowAsync(there[0], 6)

    @staticmethod
    def show(hwnd):
        if wins.IsIconic(hwnd):
            wins.ShowWindowAsync(hwnd, 9)
        user.SetForegroundWindow(hwnd)

    def carry(self, on):
        if on:
            self.scan_at = 0.0
        self.carried, self.dirty = on, True
        self.dwell_at, self.over, self.brought = 0.0, None, None
        self.glow.to = 0.6 if on else 0.0
        self.trail = (0.0, 0.0)
        if on:
            self.unfurl()
        else:
            self.point(None)
            self.linger()

    def peek_at(self, tile):
        """Show the windows of an app as live previews, or none any more."""
        self.next, self.next_at, self.slot = None, 0.0, None
        if tile not in self.tiles or len(tile.windows) < 2 or not self.opened:
            tile = None
        if tile is None and self.peeking is None:
            return
        self.peeking, self.shown.x, self.shown.to = tile, 0.0, 0.0
        self.shown.v = 0.0
        self.peek_of = list(tile.windows) if tile else []
        self.titles = [self.short(title(h), tile.name) for h in self.peek_of]
        if tile:
            if not self.peek:
                self.peek = Peek(self.hwnd)
            spots, line = self.slots_of(tile), 21 * self.u
            left, top = (math.floor(min(s[1][i] for s in spots)) for i in (0, 1))
            right, bottom = (math.ceil(max(s[1][i] for s in spots)) for i in (2, 3))
            edge = 5 * self.u
            self.peek.show(left, top, right - left, bottom - top, [
                (h, (round(a - left + edge), round(b - top + edge), round(c - left - edge),
                     round(d - top - line))) for h, (a, b, c, d) in spots])
        elif self.peek:
            self.peek.close()
            self.peek = None
        self.dirty = True
        self.aim()

    peek_of, titles = (), ()

    @staticmethod
    def short(words_, name):
        """A window's title without the app's name at its end: that is known already."""
        head, dash, tail = words_.rpartition(" - ")
        tail, name = tail.lower(), name.lower()
        return head if dash and head.strip() and tail and (tail in name or name in tail) else words_

    def consider(self, row, slot):
        """The pointer is here: whose windows should be showing in a moment?"""
        if slot != self.slot:
            self.slot, self.dirty = slot, True
            for i, s in enumerate(self.glints):
                s.to = float(i == slot)
        want = self.peeking
        if slot is None and row is not None and row >= 0 and not self.lifted:
            tile = self.tiles[row] if row < len(self.tiles) else None
            want = tile if tile and len(tile.windows) > 1 else None
        if want is self.peeking:
            self.next_at = 0.0
        elif want is not self.next or not self.next_at:
            self.next = want
            self.next_at = time.perf_counter() + (NEXT_S if self.peeking else PEEK_S)

    def hover_with(self):
        """Something is being dragged across the dock. Says whether it can be dropped
        here: on a preview it cannot, as it is the window that should have it."""
        x, y = cursor()
        row, slot = self.row_at(x, y), self.slot_at(x, y)
        if row != self.row:
            self.dirty = True
        self.point(row)
        self.consider(row, slot)
        self.target = self.tiles[row] if row is not None and row < len(self.tiles) else None
        over = self.target
        if slot is not None:
            over = self.peeking.windows[slot]
        elif over and len(over.windows) != 1:
            over = None                             # none to bring, or its previews come
        if over is not self.over:
            self.over, self.brought = over, None
            self.dwell_at = time.perf_counter() + HOLD_ON_S if over else 0.0
        return slot is None

    over = None

    def bring_up(self):
        """As the taskbar does: hold a file over an app, or over one of its previews, and
        that window comes forward for the file to be dropped there."""
        self.dwell_at = 0.0
        hwnd = self.over.windows[0] if isinstance(self.over, Tile) and self.over.windows else self.over
        if self.carried and hwnd and not isinstance(hwnd, Tile) and wins.IsWindow(hwnd):
            self.raise_up(hwnd)
            self.brought, self.dirty = self.over, True

    @staticmethod
    def raise_up(hwnd):
        """To the front without the focus, which belongs to whoever is dragging."""
        if wins.IsIconic(hwnd):
            wins.ShowWindowAsync(hwnd, 4)
        if wins.GetWindowLongPtrW(hwnd, -20) & 0x8:
            user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x4013)
        else:
            for place in (-1, -2):                  # over everything, then not for ever
                user.SetWindowPos(hwnd, place, 0, 0, 0, 0, 0x4013)

    def hovered(self):
        opening = self.open_at
        super().hovered()
        if self.open_at and not opening:
            self.scan_at = 0.0                      # be up to date by the time it is open
        if self.opened and not self.pressed and not self.wary:
            x, y = cursor()
            self.consider(self.row_at(x, y), self.slot_at(x, y))

    def left(self):
        self.next_at = 0.0
        super().left()

    def furl(self):
        if self.opened and not self.pinned:
            self.peek_at(None)
        super().furl()
        if self.pinned:
            self.peek_at(None)                      # it stays, its previews do not

    def linger(self, long=shelf.SHUT_S):
        super().linger(long)
        if self.pinned and self.peeking:
            self.next, self.next_at = None, time.perf_counter() + long

    def let_go(self, click):
        slot = self.slot_at(*cursor()) if self.pressed and not self.moved and click else None
        super().let_go(click)
        if slot is not None and slot == self.press_slot and slot < len(self.peeking.windows):
            self.show(self.peeking.windows[slot])
            self.wary, self.hover = not self.pinned, False
            self.scan_at = time.perf_counter() + 0.25
            self.linger(0.16)

    def press(self):
        self.press_slot = self.slot_at(*cursor())
        super().press()
        if self.hold_at:
            self.hold_at = time.perf_counter() + HOLD_S     # squares have no grips

    def menu(self):
        i = self.row_at(*cursor())
        tile = self.tiles[i] if i is not None and i < len(self.tiles) else None
        lines, there = [], []
        if tile:
            there = [h for h in tile.windows if wins.IsWindow(h)][:12]
            for k, h in enumerate(there):
                name = title(h).replace("&", "&&")
                lines.append((100 + k, 0, name if len(name) < 60 else name[:57] + "\u2026"))
            if there:
                lines.append(None)
            lines.append((1, 0, "Open another" if there else "Open"))
            if there:
                lines.append((2, 0, "Close all windows" if len(there) > 1 else "Close window"))
            lines += [(3, 0, "Remove from the dock") if tile.kept else (4, 0, "Keep in the dock"), None]
        lines += [(5, 8 if self.pinned else 0, "Keep the dock open"), None]
        lines += [(10 + k, 8 if abs(self.scale_f - val) < 0.01 else 0, label)
                  for k, (label, val) in enumerate(shelf.SIZES)]
        lines += [None, (30, 0, "Quit")]
        chosen = self.ask(lines)
        if tile not in self.tiles:
            tile = None                             # it went while the menu was open
        if chosen >= 100:
            self.show(there[chosen - 100])
            self.linger(0.22)
        elif chosen == 5:
            self.pin()
        elif 10 <= chosen < 20:
            self.set_size(shelf.SIZES[chosen - 10][1])
        elif chosen == 30:
            self.quit()
        elif tile and chosen == 1:
            self.errand("open", shelf.launch, tile.path)
        elif tile and chosen == 2:
            for h in there:
                desk.PostMessageW(h, 0x10, 0, 0)    # as its own X does: it may ask to save
            self.scan_at = time.perf_counter() + 0.4
        elif tile and chosen == 3:
            self.remove(self.tiles.index(tile))
        elif tile and chosen == 4:
            self.keep(self.tiles.index(tile))

    def set_size(self, scale):
        super().set_size(scale)
        self.fetch()

    def keep_on_screen(self, jump=False):
        super().keep_on_screen(jump)
        self.fetch()

    def close(self):
        if self.peek:
            self.peek.clear()                       # its window went with the dock's
        for t in self.tiles:
            t.drop_icon()
        desk.UnregisterClassW("FluentApps", kernel.GetModuleHandleW(None))
        draw2.DisposeImageAttributes(self.ghost)
        super().close()


shelf.Folders = Apps

if __name__ == "__main__":
    if sys.argv[1:] == ["--pick", "apps"]:
        sys.exit(pick_apps())
    sys.exit(shelf.main())                          # which also answers "--pick files"
