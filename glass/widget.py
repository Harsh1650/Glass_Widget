"""What the widgets share: a window with a drop of glass in it that moves on springs, manners
towards each other and to what fills the screen, and the loop that runs them all.

At rest a widget is a disc. It can be dragged, it swells and ripples when touched, and the
light on it follows a pointer that comes near. When another widget opens over it, it glides
aside, and comes back when that has closed. What lies on it, and whether it can become
something else, is up to each widget.
"""

import ctypes
import gc
import importlib
import json
import math
import os
import threading
import time
import traceback
import zlib
from ctypes import byref

from .chip import AROUND, SETTINGS, Chip, Glass, GpuError, Wallpaper
from .motion import Spring, clamp, lerp, mix, smooth
from .windows import (F, P, POINT, STARTUP, TRACKMOUSE, U, WDA_EXCLUDEFROMCAPTURE, WDA_NONE,
                      WNDCLASS, WNDPROC, Surface, animations_on, argb, asleep, class_of, cursor,
                      desktop_available, dwm, each_window, gp, kernel, light_theme, monitor_of, ole,
                      read_power, user, wide, window_box)

LIGHT = -2.2                    # where light comes from at rest: over the left shoulder
SWEEP_S = 0.75                  # a sweep of light down through the glass
SCALE_MIN = 0.34
BOX = 220.0                     # a disc's width at a size of 1, less its margin
STRETCH = 0.000062              # how much a pixel a second stretches it

# Each colour as (on dark glass, on light glass).
GREEN = ((62, 214, 98), (30, 158, 66))
AMBER = ((255, 179, 46), (214, 128, 0))
RED = ((255, 82, 74), (219, 44, 38))
AIR = ((104, 184, 255), (0, 112, 220))
INK = ((248, 248, 250), (24, 24, 28))
TINT = ((20, 20, 25), (248, 248, 251))

# What each one is called to start it: its module, its class, and its window's kind.
WIDGETS = {"ring": ("ring", "Ring", "FluentStatusRing"),
           "folders": ("folders", "Folders", "FluentFolders"),
           "apps": ("apps", "Apps", "FluentApps")}
NEWS, BEAT = 0x8001, 0x8002     # messages to itself: something was found out; time for a frame
EARLY = 0.03                    # how much sooner it can ask how things are, to wake up less
FLAT, DARK = (0.0, 0.0, 1.0, 1.0) + (0.0,) * 4, (0.0,) * 8      # no pane, no rainbow

family = []                     # the widgets that are showing
wanted = []                     # and those that have been asked for


def shared(a, b):
    """How much of a screen two boxes (left, top, right, bottom) both cover."""
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def around(*shapes):
    """The middle, in whole pixels, and half the width and height of a box that holds
    every (x, y, half width, half height)."""
    out = []
    for i in (0, 1):
        low, high = (min(s[i] - s[i + 2] for s in shapes), max(s[i] + s[i + 2] for s in shapes))
        middle = round((low + high) / 2)
        out.append((middle, max(high - middle, middle - low)))
    return (out[0][0], out[1][0]), (out[0][1], out[1][1])


class Widget:
    """A disc of glass with a window of its own."""

    KIND, TITLE, FILE = "FluentWidget", "Widget", "widget.json"
    SCALE_MAX = 1.0
    polls = False                               # it only asks how things are, now and then
    calm = False                                # nothing moves but its colours
    opened = pinned = False                     # whether it is more than a disc
    carried = summoned = False                  # is a file held over it; is it open only to find
    before = None                               # the window that had the keyboard until then

    def __init__(self):
        cfg = self.load_cfg()
        # `unit` converts saved positions and never changes; `dpr` follows the
        # monitor the widget is on.
        self.unit = self.dpr = user.GetDpiForSystem() / 96.0
        size = cfg.get("scale")
        self.scale_f = clamp(size if isinstance(size, (int, float)) else self.first_size(),
                             SCALE_MIN, self.SCALE_MAX)
        self.mode = "glass"
        self.theme_light = light_theme()
        Spring.instant = not animations_on()

        # Motion
        self.pop = Spring(1.0, 0.38, 0.46)          # the whole drop swelling
        self.sx = Spring(0.0, 0.36, 0.42)           # stretch along a drag
        self.sy = Spring(0.0, 0.36, 0.42)
        self.glow = Spring(0.0, 0.30, 0.90, 0.004)  # light under the finger
        self.tone = Spring(1.0 if self.theme_light else 0.0, 0.50, 1.0, 0.004)
        self.fold = Spring(0.0, 0.66, 0.80)         # 0 not here yet, 1 all the way down
        self.light = Spring(LIGHT, 0.85, 0.42, 0.007)   # angle the light comes from
        self.px = Spring(0.0, 0.34, 0.78, 0.2)      # its middle, in screen pixels
        self.py = Spring(0.0, 0.42, 0.76, 0.2)
        self.gx = Spring(0.0, 0.42, 0.80, 0.2)      # the way of a glide
        self.gy = Spring(0.0, 0.42, 0.80, 0.2)
        self.springs = [self.pop, self.sx, self.sy, self.glow, self.fold, self.light,
                        self.px, self.py]
        self.swept = self.rippled = -9.0            # when each last set off
        self.stir = 0.0                             # 1 while a ripple is a held row's

        # Glass
        self.paper = Wallpaper()
        self.ink = self.frame = None
        self.covered = self.placed = None           # what the mouse feels, and where
        self.seen_at, self.lit = None, (0.0, 0.0)   # where the last frame was drawn, over what
        self.roam = self.look_due = 0.0             # until when it may go anywhere
        self.look_gap = 0.1
        self.gpu_due = self.gpu_wait = 0.0
        self.excluded, self.dirty = False, True     # dirty: the ink needs drawing again

        # Place and manners
        self.home = self.spot = self.anchor = (0, 0)    # middle of the disc; the list; the window
        self.own = None                             # where it was put, maybe on a screen that is away
        self.rest, self.back_at = None, 0.0         # its place while it gives way; when to go back
        self.gliding = False
        self.called = False                         # another widget opened, closed or moved
        self.told = None                            # what the others know of this one
        self.pressed = self.moved = self.hover = self.closing = False
        self.held = False                           # a menu is open
        self.away = self.seen = False               # it left its screen to another; its window shows
        self.grip = self.press_at = (0, 0)
        self.trail = (0.0, 0.0)
        self.save_at = self.due = 0.0               # when to save, and to take a step
        self.was_near = False
        self.pointer = None

        self.begin(cfg)
        self._tools()
        self._window()
        self.glass = Glass(self.hwnd)
        self.place(cfg)
        self.keep_on_screen()
        self.apply_mode()
        self.last = time.perf_counter()
        family.append(self)
        self.arrive()
        self.step()
        self.give_way()

    def begin(self, cfg):
        """What a widget has of its own, before there is a window."""

    def _tools(self):
        """Pens and brushes made once and recoloured, never made per frame."""
        self.pen, self.brush, self.path, self.world = P(), P(), P(), P()
        gp.CreatePen1(0, 1.0, 0, byref(self.pen))       # 0: width scales too
        gp.SetPenLineCap197819(self.pen, 2, 2, 0)
        gp.SetPenLineJoin(self.pen, 2)
        gp.CreateSolidFill(0, byref(self.brush))
        gp.CreatePath(0, byref(self.path))
        gp.CreateMatrix(byref(self.world))

    def _window(self):
        self.proc = WNDPROC(self.message)
        inst = kernel.GetModuleHandleW(None)
        wc = WNDCLASS(proc=ctypes.cast(self.proc, P).value, inst=inst,
                      cursor=user.LoadCursorW(None, 32512), name=self.KIND)
        user.RegisterClassW(byref(wc))
        # layered | tool window | topmost | never takes focus
        self.hwnd = user.CreateWindowExW(0x80000 | 0x80 | 0x8 | 0x08000000,
                                         self.KIND, self.TITLE, 0x80000000,
                                         0, 0, 1, 1, None, None, inst, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        user.SetPropW(self.hwnd, "GlassKin", kin())

    # -- settings ------------------------------------------------------------

    @classmethod
    def file(cls):
        return os.path.join(SETTINGS, cls.FILE)

    def first_size(self):
        return 0.5

    def load_cfg(self):
        try:
            with open(self.file(), encoding="utf-8") as f:
                cfg = json.load(f)
            if self.sound(cfg):
                return cfg
        except OSError:
            return {}
        except ValueError:
            pass
        try:
            os.replace(self.file(), self.file() + ".unreadable")    # never write over it
        except OSError:
            pass
        return {}

    def sound(self, cfg):
        """Whether what was saved can be used."""
        return isinstance(cfg, dict)

    def settings(self):
        """What to save."""
        x, y = self.own or self.rest or self.home
        return {"x": round(x / self.unit, 1), "y": round(y / self.unit, 1),
                "scale": round(self.scale_f, 4)}

    def save_cfg(self):
        """Written whole beside the old one and then swapped, so that a power cut cannot
        leave half of it."""
        self.save_at = 0.0
        try:
            os.makedirs(SETTINGS, exist_ok=True)
            with open(self.file() + ".new", "w", encoding="utf-8") as f:
                json.dump(self.settings(), f, ensure_ascii=False, indent=1)
            os.replace(self.file() + ".new", self.file())
        except OSError:
            pass

    # -- place and shape -----------------------------------------------------

    def radius(self, scale):
        """Of the disc, in whole pixels."""
        return int((BOX * scale + 12) * self.dpr - 12) // 2

    def place(self, cfg):
        """Where it was, or where it goes on its first day."""
        try:
            self.home = cfg["x"] * self.unit, cfg["y"] * self.unit
        except (KeyError, TypeError):
            self.home = self.first_place()

    def first_place(self):
        left, top, right, bottom = monitor_of(0, 0)[2]
        r = self.radius(self.scale_f) + 24 * self.dpr
        return right - r, bottom - r

    def on_screen(self, x, y, w=None, h=None):
        """The nearest place where all of it is on a screen: of a disc, or of a list, which
        also stays clear of the taskbar."""
        r, (_, full, free) = self.radius(self.scale_f), monitor_of(x, y)
        left, top, right, bottom = full if w is None else free
        gap, w, h = 2 * self.dpr, w or r, h or r
        return (round(clamp(x, left + w + gap, max(left + w + gap, right - w - gap))),
                round(clamp(y, top + h + gap, max(top + h + gap, bottom - h - gap))))

    def measure(self):
        """How big it is, in whole pixels."""
        self.r0 = self.radius(self.scale_f)

    def shape(self):
        """What it is, or is on its way to be: middle, half width and height."""
        at = (self.gx.to, self.gy.to) if self.gliding else self.home
        return (*at, self.r0, self.r0)

    def body(self):
        """What it is at this moment."""
        return self.px.x, self.py.x, self.r0, self.r0

    def morph(self):
        """How much of a list it is by now: 0 the disc, 1 the list."""
        return 0.0

    def lens(self):
        """How thick the glass is: the length in pixels that all its bending goes by. A disc
        is one lens from its middle to its edge."""
        return self.r0

    def outline(self):
        """Half the width and height at this moment, and how round the corners are."""
        return self.r0, self.r0, self.r0

    def box_of(self, shape):
        x, y, w, h = shape
        return x - w, y - h, x + w, y + h

    def aim(self, jump=False):
        """Send the glass to the shape and place it should have."""
        for spring, to in zip((self.px, self.py), self.home):
            if jump:
                spring.jump(to)
            else:
                spring.to = float(to)
        self.announce()

    def beside_home(self):
        """Where the open one goes."""
        return self.home

    def shift(self, dx, dy):
        """Everything moves together."""
        self.home, self.spot, self.anchor = (
            (x + dx, y + dy) for x, y in (self.home, self.spot, self.anchor))
        self.px.shift(dx)
        self.py.shift(dy)

    def keep_on_screen(self):
        """The screens changed: be where it belongs, or if that screen is away as near to it
        as can be."""
        self.measure()
        self.own = self.own or self.rest or self.home
        self.home, self.rest, self.gliding = self.on_screen(*self.own), None, False
        self.spot = self.beside_home()
        self.aim(jump=True)
        self.layout()
        if not self.opened:
            self.make_room()                        # others may have come to the same place

    def layout(self):
        """Pictures for the size it has now."""
        self.anchor = self.home
        margin = self.room(self.r0)
        self.picture((self.r0 + margin,) * 2, None, (self.r0, self.r0), self.r0)

    def room(self, lens):
        """How far a shadow can reach, and a drop trail behind."""
        return math.ceil(max(14 * self.dpr, 0.42 * lens))

    def picture(self, window, view, largest, lens):
        """The only place where pictures are made or replaced. All sizes are halves: of the
        window; of the `view`, the part of it that is drawn on, with its middle; and of the
        glass at its largest."""
        if self.ink:
            self.ink.close()
        self.drop_frame()
        self.W, self.H = (2 * math.ceil(v) for v in window)
        x, y, w, h = view or (0, 0, *window)
        w, h = 2 * math.ceil(w), 2 * math.ceil(h)
        self.view = round(self.W / 2 + x) - w // 2, round(self.H / 2 + y) - h // 2, w, h
        self.margin = self.room(lens)
        self.inner = tuple(2 * math.ceil(v) for v in largest)
        self.sight = tuple(4 * math.ceil((v + AROUND * lens) / 2) for v in largest)
        self.ink = Surface(wide(self.inner[0]), self.inner[1])
        self.dirty = True

    def drop_frame(self):
        if self.frame:
            self.frame.close()
            self.frame = None

    def corner(self):
        """The window's top left. The glass comes down into place as it arrives."""
        high = (1.0 - self.fold.x) * self.r0 * 0.55
        return round(self.anchor[0] - self.W / 2), round(self.anchor[1] - high - self.H / 2)

    def off(self):
        """Where the middle of the glass is in its picture."""
        x, y = self.body()[:2]
        return (x - self.anchor[0] + self.W / 2 - self.view[0],
                y - self.anchor[1] + self.H / 2 - self.view[1])

    # -- the others ----------------------------------------------------------

    def others(self):
        """The other widgets that are here to stay, as (widget, box, whether it is open)."""
        return [(w, w.box_of(w.shape()), w.opened) for w in family
                if w is not self and not w.closing]

    def announce(self):
        """Let the others know where this one is, or will be in a moment."""
        now = self.shape(), self.opened, self.closing
        if now != self.told:
            self.told = now
            for w in family:
                if w is not self:
                    w.called, w.due = True, 0.0

    def meets(self, at, boxes, gap=0.0):
        """Whether its disc would touch any of these boxes there."""
        r = self.r0 + gap
        disc = at[0] - r, at[1] - r, at[0] + r, at[1] + r
        return any(shared(disc, b) for b in boxes)

    def rubs(self, at, gap=0.0):
        """The other discs that it would lie on there, or be closer to than this."""
        return [w for w, _, is_open in self.others()
                if not is_open and math.dist(at, w.shape()[:2]) < self.r0 + w.r0 + gap]

    def place_beside(self, boxes, near, along):
        """The place next to these boxes, on the screen and free, that is closest to `near`;
        in line with `along`, if there is room. None if there is no such place."""
        r, gap, places = self.r0, 10 * self.dpr, []
        steps = [v * r for v in (0, -2, 2, -4, 4, -6, 6)]
        for left, top, right, bottom in boxes:
            xs, ys = (left - gap - r, right + gap + r), (top - gap - r, bottom + gap + r)
            places += [(x, y) for x in xs
                       for y in [along[1] + s for s in steps] + [top + r, bottom - r]]
            places += [(x, y) for y in ys
                       for x in [along[0] + s for s in steps] + [left + r, right - r]]
        lists = [box for _, box, is_open in self.others() if is_open]
        free = [p for p in {self.on_screen(*p) for p in places}
                if not self.meets(p, lists, 4 * self.dpr) and not self.rubs(p, 4 * self.dpr)]
        return min(free, key=lambda p: math.dist(p, near)) if free else None

    def give_way(self):
        """Another widget opened, closed or moved. A disc that is under an open one makes
        room for it, and goes home when it can."""
        self.called = False
        if self.opened or self.pressed or self.closing:
            return
        rest, at = self.rest or self.home, self.shape()[:2]
        lists = [box for _, box, is_open in self.others() if is_open]
        if not self.meets(rest, lists):
            if self.rest and at != rest and not self.gliding:       # its place is free again
                if time.perf_counter() >= self.back_at > 0:
                    if self.rubs(rest, -0.4 * self.r0):
                        self.rest = None            # someone else was put there: stay here
                        self.stay(rest, at)
                    else:
                        self.glide(rest)
                elif not self.back_at:
                    self.back_at = time.perf_counter() + 0.30
            return
        if not self.meets(at, lists):
            return                                  # out of the way already
        to = self.place_beside(lists, at, rest)
        if to:
            self.rest = rest
            self.glide(to)

    def make_room(self):
        """Put down on another disc, or grown into one, it slides off its edge, the shortest
        way. Discs may touch."""
        places = []
        for w in self.rubs(self.home, -3 * self.dpr):
            x, y = w.shape()[:2]
            far, way = self.r0 + w.r0 + 6 * self.dpr, math.atan2(self.home[1] - y, self.home[0] - x)
            places += [self.on_screen(x + far * math.cos(way + k * math.pi / 12),
                                      y + far * math.sin(way + k * math.pi / 12))
                       for k in range(24)]
        lists = [box for _, box, is_open in self.others() if is_open]
        free = [p for p in places if not self.rubs(p) and not self.meets(p, lists)]
        if free:
            to = min(free, key=lambda p: math.dist(p, self.home))
            self.stay(self.home, to)
            self.glide(to)

    def stay(self, was, at):
        """From now on it belongs here, unless its own place is on a screen that is away."""
        if self.own == was:
            self.own = at
            self.save_cfg()

    def glide(self, to):
        self.gx.jump(self.home[0])
        self.gy.jump(self.home[1])
        self.gx.to, self.gy.to = map(float, to)
        self.gliding, self.back_at = True, 0.0
        self.announce()

    def go_along(self, dt):
        """One step of a glide: everything moves together, stretched a little by it."""
        was = self.gx.x, self.gy.x
        self.gx.step(dt)
        self.gy.step(dt)
        self.shift(self.gx.x - was[0], self.gy.x - was[1])
        gain = STRETCH / self.dpr
        self.sx.to, self.sy.to = (clamp(v * gain, -0.12, 0.12) for v in (self.gx.v, self.gy.v))
        if self.gx.arrived() and self.gy.arrived():
            self.settle_down()

    def settle_down(self):
        """The glide is over, or something more important came up."""
        self.gliding, self.sx.to, self.sy.to = False, 0.0, 0.0
        was = [round(s - h) for s, h in zip(self.spot, self.home)]
        self.home = tuple(map(round, self.home))
        if self.home == self.rest:
            self.rest = None
        self.spot = self.beside_home()
        self.aim()
        if [s - h for s, h in zip(self.spot, self.home)] != was:
            self.layout()
        else:
            self.anchor = tuple(map(round, self.anchor))
        self.called = True                          # much can have changed on the way
        if self.rest is None:
            self.make_room()

    def drop_here(self):
        """Let go after a drag. This is its place from now on, or the nearest to it that is
        on the screen and free."""
        self.rest = None
        self.own = self.on_screen(*self.home)
        self.save_cfg()
        if self.own != tuple(map(round, self.home)):
            self.glide(self.own)
        else:
            self.settle_down()

    def go_home(self, now):
        """Time to see whether its own place is free."""
        if (self.opened or self.pressed or self.hover or self.engaged()
                or user.GetAsyncKeyState(1) & 0x8000):
            self.back_at = now + 0.30               # not from under a hand, or a dragged file
        else:
            self.give_way()
            if now >= self.back_at:
                self.back_at = 0.0

    def engaged(self):
        """Whether something is being done with it that is not to be disturbed."""
        return self.held

    # -- coming and going ----------------------------------------------------

    def arrive(self):
        """Come down onto the screen, with light running round as it lands."""
        self.fold.tune(0.66, 0.80)
        self.fold.to = 1.0
        self.light.x = self.light.to - 4.4

    def leave(self):
        """Go up and out of sight. step() sees to the rest once it is."""
        self.fold.tune(0.40, 1.0)
        self.fold.to = 0.0

    def make_way(self):
        """Leave the screen to what fills it, or come back when that is over; not while
        something is being done with it."""
        filled = monitor_of(self.px.x, self.py.x)[0] in stage.filled
        if filled != self.away and not self.closing and not (
                filled and (self.pressed or self.engaged())):
            self.away = filled
            self.leave() if filled else self.arrive()

    def hide(self):
        """Out of sight, it needs no watch on the screen either, so nothing is in the way of
        a video or a game."""
        self.seen = False
        user.ShowWindow(self.hwnd, 0)
        if self.hover:
            self.left()
        self.glass.unwatch()
        self.glass.blind()

    # -- backdrop ------------------------------------------------------------

    def apply_mode(self):
        """Live glass has to leave the widget out of its own view of the screen,
        or it would see itself and feed back into the blur."""
        want = self.mode == "glass"
        self.excluded = bool(user.SetWindowDisplayAffinity(
            self.hwnd, WDA_EXCLUDEFROMCAPTURE if want else WDA_NONE)) and want
        self.glass.unwatch()
        self.glass.blind()
        self.look_due = 0.0
        if self.mode != "blur" and self.excluded == want:
            self.paper.close()
        self.dirty = True

    def chip(self, now, monitor):
        """Have the graphics chip ready for this monitor and size, if it can be. Only a
        finished frame (see render) shortens the wait before the next try: a chip that starts
        and then fails would hold things up."""
        if now < self.gpu_due:
            return False
        try:
            self.glass.values[30] = self.dpr
            self.glass.open(monitor, self.view[2:], self.sight, self.inner)
            return True
        except GpuError:
            self.no_chip(now)
            return False

    def no_chip(self, now):
        """It went away, as in a driver update, or this glass cannot be had. A plain disc
        stands in meanwhile."""
        chip = self.glass.chip
        if chip and chip.dev and chip.lost():
            chip.fail()
            for w in family:
                w.dirty, w.due = True, 0.0
        self.glass.close()
        self.gpu_wait = min(30.0, self.gpu_wait * 2 or 0.25)
        self.gpu_due = now + self.gpu_wait
        self.dirty = True
        return False

    def places(self):
        """Every (middle, half size) that the glass has now or may have in a moment."""
        x, y, w, h = self.body()
        return [(x, y, w, h), (*self.shape()[:2], self.r0, self.r0)]

    def need(self, now, bounds):
        """The part of the monitor to keep an eye on."""
        if self.pressed and self.moved:
            self.roam = now + 1.0
        if now < self.roam:
            return bounds                           # dragged, it may end up anywhere
        (x, y), (w, h) = around(*self.places())
        more = 1.15 * AROUND * self.lens() + 0.16 * self.r0 + 4 * self.dpr
        high = (1.0 - self.fold.x) * self.r0 * 0.55 if self.fold.x < 1.0 else 0.0
        # Never less than a sliver, even when it is dragged off the screen altogether.
        left = min(bounds[2] - 16, max(bounds[0], math.floor(x - w - more)))
        top = min(bounds[3] - 16, max(bounds[1], math.floor(y - h - more - high)))
        return (left, top, max(left + 16, min(bounds[2], math.ceil(x + w + more))),
                max(top + 16, min(bounds[3], math.ceil(y + h + more))))

    def look_behind(self, now, active):
        """See to it that the glass knows what lies behind it. True when that changed."""
        glass = self.glass
        if self.mode not in ("glass", "blur"):
            glass.unwatch()
            return False
        monitor, bounds, _ = monitor_of(self.px.x, self.py.x)
        if not self.chip(now, monitor):
            return False
        if self.mode == "blur" or not self.excluded:
            glass.unwatch()
            if now < self.look_due:
                return False
            self.look_due = now + 5.0
            new = self.paper.load(bounds[2] - bounds[0], bounds[3] - bounds[1])
            if self.paper.pic and (new or not glass.ready or glass.area != bounds):
                glass.hang(self.paper.pic, bounds)
                return True
            return False
        desk = glass.watch(bounds)
        glass.want(self.need(now, bounds), bounds, not active and not self.pressed)
        if glass.short() and not glass.photo:
            survey(desk, now, 0 if glass.ready else 60)     # the very first can take a moment
        if desk.live(now):
            self.look_due = 0.0
            return not active and glass.differs() is True
        # Windows will not share the screen just now: take pictures of it instead.
        if now < self.look_due and not active:
            return glass.differs() is True
        new = None
        if desktop_available():
            x, y = (at + v + o for at, v, o in zip(self.corner(), self.view, self.off()))
            w, h = self.sight[0] / 2 + 8, self.sight[1] / 2 + 8
            new = glass.snap(bounds, tuple(map(round, (x - w, y - h, x + w, y + h))))
        self.look_gap = 0.08 if new else min(0.5, max(0.012, self.look_gap * 1.3))
        self.look_due = now + self.look_gap
        return not active and glass.differs() is True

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
        x, y = (1e6, 1e6) if Spring.instant or power.saving else cursor()
        mx, my, w, h = self.body()
        x, y, size = x - mx, y - my, max(w, h)
        far = math.hypot(x, y) / size
        near = smooth((5.0 - far) / 3.0) * smooth(far / 0.5)
        k = near / max(1e-6, far * size)
        angle = math.atan2(math.sin(LIGHT) * (1 - near) + y * k,
                           math.cos(LIGHT) * (1 - near) + x * k) + 5 * self.sx.x - 3 * self.sy.x
        turned = (angle - self.light.to + math.pi) % (2 * math.pi) - math.pi
        if abs(turned) > 0.02:
            self.light.to += turned

    def notices(self, at):
        """Whether a pointer that moved is near enough for the light to follow it."""
        if at == self.pointer or not self.seen:
            return False
        self.pointer = at
        x, y, w, h = self.body()
        near = math.dist(at, (x, y)) < 5.0 * max(w, h)
        was, self.was_near = self.was_near, near
        return near or was

    def stirred(self):
        """Whether what lies behind it has changed to the eye, when nothing else has. Most of
        what Windows reports is only near, or the same as before."""
        if not (self.glass.fresh or self.glass.unsure or self.glass.news):
            return False
        try:
            return self.glass.differs() is True
        except GpuError:
            return True                             # its next step will see to that

    def redraw(self):
        """The same glass over a new picture, with nothing else worked out again. False if it
        needs more than that, as when what is behind became brighter."""
        glass = self.glass
        if not self.covered or self.dirty:
            return False
        glass.sense()
        if abs(glass.lum - self.lit[0]) + abs(glass.uneven - self.lit[1]) > 0.02:
            return False
        try:
            glass.draw(None, False, True)
            glass.show(self.view[:2])
            self.keep_pace(time.perf_counter())
            return True
        except GpuError:
            return False                            # and its next step will see to that

    def keep_pace(self, now):
        """Something moves behind the glass: do not wait for the next look."""
        desk = self.glass.desk
        if desk:
            desk.gap = 0.066 if power.saving else 0.0
            desk.due = now + desk.gap

    def sweep(self):
        """Send a bent, light-splitting edge down through the glass."""
        if not Spring.instant:
            self.swept = time.perf_counter()
            self.light.v += 7.0

    # -- frame ---------------------------------------------------------------

    def tend(self, now):
        """What is due in this widget, before anything moves."""

    def inks(self):
        """The springs that move what is drawn on the glass."""
        return ()

    def settle(self, now, active):
        """After everything has moved. Returns whether more is moving than the springs."""
        return False

    def times(self, now):
        """When it next has something to do, all being still."""
        return ()

    def step(self):
        """Advance to now and draw if anything changed. Returns how long it may sleep;
        0 means another frame is wanted straight away."""
        now = time.perf_counter()
        dt = min(now - self.last, 1 / 30)
        self.last = now
        if stage.filled or self.away:
            self.make_way()
        if self.pressed and self.moved:
            self.follow(dt)
        if self.gliding:
            self.go_along(dt)
        if self.called:
            self.give_way()
        self.tend(now)
        if self.back_at and now >= self.back_at:
            self.go_home(now)

        self.aim_light()
        active = drawn = False
        for s in self.springs:
            active |= s.step(dt)
        for s in self.inks():
            drawn |= s.step(dt)
        self.dirty |= drawn
        if not self.fold.to and self.fold.x < 0.02:
            if self.closing:
                user.DestroyWindow(self.hwnd)
                return 1.0
            if self.seen:
                self.hide()
        active |= self.settle(now, active or self.dirty)
        active |= drawn or now - self.swept < SWEEP_S or now - self.rippled < 1.2 or self.gliding
        out = self.away and not self.seen           # nobody can see it, so it draws nothing
        if not out:
            active = self.look_and_draw(now, dt, active or self.dirty)
        if self.save_at and now >= self.save_at:
            self.save_cfg()
        if active or self.pressed and self.moved:
            return 0.0
        times = [self.save_at, self.back_at, 0.0 if out else self.look_due, *self.times(now)]
        if self.roam > now:
            times.append(self.roam)
        return max(0.002, min([t for t in times if t] + [now + 10.0]) - time.perf_counter())

    def look_and_draw(self, now, dt, active):
        """Look behind the glass, and draw it if anything is different. Whether there is more
        to come."""
        try:
            new = self.look_behind(now, active and not self.calm)
        except GpuError:
            new = self.no_chip(now)
        self.aim_tone()
        if self.tone.step(dt):
            self.dirty = active = True
        if active or self.dirty or new:
            self.render(now, only_behind=not (active or self.dirty))
        if not self.seen:
            self.seen = True                        # its first picture is there
            user.ShowWindow(self.hwnd, 8)           # without taking focus
        return active or self.dirty

    def grown(self):
        """How large it is shown, compared to its pictures."""
        return 1.0

    def give(self):
        """How much of a stretch it follows. A list only gives a little, so that it stays
        readable while it is dragged."""
        return 1.0

    def deform(self):
        """The 2x2 that swells, stretches and folds the drop."""
        give = self.give()
        sx, sy = self.sx.x * give, self.sy.x * give
        pull = math.hypot(sx, sy)
        a = d = k = self.pop.x * self.grown()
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
            a, b, d = a * lerp(0.90, 1.0, f), b * lerp(0.90, 1.0, f), d * lerp(1.12, 1.0, f)
        most = self.spill(a, b, d)
        if most > 1.03 and self.regrow():
            most = self.spill(a, b, d)
        return (a, b, d) if most <= 1.0 else (a / most, b / most, d / most)

    def spill(self, a, b, d):
        """How much too large it is for its picture; 1 or less when it fits."""
        (x, y), (w, h, _), (_, _, wide_, high) = self.off(), self.outline(), self.view
        return max((abs(a) * w + abs(b) * h) / max(1.0, min(x, wide_ - x) - 1),
                   (abs(b) * w + abs(d) * h) / max(1.0, min(y, high - y) - 1))

    def regrow(self):
        """Make a picture that it fits in, rather than squeeze it into this one."""
        return False

    def shade(self, fight):
        """How strongly the glass is tinted; `fight` is how little the backdrop helps."""
        return 0.14 + 0.42 * fight

    def haze(self):
        """How far what is drawn on it is out of focus."""
        return 0.0

    def plates(self, lens):
        """Sixteen numbers for the panes that rise from the glass, or none."""
        return FLAT * 2

    def rainbow(self, lens, now):
        """Eight numbers for a rainbow that runs round the glass, or none."""
        return DARK

    def draw_content(self, g, now, t):
        """What lies on the glass, onto a clean sheet of which the middle is the glass's."""

    def render(self, now, only_behind=False):
        """Draw a frame. `only_behind` says that nothing else has changed."""
        ink, t = None, self.tone.x
        a, b, d = self.deform()
        if self.dirty:
            self.dirty, ink = False, self.ink
            gp.ResetWorldTransform(ink.g)
            gp.GraphicsClear(ink.g, 0)
            self.draw_content(ink.g, now, t)
        if not self.chip(now, monitor_of(self.px.x, self.py.x)[0]):
            return self.plain(a, b, d)
        glass, at, R, v = self.glass, self.corner(), self.lens(), self.glass.values
        (x, y), (w, h, round_) = self.off(), self.outline()
        spot = at[0] + self.view[0] + x, at[1] + self.view[1] + y
        det = (a * d - b * b) * R
        pull = math.hypot(self.sx.x, self.sy.x)
        trail = clamp(pull * 3.8, 0.0, 0.58) * (1 - smooth(self.morph() * 3))
        k, k2 = -trail / max(pull, 1e-6), 1 / max(1e-6, R * self.grown())
        fight = lerp(glass.lum, 1.0 - glass.lum, t)     # when the backdrop is no help
        p = (now - self.swept) / SWEEP_S
        front, force = lerp(-1.5, 1.7, 1 - (1 - clamp(p)) ** 1.8), 0.0
        if p < 1.0:
            force = 0.85 * smooth(p / 0.15) * (1 - smooth((p - 0.65) / 0.35))
        fold, coming = self.fold.x, self.fold.x < 0.999 or self.fold.v != 0.0
        if coming:
            front, force = lerp(-1.6, 1.8, fold), 1 - smooth((fold - 0.8) / 0.2)
        age = now - self.rippled
        energy = clamp(abs(self.light.v) * 0.10 + pull * 4)
        clear = glass.ready and self.mode in ("glass", "blur")
        v[0:12] = (a * R, b * R, b * R, d * R, d / det, -b / det, -b / det, a / det, x, y, *spot)
        v[24:28] = (w / R, h / R, round_ / R, R)
        v[30:40] = (self.dpr, self.margin,
                    self.sx.x * k, self.sy.x * k, 0.84 - 0.34 * trail, 0.75 * trail,
                    *[c / 255 for c in mix(*TINT, t)], self.shade(clamp(fight)))
        v[40:56] = (math.cos(self.light.x), math.sin(self.light.x), energy, float(clear),
                    self.trail[0] * k2, self.trail[1] * k2, clamp(self.glow.x),
                    age if age < 1.2 else -1.0,
                    t, float(self.mode == "none"), clamp(max((1 - fold) * 5, self.haze()), 0, 5),
                    clamp(fold * 5), front, force, float(coming), self.stir)
        v[56:72] = self.plates(R)
        v[76:84] = self.rainbow(R, now)
        more = 1.4 * self.margin + trail * R
        glass.only(x, y, abs(a) * w + abs(b) * h + more, abs(b) * w + abs(d) * h + more)
        try:
            glass.draw(ink or (None if glass.inked else self.ink), spot != self.seen_at,
                       only_behind or self.calm, self.calm)
            self.seen_at, self.lit = spot, (glass.lum, glass.uneven)
            if only_behind:
                self.keep_pace(now)
            self.present(at)
            self.gpu_wait = 0.0
        except GpuError:
            self.no_chip(now)
            self.plain(a, b, d)

    def plain(self, a, b, d):
        """Without the graphics chip: the same on a flat plate."""
        if not self.frame:
            self.frame = Surface(wide(self.W), self.H, dc=True)
        g, (x, y), (n, m) = self.frame.g, self.off(), self.inner
        gp.ResetWorldTransform(g)
        gp.GraphicsClear(g, 0)
        gp.SetMatrixElements(self.world, a, b, b, d, x + self.view[0], y + self.view[1])
        gp.SetWorldTransform(g, self.world)
        w, h, corner = self.outline()
        self.box(-w, -h, 2 * w, 2 * h, corner)
        self.fill(g, mix(*TINT, self.tone.x), 0.005 if self.mode == "none" else 0.90)
        self.frame.paint(self.ink, (-n / 2, -m / 2, n, m), (0, 0, n, m), over=True)
        self.seen_at = self.covered = None
        self.hand_over(self.frame, clamp(self.fold.x * 5))

    def present(self, at):
        """Show the glass, moving the window in the same breath so that the glass and its
        position never disagree. What the mouse feels is a shape too faint to see, as big as
        the disc or the list will be."""
        x, y, w, h = self.shape()
        if not self.opened:
            x, y = self.home                        # not where a glide will take it
        x, y = self.W / 2 + x - self.anchor[0], self.H / 2 + y - self.anchor[1]
        key = self.W, self.H, self.opened, w, h, round(x), round(y)
        if self.covered == key:
            self.glass.show(self.view[:2])
            if at != self.placed:
                # Same size and layer, no focus, nothing to redraw.
                user.SetWindowPos(self.hwnd, None, *at, 0, 0, 0x1 | 0x4 | 0x10 | 0x100 | 0x400)
                self.placed = at
            return
        self.drop_frame()
        felt = Surface(wide(self.W), self.H, dc=True)
        gp.GraphicsClear(felt.g, 0)
        self.box(x - w, y - h, 2 * w, 2 * h, self.felt_corner() if self.opened else w)
        gp.SetSolidFillColor(self.brush, 0x01000000)
        gp.FillPath(felt.g, self.brush, self.path)
        if not self.covered or self.covered[:2] != key[:2]:
            # A new size and its picture have to land on the same refresh, or the glass
            # jumps for a frame. So have both ready, then start with a fresh one.
            self.glass.chip.finish()
            dwm.DwmFlush()
            pace.kept = True
        self.glass.show(self.view[:2])
        self.hand_over(felt)
        felt.close()
        self.covered = key

    def felt_corner(self):
        return self.r0

    def hand_over(self, pic, solid=1.0):
        """Give Windows a picture, a size and a place all at once."""
        self.placed = self.corner()
        user.UpdateLayeredWindow(self.hwnd, None, byref(POINT(*self.placed)),
                                 byref(POINT(self.W, self.H)), pic.dc, byref(POINT(0, 0)), 0,
                                 byref(U(int(255 * solid) << 16 | 1 << 24)), 2)

    # -- drawing -------------------------------------------------------------

    def view_from(self, g, s=1.0, x=0.0, y=0.0):
        """Draw from here on at this scale and from this point of the glass."""
        gp.SetMatrixElements(self.world, s, 0, 0, s, self.inner[0] / 2 + x, self.inner[1] / 2 + y)
        gp.SetWorldTransform(g, self.world)

    def box(self, x, y, w, h, r):
        """A box with round corners, as the current path."""
        r = max(0.1, min(r, w / 2, h / 2))
        gp.ResetPath(self.path)
        for cx, cy, turned in ((x + w - 2 * r, y, 270), (x + w - 2 * r, y + h - 2 * r, 0),
                               (x, y + h - 2 * r, 90), (x, y, 180)):
            gp.AddPathArc(self.path, cx, cy, 2 * r, 2 * r, turned, 90)
        gp.ClosePathFigure(self.path)

    def line(self, x0, y0, x1, y1):
        """A straight line, as the current path."""
        gp.ResetPath(self.path)
        gp.AddPathBeziers(self.path, (F * 8)(x0, y0, x0 + (x1 - x0) / 3, y0 + (y1 - y0) / 3,
                                             x0 + 2 * (x1 - x0) / 3, y0 + 2 * (y1 - y0) / 3,
                                             x1, y1), 4)

    def fill(self, g, colour, alpha=1.0):
        gp.SetSolidFillColor(self.brush, argb(colour, alpha))
        gp.FillPath(g, self.brush, self.path)

    def stroke(self, g, colour, width, alpha=1.0):
        gp.SetPenColor(self.pen, argb(colour, alpha))
        gp.SetPenWidth(self.pen, width)
        gp.DrawPath(g, self.pen, self.path)

    # -- input ---------------------------------------------------------------

    def inside(self, x, y):
        """The window is square but a disc is not."""
        mx, my, w, h = self.shape()
        if self.opened:
            return abs(x - mx) <= w and abs(y - my) <= h
        return math.hypot(x - self.home[0], y - self.home[1]) <= w

    def follow(self, dt):
        """Keep the glass under the pointer and stretch it by how fast it goes."""
        x, y = cursor()
        dx, dy = x - self.grip[0] - self.px.x, y - self.grip[1] - self.py.x
        if dt > 0:
            gain = STRETCH / self.dpr / dt
            vx, vy = dx * gain, dy * gain
            pull = math.hypot(vx, vy)
            if pull > 0.15:
                vx, vy = vx * 0.15 / pull, vy * 0.15 / pull
            self.sx.to, self.sy.to = vx, vy
        self.px.jump(self.px.x)
        self.py.jump(self.py.x)
        self.shift(dx, dy)

    def track(self):
        """Be told when the pointer leaves. Whether it has only just come."""
        if self.hover:
            return False
        self.hover = True
        self.watch_pointer()
        return True

    def watch_pointer(self):
        user.TrackMouseEvent(byref(TRACKMOUSE(ctypes.sizeof(TRACKMOUSE), 2, self.hwnd, 0)))

    def strayed(self):
        """Whether the pointer has gone far enough from where it was pressed to be a drag."""
        x, y = cursor()
        return abs(x - self.press_at[0]) + abs(y - self.press_at[1]) > 5 * self.dpr

    def hovered(self):
        if self.track() and not self.pressed:
            self.pop.to = 1.02
        if self.pressed and not self.moved:
            self.moved = self.strayed()

    def left(self):
        self.hover = False
        if not self.pressed:
            self.pop.to = 1.0

    def press(self):
        x, y = cursor()
        if not self.inside(x, y) or self.closing:
            return
        if self.gliding:
            self.settle_down()
        self.pressed, self.moved = True, False
        self.press_at = (x, y)
        self.grip = self.trail = (x - self.px.x, y - self.py.x)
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
            self.drop_here()
        elif click:
            self.clicked()

    def clicked(self):
        pass

    def wheel(self, delta, resize):
        """The wheel turned, `delta` being 120 to a notch; `resize` with Ctrl held, which is
        also how a pinch on a touchpad arrives."""

    def menu(self):
        pass

    def ask(self, lines):
        """Show a menu of (number, 1 greyed or 8 ticked, words), or None for a rule.
        Returns the number chosen, or 0."""
        m = user.CreatePopupMenu()
        self.held = True
        try:
            for line in lines:
                n, state, words = line or (0, 0x800, None)
                user.AppendMenuW(m, state, n, words)
            user.SetForegroundWindow(self.hwnd)     # or a click elsewhere would not close it
            with Beat(self.hwnd):
                return user.TrackPopupMenu(m, 0x100 | 0x2, *cursor(), 0, self.hwnd, None)
        finally:
            user.DestroyMenu(m)
            self.held = False
            if not self.inside(*cursor()):
                self.left()

    def quit(self):
        self.closing = True
        user.SetPropW(self.hwnd, "GlassKin", None)  # asked for now, it has to come afresh
        self.save_cfg()
        self.leave()
        self.announce()                             # the others can have their places back

    def message(self, hwnd, msg, wp, lp):
        """What Windows has to say. The widget takes a step soon after, whatever it was. A menu
        can take long, with many steps meanwhile, so that is seen to at the end."""
        try:
            return self.on_message(hwnd, msg, wp, lp)
        except Exception:
            note(type(self).__name__)
            return 0
        finally:
            self.due = 0.0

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
            self.wheel(ctypes.c_short(wp >> 16 & 0xFFFF).value, bool(wp & 0x0008))
        elif msg == BEAT:
            turn()
            Beat.waiting = False
        elif msg == NEWS:
            pass                                                    # step() reads it
        elif msg == please():                                       # show another one
            if wp < len(WIDGETS):
                wanted.append(list(WIDGETS)[wp])
        elif msg == 0x02E0:                                         # new DPI
            self.dpr = (wp & 0xFFFF) / 96.0
            self.keep_on_screen()
        elif msg == 0x007E:                                         # displays changed
            Chip.forget()
            self.keep_on_screen()
        elif msg == 0x001A:                                         # settings changed
            self.theme_light = light_theme()
            Spring.instant = not animations_on()
            self.look_due = 0.0
        elif msg == 0x0021:
            return 3                                                # click, no focus
        elif msg == 0x0112 and wp & 0xFFF0 == 0xF060:
            pass                                    # Alt + F4 is meant for another window
        elif msg == 0x0010:
            self.quit()
        elif msg == 0x0016 and wp:                                  # signing out
            self.save_cfg()
        elif msg == 0x0002:
            self.gone()
        else:
            return user.DefWindowProcW(hwnd, msg, wp, lp)
        return 0

    def gone(self):
        """Its window has closed."""
        if self in family:
            family.remove(self)
            self.announce()

    def close(self):
        """Free all it has."""
        if self.ink:
            self.ink.close()
            self.ink = None
        self.drop_frame()
        self.paper.close()
        self.glass.close()
        # Windows would go on calling this widget's message() for the next one's window.
        user.UnregisterClassW(self.KIND, kernel.GetModuleHandleW(None))
        gp.DeletePen(self.pen)
        gp.DeleteBrush(self.brush)
        gp.DeletePath(self.path)
        gp.DeleteMatrix(self.world)


# --- All together -------------------------------------------------------------------

class Power:
    """The battery, asked once a second for everyone."""
    percent, saving, charging, due = 100, False, False, 0.0

    def look(self, now):
        if now >= self.due:
            self.due = now + 1.0
            self.percent, self.saving, self.charging = read_power()


power = Power()


class Stage:
    """Knows which screens something has to itself: a video, a presentation, a game. The
    widgets there leave until it is over."""
    due = again = 0.0                               # when to look; when to look at everything
    front = None                                    # which window was in front, and how
    filled = frozenset()                            # those screens

    def look(self, now, soon):
        """Four times a second, at next to no cost: all windows are only gone through when
        the one in front has changed, or every other second in case."""
        if self.due > soon:
            return
        self.due = now + 0.25
        hwnd = user.GetForegroundWindow()
        if self.filled and any(w.hwnd == hwnd and w.engaged() for w in family):
            return                                  # one was called up over it, but it goes on
        front = hwnd, window_box(hwnd), user.GetWindowLongPtrW(hwnd, -16)
        if front == self.front and now < self.again:
            return
        self.front, self.again = front, now + 2.0
        was, self.filled = self.filled, self.find()
        if self.filled != was:
            for w in family:
                w.due = 0.0

    @staticmethod
    def find():
        """On each screen, the first window of some size decides. In full screen it has no
        frame. One that can be moved or resized is only a large window, even if it is exactly
        as large as the screen."""
        todo, filled = dict(monitor_of(w.px.x, w.py.x)[:2] for w in family), set()

        def see(hwnd, front=False):
            # Not tools, or what is never used itself or lets clicks through.
            if (not user.IsWindowVisible(hwnd) or not user.GetWindowTextLengthW(hwnd)
                    or user.GetWindowLongPtrW(hwnd, -20) & 0x080000A0):
                return False
            box = window_box(hwnd)
            over = [m for m, full in todo.items() if shared(box, full) > 0.5 * shared(full, full)]
            # Start and its like have a screen to themselves too, but most of it is empty.
            if over and not asleep(hwnd) and class_of(hwnd) != "Windows.UI.Core.CoreWindow":
                style = user.GetWindowLongPtrW(hwnd, -16)
                framed = style & 0x00C00000 == 0x00C00000 or style & 0x00040000
                for monitor in over:
                    # A browser takes off a line when someone types elsewhere meanwhile.
                    left, top, right, bottom = todo[monitor]
                    whole = not framed and (box[0] <= left + 2 and box[1] <= top + 2
                                            and box[2] >= right - 2 and box[3] >= bottom - 2)
                    if whole:
                        filled.add(monitor)
                    if whole or not front:
                        del todo[monitor]
            return not todo
        # Windows leaves its own apps out of the list when they are in full screen, so the one
        # in front is asked by itself. Otherwise only the list tells what lies on top.
        if not see(user.GetForegroundWindow(), front=True):
            each_window(see)
        return frozenset(filled)


stage = Stage()


class Pace:
    """Keeps the loop in step with the screen."""
    kept = False                                    # someone has waited for this frame already
    quick = 0                                       # waits in a row that were over at once

    def wait(self, long):
        """Sleep this long, or until something happens; or for the next frame if 0."""
        if long > 0:
            user.MsgWaitForMultipleObjectsEx(0, None, max(1, math.ceil(long * 1000)), 0x04FF, 4)
        elif not self.kept:
            t = time.perf_counter()
            dwm.DwmFlush()
            self.quick = self.quick + 1 if time.perf_counter() - t < 0.002 else 0
            if self.quick > 3:
                # The display is off, and there are no frames. Make sure the loop breathes.
                user.MsgWaitForMultipleObjectsEx(0, None, 8, 0x04FF, 4)
        self.kept = False


pace = Pace()


class Beat:
    """While a menu is open or something is being dragged, Windows runs a loop of its own. It
    passes on messages, but knows nothing of frames, so it gets a message for each one. A
    timer's would come last, after all that a moving mouse has to say."""
    waiting = False                                 # one is on its way

    def __init__(self, hwnd):
        self.hwnd, self.on = hwnd, True

    def run(self):
        while self.on:
            t = time.perf_counter()
            dwm.DwmFlush()
            if time.perf_counter() - t < 0.002:
                time.sleep(0.008)                   # the display is off
            if not Beat.waiting:
                Beat.waiting = True
                user.PostMessageW(self.hwnd, BEAT, 0, 0)

    def __enter__(self):
        Beat.waiting = False
        threading.Thread(target=self.run, daemon=True).start()

    def __exit__(self, *_):
        self.on = False


def survey(desk, now, wait=0):
    """Look at a screen. That happens at every frame while things move there (see render), and
    drifts to 20 times a second when none do, or to 10 when all alarms were false."""
    seen = desk.look(now, wait)
    if seen is None:
        desk.gap = max(0.02, min(0.5, desk.retry - now))
        for w in family:
            if w.glass.desk is desk:
                w.due = 0.0                         # it has to see how to do without
    elif desk.first:
        desk.gap = 0.004                            # a new watch has yet to show its first
    else:
        calm = max([g.false for g in desk.glasses] + [0]) > 8
        slow = 0.2 if power.saving else 0.1 if calm else 0.05
        desk.gap = min(slow, max(0.008, desk.gap * 1.3))
    desk.due = now + desk.gap


in_turn = False


def turn():
    """One beat of the program: take in what changed on the screens, then every widget that
    has something to do takes a step. Returns how long they can all wait."""
    global in_turn
    if in_turn:
        return 0.0                                  # Windows let a message in half way
    in_turn = True
    try:
        now = time.perf_counter()
        # Waking up costs more than what there is to do then. So at rest, what is due soon is
        # done now, and all of them share a few wakings a second.
        moving = any(not w.due and not w.calm for w in family)
        soon = now if moving else now + EARLY
        power.look(now)
        stage.look(now, soon)
        while wanted and not going(wanted[0]):
            try:
                bring(wanted.pop(0))
            except Exception:
                note("start")
        for chip in list(Chip.cards.values()):
            try:
                for desk in list(chip.desktops.values()):
                    if moving or desk.due <= soon:
                        survey(desk, now)
                if not moving:
                    chip.rest(now)
            except GpuError:
                chip.fail()                         # each one finds itself another
                for w in family:
                    w.dirty, w.due = True, 0.0
        at = cursor()
        for w in list(family):
            try:
                due = w.due <= (soon if w.polls else now) or w.notices(at)
                if due or w.stirred() and not w.redraw():
                    w.due = w.step()
                    if w.due:
                        w.due += time.perf_counter()
            except Exception:
                mend(w)
        times = [stage.due] + [w.due for w in family]
        asked = {w.glass.chip for w in family if w.glass.unsure}
        for chip in asked:
            chip.flush()                            # or it would not even begin
            times.append(now + 0.006)               # it will know by then
        for chip in Chip.cards.values():
            times += [desk.due for desk in chip.desktops.values()] + chip.trims[:1]
        return max(0.0, min(times) - time.perf_counter())
    finally:
        in_turn = False


def live():
    """Run until the last widget has gone."""
    msg = ctypes.create_string_buffer(64)
    while family or wanted:
        while user.PeekMessageW(msg, None, 0, 0, 1):
            user.TranslateMessage(msg)
            user.DispatchMessageW(msg)
        for w in [w for w in leaving if w not in family]:
            leaving.remove(w)
            w.close()
            del w
            gc.collect()
        pace.wait(turn())


leaving = []                    # all that ever came, until they are freed
mended = {}                     # when each kind last had to be started afresh
noted = []                      # what was written down


def going(name):
    """Whether one is just leaving. It has to be gone before it can be shown afresh."""
    return any(type(w).__name__ == WIDGETS[name][1] and (w.closing or w not in family)
               for w in leaving)


def bring(name):
    """Show a widget, unless it is showing already."""
    module, kind, _ = WIDGETS[name]
    if not any(type(w).__name__ == kind for w in family):
        leaving.append(getattr(importlib.import_module("." + module, __package__), kind)())
        gc.collect()
        gc.freeze()                                 # what is here now is here to stay


def note(who):
    """Write down what just went wrong, for whoever comes to look. A few times will do."""
    noted.append(who)
    if len(noted) > 20:
        return
    try:
        os.makedirs(SETTINGS, exist_ok=True)
        with open(os.path.join(SETTINGS, "errors.txt"), "a", encoding="utf-8") as f:
            f.write("%s %s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), who, traceback.format_exc()))
    except OSError:
        pass


def mend(w):
    """A widget stumbled over something that nobody thought of. Write down what, and start it
    afresh, once a minute at most, so that the others go on and most likely this one too."""
    name, now = type(w).__name__, time.perf_counter()
    note(name)
    user.DestroyWindow(w.hwnd)
    if w in family:
        family.remove(w)
    if now - mended.get(name, -99.0) > 60:
        mended[name] = now
        wanted.extend(k for k, (_, kind, _) in WIDGETS.items() if kind == name)


# --- Starting -----------------------------------------------------------------------

def kin():
    """Only widgets with the same settings are family; a second set is not."""
    return zlib.crc32(SETTINGS.lower().encode()) or 1


def please():
    """The message that asks a widget to show another one beside it."""
    global asking
    asking = asking or user.RegisterWindowMessageW("GlassWidgetPlease")
    return asking


asking = 0


def showing(name):
    """The window of a widget that is running, in whatever program."""
    kind = WIDGETS[name][2]
    hwnd = user.FindWindowExW(None, None, kind, None)
    while hwnd and user.GetPropW(hwnd, "GlassKin") != kin():
        hwnd = user.FindWindowExW(None, hwnd, kind, None)
    return hwnd


def start(name):
    """Show a widget: in the program that shows the others already, or else in this one. If
    it is there already, there is nothing to do."""
    mark, end, asked = "GlassWidgets-%08x" % kin(), time.time() + 20, 0.0
    while True:
        mutex = kernel.CreateMutexW(None, 0, mark)
        if ctypes.get_last_error() != 183:
            break
        kernel.CloseHandle(mutex)
        if showing(name) or time.time() > end:
            return 0
        if time.time() - asked > 2:
            for other in WIDGETS:
                if showing(other):
                    user.PostMessageW(showing(other), please(), list(WIDGETS).index(name), 0)
                    asked = time.time()
                    break
        time.sleep(0.05)
    user.SetProcessDpiAwarenessContext(P(-4))
    try:
        theme = ctypes.WinDLL("uxtheme")            # a dark menu under the dark theme
        ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_int)((135, theme))(1)
        ctypes.WINFUNCTYPE(None)((136, theme))()
    except (OSError, AttributeError):
        pass
    ole.OleInitialize(None)
    token = ctypes.c_size_t()
    gp.GdiplusStartup(byref(token), byref(STARTUP(1, None, 0, 0)), None)
    try:
        wanted.append(name)
        live()
    finally:
        for w in leaving:
            w.close()
        gp.GdiplusShutdown(token.value)
        ole.OleUninitialize()
        kernel.CloseHandle(mutex)
    return 0
