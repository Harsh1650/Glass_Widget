"""Windows' own picker, in a program of its own: it brings along much of Explorer, which would
otherwise never leave the widgets' program. Run as `python -m glass.pick folders`, or `files`,
or `apps`; prints what was chosen as a list."""

import ctypes
import json
import sys
from ctypes import byref

from .windows import P, U, com, guid, ole, release, user


def picker():
    box = P()
    if ole.CoCreateInstance(byref(guid("{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}")), None, 1,
                            byref(guid("{D57C7288-D4AD-4768-BE02-9D969532D960}")), byref(box)):
        return None
    return box.value


def chosen(box):
    """Show it, and return each thing that was picked; the caller releases them."""
    found, n, out = P(), U(), []
    if not com(box, 3, "up")(None) and not com(box, 27, "up")(byref(found)):
        com(found.value, 7, "up")(byref(n))
        for i in range(n.value):
            one = P()
            com(found.value, 8, "uup")(i, byref(one))
            out.append(one.value)
        release(found.value)
    return out


def words(item, form):
    """A name of an item, or nothing."""
    out = P()
    if com(item, 5, "uup")(form, byref(out)) or not out.value:
        return ""
    found = ctypes.wstring_at(out.value)
    ole.CoTaskMemFree(out)
    return found


def files(what):
    box, out = picker(), []
    if box:
        # Real places on a disk, several at once, and only ones that exist.
        com(box, 9, "uu")(0x40 | 0x200 | 0x800 | (0x1000 if what == "files" else 0x20))
        com(box, 17, "uw")("Choose %s for the widget" % what)
        com(box, 18, "uw")("Add")
        for one in chosen(box):
            out.append(words(one, 0x80058000))
            release(one)
        release(box)
    return [path for path in out if path]


def apps():
    """The same picker, looking at the list of installed apps."""
    from .programs import APPS, item_of
    box, out = picker(), []
    if box:
        place = item_of(APPS[:-1])
        com(box, 9, "uu")(0x80 | 0x200 | 0x8)       # things that are not files; several
        # Remember its size and place apart from the ordinary picker's.
        com(box, 24, "up")(byref(guid("{5B0C7C1E-3C55-4E0B-9D0A-6A1F0C7B9E21}")))
        com(box, 12, "up")(place)
        com(box, 17, "uw")("Choose apps for the dock")
        com(box, 18, "uw")("Add")
        for one in chosen(box):
            out.append(words(one, 0x80058000) or APPS + words(one, 0x80018001))
            release(one)
        release(place)
        release(box)
    return out


if __name__ == "__main__":
    user.SetProcessDpiAwarenessContext(P(-4))
    ole.CoInitializeEx(None, 2)
    sys.stdout.write(json.dumps(apps() if sys.argv[-1] == "apps" else files(sys.argv[-1])))
    sys.stdout.flush()
