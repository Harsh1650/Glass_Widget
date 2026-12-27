"""Three widgets for Windows made of one glass: a status ring, a folder list and an app dock.

    motion.py    numbers in motion: blends, and the springs that everything moves on
    windows.py   what is needed of Windows, called directly
    chip.py      the glass itself, worked out on the graphics chip
    widget.py    what the widgets share: a window, manners, and the loop that runs them
    ring.py      the status ring
    folders.py   the folder list
    apps.py      the app dock

All widgets of one user live in one program, so there is one copy of everything that they
can share: Python, the graphics device, and the watch on the screen. Whichever is started
first carries the others; each still starts, moves and quits by itself.
"""
