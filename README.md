# Glass Widget

Three small widgets for Windows, made of liquid glass. They bend and blur whatever is behind them, live, and split the light at their edges into a faint rainbow.

![The three widgets: a folder list, an app dock and a status ring](images/widgets.png)

| Widget | What it does |
|---|---|
| **Ring** | Battery, volume, brightness, Wi-Fi and microphone at a glance. Scroll on it to change the volume. |
| **Folders** | Opens your folders and files with one click. |
| **Apps** | Starts your apps, or brings them to the front if they are open. A stand-in for the taskbar. |

Folders and Apps rest as small discs. Point at one and it flows open:

![The app dock opening while the ring makes room for it, and an app being moved to another place](images/dock.webp)

## Install

1. Install [Python](https://www.python.org/downloads/) 3.9 or newer (64-bit), if you don't have it.
2. [Download this project](https://github.com/Harsh1650/Glass_Widget/archive/refs/heads/main.zip) and unzip it.
3. Double-click **install.bat**.

You don't need administrator rights, and there is nothing else to download. The installer asks whether the widgets should start with Windows, and adds them to the Start menu.

Windows may warn you about `install.bat` because it came from the internet. You can open it in Notepad first to see what it does.

**To update,** download it again and run `install.bat`. Your lists and settings are kept.

**To remove it,** run `uninstall.bat`.

### Without installing

Keep the three `.py` files and the `glass` folder together, and start the widgets you want:

```
pythonw status_ring.py
pythonw folders.py
pythonw apps.py
```

They share one program: the first one you start carries the others. Each can still be started and quit by itself.

## How to use them

### Ring

- **Scroll** on it to change the volume.
- **Click** it to open Windows' Quick Settings.
- The arc is your battery. The four dots are the volume, or the brightness while you change it.
- A white dot above the Wi-Fi sign means that an app is using the microphone.

### Folders

- **Add** something by dropping it on the glass, or click **Add**. It holds 12 folders and files.
- **Click** a name to open it. A folder that is already open comes to the front.
- **Point** at a folder for a moment to see its five newest files. Click one to open it, or drag it to where you need it.
- **Drop a file on a folder's name** to copy it into that folder. Hold Shift to move it instead. That goes for the files that the widget shows as well: drag one from its folder onto another.
- **The shelf** collects files from different places, attachments in emails too. Drop them on its row, also from the folders in the widget, or a name from the list. Drag the shelf's row off the glass, or onto a folder, and all of them go together; then it is empty again. Right-click it to put the last ones back.
- **Hold** the grip to the right of a name, and drag it up or down to rearrange the list.
- **Drag** a name off the glass to copy that folder or file to where you drop it. The original stays.
- **Right-click** a name to copy, move or remove it.

### Apps

- **Click** an app to start it, or to bring it to the front. If it is already in front, a click goes to its next window, or minimises its only one.
- A dot under an icon means the app is open. A longer mark means it is in front.
- **Point** for a moment at an app with several windows to see them as small live previews. Click one to bring it up, or its X to close it.
- **Drop a file** on an app to open it with that app. Drop it anywhere else on the dock to keep it there.
- **Hold a file** over an app instead, and its window comes forward so that you can drop the file there, for example into an email you are writing. If the app has several windows, hold the file over the preview of the one you want.
- **+** lets you choose from all installed apps.
- **Hold** an app to move it. **Right-click** it for its windows, or to keep, close or remove it.

Apps that are open but not kept in the dock get a square for as long as they are open. The top line shows the time and date.

### All three

- **Drag** a widget to move it. When a list is open, use the handle at the top.
- **Ctrl + scroll**, or a pinch on the touchpad, changes the size.
- **Right-click** for sizes and Quit.
- When a list opens, whatever is in its way glides aside and comes back afterwards. Put one widget down on another, and it slides off its edge.
- Unplug a monitor and its widgets move to the next screen. When it is back, so are they.

## Good to know

- **Tested on** Windows 11 with Python 3.12. Windows 10 version 2004 or newer should work too, but hasn't been tried.
- **Privacy:** the widgets never use the internet. The glass looks at the part of the screen behind it, on your graphics chip, and nothing is saved or sent. The microphone dot only asks Windows whether an app is using the microphone; it never listens.
- **Memory:** about 30 MB for all three together at rest, and a little more while a list is open.
- **Screenshots** don't show the widgets. They leave themselves out of screen captures so that the glass doesn't see itself.
- Your lists and settings are in `%APPDATA%\FluentStatusRing`.

## How it works

It is plain Python with nothing added. The widgets talk to Windows directly through `ctypes`:

- The glass is a Direct3D 11 shader. It bends light through a rounded edge by Snell's law, for 14 wavelengths separately, which is where the rainbow comes from. A disc and a list are the same piece of glass, which gets thicker as it opens.
- The picture behind the glass comes from Windows' desktop duplication, and the finished glass goes straight to the screen through DirectComposition.
- Text and icons are drawn with GDI+.
- All movement comes from damped springs, so anything can change direction halfway without a jolt.
- At rest the widgets wake up only a few times a second. They redraw when what is behind them really looks different, which the graphics chip checks by itself, and Windows tells them when the volume or a window changes.

| In the `glass` folder | |
|---|---|
| `motion.py` | Blends and springs |
| `windows.py` | Everything needed of Windows |
| `chip.py` | The glass itself |
| `widget.py` | What the widgets share: window, manners, and the loop that runs them |
| `ring.py`, `folders.py`, `apps.py` | The three widgets |
| `pick.py` | Windows' picker, for adding things |

## License

[MIT](LICENSE): use it, change it and share it freely.
