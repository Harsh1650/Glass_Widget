"""Installs the glass widgets for you alone (no administrator needed), or removes them.

    install.bat                     asks what it needs to know
    install.bat --autostart         start with Windows, without asking
    install.bat --no-autostart      do not, without asking
    install.bat --uninstall         remove everything but your lists and settings
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "GlassWidget")
MENU = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs")
START_MENU = os.path.join(MENU, "Glass Widget")
STARTUP = os.path.join(MENU, "Startup")
SETTINGS = os.path.join(os.environ.get("APPDATA", ""), "FluentStatusRing")

# file, name, icon, window class
WIDGETS = (("status_ring.py", "Glass Ring", "ring.ico", "FluentStatusRing"),
           ("folders.py", "Glass Folders", "folders.ico", "FluentFolders"),
           ("apps.py", "Glass Apps", "apps.ico", "FluentApps"))
PARTS = ("__init__", "motion", "windows", "chip", "widget", "ring", "files", "folders", "keys",
         "programs", "apps", "pick")
FILES = [f for f, *_ in WIDGETS] + [os.path.join("glass", p + ".py") for p in PARTS]


def stop(message):
    print("\n  " + message)
    sys.exit(1)


def check():
    """Better a clear word now than a widget that never shows up."""
    if sys.platform != "win32" or sys.getwindowsversion().build < 19041:
        stop("The widgets need Windows 11, or Windows 10 version 2004 or newer.")
    if sys.version_info < (3, 9) or ctypes.sizeof(ctypes.c_void_p) != 8:
        stop("The widgets need the 64-bit version of Python 3.9 or newer.")
    program = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(program):
        stop("pythonw.exe is missing next to %s. Please reinstall Python." % sys.executable)
    missing = [f for f in FILES if not os.path.exists(os.path.join(HERE, f))]
    if missing:
        stop("%s is missing. Unzip the whole download first." % ", ".join(missing))
    return program


def windows():
    find = ctypes.WinDLL("user32").FindWindowW
    find.restype, find.argtypes = ctypes.c_void_p, [ctypes.c_wchar_p, ctypes.c_void_p]
    return [h for *_, kind in WIDGETS for h in [find(kind, None)] if h]


def close_running():
    """Ask any that are running to close, as Quit in their menu does."""
    post = ctypes.WinDLL("user32").PostMessageW
    post.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    for hwnd in windows():
        post(hwnd, 0x0010, 0, 0)
    end = time.time() + 6
    while windows() and time.time() < end:
        time.sleep(0.1)
    time.sleep(0.3)


def shortcut(path, program, script, icon):
    """Written with the same small tools that the widgets use."""
    from ctypes import byref
    from glass.windows import P, com, guid, ole, release
    os.makedirs(os.path.dirname(path), exist_ok=True)
    link, file = P(), P()
    ole.CoInitializeEx(None, 2)
    if ole.CoCreateInstance(byref(guid("{00021401-0000-0000-C000-000000000046}")), None, 1,
                            byref(guid("{000214F9-0000-0000-C000-000000000046}")), byref(link)):
        stop("Windows would not make a shortcut.")
    try:
        com(link.value, 20, "uw")(program)
        com(link.value, 11, "uw")('"%s"' % script)
        com(link.value, 9, "uw")(os.path.dirname(script))
        com(link.value, 17, "uwi")(icon, 0)
        com(link.value, 0, "upp")(byref(guid("{0000010B-0000-0000-C000-000000000046}")),
                                  byref(file))
        if com(file.value, 6, "uwi")(path, 1):
            stop("Could not write %s" % path)
    finally:
        release(file.value)
        release(link.value)


def install(program, autostart):
    close_running()
    for folder in ("glass", "icons"):
        os.makedirs(os.path.join(HOME, folder), exist_ok=True)
    for file in FILES + [os.path.join("icons", icon) for _, _, icon, _ in WIDGETS]:
        shutil.copy2(os.path.join(HERE, file), os.path.join(HOME, file))
    for file, name, icon, _ in WIDGETS:
        what = program, os.path.join(HOME, file), os.path.join(HOME, "icons", icon)
        shortcut(os.path.join(START_MENU, name + ".lnk"), *what)
        at_start = os.path.join(STARTUP, name + ".lnk")
        if autostart:
            shortcut(at_start, *what)
        elif os.path.exists(at_start):
            os.remove(at_start)
    for file, *_ in WIDGETS:
        subprocess.Popen([program, os.path.join(HOME, file)], cwd=HOME, close_fds=True)
        time.sleep(1.5)                             # each settles beside the one before
    print("\n  Installed and running. Look for three glass discs on your screen.")
    print("  They are in the Start menu under Glass Widget%s." %
          (", and start with Windows" if autostart else ""))


def give_back():
    """Windows gets its own Windows + S back, if the dock has taken its place."""
    try:
        with open(os.path.join(SETTINGS, "apps.json"), encoding="utf-8") as f:
            took = json.load(f).get("took")
        from glass.keys import without
        if took and without("S", False):
            print("\n  Windows + S is Windows' own again the next time you sign in.")
    except (OSError, ValueError, AttributeError, ImportError):
        pass


def uninstall():
    close_running()
    give_back()
    for _, name, *_ in WIDGETS:
        path = os.path.join(STARTUP, name + ".lnk")
        if os.path.exists(path):
            os.remove(path)
    for folder in (START_MENU, HOME):
        shutil.rmtree(folder, ignore_errors=True)
    print("\n  Removed. Your lists and settings are still in\n  %s\n"
          "  Delete that folder too if you do not want them any more." % SETTINGS)


def main():
    sys.dont_write_bytecode = True
    asked = set(sys.argv[1:])
    if "--uninstall" in asked:
        return uninstall()
    program = check()
    if "--autostart" in asked or "--no-autostart" in asked:
        autostart = "--autostart" in asked
    else:
        autostart = input("\n  Start the widgets with Windows? [Y/n] ").strip().lower() != "n"
    install(program, autostart)


if __name__ == "__main__":
    main()
