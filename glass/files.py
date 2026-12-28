"""What lies in folders: the newest files, what is in one, and what has a name like this.

All of this runs on threads of its own, beside the one that draws, and rests a little in
between so that it never holds that up. A folder's path ends in a backslash here, which
tells it from a file's.
"""

import os
import re
import threading
import time
from array import array
from collections import deque
from heapq import nlargest

MOST = 60                       # how many of the newest files, or of what was found
WHOLE = 500                     # how much is shown of what is in a folder
LONG_S = 6.0                    # when to be content with the newest files so far
ENOUGH = 200000                 # names that are searched at most
OTHERS = {"node_modules", "__pycache__", "system volume information"}


class Items(list):
    """(path, when it came or last changed) of files and folders."""
    folders = 0                                     # how many there are right in a folder
    more = 0                                        # and what there was no room for


def name_of(path):
    return os.path.basename(path.rstrip("\\/"))


def read(folder):
    """What is right in a folder: (its folders, its files), each as (name, when), and the
    names of those folders that only point somewhere else."""
    folders, files, links = [], [], set()
    with os.scandir(folder) as listing:
        for f in listing:
            low = f.name.lower()
            if low[0] in ".$" or low[:2] == "~$" or low.endswith((".tmp", ".crdownload", ".part",
                                                                  ".ini")):
                continue                            # half a download, or a program's own
            facts = f.stat(follow_symlinks=False)
            if facts.st_file_attributes & 0x6:
                continue                            # hidden, or Windows' own
            when = max(facts.st_mtime, facts.st_ctime)
            if not facts.st_file_attributes & 0x10:
                files.append((f.name, when))
            elif low not in OTHERS:
                folders.append((f.name, when))
                if facts.st_reparse_tag in (0xA0000003, 0xA000000C):
                    links.add(f.name)               # it could lead round in a circle
    return folders, files, links


class Rest:
    """Python lets one thread run at a time, and drawing takes a hundred short calls a frame.
    So whoever works beside it does so in short pieces, with time for it in between."""

    def __init__(self, long):
        self.long, self.since = long, time.perf_counter()

    def __call__(self):
        if time.perf_counter() - self.since > self.long:
            time.sleep(0.001)
            self.since = time.perf_counter()


def walk(tops):
    """Go through folders and all that is below them, what is nearest first: (path, its
    folders, its files) of each. What cannot be read is left out."""
    todo, rest = deque(tops), Rest(0.003)
    while todo:
        path = todo.popleft()
        try:
            folders, files, links = read(path)
        except OSError:
            continue
        todo.extend(os.path.join(path, name) for name, _ in folders if name not in links)
        yield path, folders, files
        rest()


def newest(folder, tell=None):
    """The files that came to a folder last, or changed in it, however deep down. Should that
    take long, `tell` hears what there is so far."""
    start, next_ = time.perf_counter(), 0.3
    folders, files, links = read(folder)            # when this one cannot be read, that is it
    best = [(when, os.path.join(folder, name)) for name, when in files]

    def found():
        out = Items((path, when) for when, path in nlargest(MOST, best))
        out.folders = len(folders)
        return out
    for path, _, files in walk([os.path.join(folder, name) for name, _ in folders
                                if name not in links]):
        best += [(when, os.path.join(path, name)) for name, when in files]
        if len(best) > 4000:
            best = nlargest(MOST, best)
        spent = time.perf_counter() - start
        if spent > LONG_S:
            break
        if spent > next_ and tell:
            tell(found())
            next_ += 1.0
    return found()


def as_counted(name):
    """To sort names the way people count: 2 before 10."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name.lower())]


def inside(folder):
    """All that is right in a folder: its folders by name, then its files, the newest first."""
    folders, files, _ = read(folder)
    folders.sort(key=lambda f: as_counted(f[0]))
    files.sort(key=lambda f: -f[1])
    out = Items([(os.path.join(folder, name) + "\\", when) for name, when in folders]
                + [(os.path.join(folder, name), when) for name, when in files])
    out.folders, out.more = len(folders), max(0, len(out) - WHOLE)
    del out[WHOLE:]
    return out


class Finder:
    """Finds files and folders by name, in these folders and all below them. It answers as it
    goes along, with tell(words, what it found, how much that is in all, whether it has seen
    everything), and keeps the names until it is closed."""

    def __init__(self, tops, tell):
        low = [top.rstrip("\\/").lower() + "\\" for top in tops]
        self.tops = [top for top, one in zip(tops, low)     # none that is in another of them
                     if not any(one != other and one.startswith(other) for other in low)]
        self.tell = tell
        self.words, self.ended = "", False
        self.seen, self.count = [], 0               # (path, what of it counts, names, times)
        self.wake = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def ask(self, words):
        self.words = words
        self.wake.set()

    def close(self):
        self.ended = True
        self.wake.set()

    def run(self):
        folders, said, at, new = walk(self.tops), "", time.perf_counter() - 0.1, False
        starts = [os.path.dirname(top.rstrip("\\/")) for top in self.tops]
        while not self.ended:
            one = next(folders, None) if folders else None
            if one:
                self.keep(*one, starts)
                new = True
            if folders and (not one or self.count > ENOUGH):
                folders, new = None, True
            words, now = self.words, time.perf_counter()
            if words != said or new and (not folders or now - at > 0.25):
                said, at, new = words, now, False
                found = self.search(words.lower().split())
                if not self.ended:
                    self.tell(words, *found, not folders)
            elif not folders:
                self.wake.wait()
            self.wake.clear()
        self.seen = []

    def keep(self, path, folders, files, starts):
        """Remember names packed into one piece per folder: there can be a great many."""
        start = max((len(s) for s in starts if path.startswith(s)), default=0)
        names = [name + "\\" for name, _ in folders] + [name for name, _ in files]
        if names:
            self.seen.append((path, start, "\n".join(names),
                              array("d", [when for _, when in folders + files])))
            self.count += len(names)

    def search(self, words):
        """The best, and how many there are. Each word has to be in a name, or in that of a
        folder it is in, and one at least in the name itself. Without words, the newest."""
        starts = [re.compile(r"(?<![^\W_])" + re.escape(w)) for w in words]
        best, count, rest = [], 0, Rest(0.0015)
        for path, start, names, times in self.seen:
            rest()
            low, way = names.lower(), path[start:].lower()
            if words and not (all(w in low or w in way for w in words) and any(w in low for w in words)):
                continue
            for name, l, when in zip(names.split("\n"), low.split("\n"), times):
                if words:
                    own = [w in l for w in words]
                    if not any(own) or not all(o or w in way for o, w in zip(own, words)):
                        continue
                    fit = 4 * all(own) + 2 * l.startswith(words[0]) + all(s.search(l) for s in starts)
                elif name[-1] == "\\":
                    continue
                else:
                    fit = 0
                count += 1
                best.append((fit, when, path, name))
                if not count % 50:
                    rest()
            if len(best) > 2000:
                best = nlargest(MOST, best)
        return Items((os.path.join(path, name), when)
                     for _, when, path, name in nlargest(MOST, best)), count
