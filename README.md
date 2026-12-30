# Glass Widget

Three small widgets for Windows, made of liquid glass. They bend and blur whatever is behind them, live, and split the light at their edges into a faint rainbow.

![The three widgets: a folder list finding files by name, an app dock and a status ring](images/widgets.png)

| Widget | What it does |
|---|---|
| **Ring** | Battery, volume, brightness, Wi-Fi and microphone at a glance. Scroll on it to change the volume. |
| **Folders** | Opens your folders and files with one click, and finds any file in them as you type. |
| **Apps** | Starts your apps, or brings them to the front if they are open, and finds any app or setting as you type. A stand-in for the taskbar and the Start menu. |

Folders and Apps rest as small discs. Point at one and it flows open:

![The app dock opening while the ring makes room for it, an app being moved to another place, and another being found by its name](images/dock.webp)

## Install

1. [Download Glass Widget](https://github.com/Harsh1650/Glass_Widget/releases/latest/download/Glass-Widget.zip) (12 MB) and unzip it.
2. Double-click **Install**.

Everything the widgets need is in the download, and you don't need administrator rights. Install asks whether they should start with Windows, and adds them to the Start menu. Afterwards you can delete the download.

Windows may warn you about `Install.bat` because it came from the internet. You can open it in Notepad first to see what it does.

**To update,** download it again and run Install. Your lists and settings are kept.

**To remove it,** run Uninstall, which is in every download.

### If you have Python

The download brings its own Python, which only the widgets use. If you have Python 3.9 or newer (64-bit), you can do without it: [get the source](https://github.com/Harsh1650/Glass_Widget/archive/refs/heads/main.zip), unzip it and run `install.bat`.

You can also start the widgets without installing them. Keep the three `.py` files and the `glass` folder together, and start the ones you want:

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
- A white dot above the Wi-Fi sign means that an app is using the microphone. **Click the dot** to mute your microphone, whatever app it is, and it turns red. Click it again to be heard. The app itself doesn't show that you are muted.

### Folders

- **Add** something by dropping it on the glass, or click **Add**. It holds 12 folders and files.
- **Click** a name to open it. A folder that is already open comes to the front.
- **Point** at a folder for a moment to see its newest files, however deep in it they are. Turn the wheel for older ones. Click one to open it, or drag it to where you need it.
- **Look inside** shows the folder's own folders. Click one to go into it, and the arrow at the top to go back. **Open** next to the arrow opens it in its window. You can drop files on the folders you see there as well.
- **Find** looks for a name in all your folders and everything in them. Click it and type part of the name; the name of a folder it is in helps, too. Then click what you want, or use the arrow keys and Enter. Ctrl + Enter shows a file in its folder, and Esc ends it. For as long, a rainbow runs round the glass.
- **A shortcut** can open Find from anywhere: right-click **Find** and choose **Windows + Shift + F**. The same keys close it again.
- **Drop a file on a folder's name** to copy it into that folder. Hold Shift to move it instead. That goes for the files that the widget shows as well: drag one from its folder onto another.
- **The shelf** collects files from different places, attachments in emails too. Drop them on its row, also from the folders in the widget, or a name from the list. Drag the shelf's row off the glass, or onto a folder, and all of them go together; then it is empty again. Right-click it to put the last ones back.
- **Hold** the grip to the right of a name, and drag it up or down to rearrange the list.
- **Drag** a name off the glass to copy that folder or file to where you drop it. The original stays.
- **Right-click** a name to copy, move or remove it, or a file to show it in its folder.

### Apps

- **Click** an app to start it, or to bring it to the front. If it is already in front, a click goes to its next window, or minimises its only one.
- A dot under an icon means the app is open. A longer mark means it is in front.
- **Point** for a moment at an app with several windows to see them as small live previews. Click one to bring it up, or its X to close it.
- **Drop a file** on an app to open it with that app. Drop it anywhere else on the dock to keep it there.
- **Hold a file** over an app instead, and its window comes forward so that you can drop the file there, for example into an email you are writing. If the app has several windows, hold the file over the preview of the one you want.
- **Find** does what you would open the Start menu for. Click it to see all your apps, the most used first, or type part of a name. It also finds pages of Windows' settings, such as Bluetooth or Display, locks the PC, and opens Windows' own dialog for shutting down or restarting. Enter opens the one that is lit, the arrow keys move on, and Esc ends it. An app that is already open comes to the front; Ctrl + Enter starts another. Right-click one to keep it in the dock.
- **A shortcut** can open this Find as well: right-click it and choose **Windows + S** or **Alt + Space**. Windows + S then takes the place of Windows' own search, for which you have to sign out and in once; Windows + Shift + S still takes screenshots. Choose **No shortcut**, or uninstall the widgets, and Windows has its key back the next time you sign in.
- **+** lets you choose from all installed apps.
- **Hold** an app to move it. **Right-click** it for its windows, or to keep, close or remove it.

Apps that are open but not kept in the dock get a square for as long as they are open. The top line shows the time and date.

### All three

- **Drag** a widget to move it. When a list is open, use the handle at the top.
- **Ctrl + scroll**, or a pinch on the touchpad, changes the size.
- **Right-click** for sizes and Quit.
- When a list opens, whatever is in its way glides aside and comes back afterwards. Put one widget down on another, and it slides off its edge.
- Unplug a monitor and its widgets move to the next screen. When it is back, so are they.
- When a video, a presentation or a game fills the screen, the widgets leave it, and come back afterwards.

## Good to know

- **Tested on** Windows 11 with Python 3.12, which is also the one in the download. Windows 10 version 2004 or newer should work too, but hasn't been tried.
- **Privacy:** the widgets never use the internet. The glass looks at the part of the screen behind it, on your graphics chip, and nothing is saved or sent. The microphone dot only asks Windows whether an app is using the microphone; it never listens. To put the apps you use most first, the dock reads Windows' own record of how much each one is used. If you give Find a shortcut, Windows tells the widget when that is pressed; it doesn't see anything else you type.
- **Memory:** a little over 30 MB for all three together at rest, and some more while a list is open or files are searched.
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
| `files.py` | Goes through folders, for the newest files and for Find |
| `programs.py` | Knows what can be started, for the dock and its Find |
| `keys.py` | The shortcuts that open Find |
| `pick.py` | Windows' picker, for adding things |

`pack.py` makes the download. It puts the widgets together with [Python's own small package](https://docs.python.org/3/using/windows.html#the-embeddable-package), which it fetches from python.org and checks. GitHub runs it for every new version and publishes the result.

## License

[MIT](LICENSE): use it, change it and share it freely.
