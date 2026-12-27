# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
This computer: files, programs, sound and screen
================================================

    Part 1  files               /find, /open and /show
    Part 2  installed programs  /open chrome and /apps
    Part 3  computer control    /volume, /media, /screenshot and /lock

JARVIS can only do the fixed actions in this file. It never deletes, moves or changes a
file of the user, and text from the user or the AI is never run as a command.
"""

import ctypes
import difflib
import json
import os
import re
import string
import struct
import subprocess
import threading
import time
import uuid
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from jarvis import spelling
from jarvis.voice import POWERSHELL


# ##############################################################################
# PART 1: FILES AND FOLDERS
# ##############################################################################
#     /find pdf machine learning      searches the names of files and folders
#     /open 2                         opens result number 2
#     /show 2                         shows result number 2 in File Explorer
#
# JARVIS only looks at names, sizes and dates. It never reads what is inside a file,
# never sends anything to the internet, and cannot change, move or delete a file.
# Only the types in SAFE_TYPES are opened, so a program is never started by a search.


# ===== SETTINGS ==============================================================

MAX_RESULTS = 8
SEARCH_SECONDS = 25                # a longer search is cut off
KEEP_LIST_SECONDS = 120            # a second search in this time does not read the drives again

TYPES = {
    "picture": {"jpg", "jpeg", "png", "webp", "bmp", "gif"},
    "video": {"mp4", "mkv", "avi", "mov", "webm", "wmv"},
    "music": {"mp3", "wav", "m4a", "flac", "ogg"},
    "document": {"pdf", "docx", "doc", "txt", "pptx", "ppt", "xlsx", "xls", "rtf", "odt"},
    "presentation": {"pptx", "ppt", "odp"},
    "spreadsheet": {"xlsx", "xls", "csv", "ods"},
    "word document": {"docx", "doc"},
    "text file": {"txt", "md"},
    "zip": {"zip", "rar", "7z"},
}
OTHER_TYPE_NAMES = {
    "image": "picture", "photo": "picture", "tasveer": "picture", "tasveerein": "picture",
    "movie": "video", "film": "video", "song": "music", "audio": "music", "slide": "presentation",
    "powerpoint": "presentation", "excel sheet": "spreadsheet", "excel file": "spreadsheet",
    "excel": "spreadsheet", "word file": "word document"}
SAFE_TYPES = set().union(*TYPES.values()) | {"dwg", "skp", "psd", "ai", "svg", "srt", "log"}

# These folders belong to Windows and programs, not to the user.
SKIPPED_FOLDERS = {
    "windows", "program files", "program files (x86)", "programdata", "appdata", "$recycle.bin",
    "system volume information", "recovery", "perflogs", "node_modules", "site-packages",
    "__pycache__", "miniconda3", "anaconda3", "$winreagent"}
HIDDEN_OR_SYSTEM = 2 | 4                                  # Windows file attributes
LINK_TAGS = {0xA0000003, 0xA000000C}                      # links to other folders: endless loops


# ===== DRIVES AND PERSONAL FOLDERS ===========================================

PERSONAL_FOLDERS = {
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
}
REMOVABLE, FIXED = 2, 3                                   # Windows drive types


def personal_folder(name):
    """Ask Windows where a folder such as Downloads is. Returns None if it does not exist."""
    folder_id = ctypes.create_string_buffer(uuid.UUID(PERSONAL_FOLDERS[name]).bytes_le, 16)
    path = ctypes.c_wchar_p()
    try:
        result = ctypes.windll.shell32.SHGetKnownFolderPath(folder_id, 0, None, ctypes.byref(path))
        found = path.value if result == 0 else None
        ctypes.windll.ole32.CoTaskMemFree(path)
    except (AttributeError, OSError):
        return None
    return found if found and os.path.isdir(found) else None


def drives(*wanted_types):
    """The drives of these types that can be used now, such as ["C:\\\\", "D:\\\\"]."""
    found = []
    for letter in string.ascii_uppercase:
        drive = letter + ":\\"
        if ctypes.windll.kernel32.GetDriveTypeW(drive) in wanted_types and os.path.isdir(drive):
            found.append(drive)
    return found


def usual_places():
    """The user's own folder, the personal folders, and all drives except the Windows drive."""
    home = os.path.expanduser("~")
    places = [home]
    for name in PERSONAL_FOLDERS:              # these can be moved to another place
        folder = personal_folder(name)
        if folder and not is_inside(folder, home):
            places.append(folder)
    windows_drive = os.environ.get("SystemDrive", "C:").upper() + "\\"
    other_drives = [drive for drive in drives(FIXED, REMOVABLE) if drive != windows_drive]
    places = [place for place in places
              if not any(is_inside(place, drive) for drive in other_drives)]
    return places + other_drives


def is_inside(path, folder):
    """Whether a path is a folder itself or something in it."""
    path, folder = os.path.normcase(path), os.path.normcase(folder)
    return path == folder or path.startswith(folder.rstrip("\\") + "\\")


# ===== UNDERSTANDING WHAT TO FIND ============================================

FILLER_WORDS = set(
    "a an the my all any some file files document documents named called name names with contain "
    "contains containing particular filename about in on of from for to me please that is are was "
    "were i downloaded created made modified edited changed saved computer pc laptop drive drives "
    "disk folder folders meri mera mere wali wala ki ka ke".split())
SIZES = {"kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3}


def understand(text):
    """Turn "pictures downloaded yesterday on D drive" into search conditions."""
    query = {"types": set(), "folders": False, "words": [], "newest": False, "places": None,
             "place_name": "", "from": None, "until": None, "date": "both",
             "minimum": 0, "maximum": None, "type_names": []}
    text = " " + re.sub(r"[?!,\"']", " ", text.lower()).strip() + " "

    def take(pattern):
        """Find a pattern and remove it from the text."""
        nonlocal text
        match = re.search(pattern, text)
        if match:
            text = text[:match.start()] + "  " + text[match.end():]
        return match

    # Where?
    drive = take(r" (?:on |in |from )?(?:the |my )?(?:drive ([a-z])|([a-z]) drive|([a-z]):\\?) ")
    usb = not drive and take(r" (?:on |in |from )?(?:the |my |a )?(?:usb|flash drive|pen drive)"
                             r"(?: drive| stick)? ")
    folder = not drive and not usb and take(
        r" (?:in|on|from) (?:the |my )?(" + "|".join(PERSONAL_FOLDERS) + r")(?: folder)? ")
    if drive:
        letter = (drive[1] or drive[2] or drive[3]).upper()
        query["place_name"] = f"drive {letter}"
        query["places"] = [d for d in drives(FIXED, REMOVABLE) if d[0] == letter]
    elif usb:
        query["place_name"], query["places"] = "a USB drive", drives(REMOVABLE)
    elif folder:
        place = personal_folder(folder[1])
        query["place_name"], query["places"] = f"the {folder[1]} folder", [place] if place else []

    # How large?
    size = r"(\d+(?:\.\d+)?) ?(kb|mb|gb) "
    larger = take(r" (?:larger|bigger|more|over|above)(?: than)? " + size)
    smaller = take(r" (?:smaller|less|under|below)(?: than)? " + size)
    if larger:
        query["minimum"] = float(larger[1]) * SIZES[larger[2]]
    if smaller:
        query["maximum"] = float(smaller[1]) * SIZES[smaller[2]]

    # When?
    if re.search(r" (?:downloaded|created|made) ", text):
        query["date"] = "created"
    elif re.search(r" (?:modified|edited|changed) ", text):
        query["date"] = "modified"
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    monday, first = today - timedelta(today.weekday()), today.replace(day=1)
    tomorrow = today + timedelta(1)
    periods = (
        (r" (?:from )?(?:today|aaj)(?: ki| ka| ke)? ", lambda m: (today, tomorrow)),
        (r" (?:from )?yesterday ", lambda m: (today - timedelta(1), today)),
        (r" this week ", lambda m: (monday, tomorrow)),
        (r" last week ", lambda m: (monday - timedelta(7), monday)),
        (r" this month ", lambda m: (first, tomorrow)),
        (r" last month ", lambda m: ((first - timedelta(1)).replace(day=1), first)),
        (r" (?:in |from )?(?:the )?last (\d{1,3}) days ",
         lambda m: (today - timedelta(int(m[1])), tomorrow)))
    for pattern, period in periods:
        match = take(pattern)
        if match:
            start, end = period(match)
            query["from"], query["until"] = start.timestamp(), end.timestamp()
            break
    query["newest"] = bool(take(r" (?:latest|newest|most recent|last|recent) "))

    # What type? Longer names first, so that "word document" is not taken for "document".
    query["folders"] = bool(re.search(r" folders? ", text))
    for name in sorted([*TYPES, *OTHER_TYPE_NAMES], key=len, reverse=True):
        if take(rf" (?:{name}|{name}s)(?: files?)? "):
            query["types"] |= TYPES[OTHER_TYPE_NAMES.get(name, name)]
            query["type_names"].append(name)
    for ending in SAFE_TYPES:
        if take(rf" \.?{ending}s?(?: files?)? "):
            query["types"].add(ending)
            query["type_names"].append(ending)

    # Everything else must be in the name. "report.pdf" is searched with its ending.
    query["words"] = [word for word in re.findall(r"\w+", text.replace("_", " "))
                      if word not in FILLER_WORDS]
    return query


def is_specific(query):
    """Whether there is something to search for. Otherwise every file would match."""
    return bool(query["words"] or query["types"] or query["from"] or query["minimum"]
                or query["maximum"] or (query["folders"] and query["newest"]))


# ===== SEARCHING =============================================================

file_lists = {}                    # place -> (time it was read, list of entries)


def read_place(place, cancelled, end_time):
    """List everything in a place. Returns the entries, and whether the list is complete.

    An entry is (folder, name, is it a folder, size, time modified, time created).
    """
    saved_time, saved_entries = file_lists.get(place, (0, None))
    if saved_entries is not None and time.monotonic() - saved_time < KEEP_LIST_SECONDS:
        return saved_entries, True

    entries, waiting = [], [place]
    while waiting:
        if cancelled.is_set() or time.monotonic() > end_time:
            return entries, False
        folder = waiting.pop()
        try:
            with os.scandir(folder) as items:
                for item in items:
                    try:
                        details = item.stat(follow_symlinks=False)
                        is_folder = item.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if details.st_file_attributes & HIDDEN_OR_SYSTEM or item.name[0] in ".$":
                        continue
                    if is_folder:
                        if item.name.lower() in SKIPPED_FOLDERS \
                                or details.st_reparse_tag in LINK_TAGS:
                            continue
                        waiting.append(item.path)
                    entries.append((folder, item.name, is_folder, details.st_size,
                                    details.st_mtime, details.st_ctime))
        except OSError:                        # no permission, or the drive was removed
            continue
    file_lists[place] = (time.monotonic(), entries)
    return entries, True


def find_files(query, cancelled):
    """Search. Returns the matching entries, whether they match fully, and whether all was read."""
    places = usual_places() if query["places"] is None else query["places"]
    end_time = time.monotonic() + SEARCH_SECONDS
    with ThreadPoolExecutor() as workers:      # all drives at the same time
        lists = list(workers.map(lambda place: read_place(place, cancelled, end_time), places))
    complete = all(is_complete for _, is_complete in lists)

    full_matches, partly_matches = [], []
    words = query["words"]
    for entries, _ in lists:
        for entry in entries:
            if not fits(entry, query):
                continue
            name = " " + " ".join(re.findall(r"[^\W_]+", entry[1].lower())) + " "
            found = sum(word in name for word in words)
            whole = sum(f" {word} " in name for word in words)
            phrase = " ".join(words) in name
            if found == len(words):
                full_matches.append(((phrase, whole), entry))
            elif found >= len(words) / 2 and whole:
                partly_matches.append(((found, whole), entry))
    matches = full_matches or partly_matches
    date_index = 5 if query["date"] == "created" else 4
    if query["newest"] or query["from"]:
        matches.sort(key=lambda match: match[1][date_index], reverse=True)
    else:
        matches.sort(key=lambda match: (match[0], match[1][4]), reverse=True)
    return [entry for _, entry in matches], bool(full_matches), complete


def correct_search(text, query):
    """Correct words that are in no file name: "presntation" becomes "presentation"."""
    names = Counter()                          # word -> in how many names it is
    for _, entries in list(file_lists.values()):
        for entry in entries:
            names.update(set(re.findall(r"[^\W\d_]{4,}", entry[1].lower())))
    # The most frequent word comes first, and wins if two are equally similar.
    known_words = [*TYPES, *OTHER_TYPE_NAMES, *(name + "s" for name in TYPES),
                   *(word for word, _ in names.most_common())]
    for word in query["words"]:
        similar = None if word in names else spelling.closest(word, known_words)
        if similar:
            text = re.sub(rf"(?<![^\W_]){re.escape(word)}(?![^\W_])", similar, text,
                          flags=re.IGNORECASE)
    return text


def fits(entry, query):
    """Check the type, size and date of an entry."""
    _, name, is_folder, size, modified, created = entry
    if query["folders"]:
        if not is_folder:
            return False
    elif is_folder and (query["types"] or query["from"] or query["newest"]):
        return False
    if query["types"] and file_type(name) not in query["types"] and not query["folders"]:
        # A presentation can also be a PDF or Word file with that word in its name.
        if not ("presentation" in query["type_names"] and "presentation" in name.lower()
                and file_type(name) in SAFE_TYPES):
            return False
    if (query["minimum"] or query["maximum"]) and is_folder:
        return False                           # Windows does not know the size of a folder
    if size < query["minimum"] or query["maximum"] and size > query["maximum"]:
        return False
    if query["from"]:
        dates = {"created": [created], "modified": [modified], "both": [created, modified]}
        return any(query["from"] <= date < query["until"] for date in dates[query["date"]])
    return True


def file_type(name):
    """The ending of a file name, in small letters: "Report.PDF" gives "pdf"."""
    return os.path.splitext(name)[1][1:].lower()


def describe(entry):
    """Two lines about one result: name, size, date and full path."""
    folder, name, is_folder, size, modified, _ = entry
    try:
        date = datetime.fromtimestamp(modified)
        details = f"{date.day} {date:%b %Y}"
    except (OSError, ValueError, OverflowError):
        details = "unknown date"
    return (f"{name}  ({'folder' if is_folder else describe_size(size)}, {details})\n"
            f"     {os.path.join(folder, name)}")


def describe_size(size):
    """Write a number of bytes in KB, MB or GB."""
    for unit, length in (("GB", 1024 ** 3), ("MB", 1024 ** 2)):
        if size >= length:
            return f"{size / length:.1f} {unit}"
    return f"{max(size / 1024, 0.1):.0f} KB" if size >= 1024 else f"{size} bytes"


# ===== UNDERSTANDING NORMAL REQUESTS =========================================

NUMBER_WORDS = {"one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3,
                "four": 4, "fourth": 4, "five": 5, "fifth": 5, "six": 6, "sixth": 6,
                "seven": 7, "seventh": 7, "eight": 8, "eighth": 8}
NUMBER = r"(\d{1,2}|" + "|".join(NUMBER_WORDS) + ")"
RESULT = (rf"(?:the )?(?:(?:number|file|folder|result|option|app)(?: number)? )?{NUMBER}"
          r"(?: (?:one|file|folder|result|option))?")

# Words that show that a request is about files, and not a question for the AI.
ALL_TYPE_NAMES = "|".join(sorted([*TYPES, *OTHER_TYPE_NAMES], key=len, reverse=True))
ABOUT_FILES = re.compile(
    r"\b(files?|folders?|usb|flash drive|downloaded|[a-z] drive|drive [a-z]|"
    r"(?:on|in) (?:my |this |the )?(?:computer|pc|laptop)|"
    rf"(?:in|from|on) (?:my |the )?(?:{'|'.join(PERSONAL_FOLDERS)})|"
    r"\d+ ?(?:kb|mb|gb)|pdfs?|docx?|pptx?|xlsx?|txt|zip|"
    rf"(?:my|latest|newest|recent|meri|mera) (?:\w+ )?(?:{ALL_TYPE_NAMES})s?)\b")
# Requests about the internet, or to change files, which JARVIS cannot do.
NOT_A_SEARCH = re.compile(
    r"\b(wikipedia|google|youtube|internet|online|web|delete|remove|erase|move|rename|copy|"
    r"overwrite|upload|send|mita|mitao|hatao)\b")
MAX_REQUEST_WORDS = 15


def number_from(text):
    """Turn "2", "two" or "the second one" into 2. Returns None for other text."""
    match = re.fullmatch(RESULT, text.lower().strip())
    if not match:
        return None
    return NUMBER_WORDS.get(match[1]) or int(match[1])


def file_command_from_request(text):
    """Turn "find my presentation" or "open the second one" into a command, or None."""
    lower_text = text.lower()
    if len(text.split()) > MAX_REQUEST_WORDS:
        return None
    match = (re.fullmatch(r"open (.+)", lower_text)
             or re.fullmatch(r"(.+) (?:kholo|khol do|khol dein|open karo|open kardo)", lower_text))
    if match and number_from(match[1]):
        return f"/open {number_from(match[1])}"
    if match and folder_from(match[1]):
        return f"/open {match[1]}"
    match = re.fullmatch(rf"show (?:me )?{RESULT} in (?:the |its |file )?(?:folder|explorer)",
                         lower_text)
    if match:
        return f"/show {NUMBER_WORDS.get(match[1]) or int(match[1])}"

    if NOT_A_SEARCH.search(lower_text):
        return None
    match = re.fullmatch(r"(.+) (?:dhoondo|dhundo|dhoond do|dhoond dein|talash karo)", text,
                         flags=re.IGNORECASE)
    if match:
        return f"/find {match[1]}"
    match = re.fullmatch(r"(find|locate|search for|look for|where is|where are|show|list|open)"
                         r"(?: me)? (.+)", text, flags=re.IGNORECASE)
    if not match:
        return None
    is_personal = match[1].lower() in ("find", "locate") and len(text.split()) <= 4 \
        and match[2].lower().startswith("my ")
    if is_personal or ABOUT_FILES.search(match[2].lower()):
        return f"/find {match[2]}"
    return None


# ===== OPENING ===============================================================

def folder_from(text):
    """Turn "my downloads folder" or "d drive" into a path. Returns None for other text."""
    text = re.sub(r"^(?:the |my |mera |meri )+", "", text.lower().strip())
    match = re.fullmatch("(" + "|".join(PERSONAL_FOLDERS) + ")(?: folder)?", text)
    if match:
        return personal_folder(match[1])
    match = re.fullmatch(r"(?:drive ([a-z])|([a-z]) drive|([a-z]):\\?)", text)
    if match:
        drive = (match[1] or match[2] or match[3]).upper() + ":\\"
        return drive if drive in drives(FIXED, REMOVABLE) else None
    if re.fullmatch(r"(?:usb|flash drive|pen drive)(?: drive| stick)?", text):
        return next(iter(drives(REMOVABLE)), None)
    return None


def is_local_path(text):
    """Whether a text is a full path on a drive of this computer, such as D:\\Work."""
    return bool(re.fullmatch(r"[A-Za-z]:(?:[\\/][^:*?\"<>|]*)?", text))


def open_path(path, title):
    """Open a file or folder with the program Windows uses for it. Returns what JARVIS says."""
    path = os.path.normpath(path + "\\" if len(path) == 2 else path)
    name = os.path.basename(path) or path
    if not is_local_path(path) or not os.path.exists(path):
        return f"I cannot find {path}, {title}. It may have been moved or removed."
    if not os.path.isdir(path) and file_type(name) not in SAFE_TYPES:
        kind = file_type(name)
        return (f"For safety, I do not open {'.' + kind if kind else 'such'} files, {title}. "
                "I only open documents, pictures, videos, music and similar files.")
    try:
        os.startfile(path)
    except OSError:
        return f"Windows could not open {name}, {title}. Perhaps no program is installed for it."
    return f"Opening {name}, {title}."


def show_in_explorer(path, title):
    """Open the folder of a file in File Explorer, with the file selected."""
    path = os.path.normpath(path)
    name = os.path.basename(path) or path
    if not is_local_path(path) or not os.path.exists(path):
        return f"I cannot find {path}, {title}. It may have been moved or removed."
    explorer = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")
    try:
        # A path cannot contain quotes, and no command window is involved.
        subprocess.Popen(f'"{explorer}" /select,"{path}"')
    except OSError:
        return f"I could not open File Explorer, {title}."
    return f"Showing {name} in File Explorer, {title}."


# ##############################################################################
# PART 2: INSTALLED PROGRAMS
# ##############################################################################
#     /open chrome            opens any program from the Start menu or the desktop
#     /apps                   lists the programs
#
# Windows itself gives the list of programs in the Start menu, so this also works on
# another computer. JARVIS can only open what is in its list: text from the user is
# compared with the names, and is never run as a command. Command windows, system tools
# and uninstallers need a second "yes", because a misheard word must not open them.


# ===== SETTINGS ==============================================================

# A fixed script. Nothing from the user is ever added to it.
LIST_SCRIPT = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
               "ConvertTo-Json @(Get-StartApps | Select-Object Name, AppID) -Compress")
LIST_TIMEOUT = 30
MAX_CHOICES = 8

# Names people use, and the name in the Start menu.
NICKNAMES = {"vs code": "visual studio code", "vscode": "visual studio code",
             "vlc": "vlc media player", "vlc player": "vlc media player",
             "ms word": "word", "microsoft word": "word", "ms excel": "excel",
             "microsoft excel": "excel", "microsoft powerpoint": "powerpoint",
             "power point": "powerpoint", "cmd": "command prompt",
             "powershell": "windows powershell"}

ASK_FIRST = re.compile(
    r"\b(command prompt|powershell|terminal|bash|cmd|prompt|run|uninstall|remove|reset|recovery|"
    r"registry|migrate|install|setup|defragment|cleanup|firewall|security policy|services|"
    r"component services|computer management|system configuration|task scheduler|"
    r"memory diagnostic|remote desktop|quick assist|iscsi|odbc)\b", re.IGNORECASE)
NOT_A_PROGRAM = re.compile(r"^https?:|\.(url|txt|html?|chm|pdf|rtf)$",
                           re.IGNORECASE)
COMMAND_WINDOWS = re.compile(r"(^|\\)(cmd|powershell|powershell_ise|pwsh|wt|regedit|mmc)\.exe$",
                             re.IGNORECASE)


# ===== THE LIST OF PROGRAMS ==================================================

installed = {}                     # name in small letters -> (name, what Windows opens)
is_loaded = threading.Event()


def load():
    """Ask Windows for the programs in the Start menu. Takes about a second: use a thread."""
    try:
        result = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", LIST_SCRIPT],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=LIST_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for entry in json.loads(result.stdout.decode("utf-8", errors="replace")):
            name, app_id = str(entry["Name"]), str(entry["AppID"])
            if not NOT_A_PROGRAM.search(app_id):
                installed.setdefault(name.lower(), (name, "shell:AppsFolder\\" + app_id))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass                                   # the fixed list in commands.py still works
    add_desktop_shortcuts()
    is_loaded.set()


def add_desktop_shortcuts():
    """Add programs that only have a shortcut on the desktop, such as some games."""
    for desktop in (personal_folder("desktop"),
                    os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop")):
        try:
            shortcuts = os.listdir(desktop) if desktop else []
        except OSError:
            continue
        for shortcut in shortcuts:
            name, ending = os.path.splitext(shortcut)
            name = name.removesuffix(" - Shortcut")
            if ending.lower() in (".lnk", ".url"):
                installed.setdefault(name.lower(), (name, os.path.join(desktop, shortcut)))


def is_sensitive(app):
    """Whether a program can run commands, change Windows or remove something."""
    return bool(ASK_FIRST.search(app[0]) or COMMAND_WINDOWS.search(app[1])
                or app[1].lower().endswith(".msc"))


def find_programs(name):
    """Return the programs that fit a name, as a list of (name, id). The best is first."""
    name = " ".join(name.lower().split())
    name = NICKNAMES.get(name, name)
    if name in installed:
        return [installed[name]]
    words = re.findall(r"\w+", name)
    if not words:
        return []
    matches = [app for key, app in installed.items()
               if set(words) <= set(re.findall(r"\w+", key))]
    # "autocad" means "AutoCAD 2022", not "Export AutoCAD Settings".
    same_start = [app for app in matches if app[0].lower().startswith(name)]
    if len(same_start) == 1:
        return same_start
    return sorted(matches, key=lambda app: len(app[0]))[:MAX_CHOICES]


def similar(name):
    """Programs with a similar name, for typing mistakes and misheard words."""
    name = name.lower().strip()
    names = {}                                 # word -> name of the program
    for key in installed:                      # "crome" should also find "Google Chrome"
        for part in [key] + [word for word in re.findall(r"[^\W\d_]+", key) if len(word) > 3]:
            names.setdefault(part, key)
    found = []
    for part in difflib.get_close_matches(name, names, n=10, cutoff=0.65):
        if installed[names[part]] not in found:
            found.append(installed[names[part]])
    return found[:4]


def is_typing_mistake(name, app):
    """Whether a name is almost right: "crome" or "calculater"."""
    name = name.lower().strip()
    return any(difflib.SequenceMatcher(None, name, word).ratio() >= 0.85
               for word in [app[0].lower(), *re.findall(r"\w+", app[0].lower())])


def open_app(app, title):
    """Open a program from the list, and return what JARVIS says."""
    name, target = app
    if app not in installed.values():
        return f"I can only open programs that are installed, {title}."
    try:
        os.startfile(target)
    except OSError:
        return f"Windows could not open {name}, {title}."
    return f"Opening {name}, {title}."


def easy_names():
    """Names that are easy to say, for voice input: only letters, and at most three words."""
    names = [key for key, app in installed.items()
             if re.fullmatch(r"[a-z]+(?: [a-z]+){0,2}", key) and not is_sensitive(app)]
    return names + ["chrome", "vs code", "vlc", "edge"]


def list_programs(title):
    """/apps: the names of all programs."""
    if not installed:
        return f"I could not read the list of programs, {title}."
    names = sorted((name for name, _ in installed.values()), key=str.lower)
    return (f"I can open these {len(names)} programs, {title}. Example: open chrome\n\n"
            + ", ".join(names))


# ===== UNDERSTANDING NORMAL REQUESTS =========================================

LIST_REQUESTS = re.compile(
    r"(?:tell me |show me )?(?:what|which)(?: else| all)?(?: apps?| applications?| programs?)?"
    r"(?: else)? (?:can|could) (?:you|u) open(?: up)?"
    r"|(?:show |list |tell me )(?:me )?(?:all )?(?:my |the )?(?:installed )?"
    r"(?:apps|applications|programs)")
# "cam you open file explorer" and "ok now open up the chrome" count as well.
OPEN_REQUEST = re.compile(r"(?P<before>(?:[\w']+,? ){0,5}?)(?:open|launch)(?: up)? (?P<name>.+)")
START_REQUEST = re.compile(r"(?:start|run|play) (?P<name>.+)")
OPEN_LAST = re.compile(r"(?P<name>.+?) (?:ko )?(?:open karo|open kar do|open kardo|open kro|kholo|"
                       r"khol do|khol dein|khol|chalao|chala do|open)")
# With these words before "open", it is a question or a story, not a request.
NOT_A_REQUEST = set("how what why when who where which did does do was were is are to not don't "
                    "dont never should i he she they we it the a an if about".split())
EXTRA_START = re.compile(r"^(?:the |my |a |an |app |application |program |software )+")
EXTRA_END = re.compile(r"(?: app| application| program| software| for me| now| right now| please| "
                       r"jarvis| on my (?:pc|computer|laptop)| yaar)+$")
MAX_NAME_WORDS = 6


def wanted_program(text):
    """Find the name in "ok now open the chrome app". Returns (name, whether it said open)."""
    text = " ".join(text.lower().replace("’", "'").split()).strip(" .!?")
    is_roman_urdu = re.search(r" (?:karo|kar do|kardo|kro)$", text)       # "chrome open karo"
    match = None if is_roman_urdu else OPEN_REQUEST.fullmatch(text)
    if match and NOT_A_REQUEST & set(re.findall(r"[\w']+", match["before"])):
        return None, False
    says_open = bool(match)
    match = match or START_REQUEST.fullmatch(text) or OPEN_LAST.fullmatch(text)
    if not match:
        return None, False
    name = EXTRA_START.sub("", EXTRA_END.sub("", match["name"])).strip()
    if not name or len(name.split()) > MAX_NAME_WORDS:
        return None, False
    return name, says_open


def program_command_from_request(text):
    """Turn a request for a known program, or for the list, into a command."""
    if LIST_REQUESTS.fullmatch(" ".join(text.lower().split()).strip(" .!?")):
        return "/apps"
    name, _ = wanted_program(text)
    return f"/open {name}" if name and find_programs(name) else None


def last_resort(text):
    """A request with "open" that nothing else understood.

    JARVIS then says honestly that it does not know the program, and suggests similar names.
    The AI model must not answer this: it says that JARVIS cannot open programs at all.
    """
    name, says_open = wanted_program(text)
    if not name or not says_open or NOT_A_SEARCH.search(name) or name.startswith("source"):
        return None
    return f"/open {name}"


# ##############################################################################
# PART 3: COMPUTER CONTROL
# ##############################################################################
#     /volume 40          set, raise, lower or mute the sound of Windows
#     /media next         press a music key, like the ones on many keyboards
#     /screenshot         save a picture of the screen as a PNG file
#     /lock               lock Windows
#
# Nothing has to be installed: ctypes, a part of Python, calls Windows directly.
# JARVIS can only do the fixed actions in this part.


# ===== VOLUME ================================================================
# Windows offers its volume control as a "COM object": a pointer to a table of
# functions. We call such a function by its position in the table.

VOLUME_STEP = 10

DEVICE_LIST_CLASS = "BCDE0395-E52F-467C-8E3D-C4579291692E"
DEVICE_LIST = "A95664D2-9614-4F35-A746-DE8DB63617E6"
VOLUME_CONTROL = "5CDF2C82-841E-4546-9722-0CF74078229A"
ANY_CONTEXT = 23

RELEASE = 2                        # positions in the tables of functions
GET_DEFAULT_DEVICE = 4
ACTIVATE = 3
SET_VOLUME, GET_VOLUME = 7, 9
SET_MUTE, GET_MUTE = 14, 15


def windows_id(text):
    """Turn an id into the 16 bytes that Windows expects."""
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


def call(com_object, position, *arguments):
    """Call one function of a COM object. Raises OSError if Windows reports a problem."""
    table = ctypes.cast(com_object, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    types = [type(argument) for argument in arguments]
    function = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[position])
    return function(com_object, *arguments)


def pointer_to(value):
    """The address of a value, so that Windows can fill it in."""
    return ctypes.cast(ctypes.byref(value), ctypes.c_void_p)


def with_volume_control(action):
    """Open the volume control of the current speakers, run action(control), and close it."""
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitialize(None)
    ole32.CoCreateInstance.restype = ctypes.HRESULT
    devices, speakers, control = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    try:
        ole32.CoCreateInstance(windows_id(DEVICE_LIST_CLASS), None, ANY_CONTEXT,
                               windows_id(DEVICE_LIST), ctypes.byref(devices))
        call(devices, GET_DEFAULT_DEVICE, ctypes.c_int(0), ctypes.c_int(1), pointer_to(speakers))
        volume_id = windows_id(VOLUME_CONTROL)
        call(speakers, ACTIVATE, pointer_to(volume_id), ctypes.c_int(ANY_CONTEXT),
             ctypes.c_void_p(), pointer_to(control))
        return action(control)
    finally:
        for com_object in (control, speakers, devices):
            if com_object:
                call(com_object, RELEASE)


def read_volume(control):
    """Return the volume in percent, and whether the sound is muted."""
    level, muted = ctypes.c_float(), ctypes.c_int()
    call(control, GET_VOLUME, pointer_to(level))
    call(control, GET_MUTE, pointer_to(muted))
    return round(level.value * 100), bool(muted.value)


def change_volume(text, title):
    """/volume: show or change the volume, and return what JARVIS says."""
    text = text.lower().strip(" %")
    if text and text not in ("up", "down", "mute", "unmute") \
            and not (re.fullmatch(r"\d{1,3}", text) and int(text) <= 100):
        return "Give me a number from 0 to 100, or: up, down, mute, unmute. Example: /volume 40"

    def action(control):
        volume, muted = read_volume(control)
        if text in ("mute", "unmute"):
            call(control, SET_MUTE, ctypes.c_int(text == "mute"), ctypes.c_void_p())
        elif text:
            new_volume = {"up": volume + VOLUME_STEP, "down": volume - VOLUME_STEP}.get(text)
            new_volume = int(text) if new_volume is None else min(max(new_volume, 0), 100)
            call(control, SET_VOLUME, ctypes.c_float(new_volume / 100), ctypes.c_void_p())
            call(control, SET_MUTE, ctypes.c_int(0), ctypes.c_void_p())
        return read_volume(control)            # what Windows really uses now

    try:
        volume, muted = with_volume_control(action)
    except (OSError, AttributeError):
        return f"I cannot reach the sound settings, {title}. Is a speaker connected?"
    if muted:
        return f"The sound is muted, {title}."
    return f"The volume is at {volume} percent, {title}."


# ===== KEYS AND LOCK =========================================================

MEDIA_KEYS = {"play": 0xB3, "pause": 0xB3, "next": 0xB0, "previous": 0xB1}
KEY_UP = 2


def press_media_key(name, title):
    """/media: the program that plays the music reacts to these keys."""
    key = MEDIA_KEYS.get(name.lower())
    if key is None:
        return f"I know these music keys, {title}: {', '.join(MEDIA_KEYS)}. Example: /media next"
    try:
        ctypes.windll.user32.keybd_event(key, 0, 0, 0)
        ctypes.windll.user32.keybd_event(key, 0, KEY_UP, 0)
    except (OSError, AttributeError):
        return f"I could not press that key, {title}."
    action = "play or pause" if key == MEDIA_KEYS["play"] else name.lower()
    return f"I pressed the {action} key, {title}."


def lock_windows(title):
    """/lock: show the Windows lock screen. Programs keep running."""
    try:
        worked = ctypes.windll.user32.LockWorkStation()
    except (OSError, AttributeError):
        worked = False
    return f"Locking the computer, {title}." if worked else f"I could not lock Windows, {title}."


# ===== SCREENSHOT ============================================================

SCREEN_AREA = (76, 77, 78, 79)     # Windows' numbers for left, top, width and height
COPY_PIXELS = 0x00CC0020


def save_screenshot(folder, title):
    """/screenshot: save a picture of all screens, and return what JARVIS says."""
    path = folder / f"Screenshot {datetime.now():%Y-%m-%d %H-%M-%S}.png"
    temporary_path = path.with_name(path.name + ".tmp")
    try:
        width, height, pixels = copy_screen()
        folder.mkdir(parents=True, exist_ok=True)
        temporary_path.write_bytes(make_png(width, height, pixels))
        os.replace(temporary_path, path)
    except (OSError, AttributeError):
        return f"I could not save a screenshot, {title}."
    return (f"**Screenshot saved, {title}.**\n\nFile: data/{folder.name}/{path.name}\n"
            "To see it, type: /open screenshots")


def copy_screen():
    """Return the width, the height and the pixels (4 bytes each: blue, green, red, unused)."""
    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    handle, number = ctypes.c_void_p, ctypes.c_int
    # Handles are 64-bit numbers, so ctypes must know the types of these functions.
    user32.GetDC.restype = gdi32.CreateCompatibleDC.restype = handle
    gdi32.CreateCompatibleBitmap.restype = gdi32.SelectObject.restype = handle
    user32.GetDC.argtypes = gdi32.CreateCompatibleDC.argtypes = [handle]
    user32.ReleaseDC.argtypes = gdi32.SelectObject.argtypes = [handle, handle]
    gdi32.DeleteObject.argtypes = gdi32.DeleteDC.argtypes = [handle]
    gdi32.CreateCompatibleBitmap.argtypes = [handle, number, number]
    gdi32.BitBlt.argtypes = [handle, number, number, number, number, handle, number, number,
                             ctypes.c_uint]
    gdi32.GetDIBits.argtypes = [handle, handle, ctypes.c_uint, ctypes.c_uint, handle, handle,
                                ctypes.c_uint]

    left, top, width, height = (user32.GetSystemMetrics(item) for item in SCREEN_AREA)
    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(screen)
    picture = gdi32.CreateCompatibleBitmap(screen, width, height)
    try:
        old_picture = gdi32.SelectObject(memory, picture)
        copied = gdi32.BitBlt(memory, 0, 0, width, height, screen, left, top, COPY_PIXELS)
        gdi32.SelectObject(memory, old_picture)
        # Describes the wanted format: 32 bits per pixel. A negative height means top first.
        layout = ctypes.create_string_buffer(
            struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0))
        pixels = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(memory, picture, 0, height, pixels, layout, 0)
        if not copied or lines != height:
            raise OSError("Windows did not copy the screen")
        return width, height, pixels.raw
    finally:
        gdi32.DeleteObject(picture)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, screen)


def make_png(width, height, pixels):
    """Turn the pixels into the contents of a PNG file."""
    colours = bytearray(width * height * 3)
    colours[0::3], colours[1::3], colours[2::3] = pixels[2::4], pixels[1::4], pixels[0::4]
    row = width * 3
    # In a PNG file, every row starts with a byte for its filter. 0 means none.
    rows = b"".join(b"\0" + colours[start:start + row] for start in range(0, len(colours), row))

    def part(name, content):
        checksum = zlib.crc32(name + content)
        return struct.pack(">I", len(content)) + name + content + struct.pack(">I", checksum)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)     # 8 bits, red green blue
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", header)
            + part(b"IDAT", zlib.compress(rows, 4)) + part(b"IEND", b""))
