# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
Voice of J.A.R.V.I.S: speaking and listening
============================================

    Part 1  spoken replies   the Windows voice reads a reply aloud
    Part 2  voice input      Vosk turns speech into text, after MIC is pressed

Both work without the internet.
"""

import array
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path


# ##############################################################################
# PART 1: SPOKEN REPLIES
# ##############################################################################
# Speaker().speak(text, on_finish) reads a text aloud with a voice of Windows.
# text_to_speak(reply, is_command) decides which part of a reply is worth hearing.
#
# Nothing has to be installed and the text stays on this computer. Python cannot
# use the Windows voices directly, so a small, fixed PowerShell script does it. The
# text is sent to the script as data and is never part of a command.


# ===== SETTINGS ==============================================================

SPEED = 0                          # from -10 (slow) to 10 (fast)
VOLUME = 100
VOICE_GENDER = "Female"            # Microsoft Zira. "Male" is Microsoft David
MAX_SPOKEN_CHARACTERS = 1200
MAX_SPEAKING_SECONDS = 300

POWERSHELL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                          "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
SCRIPT = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$input_stream = [Console]::OpenStandardInput()
$text = (New-Object IO.StreamReader($input_stream, [Text.Encoding]::UTF8)).ReadToEnd()
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice.SelectVoiceByHints('{VOICE_GENDER}')
$voice.Rate = {SPEED}
$voice.Volume = {VOLUME}
$voice.Speak($text)
"""

# How some symbols should sound.
SPOKEN_SYMBOLS = (("°C", " degrees"), ("km/h", "kilometres per hour"), ("%", " percent"),
                  ("**", " to the power of "))


# ===== SPEAKING ==============================================================

class Speaker:
    """Speaks one text at a time. A new text replaces the current one."""

    def __init__(self):
        self.process = None
        self.number = 0                        # increases whenever the speech must change
        self.lock = threading.Lock()           # both threads use the values above

    def speak(self, text, on_finish):
        """Start speaking in a background thread.

        on_finish(number, worked) is called from that thread, unless the speech was stopped.
        """
        self.stop()
        threading.Thread(target=self.run, args=(self.number, text, on_finish),
                         daemon=True).start()

    def run(self, number, text, on_finish):
        """Let PowerShell speak, and wait until it has finished."""
        worked = False
        try:
            with self.lock:
                if number != self.number:
                    return                     # stopped before it started
                process = self.process = subprocess.Popen(
                    [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            process.communicate(text.encode("utf-8", "replace"), timeout=MAX_SPEAKING_SECONDS)
            worked = process.returncode == 0
        except subprocess.TimeoutExpired:
            process.kill()
        except OSError:
            pass                               # PowerShell is missing or was stopped
        if number == self.number:
            on_finish(number, worked)

    def stop(self):
        """Be silent immediately."""
        with self.lock:
            self.number += 1
            if self.process:
                self.process.kill()            # does nothing if it has already ended
                self.process = None


# ===== CHOOSING THE TEXT =====================================================

def text_to_speak(reply, is_command):
    """Turn a reply into text that sounds natural. It can be empty."""
    if is_command:
        reply = most_important_part(reply)
    reply = re.sub(r"```.*?(```|$)", "\nThe code is on the screen.\n", reply, flags=re.DOTALL)

    lines = []
    for line in reply.splitlines():
        # From "- [Headline](https://...)  Dawn, 27 Dec 17:33" only say the headline.
        link = re.search(r"\[([^\]]+)\]\(https://[^\s()]+\)", line)
        if link and is_command:
            line = link[1]
        line = re.sub(r"\[([^\]]+)\]\(\S+\)", r"\1", line)               # other links
        line = re.sub(r"https?://\S+", "", line)
        line = re.sub(r"^\s*(#+|[-•*]|>)\s+", "", line)                  # headings and lists
        line = re.sub(r"\*\*(\S.*?)\*\*", r"\1", line).replace("`", "")     # bold and code
        for symbol, spoken in SPOKEN_SYMBOLS:
            line = line.replace(symbol, spoken)
        line = re.sub(r"[\u0590-\u08FF]+", "", line)          # English voices skip Urdu letters
        line = " ".join(line.replace("()", "").split())
        if re.search(r"\w", line):
            # A full stop makes the voice pause at the end of the line.
            lines.append(line if line[-1] in ".!?:;," else line + ".")
    return shorten("\n".join(lines))


def most_important_part(reply):
    """News, weather and Wikipedia replies: the part with the title, without details."""
    parts = re.split(r"\n\s*\n", reply)
    if re.search(r"^\s+[A-Z]:\\", reply, flags=re.MULTILINE):
        return parts[0]                        # a list of files: nobody wants to hear the paths
    for part in parts:
        if part.startswith("**"):
            is_old = part is not parts[0]      # a warning about old data comes first
            return "This is older, saved information.\n" + part if is_old else part
    return reply


def shorten(text):
    """Stop a long text at the end of a sentence."""
    if len(text) <= MAX_SPOKEN_CHARACTERS:
        return text
    text = text[:MAX_SPOKEN_CHARACTERS]
    sentence_ends = [match.end() for match in re.finditer(r"[.!?](?=\s)", text)]
    end = sentence_ends[-1] if sentence_ends else text.rfind(" ")
    return text[:end] + "\nThe rest is on the screen."


# ##############################################################################
# PART 2: VOICE INPUT
# ##############################################################################
# Turns speech into text on this computer, without the internet. SoundDevice records
# the microphone, and Vosk recognises English words with a speech model. The packages
# and the model are in the "libraries" folder, so they move with JARVIS.
#
# Two recognisers listen at the same time. One can write any sentence. The other only
# knows the commands of JARVIS, so it understands those much better, above all with an
# accent. If the sentence was one of those commands, the second one is believed.
#
# The microphone is only used after the MIC button is pressed. It is switched off
# again after a sentence, after silence, or when MIC is pressed once more. The sound
# is never saved: it only exists in memory while it is being recognised.


# ===== SETTINGS ==============================================================

# This file is in the folder "jarvis", and "libraries" is next to that folder.
LIBRARIES_FOLDER = Path(__file__).resolve().parent.parent / "libraries"
PACKAGES_FOLDER = LIBRARIES_FOLDER / "packages"
MODEL_FOLDER = LIBRARIES_FOLDER / "models" / "vosk-model-small-en-us-0.15"

SAMPLE_RATE = 16000                # sound values per second, as the model expects
BLOCK_SIZE = 1600                  # values per block: a tenth of a second
SECONDS_WITHOUT_SPEECH = 8         # stop if nobody starts to speak
PAUSE_AFTER_SPEECH = 1.3           # this much silence ends the sentence
LONGEST_SPEECH = 30
MICROPHONE_TIMEOUT = 5             # a Bluetooth headset needs some seconds to start

# The model sometimes hears these short words in plain noise.
NOISE_WORDS = {"", "the", "a", "huh", "uh", "um", "hmm", "but", "and"}


def is_installed():
    """Whether the packages and the model are in the JARVIS folder."""
    return (PACKAGES_FOLDER / "vosk").is_dir() and (PACKAGES_FOLDER / "sounddevice.py").is_file() \
        and (MODEL_FOLDER / "am").is_dir()


class ListeningError(Exception):
    """A problem whose message can be shown directly to the user."""


# ===== LISTENING =============================================================

class Listener:
    """Records one sentence at a time in a background thread.

    report(name, data, number) is called from that thread with these names:
        voice_ready     the microphone works, the user can speak now
        voice_level     how loud it is, from 0 to 1
        voice_partial   the words so far
        voice_text      the finished text; empty if nothing was heard
        voice_error     a message for the user
    The number belongs to one press of MIC, so that late results can be ignored.
    """

    def __init__(self, report, names_to_open=tuple):
        self.report = report
        self.names_to_open = names_to_open     # a function that returns the names
        self.sentences = []
        self.number = 0
        self.finish = threading.Event()        # use what was heard until now
        self.cancelled = threading.Event()     # throw everything away
        self.model = None                      # loaded when it is needed for the first time
        self.model_lock = threading.Lock()
        self.threads = []

    def start(self):
        """Begin to listen."""
        self.cancel()
        self.finish, self.cancelled = threading.Event(), threading.Event()
        thread = threading.Thread(target=self.run, daemon=True,
                                  args=(self.number, self.finish, self.cancelled))
        self.threads = [old for old in self.threads if old.is_alive()] + [thread]
        thread.start()

    def stop(self):
        """Stop recording, and use the words heard until now."""
        self.finish.set()

    def cancel(self):
        """Stop recording, and ignore everything."""
        self.number += 1
        self.cancelled.set()

    def has_ended(self, seconds):
        """Wait until nothing uses the microphone. Returns False if that takes too long."""
        end = time.monotonic() + seconds
        for thread in self.threads:
            thread.join(max(0, end - time.monotonic()))
        return not any(thread.is_alive() for thread in self.threads)

    def run(self, number, finish, cancelled):
        """Background thread: listen once, and report the result."""
        try:
            text = self.listen(number, finish, cancelled)
            result = ("voice_text", clean_up(text))
        except ListeningError as error:
            result = ("voice_error", str(error))
        except Exception as error:             # the window must never stay in listening mode
            traceback.print_exc()
            result = ("voice_error", f"Voice input stopped because of a problem: {error}")
        if not cancelled.is_set():
            self.report(*result, number)

    def listen(self, number, finish, cancelled):
        """Record until the sentence has ended. Returns the recognised text."""
        vosk, sounddevice = load_packages()
        with self.model_lock:                  # two quick presses must not load it twice
            if self.model is None:
                self.model = load_model(vosk)
                self.sentences = known_sentences(
                    self.model, command_sentences(self.names_to_open()))
        recognizer = vosk.KaldiRecognizer(self.model, SAMPLE_RATE)
        command_recognizer = make_command_recognizer(vosk, self.model, self.sentences)

        blocks = queue.Queue()
        with open_microphone(sounddevice, blocks):
            text, was_silent = self.recognise(recognizer, command_recognizer, blocks,
                                              number, finish, cancelled)
        if not text and was_silent and not finish.is_set() and not cancelled.is_set():
            raise ListeningError("The microphone sends no sound at all. Check that it is not "
                                 "muted, and that Windows allows desktop apps to use it: "
                                 "Settings > Privacy & security > Microphone.")
        return text

    def recognise(self, recognizer, command_recognizer, blocks, number, finish, cancelled):
        """Feed the sound to the model. Returns the text, and whether all sound was zero."""
        sentences, words_before, was_silent = [], "", True
        ready_time = last_change = None
        last_block = time.monotonic()
        while not finish.is_set() and not cancelled.is_set():
            try:
                block = blocks.get(timeout=0.2)
            except queue.Empty:
                if time.monotonic() - last_block > MICROPHONE_TIMEOUT:
                    raise ListeningError("The microphone sends no sound. Check that it is "
                                         "still connected.") from None
                continue                       # look again whether the user cancelled
            now = last_block = time.monotonic()
            if ready_time is None:
                ready_time = last_change = now
                self.report("voice_ready", None, number)

            loudest = max(map(abs, array.array("h", block)), default=0)
            was_silent = was_silent and loudest == 0
            self.report("voice_level", min(1.0, loudest / 12000), number)

            command_recognizer.AcceptWaveform(block)

            # The model decides itself when a part of the speech is complete.
            if recognizer.AcceptWaveform(block):
                sentences.append(json.loads(recognizer.Result())["text"])
                partial = ""
            else:
                partial = json.loads(recognizer.PartialResult())["partial"]
            words = " ".join(filter(None, sentences + [partial]))
            if words != words_before:
                words_before, last_change = words, now
                self.report("voice_partial", words, number)

            has_speech = words not in NOISE_WORDS
            quiet_time = PAUSE_AFTER_SPEECH if has_speech else SECONDS_WITHOUT_SPEECH
            if now - last_change > quiet_time or now - ready_time > LONGEST_SPEECH:
                break
        if cancelled.is_set():
            return "", was_silent
        sentences.append(json.loads(recognizer.FinalResult())["text"])
        text = " ".join(filter(None, sentences))
        text = choose_text(text, json.loads(command_recognizer.FinalResult()), self.sentences)
        return ("" if text in NOISE_WORDS else text), was_silent


def load_packages():
    """Import Vosk and SoundDevice from the packages folder."""
    if not is_installed():
        raise ListeningError("Voice input is not installed. The folder 'libraries' "
                             "must be next to main.py.")
    if str(PACKAGES_FOLDER) not in sys.path:
        sys.path.append(str(PACKAGES_FOLDER))  # at the end, so nothing else is replaced
    try:
        import sounddevice
        import vosk
    except (ImportError, OSError) as error:
        raise ListeningError(f"Voice input could not be loaded: {error}") from error
    vosk.SetLogLevel(-1)                       # no technical messages in the terminal
    return vosk, sounddevice


def load_model(vosk):
    """Load the speech model. Takes less than a second from a hard drive."""
    # Vosk cannot open a path with letters such as "é", but a relative path always works.
    old_folder = os.getcwd()
    os.chdir(MODEL_FOLDER.parent)
    try:
        return vosk.Model(MODEL_FOLDER.name)
    except Exception as error:                 # Vosk raises plain exceptions
        raise ListeningError("The speech model could not be loaded. The folder "
                             f"'libraries/models/{MODEL_FOLDER.name}' may be damaged.") from error
    finally:
        os.chdir(old_folder)


def known_sentences(model, sentences):
    """Leave out sentences with words that the model does not know."""
    return [sentence for sentence in sentences
            if all(model.vosk_model_find_word(word) >= 0 for word in sentence.split())]


def make_command_recognizer(vosk, model, sentences):
    """The recogniser that only knows the commands."""
    recognizer = vosk.KaldiRecognizer(model, SAMPLE_RATE, json.dumps(sentences + [OTHER_SPEECH]))
    recognizer.SetWords(True)                  # also report how sure it is of every word
    return recognizer


def open_microphone(sounddevice, blocks):
    """Open the default microphone of Windows. Its sound arrives in the queue `blocks`."""
    # Look for devices again, because a headset can be connected while JARVIS runs.
    sounddevice._terminate()
    sounddevice._initialize()
    try:
        sounddevice.query_devices(kind="input")
    except (ValueError, sounddevice.PortAudioError):
        raise ListeningError("No microphone was found. Connect one, or type your "
                             "message.") from None
    try:
        stream = sounddevice.RawInputStream(
            samplerate=SAMPLE_RATE, blocksize=BLOCK_SIZE, dtype="int16", channels=1,
            callback=lambda data, frames, moment, status: blocks.put(bytes(data)))
        stream.start()
        return stream                          # "with" stops and closes it
    except sounddevice.PortAudioError as error:
        raise ListeningError("The microphone could not be opened. Another program may be using "
                             "it, or Windows does not allow it: Settings > Privacy & security > "
                             f"Microphone. ({error.args[0]})") from error


# ===== COMMANDS THAT ARE EXPECTED ============================================
# To let JARVIS understand another city or command better, add it here. Words that
# the model does not know are left out automatically.

CITIES = (
    "islamabad lahore karachi rawalpindi peshawar multan faisalabad quetta hyderabad sialkot "
    "bahawalpur sargodha abbottabad murree gilgit swat skardu london paris dubai mecca medina "
    "istanbul delhi mumbai tokyo beijing toronto sydney").split() + ["new york"]
WEATHER_REQUESTS = ("what is the weather in", "what's the weather in", "how is the weather in",
                    "how's the weather in", "weather in", "will it rain in")
OTHER_COMMANDS = (
    "system status", "good morning", "good morning jarvis", "take a screenshot",
    "turn the volume up", "turn the volume down", "volume up", "volume down",
    "pause the music", "resume the music", "next song", "previous song", "lock my computer",
    "latest news", "show me the latest news", "pakistan news", "what is the news",
    "show my to do list", "what time is it", "what is the date today", "hello jarvis",
    "open my downloads folder", "open my documents folder", "open my desktop folder",
    "open my pictures folder", "find my presentation", "find my latest pdf",
    "find my videos", "pause the video", "resume the video", "stop the video", "close the video",
    "full screen", "exit full screen", "go forward ten seconds", "go forward thirty seconds",
    "go back ten seconds", "go back thirty seconds")
SPOKEN_NAMES = {"youtube": "you tube", "whatsapp": "what's up",     # how the model writes it
                "vs code": "v s code", "vlc": "v l c"}
# The second recogniser can mix two commands. These mixtures have only one sensible meaning.
MIXED_COMMANDS = ((r"^how's the video$", "pause the video"),
                  (r"^(pause|resume|stop) the weather$", r"\1 the video"))
ENOUGH_CONFIDENCE = 0.85                       # from 0 to 1
ENOUGH_AFTER_OPEN = 0.5                        # when both recognisers heard "open"
OTHER_SPEECH = "[unk]"                         # Vosk's sign for "something else"


def command_sentences(names_to_open):
    """All sentences the second recogniser knows."""
    sentences = list(OTHER_COMMANDS)
    for city in CITIES:
        sentences.append(f"{city} weather")
        for request in WEATHER_REQUESTS:
            sentences += [f"{request} {city}{day}" for day in ("", " today", " tomorrow")]
    sentences += [f"open {SPOKEN_NAMES.get(name, name)}" for name in names_to_open]
    sentences += [f"set the volume to {number} percent" for number in TENS + ["ten"]]
    sentences += [f"task {number} done" for number in UNITS[1:11]]
    for number in UNITS[1:9]:
        sentences += [f"open number {number}", f"play number {number}"]
    for number in UNITS[2:11] + ["fifteen", "twenty", "thirty"]:
        sentences.append(f"set a timer for {number} minutes")
    return sentences


def choose_text(free_text, result, sentences):
    """Take the command if the second recogniser is sure. Otherwise take the free text."""
    confidence = [word["conf"] for word in result.get("result", [])]
    # Names of programs are hard for the free recogniser: "open grown oh" means Chrome.
    command = result.get("text", "").replace(OTHER_SPEECH, " ").split()
    if free_text.startswith("open ") and " ".join(command) in sentences and command[0] == "open" \
            and abs(len(command) - len(free_text.split())) <= 2 \
            and sum(confidence) / len(confidence) >= ENOUGH_AFTER_OPEN:
        return " ".join(command)
    if not confidence or sum(confidence) / len(confidence) < ENOUGH_CONFIDENCE:
        return free_text

    # The start of a weather question is often unclear, but its end is enough.
    weather_part = re.search(r"\bweather in [^\[]+$", result["text"])
    if weather_part and weather_part[0] in sentences:
        return weather_part[0]

    words = result["text"].split()
    # A strange sound in the middle is allowed, but not other speech around the command.
    if OTHER_SPEECH in (words[0], words[-1]) or words.count(OTHER_SPEECH) > 1:
        return free_text
    command = " ".join(word for word in words if word != OTHER_SPEECH)
    for mistake, meant in MIXED_COMMANDS:
        command = re.sub(mistake, meant, command)
    return command if command in sentences else free_text


# ===== CLEANING UP THE TEXT ==================================================
# Commands that the model often writes in another way: (what it writes, what is meant).
# Found with test sentences. To repair another command, add a line.
COMMON_MISTAKES = (
    # "chrome" was really heard as "grown oh" when the user said it.
    (r"^open (?:grown?(?: oh)?|crow|krome|groan|chrome oh)$", "open chrome"),
    (r"\byou tube\b", "youtube"),
    (r"^open (?:v|we|the) ?s code$", "open vs code"),
    (r"^open v l c$", "open vlc"),
    (r"^ad ", "add "),
    (r"^(?:on|and|un) mute\b", "unmute"),
    (r"^pass the (music|song|video)$", r"pause the \1"),
    (r"^remind me and (?=\d)", "remind me in "),
    (r"^open what(?:'s| is|s)? (?:up|app)$", "open whatsapp"),
    (r"^open (?:good have|get hub|git hub|good hub)$", "open github"),
    (r"(?<=\d) times for$", " times 4"),
)


def clean_up(text):
    """Prepare recognised text, so that commands understand it like typed text."""
    text = numbers_to_digits(text)
    for mistake, meant in COMMON_MISTAKES:
        text = re.sub(mistake, meant, text)
    return text


# ===== NUMBERS ===============================================================
# The model writes "forty percent", but commands such as /volume need "40".

UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
NUMBER_WORDS = {word: value for value, word in enumerate(UNITS)}
NUMBER_WORDS.update({word: 20 + 10 * index for index, word in enumerate(TENS)})

NUMBER = "(?:" + "|".join([*NUMBER_WORDS, "hundred", "thousand"]) + r")\b"
# "and" only belongs to a number after hundred or thousand, not in "three and four".
NUMBER_PATTERN = re.compile(
    rf"\b{NUMBER}(?:(?: |(?<=hundred) and |(?<=thousand) and ){NUMBER})*")


def numbers_to_digits(text):
    """Turn "remind me in twenty five minutes" into "remind me in 25 minutes"."""
    def replace(match):
        words = match[0].split()
        if words == ["one"]:                   # "which one" stays, "one minute" and "task one" not
            before, after = text[:match.start()], text[match.end():]
            if not re.match(r" (?:second|minute|hour|percent)\b", after) \
                    and not re.search(r"\b(?:task|note|number) $", before):
                return "one"
        return count_words(words)
    return NUMBER_PATTERN.sub(replace, text)


def count_words(words):
    """The digits for some number words. "two three" are separate numbers: "2 3"."""
    numbers = []
    total, part = 0, 0                         # finished thousands, and the rest
    limit = None                               # the next word must be smaller to fit
    for word in words:
        if word == "and":
            continue
        if word == "thousand":
            total, part, limit = (part or 1) * 1000, 0, 1000
        elif word == "hundred":
            part, limit = (part or 1) * 100, 100
        else:
            value = NUMBER_WORDS[word]
            if limit is not None and not 0 < value < limit:      # a new number begins
                numbers.append(total + part)
                total, part = 0, 0
            part += value
            limit = 10 if value >= 20 else 0   # after "twenty" only one to nine can follow
    numbers.append(total + part)
    return " ".join(map(str, numbers))
