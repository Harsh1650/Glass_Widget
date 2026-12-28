"""All that can be started: the installed apps, pages of Windows' settings, and what to do with
the PC. And a search through it by name, for the dock's Find."""

import codecs
import ctypes
import os
import re
import time
from ctypes import byref, wintypes as wt

from .files import Items
from .folders import known_folder, launch, shell
from .windows import BITMAPINFO, GUID, P, U, bind, com, gdi, guid, ole, release, user

bind(gdi, "GetDIBits:ippuuppu")
APPS = "shell:AppsFolder\\"
SETTINGS_APP = APPS + ("windows.immersivecontrolpanel_cw5n1h2txyewy"
                       "!microsoft.windows.immersivecontrolpanel")
MANY = 400                      # how much of what was found is shown at most
PAPERS = r"https?:|.*\.(url|html?|txt|rtf|pdf|chm)$"    # what comes along with an app to be read

# Pages of Windows' settings: what they are called, their address, and other words for them.
PAGES = """
    Bluetooth & devices|bluetooth|headset pair
    Display|display|screen resolution scale monitor
    Night light|nightlight|blue
    Sound|sound|volume speaker audio headphones
    Volume mixer|apps-volume|sound
    Notifications|notifications|focus alerts
    Do not disturb|quiethours|focus quiet
    Power & sleep|powersleep|energy screen off
    Battery|batterysaver|energy saver charge
    Storage|storagesense|disk space drive cleanup full
    Wi-Fi|network-wifi|wifi wlan wireless internet
    Network & internet|network-status|ethernet ip connection
    Ethernet|network-ethernet|lan cable
    VPN|network-vpn|network
    Mobile hotspot|network-mobilehotspot|tether share internet
    Airplane mode|network-airplanemode|flight
    Proxy|network-proxy|network
    Printers & scanners|printers|print
    Mouse|mousetouchpad|pointer cursor scroll
    Touchpad|devices-touchpad|gestures scroll
    Typing|typing|keyboard spelling
    Date & time|dateandtime|clock zone
    Language & region|regionlanguage|keyboard layout hindi english
    Background|personalization-background|wallpaper desktop picture
    Colors|colors|colours dark light mode accent
    Themes|themes|personalization personalisation
    Lock screen|lockscreen|picture
    Taskbar|taskbar|hide icons
    Installed apps|appsfeatures|uninstall remove programs
    Default apps|defaultapps|open with browser pdf
    Startup apps|startupapps|autostart
    Windows Update|windowsupdate|updates
    Microphone access|privacy-microphone|privacy mic
    Camera access|privacy-webcam|privacy webcam
    About this PC|about|system info memory processor name version
    Your account|yourinfo|user profile picture
    Sign-in options|signinoptions|password pin fingerprint face
    Multitasking|multitasking|snap windows alt tab
    Clipboard|clipboard|copy paste history
    Remote Desktop|remotedesktop|rdp
    Text size and display|easeofaccess-display|accessibility bigger
    Troubleshoot|troubleshoot|problem fix
    Recovery|recovery|reset"""

# And what else some apps are called.
NICKNAMES = {
    "command prompt": "terminal console", "excel": "xls spreadsheet",
    "file explorer": "folders this pc my computer", "google chrome": "browser internet web",
    "microsoft edge": "browser internet web", "notepad": "txt editor", "outlook": "mail email calendar",
    "powerpoint": "ppt slides presentation", "settings": "control options",
    "snipping tool": "screenshot screen capture", "task manager": "processes performance end task",
    "windows powershell": "terminal console", "word": "doc document letter"}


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
    return None if shell.SHCreateItemFromParsingName(path, None, byref(kind), byref(out)) else out.value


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
    dc, out = gdi.CreateCompatibleDC(None), ctypes.create_string_buffer(n * n * 4)
    info = BITMAPINFO(40, n, -n, 1, 32)
    good = gdi.GetDIBits(dc, bmp, 0, n, out, byref(info), 0)
    gdi.DeleteDC(dc)
    gdi.DeleteObject(bmp)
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


# --- What can be started ------------------------------------------------------------

class Thing(str):
    """Something to start, by the address that Windows starts it with."""
    name = more = exe = ""                          # what it is called; other words; its program
    kind, used = "app", 0.0                         # or "page", or "pc"; how much it is used


def thing(address, name, kind="app", more="", used=0.0, exe=""):
    out = Thing(address)
    out.name, out.kind, out.more, out.used, out.exe = name, kind, more.lower(), used, exe
    return out


def habits():
    """How much each app is used, as Windows counts it for the Start menu: every start and
    every ten minutes in front, and less the longer that is ago."""
    import winreg
    out, now = {}, time.time()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion"
                            r"\Explorer\UserAssist\{CEBFF5CD-ACE2-4F4F-9178-9926F41749EA}\Count") as key:
            for i in range(winreg.QueryInfoKey(key)[1]):
                name, value, _ = winreg.EnumValue(key, i)
                if isinstance(value, bytes) and len(value) >= 68:
                    starts, front, last = (int.from_bytes(value[a:b], "little")
                                           for a, b in ((4, 8), (12, 16), (60, 68)))
                    days = max(0.0, (now - (last / 1e7 - 11644473600)) / 86400) if last else 365.0
                    out[codecs.decode(name, "rot13").lower()] = (starts + front / 6e5) * 0.5 ** (days / 14)
    except OSError:
        pass
    return out


def installed():
    """Every installed app, as the Start menu lists them: (its name, its id)."""
    place, listing, one, n, out = item_of(APPS[:-1]), P(), P(), U(), []
    if not place:
        return out
    if not com(place, 3, "upppp")(None, byref(guid("{94F60519-2850-4924-AA5A-D15E84868039}")),
                                  byref(guid("{70629033-E363-4A28-A567-0DB78006E6D7}")),
                                  byref(listing)):
        while not com(listing.value, 3, "uupp")(1, byref(one), byref(n)) and n.value:
            out.append((words(one.value, 5, "uup", 0), words(one.value, 5, "uup", 0x80018001)))
            release(one.value)
        release(listing.value)
    release(place)
    return out


def program(app):
    """The program of an app whose id is the path to it. That can begin with the number of one
    of Windows' own folders."""
    head, _, rest = app.partition("\\")
    if head.startswith("{"):
        head = known_folder(head)
    return (head + "\\" + rest).lower() if head and rest.lower().endswith(".exe") else ""


kept = []                       # what there is to start, from one search to the next


def read(after=0.0):
    """Find out what there is, and whether that is news. It takes half a second; until then
    what was known serves."""
    time.sleep(after)
    ole.CoInitializeEx(None, 6)
    try:
        used, seen, out = habits(), set(), []
        for name, app in installed():
            low = name.lower()
            if name and app and (low, app) not in seen and not low.startswith(("uninstall", "remove ")):
                seen.add((low, app))
                least = -1.0 if re.match(PAPERS, app, re.I) else 0.0    # those come last
                out.append(thing(APPS + app, name, "app", NICKNAMES.get(low.partition(" (")[0], ""),
                                 used.get(app.lower(), least), program(app)))
    finally:
        ole.CoUninitialize()
    for line in PAGES.split("\n")[1:]:
        name, page, more = line.strip().split("|")
        out.append(thing("ms-settings:" + page, name, "page", more + " settings"))
    # Of equals, these come before a page of the settings.
    out.append(thing("pc:lock", "Lock the PC", "pc", "screen away", 0.1))
    out.append(thing("pc:power", "Shut down or restart\u2026", "pc",
                     "power off reboot sleep sign out log off turn off hibernate", 0.1))
    fresh = set(out) != set(kept)
    kept[:] = out
    return fresh


def fit(one, text, parts):
    """How well something goes with what is typed; 0 when it does not."""
    low = one.name.lower()
    names = re.findall(r"[^\W_]+", low)
    flat, typed = "".join(names), "".join(re.findall(r"[^\W_]+", text))     # wifi: Wi-Fi
    if low == text or typed and flat == typed:
        return 7
    if low.startswith(text) or typed and flat.startswith(typed):
        return 6
    if all(any(n.startswith(p) for n in names) for p in parts):
        return 5
    if len(text) > 1 and "".join(n[0] for n in names).startswith(text):
        return 4                                    # vsc: Visual Studio Code
    if all(p in low for p in parts):
        return 3
    if all(p in low or p in one.more for p in parts):
        return 2
    own = re.split(r"[\\/]", one.lower())[-1]       # its id or its program: cmd.exe
    return int(one.kind == "app" and all(p in low or p in own for p in parts))


def search(text):
    """What goes with this, the best first, and of equals what is used most. Without a text,
    every app."""
    text = " ".join(text.lower().split())
    parts, out = text.split(), []
    for one in list(kept):
        good = fit(one, text, parts) if parts else {"app": 2, "pc": 1}.get(one.kind, 0)
        if good:
            out.append((-good, -one.used, one.name.lower(), one))
    out.sort(key=lambda o: o[:3])
    return Items((one, None) for *_, one in out[:MANY]), len(out)


class Starter:
    """Looks through all that for the dock, as a Finder does through folders, but has its
    answer at once: tell(words, what it found, how much that is, whether that is all)."""

    def __init__(self, tell):
        self.tell = tell
        self.ask("")

    def ask(self, words):
        if kept:                                    # else it is asked again when that is known
            self.tell(words, *search(words), True)

    def close(self):
        pass


def begin(one):
    """Start something. Runs on a thread of its own."""
    if one == "pc:lock":
        return bool(user.LockWorkStation())
    if one != "pc:power":
        return launch(one)
    # Windows' own question: what to do, and whether really.
    ole.CoInitializeEx(None, 6)
    box = P()
    try:
        if ole.CoCreateInstance(byref(guid("{13709620-C279-11CE-A49E-444553540000}")), None, 5,
                                byref(guid("{D8F015C0-C278-11CE-A49E-444553540000}")), byref(box)):
            return False
        return not com(box.value, 20, "u")()
    finally:
        release(box.value)
        ole.CoUninitialize()
