# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
Set-up of J.A.R.V.I.S
=====================

setup.bat runs this file once on a new computer. It downloads what JARVIS needs into the
JARVIS folder. Parts that are already there are skipped, so it is safe to run it again.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
ENVIRONMENT = PROJECT / ".venv"                # JARVIS's own Python packages
PACKAGES = PROJECT / "libraries" / "packages"  # packages for voice and video
MODELS = PROJECT / "libraries" / "models"

SPEECH_MODEL = "vosk-model-small-en-us-0.15"
SPEECH_MODEL_URL = f"https://alphacephei.com/vosk/models/{SPEECH_MODEL}.zip"
# The checksum of the tested file. A damaged or changed download is not used.
SPEECH_MODEL_SHA256 = "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"

AI_MODEL = "qwen2.5:3b"
OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_PAGE = "https://ollama.com/download"


class SetupError(Exception):
    """A step failed. The text explains the problem to the user."""


# ===== 1. PYTHON PACKAGES ====================================================

def pip_install(python, *arguments):
    """Install packages with pip. Returns whether it worked."""
    command = [str(python), "-m", "pip", "install", "--disable-pip-version-check", *arguments]
    return subprocess.run(command).returncode == 0


def needed_version(package):
    """The line of a package in requirements.txt, such as "requests==2.34.2"."""
    for line in (PROJECT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith(package + "=="):
            return line.strip()
    raise SetupError(f"{package} is missing in requirements.txt.")


def prepare_python():
    """Make a Python environment for JARVIS only, so other programs are not changed."""
    folder = Path(sys.prefix)
    if folder == ENVIRONMENT or (folder.name == "jarvis" and folder.parent.name == "envs"):
        python = Path(sys.executable)          # JARVIS has its own Python already
    else:
        python = ENVIRONMENT / "Scripts" / "python.exe"
        # "--clear" also repairs an environment that was only made halfway.
        command = [sys.executable, "-m", "venv", "--clear", str(ENVIRONMENT)]
        if subprocess.run(command).returncode != 0:
            raise SetupError(f"The folder {ENVIRONMENT} could not be made.")
    has_requests = subprocess.run([str(python), "-c", "import requests"],
                                  stderr=subprocess.DEVNULL).returncode == 0
    if not has_requests and not pip_install(python, needed_version("requests")):
        raise SetupError("The Python packages could not be downloaded. Please check the "
                         "internet connection.")
    return python


def install_voice_and_video(python):
    """Install the packages for voice input and videos. Returns whether they are there."""
    files = ("vosk", "sounddevice.py", "vlc.py")
    if all((PACKAGES / name).exists() for name in files):
        return True
    return pip_install(python, "--upgrade", "--target", str(PACKAGES),
                       "-r", str(PROJECT / "requirements.txt"))


# ===== 2. SPEECH MODEL =======================================================

def download(url, target):
    """Download a file, show the progress, and return its checksum."""
    checksum, received = hashlib.sha256(), 0
    with urllib.request.urlopen(url, timeout=30) as response, open(target, "wb") as file:
        size = int(response.headers.get("Content-Length") or 0)
        while part := response.read(256 * 1024):
            file.write(part)
            checksum.update(part)
            received += len(part)
            if size:
                print(f"\r  {100 * received // size}%", end="", flush=True)
    print()
    return checksum.hexdigest()


def install_speech_model():
    """Download the English speech model. Returns whether it is there."""
    if (MODELS / SPEECH_MODEL / "am").is_dir():
        return True
    MODELS.mkdir(parents=True, exist_ok=True)
    archive, unpacked = MODELS / "download.zip", MODELS / "unpacked"
    try:
        if download(SPEECH_MODEL_URL, archive) != SPEECH_MODEL_SHA256:
            print("  The download was damaged.")
            return False
        with zipfile.ZipFile(archive) as file:
            file.extractall(unpacked)
        # The model gets its real name last, so a half unpacked model is never used.
        os.replace(unpacked / SPEECH_MODEL, MODELS / SPEECH_MODEL)
        return True
    except (OSError, zipfile.BadZipFile) as error:
        print(f"  {error}")
        return False
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(unpacked, ignore_errors=True)


# ===== 3. LOCAL AI ===========================================================

def find_ollama():
    """Find the program Ollama. Returns None if it is not installed."""
    usual_place = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
    return str(usual_place) if usual_place.is_file() else shutil.which("ollama")


def installed_ai_models():
    """The names of the models in Ollama. Returns None if Ollama does not answer."""
    # Ollama runs on this computer, so a proxy must not be used.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{OLLAMA_URL}/api/tags", timeout=5) as response:
            return [model["name"] for model in json.load(response)["models"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def install_ai_model():
    """Download the AI model with Ollama. Returns whether it is there."""
    models = installed_ai_models()
    if models is not None and AI_MODEL in models:
        return True
    ollama = find_ollama()
    if not ollama:
        print(f"  Ollama is not installed. Its page opens now: {OLLAMA_PAGE}")
        print("  Install it, and then start setup.bat again.")
        webbrowser.open(OLLAMA_PAGE)
        return False
    if models is None:
        subprocess.Popen([ollama, "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(20):
            time.sleep(1)
            models = installed_ai_models()
            if models is not None:
                break
        if models is not None and AI_MODEL in models:
            return True
    return subprocess.run([ollama, "pull", AI_MODEL]).returncode == 0


# ===== 4. ALL STEPS ==========================================================

def main():
    """Run every step, and say at the end what works."""
    print("[1/4] Python packages")
    try:
        python = prepare_python()
    except SetupError as error:
        print(f"\nThe set-up could not continue. {error}")
        return 1
    print("[2/4] Voice and video packages")
    packages = install_voice_and_video(python)
    print("[3/4] Speech model (40 MB)")
    speech = install_speech_model()
    print("[4/4] AI model (about 2 GB, this can take a while)")
    ai = install_ai_model()

    print("\nResult")
    results = (("JARVIS window and commands", True), ("Voice input", packages and speech),
               ("Videos (VLC media player is needed too)", packages), ("Local AI", ai))
    for name, is_ready in results:
        print(f"  {'ready    ' if is_ready else 'NOT READY'}  {name}")
    if packages and speech and ai:
        print("\nEverything is ready. Start JARVIS with start_jarvis.bat.")
        return 0
    print("\nJARVIS can start, but not everything works yet. Start setup.bat again to complete it.")
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped. Start setup.bat again to continue.")
        sys.exit(1)
