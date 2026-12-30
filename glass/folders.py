"""Your folders and files in a drop of liquid glass: the status ring's companion.

It rests as a small disc. Point at it and it flows open into a list; click a name
and that folder or file opens, as a double-click would open it. A folder that is
already open comes to the front instead.

Drop folders or files on it to add them, or click "Add". Dropped on a folder's name
they are copied into that folder, or moved with Shift held down. Point at a folder for a
moment and its newest files show, however deep in it they are, to open or to drag from
there; "Look inside" goes into its folders. "Find" looks through all of them for a name, as
it is typed, and for as long a rainbow runs round the glass. A shortcut brings it up from
anywhere.

The shelf collects files from anywhere, attachments in emails too. Drag it off the glass
and all of them go together; then it is empty again.

Hold a name, or the grip at its right, and it comes loose: drag it up or down to
rearrange the list, or off the glass to copy it wherever it is dropped. Right-click a
name for the rest.

Drag the closed disc, or the handle at the top of the list, to place the widget.
Ctrl + wheel resizes it.
"""

import ctypes
import functools
import json
import math
import os
import sys
import threading
import time
from ctypes import byref, wintypes as wt

from .files import Finder, Items, inside, name_of, newest
from .keys import AFRESH, FIND, WIN_SHIFT_F, Shortcut
from .motion import Spring, clamp, lerp, mix, smooth
from .widget import (AIR, AMBER, DARK, FLAT, GREEN, INK, NEWS, RED, SCALE_MIN, SETTINGS, Beat,
                     Widget, around, family, power, shared)
from .windows import (F, I, P, U, Surface, argb, bind, com, cursor, gp, guid, listener, monitor_of,
                      ole, pasted, release, user)

STEP = 1.09                     # one notch of resizing
OPEN_S, SHUT_S = 0.10, 0.35     # how long to point at it, or away, before it moves
HOLD_S, GRIP_S = 0.32, 0.14     # how long to hold a name, or its grip, to free it
PEEK_S, NEXT_S = 0.45, 0.28     # how long to point before more shows, or changes
LOOK_S, STALE_S = 0.12, 2.0     # and before a folder is gone through; how long that holds
READY_S = 0.035                 # how long before it opens its pictures are made
SMALL_S = 1.2                   # and how long after it closed they are given back
NEWEST, FEWEST, LINES = 5, 3, 6     # files shown of a folder; rows of the drawer, at least and most
SHELF, FOUND = {"shelf": True}, {"found": True}     # stand for that row; for what was found
BACK, OPEN, LOOK = -1, -2, -3   # places in the drawer that are no file: see slot_at()
BLINK_S, POP_S = 0.53, 0.60     # the caret; and until the rainbow has popped out
OUT = 0.40, 0.82                # how the drawer opens: response and damping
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
    SHCreateShellItemArrayFromIDLists:uupp ILFree:vp SHOpenFolderAndSelectItems:upupu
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


def reveal(path):
    """Show a file in its folder's window, picked out."""
    ole.CoInitializeEx(None, 6)
    item = P()
    try:
        if shell.SHParseDisplayName(path, None, byref(item), 0, None):
            return False
        return not shell.SHOpenFolderAndSelectItems(item, 0, None, 0)
    finally:
        if item:
            shell.ILFree(item)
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


def inside_soon(folder):
    """What is in a folder, once Windows has taken something out of it."""
    time.sleep(0.4)
    return inside(folder)


def tidy(place, kept):
    """Attachments that were on the shelf a day or more ago are not needed any more. Only
    the widget itself ever writes here."""
    import shutil
    for one in os.scandir(place):
        if (one.is_dir() and one.name.isdigit() and time.time() - one.stat().st_mtime > 86400
                and not any(p.startswith(one.path + os.sep) for p in kept)):
            shutil.rmtree(one.path, ignore_errors=True)
    return True


@functools.cache
def known_folder(key):
    """Where one of Windows' own folders is, which need not be the usual place."""
    name = P()
    if shell.SHGetKnownFolderPath(byref(guid(key)), 0, None, byref(name)):
        return None
    out = ctypes.wstring_at(name.value)
    ole.CoTaskMemFree(name)
    return out


class Page:
    """What lies in the drawer: a folder's newest files, say. It stays until it has gone
    from sight, so that the glass never closes over nothing."""

    def __init__(self, whose, items, height, head=""):
        self.whose, self.items, self.height, self.head = whose, items, height, head
        self.root = whose                           # what it belongs to in the list
        self.lines, self.foot = 0, None             # rows to be seen at once; one that stays
        self.up = self.placed = False               # can it go back; does it say where files are
        self.at = Spring(0.0, 0.22, 1.0, 0.004)     # how far it is turned, in rows
        self.seen = Spring(0.0, 0.26, 0.95, 0.004)
        self.seen.to = 1.0
        self.side = 0                               # where it comes from, or leaves to

    def most(self):
        """How far it can be turned."""
        return max(0, len(self.items) - self.lines) if self.lines else 0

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
    FIND, BEFORE = "Find", "Newest in all folders"  # what is said there, and over what it shows first
    GLINTS = 11                                     # rows of the drawer with a light of their own
    SHORTCUTS = (WIN_SHIFT_F,)                      # to choose from, to find something from anywhere

    def __init__(self):
        super().__init__()
        self.start_up()

    def begin(self, cfg):
        self.folders = [f for f in cfg.get("folders", []) if isinstance(f, dict)
                        and isinstance(f.get("path"), str)][:self.MOST]
        if "folders" not in cfg:
            first = known_folder("{374DE290-123F-4565-9164-39C4925E467B}")      # downloads
            self.folders = [{"path": first, "hue": 0}] if first else []
        self.tray = [p for p in cfg.get("shelf", []) if isinstance(p, str)]
        self.given = []                             # what the shelf last gave away
        self.shortcut = Shortcut(self.SHORTCUTS, cfg.get("key"), cfg.get("took"))
        self.opened = self.pinned = bool(cfg.get("open", False))

        # Motion. The two sides have springs of their own, the upright one slower:
        # the glass runs out sideways first and then down.
        self.hx, self.hy = Spring(0.0, 0.34, 0.78, 0.2), Spring(0.0, 0.42, 0.76, 0.2)
        self.open = Spring(float(self.opened), 0.46, 1.0, 0.002)    # 0 a disc, 1 a list
        # Each row has its own light. One that went from row to row would lie across
        # others on its way.
        self.lights = [Spring(0.0, 0.18, 1.0, 0.004) for _ in range(self.MOST + 3)]
        self.drawer = Spring(0.0, *OUT, 0.2)        # how far the extra part is out
        # The rainbow while something is looked for: how strong it is, and how it swells with
        # the keys; how far its colours have gone round, and when it popped out.
        self.aura, self.beat = Spring(0.0, 0.30, 1.0, 0.003), Spring(0.0, 0.34, 0.50, 0.004)
        self.wave = Spring(1.0, OUT[0] / 0.8, OUT[1], 0.002)    # at four fifths of the drawer's speed
        self.flow, self.flowed, self.popped = 0.0, 0.0, -9.0
        self.blinked = False                        # the caret, which is no reason to hurry
        self.springs += [self.hx, self.hy, self.drawer, self.aura, self.beat, self.wave]
        self.edges = self.px, self.py, self.hx, self.hy, self.drawer
        self.slots = []                             # where each row is, counted in rows
        self.loft = Spring(0.0, 0.30, 0.60, 0.004)  # how high a loose row has risen
        self.sway = Spring(0.0, 0.26, 0.80, 0.1)    # and how far it leans aside
        self.glints = [Spring(0.0, 0.18, 1.0, 0.004) for _ in range(self.GLINTS)]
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
        self.slot = self.press_slot = self.press_path = None    # the one pointed at, or pressed
        self.above, self.fits = False, LINES        # which side it opens on; rows that fit there
        self.full = self.reserve = 0                # room for it at its largest; and for so many
        self.listed, self.known = Items(), {}       # what it shows; what folders had last
        self.barred = False                         # the folder would not be read
        self.look_at, self.looking, self.looked = 0.0, {}, {}   # when to go through a folder;
        self.deep, self.entering = [], None         # which are, since when; how long that holds.
        self.span = self.least = 0                  # The way in; the next one. Rows; never fewer
        self.turned_at, self.by_wheel = 0.0, False  # when the wheel has stopped; was it that
        self.tale = ""                              # more of the row that is pointed at
        # Finding: who does it, what was typed, when, and what is known of it.
        self.finder, self.typed, self.typed_at, self.blink_at = None, "", 0.0, 0.0
        self.answered, self.hits, self.eager = None, (0, False), False
        self.before = None                          # the window that had the keyboard
        self.rested = None                          # where the pointer lay when a key was last used
        self.summoned = False                       # a shortcut opened it, only to find something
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
        self.shortcut.hwnd = self.hwnd
        self.listen()

    def gone(self):
        self.shortcut.close()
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
                "shelf": self.tray, "key": self.shortcut.name}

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
        u = self.dpr * lerp(0.94, 1.45, (self.scale_f - SCALE_MIN) / (self.SCALE_MAX - SCALE_MIN))
        top, bottom = monitor_of(*self.home)[2][1::2]
        self.u = u = min(u, (bottom - top - 8 * self.dpr) / self.needs())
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
        self.door = self.length("Open", 2) + 14 * u
        self.tall, self.edge, self.head = round(35 * u), round(10 * u), round(16 * u)
        self.HX = math.ceil(clamp(room + 78 * u, 225 * u, 306 * u) / 2)
        self.HY = math.ceil((self.tall * self.rows() + self.head + self.edge) / 2)
        self.full, self.reserve = self.extra(LINES), self.extra(self.fits)
        self.line_up()

    def needs(self):
        """How high the list is with a small drawer, as a number of `u`: all of that has to
        fit on the screen, so many names are written a little smaller on a low one."""
        return 35 * self.rows() + 26 + 30 + 28 * FEWEST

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
        """The list, the shelf, Add while there is room for more, and Find if there is
        anything to look through."""
        return len(self.folders) + 1 + (len(self.folders) < self.MOST) + self.searchable()

    def searchable(self):
        return any(not f.get("file") for f in self.folders)

    def kind(self, row):
        """What a row is: "folder", "file", "shelf", "add", "find", or None."""
        n = len(self.folders)
        if row is None or not 0 <= row < self.rows():
            return None
        if row < n:
            return "file" if self.folders[row].get("file") else "folder"
        return "shelf" if row == n else "add" if row == n + 1 and n < self.MOST else "find"

    # -- the extra part ------------------------------------------------------

    def extra(self, n):
        """How much taller the glass gets to show n files. Even, to keep its middle, and
        so the text, on whole pixels."""
        return 2 * round((24 + 28 * max(1, n) + 6) * self.u / 2)

    def taller(self):
        """How much it is taller now, or on its way to be."""
        return self.extra(self.span) if self.peeking else 0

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
        return below < self.full + 4 * self.dpr and y - self.HY - top > below

    def fit_rows(self):
        """The drawer shows as many rows as there is room for on that side."""
        y, (top, bottom) = self.spot[1], monitor_of(*self.spot)[2][1::2]
        room = (y - top if self.above else bottom - y) - self.HY - 4 * self.dpr
        self.fits = int(clamp((room / self.u - 30) / 28, FEWEST, LINES))
        self.reserve = self.extra(self.fits)

    def best_side(self):
        """Before the extra part opens: is it on the best side, and has the window room for
        it there? One made for the other side would squeeze all that is in it."""
        if self.pages:
            return
        if self.upwards() == self.above:
            self.fit_rows()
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
            self.fit_rows()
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

    def leave(self):
        self.end_find()
        self.peek_at(None)
        super().leave()

    def hide(self):
        super().hide()
        self.linger(0.0)                            # it does not come back open

    def unfurl(self):
        self.open_at = self.shut_at = 0.0
        if self.opened or self.closing or self.away:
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
        self.end_find()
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
        elif self.pinned and self.peeking is not None and not self.finder:
            self.next, self.next_at = None, time.perf_counter() + long     # that part does

    def engaged(self):
        return self.held or self.carried or self.summoned and self.finder is not None

    # -- the drawer ----------------------------------------------------------

    def page_top(self):
        """Where a page's first line is, from the page's own top."""
        return (8 if self.above else -4) * self.u

    def page_at(self, page):
        """The top left of a page on the screen, with the drawer open."""
        return (self.spot[0] - self.HX,
                self.spot[1] + (-self.HY - page.height if self.above else self.HY))

    def row_box(self, page, i):
        """Where a row of a page is, from the page's top left."""
        u, y = self.u, self.page_top() + (22 + 28 * (i - page.at.x)) * self.u
        return 9 * u, y, 2 * self.HX - 9 * u, y + 28 * u

    def slots_of(self, whose):
        """Where each file is on the screen, with the drawer open: (path, box) pairs."""
        page = self.pages[-1]
        x, y = self.page_at(page)
        boxes = [self.row_box(page, i) for i in range(len(page.items))]
        return [(item[0], (x + a, y + b, x + c, y + d))
                for item, (a, b, c, d) in zip(page.items, boxes)]

    def slot_at(self, x, y):
        """What is under a point in the drawer: a file, by its number; BACK or OPEN, the two
        ends of the line above the files; or LOOK, the row that stays below them."""
        if not self.peeking or not self.pages or not self.opened:
            return None
        page, u = self.pages[-1], self.u
        left, top = self.page_at(page)
        x, y = x - left, y - top - self.page_top()
        if not 9 * u <= x < 2 * self.HX - 9 * u:
            return None
        if page.up and 0 <= y < 21 * u:
            return OPEN if x >= 2 * self.HX - 9 * u - self.door else BACK
        row = (y - 22 * u) / (28 * u)
        if page.foot and page.lines <= row < page.lines + 1:
            return LOOK
        i = int(row + page.at.x) if 0 <= row < page.lines else -1
        return i if 0 <= i < len(page.items) else None

    def path_at(self, slot):
        """The file or folder on a row of the drawer."""
        return self.listed[slot][0] if slot is not None and 0 <= slot < len(self.listed) else None

    def subject(self, row):
        """What a row has to show when it is pointed at, or None."""
        kind = self.kind(row)
        return self.folders[row] if kind == "folder" else SHELF if kind == "shelf" and self.tray else None

    def glance(self, slot):
        """Light a row of the drawer, while the one before it goes out."""
        if slot == self.slot:
            return
        self.slot, self.dirty = slot, True
        # Neighbours never share a light, though there are more rows than lights.
        lit = None if slot is None else slot % 8 if slot >= 0 else 7 - slot
        for i, s in enumerate(self.glints):
            s.to = float(i == lit)
        page = self.pages[-1] if self.pages else None
        if page and page.lines:
            self.tale = self.about(page, *page.items[slot][:2]) if slot is not None \
                and 0 <= slot < len(page.items) else page.head

    def consider(self, row, slot):
        """The pointer is here: what should be showing in a moment?"""
        self.glance(slot)
        if self.finder:
            return                                  # what is typed decides
        y = cursor()[1]
        nearer, self.was_y = (y - self.was_y) * (-1 if self.above else 1) > 0, y
        want = self.peeking
        if slot is None and row is not None and row >= 0 and not self.lifted:
            want = self.subject(row)
        if want is self.peeking:
            self.next_at = self.look_at = 0.0
        elif want is not self.next or not self.next_at or nearer and self.peeking is not None:
            # On its way to what is showing, a pointer may cross other rows.
            if want is not self.next or not self.next_at:
                self.look_into(want)
            self.next = want
            self.next_at = time.perf_counter() + (PEEK_S if self.peeking is None else NEXT_S)

    def look_into(self, whose):
        """Ask a folder early what it has, to have it when it is wanted. That means going
        through all that is in it, so not for every row that the pointer crosses."""
        self.look_at = time.perf_counter() + LOOK_S if whose and "path" in whose else 0.0

    def go_through(self, path):
        """See what is new in a folder, unless that has only just been done. What takes long
        is done less often."""
        now = time.perf_counter()
        if path not in self.looking and now > self.looked.get(path, 0.0):
            self.looking[path] = now
            self.errand("newest", newest, path, lambda few: self.report("so far", (path,), few))

    def peek_at(self, whose):
        """Show what a folder or the shelf has, or nothing any more."""
        self.next, self.next_at, self.slot, self.asked = None, 0.0, None, None
        if whose is not None and not self.opened:
            whose = None
        if whose is None and self.peeking is None:
            return
        listed, barred = Items(), False
        if whose is SHELF:
            listed = Items((p, None) for p in reversed(self.tray))
            whose = SHELF if self.tray else None
        elif whose is not None:
            if whose["path"] not in self.known:
                self.asked = whose                  # hear() goes on when it answers
                self.go_through(whose["path"])
                return
            listed = self.known[whose["path"]]
            listed, barred = listed or Items(), listed is None
        self.listed, self.barred = listed, barred
        self.deep, self.entering, self.least = [], None, 0
        self.peeking = whose
        self.turn(self.page() if whose else None)

    def page(self):
        """A page for what there is to show now."""
        self.best_side()
        within, n = self.deep[-1][2] if self.deep else None, len(self.listed)
        page = Page(within or self.peeking, self.listed, 0, self.heading())
        page.root, page.up = self.peeking, bool(within)
        page.placed = not within and self.peeking in (SHELF, FOUND)
        folders, more = (getattr(self.listed, k, 0) for k in ("folders", "more"))
        if within or self.peeking is FOUND:
            page.lines = self.fits - bool(more)     # always as tall, not to go from under a hand
            page.foot = ("%d more in the folder" % more, "") if more else None
        elif self.peeking is SHELF:
            page.lines = min(n, self.fits)
        else:
            page.lines = min(n, NEWEST, self.fits - bool(folders))
            if folders:
                page.foot = "Look inside", "%d folder%s" % (folders, "s" * (folders > 1))
        self.span = max(page.lines + bool(page.foot), self.least)
        page.height = self.taller()
        self.tale = page.head
        return page

    def turn(self, page, side=None):
        """Another page for the drawer; or none, and it closes with what is in it."""
        same = bool(page and self.pages) and self.pages[-1].whose == page.whose
        if page:
            self.best_side()
            way = 1
            for old in self.pages:
                if old.whose == page.whose:         # only what it holds has changed
                    page.at.jump(clamp(old.at.x, 0, page.most()))
                    page.at.to = float(clamp(old.at.to, 0, page.most()))
                    old.seen.jump(0.0)
                    page.seen.jump(1.0)
                else:
                    way = side or (1 if self.rank(page.root) > self.rank(old.root) else -1)
                    old.seen.to, old.side = 0.0, -way
            page.side = way
            if self.drawer.x < 0.25 * page.height:
                page.seen.jump(1.0)                 # it comes out with the drawer
            self.pages.append(page)
        if not same:
            self.slot = None
            for s in self.glints:
                s.to = 0.0
        out = self.taller() > self.drawer.x
        self.drawer.tune(*(OUT if out else (0.36, 0.96)))
        self.dirty = True
        self.aim()

    def rank(self, whose):
        """Its place in the list, to know from which side its page comes."""
        return next((i for i, f in enumerate(self.folders) if f is whose), len(self.folders))

    def heading(self):
        """The line above the files."""
        if self.deep:
            return name_of(self.deep[-1][2]) or self.deep[-1][2]
        if self.peeking is SHELF:
            return "On the shelf"
        if self.peeking is FOUND:
            (count, done), n = self.hits, len(self.listed)
            if not self.answered:
                return self.BEFORE
            return ("%d found" % count if n == count else "The best %d of %d" % (n, count)) if n \
                else "Nothing found" if done else "Looking\u2026"
        where = next((name for name, f in zip(self.names, self.folders) if f is self.peeking), "")
        if self.barred:
            return "Can\u2019t look into " + where
        return ("Newest in " if self.listed else "No files in ") + where

    def beside(self, page, path, when):
        """What is said to the right of a name."""
        if path.endswith("\\"):
            return ""
        if when is None and path.startswith(self.store()):
            return "from an email"
        return os.path.basename(os.path.dirname(path)) if page.placed or when is None else ago(when)

    def room_for(self, side):
        return min(78 * self.u, self.length(side, 2) + 4 * self.u) if side else 15 * self.u

    def about(self, page, path, when):
        """More of a row that is pointed at: the whole name, if that was cut short; or where
        it is, if that is not plain to see."""
        name = name_of(path)
        if self.length(name, 1) > 2 * self.HX - 50 * self.u - self.room_for(self.beside(page, path, when)):
            return name
        top = max((f["path"].rstrip("\\/") for f in self.folders
                   if path.lower().startswith(f["path"].rstrip("\\/").lower() + "\\")),
                  key=len, default=None)
        if page.up or page.root is SHELF or not top:
            return page.head
        parts = [p for p in os.path.dirname(path.rstrip("\\"))[len(top):].split("\\") if p]
        if page.placed:
            parts.insert(0, name_of(top) or top)
        if not parts:
            return page.head
        say, short = " \u203a ".join(parts), 0
        while short < len(parts) - 1 and self.length(say, 2) > 2 * self.HX - 40 * self.u:
            short += 1
            say = "\u2026 \u203a " + " \u203a ".join(parts[short:])
        return say

    # -- further into folders ------------------------------------------------

    def go_in(self, path):
        """Show what is in a folder that is showing itself."""
        self.entering = path.rstrip("\\") if len(path) > 3 else path
        self.errand("inside", inside, self.entering)

    def enter(self, path, items):
        """That is known now. It comes from the right; or it was showing already."""
        if path != self.entering or not self.peeking or not self.pages:
            return
        self.entering = None
        if items is None:
            self.sx.v += 1.2                        # it cannot be read: a shake
            return
        if not self.deep or self.deep[-1][2] != path:
            self.deep.append((self.listed, self.pages[-1].at.to, path))
            self.least = max(self.least, self.span)
        self.listed = items
        self.turn(self.page(), 1)
        self.arrive_at()

    def go_back(self):
        """To the page before this one, as it was left."""
        self.listed, at, _ = self.deep.pop()
        self.least, self.entering = max(self.least, self.span), None
        page = self.page()
        self.turn(page, -1)
        page.at.jump(clamp(at, 0, page.most()))
        self.arrive_at()

    def arrive_at(self):
        """Another page lies under the pointer now; or under the keys."""
        if self.finder and not self.by_wheel:
            self.glance(0 if self.listed else None)
        elif self.hover:
            self.glance(self.slot_at(*cursor()))

    def scroll(self, delta):
        """Turn a page that has more than it shows. It comes to rest on a whole row."""
        page = self.pages[-1] if self.peeking and self.pages else None
        if page and page.most():
            page.at.to = clamp(page.at.to - delta / 60, 0, page.most())
            self.turned_at, self.by_wheel = time.perf_counter() + 0.14, True

    # -- finding -------------------------------------------------------------

    def seek(self):
        """Find was clicked: from now on what is typed is looked for, and the list stays open
        until that is over."""
        if self.finder:
            return
        front = user.GetForegroundWindow()
        if front != self.hwnd:                      # which it still is if nothing came since
            self.before = next((w.before for w in family if w.hwnd == front), front)
        self.rested = cursor()
        self.finder = self.looker(lambda *found: self.report("found", (), found))
        self.typed, self.typed_at, self.answered = "", time.perf_counter(), None
        self.hits, self.flow = (0, False), 0.0
        self.popped = -9.0 if Spring.instant else time.perf_counter()
        self.aura.tune(0.24, 1.0)
        self.aura.to = 1.0
        self.beat.v += 26.0
        self.pop.v += 0.9
        self.wave.jump(0.0)
        self.wave.to = 1.0
        self.eager = self.by_wheel = False
        self.next_at = self.look_at = 0.0
        user.SetForegroundWindow(self.hwnd)         # the keys go here
        # The drawer opens at once, together with the wave. What is in it comes in a moment.
        self.listed, self.peeking, self.deep, self.least = Items(), FOUND, [], 0
        page = self.page()
        page.head = self.tale = ""
        self.turn(page)

    def looker(self, tell):
        """Who does the looking."""
        return Finder([f["path"] for f in self.folders if not f.get("file")], tell)

    def listen(self):
        """For the shortcut, if it is not there yet: who had it may have gone."""
        took = self.shortcut.took
        self.shortcut.listen()
        if self.shortcut.took != took:
            self.save_at = time.perf_counter() + 0.6

    def call(self):
        """The shortcut was pressed: Find comes up over whatever is in front, or goes again."""
        if self.finder:
            return self.end_find(give_back=True)
        if self.closing or self.pressed or any(w.held or w.carried for w in family):
            return                                  # a menu is open, or something is in hand
        if not self.searchable():
            self.unfurl()                           # to add something to look through
            return self.linger(1.8)
        for w in family:
            if w.summoned:                          # the other one's Find makes way for this
                w.furl()
        self.summoned = not self.opened
        if self.away:                               # over a film or a presentation, too
            self.away = False
            self.arrive()
        self.unfurl()
        self.swept = -9.0                           # the rainbow's wave is enough
        self.seek()

    def hint(self):
        """What Find says of the shortcut, at the end of its row."""
        key = self.shortcut
        return key.name if key.on or not key.name else "Another app uses its key"

    def click_find(self):
        """Find was clicked, or the x at its end."""
        if self.finder and self.press_at[0] > self.spot[0] + self.HX - 38 * self.u:
            self.end_find(give_back=True)
        else:
            self.seek()

    def end_find(self, give_back=False):
        """No more of that. What opens now will take the keyboard; or else it goes back."""
        if not self.finder:
            return
        self.finder.close()
        self.finder, self.typed, self.dirty = None, "", True
        self.aura.tune(0.45, 1.0)
        self.aura.to = 0.0
        if give_back:
            self.give_back()
        if self.peeking is FOUND:
            self.peek_at(None)
        self.linger(0.0 if self.summoned else SHUT_S)
        self.summoned = False

    def beware(self):
        """Something opens from here. Stay shut until the pointer has left, if it is here."""
        (x, y), (mx, my, w, h) = cursor(), self.body()
        self.wary = not self.pinned and abs(x - mx) <= w and abs(y - my) <= h
        self.hover = False
        if self.wary:
            self.watch_pointer()

    def give_back(self):
        """The keyboard, to the window that had it."""
        if self.before and user.GetForegroundWindow() == self.hwnd:
            user.SetForegroundWindow(self.before)
        self.before = None

    def found(self, words, items, count, done):
        """An answer. While folders are still gone through there can be several."""
        if not self.finder or words != self.typed:
            return                                  # that is not asked any more
        first, fresh = self.answered is None, words != self.answered
        self.answered, self.hits = words, (count, done)
        if self.deep and not fresh:
            self.deep[0] = items, *self.deep[0][1:]
            return                                  # to be seen when it goes back
        picked, fresh = self.path_at(self.slot), fresh or not self.listed   # none until now
        self.listed, self.peeking, self.deep, self.least = items, FOUND, [], 0
        self.turn(self.page())
        self.slot = None
        if first:
            self.pages[-1].seen.jump(0.4)           # it comes into view as the drawer opens
            self.pages[-1].seen.to = 1.0
        if fresh:
            self.pages[-1].at.jump(0.0)
            self.glance(0 if words and items else None)
        elif picked:                                # what is picked stays so, wherever it is now
            i = next((i for i, item in enumerate(items) if item[0] == picked), 0 if items else None)
            if i is not None:
                self.pick(i)
        # Enter was quicker. The best of half the folders need not be the best of all.
        if self.eager and items and (done or time.perf_counter() - self.typed_at > 1.5):
            self.pick_out(0)
        elif done:
            self.eager = False

    def pick(self, i):
        """Light a row, and turn the page as far as that takes."""
        page = self.pages[-1]
        page.at.to = float(clamp(round(page.at.to), i - page.lines + 1, i))
        self.glance(i)

    def type_over(self, text):
        self.typed, self.typed_at, self.dirty = text[:100], time.perf_counter(), True
        self.by_wheel, self.eager, self.entering, self.rested = False, False, None, cursor()
        self.beat.v += 6.0
        self.finder.ask(self.typed)

    def type_in(self, c):
        """A character, as Windows makes them of keys."""
        if c == "\b":
            if self.typed or not self.deep:
                self.type_over(self.typed[:-1])
            else:
                self.go_back()
        elif c == "\x7f":                           # Ctrl + Backspace: a whole word
            self.type_over("".join(self.typed.rstrip().rpartition(" ")[:2]))
        elif c == "\x16":                           # Ctrl + V
            self.type_over(self.typed + pasted(self.hwnd))
        elif c >= " " and not "\ud800" <= c <= "\udfff":
            self.type_over(self.typed + c)

    def key(self, vk):
        """A key that is no character."""
        n, self.rested = len(self.listed) if self.peeking and self.pages else 0, cursor()
        by = {0x26: -1, 0x28: 1, 0x21: -LINES, 0x22: LINES, 0x23: n, 0x24: -n}.get(vk)
        at = self.slot if self.slot is not None and self.slot >= 0 else None
        if vk == 0x1B:                              # Esc: one step back at a time
            if self.deep:
                self.go_back()
            elif self.typed:
                self.type_over("")
            else:
                self.end_find(give_back=True)
        elif by and n:
            self.by_wheel = False
            self.pick(int(clamp((-1 if at is None else at) + by, 0, n - 1)))
        elif vk == 0x0D and (self.typed or at is not None):
            if self.answered != self.typed:
                self.eager = True                   # quicker than the answer: open it then
            elif n and user.GetAsyncKeyState(0x11) & 0x8000:
                self.show_place(self.listed[at or 0][0])
            elif n:
                self.pick_out(at or 0)

    # -- the rainbow ---------------------------------------------------------

    def drift(self, now, active):
        """Its colours go round, faster at first and while names are still being read. A few
        seconds after the last key they come to rest, and then it costs nothing. Returns
        whether they move."""
        gone, self.flowed = min(now - self.flowed, 0.05), now
        age, idle = now - self.popped, now - max(self.typed_at, self.popped)
        pace = 1 - smooth((idle - 5) / 3)
        self.calm = False
        if self.aura.x < 0.002 or not pace or Spring.instant or power.saving and age > POP_S:
            return False
        self.flow += gone * pace * (0.11 + 0.45 * (1 - smooth(age / 1.5)) + 0.16 * (not self.hits[1]))
        self.calm = not active and age > POP_S and now - self.typed_at > 0.3 and not self.gliding
        return True

    def rainbow(self, lens, now):
        """How strong it is, where its colours are, how far its wave is from Find to the edge of
        the glass, and how bright; and where Find is on the glass."""
        if self.aura.x < 0.002:
            return DARK
        s, middle, age, more = self.size_now(), self.body()[1], now - self.popped, self.swell()
        x, y, w, h = self.find_box()
        x, y = s * x - self.hx.x, self.py.x - self.hy.x - middle + s * y
        w, h = s * (w + more), s * (h + more)
        k = clamp(self.wave.x)                      # it ends as the glow that it sets off there
        ring = smooth(9 * k) * (1 - smooth((k - 0.70) / 0.30)) * bool(self.finder)
        strong = self.aura.x * (0.66 + 0.34 * math.exp(-max(0.0, age - POP_S))) * (1 + 0.4 * self.beat.x)
        return clamp(strong, 0.0, 1.6), self.flow, k, ring, x / lens, y / lens, w / lens, h / lens

    def find_box(self):
        """Where Find is, from the list's top left: middle, half its width and height."""
        return (self.HX, self.head + (self.rows() - 0.5) * self.tall, self.HX - 7 * self.u,
                self.tall / 2 - self.u)

    def swell(self):
        """How much larger the field is than its row just now: it pops, and jumps at each key."""
        return clamp(self.beat.x, -0.6, 2.0) * 2.6 * self.u

    # -- frame ---------------------------------------------------------------

    def step(self):
        """When only the rainbow moves, every other picture of the screen is enough. They are
        left out by turns, as no clock is as even as the screen."""
        self.left_out = self.calm and not self.left_out
        return 0.0 if self.left_out else super().step()

    left_out = False

    def inks(self):
        return self.moving + self.slots + [s for p in self.pages for s in (p.seen, p.at)]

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
        if self.look_at and now >= self.look_at:
            self.look_at = 0.0
            if self.next and "path" in self.next:
                self.go_through(self.next["path"])
        if self.next_at and now >= self.next_at:
            self.peek_at(self.next)
        if self.pages and self.turned_at:
            page = self.pages[-1]
            if now >= self.turned_at:
                self.turned_at = 0.0
                page.at.to = float(round(page.at.to))
            if self.hover and not self.pressed:
                self.glance(self.slot_at(*cursor()))    # other rows come under the pointer
        if self.finder and now >= self.blink_at:
            self.blink_at, self.blinked = now + BLINK_S - (now - self.typed_at) % BLINK_S, True
        if self.peeking is not None and self.pressed and self.moved:
            self.peek_at(None)
        if self.shut_at and now >= self.shut_at and not self.busy():
            self.furl()
        if self.failed[0] and now >= self.failed[1]:
            self.failed, self.dirty = (None, 0.0), True

    def busy(self):
        """Whether a hand is on it, or the keyboard."""
        return (self.hover and not self.wary or self.pressed or self.carried or self.held
                or self.finder is not None)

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
        moves = self.drift(now, active or flowing)
        self.dirty, self.blinked = self.dirty or self.blinked, False
        return moves

    def times(self, now):
        return (self.open_at - READY_S if self.open_at and not self.early else self.open_at,
                self.hold_at, self.failed[1], self.next_at, 0.0 if self.busy() else self.shut_at,
                self.small_at if self.spread and not self.opened else 0.0, self.look_at,
                self.turned_at, self.blink_at if self.finder and not self.calm else 0.0)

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
            field = self.kind(i) == "find" and self.aura.x
            lit = max(self.lights[i].x, clamp(field))
            if lit > 0.004:
                more = self.swell() if field else 0.0
                self.box(7 * u - more, y + u - more, width - 14 * u + 2 * more, tall - 2 * u + 2 * more,
                         11 * u + more)
                self.fill(g, ink, lerp(0.13, 0.10, t) * lit * show)
            if i == len(self.folders):
                self.draw_shelf(g, left, y, width, ink, show)
            elif self.kind(i) == "find":
                self.draw_find(g, left, y, width, ink, t, show)
                if self.lights[i].x > 0.004 and not self.finder:
                    self.write(g, self.hint(), left + 80 * u, y, width - 97 * u, tall, ink,
                               0.50 * self.lights[i].x * show, 2, 2)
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

    def draw_find(self, g, left, y, width, ink, t, show):
        """A lens; and what is typed, from its end if there is no room for all of it."""
        u, tall, mid, on = self.u, self.tall, y + self.tall / 2, self.finder is not None
        self.box(left + 20.4 * u, mid - 6.4 * u, 9.8 * u, 9.8 * u, 4.9 * u)
        self.stroke(g, ink, 1.6 * u, (0.95 if on else 0.60) * show)
        self.line(left + 29.1 * u, mid + 2.3 * u, left + 32.4 * u, mid + 5.6 * u)
        self.stroke(g, ink, 1.8 * u, (0.95 if on else 0.60) * show)
        x = left + 41 * u
        if not on:
            self.write(g, self.FIND, x, y, width - 52 * u, tall, ink, 0.66 * show)
            return
        text, room, end = self.typed, width - 82 * u, self.length("|")
        while text and self.length(text + "|") - end > room:
            text = text[1:]
        self.write(g, text or "Type a name", x, y, room + 9 * u, tall, ink, (1.0 if text else 0.42) * show)
        if int((time.perf_counter() - self.typed_at) / BLINK_S) % 2 == 0:
            at = x + (2.0 * u + self.length(text + "|") - end if text else 0.6 * u)
            self.box(at, mid - 8 * u, 1.6 * u, 16 * u, 0.8 * u)
            self.fill(g, mix(*AIR, t), show)
        x = left + width - 24 * u
        for way in (1, -1):
            self.line(x - 3.3 * u, mid - 3.3 * u * way, x + 3.3 * u, mid + 3.3 * u * way)
            self.stroke(g, ink, 1.5 * u, 0.55 * show)

    def draw_page(self, g, page, ink, t, seen, out):
        """A line that says what it is, the rows that can be seen, and perhaps one more."""
        u, top, now, right = self.u, self.page_top(), page is self.pages[-1], 2 * self.HX - 9 * self.u
        lights = [s.x if now else 0.0 for s in self.glints]
        head, show = page.head, seen * self.under(page, top, top + 21 * u, out)
        if now and self.peeking is not None:
            head = self.tale
        if now and self.carried and page.up and self.target and self.target[0].get("path") == page.whose:
            head = ("Move to " if self.target[1] else "Copy to ") + page.head
        elif now and self.landing.own and self.target and not self.to_shelf():
            head = "Let go of Shift to copy it" if self.target[1] else "Hold Shift to move it instead"
        if page.up:                                 # the way back, and out to its window
            busy = now and self.carried             # with a hand full there is nothing to click
            door = right - (0 if busy else self.door)
            self.plate(g, (9 * u, top + 0.5 * u, door - 2 * u, top + 21.5 * u), ink, t, lights[8] * show)
            self.plate(g, (door, top + 0.5 * u, right, top + 21.5 * u), ink, t, lights[9] * show)
            self.point_to(g, 18 * u, top + 11 * u, -1, ink, 0.75 * show)
            self.write(g, head, 23 * u, top, door - 25 * u, 21 * u, ink, 0.86 * show, 2)
            if not busy:
                self.write(g, "Open", door, top, self.door, 21 * u, ink, 0.66 * show, 2, 1)
        else:
            self.write(g, head, 17 * u, top, 2 * self.HX - 34 * u, 21 * u, ink, 0.66 * show, 2)
        first, low = page.at.x, top + (22 + 28 * page.lines) * u
        if page.foot:
            (words, side), show = page.foot, seen * self.under(page, low, low + 28 * u, out)
            room = self.room_for(side)
            self.plate(g, (9 * u, low, right, low + 28 * u), ink, t, lights[10] * show)
            self.draw_folder(g, ink, 18.5 * u, low + 8.6 * u, 13.5 * u, 11 * u, 0.62 * show)
            self.write(g, words, 36 * u, low, right - 50 * u - room, 28 * u, ink, 0.80 * show, 1)
            self.write(g, side, right - room - 14 * u, low, room, 28 * u, ink, 0.64 * show, 2, 2)
            self.point_to(g, right - 9 * u, low + 14 * u, 1, ink, 0.50 * show)
        if page.most():                             # rows end at the edges of their part
            gp.SetClipRect(g, 0, top + 22 * u, 2 * self.HX, low - top - 22 * u, 1)
        for i in range(max(0, math.floor(first)), min(len(page.items), math.ceil(first) + page.lines)):
            path, when = page.items[i][:2]
            a, b, c, d = self.row_box(page, i)
            part = clamp(i + 1 - first) * clamp(first + page.lines - i)     # how much is in sight
            show = seen * smooth(part) * self.under(page, b, d, out)
            if show > 0.004:
                self.plate(g, (a, b, c, d), ink, t, lights[i % 8] * show)
                self.draw_file(g, page, path, when, (a, b, c, d), ink, t, show)
        if page.most():
            high = low - top - 30 * u
            size = max(16 * u, high * page.lines / len(page.items))
            self.box(right + 3.2 * u, top + 26 * u + (high - size) * clamp(first / page.most()),
                     2.4 * u, size, 1.2 * u)
            self.fill(g, ink, 0.26 * seen * self.under(page, top + 22 * u, low, out))

    def plate(self, g, box, ink, t, lit):
        """The light behind something that is pointed at."""
        if lit > 0.004:
            a, b, c, d = box
            self.box(a, b + 0.5 * self.u, c - a, d - b - self.u, 8 * self.u)
            self.fill(g, ink, lerp(0.13, 0.10, t) * lit)

    def point_to(self, g, x, y, way, ink, alpha):
        """A small arrow, to the right (1) or the left (-1)."""
        w, h = 1.9 * self.u * way, 3.8 * self.u
        for dy in (h, -h):
            self.line(x - w, y - dy, x + w, y)
            self.stroke(g, ink, 1.5 * self.u, alpha)

    def draw_file(self, g, page, path, when, box, ink, t, show):
        """One row of the drawer."""
        u, (a, b, c, d), name, side = self.u, box, name_of(path), self.beside(page, path, when)
        mid, room = (b + d) / 2, self.room_for(side)
        if self.carried and self.target and self.target[0].get("path") == path.rstrip("\\"):
            name = ("Move to " if self.target[1] else "Copy to ") + name
        if path.endswith("\\"):
            self.draw_folder(g, mix(*HUES[self.hue_of(path) % len(HUES)], t), a + 9.5 * u,
                             mid - 5.5 * u, 13.5 * u, 11 * u, show)
            self.point_to(g, c - 9 * u, mid, 1, ink, 0.50 * show)
        else:
            hue = mix(*KINDS.get(name.rpartition(".")[2].lower(), INK), t)
            self.box(a + 11 * u, mid - 6.5 * u, 10.5 * u, 13 * u, 2.2 * u)
            self.fill(g, hue, 0.45 * show)
            for k, long in enumerate((5.5, 5.5, 3.5)):
                self.box(a + 13.5 * u, mid + (-3.2 + 2.8 * k) * u, long * u, 1.2 * u, 0.6 * u)
                self.fill(g, hue, show)
            self.write(g, side, c - room - 5 * u, b, room, d - b, ink, 0.64 * show, 2, 2)
        self.write(g, name, a + 27 * u, b, c - a - 32 * u - room, d - b, ink, 0.94 * show, 1)

    def hue_of(self, path):
        """A folder has the colour of the one on the list that it is in."""
        low = path.lower()
        return next((f.get("hue", 0) for f in self.folders
                     if low.startswith(f["path"].rstrip("\\/").lower() + "\\")), 0)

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
        self.end_find(give_back=True)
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
            self.glance(None)
            self.linger()

    def within(self, slot):
        """The folder that something dropped on this place in the drawer would go into: the
        one that lies there, or else the one that is open; and what to light for it."""
        path = self.path_at(slot) or ""
        if path.endswith("\\"):
            return {"path": path.rstrip("\\")}, slot
        if self.deep and slot is not None:
            return {"path": self.deep[-1][2]}, BACK
        return None, None

    def hover_with(self, keys, offer):
        """Something is being dragged across the list. Lights where it would go, and
        returns what would happen to it: 1 a copy, 2 a move, 4 only a mention of it."""
        x, y = cursor()
        # A list that is still opening must not catch what was meant for the disc.
        ready = time.perf_counter() - self.unfurled > 0.35
        row, slot = (self.row_at(x, y), self.slot_at(x, y)) if ready else (None, None)
        kind, own, was = self.kind(row), self.landing.own, self.target
        mention = 4 if offer & 4 else offer & 1
        self.target, effect, self.next_at = None, 0, 0.0
        folder, lit = (self.folders[row], None) if kind == "folder" else self.within(slot)
        if folder:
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
        self.glance(lit if self.target else None)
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
        if any(f is whose for f in self.folders):   # and there it is, on top
            self.errand("later", newest_with, whose["path"], [os.path.basename(p) for p in fresh])
        else:
            self.renew()                            # it went further in, and that is what shows
        return 1 if self.landing.own else done

    def forget(self, folder):
        """What was known of a folder, and of those that it is in, is not so any more."""
        low = folder.rstrip("\\/").lower() + "\\"
        for path in [p for p in self.known if low.startswith(p.rstrip("\\/").lower() + "\\")]:
            del self.known[path]
            self.looked.pop(path, None)

    def renew(self):
        """Something came to the folder that is showing, or went from it to one inside."""
        if self.deep:
            self.entering = self.deep[-1][2]
            self.errand("inside", inside_soon, self.entering)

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
            self.report(what, args, out)
        user.AllowSetForegroundWindow(0xFFFFFFFF)   # what opens may come to the front
        threading.Thread(target=run, daemon=True).start()

    def report(self, *news):
        """From any thread: have this heard on the one that draws."""
        self.news.append(news)
        user.PostMessageW(self.hwnd, NEWS, 0, 0)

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
        elif what in ("newest", "so far", "later"):
            if what != "so far":
                now = time.perf_counter()
                self.looked[args[0]] = now + max(STALE_S, 10 * (now - self.looking.pop(args[0], now)))
            self.learn(args[0], out, what == "later")
        elif what == "inside":
            self.enter(args[0], out)
        elif what == "found":
            self.found(*out)
        elif what == "arrived":
            if out:
                self.shelve(out)
        elif what == "tidy":
            pass
        elif not out:
            self.fail(args[0])
            self.give_back()
        elif what == "copy":
            self.copy(args[0])

    def learn(self, path, files, show):
        """A folder said what is new in it."""
        was = self.known.get(path, 0)
        changed = was != files or getattr(was, "folders", 0) != getattr(files, "folders", 0)
        self.known[path] = files
        if self.asked is not None and self.asked["path"] == path:
            whose = self.asked
            if self.subject(self.row) is whose:
                self.peek_at(whose)
        elif self.peeking and self.peeking.get("path") == path and not self.deep:
            if changed:
                self.peek_at(self.peeking)
        elif show and self.opened and not self.finder:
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
        if self.kind(i) == "find":
            return self.click_find()
        self.end_find()
        if i < len(self.folders):
            self.errand("open", launch, self.folders[i]["path"])
        elif not self.picking:
            what = self.which()
            if not what:
                return
            self.picking = True
            self.errand("pick", ask_for, what)
        self.beware()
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
        if self.finder and not self.pressed and (x, y) == self.rested:
            return                                  # it only lies there, and the keys pick
        self.rested = None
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
            self.listen()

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
        self.press_path = self.path_at(self.press_slot)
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
                if self.path_at(slot) == self.press_path:       # not another by now
                    self.pick_out(slot)
            elif i is not None and i == self.press_row:
                self.choose(i)

    def held_files(self):
        """What a drag from here would take along: one file that is showing, or all that
        is on the shelf."""
        if self.press_path:
            return (self.press_path.rstrip("\\"),)
        return tuple(self.tray) if self.kind(self.press_row) == "shelf" else ()

    def pick_out(self, slot):
        """A row of the drawer was clicked: a folder is gone into, a file opens."""
        within = self.deep[-1][2] if self.deep else None
        if slot == BACK:
            return self.go_back()
        if slot == LOOK and not within:
            return self.go_in(self.peeking["path"])
        path = self.path_at(slot) or within
        if path != within and path.endswith("\\"):
            return self.go_in(path)
        self.errand("open", launch, path)
        self.end_find()
        self.beware()
        self.linger(0.16)

    def show_place(self, path):
        """Open the folder that something is in, with it picked out."""
        self.errand("open", reveal, path.rstrip("\\"))
        self.end_find()
        self.beware()
        self.linger(0.16)

    def on_message(self, hwnd, msg, wp, lp):
        if msg == 0x0312 and wp == FIND:                            # the shortcut
            self.call()
            return 0
        if msg == AFRESH:                                           # what did Explorer leave?
            self.listen()
        if self.finder:
            if msg in (0x0100, 0x0104):                             # a key; or with Alt, that a
                self.key(wp)                                        # shortcut has left held down
                return 0
            if msg in (0x0102, 0x0106):                             # what it makes
                self.type_in(chr(wp & 0xFFFF))
                return 0
            if msg == 0x0112 and wp & 0xFFF0 == 0xF100:             # Alt by itself: there is no
                return 0                                            # menu to go to
            if msg == 0x0006 and not wp & 0xFFFF and not self.held:     # another window has them
                self.end_find()
        return super().on_message(hwnd, msg, wp, lp)

    def wheel(self, delta, resize):
        """Turn the page; or resize about the centre, a notch at a time."""
        if not resize:
            self.scroll(delta)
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
        path = (self.path_at(slot) or "").rstrip("\\")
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
        elif self.kind(i) == "find":
            lines = self.shortcut.lines() + lines
        elif path:
            lines = [(1, 0, "Open"), (31, 0, "Show in its folder"), (6, 0, "Copy")] + (
                [(9, 0, "Take off the shelf")] if on_shelf else []) + [None] + lines
        chosen = self.ask(lines)
        if path and chosen == 1:
            self.errand("open", launch, path)
        elif path and chosen == 31:
            self.show_place(path)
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
        elif chosen >= 59:
            self.shortcut.choose(chosen)
            self.save_cfg()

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
        if self.finder:
            self.finder.close()
        self.drop_fonts()
        if self.scrap:
            self.scrap.close()
            self.scrap = None
        gp.DeleteStringFormat(self.format)
        super().close()
