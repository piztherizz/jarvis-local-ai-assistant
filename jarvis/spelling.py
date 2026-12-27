# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
Typing mistakes
===============

first_command("whats the wather in lahore", understand) finds the word "wather", tries the
sentence again with "weather", and returns the command: /weather lahore

A sentence is only changed when it has no meaning for JARVIS as it is, and the change is
only used when the result is a command. Every other sentence goes to the AI model exactly
as it was typed.
"""

import re


# ===== WORD LISTS ============================================================

# The words that commands are made of. A word that is almost one of these is corrected.
# To let JARVIS repair another word, add it here.
COMMAND_WORDS = (
    "weather temperature forecast raining mausam mosam barish news headlines headline khabar "
    "khabrein khabren wikipedia today tomorrow tonight yesterday week monday tuesday wednesday "
    "thursday friday saturday sunday open launch start play pause resume stop close next "
    "previous search find show volume mute unmute screenshot lock computer laptop timer remind "
    "minute minutes second seconds hour hours briefing status system report good morning "
    "youtube google notepad calculator settings camera explorer manager task whatsapp github "
    "gmail chrome paint downloads documents desktop pictures picture videos video movie music "
    "folder file files presentation latest internet online song track screen screenshots "
    "forward back full list installed applications programs what from about tell give "
    "please world pakistan karo batao dikhao kholo chalao dhoondo lagao barhao awaz yaad baad "
    "kaisa take".split())

# Correct English words that look like a command word. They are never changed.
REAL_WORDS = set(
    "abort application away baat backs bad bald band bank bark bead beck black breeding "
    "breezing bridging bringing buck calculate calculated calculates calculation cameras chroma "
    "clone closed closer closes closet clove commute commuted commuter compete compiler "
    "completer composer compute computed computers desktops document documented download "
    "downloaded downloader employer explode exploded explore explored explorers explores fall "
    "fell fend fiend fike filed fill fills film films fin finds fine fined fins fire fires five "
    "flies folded fond forearm forecasts foremost forest foreword form forwarded forwards fro "
    "frog fuel fully fund furl gave given gives goad god gold goods goody grail heading "
    "headings healing inherent install installer installs instilled intent interact intercept "
    "interest intern internal interpret intranet karen karl lack laptops last latent lick lift "
    "lint lisa lists liszt lit locks look lost luck lunch lust manage managed managers manages "
    "manger manner marking mate meaning merging mining mints minus minuses minutest moaning "
    "mocking molding monger mounting mourning move movies moving mule muse muted mutes neat "
    "nest net nets new newt noted notepads omen opens oven pain pains paints pakistani pant "
    "parisian parse pasture paused pauses pay pint plan plays pleased pleaser pleases point "
    "posture pray precious presentations preservation previews previously print program "
    "programme programmes progress puncture racing raging railing raising ranking ranting "
    "rating reigning remaining remand reminds reports resort resumed resumes retaining retort "
    "rewind riding ringing rising ruining running sang scones screens seating secondly sends "
    "setting shoe shop shot shown shows showy sing sitting sittings slow smart snow son songs "
    "sons sow star stare stark stars starts stat states stats statue statues step stings stoop "
    "stops stow strat strings stuart sturdy sundae sung systems tack tale talk tall tame tamer "
    "tank tape tasks tax teal tells temperate temperatures tier tiger tight till timber time "
    "timed timers times toe toll tone trace tracks tract trick truck tube tusk watcher water "
    "weak wealthier wearer weathered weaver weed weeks weep welter wheat wheats whether whit "
    "whither wikimedia wikipedias word worlds would yard".split())

# Common short forms, and mistakes in words that are too short to compare.
SHORT_MISTAKES = {"teh": "the", "hte": "the", "wht": "what", "whts": "what's", "whats": "what's",
                  "opn": "open", "opne": "open", "plz": "please", "pls": "please",
                  "tmrw": "tomorrow", "tmrrw": "tomorrow", "vid": "video", "vids": "videos",
                  "pics": "pictures", "ss": "screenshot", "yt": "youtube"}

# In these commands the user writes a text of their own, so as little as possible is changed.
COMMANDS_WITH_OWN_TEXT = ("/todo", "/timer", "/web", "/search", "/play", "/wiki", "/remember")


# ===== COMPARING WORDS =======================================================

def count_mistakes(typed, word):
    """How many letters are missing, extra, wrong or swapped. "wather" and "weather": 1."""
    # Row i holds the number of mistakes between the first i letters and each start of `word`.
    rows = [list(range(len(word) + 1))]
    for i, letter in enumerate(typed, 1):
        row = [i]
        for j, wanted in enumerate(word, 1):
            mistakes = min(rows[i - 1][j] + 1,                         # an extra letter
                           row[j - 1] + 1,                             # a missing letter
                           rows[i - 1][j - 1] + (letter != wanted))    # a wrong letter
            is_swapped = i > 1 and j > 1 and letter == word[j - 2] and typed[i - 2] == wanted
            if is_swapped:                                             # "opne" for "open"
                mistakes = min(mistakes, rows[i - 2][j - 2] + 1)
            row.append(mistakes)
        rows.append(row)
    return rows[-1][-1]


def closest(typed, known_words):
    """Return the known word that was probably meant, or None. Longer words may differ more."""
    typed = typed.lower()
    found, best = None, (3, False)
    for word in known_words:
        allowed = 2 if len(word) >= 7 else 1 if len(word) >= 4 else 0
        # People rarely get the first letter wrong, but they do swap the first two.
        same_start = typed[:1] == word[:1] or typed[:2] == word[1::-1]
        if not same_start or abs(len(typed) - len(word)) > allowed or len(typed) < 3:
            continue
        # If two words fit equally well, the one with the same last letter wins.
        mistakes = (count_mistakes(typed, word), typed[-1] != word[-1])
        if mistakes[0] <= allowed and mistakes < best:
            found, best = word, mistakes
    return found


# ===== CORRECTING SENTENCES ==================================================

def find_mistakes(text):
    """Return the probable mistakes as a list of (start, end, correct word)."""
    mistakes = []
    for match in re.finditer(r"[A-Za-z]+", text):
        word = match[0].lower()
        if word in COMMAND_WORDS or word in REAL_WORDS:
            continue
        correct = SHORT_MISTAKES.get(word) or closest(word, COMMAND_WORDS)
        if correct:
            mistakes.append((match.start(), match.end(), correct))
    return mistakes


def correct(text, mistakes=None):
    """Return the text with its mistakes corrected."""
    mistakes = find_mistakes(text) if mistakes is None else mistakes
    for start, end, word in reversed(mistakes):        # from the end, so positions stay right
        text = text[:start] + word + text[end:]
    return text


def first_command(text, understand):
    """Turn a sentence into a command, if necessary after correcting it. None: ask the AI model.

    understand(sentence) returns the command for a sentence, or None.
    """
    command = understand(text)
    if command and not may_be_wrong(command):
        return command

    mistakes = find_mistakes(text)
    if mistakes:
        better = understand(correct(text, mistakes))
        if better and better.split()[0] in COMMANDS_WITH_OWN_TEXT:
            for mistake in mistakes:                   # perhaps one correction is enough
                smaller = understand(correct(text, [mistake]))
                if smaller and smaller.split()[0] == better.split()[0] \
                        and len(smaller) <= len(better):
                    better = smaller
                    break
        if better and (not command or is_improvement(command, better)):
            return better

    # "whether" is a correct word, so it only means the weather if a city follows.
    if not command and re.search(r"\bwhether\b", text, flags=re.IGNORECASE):
        better = understand(re.sub(r"\bwhether\b", "weather", correct(text), flags=re.IGNORECASE))
        if better and better.startswith("/weather "):
            return better
    return command


def may_be_wrong(command):
    """Whether a mistake can hide in what follows: "/weather lahore tomorow"."""
    return command.startswith(("/find ", "/weather ", "/news ", "/wiki ", "/web "))


def is_improvement(command, better):
    """Whether the corrected sentence gives a clearer command than the original one."""
    old_name, new_name = command.split()[0], better.split()[0]
    if old_name == "/find":                            # "open file exploere"
        return True
    if old_name == "/web":                             # "look up lahore on wikpedia"
        return new_name in ("/wiki", "/search", "/play")
    return old_name == new_name and len(better) < len(command)
