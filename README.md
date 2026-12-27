# J.A.R.V.I.S

A local-first AI assistant for Windows with text, voice and live information. The AI runs on
the computer itself with [Ollama](https://ollama.com) and the model `qwen2.5:3b`: no cloud AI,
no API keys, no costs. University project, written in Python with Tkinter.

## What it can do

- **Conversation** with a local AI model, with saved history and notes.
- **Voice:** spoken replies, and offline voice input after pressing MIC.
- **Live information with sources:** weather, news, Wikipedia and web search.
- **Computer:** opens installed programs, finds and opens files, volume, screenshots, to-do list.
- **Videos** in its own window, with VLC.
- **Typing mistakes:** "wather in lahore" is understood as a weather question.

Type `/help` in JARVIS to see every command.

## Set-up

Needed: Windows 10 or 11 and [Miniconda](https://www.anaconda.com/download). [VLC](https://www.videolan.org)
is only needed for videos.

1. Install [Ollama](https://ollama.com/download) and get the model:

   ```
   ollama pull qwen2.5:3b
   ```

2. In the project folder, make the Python environment and install the packages:

   ```
   conda create -n jarvis python=3.11
   conda activate jarvis
   pip install requests==2.34.2
   pip install --target libraries/packages -r requirements.txt
   ```

3. For voice input, download `vosk-model-small-en-us-0.15` from
   [the Vosk models page](https://alphacephei.com/vosk/models) and unpack it, so that the folder
   `libraries/models/vosk-model-small-en-us-0.15` exists.

4. Start JARVIS with `start_jarvis.bat`, or with `python main.py`.

## USB version

`python usb/make_usb.py` makes a folder with Python, Ollama, the model and VLC inside. It is about
2.2 GB, and starts with `RUN_JARVIS.bat` without installing anything.

## Files

| File | Purpose |
|---|---|
| `main.py` | Starts JARVIS |
| `jarvis/interface.py` | The window |
| `jarvis/assistant.py` | AI chat, history, notes, and one function for every command |
| `jarvis/commands.py` | Turns sentences into commands |
| `jarvis/spelling.py` | Understands typing mistakes |
| `jarvis/internet.py` | Weather, news, Wikipedia and web search |
| `jarvis/computer.py` | Files, programs, volume and screenshots |
| `jarvis/voice.py` | Speaking and listening |
| `jarvis/video.py` | Videos with VLC |
| `usb/` | Makes and starts the USB version |
| `test_ai.py` | The first small test of Ollama |

`JARVIS_REPORT.md` describes the development, the tests and the known limitations.

## Privacy and safety

- The conversation and notes stay in the folder `data`, which is not part of this repository.
- The microphone is used only after pressing MIC, and speech is recognised offline.
- Text written by the AI is never executed as a command or as code.

## Sources

Ollama, Qwen2.5, Vosk, python-vlc and VLC belong to their authors and have their own licences.
Weather: MET Norway and Open-Meteo. News: Google News. Knowledge: Wikipedia and Stack Exchange.
