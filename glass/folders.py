"""Your folders and files in a drop of liquid glass: the status ring's companion.

It rests as a small disc. Point at it and it flows open into a list; click a name
and that folder or file opens, as a double-click would open it. A folder that is
already open comes to the front instead.

Drop folders or files on it to add them, or click "Add". Dropped on a folder's name
they are copied into that folder, or moved with Shift held down. Point at a folder for a
moment and its newest files show, to open or to drag from there.

The shelf collects files from anywhere, attachments in emails too. Drag it off the glass
and all of them go together; then it is empty again.

Hold a name, or the grip at its right, and it comes loose: drag it up or down to
rearrange the list, or off the glass to copy it wherever it is dropped. Right-click a
name for the rest.

Drag the closed disc, or the handle at the top of the list, to place the widget.
Ctrl + wheel resizes it.
"""

import ctypes
import json
import math
import os
import sys
import threading
import time
from ctypes import byref, wintypes as wt

from .motion import Spring, clamp, lerp, mix, smooth
from .widget import (AIR, AMBER, FLAT, GREEN, INK, NEWS, RED, SCALE_MIN, SETTINGS, Beat, Widget,
                     around, family, shared)
from .windows import (F, I, P, U, Surface, argb, bind, com, cursor, gp, guid, listener, monitor_of,
                      ole, release, user)

STEP = 1.09                     # one notch of resizing
OPEN_S, SHUT_S = 0.10, 0.35     # how long to point at it, or away, before it moves
HOLD_S, GRIP_S = 0.32, 0.14     # how long to hold a name, or its grip, to free it
PEEK_S, NEXT_S = 0.45, 0.28     # how long to point before more shows, or changes
READY_S = 0.035                 # how long before it opens its pictures are made
SMALL_S = 1.2                   # and how long after it closed they are given back
NEWEST = 5                      # files shown of a folder, or of the shelf
SHELF = {"shelf": True}         # stands for that row
THICK, CORNER = 76, 30          # of an open list: its glass, and how round its corners are
VIOLET = ((190, 140, 255), (124, 70, 214))
TEAL = ((84, 214, 208), (0, 140, 142))
HUES = (AIR, AMBER, GREEN, VIOLET, RED, TEAL)
KINDS = {"pdf": RED, "doc": AIR, "docx": AIR, "xls": GREEN, "xlsx": GREEN, "xlsm": GREEN,
         "csv": GREEN, "ppt": AMBER, "pptx": AMBER, "jpg": TEAL, "jpeg": TEAL, "png": TEAL,
         "heic": TEAL, "zip": VIOLET, "msg": VIOLET, "eml": VIOLET}
SIZES = (("Small", 0.38), ("Medium", 0.50), ("Large", 0.66))

shell = bind("shell32", """
    ShellExecuteExW:ip DragQueryFileW:upupu SHGetKnownFolderPath:ipupp
    SHCreateItemFromParsingName:uwppp SHDoDragDrop:upppup SHParseDisplayName:uwpppp
    SHCreateShellItemArrayFromIDLists:uupp ILFree:vp
""")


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
    """Windows' own picker, for "folders", "files" or "apps", in a program of its own. It
    brings along much of Explorer, which would otherwise never leave."""
    import subprocess
    done = subprocess.run([sys.executable, "-m", __package__ + ".pick", what],
                          cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=0x08000000)
    return json.loads(done.stdout.decode("ascii") or "[]")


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


def parcels(paths):
    """Several as one, from wherever they are."""
    if len(paths) == 1:
        return parcel(paths[0])
    ids, many, data = (P * len(paths))(), P(), P()
    try:
        for i, path in enumerate(paths):
            if shell.SHParseDisplayName(path, None, byref(ids, i * ctypes.sizeof(P)), None, None):
                return None
        if shell.SHCreateShellItemArrayFromIDLists(len(paths), ids, byref(many)):
            return None
        com(many.value, 3, "upppp")(None, byref(guid("{B8C0BD9F-ED24-455C-83E6-D5390C4FE8C4}")),
                                    byref(guid("{0000010E-0000-0000-C000-000000000046}")),
                                    byref(data))
        return data.value
    finally:
        release(many.value)
        for one in ids:
            if one:
                shell.ILFree(one)


def put_in(folder, data, move):
    """Hand what was dropped to a folder. Windows does the copying or moving, just as
    if it had been dropped in that folder's window: with its progress, its questions
    about names that are taken, and Ctrl + Z in Explorer. Returns what Windows wants told
    to whoever gave it, which must be passed on as it is: told of a move too much, they
    would delete what is still being copied. None if the folder would not have it."""
    item, place, door, how = P(), P(), P(), 2 if move else 1
    keys = 4 if move else 8                         # Shift, or Ctrl
    try:
        if (shell.SHCreateItemFromParsingName(
                folder, None, byref(guid("{43826D1E-E718-42EE-BC55-A1E261C37BFE}")), byref(item))
                or com(item.value, 3, "upppp")(
                    None, byref(guid("{3981E224-F559-11D3-8E3A-00C04F6837D5}")),
                    byref(guid("{000214E6-0000-0000-C000-000000000046}")), byref(place))
                or com(place.value, 8, "uppp")(
                    None, byref(guid("{00000122-0000-0000-C000-000000000046}")), byref(door))):
            return None
        effect = U(how)
        com(door.value, 3, "upulp")(data, keys | 1, 0, byref(effect))
        if not effect.value & how:
            com(door.value, 5, "u")()
            return None
        effect = U(how)
        if com(door.value, 6, "upulp")(data, keys, 0, byref(effect)):
            return None
        return effect.value & how
    finally:
        for obj in (door.value, place.value, item.value):
            release(obj)


def newest(folder):
    """The files that came to a folder last, or changed in it: (path, when)."""
    found = []
    with os.scandir(folder) as listing:
        for f in listing:
            if (f.name.startswith(("~$", "."))
                    or f.name.lower().endswith((".tmp", ".crdownload", ".part", ".ini"))):
                continue                            # half a download, or a program's own
            if f.is_file():
                facts = f.stat()
                if not facts.st_file_attributes & 0x6:              # hidden, or Windows' own
                    found.append((max(facts.st_mtime, facts.st_ctime), f.path))
    found.sort(reverse=True)
    return [(path, when) for when, path in found[:NEWEST]]


def ago(when):
    """How long ago, in a word or two."""
    now, then = time.localtime(), time.localtime(when)
    past = time.time() - when
    if past < 60:
        return "now"
    if past < 3600:
        return "%d min" % (past // 60)
    days = (time.mktime(now[:3] + (12, 0, 0, 0, 0, -1))
            - time.mktime(then[:3] + (12, 0, 0, 0, 0, -1))) // 86000
    if days < 1:
        return "%d h" % (past // 3600)
    if days < 2:
        return "yesterday"
    if days < 7:
        return time.strftime("%a", then)
    return "%d %s" % (then.tm_mday, time.strftime("%b" if then.tm_year == now.tm_year else "%b %Y", then))


def arrived(place):
    """Wait for what is being written to a folder, such as attachments from an email,
    to be all there. Returns the files."""
    before, end = None, time.time() + 60
    while time.time() < end:
        time.sleep(0.25)
        now = {f.path: f.stat().st_size for f in os.scandir(place)}
        if now and now == before:
            return sorted(now)
        before = now
    return None


def still_there(paths):
    return [p for p in paths if os.path.exists(p)]


def coming(paths, folder):
    """Which of these would be new in a folder, and not in it already. None of them, if one
    is the folder itself."""
    home = folder.rstrip("\\/").lower()
    if any(p.rstrip("\\/").lower() == home for p in paths):
        return []
    return [p for p in paths if os.path.dirname(p).lower() != home]


def newest_with(folder, names):
    """The newest files of a folder, once Windows has put these there."""
    end = time.time() + 3
    time.sleep(0.2 if names else 0.8)
    while time.time() < end and not all(os.path.exists(os.path.join(folder, n)) for n in names):
        time.sleep(0.1)
    return newest(folder)


def tidy(place, kept):
    """Attachments that were on the shelf a day or more ago are not needed any more. Only
    the widget itself ever writes here."""
    import shutil
    for one in os.scandir(place):
        if (one.is_dir() and one.name.isdigit() and time.time() - one.stat().st_mtime > 86400
                and not any(p.startswith(one.path + os.sep) for p in kept)):
            shutil.rmtree(one.path, ignore_errors=True)
    return True


def downloads():
    """Where downloads go, which need not be the usual place."""
    name = P()
    if shell.SHGetKnownFolderPath(byref(guid("{374DE290-123F-4565-9164-39C4925E467B}")),
                                  0, None, byref(name)):
        return None
    out = ctypes.wstring_at(name.value)
    ole.CoTaskMemFree(name)
    return out


class Page:
    """What lies in the drawer: a folder's newest files, say. It stays until it has gone
    from sight, so that the glass never closes over nothing."""

    def __init__(self, whose, items, height, head=""):
        self.whose, self.items, self.height, self.head = whose, items, height, head
        self.seen = Spring(0.0, 0.26, 0.95, 0.004)
        self.seen.to = 1.0
        self.side = 0                               # where it comes from, or leaves to

    def clear(self):
        """How clear it is. Two pages are never both to be read."""
        return smooth(1.7 * self.seen.x - 0.7)

    def aside(self):
        """How far it still is from its place, as a part of the whole way."""
        return self.side * (1.0 - clamp(self.seen.x))

    def close(self):
        pass


class Landing:
    """What Windows talks to when something is dragged over the widget. It takes files and
    folders, and what is about to become a file, like an attachment that is still inside
    an email."""

    WANT = FORMATETC(15, None, 1, -1, 1)            # a list of files, in memory
    LOOSE = FORMATETC(user.RegisterClipboardFormatW("FileGroupDescriptorW"), None, 1, -1, 1)

    def __init__(self, widget):
        self.widget = widget
        self.takes = self.files = False             # anything it can use; real files
        self.own = ()                               # what is being given away just now
        self.address, self.kept = listener(
            "{00000122-0000-0000-C000-000000000046}", ("puln", self.enter), ("uln", self.over),
            ("", self.leave), ("puln", self.drop))

    def enter(self, me, data, keys, at, effect):
        self.files = not com(data, 5, "up")(byref(self.WANT))
        self.takes = self.files or not com(data, 5, "up")(byref(self.LOOSE))
        self.widget.carry(self.takes)
        return self.over(me, keys, at, effect)

    def over(self, me, keys, at, effect):
        effect[0] = self.widget.hover_with(keys, effect[0]) if self.takes else 0
        self.widget.due = 0.0                       # these are not messages: wake it
        return 0

    def leave(self, me):
        self.widget.carry(False)
        self.widget.due = 0.0
        return 0

    def drop(self, me, data, keys, at, effect):
        paths, got, offer = [], STGMEDIUM(), effect[0]
        if self.files and not com(data, 3, "upp")(byref(self.WANT), byref(got)):
            for i in range(shell.DragQueryFileW(got.handle, 0xFFFFFFFF, None, 0)):
                name = ctypes.create_unicode_buffer(
                    shell.DragQueryFileW(got.handle, i, None, 0) + 1)
                shell.DragQueryFileW(got.handle, i, name, len(name))
                paths.append(name.value)
            ole.ReleaseStgMedium(byref(got))
        self.over(me, keys, at, effect)
        self.widget.carry(False)
        if effect[0]:
            effect[0] = self.widget.take(paths, data, offer)
        return 0


# --- The widget ---------------------------------------------------------------

class Folders(Widget):
    """The disc that flows open into a list."""

    KIND, TITLE, FILE = "FluentFolders", "Folders", "folders.json"
    MOST = 12                                       # folders it holds

    def __init__(self):
        super().__init__()
        self.start_up()

    def begin(self, cfg):
        self.folders = [f for f in cfg.get("folders", []) if isinstance(f, dict)
                        and isinstance(f.get("path"), str)][:self.MOST]
        if "folders" not in cfg:
            first = downloads()
            self.folders = [{"path": first, "hue": 0}] if first else []
        self.tray = [p for p in cfg.get("shelf", []) if isinstance(p, str)]
        self.given = []                             # what the shelf last gave away
        self.opened = self.pinned = bool(cfg.get("open", False))

        # Motion. The two sides have springs of their own, the upright one slower:
        # the glass runs out sideways first and then down.
        self.hx, self.hy = Spring(0.0, 0.34, 0.78, 0.2), Spring(0.0, 0.42, 0.76, 0.2)
        self.open = Spring(float(self.opened), 0.46, 1.0, 0.002)    # 0 a disc, 1 a list
        # Each row has its own light. One that went from row to row would lie across
        # others on its way.
        self.lights = [Spring(0.0, 0.18, 1.0, 0.004) for _ in range(self.MOST + 2)]
        self.drawer = Spring(0.0, 0.40, 0.82, 0.2)  # how far the extra part is out
        self.springs += [self.hx, self.hy, self.drawer]
        self.edges = self.px, self.py, self.hx, self.hy, self.drawer
        self.slots = []                             # where each row is, counted in rows
        self.loft = Spring(0.0, 0.30, 0.60, 0.004)  # how high a loose row has risen
        self.sway = Spring(0.0, 0.26, 0.80, 0.1)    # and how far it leans aside
        self.glints = [Spring(0.0, 0.18, 1.0, 0.004) for _ in range(6)]
        self.pages = []                             # in the drawer; the last is the newest
        self.moving = [self.open, self.loft, self.sway] + self.lights + self.glints

        self.fonts, self.font_size, self.scrap = [], 0, None
        self.owed = 0.0                             # part of a notch of resizing
        self.scaling = False                        # it is on its way to another size
        self.loose = self.spread = self.early = False   # is the window oversized; are its
        self.small_at = 0.0                         # pictures for the list; and until when
        self.wary = self.carried = self.picking = False
        self.open_at = self.shut_at = self.unfurled = 0.0
        self.row = self.press_row = None
        self.raised, self.lifted = None, False      # the loose row; is it still in hand
        self.gap, self.held_by, self.hold_at = 0, 0.0, 0.0
        self.pane = (0.0, 0.0, 1.0, 1.0)            # where it is: middle, half its size
        self.reach = self.sent = None               # can it be copied; is it being so
        self.stayed = False                         # what was dragged was dropped here again
        # The extra part: a folder's newest files, or the shelf's, below the list or above.
        self.peeking = self.next = self.asked = None    # whose; whose next; who was asked
        self.next_at, self.was_y = 0.0, 0
        self.slot = self.press_slot = None          # the one pointed at, or pressed
        self.above, self.reserve = False, 0         # which side it opens on; room for it
        self.listed, self.known = [], {}            # what it shows; what folders had last
        self.target = None                          # where a dragged file would go
        self.bundle, self.ready = (), None          # files pressed on; those that are there
        self.failed = None, 0.0                     # a path that would not open; until when
        self.news = []

    def start_up(self):
        self.errand("tidy", tidy, self.store(), tuple(self.tray))

    @staticmethod
    def store():
        """Where attachments wait while they are on the shelf."""
        return os.path.join(SETTINGS, "Shelf")

    def _window(self):
        super()._window()
        self.landing = Landing(self)
        ole.RegisterDragDrop(self.hwnd, self.landing.address)

    def gone(self):
        ole.RevokeDragDrop(self.hwnd)
        super().gone()

    # -- settings ------------------------------------------------------------

    def first_size(self):
        """As big as the ring, to begin with."""
        try:
            with open(os.path.join(SETTINGS, "config.json"), encoding="utf-8") as f:
                return float(json.load(f)["scale"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0.5

    def sound(self, cfg):
        return isinstance(cfg, dict) and isinstance(cfg.get("folders", []), list)

    def settings(self):
        return {**super().settings(), "open": self.pinned, "folders": self.folders,
                "shelf": self.tray}

    # -- shape ---------------------------------------------------------------

    def first_place(self):
        """Just under the ring, or above it when there is no room below."""
        r, gap = self.radius(self.scale_f), 14 * self.dpr
        ring = next((w for w in family if w.KIND == "FluentStatusRing"), None)
        if not ring:
            left, top, right, bottom = monitor_of(0, 0)[2]
            return right - r - gap, (top + bottom) / 2
        x, y = ring.rest or ring.home
        away = ring.r0 + r + gap
        bottom = monitor_of(x, y)[2][3]
        return x, y + away if y + away + r < bottom else y - away

    def measure(self):
        """How big the list has to be, in whole pixels, for the names in it."""
        super().measure()
        self.u = self.dpr * lerp(0.94, 1.45, (self.scale_f - SCALE_MIN) / (self.SCALE_MAX - SCALE_MIN))
        u = self.u
        if self.font_size != u:
            self.font_size = u
            self.drop_fonts()
            face = P()
            for name in ("Segoe UI Variable Text", "Segoe UI"):
                if not gp.CreateFontFamilyFromName(name, None, byref(face)):
                    break
            for size in (13.5, 12.5, 11.0):
                font = P()
                gp.CreateFont(face, size * u, 0, 2, byref(font))
                self.fonts.append(font)
            gp.DeleteFontFamily(face)
        self.names = self.labels()
        room = max([self.length(n) for n in self.names + [self.adding()]])
        self.tall, self.edge, self.head = round(35 * u), round(10 * u), round(16 * u)
        self.HX = math.ceil(clamp(room + 78 * u, 225 * u, 306 * u) / 2)
        self.HY = math.ceil((self.tall * self.rows() + self.head + self.edge) / 2)
        self.reserve = self.extra(NEWEST)
        self.line_up()

    def length(self, words, font=0):
        if not self.scrap:
            self.scrap = Surface(1, 1)              # somewhere to measure text
        box = (F * 4)()
        gp.MeasureString(self.scrap.g, words, -1, self.fonts[font], (F * 4)(0, 0, 4000, 200),
                         self.format, box, None, None)
        return box[2]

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
        if self.carried and not self.sent:          # what is on the list cannot be added to it
            return "Drop to add"
        return "Add" if self.folders else "Add folders or files"

    def rows(self):
        """The list, the shelf, and Add while there is room for more."""
        return len(self.folders) + 1 + (len(self.folders) < self.MOST)

    def kind(self, row):
        """What a row is: "folder", "file", "shelf", "add", or None."""
        n = len(self.folders)
        if row is None or not 0 <= row < self.rows():
            return None
        if row < n:
            return "file" if self.folders[row].get("file") else "folder"
        return "shelf" if row == n else "add"

    # -- the extra part ------------------------------------------------------

    def extra(self, n):
        """How much taller the glass gets to show n files. Even, to keep its middle, and
        so the text, on whole pixels."""
        return 2 * round((24 + 28 * max(1, n) + 6) * self.u / 2)

    def taller(self):
        """How much it is taller now, or on its way to be."""
        return self.extra(len(self.listed)) if self.peeking else 0

    def shape(self):
        if not self.opened:
            return super().shape()
        (x, y), more = self.spot, self.taller()
        return x, y + (-more if self.above else more) / 2, self.HX, self.HY + more / 2

    def widest(self):
        """The largest it gets from here, for its window to have room for. The list itself
        never moves for the extra part."""
        x, y = self.spot
        return (x, y + (-self.reserve if self.above else self.reserve) / 2, self.HX,
                self.HY + self.reserve / 2)

    def upwards(self):
        """Whether the extra part has more room above the list than below it."""
        x, y = self.spot
        top, bottom = monitor_of(x, y)[2][1::2]
        below = bottom - (y + self.HY)
        return below < self.reserve + 4 * self.dpr and y - self.HY - top > below

    def best_side(self):
        """Before the extra part opens: is it on the best side, and has the window room for
        it there? One made for the other side would squeeze all that is in it."""
        if self.pages:
            return
        x, y, w, h = self.widest()
        room = self.W / 2 - 0.5 * self.margin, self.H / 2 - 0.5 * self.margin
        if (self.upwards() != self.above or not self.spread
                or abs(x - self.anchor[0]) + w > room[0]
                or abs(y - self.anchor[1]) + h > room[1]):
            self.layout()

    def body(self):
        """The glass as it is at this moment: middle, half width and height. The list and
        the drawer move by themselves, so neither ever shifts what lies on the other."""
        out = self.drawer.x
        return (self.px.x, self.py.x + (-out if self.above else out) / 2, self.hx.x,
                self.hy.x + out / 2)

    def morph(self):
        if not self.opened and self.open.x == 0.0:
            return 0.0                              # a disc, even while it changes its size
        return clamp((self.hx.x - self.r0) / max(1.0, self.HX - self.r0))

    def thick(self):
        return min(THICK * self.u, 0.94 * min(self.HX, self.HY))

    def lens(self):
        """The glass gets thicker as it opens."""
        return lerp(max(8.0, min(self.hx.x, self.hy.x, self.thick())), self.thick(), self.morph())

    def outline(self):
        w, h = (max(8.0, v) for v in self.body()[2:])
        round_ = max(self.r0, min(w, h)), max(CORNER * self.u, 0.5 * self.r0)
        return w, h, min(w, h, lerp(*round_, self.morph()))

    def felt_corner(self):
        return CORNER * self.u

    def give(self):
        return lerp(1.0, 0.22, clamp(self.open.x))

    def shade(self, fight):
        """Names need a calmer background than an icon does, above all where that is uneven."""
        o = self.morph()
        return lerp(0.14, 0.20, o) + lerp(0.42, 0.46, o) * fight + 0.8 * o * self.glass.uneven

    def haze(self):
        """What lies on it goes out of focus halfway between the disc and the list."""
        o = self.morph()
        return 1.9 * (4 * o * (1 - o)) ** 1.5 if self.hx.v else 0.0

    def plates(self, lens):
        if not self.raised:
            return FLAT * 2
        return (*[v / lens for v in self.pane], self.loft.x, 11 * self.u / lens, 0.0, 0.0) + FLAT

    def places(self):
        now = [self.body(), (*self.shape()[:2], self.r0, self.r0), (*self.home, self.r0, self.r0)]
        return now + [self.widest()] if self.spread else now

    def flowing(self):
        return not all(s.arrived() for s in self.edges)

    def layout(self):
        """The window has room for the disc, the list and everything the glass flows through
        in between, and it stays still meanwhile. Windows can show a window's new place or
        size and its new picture a frame apart, and that would flicker. What is drawn is no
        larger than the disc for as long as it rests."""
        self.measure()
        if not self.pages:
            self.above = self.upwards()
        now, disc = self.body(), (*self.home, self.r0, self.r0)
        self.anchor, (w, h) = around(disc, self.widest(), now)
        _, (least_w, least_h) = around(disc, self.widest())
        self.loose = w > least_w + 1 or h > least_h + 1
        more = self.room(self.thick())
        self.spread = self.opened or self.early or self.flowing()
        if self.spread:
            _, _, big_w, big_h = self.widest()
            self.picture((w + more, h + more), None, (max(big_w, now[2]), max(big_h, now[3])),
                         self.thick())
        else:
            r = self.r0 + self.room(self.r0)
            self.picture((w + more, h + more), (self.home[0] - self.anchor[0],
                                                self.home[1] - self.anchor[1], r, r),
                         (self.r0, self.r0), self.r0)

    def regrow(self):
        self.layout()
        return True

    def beside_home(self):
        """Where the list goes: over the disc, growing towards the open screen, but
        sooner another way than over a list that is open. Discs in the way count for less,
        as they can move."""
        (x, y), r = self.home, self.r0
        left, top, right, bottom = monitor_of(x, y)[2]
        across, down = 1 if x < (left + right) / 2 else -1, 1 if y < (top + bottom) / 2 else -1
        taken = [(box, 4.0 if is_open else 1.0) for _, box, is_open in self.others()]
        best = None
        for a, b in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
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

    def aim(self, jump=False):
        place = (*self.spot, self.HX, self.HY) if self.opened else (*self.home, self.r0, self.r0)
        for spring, to in zip(self.edges, (*place, self.taller() if self.opened else 0)):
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

    def drop_here(self):
        if not self.opened:
            self.wary = True                        # put down: do not spring open now
            return super().drop_here()
        self.rest, was = None, (self.home, self.spot)
        self.own = self.home = self.on_screen(*self.home)
        self.spot = self.on_screen(*self.spot, self.HX, self.HY)
        self.aim()
        if (self.home, self.spot) != was:
            self.layout()                           # it opens the other way from here
        self.save_cfg()

    # -- opening and closing -------------------------------------------------

    def widen(self):
        """Have the window and the pictures for the list ready. The others may have moved
        since last time: is this still the best way to open?"""
        spot, self.early = self.beside_home(), True
        if spot != self.spot or not self.spread:
            self.spot = spot
            self.layout()
        else:
            self.best_side()

    def unfurl(self):
        self.open_at = self.shut_at = 0.0
        if self.opened or self.closing:
            return
        if self.gliding:
            self.settle_down()
        self.widen()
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

    def furl(self):
        self.open_at = self.shut_at = 0.0
        if not self.opened or self.pinned:
            return
        self.peek_at(None)
        self.opened = self.early = False
        for s in (self.px, self.hx, self.py, self.hy):
            s.tune(0.32, 0.84)
        self.open.tune(0.30, 1.0)
        self.open.to = 0.0
        self.point(None)
        self.pop.v += 0.8
        self.light.v -= 4.0
        self.aim()
        self.back_at = time.perf_counter() + 0.45   # is it in the way of another now?

    def linger(self, long=SHUT_S):
        """Close in a while, unless something keeps it open."""
        self.due = 0.0
        if self.opened and not self.pinned:
            self.shut_at = time.perf_counter() + long
        elif self.pinned and self.peeking is not None:
            self.next, self.next_at = None, time.perf_counter() + long     # that part does

    def engaged(self):
        return self.held or self.carried

    # -- the drawer ----------------------------------------------------------

    def boxes(self, page):
        """Where the files are on a page, from its top left."""
        u = self.u
        top = 8 * u if self.above else -4 * u
        return [(9 * u, top + (22 + 28 * i) * u, 2 * self.HX - 9 * u, top + (50 + 28 * i) * u)
                for i in range(len(page.items))]

    def slots_of(self, whose):
        """Where each file is on the screen, with the drawer open: (path, box) pairs."""
        page = self.pages[-1]
        x, y = self.spot[0] - self.HX, self.spot[1] + self.HY
        if self.above:
            y -= 2 * self.HY + page.height
        return [(item[0], (x + a, y + b, x + c, y + d))
                for item, (a, b, c, d) in zip(page.items, self.boxes(page))]

    def slot_at(self, x, y):
        if not self.peeking or not self.pages or not self.opened:
            return None
        return next((i for i, (_, (a, b, c, d)) in enumerate(self.slots_of(self.peeking))
                     if a <= x < c and b <= y < d), None)

    def subject(self, row):
        """What a row has to show when it is pointed at, or None."""
        kind = self.kind(row)
        return self.folders[row] if kind == "folder" else SHELF if kind == "shelf" and self.tray else None

    def consider(self, row, slot):
        """The pointer is here: what should be showing in a moment?"""
        if slot != self.slot:
            self.slot, self.dirty = slot, True
            for i, s in enumerate(self.glints):
                s.to = float(i == slot)
        y = cursor()[1]
        nearer, self.was_y = (y - self.was_y) * (-1 if self.above else 1) > 0, y
        want = self.peeking
        if slot is None and row is not None and row >= 0 and not self.lifted:
            want = self.subject(row)
        if want is self.peeking:
            self.next_at = 0.0
        elif want is not self.next or not self.next_at or nearer and self.peeking is not None:
            # On its way to what is showing, a pointer may cross other rows.
            self.next = want
            self.next_at = time.perf_counter() + (PEEK_S if self.peeking is None else NEXT_S)
            self.look_into(want)

    def look_into(self, whose):
        """Ask a folder early what it has, to have it when it is wanted."""
        if whose is not None and whose is not SHELF:
            self.errand("newest", newest, whose["path"])

    def peek_at(self, whose):
        """Show what a folder or the shelf has, or nothing any more."""
        self.next, self.next_at, self.slot, self.asked = None, 0.0, None, None
        if whose is not None and not self.opened:
            whose = None
        if whose is None and self.peeking is None:
            return
        if whose is SHELF:
            self.listed = [(p, None) for p in reversed(self.tray[-NEWEST:])]
            whose = SHELF if self.tray else None
        elif whose is not None:
            if whose["path"] not in self.known:
                self.asked = whose                  # hear() goes on when it answers
                return
            self.listed = self.known[whose["path"]] or []
        self.peeking = whose
        self.turn(Page(whose, list(self.listed), self.taller(), self.heading()) if whose else None)

    def turn(self, page):
        """Another page for the drawer; or none, and it closes with what is in it."""
        if page:
            self.best_side()
            side = 1
            for old in self.pages:
                if old.whose is page.whose:         # only what it holds has changed
                    old.seen.jump(0.0)
                    page.seen.jump(1.0)
                else:
                    side = 1 if self.rank(page.whose) > self.rank(old.whose) else -1
                    old.seen.to, old.side = 0.0, -side
            page.side = side
            if self.drawer.x < 0.25 * page.height:
                page.seen.jump(1.0)                 # it comes out with the drawer
            self.pages.append(page)
        for s in self.glints:
            s.to = 0.0
        out = self.taller() > self.drawer.x
        self.drawer.tune(0.40 if out else 0.36, 0.82 if out else 0.96)
        self.dirty = True
        self.aim()

    def rank(self, whose):
        """Its place in the list, to know from which side its page comes."""
        return next((i for i, f in enumerate(self.folders) if f is whose), len(self.folders))

    def heading(self):
        """The line above the files."""
        if self.peeking is SHELF:
            n = len(self.tray)
            return "On the shelf" if n <= NEWEST else "On the shelf, the last %d of %d" % (NEWEST, n)
        where = next((name for name, f in zip(self.names, self.folders) if f is self.peeking), "")
        if self.known.get(self.peeking["path"]) is None:
            return "Can\u2019t look into " + where
        return ("Newest in " if self.listed else "No files in ") + where

    # -- frame ---------------------------------------------------------------

    def inks(self):
        return self.moving + self.slots + [p.seen for p in self.pages]

    def tend(self, now):
        while self.news:
            self.hear(*self.news.pop(0))
        if self.open_at and not self.pressed:
            if now >= self.open_at:
                self.unfurl()
            elif now >= self.open_at - READY_S and not self.early:
                self.widen()
        if self.hold_at and now >= self.hold_at:
            self.lift()
        if self.lifted:
            self.guide()
        if self.next_at and now >= self.next_at:
            self.peek_at(self.next)
        if self.peeking is not None and self.pressed and self.moved:
            self.peek_at(None)
        if self.shut_at and now >= self.shut_at and not self.busy():
            self.furl()
        if self.failed[0] and now >= self.failed[1]:
            self.failed, self.dirty = (None, 0.0), True

    def busy(self):
        """Whether a hand is on it."""
        return self.hover and not self.wary or self.pressed or self.carried or self.held

    def settle(self, now, active):
        # What lies on the glass is placed by its edges, so it moves whenever they do.
        flowing = self.flowing()
        self.dirty |= flowing and (self.opened or self.morph() > 0.0 or not self.hx.arrived())
        shut = self.drawer.to == 0.0 and self.drawer.x < 1.0
        for page in [p for p in self.pages if shut or p.seen.x == p.seen.to == 0.0]:
            page.close()
            self.pages.remove(page)
            self.dirty = True
        if self.raised and not self.lifted and self.loft.x == 0.0:
            self.raised = None                      # it has settled back in
        self.scaling &= flowing
        if flowing or self.opened or self.open_at or self.pages:
            self.small_at = now + SMALL_S
        elif self.loose or self.spread and now >= self.small_at:
            self.early = False
            self.layout()                           # no larger than it need be
        if self.loose and not flowing:
            self.layout()
        return False

    def times(self, now):
        return (self.open_at - READY_S if self.open_at and not self.early else self.open_at,
                self.hold_at, self.failed[1], self.next_at, 0.0 if self.busy() else self.shut_at,
                self.small_at if self.spread and not self.opened else 0.0)

    # -- contents ------------------------------------------------------------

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

    def write(self, g, words, x, y, w, h, colour, alpha=1.0, font=0, side=0):
        """`side` is 0 for the left, 1 for the middle, 2 for the right."""
        gp.SetSolidFillColor(self.brush, argb(colour, alpha))
        if side:
            gp.SetStringFormatAlign(self.format, side)
        gp.DrawString(g, words, -1, self.fonts[font], (F * 4)(x, y, w, h), self.format, self.brush)
        if side:
            gp.SetStringFormatAlign(self.format, 0)

    origin = 1.0, 0.0, 0.0

    def draw_content(self, g, now, t):
        ink, m = mix(*INK, t), self.morph()
        self.view_from(g)
        here = 1 - smooth((m - 0.02) / 0.36)
        if here > 0.004:
            # The mark goes along with the disc's size; as the disc opens, it grows a little.
            self.draw_mark(g, ink, here, self.r0 * (1 + 0.45 * m) if m or self.opened else self.hx.x)
        come = smooth((m - 0.05) / 0.45)
        if come <= 0.004:
            return
        # What lies on the glass grows and shrinks with it, held by the top left corner:
        # nothing is ever cut off, and there is always something there.
        s, out, middle = self.size_now(), self.drawer.x, self.body()[1]
        left, top = -self.hx.x, self.py.x - self.hy.x - middle
        self.origin = s, left, top
        for page in self.pages:
            # A page hangs on the far edge of the drawer and slides in under the list.
            y = top - out if self.above else top + 2 * self.hy.x + out - s * page.height
            seen = page.clear() * come * smooth(out / (0.30 * page.height))
            if seen > 0.004:
                edge = 0.0 if self.above else 6 * self.u * s    # the list ends a little sooner
                gp.SetClipRect(g, left, top - out if self.above else top + 2 * self.hy.x - edge,
                               2 * self.hx.x, out + edge, 0)    # hidden under the list
                self.view_from(g, s, left + 26 * self.u * page.aside(), y)
                self.draw_page(g, page, ink, t, seen, out / s)
                self.view_from(g)
                gp.ResetClip(g)
        self.view_from(g, s, left, top)
        self.draw_list(g, ink, t, m, come, 2 * self.hy.x / s)
        self.view_from(g)

    def size_now(self):
        """How large what lies on the list is, compared to what it will be. It is never
        larger, as when the glass overshoots, unless the list is on its way to a smaller size."""
        s = self.hx.x / self.HX
        return s if self.scaling else min(1.0, s)

    def under(self, page, top, bottom, out):
        """How much of a piece of a page has come out from under the list."""
        high = bottom - top
        room = out - top if self.above else bottom - (page.height - out)
        return smooth((room - 0.15 * high) / (0.75 * high))

    def draw_list(self, g, ink, t, m, come, low):
        u, tall, top, width = self.u, self.tall, self.head, 2 * self.HX
        self.box(self.HX - 15 * u, 6.2 * u, 30 * u, 3.6 * u, 1.8 * u)   # the handle
        self.fill(g, ink, 0.24 * come)
        above, left = None, 0.0
        for i in range(self.rows()):
            show = come * smooth((m - 0.10 - 0.25 * i / (i + 9)) / 0.50)
            last = i >= len(self.folders)
            y = top + (i if last else self.slots[i].x) * tall
            show *= smooth((low - y - 0.72 * tall) / (0.28 * tall + self.edge * 0.9))
            if show <= 0.004:
                continue
            lit = self.lights[i].x
            if lit > 0.004:
                self.box(7 * u, y + u, width - 14 * u, tall - 2 * u, 11 * u)
                self.fill(g, ink, lerp(0.13, 0.10, t) * lit * show)
            if i == len(self.folders):
                self.draw_shelf(g, left, y, width, ink, show)
            elif last:
                takes = self.carried and not self.sent
                self.draw_plus(g, ink, left + 26.5 * u, y + tall / 2, (0.95 if takes else 0.60) * show)
                self.write(g, self.adding(), left + 41 * u, y, width - 52 * u, tall, ink,
                           (1.0 if takes else 0.66) * show)
            elif self.folders[i] is self.raised:
                above = i, y, show                  # over the others, so after them
            else:
                near = lit * (not self.carried)     # nothing to grip with a hand full
                self.draw_row(g, i, left, y, width, ink, t, show, 0.50 * near)
        if above:
            i, y, show = above
            up, x, (s, from_x, from_y) = self.loft.x, self.HX + self.sway.x, self.origin
            y += tall / 2 - 1.5 * u * up
            k = s * (1 + 0.035 * up)
            x, y = from_x + s * x, from_y + s * y
            self.pane = x, y, (self.HX - 7 * u) * k, (tall / 2 - u) * k
            self.view_from(g, k, x, y)
            self.box(7 * u - self.HX, u - tall / 2, width - 14 * u, tall - 2 * u, 11 * u)
            gp.SetCompositingMode(g, 1)             # it covers the names it passes over
            self.fill(g, ink, 0.0 if self.glass.chip else 0.16 * clamp(up))
            gp.SetCompositingMode(g, 0)
            self.draw_row(g, i, -self.HX, -tall / 2, width, ink, t, show, 0.50 + 0.35 * clamp(up))

    def draw_row(self, g, i, left, y, width, ink, t, show, grip):
        f, u, tall = self.folders[i], self.u, self.tall
        hue, mid = mix(*HUES[f.get("hue", 0) % len(HUES)], t), y + tall / 2
        if f is self.sent:
            show *= 0.45
        if f.get("file"):
            self.draw_sheet(g, hue, left + 20 * u, mid - 8 * u, show)
        else:
            self.draw_folder(g, hue, left + 18 * u, mid - 7 * u, 17 * u, 14 * u, show)
        gone, name = self.failed[0] == f["path"], self.names[i]
        if self.carried and self.target and self.target[0] is f:
            name = ("Move to " if self.target[1] else "Copy to ") + name
        self.write(g, "Can\u2019t find it" if gone else name, left + 41 * u, y,
                   width - 72 * u, tall, mix(*RED, t) if gone else ink, show)
        if grip > 0.004:
            x = left + width - 27 * u
            for dy in (-3.4 * u, 0, 3.4 * u):
                self.box(x, mid + dy - 0.75 * u, 10.5 * u, 1.5 * u, 0.75 * u)
                self.fill(g, ink, grip * show)

    def draw_shelf(self, g, left, y, width, ink, show):
        """A tray with papers on it, and how many."""
        u, mid, n = self.u, y + self.tall / 2, len(self.tray)
        over = self.to_shelf()
        show *= 0.45 if self.sent is SHELF else 1.0 if n or over else 0.66
        for x, dy, w, h, a in ((18, 1.0, 17, 6.4, 1.0), (20.5, -2.9, 12, 1.7, 0.62),
                               (22.5, -6.2, 8, 1.7, 0.40)):
            self.box(left + x * u, mid + dy * u, w * u, h * u, 0.4 * h * u)
            self.fill(g, ink, a * show)
        self.write(g, "Put on the shelf" if over else "Shelf", left + 41 * u, y, width - 72 * u,
                   self.tall, ink, show)
        if n and not over:
            w = (17 if n < 10 else 23) * u
            self.box(left + width - 17 * u - w, mid - 8.5 * u, w, 17 * u, 8.5 * u)
            self.fill(g, ink, 0.18 * show)
            self.write(g, str(n), left + width - 17 * u - w, mid - 9 * u, w, 18 * u, ink, show, 2, 1)

    def draw_page(self, g, page, ink, t, seen, out):
        """A line that says what it is, and the files."""
        u, top, now = self.u, 8 * self.u if self.above else -4 * self.u, page is self.pages[-1]
        head = page.head
        if now and self.peeking is not None and self.slot is not None and self.slot < len(page.items):
            head = os.path.basename(page.items[self.slot][0])   # in full, if it was cut short
        if now and self.landing.own and self.target and not self.to_shelf():
            head = "Let go of Shift to copy it" if self.target[1] else "Hold Shift to move it instead"
        self.write(g, head, 17 * u, top, 2 * self.HX - 34 * u, 21 * u, ink,
                   0.66 * seen * self.under(page, top, top + 21 * u, out), 2)
        for i, ((path, when), (a, b, c, d)) in enumerate(zip(page.items, self.boxes(page))):
            show = seen * self.under(page, b, d, out)
            if show <= 0.004:
                continue
            lit = self.glints[i].x if now else 0.0
            if lit > 0.004:
                self.box(a, b + 0.5 * u, c - a, d - b - u, 8 * u)
                self.fill(g, ink, lerp(0.13, 0.10, t) * lit * show)
            name = os.path.basename(path)
            hue = mix(*KINDS.get(name.rpartition(".")[2].lower(), INK), t)
            mid = (b + d) / 2
            self.box(a + 11 * u, mid - 6.5 * u, 10.5 * u, 13 * u, 2.2 * u)
            self.fill(g, hue, 0.45 * show)
            for k, long in enumerate((5.5, 5.5, 3.5)):
                self.box(a + 13.5 * u, mid + (-3.2 + 2.8 * k) * u, long * u, 1.2 * u, 0.6 * u)
                self.fill(g, hue, show)
            side = ago(when) if when else os.path.basename(os.path.dirname(path))
            if not when and path.startswith(self.store()):
                side = "from an email"
            room = min(78 * u, self.length(side, 2) + 4 * u)
            self.write(g, name, a + 27 * u, b, c - a - 32 * u - room, d - b, ink, 0.94 * show, 1)
            self.write(g, side, c - room - 5 * u, b, room, d - b, ink, 0.64 * show, 2, 2)

    def draw_mark(self, g, ink, alpha, r):
        """The folder on the closed disc, in the ring's own line style."""
        w, h, pen = 0.86 * r, 0.68 * r, max(1.6 * self.dpr, 0.072 * r)
        self.tabbed(-w / 2, -h / 2 - 0.01 * r, w, h)
        self.fill(g, ink, 0.14 * alpha)
        self.stroke(g, ink, pen, alpha)
        y = -h / 2 + 0.40 * h
        self.line(-w / 2 + pen, y, w / 2 - pen, y)
        self.stroke(g, ink, pen * 0.8, 0.55 * alpha)

    def draw_folder(self, g, hue, x, y, w, h, alpha):
        self.tabbed(x, y, w, h)
        self.fill(g, hue, 0.52 * alpha)
        self.box(x, y + 0.34 * h, w, 0.66 * h, 0.15 * h)
        self.fill(g, hue, alpha)

    def draw_sheet(self, g, hue, x, y, alpha):
        u = self.u
        self.box(x, y, 13 * u, 16 * u, 2.6 * u)
        self.fill(g, hue, 0.52 * alpha)
        for i, long in enumerate((7, 7, 4.5)):
            self.box(x + 3 * u, y + (4 + 3.4 * i) * u, long * u, 1.5 * u, 0.7 * u)
            self.fill(g, hue, alpha)

    def draw_plus(self, g, ink, x, y, alpha):
        u = self.u
        for dx, dy in ((5.2 * u, 0), (0, 5.2 * u)):
            self.line(x - dx, y - dy, x + dx, y + dy)
            self.stroke(g, ink, 1.7 * u, alpha)

    # -- folders -------------------------------------------------------------

    def add(self, paths):
        """Put folders or files on the list. Nothing happens to them themselves."""
        known = {f["path"].lower().rstrip("\\/") for f in self.folders}
        before = len(self.folders)
        for path in paths:
            low = path.lower().rstrip("\\/")
            if low in known or len(self.folders) >= self.MOST:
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
        out = self.where() if self.lifted else self.MOST
        for i, slot in enumerate(self.slots):
            if i != out:
                k = i - (i > out)
                slot.to = float(k + (self.lifted and k >= self.gap))

    def where(self):
        """The loose row's place in the list."""
        return next(i for i, f in enumerate(self.folders) if f is self.raised)

    def to_shelf(self):
        """Whether what is in hand would go on the shelf if it were let go of now."""
        return ((self.carried or self.lifted) and isinstance(self.target, tuple)
                and self.target[0] is SHELF)

    def lift(self):
        """Held long enough: the ripple is running, and now the row comes loose."""
        i, self.hold_at, self.target = self.press_row, 0.0, None
        self.raised, self.lifted, self.gap, self.reach = self.folders[i], True, i, None
        self.held_by = (self.press_at[1] - self.spot[1] + self.HY - self.head) / self.tall - i
        self.slots[i].tune(0.07, 1.0)               # it keeps to the finger
        self.loft.to, self.glow.to = 1.0, 0.35
        self.loft.v += 3.0
        self.light.v += 2.5
        self.point(None)
        self.errand("reach", os.path.exists, self.raised["path"])

    def guide(self):
        """The loose row follows the pointer; the others make room where it is. The shelf
        takes it as well."""
        x, y = cursor()
        last, row = len(self.folders) - 1, self.row_at(x, y)
        over = self.kind(row) == "shelf"
        if over != self.to_shelf():
            self.target, self.dirty = (SHELF, False) if over else None, True
            self.point(row if over else None)
        at = (y - self.spot[1] + self.HY - self.head) / self.tall - self.held_by
        at = clamp(at, -0.3, last + (0.1 if over else 0.3))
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
        entry, self.target = self.raised, None
        self.pressed = False
        user.ReleaseCapture()
        self.put_down(keep=False)
        self.pop.to = 1.0
        self.send([entry["path"]] if self.reach else [], entry)

    def send_files(self):
        """The shelf, or one of the files that are showing, is dragged away."""
        if self.ready is None:
            return                                  # not known yet whether they are there
        paths, asked, self.bundle = self.ready, self.bundle, ()
        whole = asked == tuple(self.tray) and self.press_slot is None
        off_shelf = whole or self.peeking is SHELF      # asked now, as a drop can change what shows
        self.pressed = False
        user.ReleaseCapture()
        self.pop.to, self.glow.to = 1.0, 0.0
        if not self.send(paths, SHELF if whole else None) or not off_shelf:
            return
        if whole:
            # Emptied, so that yesterday's files never go out with tomorrow's.
            self.given, self.tray = self.tray, [p for p in self.tray if p not in asked]
        else:
            self.tray = [p for p in self.tray if p not in paths]
        self.save_at = time.perf_counter() + 0.6
        if self.peeking is SHELF:
            self.peek_at(SHELF)

    def send(self, paths, who):
        """Let Windows carry them, as from a folder's window, to be copied wherever they
        are dropped. Returns whether they were, other than on the shelf or the list, which
        only take note of them."""
        data = parcels(paths) if paths else None
        if not data:
            self.fail(who["path"] if who and "path" in who else "")
            return False
        effect, self.sent, self.landing.own, self.hover = U(), who, tuple(paths), False
        self.stayed = False
        self.linger()                               # out of the way of what is below it
        try:
            with Beat(self.hwnd):
                end = shell.SHDoDragDrop(self.hwnd, data, None, 1, byref(effect))
        finally:
            release(data)
            self.sent, self.landing.own, self.dirty = None, (), True
        if self.inside(*cursor()):
            self.hovered()                          # the pointer is here, even if it rests
        return end == 0x40100 and bool(effect.value) and not self.stayed

    def copy(self, path):
        """Onto the clipboard, to be pasted in a folder or an email."""
        data = parcel(path)
        if data:
            ole.OleSetClipboard(data)
            ole.OleFlushClipboard()                 # it lasts even if the widget closes
            release(data)
            self.pop.v += 0.5

    def carry(self, on):
        """Something is being dragged over the widget, or no longer is."""
        self.carried, self.dirty = on, True
        self.glow.to = 0.35 if on else 0.0
        self.trail = (0.0, 0.0)
        if on:
            self.target = None
            self.unfurl()
        else:
            self.point(None)
            self.linger()

    def hover_with(self, keys, offer):
        """Something is being dragged across the list. Lights where it would go, and
        returns what would happen to it: 1 a copy, 2 a move, 4 only a mention of it."""
        x, y = cursor()
        # A list that is still opening must not catch what was meant for the disc.
        ready = time.perf_counter() - self.unfurled > 0.35
        row = self.row_at(x, y) if ready else None
        kind, own, was = self.kind(row), self.landing.own, self.target
        mention = 4 if offer & 4 else offer & 1
        self.target, effect, self.next_at = None, 0, 0.0
        if kind == "folder":
            folder = self.folders[row]
            if not own or coming(own, folder["path"]):
                move = bool(keys & 4 and self.landing.files and (offer & 2 or own))
                self.target, effect = (folder, move), offer & 2 if move and not own else offer & 1
        elif kind == "shelf":
            if self.sent is not SHELF:
                self.target, effect = (SHELF, False), mention if self.landing.files else offer & 1
        elif self.landing.files and len(self.folders) < self.MOST and not self.sent:
            row, effect = len(self.folders) + 1, mention
        if not effect:
            self.target = row = None
        if self.target != was:
            self.dirty = True
        self.point(row)
        return effect

    def take(self, paths, data, offer):
        """It was dropped: into a folder, on the shelf, or on the list."""
        target, self.target = self.target, None
        self.stayed = target is None or target[0] is SHELF
        if target is None:
            self.add(paths)
            return 4 if offer & 4 else offer & 1
        whose, move = target
        self.linger(2.6)
        if whose is SHELF:
            if paths:
                self.shelve(paths)
            else:
                self.gather(data)
            return 1 if not self.landing.files else 4 if offer & 4 else offer & 1
        fresh = coming(paths, whose["path"])
        if paths and not fresh:
            self.sx.v += 1.2                        # it is in there already
            return 0
        # Of our own, only those go that are not there yet; what others give goes as it is.
        some = parcels(fresh) if self.landing.own and len(fresh) < len(paths) else None
        done = put_in(whose["path"], some or data, move)
        release(some)
        if done is None:
            self.fail(whose["path"])
            return 0
        self.pop.v += 0.9
        for folder in [whose["path"]] + [os.path.dirname(p) for p in fresh if move]:
            self.forget(folder)
        # And there it is, on top.
        self.errand("later", newest_with, whose["path"], [os.path.basename(p) for p in fresh])
        return 1 if self.landing.own else done

    def forget(self, folder):
        """What was known of a folder is not so any more."""
        low = folder.rstrip("\\/").lower()
        for path in [p for p in self.known if p.rstrip("\\/").lower() == low]:
            del self.known[path]

    def shelve(self, paths):
        """Onto the shelf: only their names, the files stay where they are."""
        have = {p.lower() for p in self.tray}
        fresh = [p for p in paths if p.lower() not in have]
        self.tray = (self.tray + fresh)[-99:]
        if fresh:
            self.pop.v += 0.9
            self.save_at = time.perf_counter() + 0.6
        self.peek_at(SHELF)

    def gather(self, data):
        """Attachments are not files yet: let Windows make them, in a place of ours."""
        place = os.path.join(self.store(), str(time.time_ns()))
        try:
            os.makedirs(place)
        except OSError:
            return
        if put_in(place, data, False) is not None:
            self.errand("arrived", arrived, place)

    def errand(self, what, work, *args):
        """Something that may take its time, off the thread that draws."""
        def run():
            try:
                out = work(*args)
            except (OSError, ValueError):
                out = None
            self.news.append((what, args, out))
            user.PostMessageW(self.hwnd, NEWS, 0, 0)
        user.AllowSetForegroundWindow(0xFFFFFFFF)   # what opens may come to the front
        threading.Thread(target=run, daemon=True).start()

    def hear(self, what, args, out):
        if what == "pick":
            self.picking = False
            if out:
                self.add(out)
        elif what == "reach":
            if self.raised and self.raised["path"] == args[0]:
                self.reach = bool(out)
        elif what == "ready":
            if args[0] == self.bundle:
                self.ready = out or []
        elif what in ("newest", "later"):
            self.learn(args[0], out, what == "later")
        elif what == "arrived":
            if out:
                self.shelve(out)
        elif what == "tidy":
            pass
        elif not out:
            self.fail(args[0])
        elif what == "copy":
            self.copy(args[0])

    def learn(self, path, files, show):
        """A folder said what is new in it."""
        changed = self.known.get(path, 0) != files
        self.known[path] = files
        if self.asked is not None and self.asked["path"] == path:
            whose = self.asked
            if self.subject(self.row) is whose:
                self.peek_at(whose)
        elif self.peeking not in (None, SHELF) and self.peeking["path"] == path:
            if changed:
                self.peek_at(self.peeking)
        elif show and self.opened:
            # Something was just put there. Show it, unless something else is pointed at.
            whose = next((f for f in self.folders if f["path"] == path), None)
            if self.subject(self.row) in (None, whose):
                self.peek_at(whose)

    def fail(self, path):
        """Say on its row that something is not where it was."""
        self.failed, self.dirty = (path, time.perf_counter() + 2.2), True
        self.sx.v += 1.2
        self.unfurl()
        self.linger(2.2)

    def choose(self, i):
        """A row was clicked."""
        if self.kind(i) == "shelf":
            self.peek_at(SHELF)                     # no need to wait for it
            return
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

    def row_at(self, x, y):
        if not self.opened or not self.inside(x, y):
            return None
        i = math.floor((y - self.spot[1] + self.HY - self.head) / self.tall)
        return i if 0 <= i < self.rows() else None

    def point(self, row):
        """Light a row, while the one before it goes out."""
        if row == self.row:
            return
        for i, light in enumerate(self.lights):
            light.to = float(i == row)
        self.row = row

    def hovered(self):
        x, y = cursor()
        self.track()
        if self.pressed:
            if self.lifted:
                (mx, my, w, h), gap = self.shape(), 10 * self.dpr
                if abs(x - mx) > w + gap or abs(y - my) > h + gap:
                    self.send_out()
            elif self.bundle:
                if self.strayed():
                    self.send_files()
            elif not self.moved and self.strayed():
                if self.hold_at:
                    self.lift()                     # dragged: no need to hold it as well
                elif self.press_slot is None:       # slid off a preview: a change of mind
                    self.moved = True
                    self.point(None)
            return
        if self.opened:
            self.shut_at = 0.0 if not self.wary else self.shut_at
            self.point(self.row_at(x, y))
            if not self.wary:
                self.consider(self.row_at(x, y), self.slot_at(x, y))
        elif not self.wary and not self.open_at and self.inside(x, y):
            self.open_at = time.perf_counter() + OPEN_S
            self.pop.to = 1.03

    def left(self):
        self.hover = self.wary = False
        self.open_at = self.next_at = 0.0
        if not self.pressed:
            self.pop.to = 1.0
            self.point(None)
            self.linger()

    def press(self):
        x, y = cursor()
        if not self.inside(x, y) or self.closing:
            return
        super().press()
        self.open_at, self.stir = 0.0, 0.0
        self.press_row, now = self.row_at(x, y), time.perf_counter()
        self.press_slot = self.slot_at(x, y)
        self.bundle, self.ready = self.held_files(), None
        if self.bundle:
            self.errand("ready", still_there, self.bundle)
        if now - self.unfurled < 0.25:
            self.press_row = None                   # just opening: it is still the disc
        elif self.press_row is not None and self.press_row < len(self.folders):
            on_grip = x > self.px.to + self.HX - 36 * self.u
            self.hold_at, self.stir = now + (GRIP_S if on_grip else HOLD_S), 1.0
        self.pop.to = 1.0 + 0.055 * self.r0 / max(self.body()[2:])

    def let_go(self, click):
        if not self.pressed:
            return
        self.pressed, self.hold_at, self.bundle = False, 0.0, ()
        user.ReleaseCapture()
        self.sx.to = self.sy.to = self.glow.to = 0.0
        self.pop.to = 1.0
        if self.lifted:
            entry, on_shelf = self.raised, click and self.to_shelf()
            self.put_down(keep=click and not on_shelf)
            self.target = None
            self.point(self.row_at(*cursor()))
            if on_shelf:                            # it stays on the list, too
                self.shelve([entry["path"]])
        elif self.moved:
            self.drop_here()
        elif click and not self.opened:
            self.wary = False
            self.unfurl()
        elif click:
            i, slot = self.row_at(*cursor()), self.slot_at(*cursor())
            if slot is not None and slot == self.press_slot:
                self.pick_out(slot)
            elif i is not None and i == self.press_row:
                self.choose(i)

    def held_files(self):
        """What a drag from here would take along: one file that is showing, or all that
        is on the shelf."""
        if self.press_slot is not None and self.press_slot < len(self.listed):
            return (self.listed[self.press_slot][0],)
        return tuple(self.tray) if self.kind(self.press_row) == "shelf" else ()

    def pick_out(self, slot):
        """One of the files that are showing was clicked."""
        self.errand("open", launch, self.listed[slot][0])
        self.wary, self.hover = not self.pinned, False
        self.linger(0.16)

    def wheel(self, delta, resize):
        """Resize about the centre, a notch at a time."""
        if not resize:
            return
        self.owed += delta / 120
        whole = int(self.owed)
        if not whole:
            return
        self.owed -= whole
        new = clamp(self.scale_f * STEP ** whole, SCALE_MIN, self.SCALE_MAX)
        if abs(new - self.scale_f) > 1e-4:
            self.set_size(new)

    def set_size(self, scale):
        self.scale_f, self.scaling = scale, True
        for s in (self.px, self.hx, self.py, self.hy):
            s.tune(0.36, 0.86)                      # in step with each other
        self.refit()
        self.save_at = time.perf_counter() + 0.6

    def pin(self):
        self.pinned = not self.pinned
        self.unfurl() if self.pinned else self.linger()
        self.save_cfg()

    def menu(self):
        i, n, slot = self.row_at(*cursor()), len(self.folders), self.slot_at(*cursor())
        path = self.listed[slot][0] if slot is not None else None
        on_shelf = self.peeking is SHELF
        lines = [(5, 8 if self.pinned else 0, "Keep the list open"), None]
        lines += [(10 + k, 8 if abs(self.scale_f - val) < 0.01 else 0, label)
                  for k, (label, val) in enumerate(SIZES)]
        lines += [None, (30, 0, "Quit")]
        if i is not None and i < n:
            lines = [(1, 0, "Open"), (6, 0, "Copy"), None, (2, 0 if i else 1, "Move up"),
                     (3, 0 if i < n - 1 else 1, "Move down"),
                     (4, 0, "Remove from this list"), None] + lines
        elif self.kind(i) == "shelf":
            back = [p for p in self.given if p not in self.tray]
            lines = [(7, 0 if self.tray else 1, "Empty the shelf"),
                     (8, 0 if back else 1, "Put back the last %d" % len(back) if back
                      else "Put back the last ones"), None] + lines
        elif path:
            lines = [(1, 0, "Open"), (6, 0, "Copy")] + (
                [(9, 0, "Take off the shelf")] if on_shelf else []) + [None] + lines
        chosen = self.ask(lines)
        if path and chosen == 1:
            self.errand("open", launch, path)
        elif path and chosen == 6:
            self.errand("copy", os.path.exists, path)
        elif chosen in (7, 8, 9):
            if chosen == 7:
                self.given, self.tray = self.tray, []
            elif chosen == 8:
                self.tray += back
            else:
                self.tray = [p for p in self.tray if p != path]
            self.save_at = time.perf_counter() + 0.6
            self.peek_at(SHELF if self.tray else None)
            self.dirty = True
        elif chosen == 1:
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

    # -- odds and ends -------------------------------------------------------

    def _tools(self):
        super()._tools()
        self.format = P()
        gp.CreateStringFormat(0x1000, 0, byref(self.format))        # never wrap
        gp.SetStringFormatTrimming(self.format, 3)                  # end in dots instead
        gp.SetStringFormatLineAlign(self.format, 1)

    def drop_fonts(self):
        for font in self.fonts:
            gp.DeleteFont(font)
        self.fonts = []

    def close(self):
        for page in self.pages:
            page.close()
        self.drop_fonts()
        if self.scrap:
            self.scrap.close()
            self.scrap = None
        gp.DeleteStringFormat(self.format)
        super().close()
