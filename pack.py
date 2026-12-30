"""Makes the download that needs nothing installed: the widgets, and a Python of their own.

    python pack.py              writes Glass-Widget.zip beside this folder

That Python is python.org's own small package for such things. It is fetched from there, and
only taken if it is exactly the one that the widgets were tested with.
"""

import hashlib
import io
import os
import sys
import time
import urllib.request
import zipfile

import install

PYTHON = "3.12.10"
PACKAGE = "https://www.python.org/ftp/python/{0}/python-{0}-embed-amd64.zip".format(PYTHON)
SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"

# What there is to double-click; the rest is in a folder beside it.
TOP = {
    "Install.bat": r"""@echo off
title Glass Widget
if not exist "%~dp0files\python\python.exe" (
  echo.
  echo   Please unzip the whole download first, then run Install from there.
  echo.
  pause
  exit /b 1
)
"%~dp0files\python\python.exe" "%~dp0files\install.py" %*
echo.
if not defined GLASS_NO_PAUSE pause
""",
    "Uninstall.bat": r"""@"%~dp0Install.bat" --uninstall
""",
    "Read me.txt": """Glass Widget

Double-click Install. All that the widgets need is in this folder, and you
don't need administrator rights. Install asks whether they should start with
Windows. Afterwards you can delete this folder.

Windows may warn you about Install, because it came from the internet. You can
open it in Notepad first to see what it does.

To update, download it again and run Install. Your lists and settings are kept.
To remove the widgets, run Uninstall, which is also in every new download.

How to use them, and all of their code:
https://github.com/Harsh1650/Glass_Widget

The folder files\\python is Python %s from python.org, with its own licence.
""" % PYTHON}


def checked(package):
    """The package, if it is the right one."""
    if hashlib.sha256(package).hexdigest() != SHA256:
        sys.exit("This is not the Python that the widgets were tested with: " + PACKAGE)
    return package


def make(path, package):
    """Write the download."""
    def put(name, data, when):
        entry = zipfile.ZipInfo("Glass Widget/" + name.replace("\\", "/"), when[:6])
        out.writestr(entry, data, zipfile.ZIP_DEFLATED, 9)

    icons = [os.path.join("icons", icon) for _, _, icon, _ in install.WIDGETS]
    with zipfile.ZipFile(path, "w") as out, zipfile.ZipFile(io.BytesIO(package)) as python:
        for name, text in TOP.items():
            put(name, text.replace("\n", "\r\n").encode("ascii"), time.localtime())
        for name in ["install.py", "LICENSE"] + install.FILES + icons:
            file = os.path.join(install.HERE, name)
            with open(file, "rb") as f:
                put("files/" + name, f.read(), time.localtime(os.path.getmtime(file)))
        for entry in python.infolist():
            data = python.read(entry)
            if entry.filename.endswith("._pth"):
                # Where it looks for modules, and nowhere else: the widgets are one folder up.
                data = data.replace(b"\n.\r\n", b"\n.\r\n..\r\n")
            put("files/python/" + entry.filename, data, entry.date_time)


if __name__ == "__main__":
    target = os.path.join(os.path.dirname(install.HERE), "Glass-Widget.zip")
    with urllib.request.urlopen(PACKAGE) as answer:
        make(target, checked(answer.read()))
    print("%s, %.1f MB" % (target, os.path.getsize(target) / 1e6))
