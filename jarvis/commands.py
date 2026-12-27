# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
Understanding what the user wants
=================================

    Part 1  skills      programs, websites, timers, and requests such as "open youtube"
    Part 2  questions   questions such as "Lahore ka mausam?"

A sentence is turned into a command such as /weather Lahore. The commands themselves are
in assistant.py.
"""

import os
import re
import time
import webbrowser
from urllib.parse import quote_plus

from jarvis import computer, internet, spelling


# ##############################################################################
# PART 1: EVERYDAY SKILLS
# ##############################################################################
#     /open notepad           opens a program or website (see also computer.py)
#     /search black holes     searches Google in the browser
#     /play lofi music        searches YouTube in the browser
#     /timer 5 minutes tea    a timer, with or without a reminder text
#
# For safety, JARVIS can only open what is in OPENABLE, a program from the Start menu
# or a document (both in computer.py). Text from the user or the AI is never run as a
# program. Everything here is part of Python and Windows, so it also works from a USB drive.


# ===== PROGRAMS AND WEBSITES =================================================

WINDOWS_FOLDER = os.environ.get("SystemRoot", r"C:\Windows")

# name -> (name on the screen, what to open). To add an item, add a line.
OPENABLE = {
    "notepad": ("Notepad", os.path.join(WINDOWS_FOLDER, "System32", "notepad.exe")),
    "calculator": ("Calculator", os.path.join(WINDOWS_FOLDER, "System32", "calc.exe")),
    "task manager": ("Task Manager", os.path.join(WINDOWS_FOLDER, "System32", "taskmgr.exe")),
    "file explorer": ("File Explorer", os.path.join(WINDOWS_FOLDER, "explorer.exe")),
    "paint": ("Paint", "ms-paint:"),
    "camera": ("the camera", "microsoft.windows.camera:"),
    "settings": ("Windows Settings", "ms-settings:"),
    "google": ("Google", "https://www.google.com"),
    "youtube": ("YouTube", "https://www.youtube.com"),
    "gmail": ("Gmail", "https://mail.google.com"),
    "maps": ("Google Maps", "https://www.google.com/maps"),
    "github": ("GitHub", "https://github.com"),
    "whatsapp": ("WhatsApp Web", "https://web.whatsapp.com"),
    "wikipedia": ("Wikipedia", "https://en.wikipedia.org"),
}
OTHER_NAMES = {"calc": "calculator", "explorer": "file explorer", "files": "file explorer",
               "my files": "file explorer", "google maps": "maps", "whatsapp web": "whatsapp"}

SEARCH_PAGES = {"Google": "https://www.google.com/search?q=",
                "YouTube": "https://www.youtube.com/results?search_query="}
MAX_SEARCH_LENGTH = 200


def find_openable(name):
    """Return the name used in OPENABLE, or None if JARVIS may not open it."""
    name = " ".join(name.lower().split())
    name = OTHER_NAMES.get(name, name)
    return name if name in OPENABLE else None


def open_item(name, title):
    """Open one item of the list, and return what JARVIS says."""
    item = find_openable(name)
    if item is None:
        return f"I can open these, {title}: {', '.join(OPENABLE)}.\nExample: /open youtube"
    screen_name, target = OPENABLE[item]
    if not open_target(target):
        return f"I could not open {screen_name}, {title}."
    return f"Opening {screen_name}, {title}."


def search_in_browser(site, text, title):
    """Open the search page of Google or YouTube, and return what JARVIS says."""
    if not text:
        return f"Tell me what to look for on {site}, {title}."
    if len(text) > MAX_SEARCH_LENGTH:
        return f"That search is too long, {title}."
    if not open_target(SEARCH_PAGES[site] + quote_plus(text)):
        return f"I could not open the browser, {title}."
    return f"Searching {site} for {text}, {title}."


def open_target(target):
    """Open a website in the browser, or a program. Returns whether it worked."""
    try:
        if target.startswith("https://"):
            return webbrowser.open(target)
        os.startfile(target)
        return True
    except (OSError, AttributeError, webbrowser.Error):
        return False


# ===== TIMERS ================================================================

MAX_TIMERS = 10
MAX_TIMER_SECONDS = 24 * 60 * 60
MAX_REMINDER_LENGTH = 200
TIME_UNITS = {"s": 1, "m": 60, "h": 3600, "g": 3600}       # first letter of the unit; g: ghanta
DURATION = (r"(\d{1,5}(?:\.\d+)?)\s*"
            r"(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|ghanta|ghante|ghantay)\b")


class Timers:
    """The timers of this session. They end when JARVIS is closed."""

    def __init__(self):
        self.timers = []                       # each one: {"end", "name", "reminder"}

    def answer(self, text, title):
        """/timer: start, list or stop timers, and return what JARVIS says."""
        if not text:
            return self.describe(title)
        if text.lower() in ("stop", "cancel", "clear", "off"):
            count = len(self.timers)
            self.timers.clear()
            return (f"All timers are cancelled, {title}." if count
                    else f"No timer is running, {title}.")

        # "10" means 10 minutes.
        match = re.fullmatch(DURATION + r"\s*(.*)", re.sub(r"^(\d+)$", r"\1 minutes", text),
                             flags=re.IGNORECASE | re.DOTALL)
        if not match:
            return "Tell me how long. Examples: /timer 5 minutes, or /timer 1 hour call Ali"
        number, unit, reminder = match.groups()
        seconds = float(number) * TIME_UNITS[unit[0].lower()]
        reminder = re.sub(r"^(to|for|about|that)\s+", "", reminder.strip(), flags=re.IGNORECASE)
        if not 1 <= seconds <= MAX_TIMER_SECONDS:
            return f"A timer can be from 1 second to 24 hours, {title}."
        if len(self.timers) >= MAX_TIMERS:
            return (f"There are already {MAX_TIMERS} timers, {title}. "
                    "Type /timer stop to cancel them.")
        if len(reminder) > MAX_REMINDER_LENGTH:
            return f"That reminder is too long, {title}."

        name = describe_duration(seconds)
        self.timers.append({"end": time.time() + seconds, "name": name, "reminder": reminder})
        if reminder:
            return f"Very well, {title}. I will remind you in {name}: {reminder}"
        return f"Timer set for {name}, {title}."

    def describe(self, title):
        """List the running timers."""
        if not self.timers:
            return f"No timer is running, {title}. Example: /timer 5 minutes"
        lines = ["Running timers:"]
        for timer in sorted(self.timers, key=lambda timer: timer["end"]):
            seconds_left = max(timer["end"] - time.time(), 1)
            purpose = f" for: {timer['reminder']}" if timer["reminder"] else ""
            lines.append(f"- {describe_duration(seconds_left)} left{purpose}")
        return "\n".join(lines)

    def take_finished(self, title):
        """Remove the finished timers, and return one message for each of them."""
        finished = [timer for timer in self.timers if timer["end"] <= time.time()]
        self.timers = [timer for timer in self.timers if timer not in finished]
        messages = []
        for timer in finished:
            if timer["reminder"]:
                messages.append(f"A reminder, {title}: {timer['reminder']}")
            else:
                messages.append(f"Your timer for {timer['name']} has finished, {title}.")
        return messages


def describe_duration(seconds):
    """Write 5400 seconds as "1 hour 30 minutes"."""
    seconds = round(seconds)
    parts = []
    for name, length in (("hour", 3600), ("minute", 60), ("second", 1)):
        count, seconds = divmod(seconds, length)
        if count:
            parts.append(f"{count} {name}{'' if count == 1 else 's'}")
    return " ".join(parts)


# ===== UNDERSTANDING NORMAL REQUESTS =========================================

STATUS_REQUESTS = ("status", "system status", "status report", "system report", "system check",
                   "run diagnostics", "run a diagnostic", "run a system check", "diagnostics",
                   "how are the systems", "are all systems online", "system ka haal batao")
BRIEFING_REQUESTS = ("good morning", "brief me", "briefing", "daily briefing", "morning briefing",
                     "give me a briefing", "give me my briefing", "give me the briefing",
                     "aaj ka briefing", "aaj ki briefing", "wake up daddy's home")

# Each pattern finds a duration (number and unit) and sometimes a reminder text.
TIMER_REQUESTS = (
    rf"(?:set |start )?(?:an? )?{DURATION} timer(?P<text>)",
    rf"(?:set |start )?(?:an? )?timer (?:for |of )?{DURATION}(?: (?:for|to) (?P<text>.+))?",
    rf"remind me in {DURATION} (?P<text>.+)",
    rf"remind me (?P<text>.+) in {DURATION}",
    rf"{DURATION} k[aie] timer (?:lagao|laga do|laga dein|set karo)(?P<text>)",
    rf"(?:mujhe )?{DURATION} baad (?:mujhe )?yaad (?:dilana|dila dena|dilao)(?: k[ei])? "
    rf"(?P<text>.+)",
    rf"(?:mujhe )?{DURATION} baad (?P<text>.+) yaad (?:dilana|dila dena|dilao)",
)


# Requests with one fixed form, and the command for each. \\1 is the text in brackets.
TO_DO_LIST = r"(?:to-?do list|to do list|list)"
OTHER_REQUESTS = (
    (r"(?:set |turn )?(?:the )?volume (?:to |at )?(\d{1,3})(?: ?%| percent)?", r"/volume \1"),
    (r"(?:awaz|awaaz|volume) (\d{1,3})(?: ?%| percent)? (?:karo|kar do|kardo)", r"/volume \1"),
    (r"(?:turn )?(?:the )?volume (up|down)|turn (up|down) the volume", r"/volume \1\2"),
    (r"(?:awaz|awaaz|volume) (?:barhao|barha do|zyada karo|tez karo)", "/volume up"),
    (r"(?:awaz|awaaz|volume) (?:kam karo|kam kar do|ghatao|aahista karo)", "/volume down"),
    (r"(mute|unmute)(?: the)?(?: sound| volume| computer)?", r"/volume \1"),
    (r"(?:awaz|awaaz) band (?:karo|kar do|kardo)", "/volume mute"),
    (r"(?:what is|what's|how high is) the volume", "/volume"),
    (r"(pause|resume)(?: the| my)? (?:music|song|video)", "/media play"),
    (r"(next|previous) (?:song|track)", r"/media \1"),
    (r"(?:take |capture )?(?:a )?screenshot(?: lo| le lo)?", "/screenshot"),
    (r"lock (?:my |the )?(?:computer|pc|laptop|screen)|(?:computer|pc|laptop) lock karo", "/lock"),
    (rf"add (.+) to (?:my |the )?{TO_DO_LIST}", r"/todo \1"),
    (rf"(?:my )?{TO_DO_LIST} (?:mein|me) (.+?) (?:add karo|likho|likh lo|daalo|dalo)", r"/todo \1"),
    (rf"(?:show |read )?(?:me )?(?:my |the |meri )?(?:to-?do list|to do list)(?: dikhao| batao)?",
     "/todo"),
    (rf"what(?: is|'s) on my {TO_DO_LIST}", "/todo"),
    (r"(?:mark )?task (\d{1,3}) (?:as |is )?(?:done|complete|completed|finished|ho gaya)",
     r"/todo done \1"),
)


def command_from_request(request):
    """Turn "open youtube" or "remind me in 5 minutes to call Ali" into a command."""
    text = " ".join(request.split()).strip(" .!?").replace("’", "'")
    text = re.sub(r"^(hey |ok |okay )?jarvis[,:]? ", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(please|can you|could you) |,? (please|jarvis)$", "", text,
                  flags=re.IGNORECASE)
    lower_text = text.lower()
    if lower_text in STATUS_REQUESTS:
        return "/status"
    if lower_text in BRIEFING_REQUESTS:
        return "/briefing"

    match = (re.fullmatch(r"(?:open|launch|start) (?:the |my )?(.+?)(?: app| website)?", lower_text)
             or re.fullmatch(r"(.+?) (?:kholo|khol do|khol dein|open karo|open kardo)", lower_text))
    if match and find_openable(match[1]):
        return f"/open {find_openable(match[1])}"
    if match and not computer.folder_from(match[1]) and computer.find_programs(match[1]):
        return f"/open {match[1]}"

    match = re.fullmatch(r"(?:search google for|google search for) (.+)", text,
                         flags=re.IGNORECASE) \
        or re.fullmatch(r"google par (.+) (?:search karo|dhoondo|talash karo)", text,
                        flags=re.IGNORECASE)
    if match:
        return f"/search {match[1]}"
    match = re.fullmatch(r"(?:play|search youtube for) (.+?) on youtube", text,
                         flags=re.IGNORECASE) \
        or re.fullmatch(r"search youtube for (.+)", text, flags=re.IGNORECASE) \
        or re.fullmatch(r"youtube par (.+) (?:chalao|lagao|search karo)", text,
                        flags=re.IGNORECASE)
    if match:
        return f"/play {match[1]}"

    for pattern, command in OTHER_REQUESTS:
        match = re.fullmatch(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.expand(command)       # puts the found text into the command
    file_command = computer.file_command_from_request(text)
    if file_command:
        return file_command
    web_command = internet.command_from_request(text)
    if web_command:
        return web_command

    timer_text = re.sub(r"\b(?:an?|one|ek) (minute|hour|ghanta|ghante)\b", r"1 \1", text,
                        flags=re.IGNORECASE)
    for pattern in TIMER_REQUESTS:
        match = re.fullmatch(pattern, timer_text, flags=re.IGNORECASE)
        if match:
            reminder = match["text"] or ""
            duration = re.search(DURATION, timer_text.replace(reminder, "", 1) if reminder
                                 else timer_text, flags=re.IGNORECASE)
            return f"/timer {duration[0]} {reminder}".strip()
    name, _ = computer.wanted_program(text)        # "ok now open youtube"
    if name and find_openable(name):
        return f"/open {find_openable(name)}"
    return computer.program_command_from_request(text)


# ##############################################################################
# PART 2: NORMAL QUESTIONS
# ##############################################################################
# command_from_question("Lahore ka mausam?") returns "/weather Lahore".
# command_from_question("Pakistan ki news?") returns "/news Pakistan".
# command_from_question("Wikipedia par Allama Iqbal") returns "/wiki Allama Iqbal".
# Requests such as "open youtube" are recognised in part 1.
# For every other question it returns None, and the AI model answers.
#
# How it works: we know the usual words of such questions. The words that we do not
# know must be the subject: the city, or the topic of the news. They must stand
# together, and the words around them must fit. "Write a poem about the weather in
# Lahore" has unknown words in two places, so it goes to the AI model.
# Wikipedia is only used when the question names it.
#
# A missed question is better than a wrong answer, and only the subject is sent to
# the internet. A trained intent classifier can replace these rules later.


# ===== WORD LISTS ============================================================

def words(text):
    """Turn a line of words into a set."""
    return set(text.split())


QUESTION_WORDS = words("what whats how hows is are it will going to be kya")
TIME_WORDS = words("today tonight tomorrow now currently current outside this next week weekend "
                   "monday tuesday wednesday thursday friday saturday sunday "
                   "aaj aj kal abhi parson hafte")
MOOD_WORDS = words("kaisa kesa kaisi kesi kitna kitni how hows")
OTHER_WORDS = words("the like please tell show me give check update report forecast degree "
                    "degrees hai he h ho hoga hogi rahi raha hain batao bata btao do dikhao mujhe "
                    "rahega rahe ga haal hal ab zara jarvis hey hi right can could would you i "
                    "want need know any there get")
WORDS_AFTER_SUBJECT = words("ka ki ke mein mai me main may")           # "Lahore ka mausam"
COMMON_WORDS = QUESTION_WORDS | TIME_WORDS | MOOD_WORDS | OTHER_WORDS | WORDS_AFTER_SUBJECT

WEATHER_WORDS = words("weather temperature rain raining mausam mosam mausum barish baarish")
WORDS_BEFORE_CITY = words("in of for at")
WEATHER_CLUES = TIME_WORDS | MOOD_WORDS | words("the raining update report batao")
NOT_CITIES = words("explain define describe meaning space bad good nice hot cold winter summer "
                   "spring autumn general celsius fahrenheit water sun moon mars earth room my "
                   "your our a an acid heavy python science geography physics english urdu cpu "
                   "gpu body average normal boiling freezing extreme severe vs versus and or not "
                   "on with why when where who kyun kyon kaise kab kahan hoti hota movie film "
                   "song game news channel photo picture radar station satellite")

NEWS_WORDS = words("news headline headlines khabar khabren khabrein khabrain khabre khabron")
WORDS_BEFORE_TOPIC = words("about on of from in regarding for")
NEWS_CLUES = TIME_WORDS | words("the latest breaking top recent any headlines khabren khabrein "
                                "khabrain taza taaza update batao sunao suna show tell give")
OTHER_NEWS_WORDS = WORDS_BEFORE_TOPIC | NEWS_CLUES | words("baare bare new some koi")
NOT_TOPICS = words("explain define describe meaning write create make read watch translate "
                   "summarize summarise good bad fake happy sad old my your our his her their a "
                   "an that have has had got heard hear no not and or with why when where who "
                   "which whose does did was were kyun kyon kaise kab kahan mere meri mera paas "
                   "tumhari apni achi acha buri khush channel paper anchor reporter app api "
                   "website letter article python font vs versus")

EVENT_WORDS = words("happened happening hua")          # "What happened in Pakistan today?"
EVENT_PLACES = {"pakistan": "pakistan", "world": "world", "duniya": "world"}

WIKIPEDIA_NAMES = words("wikipedia wiki")
# These words are removed from both ends of the topic, but may stay inside it.
WORDS_AROUND_TOPIC = COMMON_WORDS | words(
    "par pe per se on from in about for of to a an and ke baare bare mutabiq according say says "
    "does do did search find look up open check dekho dekh dhoondo dhundo talash karo kar kro "
    "article page summary info information maloomat who was were kaun kon tha thay thi "
    "summarize summarise")
WORDS_BEFORE_WIKIPEDIA = words("on from in to search check open")      # "... on Wikipedia"
WORDS_AFTER_WIKIPEDIA = words("par pe per se mein mai me about for on say says page article "
                              "summary")                               # "Wikipedia par ..."
NOT_WIKIPEDIA_TOPICS = words("write create make edit editing read reading found saw heard explain "
                             "why when where which whose kyun kyon kaise kab kahan reliable "
                             "accurate trust true wrong correct better best worse vs versus many "
                             "articles pages owns owner founded founder founders invented started "
                             "works work use using used cite citation api app library module code "
                             "website site link account logo free it this that my mera meri mere "
                             "or not difference between have has access love hate thanks thank "
                             "down slow copy")

# Words of questions for the AI model that are also understood with a typing mistake.
CHAT_WORDS = ("explain", "define", "describe", "meaning", "translate", "summarize", "summarise",
              "celsius", "fahrenheit", "satellite", "founded")

MAX_QUESTION_WORDS = 14
MAX_CITY_WORDS = 4
MAX_TOPIC_WORDS = 6
MAX_WIKIPEDIA_WORDS = 8


# ===== MAIN FUNCTION =========================================================

def command_from_question(question):
    """Turn a Wikipedia, weather or news question into a command. None means: ask the AI model."""
    command = command_from_request(question)
    if command:
        return command
    question = question.replace("’", "'").replace("'s ", " ")          # "Lahore's weather"
    original = re.sub(r"[?!.;:\\\"()]", " ", question).split()
    if len(original) > MAX_QUESTION_WORDS:
        return None
    plain = [word.lower().strip(",'") for word in original]            # easier to compare

    if WIKIPEDIA_NAMES & set(plain):
        topic = find_wikipedia_topic(original, plain)
        return f"/wiki {topic}" if topic else None

    if WEATHER_WORDS & set(plain):
        city = find_subject(original, plain, WEATHER_WORDS, COMMON_WORDS | WORDS_BEFORE_CITY,
                            WORDS_BEFORE_CITY, NOT_CITIES, WEATHER_CLUES, MAX_CITY_WORDS)
        if city is not None:
            return f"/weather {city}".strip()

    if NEWS_WORDS & set(plain):
        topic = find_topic_after_about(original, plain)
        if topic is None:
            topic = find_subject(original, plain, NEWS_WORDS, COMMON_WORDS | OTHER_NEWS_WORDS,
                                 WORDS_BEFORE_TOPIC, NOT_TOPICS, NEWS_CLUES, MAX_TOPIC_WORDS)
        if topic is not None:
            return f"/news {topic}".strip()

    # "What happened in Pakistan today?" But "What happened in 1947?" is for the AI model.
    if EVENT_WORDS & set(plain) and words("today now aaj aj abhi") & set(plain):
        unknown = set(plain) - COMMON_WORDS - EVENT_WORDS - WORDS_BEFORE_TOPIC
        if len(unknown) == 1 and unknown <= set(EVENT_PLACES):
            return f"/news {EVENT_PLACES[unknown.pop()]}"
    return None


def is_misspelled_chat(command):
    """Whether a mistake hides that a question is for the AI model.

    "Explaain weather" is not about a city "Explaain": it means "explain weather".
    """
    if not command.startswith(("/weather ", "/news ", "/wiki ")):
        return False
    subject = command.split(maxsplit=1)[1].lower()
    return any(spelling.closest(word, CHAT_WORDS) for word in re.findall(r"[a-z]+", subject))


# ===== FINDING THE SUBJECT ===================================================

def find_subject(original, plain, main_words, known_words, words_before, blocked_words, clues,
                 max_words):
    """Find the city or the topic: the only words that we do not know.

    Returns None if the question does not fit, and "" if it fits but has no subject.
    """
    known_words = known_words | main_words
    unknown = [index for index, word in enumerate(plain) if word and word not in known_words]
    if not unknown:
        # "How is the weather?" fits, but "What is weather?" is for the AI model.
        return "" if len(plain) == 1 or clues & set(plain) else None

    first, last = unknown[0], unknown[-1]
    in_one_piece = len(unknown) == last - first + 1
    if not in_one_piece or len(unknown) > max_words or blocked_words & set(plain):
        return None

    # The words around the unknown part must show that it is the subject.
    word_before = plain[first - 1] if first > 0 else ""
    word_after = plain[last + 1] if last + 1 < len(plain) else ""
    is_short_request = not QUESTION_WORDS & set(plain)                 # "weather Lahore"
    if (word_before in words_before or word_after in WORDS_AFTER_SUBJECT
            or word_after in main_words or (word_before in main_words and is_short_request)):
        return " ".join(original[first:last + 1]).strip(",' ")
    return None


def find_topic_after_about(original, plain):
    """Find the topic in "news about ...". It may contain known words: "war in Ukraine"."""
    known_words = COMMON_WORDS | OTHER_NEWS_WORDS | NEWS_WORDS
    for index in range(1, len(plain)):
        if plain[index] == "about" and plain[index - 1] in NEWS_WORDS:
            start, end = index + 1, len(plain)
            while end > start and plain[end - 1] in known_words:       # "... today please"
                end -= 1
            while start < end and plain[start] == "the":
                start += 1
            topic_fits = 0 < end - start <= MAX_TOPIC_WORDS
            start_is_known = set(plain[:index]) <= known_words
            blocked = (NOT_TOPICS - {"and"}) & set(plain[start:end])      # "AI and jobs" is fine
            if topic_fits and start_is_known and not blocked:
                return " ".join(original[start:end]).strip(",' ")
    return None


def find_wikipedia_topic(original, plain):
    """Find the topic in "Wikipedia par Allama Iqbal" or "look up Lahore on Wikipedia"."""
    name = next(index for index, word in enumerate(plain) if word in WIKIPEDIA_NAMES)
    word_before = plain[name - 1] if name > 0 else ""
    word_after = plain[name + 1] if name + 1 < len(plain) else ""
    is_short_request = not QUESTION_WORDS & set(plain)                 # "Wikipedia Lahore"
    is_about_wikipedia = word_after in ("ka", "ki")                    # "Wikipedia ka logo"
    question_fits = (word_before in WORDS_BEFORE_WIKIPEDIA or word_after in WORDS_AFTER_WIKIPEDIA
                     or "mutabiq" in plain or is_short_request)
    if not question_fits or is_about_wikipedia or NOT_WIKIPEDIA_TOPICS & set(plain):
        return None

    # The topic is either before or after the word Wikipedia, but not on both sides.
    topics = []
    for start, end in ((0, name), (name + 1, len(plain))):
        while start < end and plain[start] in WORDS_AROUND_TOPIC | {""}:
            start += 1
        while end > start and plain[end - 1] in WORDS_AROUND_TOPIC | {""}:
            end -= 1
        if start < end:
            topics.append(original[start:end])
    if len(topics) != 1 or len(topics[0]) > MAX_WIKIPEDIA_WORDS:
        return None
    return " ".join(topics[0]).strip(",' ")
