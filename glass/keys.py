"""The shortcut that brings up the dock's Find from anywhere, and how to come by it."""

import winreg

from .windows import bind, user

bind(user, "RegisterHotKey:ipiuu UnregisterHotKey:ipi")

ALT, SHIFT, WIN, ONCE = 1, 4, 8, 0x4000             # keys that are held; not again while they are
WIN_S = "Windows + S"
KEYS = {WIN_S: (WIN, 0x53), "Alt + Space": (ALT, 0x20)}
FIND, SNIP = 1, 2                                   # by these numbers Windows tells which it was
EXPLORER = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"


def without(letter, on):
    """Have Explorer leave its own shortcuts with this letter to others, or use them again. It
    reads that when it starts, so it holds from the next sign-in on. Returns whether that is
    a change."""
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, EXPLORER, 0,
                                winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                now = str(winreg.QueryValueEx(key, "DisabledHotkeys")[0])
            except OSError:
                now = ""
            if (letter in now) == on:
                return False
            new = now + letter if on else now.replace(letter, "")
            if new:
                winreg.SetValueEx(key, "DisabledHotkeys", 0, winreg.REG_SZ, new)
            else:
                winreg.DeleteValue(key, "DisabledHotkeys")
            return True
    except OSError:
        return False


class Shortcut:
    """A key combination that Windows tells the dock of, whatever window is in front."""

    def __init__(self, name, took):
        self.name = name if name in KEYS else ""    # which one, if any
        self.took = took is True                    # Explorer gave up its own with S for it
        self.hwnd, self.on = None, False            # who is told; whether it is to be had

    def listen(self):
        """Ask for it, unless it is there already. Windows + S belongs to Windows' own search
        until Explorer is told, and then starts afresh. With it goes the one for screenshots;
        that has to go on working, so the dock sees to it."""
        if self.name and not self.on:
            self.on = self.ask(FIND, *KEYS[self.name])
            if not self.on and self.name == WIN_S and without("S", True):
                self.took = True
        if self.took:
            self.ask(SNIP, WIN | SHIFT, 0x53)

    def ask(self, number, held, key):
        return bool(user.RegisterHotKey(self.hwnd, number, held | ONCE, key))

    def free(self, name):
        """Whether one that is not in use here is to be had, or could be."""
        if name in (self.name, WIN_S):
            return True
        good = self.ask(9, *KEYS[name])
        if good:
            user.UnregisterHotKey(self.hwnd, 9)
        return good

    def choose(self, name):
        """Another one from now on, or none."""
        if self.on:
            user.UnregisterHotKey(self.hwnd, FIND)
        self.name, self.on = name, False
        if name != WIN_S and self.took:
            without("S", False)
            self.took = False
        self.listen()

    def close(self):
        for number in (FIND, SNIP):
            user.UnregisterHotKey(self.hwnd, number)
