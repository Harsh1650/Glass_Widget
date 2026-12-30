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
    """The widgets that are running, unless they are a second set with other settings."""
    from glass.widget import kin
    from glass.windows import user
    out = []
    for *_, kind in WIDGETS:
        hwnd = user.FindWindowExW(None, None, kind, None)
        while hwnd:
            if user.GetPropW(hwnd, "GlassKin") in (None, kin()):    # it has none while it closes
                out.append(hwnd)
            hwnd = user.FindWindowExW(None, hwnd, kind, None)
    return out


def close_running():
    """Ask any that are running to close, as Quit in their menu does."""
    from glass.windows import user
    for hwnd in windows():
        user.PostMessageW(hwnd, 0x0010, 0, 0)
    end = time.time() + 6
    while windows() and time.time() < end:
        time.sleep(0.1)
    time.sleep(0.3)


def remove(folder):
    """All of it or nothing: Windows only lets it be moved aside once none of its files is in
    use. A program that is just ending, or a virus scanner, can hold on to one for a moment."""
    aside, end = folder + ".old", time.time() + 6
    shutil.rmtree(aside, ignore_errors=True)
    while os.path.exists(folder):
        try:
            os.rename(folder, aside)
        except OSError:
            if time.time() > end:
                stop("Something still uses %s\n  Quit the widgets, then try again." % folder)
            time.sleep(0.1)
    shutil.rmtree(aside, ignore_errors=True)


def bring(file):
    """Only what is in it. The mark that it came from the internet stays behind, or Windows
    might ask about it every time the widgets start."""
    shutil.copyfile(os.path.join(HERE, file), os.path.join(HOME, file))


def bring_python(program):
    """The Python that will run the widgets. One that came with them moves in with them."""
    own, place = os.path.join(HERE, "python"), os.path.join(HOME, "python")
    remove(place)
    if not os.path.isdir(own) or not os.path.samefile(own, os.path.dirname(program)):
        return program
    shutil.copytree(own, place, copy_function=shutil.copyfile)
    return os.path.join(place, "pythonw.exe")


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
    program = bring_python(program)
    for folder in ("glass", "icons"):
        os.makedirs(os.path.join(HOME, folder), exist_ok=True)
    for file in FILES + [os.path.join("icons", icon) for _, _, icon, _ in WIDGETS]:
        bring(file)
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
    remove(HOME)
    shutil.rmtree(START_MENU, ignore_errors=True)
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
