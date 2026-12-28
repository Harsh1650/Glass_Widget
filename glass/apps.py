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
of several windows it shows the previews, to be held over in the same way. The X on a
preview closes that window. With nothing pointed at, the top line tells the time.
Find under the squares stands in for the Start menu: it looks for a name, as it is typed, in
all installed apps, Windows' settings and what can be done with the PC. An app that is open
comes to the front, any other starts. A shortcut brings it up from anywhere.

Click + to choose apps to keep. Hold a square and it comes loose, to be put somewhere else.
Right-click one for its windows and the rest.
"""

import ctypes
import json
import math
import os
import queue
import sys
import threading
import time
from ctypes import byref

from .folders import (FEWEST, FOUND, HOLD_S, SHELLEXEC, SIZES, Folders, Page, ask_for, launch, parcel,
                      shell)
from .keys import FIND, KEYS, SNIP, WIN_S, Shortcut
from .motion import Spring, clamp, lerp, mix, smooth
from .programs import (APP_ID, APPS, SETTINGS_APP, STORE, VARIANT, Starter, begin, describe,
                       from_taskbar, item_of, lasting, picture, read, words)
from .widget import FLAT, NEWS, RED, SETTINGS, family
from .windows import (F, I, P, POINT, U, WDA_EXCLUDEFROMCAPTURE, Surface, argb, asleep, bind, com,
                      cursor, dwm, each_window, gp, guid, kernel, monitor_of, ole, release, user, wide)

CALM, KEEN = 8.0, 1.0           # seconds between looks at what is open: shut, and open
HOLD_ON_S = 0.55                # how long to hold a file over a window to bring it forward

bind(gp, """
    CreateLineBrush:ippuuip CreateImageAttributes:ip DisposeImageAttributes:ip
    SetImageAttributesColorMatrix:ipiippi
""", "Gdip")
bind(user, """
    GetWindow:ppu GetWindowTextW:ippi GetWindowThreadProcessId:upp IsIconic:ip
    ShowWindowAsync:ipi RegisterShellHookWindow:ip DeregisterShellHookWindow:ip
""")
bind(kernel, """
    OpenProcess:puiu QueryFullProcessImageNameW:iuupp GetApplicationUserModelId:uppp
    GetTimeFormatEx:ipupppi GetDateFormatEx:ipupwpip
""")
kernel.QueryFullProcessImageNameW.argtypes = [P, U, P, P]
bind(dwm, """
    DwmRegisterThumbnail:uppp DwmUnregisterThumbnail:up DwmUpdateThumbnailProperties:upp
    DwmQueryThumbnailSourceSize:upp
""")
bind(shell, """
    SHGetPropertyStoreForWindow:uppp SHCreateShellItemArrayFromShellItem:uppp
    SHAssocEnumHandlers:uwip
""")


class Watcher:
    """Finds the windows that a taskbar would show, front to back, and whose they are."""

    def __init__(self):
        self.known = {}                             # window: (its app's id, its program)

    def owner(self, hwnd):
        process, app, exe = U(), "", ""
        user.GetWindowThreadProcessId(hwnd, byref(process))
        props = P()
        if not shell.SHGetPropertyStoreForWindow(hwnd, byref(STORE), byref(props)):
            value = VARIANT()
            if not com(props.value, 5, "upp")(byref(APP_ID), byref(value)) and value.kind == 31:
                app = ctypes.wstring_at(value.a)
                ole.CoTaskMemFree(value.a)
            release(props.value)
        handle = kernel.OpenProcess(0x1000, 0, process.value)
        if handle:
            path, n = ctypes.create_unicode_buffer(1024), U(1024)
            if kernel.QueryFullProcessImageNameW(handle, 0, path, byref(n)):
                exe = path.value
            n = U(1024)
            if not app and not kernel.GetApplicationUserModelId(handle, byref(n), path):
                app = path.value
            kernel.CloseHandle(handle)
        return app, exe

    def __call__(self):
        found = []

        def see(hwnd):
            if not user.IsWindowVisible(hwnd) or not user.GetWindowTextLengthW(hwnd):
                return
            style = user.GetWindowLongPtrW(hwnd, -20)
            if style & 0x80 or not style & 0x40000 and (
                    style & 0x08000000 or user.GetWindow(hwnd, 4)):
                return          # a tool, a pop-up that is never used itself, or a dialog
            if not asleep(hwnd):
                found.append(hwnd)
        each_window(see)
        self.known = {h: self.known.get(h) or self.owner(h) for h in found}
        # The widgets' own pickers are not apps.
        return [(h, *self.known[h]) for h in found if not (
            self.known[h][1].lower() == sys.executable.lower()
            and title(h).endswith((" for the dock", " for the widget")))], user.GetForegroundWindow()


def time_and_day():
    """As Windows is set to write the time."""
    hour, day = ctypes.create_unicode_buffer(40), ctypes.create_unicode_buffer(40)
    kernel.GetTimeFormatEx(None, 2, None, None, hour, 40)
    kernel.GetDateFormatEx(None, 0, None, "ddd d MMM", day, 40, None)
    return hour.value, day.value


def title(hwnd):
    out = ctypes.create_unicode_buffer(300)
    user.GetWindowTextW(hwnd, out, 300)
    return out.value


def open_with(tile, paths):
    """Open files with an app, as dropping them on its icon would. On a thread."""
    ole.CoInitializeEx(None, 6)
    try:
        if "!" in tile.app and tile.path.lower().startswith(APPS.lower()):
            return all([hand_over(tile, p) or hand_file(tile.app, p) for p in paths])
        args = " ".join([tile.args] * bool(tile.args) + ['"%s"' % p for p in paths])
        ask = SHELLEXEC(ctypes.sizeof(SHELLEXEC), 0x400 | 0x100, file=tile.exe,
                              args=args, show=1)
        return bool(shell.ShellExecuteExW(byref(ask)))
    finally:
        ole.CoUninitialize()


def hand_over(tile, path):
    """A file to a Store app, the way "Open with" does it: Windows lists the programs
    that take this kind of file, and the right one is asked."""
    listing, one, n, done = P(), P(), U(), False
    if shell.SHAssocEnumHandlers(os.path.splitext(path)[1] or ".", 0, byref(listing)):
        return False
    # Its program lies in a folder named after it: Maker.App_version_..._key.
    maker, key = tile.app.split("!")[0].rsplit("_", 1)
    while not done and not com(listing.value, 3, "uupp")(1, byref(one), byref(n)) and n.value:
        place = words(one.value, 3, "up").lower()
        if (("\\%s_" % maker).lower() in place and ("_%s\\" % key).lower() in place
                or words(one.value, 4, "up") == tile.name):
            data = parcel(path)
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
            item and not shell.SHCreateShellItemArrayFromShellItem(
                item, byref(guid("{B63EA76D-1F85-456F-A19C-48159EFA858B}")), byref(many))
            and not ole.CoCreateInstance(
                byref(guid("{45BA127D-10A8-46EA-8AB7-56EA9078943C}")), None, 4,
                byref(guid("{2E941141-7F97-4756-BA1D-9DECDE894A3D}")), byref(manager))
            and not com(manager.value, 4, "uwpwp")(app, many, "open", byref(U())))
    finally:
        for obj in (manager.value, many.value, item):
            release(obj)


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

    def __init__(self, owner, x, y, w, h, windows):
        self.x, self.y, self.now = x, y, None
        self.hwnd = user.CreateWindowExW(0x80000 | 0x80 | 0x8 | 0x08000000 | 0x20, "Static", "",
                                         0x80000000, 0, 0, 1, 1, owner, None, None, None)
        user.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)
        sheet = Surface(wide(w), h, dc=True)
        gp.GraphicsClear(sheet.g, 0)
        user.UpdateLayeredWindow(self.hwnd, None, byref(POINT(x, y)), byref(POINT(w, h)),
                                 sheet.dc, byref(POINT(0, 0)), 0,
                                 byref(U(255 << 16 | 1 << 24)), 2)
        sheet.close()
        self.pictures = []
        for hwnd in windows:
            picture = P()
            dwm.DwmRegisterThumbnail(self.hwnd, hwnd, byref(picture))
            self.pictures.append(picture)
        user.ShowWindow(self.hwnd, 8)

    def place(self, boxes, first, last, alpha):
        """Put each picture in its box on the screen, as large as fits. What would lie
        above `first` or below `last` is cut off."""
        size, now = (I * 2)(), []
        for picture, (left, top, right, bottom) in zip(self.pictures, boxes):
            if dwm.DwmQueryThumbnailSourceSize(picture, size):
                now.append(None)
                continue
            k = min((right - left) / max(1, size[0]), (bottom - top) / max(1, size[1]))
            w, h = size[0] * k, size[1] * k
            x, y = (left + right - w) / 2, (top + bottom - h) / 2
            a, b = max(y, first), min(y + h, last)
            now.append((round(x - self.x), round(a - self.y), round(x + w - self.x), round(b - self.y),
                        0, round((a - y) / k), size[0], round((b - y) / k), alpha * (b - a > 1)))
        if now == self.now:
            return
        self.now = now
        for picture, one in zip(self.pictures, now):
            if one:
                dwm.DwmUpdateThumbnailProperties(picture, byref(PREVIEW(
                    1 | 2 | 4 | 8, (ctypes.c_long * 4)(*one[:4]), (ctypes.c_long * 4)(*one[4:8]),
                    one[8], one[8] > 0, 0)))

    @property
    def alpha(self):
        return max([one[8] for one in self.now or () if one] + [0])

    def close(self):
        for picture in self.pictures:
            dwm.DwmUnregisterThumbnail(picture)
        self.pictures = []
        user.DestroyWindow(self.hwnd)


class Previews(Page):
    """A page of the drawer with an app's windows on it."""

    def __init__(self, tile, height, titles, peek):
        super().__init__(tile, list(tile.windows), height)
        self.titles, self.peek = titles, peek

    def close(self):
        if self.peek:
            self.peek.close()
            self.peek = None


class Apps(Folders):
    """The folder widget with squares instead of rows."""

    KIND, TITLE, FILE, MOST, SHOWN = "FluentApps", "Apps", "apps.json", 30, 6   # previews at once
    FIND, BEFORE = "Find apps and settings", "All apps, the most used first"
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
        return [s for t in self.tiles for s in t.springs] + [self.plus, self.near_find]

    @slots.setter
    def slots(self, _):
        pass

    def begin(self, cfg):
        self.plus = Spring(0.0, 0.26, 0.62, 0.004)  # the + under the pointer
        self.near_find = Spring(0.0, 0.18, 1.0, 0.004)      # and Find
        self.icons, self.wanted, self.small = {}, (), 0     # of what was found; which are needed;
        self.known_at = 0.0                         # their size. When it was seen what there is
        self.shortcut = Shortcut(cfg.get("key"), cfg.get("took"))
        super().begin(cfg)
        self.jobs, self.watcher = queue.SimpleQueue(), Watcher()
        self.scan_at, self.scanning, self.target = 0.0, False, None
        self.clock, self.clock_at = ("", ""), 0.0   # the time, and when it is another
        self.on_cross = self.press_cross = False    # over the X of a preview; pressed there
        self.dwell_at, self.brought = 0.0, None     # a file is held over a window: until
        self.said = ""                              # what the top line says, as it fades
        self.asking = Spring(0.0, 0.22, 1.0, 0.004)
        self.ghost, self.see_through = P(), (F * 25)()
        gp.CreateImageAttributes(byref(self.ghost))
        for i in (0, 6, 12, 24):
            self.see_through[i] = 1.0
        self.lights, self.moving = [], [self.open, self.loft, self.asking] + self.glints

    def start_up(self):
        threading.Thread(target=self.work, daemon=True).start()
        self.fetch()
        # Windows tells when a window opens, closes or comes to the front. A look now and
        # then makes up for what it leaves out, such as a new title.
        self.word = user.RegisterWindowMessageW("SHELLHOOK")
        user.RegisterShellHookWindow(self.hwnd)
        self.see_what_there_is()                    # so that Find has its first answer ready
        self.afresh = user.RegisterWindowMessageW("TaskbarCreated")
        self.shortcut.hwnd = self.hwnd
        self.listen()

    word = afresh = None

    def listen(self):
        """For the shortcut, if it is not there yet: who had it may have gone."""
        took = self.shortcut.took
        self.shortcut.listen()
        if self.shortcut.took != took:
            self.save_at = time.perf_counter() + 0.6

    def on_message(self, hwnd, msg, wp, lp):
        if msg == self.word:
            # One opened or closed; or came to the front, which only matters while it shows.
            if wp in (1, 2) or self.opened and wp & 0x7FFF == 4:
                self.scan_at = min(self.scan_at, time.perf_counter() + 0.08)
            return 0
        if msg == 0x0312:                           # a shortcut
            if wp == FIND:
                self.call()
            elif wp == SNIP:
                self.errand("open", launch, "ms-screenclip:")
            return 0
        if msg == self.afresh:                      # Explorer has just started: what did it leave?
            self.listen()
        return super().on_message(hwnd, msg, wp, lp)

    def gone(self):
        self.shortcut.close()
        user.DeregisterShellHookWindow(self.hwnd)
        super().gone()

    def settings(self):
        return {**super().settings(), "key": self.shortcut.name, "took": self.shortcut.took}

    # -- settings and place --------------------------------------------------

    def load_cfg(self):
        cfg = super().load_cfg()
        if "folders" not in cfg:
            cfg["folders"] = from_taskbar()
        return cfg

    @staticmethod
    def neighbour():
        """The folder widget's place and size, to sit next to and to match."""
        try:
            with open(os.path.join(SETTINGS, Folders.FILE), encoding="utf-8") as f:
                cfg = json.load(f)
            return cfg["x"], cfg["y"], float(cfg["scale"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def first_size(self):
        beside = self.neighbour()
        return beside[2] if beside else super().first_size()

    def first_place(self):
        beside, r = self.neighbour(), self.radius(self.scale_f)
        if beside:
            x, y = beside[0] * self.unit, beside[1] * self.unit
        else:
            x, y = super().first_place()            # where that is on its first day, too
        away = 2 * r + 14 * self.dpr
        return (x - away if x - away - r > monitor_of(x, y)[2][0] else x + away), y

    def labels(self):
        return []

    def adding(self):
        return ""

    def rows(self):
        return len(self.tiles) + 1                  # and the + at the end; Find is not counted

    def measure(self):
        """As many squares side by side as makes a pleasant shape."""
        n = self.rows()
        self.cols = min(n, int(clamp(math.ceil(math.sqrt(n * 1.7)), 4, 7)))
        super().measure()
        u = self.u

        self.square, self.pitch = 2 * round(25 * u), 2 * round(25 * u) + round(8 * u)
        self.edge, self.head = round(14 * u), round(30 * u)
        self.art = 2 * round(16.5 * u)              # an icon's width, exact to the pixel
        if self.small != 2 * round(10 * u):
            self.small = 2 * round(10 * u)          # and of one that was found
            self.drop_icons()
        gap = self.pitch - self.square
        self.HX = math.ceil((max(self.cols, 4) * self.pitch - gap) / 2) + self.edge     # Find needs that
        self.side = self.HX - math.ceil((self.cols * self.pitch - gap) / 2)     # where squares begin,
        self.low = self.head + math.ceil(n / self.cols) * self.pitch - gap      # and end
        self.HY = math.ceil((self.low + round(8 * u) + self.tall + round(7 * u)) / 2)
        self.previews = self.strip(self.most_windows())[3]
        self.full, self.reserve = (max(v, self.previews) for v in (self.full, self.reserve))

    previews = 0                                    # room for the previews there can be

    def most_windows(self):
        return max([len(t.windows) for t in self.tiles] + [2])

    def needs(self):
        """How high it is with the previews there can be, or with a few rows of what was found."""
        previews = self.strip_in(self.most_windows(), 58 * max(self.cols, 4) - 8, 1.0)[3]
        return 58 * math.ceil(self.rows() / self.cols) + 80 + max(30 + 28 * FEWEST, previews)

    def fit_rows(self):
        super().fit_rows()
        self.reserve = max(self.reserve, self.previews)

    def find_box(self):
        return self.HX, self.low + 8 * self.u + self.tall / 2, self.HX - 10 * self.u, self.tall / 2 - self.u

    def strip(self, n):
        """The previews of n windows: how many side by side, the size of each, and how
        much taller they make the dock."""
        return self.strip_in(n, 2 * (self.HX - self.edge), self.u)

    def strip_in(self, n, room, u):
        n = min(n, self.SHOWN)
        cols = min(n, 3)
        w = min((room - (cols - 1) * 8 * u) / cols, 190 * u)
        h = 0.60 * w + 21 * u                       # a line for its title under each
        return cols, w, h, 2 * round((math.ceil(n / cols) * (h + 7 * u) + 4 * u) / 2)

    def taller(self):
        """How much is added for the previews that are open, or for what was found."""
        if self.peeking is FOUND:
            return super().taller()
        return self.strip(len(self.peeking.windows))[3] if self.peeking else 0

    def boxes(self, page):
        """Where the previews are on a page, from its top left."""
        cols, w, h, _ = self.strip(len(page.items))
        u, out, n = self.u, [], min(len(page.items), self.SHOWN)
        top = 9 * u if self.above else -5 * u
        for i in range(n):
            row, col = divmod(i, cols)
            wide_ = min(cols, n - row * cols) * (w + 8 * u) - 8 * u
            left, at = self.HX - wide_ / 2 + col * (w + 8 * u), top + row * (h + 7 * u)
            out.append((left, at, left + w, at + h))
        return out

    def slots_of(self, tile):
        """Where they are on the screen, with the drawer open: (window, box) pairs."""
        page = self.pages[-1]
        x, y = self.spot[0] - self.HX, self.spot[1] + self.HY
        if self.above:
            y -= 2 * self.HY + page.height
        return [(hwnd, (x + a, y + b, x + c, y + d))
                for hwnd, (a, b, c, d) in zip(page.items, self.boxes(page))]

    def slot_at(self, x, y):
        """The preview under a point; or what was found there."""
        if self.peeking is FOUND:
            return super().slot_at(x, y)
        if not self.peeking or not self.pages or not self.opened:
            return None
        return next((i for i, (_, (a, b, c, d)) in enumerate(self.slots_of(self.peeking))
                     if a <= x < c and b <= y < d), None)

    def rank(self, tile):
        return self.tiles.index(tile) if tile in self.tiles else len(self.tiles)

    @property
    def peek(self):
        """The previews that are showing."""
        return getattr(self.pages[-1], "peek", None) if self.pages and self.peeking else None

    def cross_at(self, x, y):
        """Whether a point is on the X of a preview, at the end of its title."""
        slot = self.slot_at(x, y)
        if slot is None or self.carried or self.peeking is FOUND:
            return False
        _, (a, b, c, d) = self.slots_of(self.peeking)[slot]
        return x > c - 23 * self.u and y > d - 22 * self.u

    def subject(self, row):
        """An app has something to show when it has several windows."""
        tile = self.tiles[row] if row < len(self.tiles) else None
        return tile if tile and len(tile.windows) > 1 else None

    def look_into(self, whose):
        pass                                        # Windows has them ready

    def held_files(self):
        return ()

    # -- what is open --------------------------------------------------------

    def work(self):
        """The thread that asks Windows things, so that drawing never waits for it."""
        ole.CoInitializeEx(None, 6)
        for what, job, args in iter(self.jobs.get, None):
            try:
                out = job(*args)
            except (OSError, ValueError):
                out = None
            self.news.append((what, args, out))
            user.PostMessageW(self.hwnd, NEWS, 0, 0)
        ole.CoUninitialize()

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

    def tend(self, now):
        # Not while it is on its way in or out, as that takes a frame.
        still = self.fold.x > 0.9 or self.away and not self.seen
        if now >= self.scan_at and not self.scanning and still:
            self.scanning = True
            self.jobs.put(("scan", self.watcher, ()))
        if self.dwell_at and now >= self.dwell_at:
            self.bring_up()
        if now >= self.clock_at and (self.opened or not self.clock_at):
            self.clock, self.dirty = time_and_day(), True
            self.clock_at = now + 60.02 - time.time() % 60
        super().tend(now)
        if self.finder and self.pages and not self.pages[-1].at.arrived():
            self.want_icons()                       # others come into view

    def step(self):
        wait = super().step()
        for page in self.pages:
            if isinstance(page, Previews):
                self.lay(page)                      # with the glass that was just shown
        return wait

    def times(self, now):
        return (*super().times(now), self.dwell_at, self.clock_at if self.opened else 0.0,
                0.0 if self.scanning else max(now + 0.02, self.scan_at))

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
        elif what == "found":
            self.found(*out)
        elif what == "icon":
            self.learn_icon(*args, out)
        elif what == "known":
            if out and self.finder:                 # else nothing moves from under a hand
                self.finder.ask(self.typed)
        elif what == "pick":
            self.picking, self.target = False, None
            if out:
                self.add(out)
        elif what == "keep":
            args[0].path = out or args[0].path
            self.save_cfg()
        elif not out:
            self.fail(args[0] if what == "open" else args[0].path)
            self.give_back()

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
                if not path or len(self.tiles) >= self.MOST:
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
        if isinstance(self.peeking, Tile) and self.peeking.windows != self.peek_of:
            self.peek_at(self.peeking if len(self.peeking.windows) > 1 else None)
        if len(self.tiles) != before:
            self.fetch()
            self.reshape()
        elif self.strip(self.most_windows())[3] > self.previews:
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
        """The square under a point; the + counts as the last, and Find comes after that."""
        if not self.opened or not self.inside(x, y):
            return None
        mx, my, w, h = self.find_box()
        if abs(x - self.spot[0] + self.HX - mx) <= w and abs(y - self.spot[1] + self.HY - my) <= h + self.u:
            return self.rows()
        gx, gy = self.grid_at(x, y)
        cx, cy = round(gx), round(gy)
        near = 0.5 * self.square / self.pitch + 0.03
        if abs(gx - cx) > near or abs(gy - cy) > near or not 0 <= cx < self.cols or cy < 0:
            return None
        i = cy * self.cols + cx
        return i if i < self.rows() else None

    def point(self, row):
        """The square rises as a pane of its own, and the one before it sinks back."""
        if row == self.row:
            return
        for i, t in enumerate(self.tiles):
            t.near.to = float(i == row)
        self.plus.to = float(row == len(self.tiles))
        self.near_find.to = float(row == self.rows())
        self.row = row

    def plates(self, lens):
        """The square pointed at rises as a pane, while the one before it sinks back."""
        (s, x, y), m = self.origin, smooth(self.morph() * 2 - 1)
        panes = []
        if self.raised:
            up = self.loft.x
            mx, my = self.middle(self.raised.x.x, self.raised.y.x)
            panes.append((mx, my - 2 * self.u * up, 2 * self.u * up, up))
        rest = [(t.near.x, t.x.x, t.y.x) for t in self.tiles if t is not self.raised]
        rest.append((self.plus.x, *reversed(divmod(len(self.tiles), self.cols))))
        for near, gx, gy in sorted(rest, reverse=True)[:2 - len(panes)]:
            panes.append((*self.middle(gx, gy), 0.0, 0.62 * max(0.0, near) * m))
        out = []
        for mx, my, more, up in panes:
            half = s * (self.square / 2 + 2.5 * self.u + more) / lens
            out += [(x + s * mx) / lens, (y + s * my) / lens, half, half, up,
                    s * 15 * self.u / lens, 0.0, 0.0]
        return tuple(out) + FLAT * (2 - len(panes))

    # -- squares: how they look ----------------------------------------------

    def caption(self):
        """What the top line has to say, if anything."""
        if self.failed[0]:
            bad = next((t for t in self.tiles if t.path == self.failed[0]), self.failed[0])
            return "Can\u2019t open %s" % getattr(bad, "name", "it")
        if self.slot is not None and isinstance(self.peeking, Tile):
            if not self.carried:
                return ("Close this window" if self.on_cross
                        else self.titles[self.slot] if self.slot < len(self.titles) else "")
            there = self.peeking.windows
            return ("Drop it in the window" if self.slot < len(there) and self.brought == there[self.slot]
                    else "Hold it here")
        if self.row is None or self.row < 0 or self.lifted:
            return ""
        if self.row == self.rows():
            return self.about_shortcut() if not self.carried and not self.finder else ""
        if self.row >= len(self.tiles):
            return "Keep it here" if self.carried else "Add an app"
        t = self.tiles[self.row]
        if self.carried and (t is self.brought or t is self.peeking):
            return "Drop it in the window" if t is self.brought else "Hold it over a window"
        if self.carried:
            return "Open with %s" % t.name if t.is_app() else "Keep it here"
        return "%s  \u00b7  %d" % (t.name, len(t.windows)) if len(t.windows) > 1 else t.name

    def about_shortcut(self):
        key = self.shortcut
        return ("" if not key.name else key.name + ", from anywhere" if key.on
                else key.name + " works after you sign in again" if key.name == WIN_S
                else "Another app uses " + key.name)

    def draw_list(self, g, ink, t, m, come, low):
        u, wide_ = self.u, 2 * self.HX
        if self.opened:                             # closing, it keeps to what it said last
            say = self.caption()
            self.asking.to = float(bool(say))
            self.said = say or self.said
        # First the one goes, then the other comes: two texts at once cannot be read.
        talk, hush = smooth(2 * self.asking.x - 1), smooth(1 - 2 * self.asking.x)
        self.box(self.HX - 14 * u, 5.0 * u, 28 * u, 3.0 * u, 1.5 * u)   # the handle
        self.fill(g, ink, 0.24 * come)
        line = 10 * u, 8 * u, wide_ - 20 * u, self.head - 8 * u
        if hush > 0.004:                            # the time, when there is nothing to say
            hour, day = self.clock
            half = self.length(hour, 1) + self.length(day, 1)
            at = self.HX - half / 2
            self.write(g, hour, at, line[1], half, line[3], ink, hush * come, 1)
            self.write(g, day, at + self.length(hour, 1), line[1], half, line[3], ink,
                       0.62 * hush * come, 1)
        if talk > 0.004 and self.said:
            red = self.failed[0]
            self.write(g, self.said, *line, mix(*RED, t) if red else ink, talk * come, 1, 1)
        n = self.rows()
        for i in range(n):
            tile = self.tiles[i] if i < n - 1 else None
            if tile and tile is self.raised:
                continue
            show = come * smooth((m - 0.10 - 0.25 * i / (i + 12)) / 0.50)
            y, x = (tile.y.x, tile.x.x) if tile else divmod(i, self.cols)
            mx, my = self.middle(x, y)
            # It fades before the edge of the flowing glass can reach it.
            show *= smooth(1 + (low - my - self.square / 2 - self.edge) / (0.35 * self.square))
            if show > 0.004:
                self.draw_square(g, tile, mx, my, show, ink, t)
        if self.raised:
            mx, my = self.middle(self.raised.x.x, self.raised.y.x)
            self.draw_square(g, self.raised, mx, my - 2 * u * self.loft.x, come, ink, t)
        # Find, on a plate like that of the squares.
        x, y, w, h = self.find_box()
        show = come * smooth((m - 0.34) / 0.50) * smooth(1 + (low - y - h - 5 * u) / (0.8 * h))
        if show > 0.004:
            more = self.swell() if self.aura.x else 0.0
            self.box(x - w - more, y - h - more, 2 * (w + more), 2 * (h + more), 11 * u + more)
            self.fill(g, ink, lerp(0.07, 0.15, max(self.near_find.x, clamp(self.aura.x))) * show)
            self.stroke(g, (255, 255, 255), 1.0 * u, lerp(0.20, 0.50, t) * (1 - clamp(self.aura.x)) * show)
            self.draw_find(g, x - w - 7 * u, y - self.tall / 2, 2 * w + 14 * u, ink, t, show)

    def draw_page(self, g, page, ink, t, seen, out):
        """A frame for each preview, set into the glass, and its window's title."""
        if not isinstance(page, Previews):
            return super().draw_page(g, page, ink, t, seen, out)
        u, now = self.u, page is self.pages[-1] and self.peeking is not None
        for i, (a, b, c, d) in enumerate(self.boxes(page)):
            show, lit = seen, self.glints[i].x if now else 0.0
            self.box(a, b, c - a, d - b, 10 * u)
            self.fill(g, ink, lerp(0.07, 0.20, lit) * show)
            self.stroke(g, (255, 255, 255), 1.0 * u, lerp(0.16, 0.62, lit) * show)
            cross = 0.0 if self.carried else lit    # the X makes room for itself
            self.write(g, page.titles[i], a + 5 * u, d - 21 * u, c - a - (10 + 15 * cross) * u,
                       20 * u, ink, lerp(0.72, 1.0, lit) * show, 2, 1)
            if cross > 0.01:
                x, y, r, on = c - 12.5 * u, d - 11.5 * u, 2.9 * u, self.on_cross and i == self.slot
                self.box(x - 7.5 * u, y - 7.5 * u, 15 * u, 15 * u, 7.5 * u)
                self.fill(g, mix(*RED, t) if on else ink, (0.95 if on else 0.14) * cross * show)
                for way in (1, -1):
                    self.line(x - r, y - r * way, x + r, y + r * way)
                    self.stroke(g, (255, 255, 255) if on else ink, 1.4 * u, cross * show)

    def draw_square(self, g, tile, x, y, show, ink, t):
        u, half = self.u, self.square / 2
        grown = tile.size.x if tile else 1.0
        lift = tile.near.x if tile else self.plus.x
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
            gp.SetImageAttributesColorMatrix(self.ghost, 0, 1, self.see_through, None, 0)
            gp.SetInterpolationMode(g, 7)
            gp.DrawImageRectRect(g, tile.icon.img, px, py, w, w, 0, 0, tile.icon.w, tile.icon.h,
                                 2, self.ghost, None, None)
        elif tile.name:
            self.write(g, tile.name[:2], x - half, y - half, 2 * half, 2 * half, ink, show, 0, 1)
        if mark > 0.02:
            w = (4 + 9 * clamp(mark - 1)) * u * clamp(mark)
            self.box(x - w / 2, y + a - 5.6 * u, w, 2.6 * u, 1.3 * u)
            self.fill(g, ink, lerp(0.62, 0.95, clamp(mark - 1)) * clamp(mark) * show)

    def wash(self, g, x, y, w, h, r, top, bottom, a, b):
        """A square with a colour that deepens downwards."""
        brush = P()
        gp.CreateLineBrush((F * 2)(x, y - 1), (F * 2)(x, y + h + 1), argb(top, a),
                              argb(bottom, b), 3, byref(brush))
        self.box(x, y, w, h, r)
        gp.FillPath(g, brush, self.path)
        gp.DeleteBrush(brush)

    def draw_mark(self, g, ink, alpha, r):
        """Four squares on the closed disc, in the family's line style."""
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
            if path.lower() in kept or at >= self.MOST - 1:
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
        if i == self.rows():
            return self.click_find()
        self.end_find()
        if i < len(self.tiles):
            self.wake(self.tiles[i])
        elif not self.picking:
            what = self.which()
            if not what:
                return
            self.picking = True
            self.errand("pick", ask_for, what)
        self.beware()
        self.scan_at = time.perf_counter() + 0.25
        self.linger(0.22)

    def which(self):
        n = self.ask([(1, 0, "Apps\u2026"), (2, 0, "Files\u2026")])
        return (None, "apps", "files")[n]

    def wake(self, tile):
        """Start it; or if it is open bring it forward; or if it is there already go on
        to its next window, or put its only one away."""
        tile.near.v += 5.0
        there = [h for h in tile.windows if user.IsWindow(h)]
        if not there:
            self.errand("open", launch, tile.path)
        elif user.GetForegroundWindow() not in there:
            self.show(there[0])
        elif len(there) > 1:
            self.show(there[-1])                    # the one furthest back, so all get a turn
        else:
            user.ShowWindowAsync(there[0], 6)

    @staticmethod
    def show(hwnd):
        if user.IsIconic(hwnd):
            user.ShowWindowAsync(hwnd, 9)
        user.SetForegroundWindow(hwnd)

    def carry(self, on):
        if on:
            self.scan_at = 0.0
            self.end_find()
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
        self.next, self.next_at, self.slot, self.on_cross = None, 0.0, None, False
        if tile not in self.tiles or len(tile.windows) < 2 or not self.opened:
            tile = None
        if tile is None and self.peeking is None:
            return
        self.peeking = tile
        self.peek_of = list(tile.windows) if tile else []
        if not tile:
            return self.turn(None)
        self.titles = [self.short(title(h), tile.name) for h in self.peek_of]
        x, y, w, h = self.widest()
        peek = Peek(self.hwnd, math.floor(x - w), math.floor(y - h), 2 * math.ceil(w) + 2,
                    2 * math.ceil(h) + 2, self.peek_of[:self.SHOWN])
        self.turn(Previews(tile, self.taller(), self.titles, peek))

    peek_of, titles = (), ()

    def lay(self, page):
        """The live pictures go where their frames are, and slide in under the squares
        with them."""
        px, py, hx, hy, out = (v.x for v in (self.px, self.py, self.hx, self.hy, self.drawer))
        s = self.size_now()
        left, first = px - hx + 26 * self.u * page.aside(), py - hy
        last = first + 2 * hy
        top = first - out if self.above else last + out - s * page.height
        first, last = (first - out, first) if self.above else (last - 6 * self.u * s, last + out)
        u, come = self.u, smooth((self.morph() - 0.22) / 0.45)
        alpha = page.clear() * come * smooth((out / page.height - 0.08) / 0.30)
        page.peek.place([(left + s * (a + 5 * u), top + s * (b + 5 * u), left + s * (c - 5 * u),
                          top + s * (d - 21 * u)) for a, b, c, d in self.boxes(page)],
                        first, last, round(255 * clamp(alpha)))

    @staticmethod
    def short(words_, name):
        """A window's title without the app's name at its end: that is known already."""
        head, dash, tail = words_.rpartition(" - ")
        tail, name = tail.lower(), name.lower()
        return head if dash and head.strip() and tail and (tail in name or name in tail) else words_

    def consider(self, row, slot):
        super().consider(row, slot)
        cross = self.cross_at(*cursor())
        if cross != self.on_cross:
            self.on_cross, self.dirty = cross, True

    def hover_with(self, keys=0, offer=5):
        """Something is being dragged across the dock. Says what would become of it here:
        on a preview nothing, as it is the window that should have it."""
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
        if slot is not None or not self.landing.files:
            return 0
        return 4 if offer & 4 else offer & 1

    over = None

    def take(self, paths, data, offer):
        self.add(paths)
        return 4 if offer & 4 else offer & 1

    def bring_up(self):
        """As the taskbar does: hold a file over an app, or over one of its previews, and
        that window comes forward for the file to be dropped there."""
        self.dwell_at = 0.0
        hwnd = self.over.windows[0] if isinstance(self.over, Tile) and self.over.windows else self.over
        if self.carried and hwnd and not isinstance(hwnd, Tile) and user.IsWindow(hwnd):
            self.raise_up(hwnd)
            self.brought, self.dirty = self.over, True

    @staticmethod
    def raise_up(hwnd):
        """To the front without the focus, which belongs to whoever is dragging."""
        if user.IsIconic(hwnd):
            user.ShowWindowAsync(hwnd, 4)
        if user.GetWindowLongPtrW(hwnd, -20) & 0x8:
            user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x4013)
        else:
            for place in (-1, -2):                  # over everything, then not for ever
                user.SetWindowPos(hwnd, place, 0, 0, 0, 0, 0x4013)

    def hovered(self):
        opening = self.open_at
        super().hovered()
        if self.open_at and not opening:
            self.scan_at = 0.0                      # be up to date by the time it is open
            self.listen()

    # -- what was found ------------------------------------------------------

    def looker(self, tell):
        return Starter(tell)

    def call(self):
        """The shortcut was pressed: Find comes up over whatever is in front, or goes again."""
        if self.finder:
            return self.end_find(give_back=True)
        if self.closing or self.pressed or any(w.engaged() for w in family):
            return                                  # a menu is open, or something is in hand
        self.summoned = not self.opened
        if self.away:                               # over a film or a presentation, too
            self.away = False
            self.arrive()
        self.unfurl()
        self.swept = -9.0                           # the rainbow's wave is enough
        self.seek()

    def engaged(self):
        return super().engaged() or self.summoned and self.finder is not None

    def seek(self):
        super().seek()
        if time.perf_counter() - self.known_at > 60:
            self.see_what_there_is(0.9)             # some may be new. Not while the glass moves

    def see_what_there_is(self, after=0.0):
        self.known_at = time.perf_counter()
        self.errand("known", read, after)

    def found(self, words_, items, count, done):
        super().found(words_, items, count, done)
        self.want_icons()

    def want_icons(self):
        """Have the icons of what is in view, and of a few that come next."""
        page = self.pages[-1] if self.finder and self.pages else None
        if not page or not page.lines:
            return
        first = max(0, int(min(page.at.x, page.at.to)))
        self.wanted = [k for k in (self.icon_key(one) for one, _ in page.items[first:first + page.lines + 2])
                       if k]
        for key in self.wanted:
            if key not in self.icons:
                self.icons[key] = None              # it is on its way
                self.jobs.put(("icon", self.icon_for, (key, self.small)))

    @staticmethod
    def icon_key(one):
        return {"app": one, "page": SETTINGS_APP}.get(one.kind)

    def icon_for(self, key, n):
        """On the thread that asks Windows. What is out of view again by then is not needed."""
        return picture(key, n) if key in self.wanted and n == self.small else False

    def learn_icon(self, key, n, raw):
        if raw and n == self.small and key in self.icons:
            icon = self.icons[key] = Surface(n, n)
            icon.bytes[:] = raw
            for old in [k for k in self.icons if k not in self.wanted][:max(0, len(self.icons) - 60)]:
                self.drop_icon(old)
        else:
            self.icons.pop(key, None)
            if raw is not None:                     # not needed then, or not of that size: and now?
                self.want_icons()
        self.dirty = True

    def drop_icon(self, key):
        icon = self.icons.pop(key)
        if icon:
            icon.close()

    def drop_icons(self):
        for key in list(self.icons):
            self.drop_icon(key)

    def tile_of(self, one):
        """Its square, if it is in the dock."""
        low = one.lower()
        return next((t for t in self.tiles if low in (t.path.lower(), (APPS + t.app).lower())
                     or one.exe and not t.app and one.exe == t.exe.lower()), None)

    def beside(self, page, one, when):
        tile = self.tile_of(one)
        return "Settings" if one.kind == "page" else "open" if tile and tile.windows else ""

    def about(self, page, one, when):
        room = 2 * self.HX - 56 * self.u - self.room_for(self.beside(page, one, when))
        return one.name if self.length(one.name, 1) > room else page.head

    def draw_file(self, g, page, one, when, box, ink, t, show):
        """One of the things that can be started."""
        u, (a, b, c, d), side = self.u, box, self.beside(page, one, when)
        mid, room, icon = (b + d) / 2, self.room_for(side), self.icons.get(self.icon_key(one))
        if icon:
            w = self.small
            self.draw_icon(g, icon, round(a + 8 * u), round(mid - w / 2), w, show)
        elif one.kind == "pc":
            self.draw_sign(g, one, a + 8 * u + self.small / 2, mid, ink, 0.85 * show)
        self.write(g, one.name, a + 34 * u, b, c - a - 39 * u - room, d - b, ink, 0.94 * show, 1)
        if side:
            self.write(g, side, c - room - 5 * u, b, room, d - b, ink, 0.64 * show, 2, 2)

    def draw_icon(self, g, icon, x, y, w, show):
        self.see_through[18] = clamp(show)
        gp.SetImageAttributesColorMatrix(self.ghost, 0, 1, self.see_through, None, 0)
        gp.SetInterpolationMode(g, 7)
        gp.DrawImageRectRect(g, icon.img, x, y, w, w, 0, 0, icon.w, icon.h, 2, self.ghost, None, None)

    def draw_sign(self, g, one, x, y, ink, alpha):
        """What can be done with the PC: a padlock, or the sign that is on every switch."""
        u, r = self.u, 3.3 * self.u if one == "pc:lock" else 6.2 * self.u
        gp.ResetPath(self.path)
        if one == "pc:lock":
            gp.AddPathArc(self.path, x - r, y - 6.5 * u, 2 * r, 2 * r, 180, 180)
            self.stroke(g, ink, 1.6 * u, alpha)
            self.box(x - 5.3 * u, y - 3.2 * u, 10.6 * u, 9 * u, 2 * u)
            self.fill(g, ink, alpha)
            return
        gp.AddPathArc(self.path, x - r, y - r, 2 * r, 2 * r, -55, 290)
        self.stroke(g, ink, 1.6 * u, alpha)
        self.line(x, y - 7.6 * u, x, y - 1.4 * u)
        self.stroke(g, ink, 1.6 * u, alpha)

    def start(self, one, another=False):
        """Bring it to the front if it is open, and start it if not, or if another is wanted."""
        tile = self.tile_of(one)
        there = [h for h in tile.windows if user.IsWindow(h)] if tile else []
        if there and not another:
            self.show(there[0])
        else:
            self.errand("open", begin, one)
        self.end_find(give_back=one == "pc:lock")   # all else takes the keyboard itself
        self.beware()
        self.scan_at = time.perf_counter() + 0.25
        self.linger(0.16)

    def show_place(self, one):
        """Ctrl + Enter."""
        self.start(one, another=True)

    def pick_out(self, slot):
        """A preview was clicked, or its X; or something that was found."""
        if self.peeking is FOUND:
            return self.start(self.path_at(slot))
        if slot >= len(self.peeking.windows):
            return
        hwnd, on_cross = self.peeking.windows[slot], self.cross_at(*cursor())
        if on_cross != self.press_cross:
            return                                  # slid off it, or onto it: think again
        self.scan_at = time.perf_counter() + 0.25
        if on_cross:
            user.PostMessageW(hwnd, 0x10, 0, 0)     # as its own X does: it may ask to save
            return
        self.show(hwnd)
        self.beware()
        self.linger(0.16)

    def press(self):
        self.press_cross = self.cross_at(*cursor())
        super().press()
        if self.hold_at:
            self.hold_at = time.perf_counter() + HOLD_S     # squares have no grips

    def menu(self):
        i, slot = self.row_at(*cursor()), self.slot_at(*cursor())
        tile = self.tiles[i] if i is not None and i < len(self.tiles) else None
        lines, there = [], []
        one = self.path_at(slot) if self.peeking is FOUND else None
        if one and one.kind != "pc":
            mine = self.tile_of(one)
            lines = [(40, 0, "Bring to the front" if mine and mine.windows else "Open")]
            if mine and mine.windows:
                lines.append((41, 0, "Open another"))
            if one.kind == "app" and not (mine and mine.kept):
                lines.append((42, 0, "Keep in the dock"))
            lines.append(None)
        if tile:
            there = [h for h in tile.windows if user.IsWindow(h)][:12]
            for k, h in enumerate(there):
                name = title(h).replace("&", "&&")
                lines.append((100 + k, 0, name if len(name) < 60 else name[:57] + "\u2026"))
            if there:
                lines.append(None)
            lines.append((1, 0, "Open another" if there else "Open"))
            if there:
                lines.append((2, 0, "Close all windows" if len(there) > 1 else "Close window"))
            lines += [(3, 0, "Remove from the dock") if tile.kept else (4, 0, "Keep in the dock"), None]
        if i == self.rows():                        # Find: what else is to bring it up
            for k, name in enumerate(KEYS):
                free = self.shortcut.free(name)
                lines.append((60 + k, 8 if name == self.shortcut.name else 0 if free else 1,
                              "Open with " + name + ("" if free else " (another app uses it)")))
            lines += [(59, 0 if self.shortcut.name else 8, "No shortcut"), None]
        lines += [(5, 8 if self.pinned else 0, "Keep the dock open"), None]
        lines += [(10 + k, 8 if abs(self.scale_f - val) < 0.01 else 0, label)
                  for k, (label, val) in enumerate(SIZES)]
        lines += [None, (30, 0, "Quit")]
        chosen = self.ask(lines)
        if tile not in self.tiles:
            tile = None                             # it went while the menu was open
        if one and chosen in (40, 41):
            self.start(one, another=chosen == 41)
        elif one and chosen == 42:
            self.end_find(give_back=True)
            if self.tile_of(one):
                self.keep(self.tiles.index(self.tile_of(one)))
            else:
                self.add([str(one)])
        elif chosen >= 100:
            self.show(there[chosen - 100])
            self.linger(0.22)
        elif chosen >= 59:
            self.shortcut.choose(["", *KEYS][chosen - 59])
            self.save_cfg()
        elif chosen == 5:
            self.pin()
        elif 10 <= chosen < 20:
            self.set_size(SIZES[chosen - 10][1])
        elif chosen == 30:
            self.quit()
        elif tile and chosen == 1:
            self.errand("open", launch, tile.path)
        elif tile and chosen == 2:
            for h in there:
                user.PostMessageW(h, 0x10, 0, 0)    # as its own X does: it may ask to save
            self.scan_at = time.perf_counter() + 0.4
        elif tile and chosen == 3:
            self.remove(self.tiles.index(tile))
        elif tile and chosen == 4:
            self.keep(self.tiles.index(tile))

    def set_size(self, scale):
        super().set_size(scale)
        self.fetch()

    def keep_on_screen(self):
        super().keep_on_screen()
        self.fetch()

    def close(self):
        self.jobs.put(None)                         # the thread that asks is done
        for t in self.tiles:
            t.drop_icon()
        self.drop_icons()
        gp.DisposeImageAttributes(self.ghost)
        super().close()
