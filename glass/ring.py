"""The status ring: battery, volume, brightness, Wi-Fi and microphone at a glance.

A C-shaped arc reports battery. Four dots closing its gap report volume, borrowed by
brightness and the mic while those are in use. The centre glyph rests on Wi-Fi
and morphs -- strokes swinging round or drawing in and growing out, never crossing
or cross-fading -- to whichever control you just touched, then settles back.

A small dot above the Wi-Fi sign shows while any app is using the microphone. A click on
it mutes every microphone, and it turns red; another click lets them be heard again.

Scroll to change the volume, drag with the left mouse button, click for Quick
Settings, Ctrl + wheel (or pinch) to resize, right-click for the menu.
"""

import ctypes
import math
import time
from ctypes import byref

from .motion import DEG, Spring, clamp, lerp, mix, smooth
from .widget import (AIR, AMBER, BOX, EARLY, GREEN, INK, NEWS, RED, SCALE_MIN, SWEEP_S, Widget,
                     power)
from .windows import (F, I, P, U, argb, bind, com, cursor, fetch, gp, guid, kernel, listener, ole,
                      reg_dword, release, user)

CX, CY = 130.0, 118.0
RING_R, RING_W = 86.0, 11.0
ARC_START, ARC_SWEEP = 140.6, 258.8
DOT_R = RING_W / 2
# The dots carry the ring on across its gap: same circle, same thickness, evenly
# spaced from one end of the arc round to the other.
DOTS = [(CX + RING_R * math.cos(a), CY + RING_R * math.sin(a))
        for a in ((ARC_START - (360 - ARC_SWEEP) * i / 5) * DEG for i in (1, 2, 3, 4))]
CONTENT = 0.93          # leaves the glass rim room to bend light undisturbed
MIC_DOT = (CX, 74.0, 5.0)   # x, y, radius: just above the tallest glyph
SCROLL_STEP = 2         # percent of volume per wheel notch, as Windows' keys do
REST_S = 1.7
GONE, GROW = 0.32, 0.45  # when old strokes have drawn in, and new ones start
TRACK = 52

MODES = (("Glass (live)", "glass"), ("Blurred wallpaper", "blur"),
         ("Solid", "solid"), ("None", "none"))
SIZES = (("Small", 0.50), ("Medium", 0.62), ("Large", 0.80))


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
        turned = pts[k:] + pts[:k]
        off = sum((q[4] - mx - onto[6 + 6 * i] + ox) ** 2 + (q[5] - my - onto[7 + 6 * i] + oy) ** 2
                  for i, q in enumerate(turned))
        if best is None or off < best[0]:
            best = off, turned
    turned = best[1]
    return turned[-1][4:] + [v for q in turned for v in q]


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


# --- Readings ---------------------------------------------------------------

class RAWDEVICE(ctypes.Structure):
    _fields_ = [("handle", P), ("kind", U)]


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


def open_quick_settings():
    """Tap Win+A."""
    for key, up in ((0x5B, 0), (0x41, 0), (0x41, 2), (0x5B, 2)):
        user.keybd_event(key, 0, up, 0)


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


def id_of(device):
    """What Windows calls a speaker or microphone."""
    name = P()
    if com(device, 5, "up")(byref(name)):
        return None
    ident = ctypes.wstring_at(name.value)
    ole.CoTaskMemFree(name)
    return ident


class Endpoint:
    """Level and mute of the default speaker (0) or microphone (1)."""

    IID = guid("{5CDF2C82-841E-4546-9722-0CF74078229A}")

    def __init__(self, flow, ear):
        self.enum, self.flow, self.ear = None, flow, ear
        self.vol = self.id = None
        self.level, self.mute = F(), I()

    def close(self):
        if self.vol:
            com(self.vol, 4, "up")(self.ear)
        release(self.vol)
        self.vol = self.id = None

    def refresh(self):
        """Follow Windows when the default device changes, say to headphones."""
        dev = self.enum and fetch(self.enum, 4, "ii", self.flow, 1)
        if not dev:
            self.close()
            return
        try:
            ident = id_of(dev)
            if not ident or ident == self.id and self.vol:
                return
            self.close()
            self.vol = fetch(dev, 3, "pup", byref(self.IID), 23, None)
            if self.vol:
                self.id = ident
                self._level, self._mute = com(self.vol, 9, "up"), com(self.vol, 15, "up")
                com(self.vol, 3, "up")(self.ear)        # tell us when it is changed
        finally:
            release(dev)

    def read(self):
        """Returns (percent, muted), or None when there is no such device."""
        if not self.vol:
            return None
        if self._level(byref(self.level)) or self._mute(byref(self.mute)):
            self.close()
            return None
        return round(self.level.value * 100), bool(self.mute.value)

    def write(self, percent, muted):
        if self.vol:
            com(self.vol, 7, "ufp")(clamp(percent / 100), None)
            com(self.vol, 14, "uip")(int(muted), None)


class Audio:
    """Windows says when a level changes or another device takes over, and only then is it
    asked how things are. `tell` hears of it on a thread that belongs to Windows."""
    SESSIONS = guid("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")

    def __init__(self, tell):
        heard = lambda what: lambda *_: tell(what) and 0 or 0
        self.ear = listener("{657804FA-D6AD-4496-8A60-352752AF4F89}", ("p", heard("audio")))
        self.scout = listener("{7991EEC9-7E89-4D85-8390-6C703CEC60C0}",
                              ("pu", heard("device")), ("p", heard("device")), ("p", heard("device")),
                              ("iip", heard("device")), ("pp", lambda *_: 0))
        ole.CoInitializeEx(None, 2)
        self.enum = None
        self.out, self.mic = Endpoint(0, self.ear[0]), Endpoint(1, self.ear[0])
        self.refresh()

    def refresh(self):
        if not self.enum:
            # Sound may not be up yet when the widget starts with Windows.
            p = P()
            ole.CoCreateInstance(byref(guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")), None,
                                 23, byref(guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")),
                                 byref(p))
            self.enum = self.out.enum = self.mic.enum = p.value
            if self.enum:
                com(self.enum, 6, "up")(self.scout[0])
        self.out.refresh()
        self.mic.refresh()

    def _each_mic(self, use):
        """What `use` makes of every microphone that is there."""
        mics, n, out = self.enum and fetch(self.enum, 3, "iu", 1, 1), U(), []
        if mics:
            com(mics, 3, "up")(byref(n))
            for i in range(n.value):
                mic = fetch(mics, 4, "i", i)
                if mic:
                    out.append(use(mic))
                    release(mic)
            release(mics)
        return out

    def mics(self):
        """Every microphone as (what it is called, whether an app is recording from it,
        whether it is muted). This only asks Windows; no sound is ever opened or read."""
        return self._each_mic(lambda mic: (id_of(mic), self._in_use(mic), self._muted(mic)))

    def hush(self, off, which):
        """Mute these microphones, or let them be heard again."""
        self._each_mic(lambda mic: id_of(mic) in which and self._muted(mic, off))

    @staticmethod
    def _muted(mic, to=None):
        """Whether a microphone is muted, after making it so or not, if that is asked."""
        vol, now = fetch(mic, 3, "pup", byref(Endpoint.IID), 23, None), I()
        if vol:
            if to is not None:
                com(vol, 14, "uip")(int(to), None)
            com(vol, 15, "up")(byref(now))
            release(vol)
        return bool(now.value)

    def _in_use(self, mic):
        manager = sessions = None
        n, state = I(), I()
        try:
            manager = fetch(mic, 3, "pup", byref(self.SESSIONS), 23, None)
            sessions = manager and fetch(manager, 5, "")
            if not sessions:
                return False
            com(sessions, 3, "up")(byref(n))
            for k in range(n.value):
                one = fetch(sessions, 4, "i", k)
                if one:
                    com(one, 3, "up")(byref(state))
                    release(one)
                    if state.value == 1:
                        return True
            return False
        finally:
            release(sessions)
            release(manager)

    def close(self):
        self.out.close()
        self.mic.close()
        if self.enum:
            com(self.enum, 7, "up")(self.scout[0])
        release(self.enum)
        self.enum = self.out.enum = self.mic.enum = None
        ole.CoUninitialize()


class MicLog:
    """Windows notes in the registry which apps start and stop using the microphone. A look
    at whether that note changed costs next to nothing; only then are the apps gone through."""
    KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"

    def __init__(self):
        import winreg
        self.key = self.event = None
        try:
            self.reg = bind("advapi32", "RegNotifyChangeKeyValue:ipiupi")
            self.key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY, 0, 0x10)
            self.event = kernel.CreateEventW(None, 0, 0, None)
            self.arm()
        except OSError:
            self.close()

    def arm(self):
        # Everything below it: new names, and new values.
        if self.reg.RegNotifyChangeKeyValue(int(self.key), 1, 0x1 | 0x4, self.event, 1):
            self.close()

    def changed(self):
        """Whether anything was noted since last time; None when there is no such log."""
        if not self.event:
            return None
        if kernel.WaitForSingleObject(self.event, 0):
            return False
        self.arm()
        return True

    def close(self):
        if self.key:
            self.key.Close()
        if self.event:
            kernel.CloseHandle(self.event)
        self.key = self.event = None


# --- The widget ---------------------------------------------------------------

class Ring(Widget):
    KIND, TITLE, FILE = "FluentStatusRing", "Status ring", "config.json"
    SCALE_MAX, polls = 1.70, True

    def begin(self, cfg):
        if cfg.get("blur") in [mode for _, mode in MODES]:
            self.mode = cfg["blur"]
        # Readings
        self.due_at = {"audio": 0.0, "panel": 0.0, "air": 0.0, "wifi": 0.0, "device": 0.0,
                       "listen": 0.0, "log": 0.0}
        self.audio, self.wifi, self.panel, self.log = (Audio(self.heard), Wifi(), Brightness(),
                                                       MicLog())
        self.vol, self.muted = self.audio.out.read() or (50, False)
        self.mic_off = (self.audio.mic.read() or (0, False))[1]
        self.bri = self.panel.read(0.0, True)
        power.look(time.perf_counter())
        self.batt, self.saver, self.charging = power.percent, power.saving, power.charging
        self.net, self.bars = self.wifi.read()
        self.airplane = read_airplane()
        self.scroll = 0                             # part of a notch still owed
        self.scrolled = -9.0                        # when the wheel last turned
        self.flip = self.by_pad = False

        # Motion
        self.zoom = Spring(self.scale_f, 0.34, 0.78, 0.0004)
        self.built = self.scale_f                   # the size its pictures are made for
        self.level = Spring(self.batt / 100, 0.70, 0.90)
        self.morphing = Spring(1.0, 0.38, 0.68)
        self.dot_pop = [Spring(1.0, 0.34, 0.42, 0.004) for _ in DOTS]
        self.mic_dot = Spring(0.0, 0.40, 0.52, 0.004)   # is an app listening
        self.mic_red = Spring(0.0, 0.26, 1.0, 0.004)    # and does it hear nothing
        self.near_dot = Spring(0.0, 0.24, 0.70, 0.004)  # the pointer is on the dot
        self.hushed = set()                         # microphones that were muted from here
        self.direct = True
        self.springs.append(self.zoom)
        self.moving = [self.level, self.morphing, self.mic_dot, self.mic_red,
                       self.near_dot] + self.dot_pop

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
        self.listen()

    # -- settings and size ---------------------------------------------------

    def first_size(self):
        return 0.62

    def settings(self):
        """Its place is saved as the top left of its window, as it always was."""
        half, (x, y) = (int(BOX * self.scale_f) + 12) / 2, self.own or self.rest or self.home
        return {"x": round(x / self.unit - half), "y": round(y / self.unit - half),
                "scale": self.scale_f, "blur": self.mode}

    def place(self, cfg):
        half = (int(BOX * self.scale_f) + 12) / 2
        try:
            self.home = (cfg["x"] + half) * self.unit, (cfg["y"] + half) * self.unit
        except (KeyError, TypeError):
            self.home = self.first_place()

    def layout(self):
        self.anchor, self.big = self.home, self.radius(self.built)
        margin = self.room(self.big)
        self.picture((self.big + margin,) * 2, None, (self.big, self.big), self.big)

    def lens(self):
        return self.big

    def outline(self):
        return self.big, self.big, self.big

    def grown(self):
        return self.zoom.x / self.built

    def body(self):
        r = self.big * self.grown()
        return self.px.x, self.py.x, r, r

    def resize_if_needed(self):
        """While the size changes, scale smoothly and settle on the exact size at
        the end. A pinch comes in dozens of small steps, so those leave some room
        to grow into rather than start afresh at every one."""
        z = self.zoom
        need = max(z.x, z.to)
        if z.arrived():
            if self.built != z.to:
                self.built = z.to
                self.layout()
                self.make_room()
        elif need > self.built * 1.0001:
            self.built = need if need > self.built * 1.2 else min(self.SCALE_MAX, need * 1.3)
            self.layout()

    def haze(self):
        return math.log2(max(1.0, self.built / self.zoom.x))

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

    def turn_into(self, key):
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
        self.turn_into(key)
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

    # -- the microphones -----------------------------------------------------

    def listen(self):
        """Is an app recording, and does it hear anything? The dot shows it as it is."""
        mics = self.audio.mics()
        if self.hushed:
            loud = {name for name, _, muted in mics if not muted}
            if loud & self.hushed:
                self.hushed = set()                 # let be heard again, though not from here
            elif loud:
                self.hushed |= loud                 # plugged in since: that is meant as well
                self.audio.hush(True, loud)
                mics = self.audio.mics()
        used = [muted for _, on, muted in mics if on]
        on, red = float(bool(used or self.hushed)), float(all(used) and bool(used or self.hushed))
        if on != self.mic_dot.to:
            self.pop.v += 0.8
        self.mic_dot.to, self.mic_red.to = on, red
        return mics

    def mute(self):
        """Mute every microphone there is, as a meeting may use any of them; or let those be
        heard again. It never does the second by itself."""
        mics = self.listen()
        if self.unheard():
            self.audio.hush(False, self.hushed | {self.audio.mic.id} | {m[0] for m in mics if m[1]})
            self.hushed = set()
        else:
            self.hushed = {name for name, _, muted in mics if not muted}
            self.audio.hush(True, self.hushed)
        self.listen()
        self.mic_off = (self.audio.mic.read() or (0, False))[1]
        self.tell_mic()

    def unheard(self):
        """Whether the microphones in use are muted; with none in use, the usual one."""
        return bool(self.mic_red.to if self.mic_dot.to else self.mic_off)

    def tell_mic(self):
        """The glyph says what the dot stands for."""
        self.flash(*("micOff" if self.unheard() else "micOn",) * 2)

    def on_dot(self):
        """Whether the pointer is on the dot, or near enough to a small one."""
        k = 2 * self.r0 / (BOX + 4) * CONTENT
        x, y = self.home[0] + k * (MIC_DOT[0] - CX), self.home[1] + k * (MIC_DOT[1] - CY)
        return bool(self.mic_dot.to) and math.dist(cursor(), (x, y)) < max(16 * k, 8 * self.dpr)

    def touch_dot(self, on):
        """The pointer came to the dot, or left it. The dot grows, and the glyph turns into
        a microphone for as long."""
        if on != bool(self.near_dot.to):
            self.near_dot.to = float(on)
            if on:
                self.tell_mic()
            else:
                self.rest_at = time.perf_counter() + 0.6

    # -- readings ------------------------------------------------------------

    def heard(self, what):
        """Windows has news. This runs on a thread of its own."""
        self.due_at[what] = 0.0
        if self.hwnd:
            user.PostMessageW(self.hwnd, NEWS, 0, 0)

    hwnd = None

    def is_due(self, what, now, gap):
        if now < self.due_at[what] - EARLY - 0.002:     # near enough: one waking, not two
            return False
        self.due_at[what] = now + gap
        return True

    def poll(self, now, idle):
        changed = None
        if self.is_due("device", now, 10.0):
            self.audio.refresh()
            if self.hushed:
                self.listen()                       # there may be one more now
        if self.is_due("audio", now, 2.0):
            mic = self.audio.mic.read()
            if mic and mic[1] != self.mic_off:
                self.mic_off = mic[1]
                changed = ("micOff",) * 2 if self.mic_off else ("micOn",) * 2
                self.listen()
            out = self.audio.out.read()
            if out and out != (self.vol, self.muted):
                self.vol, self.muted = out
                changed = changed or ("mute" if self.silent() else "vol", "vol")
        if self.is_due("panel", now, 0.25):
            b = self.panel.read(now, idle)
            if b >= 0 and b != self.bri:
                first, self.bri = self.bri < 0, b
                if not first:
                    changed = changed or ("bri", "bri")
        state = power.percent, power.saving, power.charging
        if state != (self.batt, self.saver, self.charging):
            if power.charging and not self.charging:
                self.shine_t0 = now
                self.pop.v += 1.2
            self.batt, self.saver, self.charging = state
            self.level.to = self.batt / 100
            self.dirty = True
        if self.is_due("air", now, 1.0):
            air = read_airplane()
            if air != self.airplane:
                self.airplane = air
                # Airplane mode outranks the rest: it explains why the radios went.
                changed = (self.rest_key(), "vol")
        # Who is recording: gone through when Windows notes that something changed, once
        # more a little later, and every few seconds in case it noted nothing.
        noted = self.is_due("log", now, 0.25) and self.log.changed()
        if noted:
            self.due_at["listen"] = min(self.due_at["listen"], now)
        # These two can take part of a frame to answer; never mid-animation.
        if idle and self.is_due("listen", now, 0.7 if noted or not self.log.event else 5.0):
            self.listen()
        if idle and self.is_due("wifi", now, 1.0 if self.net in ("connecting", "available")
                                else 4.0):
            net, bars = self.wifi.read()
            if (net, bars) != (self.net, self.bars):
                self.net, self.bars = net, bars
                if self.key == "wifi" and not changed:
                    self.turn_into("wifi")
        if changed:
            self.flash(*changed)

    # -- frame ---------------------------------------------------------------

    def inks(self):
        return self.moving

    def tend(self, now):
        if self.rest_at and now >= self.rest_at:
            self.rest_at = 0.0
            if not self.near_dot.to:
                self.turn_into(self.rest_key())
                self.set_dots("vol")
                self.light.v -= 4.0
            elif not self.key.startswith("mic"):    # the pointer is still on the dot
                self.tell_mic()

    def settle(self, now, active):
        if self.src is not self.dst:
            self.bend_glyph()
            self.dirty = True
            if self.morphing.arrived():
                self.src = self.dst
        self.dirty |= any(now - t < 0.24 for t in self.dot_t0) or now - self.shine_t0 < 1.3
        self.poll(now, not (active or self.dirty or self.pressed))
        self.resize_if_needed()
        pulse = self.wifi_pulse(now)
        # On its own a pulse is slow enough for half the frames.
        self.breathing = bool(pulse) and not (
            active or self.dirty or self.gliding or now - self.swept < SWEEP_S
            or now - self.rippled < 1.2)
        if pulse:
            for stroke, a in zip(self.ca, pulse):
                stroke[3] = a
            self.body_alpha = pulse[3]
            self.dirty = True
        elif self.body_alpha != 1.0:
            self.body_alpha = 1.0
            self.dirty = True
        return False

    breathing = False

    def step(self):
        return super().step() or (1 / 30 if self.breathing else 0.0)

    def times(self, now):
        return (self.due_at["panel"], self.due_at["log"], self.due_at["audio"], self.rest_at)

    def draw_content(self, g, now, t):
        pen, path, k = self.pen, self.path, 2 * self.big / (BOX + 4) * CONTENT
        gp.SetMatrixElements(self.world, k, 0, 0, k, self.inner[0] / 2 - k * CX,
                             self.inner[1] / 2 - k * CY)
        gp.SetWorldTransform(g, self.world)
        ink = mix(*INK, t)

        # Battery arc: an empty groove, then what is left in the tank.
        level = clamp(self.level.x)
        if self.charging:
            full, groove = mix(*GREEN, t), mix(*GREEN, t) + (72,)
        else:
            low = self.batt < 10
            full = mix(*(RED if low else AMBER if self.saver else INK), t)
            groove = ink + (TRACK,)
        self.arc(g, 0.0, 1.0, groove, RING_W)
        if level > 0.001:
            self.arc(g, 0.0, level, full, RING_W)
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
        self.fill(g, ink, clamp(self.body_alpha))
        for shape, root, extent, a, width in self.ca:
            if extent <= 0.01 or a <= 0.004:
                continue
            gp.ResetPath(path)
            gp.AddPathBeziers(path, (F * 8)(*grown(shape, root, extent)), 4)
            # The last quarter also thins, so a stroke ends as a vanishing dot.
            self.stroke(g, ink, width * min(1.0, 4 * extent), clamp(a))

        x, y, r = MIC_DOT
        r *= clamp(self.mic_dot.x, 0.0, 1.4)
        if r > 0.1:
            near = self.near_dot.x
            if near > 0.004:
                self.dot(g, x, y, r * (1.0 + 1.3 * near), mix(*INK, t), 0.16 * clamp(near))
            self.dot(g, x, y, r * (1.0 + 0.35 * near),
                     mix(mix(*INK, t), mix(*RED, t), clamp(self.mic_red.x)))

        off = mix(*INK, t) + (TRACK,)
        for i, (x, y) in enumerate(DOTS):
            pair, lit = self.dot_now(i, now)
            r = DOT_R * clamp(self.dot_pop[i].x, 0.4, 1.5)
            for col, a in ((off, 1.0 - lit), (pair and mix(*pair, t), lit)):
                if a > 0.004:
                    self.dot(g, x, y, r, col, a)

    def dot(self, g, x, y, r, colour, alpha=1.0):
        gp.SetSolidFillColor(self.brush, argb(colour, alpha))
        gp.FillEllipse(g, self.brush, x - r, y - r, 2 * r, 2 * r)

    def arc(self, g, start, end, colour, width):
        gp.ResetPath(self.path)
        gp.AddPathArc(self.path, CX - RING_R, CY - RING_R, 2 * RING_R, 2 * RING_R,
                      ARC_START + ARC_SWEEP * start, max(0.05, ARC_SWEEP * (end - start)))
        self.stroke(g, colour, width)

    # -- input ---------------------------------------------------------------

    def hovered(self):
        super().hovered()
        self.touch_dot(self.on_dot() and not (self.pressed and self.moved))

    def left(self):
        super().left()
        self.touch_dot(False)

    def clicked(self):
        if self.on_dot():
            self.mute()
            self.touch_dot(True)
        else:
            open_quick_settings()

    def wheel(self, delta, resize):
        if resize:
            self.zoom_by(max(0.5, 1.0 + 0.10 * delta / 120))
        else:
            self.scroll_volume(delta)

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
        new = clamp(self.scale_f * factor, SCALE_MIN, self.SCALE_MAX)
        if abs(new - self.scale_f) < 1e-4:
            return
        before = self.slim()
        self.scale_f = self.zoom.to = new
        self.measure()
        self.announce()
        if self.slim() != before:
            self.turn_into(self.key)
        at = self.on_screen(*self.home)
        if at != self.home and not self.gliding:
            self.glide(at)
        self.save_at = time.perf_counter() + 0.6    # once the pinch settles

    def set_mode(self, mode):
        self.mode = mode
        self.apply_mode()
        self.pop.v += 1.2
        self.save_cfg()

    def menu(self):
        there = self.listen()
        lines = [(1, 8 * self.unheard() if there else 1, "Mute the microphone"), None]
        lines += [(10 + i, 8 if abs(self.scale_f - val) < 0.01 else 0, label)
                  for i, (label, val) in enumerate(SIZES)] + [None]
        lines += [(20 + i, 8 if self.mode == mode else 0, label)
                  for i, (label, mode) in enumerate(MODES)] + [None, (30, 0, "Quit")]
        pick = self.ask(lines)
        if pick == 1:
            self.mute()
        elif 10 <= pick < 20:
            self.zoom_by(SIZES[pick - 10][1] / self.scale_f)
        elif 20 <= pick < 30:
            self.set_mode(MODES[pick - 20][1])
        elif pick == 30:
            self.quit()

    def on_message(self, hwnd, msg, wp, lp):
        out = super().on_message(hwnd, msg, wp, lp)
        if msg == 0x02E0:                                           # new DPI
            self.turn_into(self.key)
        return out

    def close(self):
        super().close()
        self.log.close()
        self.wifi.close()
        self.audio.close()
