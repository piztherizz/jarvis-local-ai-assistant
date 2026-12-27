# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
J.A.R.V.I.S - A Hybrid Personal AI Assistant with Voice and Text Interaction
============================================================================

This file only starts JARVIS. To start it, type: python main.py

The code is in the folder "jarvis":

    interface.py   the window: panels, visualizer, conversation and video window
    assistant.py   AI chat, history, notes, and one function for every command
    commands.py    turns sentences such as "Lahore ka mausam?" into commands
    spelling.py    understands words with typing mistakes, such as "wather"
    internet.py    weather, news, Wikipedia and web search
    computer.py    files, installed programs, volume and screenshots
    voice.py       speaking and listening
    video.py       playing videos with VLC
    setup.py       downloads what JARVIS needs, started by setup.bat

"libraries" holds the packages and the speech model of others, and "data" holds the
saved conversation, notes and settings.
"""

import ctypes
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

NEEDED_PYTHON = (3, 11)            # the packages in "libraries" are made for this version


def find_jarvis_python():
    """Find the Python made by setup.bat, or the Conda environment "jarvis", or None."""
    # pythonw.exe is the same Python without a terminal window.
    program = "pythonw.exe" if sys.executable.lower().endswith("pythonw.exe") else "python.exe"
    places = [Path(__file__).resolve().parent / ".venv" / "Scripts"]
    places += [Path.home() / name / "envs" / "jarvis" for name in ("miniconda3", "anaconda3")]
    for place in places:
        path = place / program
        if path.is_file():
            return path
    return None


def start_with_right_python():
    """Another Python was used: start JARVIS again with the right one."""
    python = find_jarvis_python()
    # JARVIS_RESTARTED makes sure that this happens only once.
    if python and "JARVIS_RESTARTED" not in os.environ:
        result = subprocess.run([str(python), os.path.abspath(__file__)],
                                env={**os.environ, "JARVIS_RESTARTED": "1"})
        return result.returncode
    message = "JARVIS is not installed completely. Please start setup.bat first."
    print(message)
    ctypes.windll.user32.MessageBoxW(None, message, "J.A.R.V.I.S", 0)
    return 1


if __name__ == "__main__":
    has_requests = importlib.util.find_spec("requests") is not None
    if sys.version_info[:2] != NEEDED_PYTHON or not has_requests:
        sys.exit(start_with_right_python())
    os.environ.pop("JARVIS_RESTARTED", None)       # programs opened by JARVIS must not get it

    from jarvis import interface   # only now, because it needs the right Python
    interface.main()
