# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
The assistant: everything JARVIS does, without the window
=========================================================

All AI answers come from Ollama, which runs on this computer. The class Assistant
has one function for every command.

    1.  Settings
    2.  Extension point     understanding questions
    3.  Saving files        safe loading and saving of JSON files
    4.  Messages and notes  choosing what the AI model gets to see
    5.  Calculator
    6.  Ollama              talking to the local AI model
    7.  Hardware readings   CPU, RAM, disk and GPU
    8.  Assistant           commands, memory and AI requests

Important rule: background threads never touch the window. They put events in a
queue, and interface.py empties that queue about 30 times per second.
"""

import ast
import ctypes
import json
import math
import operator
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests

from jarvis import commands, computer, internet, spelling, video, voice


# ===== 1. SETTINGS ===========================================================

if getattr(sys, "frozen", False):            # True when packaged as an .exe file
    PROJECT_FOLDER = Path(sys.executable).resolve().parent
else:
    # This file is in the folder "jarvis", and "data" is next to that folder.
    PROJECT_FOLDER = Path(__file__).resolve().parent.parent
DATA_FOLDER = PROJECT_FOLDER / "data"

MODEL = "qwen2.5:3b"
# Same as "localhost", but Windows tries IPv6 first for that name, which adds
# about 2 seconds to every request because Ollama listens on IPv4.
# JARVIS_OLLAMA_PORT is only needed when Ollama runs on another port than the usual one.
OLLAMA_PORT = os.environ.get("JARVIS_OLLAMA_PORT", "")
OLLAMA_URL = f"http://127.0.0.1:{OLLAMA_PORT if OLLAMA_PORT.isdigit() else 11434}"
CONNECT_TIMEOUT = 6                # seconds to reach Ollama
RESPONSE_TIMEOUT = 180             # seconds of silence allowed while waiting
KEEP_MODEL_LOADED = "30m"

CONTEXT_TOKENS = 8192              # model window: instructions + chat + reply
REPLY_TOKENS = 2048                # part of the window reserved for the reply
# Sent with every request. Different values would make Ollama reload the model.
MODEL_OPTIONS = {"num_ctx": CONTEXT_TOKENS, "num_predict": REPLY_TOKENS}

RECENT_MESSAGES_SENT = 12          # recent messages the model gets to see
NOTE_CHARACTERS_SENT = 2500        # maximum length of all notes sent to the model
MAX_INPUT_CHARACTERS = 6000
MAX_NOTE_CHARACTERS = 500
MAX_TASKS = 100                    # length of the to-do list
MESSAGES_SHOWN_AT_START = 60

SHOW_BOOT_SCREEN = True
DEFAULT_TITLE = "boss"             # how JARVIS addresses the user; /callme changes it


# ===== 2. EXTENSION POINT: UNDERSTANDING QUESTIONS ===========================
# Voice input and spoken replies are in voice.py.

def find_command_for(text, video_is_open=False):
    """Turn a normal question into a command. None means: ask the AI model.

    Now: "Lahore ka mausam?" becomes "/weather Lahore". Later, the trained intent
    classifier can be added here to recognise more commands. Typing mistakes are
    corrected in spelling.py.
    """
    def understand(sentence):
        return (video.command_from_request(sentence, video_is_open)
                or commands.command_from_question(sentence))

    command = spelling.first_command(text, understand)
    if command and commands.is_misspelled_chat(command):
        return None
    return (command or computer.last_resort(text)
            or computer.last_resort(spelling.correct(text)))


# ===== 3. SAVING FILES =======================================================

class JarvisError(Exception):
    """A problem whose message can be shown directly to the user."""


class JsonFile:
    """A list stored in a JSON file. Missing and damaged files are handled."""

    def __init__(self, path):
        self.path = path
        self.warning = None             # set when loading had a problem
        self.can_write = True
        self.last_save_worked = None    # None means nothing was saved yet

    def load(self, clean_entry):
        """Read the list. clean_entry repairs one entry, or returns None to reject it."""
        try:
            entries = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if not isinstance(entries, list):
                raise ValueError("not a list")
        except FileNotFoundError:
            return []
        except OSError as error:
            # The data may be fine but locked, so it must never be overwritten.
            self.can_write = False
            self.warning = (f"{self.path.name} could not be read ({error.strerror}). "
                            "Changes to it will not be saved in this session.")
            return []
        except (ValueError, RecursionError):
            self.back_up_damaged_file()
            return []

        cleaned_entries = [clean_entry(entry) for entry in entries]
        good_entries = [entry for entry in cleaned_entries if entry is not None]
        if len(good_entries) != len(entries):
            self.back_up_damaged_file()
        return good_entries

    def save(self, entries):
        """Write a temporary file, then swap it in, so a crash cannot damage the data."""
        if not self.can_write:
            raise JarvisError(f"{self.path.name} is not available for writing.")
        temporary_path = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(temporary_path, "w", encoding="utf-8") as file:
                json.dump(entries, file, indent=2, ensure_ascii=False)
                file.flush()
                os.fsync(file.fileno())        # make sure it really is on the disk
            os.replace(temporary_path, self.path)
            self.last_save_worked = True
        except (OSError, ValueError) as error:
            self.last_save_worked = False
            raise JarvisError(f"Could not save {self.path.name}: {error}") from error

    def back_up_damaged_file(self):
        """Keep a copy of a damaged file. Without a copy, it is never overwritten."""
        time_text = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = self.path.with_name(f"{self.path.stem}.damaged-{time_text}.json")
        try:
            shutil.copy2(self.path, backup_path)
            self.warning = (f"{self.path.name} contained invalid data. "
                            f"The original was kept as {backup_path.name}.")
        except OSError:
            self.can_write = False
            self.warning = (f"{self.path.name} contains invalid data and could not be "
                            "backed up, so it will not be overwritten.")


# ===== 4. MESSAGES AND NOTES =================================================

def current_timestamp():
    """The time now, in the format used in the data files."""
    return datetime.now().isoformat(timespec="seconds")


def short_time(timestamp):
    """Turn a saved timestamp into hours and minutes."""
    try:
        return datetime.fromisoformat(timestamp).strftime("%H:%M")
    except (TypeError, ValueError):
        return "--:--"


def clean_message(entry):
    """Check one message from history.json. Returns None if it is not usable."""
    if not isinstance(entry, dict) or entry.get("role") not in ("user", "assistant"):
        return None
    if not isinstance(entry.get("content"), str):
        return None
    timestamp = entry.get("timestamp")
    message = {"role": entry["role"], "content": entry["content"],
               "timestamp": timestamp if isinstance(timestamp, str) else ""}
    if entry.get("kind") == "command":
        message["kind"] = "command"
    return message


def clean_note(entry):
    """Check one note from memory.json. Returns None if it is not usable."""
    if isinstance(entry, str):                 # format used by the first version
        entry = {"text": entry}
    if not isinstance(entry, dict) or not isinstance(entry.get("text"), str) \
            or not entry["text"].strip():
        return None
    created = entry.get("created")
    return {"text": entry["text"].strip(), "created": created if isinstance(created, str) else ""}


def clean_setting(entry):
    """Check one setting from settings.json. Returns None if it is not usable."""
    if isinstance(entry, dict) and isinstance(entry.get("name"), str) \
            and isinstance(entry.get("value"), str):
        return {"name": entry["name"], "value": entry["value"]}
    return None


def part_of_day():
    """The word for a greeting: morning, afternoon or evening."""
    hour = datetime.now().hour
    if 5 <= hour < 12:
        return "morning"
    return "afternoon" if 12 <= hour < 18 else "evening"


def estimate_tokens(text):
    """Cautious estimate of how many model tokens a text needs.

    Measured with qwen2.5:3b, English needs about 1 token per 6 letters, but
    digits, symbols and other scripts such as Urdu need up to 1 per character.
    Estimating high is safe: slightly less old conversation is sent.
    """
    letters = len(re.findall(r"[A-Za-z]", text))
    other_characters = len(text) - letters
    return letters // 3 + other_characters + 8       # 8 for the message formatting


def choose_recent_messages(messages, maximum_tokens):
    """Pick the newest chat messages that fit in the model's window.

    Commands are left out because the app answers those itself, and so are
    questions that never got an answer (for example because Ollama was offline).
    """
    chat = [message for message in messages if message.get("kind") != "command"]
    answered = []
    for index, message in enumerate(chat):
        next_role = chat[index + 1]["role"] if index + 1 < len(chat) else None
        if message["role"] == "user" and next_role == "user":
            continue
        answered.append(message)

    chosen = []
    used_tokens = 0
    for message in reversed(answered[-RECENT_MESSAGES_SENT:]):       # newest first
        used_tokens += estimate_tokens(message["content"])
        if chosen and used_tokens > maximum_tokens:
            break
        chosen.append({"role": message["role"], "content": message["content"]})
    chosen.reverse()
    return chosen


def choose_relevant_notes(notes, question):
    """All notes if they fit, otherwise those sharing the most words with the question."""
    texts = [note["text"] for note in notes]
    if sum(len(text) for text in texts) <= NOTE_CHARACTERS_SENT:
        return texts

    question_words = set(re.findall(r"\w{3,}", question.lower()))
    ranking = []
    for index, text in enumerate(texts):
        shared_words = question_words & set(re.findall(r"\w{3,}", text.lower()))
        ranking.append((len(shared_words), index))
    ranking.sort(reverse=True)                 # best match first, then newest first

    chosen = []
    used_characters = 0
    for _, index in ranking:
        if used_characters + len(texts[index]) <= NOTE_CHARACTERS_SENT:
            chosen.append(index)
            used_characters += len(texts[index])
    return [texts[index] for index in sorted(chosen)]


# ===== 5. CALCULATOR =========================================================
# The expression is turned into a tree with ast.parse, which does not run it.
# Only what is listed here is then calculated. eval() is never used.

MAX_EXPRESSION_LENGTH = 200
MAX_RESULT_DIGITS = 100
MAX_ROUNDING_DIGITS = 50


def round_number(value, digits=0):
    """round() with a limit, because huge digit counts are extremely slow."""
    if digits != int(digits) or abs(digits) > MAX_ROUNDING_DIGITS:
        raise ValueError("digits")
    return round(value, int(digits))


OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.Pow: operator.pow,
}
SIGNS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
MATH_FUNCTIONS = {
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "log": math.log10, "ln": math.log, "abs": abs, "round": round_number,
    "radians": math.radians, "degrees": math.degrees,
}
MATH_CONSTANTS = {"pi": math.pi, "e": math.e}


def calculate(expression):
    """Work out an expression and return the result as text."""
    expression = expression.strip()
    for symbol, replacement in (("^", "**"), ("×", "*"), ("÷", "/"), ("−", "-")):
        expression = expression.replace(symbol, replacement)
    if not expression:
        raise JarvisError("Please enter an expression, for example: /calc 25*4")
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise JarvisError("That expression is too long.")
    try:
        result = calculate_part(ast.parse(expression, mode="eval").body)
    except ZeroDivisionError:
        raise JarvisError("Division by zero is undefined.") from None
    except SyntaxError:
        raise JarvisError("That is not a valid expression.") from None
    except (OverflowError, RecursionError, MemoryError):
        raise JarvisError("That calculation is too large.") from None
    except (TypeError, ValueError):
        raise JarvisError("That calculation is not mathematically valid.") from None

    if isinstance(result, int):
        return str(result)
    if result.is_integer() and abs(result) < 1e15:
        return str(int(result))
    return f"{result:.12g}"


def calculate_part(node):
    """Calculate one part of the tree. Parts inside it are calculated first."""
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return check_size(node.value)

    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        left = calculate_part(node.left)
        right = calculate_part(node.right)
        if isinstance(node.op, ast.Pow) and left:
            # Reject huge powers before Python spends time on them.
            if abs(right * math.log10(abs(left))) > MAX_RESULT_DIGITS:
                raise JarvisError("That power is too large.")
        return check_size(OPERATORS[type(node.op)](left, right))

    if isinstance(node, ast.UnaryOp) and type(node.op) in SIGNS:
        return SIGNS[type(node.op)](calculate_part(node.operand))

    if isinstance(node, ast.Name) and node.id.lower() in MATH_CONSTANTS:
        return MATH_CONSTANTS[node.id.lower()]

    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        function = MATH_FUNCTIONS.get(node.func.id.lower())
        if function:
            values = [calculate_part(argument) for argument in node.args]
            return check_size(function(*values))

    raise JarvisError("Only numbers, + - * / // % ^ ( ), pi, e and the functions "
                      + ", ".join(MATH_FUNCTIONS) + " are supported.")


def check_size(value):
    """Reject results that are not real numbers or are too large."""
    if isinstance(value, complex):
        raise JarvisError("The result is not a real number.")
    if isinstance(value, float) and not math.isfinite(value):
        raise OverflowError
    if abs(value) > 10 ** MAX_RESULT_DIGITS:
        raise OverflowError
    return value


# ===== 6. OLLAMA =============================================================

def open_session():
    """Create a connection helper that ignores system proxies."""
    session = requests.Session()
    session.trust_env = False
    return session


def stream_reply(messages, cancelled, statistics):
    """Send the messages to the model and yield the reply piece by piece.

    `cancelled` is a threading.Event that stops the reply. The dictionary
    `statistics` is filled in along the way.
    """
    request = {"model": MODEL, "messages": messages, "stream": True,
               "keep_alive": KEEP_MODEL_LOADED, "options": MODEL_OPTIONS}
    start_time = time.perf_counter()
    try:
        with open_session() as session, session.post(
                f"{OLLAMA_URL}/api/chat", json=request, stream=True,
                timeout=(CONNECT_TIMEOUT, RESPONSE_TIMEOUT)) as response:
            if response.status_code != 200:
                raise JarvisError(describe_http_error(response))
            finished = False
            for line in response.iter_lines():       # one line of JSON per piece
                if cancelled.is_set():
                    return
                if not line:
                    continue
                data = json.loads(line)
                if data.get("error"):
                    raise JarvisError(f"The model reported an error: {data['error']}")
                piece = (data.get("message") or {}).get("content") or ""
                if piece:
                    if "first_word_seconds" not in statistics:
                        statistics["first_word_seconds"] = time.perf_counter() - start_time
                    yield piece
                if data.get("done"):
                    finished = True
                    statistics["cut_short"] = data.get("done_reason") == "length"
                    nanoseconds = data.get("eval_duration") or 0
                    if nanoseconds:
                        tokens = data.get("eval_count") or 0
                        statistics["tokens_per_second"] = tokens / (nanoseconds / 1e9)
            if not finished:
                raise JarvisError("Ollama stopped before the answer was complete.")
    except requests.exceptions.ConnectTimeout:
        raise JarvisError("Ollama did not accept the connection in time.") from None
    except requests.exceptions.Timeout:
        raise JarvisError("The model took too long to respond. Please try again.") from None
    except requests.exceptions.ChunkedEncodingError:
        raise JarvisError("The connection to Ollama was lost during the answer.") from None
    except requests.exceptions.ConnectionError:
        raise JarvisError("I cannot reach Ollama. Open the Ollama application (or run "
                          "'ollama serve' in a terminal), then send your message again.") from None
    except requests.exceptions.RequestException as error:
        raise JarvisError(f"Communication with Ollama failed: {error}") from error
    except (ValueError, AttributeError, TypeError):
        raise JarvisError("Ollama sent a reply that could not be understood.") from None


def describe_http_error(response):
    """Explain an error answer from Ollama in plain words."""
    if response.status_code == 404:
        return f"The model '{MODEL}' is not installed. Install it with: ollama pull {MODEL}"
    try:
        detail = response.json().get("error", "")
    except (ValueError, AttributeError):
        detail = ""
    return f"Ollama returned error {response.status_code}. {detail}".strip()


def read_ollama_status():
    """Check the server, and whether the model is installed and loaded."""
    answers = {}
    try:
        with open_session() as session:
            for name in ("tags", "ps", "version"):
                response = session.get(f"{OLLAMA_URL}/api/{name}", timeout=CONNECT_TIMEOUT)
                response.raise_for_status()
                answers[name] = response.json()
        installed_models = [model.get("name") for model in answers["tags"].get("models") or []]
        loaded_models = [model for model in answers["ps"].get("models") or []
                         if model.get("name") == MODEL]
        version = str(answers["version"].get("version", ""))
    except (requests.exceptions.RequestException, ValueError, AttributeError):
        return {"online": False, "ready": False}

    status = {"online": True, "ready": MODEL in installed_models,
              "loaded": bool(loaded_models), "version": version, "gpu_share": 0, "gpu_memory_gb": 0}
    if loaded_models:
        total_size = loaded_models[0].get("size") or 0
        gpu_size = loaded_models[0].get("size_vram") or 0
        status["gpu_share"] = gpu_size / total_size if total_size else 0
        status["gpu_memory_gb"] = gpu_size / 1024 ** 3
    return status


def load_model_early():
    """Load the model before the first question, so that is answered quickly."""
    request = {"model": MODEL, "messages": [], "stream": False,
               "keep_alive": KEEP_MODEL_LOADED, "options": MODEL_OPTIONS}
    try:
        with open_session() as session:
            session.post(f"{OLLAMA_URL}/api/chat", json=request,
                         timeout=(CONNECT_TIMEOUT, RESPONSE_TIMEOUT))
    except requests.exceptions.RequestException:
        pass                                   # real errors appear when chatting


# ===== 7. HARDWARE READINGS ==================================================
# Each function adds its values to the `reading` dictionary. A value that is not
# available is left out and shown as N/A, never as an invented number.

previous_cpu_times = {}                # CPU load is the change since the last reading


class MemoryStatus(ctypes.Structure):
    """The memory layout Windows uses to report RAM usage."""
    _fields_ = [("length", ctypes.c_ulong), ("percent_used", ctypes.c_ulong)] + [
        (name, ctypes.c_ulonglong) for name in (
            "total_ram", "available_ram", "total_page", "available_page",
            "total_virtual", "available_virtual", "available_extended")]


def read_cpu(reading):
    """CPU load, from the Windows counters for idle and total time."""
    idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
    if not ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return
    total = kernel.value + user.value          # Windows counts idle time as kernel time
    if previous_cpu_times:
        idle_change = idle.value - previous_cpu_times["idle"]
        total_change = total - previous_cpu_times["total"]
        if total_change > 0:
            reading["cpu_percent"] = max(0.0, 100 * (1 - idle_change / total_change))
    previous_cpu_times.update(idle=idle.value, total=total)


def read_ram(reading):
    """Used and total RAM."""
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        reading["ram_percent"] = status.percent_used
        reading["ram_total_gb"] = status.total_ram / 1024 ** 3
        reading["ram_used_gb"] = (status.total_ram - status.available_ram) / 1024 ** 3


def read_disk(reading):
    """Space on the drive that contains JARVIS."""
    usage = shutil.disk_usage(PROJECT_FOLDER)
    reading["disk_percent"] = 100 * usage.used / usage.total
    reading["disk_free_gb"] = usage.free / 1024 ** 3


def read_gpu(reading):
    """NVIDIA GPU load, temperature and memory, using NVIDIA's own tool."""
    program = Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
    if not program.is_file():
        program = shutil.which("nvidia-smi")
        if not program:
            return
    result = subprocess.run(
        [str(program), "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
         "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=5, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    name, load, temperature, used, total = result.stdout.splitlines()[0].rsplit(",", 4)
    reading["gpu_name"] = name.replace("NVIDIA", "").replace("GeForce", "").strip()
    reading["vram_used_gb"] = float(used) / 1024
    reading["vram_total_gb"] = float(total) / 1024
    if float(total) > 0:
        reading["vram_percent"] = 100 * float(used) / float(total)
    reading["gpu_percent"] = float(load)
    reading["gpu_temperature"] = float(temperature)


def read_battery(reading):
    """Battery charge. A desktop computer has no battery."""
    status = (ctypes.c_ubyte * 12)()           # on mains power, charging, percent, ...
    if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)) and status[2] <= 100 \
            and not status[1] & 128:           # 128 means: no battery
        reading["battery_percent"] = status[2]
        reading["on_mains_power"] = status[0] == 1


def read_hardware():
    """Collect all readings. A part that fails is skipped."""
    reading = {}
    for read_part in (read_cpu, read_ram, read_disk, read_gpu, read_battery):
        try:
            read_part(reading)
        except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
            continue
    return reading


# ===== 8. ASSISTANT ==========================================================

class Assistant:
    """Everything JARVIS knows and does, without any interface code."""

    def __init__(self):
        self.events = queue.Queue()            # results from the background threads
        self.closing = threading.Event()
        self.request_number = 0
        self.cancel_event = None               # set while a reply is being generated

        self.message_file = JsonFile(DATA_FOLDER / "history.json")
        self.note_file = JsonFile(DATA_FOLDER / "memory.json")
        self.messages = self.message_file.load(clean_message)
        self.notes = self.note_file.load(clean_note)
        self.setting_file = JsonFile(DATA_FOLDER / "settings.json")
        self.settings = {setting["name"]: setting["value"]
                         for setting in self.setting_file.load(clean_setting)}
        self.task_file = JsonFile(DATA_FOLDER / "todo.json")
        self.tasks = self.task_file.load(clean_note)     # same form as notes
        self.timers = commands.Timers()
        commands.OPENABLE["screenshots"] = ("your screenshots", str(DATA_FOLDER / "screenshots"))
        self.results = []                      # for "/open 2": ("file", "app" or "web", value)
        self.player = video.Player()
        self.hardware = {}                     # the latest readings, for /status
        self.ai_is_ready = False

        # To add a skill: write a method that returns text, and list it here. If it
        # uses the internet, also add its name to slow_commands.
        self.commands = {
            "/remember": ("/remember [text]", "save a personal note", self.remember),
            "/notes": ("/notes", "show saved notes", self.show_notes),
            "/forget": ("/forget [number]", "delete a note", self.forget),
            "/time": ("/time", "current time", self.tell_time),
            "/date": ("/date", "current date", self.tell_date),
            "/calc": ("/calc [expression]", "calculator", self.calculate),
            "/weather": ("/weather [city]", "current weather and 7-day forecast",
                         self.tell_weather),
            "/news": ("/news [topic]", "latest headlines", self.tell_news),
            "/wiki": ("/wiki [topic]", "short summary from Wikipedia", self.tell_topic),
            "/briefing": ("/briefing [city]", "date, weather, headlines and system status",
                          self.tell_briefing),
            "/status": ("/status", "system report", self.tell_status),
            "/timer": ("/timer [time] [text]", "timer or reminder; /timer stop cancels",
                       lambda text: self.timers.answer(text, self.title())),
            "/todo": ("/todo [task]", "to-do list; /todo done [number] removes a task",
                      self.change_tasks),
            "/volume": ("/volume [0-100]", "sound volume, also: up, down, mute, unmute",
                        lambda text: computer.change_volume(text, self.title())),
            "/media": ("/media [key]", "music keys: play, pause, next, previous",
                       lambda text: computer.press_media_key(text, self.title())),
            "/screenshot": ("/screenshot", "save a picture of the screen, without this window",
                            self.take_screenshot),
            "/lock": ("/lock", "lock Windows", lambda text: computer.lock_windows(self.title())),
            "/open": ("/open [name]", "open a program, website or folder, or a result number",
                      self.open_something),
            "/apps": ("/apps", "list all programs that I can open",
                      lambda text: computer.list_programs(self.title())),
            "/find": ("/find [words]", "find files and folders by name, type, size or date",
                      self.find_files),
            "/show": ("/show [number]", "show a found file in File Explorer", self.show_result),
            "/search": ("/search [text]", "search Google in the browser",
                        lambda text: commands.search_in_browser("Google", text, self.title())),
            "/web": ("/web [text]", "search Wikipedia, news and Stack Overflow, shown here",
                     self.search_web),
            "/play": ("/play [text]", "search YouTube in the browser",
                      lambda text: commands.search_in_browser("YouTube", text, self.title())),
            "/video": ("/video [name]", "play a video; also: pause, resume, stop, forward 30, "
                       "back 10, fullscreen, volume 50", self.play_video),
            "/callme": ("/callme [name]", "choose how I address you", self.change_title),
            "/help": ("/help", "list all commands", self.show_help),
        }
        # These run in a background thread.
        self.slow_commands = ("/weather", "/news", "/wiki", "/briefing", "/screenshot",
                              "/find", "/open", "/show", "/web")

    # --- messages and storage ---

    def add_message(self, role, content, kind="chat"):
        """Add a message to the conversation and save it."""
        message = {"role": role, "content": content, "timestamp": current_timestamp()}
        if kind == "command":
            message["kind"] = "command"
        self.messages.append(message)
        self.message_file.save(self.messages)

    def clear_messages(self):
        """Delete the conversation. Notes are in another file and are kept."""
        self.message_file.save([])
        self.messages.clear()

    def storage_state(self):
        """READY (nothing saved yet), SAVED or SAVE FAILED, for both files together."""
        files = (self.message_file, self.note_file)
        if any(not file.can_write or file.last_save_worked is False for file in files):
            return "SAVE FAILED"
        return "SAVED" if any(file.last_save_worked for file in files) else "READY"

    # --- commands: each one receives the text after its name ---

    def find_command(self, text):
        """Return the command in a text, or None if the AI model should answer."""
        # Matches "/word" and "/word ...", but not a path such as "/etc/hosts".
        if re.match(r"/\w*(\s|$)", text):
            return self.correct_command_name(text)
        return find_command_for(text, self.player.is_open)

    def correct_command_name(self, text):
        """Turn "/wether Lahore" into "/weather Lahore"."""
        name, space, rest = text.partition(" ")
        similar = None if name.lower() in self.commands else self.similar_command(name)
        # These two must be typed correctly: one deletes a note, the other locks Windows.
        if similar is None or similar in ("/forget", "/lock"):
            return text
        return similar + space + rest

    def similar_command(self, name):
        """The command that was probably meant, or None."""
        similar = spelling.closest(name[1:], [command[1:] for command in self.commands])
        return "/" + similar if similar else None

    def run_command(self, text):
        """Run a command and return the answer."""
        name, *rest = text.split(maxsplit=1)
        if name.lower() not in self.commands:
            similar = self.similar_command(name)
            question = f" Did you mean {similar}?" if similar else ""
            return f"Unknown command: {name}{question}\nType /help to see what is available."
        _, _, function = self.commands[name.lower()]
        try:
            return function(rest[0].strip() if rest else "")
        except JarvisError as error:
            return f"Storage error. {error}"

    def remember(self, text):
        """/remember: save a note."""
        if not text:
            return "Tell me what to remember. Example: /remember My exam is on Monday"
        if len(text) > MAX_NOTE_CHARACTERS:
            return f"Notes can be up to {MAX_NOTE_CHARACTERS} characters. That one has {len(text)}."
        new_notes = self.notes + [{"text": text, "created": current_timestamp()}]
        self.note_file.save(new_notes)         # if this fails, self.notes stays unchanged
        self.notes = new_notes
        return f"Saved to personal memory as note {len(self.notes)}:\n{text}"

    def show_notes(self, _):
        """/notes: list all notes."""
        if not self.notes:
            return "Personal memory is empty. Use /remember [text] to save a note."
        lines = ["Your saved notes:"]
        for number, note in enumerate(self.notes, start=1):
            lines.append(f"{number}. {note['text']}")
        return "\n".join(lines)

    def forget(self, text):
        """/forget: delete the note with this number."""
        try:
            number = int(text)
        except ValueError:
            return "Give me a note number. Example: /forget 1  (use /notes to see the numbers)"
        if not self.notes:
            return f"Note {number} does not exist. Personal memory is empty."
        if not 1 <= number <= len(self.notes):
            return f"Note {number} does not exist. You have notes 1 to {len(self.notes)}."
        new_notes = self.notes.copy()
        removed_note = new_notes.pop(number - 1)
        self.note_file.save(new_notes)
        self.notes = new_notes
        return f"Removed from personal memory:\n{removed_note['text']}"

    def tell_time(self, _):
        """/time: the current time."""
        return "The current time is " + datetime.now().strftime("%I:%M:%S %p").lstrip("0") + "."

    def tell_date(self, _):
        """/date: the current date."""
        now = datetime.now()
        return f"Today is {now:%A}, {now.day} {now:%B %Y}."

    def calculate(self, expression):
        """/calc: work out an expression."""
        try:
            return f"{expression} = {calculate(expression)}"
        except JarvisError as error:
            return f"Calculator: {error}"

    def tell_weather(self, city):
        """/weather: slow, because it uses the internet."""
        return internet.describe_weather(city, DATA_FOLDER / "weather.json")

    def tell_news(self, topic):
        """/news: slow, because it uses the internet."""
        return internet.describe_news(topic, DATA_FOLDER / "news.json")

    def tell_topic(self, topic):
        """/wiki: slow, because it uses the internet."""
        return internet.describe_topic(topic, DATA_FOLDER / "wiki.json")

    def title(self):
        """How JARVIS addresses the user."""
        return self.settings.get("title", DEFAULT_TITLE)

    def save_setting(self, name, value):
        """Change a setting. If saving fails, the old value stays."""
        new_settings = {**self.settings, name: value}
        self.setting_file.save([{"name": key, "value": new_settings[key]} for key in new_settings])
        self.settings = new_settings

    def change_title(self, name):
        """/callme: choose how JARVIS addresses the user."""
        if not re.fullmatch(r"[^\W\d_][\w .'-]{0,29}", name):
            return "Tell me what to call you, in up to 30 letters. Example: /callme captain"
        self.save_setting("title", name)
        return f"As you wish. I will call you {name}."

    def change_tasks(self, text):
        """/todo: show the to-do list, add a task, or remove a finished one."""
        if not text:
            if not self.tasks:
                return f"Your to-do list is empty, {self.title()}. Example: /todo buy milk"
            return "\n".join(["Your to-do list:"] + [
                f"{number}. {task['text']}" for number, task in enumerate(self.tasks, start=1)])

        done = re.fullmatch(r"done(?: (\d{1,3}))?", text, flags=re.IGNORECASE)
        if done:
            number = int(done[1] or 0)
            if not 1 <= number <= len(self.tasks):
                return "Give me the number of a task on your list. Example: /todo done 1"
            new_tasks = self.tasks.copy()
            finished_task = new_tasks.pop(number - 1)
            answer = f"Well done, {self.title()}. Finished: {finished_task['text']}"
        else:
            if len(text) > MAX_NOTE_CHARACTERS or len(self.tasks) >= MAX_TASKS:
                return (f"A task can have up to {MAX_NOTE_CHARACTERS} characters, and the list "
                        f"up to {MAX_TASKS} tasks.")
            new_tasks = self.tasks + [{"text": text, "created": current_timestamp()}]
            answer = f"Added to your to-do list, {self.title()}: {text}"
        self.task_file.save(new_tasks)         # if this fails, self.tasks stays unchanged
        self.tasks = new_tasks
        return answer

    def find_files(self, text, cancelled=None):
        """/find: search the names of files and folders. STOP ends the search."""
        cancelled = cancelled or threading.Event()
        query = computer.understand(text)
        if query["places"] == []:
            return f"I cannot find {query['place_name']} on this computer, {self.title()}."
        if not computer.is_specific(query):
            return ("Tell me part of the name, the type or the date. "
                    "Example: /find pdf machine learning")
        entries, exact, complete, note = self.search_files(text, query, cancelled)
        if cancelled.is_set():
            return "The search was stopped."
        unfinished = "" if complete else " The search took too long, so some places are missing."
        if not entries:
            self.results = []
            return f"I found nothing that matches, {self.title()}.{unfinished}"

        shown = entries[:computer.MAX_RESULTS]
        self.results = [("file", os.path.join(entry[0], entry[1])) for entry in shown]
        count = f"{len(entries)} match{'' if len(entries) == 1 else 'es'}"
        answer = f"I found {count}, {self.title()}." if exact else \
            f"No name has all of these words, {self.title()}, but {count} are close."
        if len(entries) > len(shown):
            answer += f" These are the first {len(shown)}."
        lines = [f"{number}. {computer.describe(entry)}" for number, entry in enumerate(shown, 1)]
        return (f"{note}{answer}{unfinished}\n\n" + "\n".join(lines)
                + "\n\nTo open one: open 1. To see its folder: /show 1")

    def search_files(self, text, query, cancelled, only_videos=False):
        """Search for files. Without a full match, search again with corrected words.

        Also returns a note about the correction.
        """
        entries, exact, complete = computer.find_files(query, cancelled)
        if exact or cancelled.is_set():
            return entries, exact, complete, ""
        corrected = computer.correct_search(text, query)
        if corrected != text:
            query = computer.understand(corrected)
            if only_videos:
                query["types"] = query["types"] & video.PLAYABLE or computer.TYPES["video"]
                query["folders"] = False
            better, exact, complete = computer.find_files(query, cancelled)
            if exact:
                return better, exact, complete, f"I searched for '{corrected}'. "
        return entries, False, complete, ""

    def search_web(self, query):
        """/web: search open sources. Only the search words are sent to them."""
        if not query:
            return f"Tell me what to search for, {self.title()}. Example: /web black holes"
        if len(query) > internet.MAX_QUERY_LENGTH:
            return (f"A search can have up to {internet.MAX_QUERY_LENGTH} characters, "
                    f"{self.title()}.")
        found, problems = internet.search_web(query)
        self.results = []
        if not found:
            return (f"I found nothing about that, {self.title()}. "
                    f"For all results of Google, type: /search {query}")
        answer, addresses = internet.format_results(query, found, problems)
        self.results = [("web", address) for address in addresses]
        return answer

    def open_something(self, text):
        """/open: a result number, a website, a folder or an installed program."""
        title = self.title()
        number = computer.number_from(text)
        if number is not None:
            if not 1 <= number <= len(self.results):
                return self.explain_numbers()
            kind, value = self.results[number - 1]
            if kind == "web":
                worked = webbrowser.open(value)
                return (f"Opening result {number} in the browser, {title}." if worked
                        else f"I could not open the browser, {title}.")
            return (computer.open_app if kind == "app" else computer.open_path)(value, title)
        if commands.find_openable(text):
            return commands.open_item(text, title)
        folder = computer.folder_from(text) or (text if computer.is_local_path(text) else None)
        if folder:
            return computer.open_path(folder, title)

        computer.is_loaded.wait(timeout=10)        # only matters in the first second
        if not text:
            return f"Tell me what to open, {title}.\nExamples: /open chrome, /open youtube"
        choices = computer.find_programs(text)
        several = [computer.find_programs(part) for part in re.split(r",? and |, ?", text)]
        if not choices and len(several) > 1 and all(len(found) == 1 for found in several) \
                and not any(computer.is_sensitive(found[0]) for found in several):
            return "\n".join(computer.open_app(found[0], title) for found in several)

        question = f"Which one, {title}?"
        if not choices:
            computer.load()                        # perhaps it was installed a moment ago
            choices = computer.find_programs(text) or computer.similar(text)
            if choices and computer.is_typing_mistake(text, choices[0]):
                choices = choices[:1]
            question = f"I cannot find '{text}', {title}. Did you mean one of these?"
        if not choices:
            return (f"I cannot find a program called '{text}', {title}. "
                    "To see all programs: /apps")
        if len(choices) == 1 and (computer.find_programs(text)
                                  or computer.is_typing_mistake(text, choices[0])):
            if not computer.is_sensitive(choices[0]):
                return computer.open_app(choices[0], title)
            question = (f"{choices[0][0]} can run commands or change this computer, {title}. "
                        "Are you sure?")
        self.results = [("app", app) for app in choices]
        lines = [f"{number}. {app[0]}" for number, app in enumerate(choices, 1)]
        return f"{question}\n" + "\n".join(lines) + "\nTo open it, say or type: open 1"

    def show_result(self, text):
        """/show: show a found file in its folder."""
        number = computer.number_from(text) or 0
        if not 1 <= number <= len(self.results) or self.results[number - 1][0] != "file":
            return self.explain_numbers()
        return computer.show_in_explorer(self.results[number - 1][1], self.title())

    def play_video(self, text, cancelled=None):
        """/video: control the open video, or find one and play it."""
        title = self.title()
        if video.is_control(text):
            return video.control(self.player, text, title,
                                 lambda action: self.events.put(("video", action, None)))
        number = computer.number_from(text)
        if number is not None:
            if not 1 <= number <= len(self.results) or self.results[number - 1][0] != "file":
                return self.explain_numbers()
            return self.start_video(self.results[number - 1][1])
        if computer.is_local_path(text):
            return self.start_video(text)

        cancelled = cancelled or threading.Event()
        query = computer.understand(text)
        query["types"] = query["types"] & video.PLAYABLE or computer.TYPES["video"]
        query["folders"] = False
        if query["places"] == []:
            return f"I cannot find {query['place_name']} on this computer, {title}."
        entries, exact, _, note = self.search_files(text, query, cancelled, only_videos=True)
        if cancelled.is_set():
            return "The search was stopped."
        if not entries:
            return (f"I found no such video on this computer, {title}. "
                    "To look on YouTube: /play followed by the name.")
        shown = entries[:computer.MAX_RESULTS]
        if exact and len(entries) == 1:
            return self.start_video(os.path.join(entries[0][0], entries[0][1]))
        self.results = [("file", os.path.join(entry[0], entry[1])) for entry in shown]
        lines = [f"{number}. {computer.describe(entry)}" for number, entry in enumerate(shown, 1)]
        question = (f"{note}Which one, {title}?" if exact
                    else f"I only found similar names, {title}.")
        return f"{question}\n\n" + "\n".join(lines) + "\n\nTo play one: play 1"

    def start_video(self, path):
        """Check a file and VLC, and ask the window to play it."""
        name = os.path.basename(path)
        if computer.file_type(name) not in video.PLAYABLE:
            return f"{name} is not a video or music file, {self.title()}."
        if not os.path.isfile(path):
            return f"I cannot find {path}, {self.title()}. It may have been moved or removed."
        try:
            self.player.load()
        except video.VideoError as error:
            return str(error)
        self.events.put(("video", path, None))
        return f"Playing {name}, {self.title()}."

    def explain_numbers(self):
        """The answer when a result number does not exist."""
        if not self.results:
            return f"There is no list yet, {self.title()}. First search, for example: /find report"
        return f"The last list has the numbers 1 to {len(self.results)}, {self.title()}."

    def take_screenshot(self, _):
        """/screenshot: slow, because the window must disappear from the screen first."""
        time.sleep(0.7)
        return computer.save_screenshot(DATA_FOLDER / "screenshots", self.title())

    def tell_status(self, _):
        """/status: a short system report from the latest readings."""
        reading = self.hardware
        warnings = []
        if reading.get("ram_percent", 0) > 90:
            warnings.append("Memory is almost full.")
        if reading.get("disk_free_gb", 100) < 10:
            warnings.append("The drive is almost full.")
        if reading.get("battery_percent", 100) < 20 and not reading["on_mains_power"]:
            warnings.append("The battery is low.")
        if reading.get("gpu_temperature", 0) > 85:
            warnings.append("The graphics card is running hot.")
        if not self.ai_is_ready:
            warnings.append("The local AI is offline.")

        lines = warnings or [f"All systems are operational, {self.title()}."]
        if "cpu_percent" in reading:
            lines.append(f"Processor load: {reading['cpu_percent']:.0f}%")
        if "ram_percent" in reading:
            lines.append(f"Memory in use: {reading['ram_percent']:.0f}%")
        if "gpu_percent" in reading:
            lines.append(f"Graphics card: {reading['gpu_percent']:.0f}%, "
                         f"{reading['gpu_temperature']:.0f}°C")
        if "disk_free_gb" in reading:
            lines.append(f"Free space on this drive: {reading['disk_free_gb']:.0f} gigabytes")
        if "battery_percent" in reading:
            power = "on mains power" if reading["on_mains_power"] else "on battery"
            lines.append(f"Battery: {reading['battery_percent']}%, {power}")
        lines.append(f"Timers running: {len(self.timers.timers)}")
        return "\n".join(lines)

    def tell_briefing(self, city):
        """/briefing: slow. Date, weather, three headlines and the system status."""
        now = datetime.now()
        clock = now.strftime("%I:%M %p").lstrip("0")
        greeting = (f"Good {part_of_day()}, {self.title()}. It is {clock} on {now:%A}, "
                    f"{now.day} {now:%B}.")
        # Ask both services at the same time, because each can take some seconds.
        with ThreadPoolExecutor() as workers:
            weather_part = workers.submit(self.briefing_weather, city or self.settings.get("city"))
            news_part = workers.submit(self.briefing_news)
        return "\n\n".join([greeting, weather_part.result(), news_part.result(),
                            self.change_tasks(""), self.tell_status("")])

    def briefing_weather(self, city):
        """The current weather. A city that works is remembered for the next briefing."""
        if not city:
            return "I do not know your city yet. Tell me once, for example: /briefing Lahore"
        try:
            text = voice.most_important_part(self.tell_weather(city))
        except internet.OnlineError as error:
            return f"Weather: {error}"
        if city != self.settings.get("city"):
            try:
                self.save_setting("city", city)
            except JarvisError:
                pass                           # the briefing itself still works
        return "Weather for " + text.replace("**", "")

    def briefing_news(self):
        """The three latest headlines."""
        try:
            lines = self.tell_news("").splitlines()
        except internet.OnlineError as error:
            return f"News: {error}"
        return "\n".join(["Latest headlines:"]
                         + [line for line in lines if line.startswith("- [")][:3])

    def show_help(self, _):
        """/help: list all commands."""
        lines = ["Available commands:"]
        for usage, description, _ in self.commands.values():
            lines.append(f"{usage}  -  {description}")
        return "\n".join(lines)

    # --- AI requests ---

    def system_prompt(self, question):
        """The instructions the model receives before the conversation."""
        notes = choose_relevant_notes(self.notes, question)
        note_text = "\n".join(f"- {note}" for note in notes) if notes else "(no saved notes)"
        now = datetime.now()
        return (
            "You are JARVIS, a personal AI assistant running entirely on the user's own "
            "computer. You are polite, calm, precise and lightly witty, like a refined "
            "British butler. Give clear, accurate and concise answers, and use simple "
            "language where it helps. If you do not know something, say so. "
            f"Now and then, address the user as '{self.title()}', "
            "and never in another way.\n\n"
            "WHAT YOU CAN DO, the complete list:\n"
            "- answer questions, explain topics, help with writing, study and code\n"
            "- use the personal notes below\n"
            "- the user can type these commands: /remember [text], /notes, /forget [number], "
            "/time, /date, /calc [expression], /weather [city], "
            "/news [topic], /wiki [topic], /briefing [city], /status, /timer [time] [text], "
            "/todo [task], /volume [0-100], /media [key], /screenshot, /lock, "
            "/open [name], /find [file name], /show [number], /search [text], "
            "/web [text], /play [text], /video [name], /callme [name], /help\n"
            "WHAT YOU CANNOT DO yourself: reminders, timers, schedules, music, "
            "controlling devices or internet access. Never offer these, and "
            "never claim you did something you did not do.\n"
            "The user may speak. This program turns the speech into text, so a word can be "
            "misheard. If a message makes no sense, ask what was meant.\n"
            "You have no internet connection, so never offer to search or find anything online "
            "yourself. The user can type: /web followed by the search words. "
            "Answer from your own knowledge straight away, for example by giving a recipe.\n"
            "You do not know the current weather or news. When the user asks about them, reply "
            "that they can type: /weather followed by the city, or: /news followed by a topic.\n"
            "When the user asks for Wikipedia, reply that they can type: /wiki followed by the "
            "topic.\n"
            "For a reminder they can type, for example: /timer 10 minutes call Ali. "
            "This program CAN open every installed application. If the user asks for that, never say "
            "that it is impossible: tell them to type: open, and then the name. "
            "To look for a file on this computer: /find followed by words from its name. "
            "You cannot see the user's files. "
            "To play a video from this computer: /video followed by its name.\n"
            "You cannot save notes yourself. When the user tells you to remember something, "
            "reply that they can save it by typing: /remember followed by the text.\n\n"
            "PERSONAL NOTES. The user wrote these about themselves, so 'I' and 'my' mean the "
            "user, not you. Use them when they are relevant:\n"
            f"{note_text}\n\n"
            f"Current date and time: {now:%A}, {now.day} {now:%B %Y}, {now:%H:%M}."
        )

    def tokens_for_chat(self, question):
        """How many tokens are left for the conversation itself."""
        return CONTEXT_TOKENS - REPLY_TOKENS - estimate_tokens(self.system_prompt(question))

    def is_slow(self, command):
        """Whether a command must run in the background."""
        name, _, text = command.partition(" ")
        if name.lower() == "/video":
            return not video.is_control(text)  # only searching and starting are slow
        return command.split()[0].lower() in self.slow_commands

    def request_reply(self, question, command=None):
        """Start a reply in the background: from a slow command, or else from the model.

        The question is already in self.messages.
        """
        self.cancel_request()
        self.request_number += 1
        self.cancel_event = threading.Event()
        statistics = {}
        if command:
            pieces = self.run_slow_command(command, self.cancel_event)
        else:
            messages = [{"role": "system", "content": self.system_prompt(question)}]
            messages += choose_recent_messages(self.messages, self.tokens_for_chat(question))
            pieces = stream_reply(messages, self.cancel_event, statistics)
        # Both are generators: their work only starts inside the background thread.
        run_in_background(self.generate_reply, self.request_number, pieces, statistics)

    def run_slow_command(self, command, cancelled):
        """Yield the answer of a command as one single piece."""
        try:
            name, _, text = command.partition(" ")
            if name.lower() == "/find":
                yield self.find_files(text, cancelled)      # STOP must also end the search
            elif name.lower() == "/video":
                yield self.play_video(text, cancelled)
            else:
                yield self.run_command(command)
        except internet.OnlineError as error:
            raise JarvisError(str(error)) from None

    def cancel_request(self):
        """Stop the current reply. Results that still arrive are ignored."""
        if self.cancel_event:
            self.cancel_event.set()
            self.cancel_event = None

    def generate_reply(self, request_number, pieces, statistics):
        """Background thread: pass the reply to the window through the queue."""
        try:
            for piece in pieces:
                self.events.put(("reply_piece", piece, request_number))
            self.events.put(("reply_done", statistics, request_number))
        except JarvisError as error:
            self.events.put(("reply_error", str(error), request_number))
        except Exception as error:
            traceback.print_exc()
            self.events.put(("reply_error", f"Unexpected problem: {error}", request_number))

    # --- monitoring ---

    def start_monitoring(self):
        """Read the hardware and Ollama's status regularly in the background."""
        run_in_background(computer.load)
        run_in_background(self.repeat, "hardware", read_hardware, 2)
        run_in_background(self.repeat, "ollama", read_ollama_status, 5)

    def repeat(self, event_name, function, seconds):
        """Background thread: call a function again and again until JARVIS closes."""
        while not self.closing.is_set():
            try:
                self.events.put((event_name, function(), None))
            except Exception:                  # monitoring must never stop the app
                traceback.print_exc()
            self.closing.wait(seconds)


def run_in_background(function, *arguments):
    """Run a function in a thread that ends together with the app."""
    threading.Thread(target=function, args=arguments, daemon=True).start()
