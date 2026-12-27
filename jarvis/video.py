# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
Playing videos
==============

    /video holiday          finds a video with this name and plays it
    /video 2                plays number 2 of the last list
    /video pause            also: resume, stop, forward 30, back 10, goto 90,
                            fullscreen, window, volume 50, time

The engine of VLC media player plays the video, so VLC must be installed. The small
package python-vlc connects it with Python. It is in the "libraries" folder. Only files
on this computer are played. The window itself is in interface.py (VideoWindow).
"""

import os
import re
import sys
import threading

from jarvis import computer
from jarvis.voice import PACKAGES_FOLDER


# ===== SETTINGS ==============================================================

START_VOLUME = 80                  # from 0 to 100
QUIET_PART = 0.25                  # how loud a video stays while someone speaks
NORMAL_JUMP = 10                   # seconds, when no time was said
PLAYABLE = computer.TYPES["video"] | computer.TYPES["music"]


class VideoError(Exception):
    """A problem with playing, explained for the user."""


# ===== THE PLAYER ============================================================

class Player:
    """Plays one file at a time with the engine of VLC."""

    def __init__(self):
        self.vlc = self.instance = self.player = None
        self.is_open = False                   # True while the video window exists
        self.name = ""
        self.volume = START_VOLUME
        self.lock = threading.Lock()           # starting and stopping must not overlap

    def load(self):
        """Load VLC. Only the first call needs time."""
        with self.lock:
            if self.player:
                return
            if str(PACKAGES_FOLDER) not in sys.path:
                sys.path.append(str(PACKAGES_FOLDER))
            old_folder = os.getcwd()           # python-vlc changes it while it loads
            try:
                import vlc
                self.instance = vlc.Instance("--quiet", "--no-video-title-show",
                                             "--no-metadata-network-access")
                self.player = self.instance.media_player_new()
            except ImportError as error:
                raise VideoError("The package python-vlc is missing in the folder "
                                 "'libraries/packages'.") from error
            except (Exception, SystemExit) as error:     # python-vlc raises both
                raise VideoError("VLC media player could not be loaded. Please install the "
                                 "64-bit version of VLC.") from error
            finally:
                os.chdir(old_folder)
            self.vlc = vlc
            # Keys and clicks go to the JARVIS window, not to VLC.
            self.player.video_set_key_input(False)
            self.player.video_set_mouse_input(False)

    def play(self, path, window_id):
        """Play a file inside a window. Can wait for VLC, so call it from a thread."""
        with self.lock:
            media = self.instance.media_new_path(path)
            self.player.set_hwnd(window_id)
            self.player.set_media(media)
            media.release()
            self.player.play()

    def stop(self):
        """Stop and wait until VLC has finished. Call it from a thread, never from the window:
        VLC waits for the window here, so both would wait for each other."""
        with self.lock:
            if self.player:
                self.player.stop()

    def state(self):
        """playing, paused, ended, failed or waiting."""
        states = self.vlc.State
        return {states.Playing: "playing", states.Paused: "paused", states.Ended: "ended",
                states.Error: "failed"}.get(self.player.get_state(), "waiting")

    def times(self):
        """The position and the length in seconds. The length is 0 if it is not known."""
        return (max(self.player.get_time(), 0) / 1000, max(self.player.get_length(), 0) / 1000)

    def set_loudness(self, quietly):
        """Set the volume, lower while someone speaks. VLC forgets it when a video starts."""
        wanted = round(self.volume * (QUIET_PART if quietly else 1))
        if self.player.audio_get_volume() != wanted:
            self.player.audio_set_volume(wanted)

    def pause(self, paused):
        """Pause or continue."""
        self.player.set_pause(1 if paused else 0)

    def jump_to(self, seconds):
        """Go to a time, but not past the end. Returns the new time."""
        _, length = self.times()
        seconds = max(seconds, 0)
        if length:
            seconds = min(seconds, max(length - 1, 0))
        self.player.set_time(round(seconds * 1000))
        return seconds


def describe_time(seconds):
    """Write 3725 seconds as 1:02:05."""
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


# ===== CONTROLLING A VIDEO ===================================================

CONTROL = re.compile(r"(pause|resume|stop|time|fullscreen|window|volume|forward|back|goto)"
                     r"(?: (\d{1,5}))?", re.IGNORECASE)


def is_control(text):
    """Whether the text after /video controls a video, and is not the name of one."""
    return not text.strip() or bool(CONTROL.fullmatch(text.strip()))


def control(player, text, title, change_window):
    """Do what the user wants, and return what JARVIS says.

    change_window("stop", "fullscreen" or "window") is done by the window itself.
    """
    if not player.is_open:
        return f"No video is open, {title}. Example: /video holiday"
    match = CONTROL.fullmatch(text.strip() or "time")
    action, number = match[1].lower(), match[2] and int(match[2])
    position, length = player.times()
    if action in ("stop", "fullscreen", "window"):
        change_window(action)
        return {"stop": f"Video closed, {title}.", "fullscreen": f"Full screen, {title}.",
                "window": f"Back to the window, {title}."}[action]
    if action == "volume":
        if number is None or number > 100:
            return f"The video volume is {player.volume}, {title}. Choose a number up to 100."
        player.volume = number
        return f"Video volume {number}, {title}."
    if action in ("pause", "resume"):
        player.pause(action == "pause")
        return f"{'Paused' if action == 'pause' else 'Playing again'}, {title}."
    if action == "time":
        return (f"{player.name}: {describe_time(position)}"
                + (f" of {describe_time(length)}." if length else "."))
    if action == "goto" and number is None:
        return f"Tell me the time in seconds, {title}. Example: /video goto 90"
    jump = NORMAL_JUMP if number is None else number
    target = {"forward": position + jump, "back": position - jump, "goto": jump}[action]
    return f"Now at {describe_time(player.jump_to(target))}, {title}."


# ===== UNDERSTANDING NORMAL REQUESTS =========================================

TIME = r"(\d{1,4}) ?(seconds?|secs?|minutes?|mins?)"
THE_VIDEO = r"(?: (?:the |this )?(?:video|movie|film|song))?"
# Only used while a video is open: "stop" alone means the video then.
CONTROL_REQUESTS = (
    (rf"pause{THE_VIDEO}|(?:video )?(?:roko|rok do|pause karo)", "pause"),
    (rf"(?:resume|continue|unpause|play){THE_VIDEO}|(?:video )?(?:chalao|chala do)", "resume"),
    (rf"(?:stop|close|end|exit){THE_VIDEO}|(?:video )?band (?:karo|kar do|kardo)", "stop"),
    (r"(?:go |make it |video )?(?:to )?full ?screen(?: karo)?", "fullscreen"),
    (r"(?:exit|leave|close|stop|end) full ?screen", "window"),
    (r"(?:start over|restart|start again|play it again)(?: the video)?", "goto 0"),
    (r"how much (?:time )?is left|how long is (?:the|this) video", "time"),
    (r"(?:go |skip |jump )?(?:forward|ahead)|skip", "forward"),
    (r"(?:go |skip |jump )?back(?:ward)?|rewind", "back"),
    (r"(?:set )?(?:the )?video volume (?:to )?(\d{1,3})(?: ?%| percent)?", r"volume \1"),
)
TIME_REQUESTS = (
    (rf"(?:go |skip |jump |move )?(?:forward|ahead)(?: by)? {TIME}", "forward"),
    (rf"skip {TIME}|{TIME} (?:aage|agay)(?: karo)?", "forward"),
    (rf"(?:(?:go |skip |jump |move )?back(?:ward)?|rewind)(?: by)? {TIME}", "back"),
    (rf"{TIME} (?:peeche|peechay|pichay)(?: karo)?", "back"),
    (rf"(?:go|jump|skip) to {TIME}", "goto"),
)
PLAY_REQUESTS = (r"play (.+)", r"(.+) (?:chalao|chala do|chala dein|play karo)")


def command_from_request(text, is_open):
    """Turn "play the holiday video" or "go back 10 seconds" into a command, or None."""
    text = " ".join(text.lower().split()).strip(" .!?")
    text = re.sub(r"^(?:hey |ok |okay )?jarvis[,:]? |^(?:please|can you|could you) "
                  r"|,? (?:please|jarvis)$", "", text)
    if is_open:
        for pattern, command in CONTROL_REQUESTS:
            match = re.fullmatch(pattern, text)
            if match:
                return "/video " + match.expand(command)
        for pattern, action in TIME_REQUESTS:
            match = re.fullmatch(pattern, text)
            if match:
                number, unit = [group for group in match.groups() if group]
                return f"/video {action} {int(number) * (60 if unit.startswith('m') else 1)}"
        match = re.fullmatch(r"(?:go|jump|skip) to (\d{1,3}):(\d\d)", text)
        if match:
            return f"/video goto {int(match[1]) * 60 + int(match[2])}"

    for pattern in PLAY_REQUESTS:
        match = re.fullmatch(pattern, text)
        if not match or re.search(r"\b(youtube|online|internet|spotify)\b", text):
            continue
        wanted = re.sub(r" (?:in|on|with) vlc(?: player)?$", "", match[1])
        if computer.number_from(wanted):
            return f"/video {computer.number_from(wanted)}"
        if re.search(r"\b(videos?|movies?|films?|songs?)\b", wanted) or wanted != match[1]:
            return f"/video {wanted}"
    return None
