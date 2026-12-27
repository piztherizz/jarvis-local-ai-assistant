<div align="center">

# J.A.R.V.I.S – Local AI Assistant for Windows

**A private desktop AI assistant with offline voice input, live information and a film-style interface.**

Python 3.11 · Windows 10 and 11 · Local AI with Ollama · No API keys

[Features](#features) · [Quick start](#quick-start) · [Examples](#examples) · [How it works](#how-it-works) · [Privacy](#privacy-and-safety)

![JARVIS, a local AI assistant for Windows, answering a weather question and a question to the local AI model](docs/screenshot.png)

</div>

JARVIS is a desktop assistant written in Python. The AI model runs on your own computer with
[Ollama](https://ollama.com), so there is no subscription, no API key and no cloud AI. Speech is
recognised offline too. The internet is used only for things that need it, such as the weather.

## Features

- **Local AI chat** with `qwen2.5:3b`. Replies appear while they are written, and can be stopped.
- **Voice** – offline speech recognition with Vosk, and spoken replies with a Windows voice.
- **Live information with sources** – weather, news, Wikipedia and Stack Overflow, without API keys.
- **Computer control** – open programs and files, search file names, volume, music keys, screenshots.
- **Videos** – play local videos inside JARVIS and control them by text or voice.
- **Everyday tools** – notes, to-do list, timers, calculator and a daily briefing.
- **Forgiving input** – "whats the wather in london" is understood, and so is "Lahore ka mausam?".
- **Live dashboard** – processor, memory, graphics card, and the speed of the AI model.

## Quick start

You need Windows 10 or 11 (64-bit), about 8 GB of free space (mostly for Ollama and the model),
and these two free programs:

- [Python 3.11](https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe) (64-bit)
- [Ollama](https://ollama.com/download)

**1. Download JARVIS:** press **Code → Download ZIP** on this page and unpack it, or use `git clone`.

**2. Double-click `setup.bat`** once. It installs the Python packages, the speech recognition and the
AI model (about 2 GB). If Python or Ollama is missing, it opens the official download for you.

**3. Double-click `start_jarvis.bat`** to start JARVIS.

To play videos, also install [VLC media player](https://www.videolan.org) (64-bit).

Windows may warn about files from the internet. Both `.bat` files are short, and you can read them
with a text editor first. Python packages go only into the JARVIS folder.

<details>
<summary>Install by hand, with Conda</summary>

```
conda create -n jarvis python=3.11
conda activate jarvis
pip install requests==2.34.2
pip install --target libraries/packages -r requirements.txt
ollama pull qwen2.5:3b
python main.py
```

For voice input, download `vosk-model-small-en-us-0.15` from the
[Vosk models page](https://alphacephei.com/vosk/models), and unpack it into `libraries/models`.

</details>

A graphics card is not required, but it makes the AI replies much faster.

## Examples

| Type or say | What happens |
|---|---|
| `Why is the sky blue?` | The local AI model answers |
| `weather in London` | Current weather and a 7-day forecast |
| `latest technology news` | Headlines with links to their sources |
| `open chrome` | Opens an installed program |
| `remind me in 10 minutes to call Ali` | Sets a timer |
| `set the volume to 40` | Changes the volume of Windows |
| `/calc (18 + 24) * 3.5` | Calculates safely, without the AI model |
| `/help` | Shows every command |

## How it works

A sentence is first compared with simple, readable rules. Clear requests, such as weather or
opening a program, are handled directly by Python. Everything else goes to the local AI model.

| File | Purpose |
|---|---|
| `setup.bat`, `jarvis/setup.py` | Install everything JARVIS needs |
| `start_jarvis.bat`, `main.py` | Start JARVIS |
| `jarvis/interface.py` | The window, made with Tkinter |
| `jarvis/assistant.py` | AI chat, history, notes, and one function for every command |
| `jarvis/commands.py` | Turns sentences into commands |
| `jarvis/spelling.py` | Understands typing mistakes |
| `jarvis/internet.py` | Weather, news, Wikipedia and web search |
| `jarvis/computer.py` | Files, programs, volume and screenshots |
| `jarvis/voice.py` | Speaking and listening |
| `jarvis/video.py` | Videos with VLC |

## Questions

**Does it work offline?** Yes, after the set-up. AI chat, voice, files, videos and commands work
without internet. Only weather, news, Wikipedia and web search need a connection.

**Does it cost anything?** No. There is no subscription and no API key.

**Do I need a graphics card?** No. The model also runs on the processor, only slower.

**Can I use another model?** Yes. Download it with `ollama pull`, and change `MODEL` in
`jarvis/assistant.py`. JARVIS was tested only with `qwen2.5:3b`.

## Privacy and safety

- Conversations and notes stay on your computer, in the folder `data`.
- The microphone is used only after you press **MIC**.
- For online features, only the city, topic or search words are sent, never your notes or chat history.
- Text written by the AI model is never executed as code or as a command.

## Known limitations

- Voice input understands English only, and works better for commands than for free questions.
- `qwen2.5:3b` is a small model and can make mistakes. Check important answers.
- Web search covers Wikipedia, Google News and Stack Overflow, not the whole web.

## Feedback

Found a problem or have an idea? Please open an issue. If JARVIS is useful to you, a star helps
other people to find it.

## Credits

Built with [Ollama](https://ollama.com), [Qwen2.5](https://ollama.com/library/qwen2.5),
[Vosk](https://alphacephei.com/vosk/), [python-vlc](https://pypi.org/project/python-vlc/) and
[VLC](https://www.videolan.org). Weather by MET Norway and Open-Meteo. News by Google News and the
publishers named with each headline. These belong to their owners and have their own licences.

This is an independent student project. It is not connected with or approved by Marvel or Disney.

## Copyright and license

Copyright © 2026 [piztherizz](https://github.com/piztherizz). All rights reserved.

You are welcome to download JARVIS, use it, and do non-commercial research with it. When you publish
something about it, please name the author: **Cite this repository** on this page gives you the text.
Redistributing or selling JARVIS, or presenting it as your own work, needs written permission. See
[LICENSE](LICENSE) for the full terms.
