<p align="center">
  <img src="docs/banner.svg" alt="Zov: an AI helper next to your cursor, on Linux" width="100%">
</p>

<p align="center">
  <b>Zov</b> (say <i>zohv</i>, Russian for <i>the call</i>) is an AI helper that lives next to your cursor on Linux.
  <br>
  Linux · X11 · MIT
</p>

---

Press a key and ask about anything on your screen, or hold a key and just say it. The answer streams into a small bubble next to your cursor, and if Zov wants to show you something, it points at it. It can also write the message you're struggling with and type it into the right box for you, or hand a coding job to Claude Code.

## What it does

Zov has three modes. It always starts in **Vision**. Switch modes with **Alt+1 / Alt+2 / Alt+3** or the switch on the input bar.

### Vision: ask about your screen

- Takes a screenshot and sends it, [blacked out](#screen-privacy), with your question: to **Groq** first when you've set a Groq key, with **Gemini** as the backup, otherwise to Gemini. The answer streams into the bubble. On a Gemini answer, a cursor can fly to the thing it's talking about.
- With a Groq key, a screenshot question gets one try on Groq (3 seconds to the first word), then goes to Gemini. A question with no screenshot goes to Groq, then gets one try on Gemini.
- On Gemini, a **fast model** answers first. If it's busy, slow or out of quota, a **strong model** takes over by itself. The **strong** button (Alt+P) asks a strong model first: with a screenshot that's Gemini's, with Groq's picture model as its backup; without one it's Groq's, then Gemini's.
- The **search** button (Alt+S) searches the web with **Tavily** first and lists its sources under the answer. The results go to the model along with your question, Groq included.
- Length buttons (extra short to long), a short chat memory (with a **clear memory** button), and a **speak** switch that reads typed answers aloud.
- Math is drawn as real equations in the bubble.
- Answers take the shape the question needs: a quick fact is one or two lines, a problem gets a full worked solution, an error gets the cause plus the exact old and new line, a writing request gets a ready-to-paste draft. Your own words ("short", "explain fully", "step by step") always win. Long answers appear in full but are only spoken as one short line.
- Hard-looking questions (math, physics, debugging) go to the strong model by themselves; the footer says so. After an answer Zov may offer a next step (a lookup, a fix); it searches only after you say yes. The word lists and limits are in the "Answer shapes" part of `.env.example`.

### Write: messy thoughts in, a finished message out

- Dump what you mean, typed or spoken. Zov writes a ready-to-send message (through the same providers as Vision, screenshot included), shows it in the bubble and **types it into the window you were in**: email fields, chat boxes, documents.
- It can **open the right place first**, such as Gmail's compose page, a new Google Doc, or the Compose or Reply button in an open app. **You press Send yourself. Zov never does.**
- Follow-ups like "make it shorter" rewrite only the text Zov typed, never yours.
- **Long drafts finish in the background**, so you can keep working. Zov puts the draft in once you pause.

### Code: hand a job to Claude Code

- Your prompt goes to [Claude Code](https://docs.anthropic.com/en/docs/claude-code) (`claude -p`), running in a folder you pick. Its progress and the files it edits stream into the bubble.
- Shell commands are **off** by default. Turning them on takes one switch and one confirmation.

### Voice: hold to talk

- Hold **Fn+F5**, speak, let go. Speech is turned into text **on your machine** with whisper.cpp, and answers are read aloud with Piper. No recording is kept.
- Start with **"power mode"**, **"web search"** or **"write mode"** to do what the matching button does.

## Screen privacy

Every screenshot is checked **on your machine** before it can be sent.

- Each window on screen is checked, and its text is read locally with tesseract. Private windows and private text found this way (such as banking and sign-in pages and password boxes) are blacked out. Pop-ups, dialogs, menus, panels and Zov's own windows are always black.
- If the check can't be done, no screenshot is sent.
- The check can miss things, so don't treat it as a guarantee. The word lists and rules are in `clicky/privacy/` and `clicky/acting/`.

## Safe by design

- Never presses Send, Post, Delete, Buy or anything like them, in any language. Never presses Enter, and never types a password.
- **Esc** stops typing, speaking or opening things at once.
- The bubble and the listening pill never take focus, so the window you were in stays yours.
- Opening pages and pressing buttons for a draft is limited to 8 steps, 60 seconds and 2 new windows or tabs per task. You can turn it off from the tray.
- Text already in a box is never removed unless you clearly ask for it.

## Requirements

- Linux on **X11** (developed and tested on XFCE). Wayland isn't supported yet. On GNOME 45+ the tray icon needs the [AppIndicator extension](https://extensions.gnome.org/extension/615/appindicator-support/).
- Python 3.11+ and [uv](https://docs.astral.sh/uv/).
- **tesseract** for the screen privacy check. Without it no screenshot is sent.
- `xdotool` and `xclip` to type drafts, and the system Python's AT-SPI bindings to find text boxes and buttons.
  On Debian or Ubuntu: `sudo apt install tesseract-ocr xdotool xclip python3-gi gir1.2-atspi-2.0`. `make check-system` doesn't check these.
- A **Gemini API key** from [Google AI Studio](https://aistudio.google.com/apikey). Typing drafts into windows, pointing and Act mode need it.
- Optional: a **Groq key** from [console.groq.com](https://console.groq.com/keys), to send questions and drafts to Groq first.
- Optional: a **Tavily key** for web search ([tavily.com](https://tavily.com)), **Claude Code** for Code mode, and the **voice programs** for talking (see below).

The free tiers of Gemini and Tavily are enough to get started.

## Install

```bash
git clone https://github.com/shahmerrkhan/zov
cd zov

make check-system        # checks Python and the Qt libraries and prints the apt line for anything missing
make install             # creates .venv and installs the Python packages (uses uv)

cp .env.example .env     # then set GEMINI_API_KEY (optionally GROQ_API_KEY, and TAVILY_API_KEY for search)
make run                 # or: make dev, for debug logs
```

Zov appears in the system tray. Press **Ctrl+Alt+Space** to ask something. The tray menu has the voice switch, the **Open apps and press buttons (Write)** switch, **Clear memory**, background tasks, **Restart** and **Quit**.

To add it to your app menu and start it at login:

```bash
make desktop-install     # app-menu entry + start at login (5 s after the desktop is up)
make desktop-uninstall   # removes both again
```

> **About the name inside the code:** the program is still named `clicky` inside the code (the Python package, its folders and `python -m clicky`). That name changes in a later release. If you installed the app-menu entry before, run `make desktop-install` again so it shows Zov.

<details>
<summary><b>Setting up voice (once, no sudo)</b></summary>

Everything goes in `~/.local/share/clicky/voice/` (`VOICE_DIR`), outside the repo. Your user needs to be in the `input` group so the talk key can be read. `parec` and `pacat` come from `pulseaudio-utils`.

```bash
V=~/.local/share/clicky/voice
# whisper.cpp, built as one self-contained program, plus the English base model
git clone https://github.com/ggml-org/whisper.cpp /tmp/whisper.cpp
cmake -S /tmp/whisper.cpp -B /tmp/whisper.cpp/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF
cmake --build /tmp/whisper.cpp/build -j4 --target whisper-cli
install -Dm755 /tmp/whisper.cpp/build/bin/whisper-cli $V/whisper/bin/whisper-cli
sh /tmp/whisper.cpp/models/download-ggml-model.sh base.en $V/whisper/models
# Piper in its own Python environment, the lessac voice, and the error sound
python3 -m venv $V/piper/venv
$V/piper/venv/bin/pip install piper-tts==1.8.0
$V/piper/venv/bin/python -m piper.download_voices --data-dir $V/piper/voices en_US-lessac-medium
mkdir -p $V/sounds && echo "Error." | $V/piper/venv/bin/python -m piper -m $V/piper/voices/en_US-lessac-medium.onnx -f $V/sounds/error.wav
```

If anything is missing, Zov says so in a tray notice at startup.

</details>

## Tests

Zov's tests are plain Python scripts in `tests/` (not pytest). They use fakes, so they need no network
and no API key, and they never type into your apps. Some suites may still take a real screenshot
of your desktop and read the list of open windows; the screenshot goes only to a fake model, never out.

```bash
make test                                              # the offline suites listed in run_all.sh
CLICKY_SUITES="offline_test3 offline_fill" make test   # just a few
```

[tests/README.md](tests/README.md) has the rest: the settings (another Python, keeping the state folder,
the voice programs) and the live suite you run by hand on a second X desktop. Suites not listed in
`run_all.sh` run with `EXTRA_TESTS`.

## Shortcuts

| Key | What it does |
|---|---|
| **Ctrl+Alt+Space** | Open the input bar (change it with `HOTKEY` in `.env`) |
| **Fn+F5** (hold) | Talk |
| **Alt+1 / Alt+2 / Alt+3** | Vision / Code / Write |
| **Alt+P** | Strong model first (Vision) |
| **Alt+S** | Search the web first (Vision, Write) |
| **Alt+W** | One-off draft (Vision) |
| **Alt+4 / 5 / 6 / 7** | Extra short / short / medium / long answer |
| **Alt+K** | Speak typed answers aloud |
| **Enter** / **Shift+Enter** | Send / new line |
| **Esc** | Close the bar, or stop typing and speaking |

## Settings

All settings live in `.env`. [`.env.example`](.env.example) explains each one.

| Setting | What it's for |
|---|---|
| `GEMINI_API_KEY` | Vision and Write. Without it, only a Groq key can answer or draft, and Zov can't type the draft (it copies it to the clipboard) |
| `GEMINI_FAST_MODEL`, `GEMINI_MODEL` | The fast and strong models (defaults `gemini-3.5-flash-lite`, `gemini-3.8-flash`) |
| `GROQ_API_KEY` | Groq, ahead of Gemini for questions and drafts (empty = not used) |
| `GROQ_FAST_MODEL`, `GROQ_MODEL` | Groq's fast and strong text models (defaults `openai/gpt-oss-20b`, `openai/gpt-oss-120b`) |
| `GROQ_VISION_MODEL` | Groq's model for screenshots (default `qwen/qwen3.8-27b`; empty = Groq gets no screenshots) |
| `TAVILY_API_KEY` | Web search |
| `LINK_BROWSER_COMMAND` | Browser for links and for pages opened for a draft (empty = system default) |
| `MY_NAME` | Your name for email sign-offs |
| `HOTKEY` | The input-bar hotkey |
| `OCR_TIMEOUT_S`, `OCR_MEMORY_CAP_MB`, `OCR_THREADS` | Limits for the local screen privacy check |
| `ANSWER_SHAPES_ON`, `AUTO_ESCALATE_ON` | Answer shapes, and hard questions going to the strong model |
| `MATH_TEX_ON`, `BUBBLE_MAX_WIDTH`, `BUBBLE_MAX_HEIGHT` | Drawn equations and the bubble's size |
| `VOICE_ENABLED`, `VOICE_DIR`, `TALK_KEY_CODE` | Voice on/off, where the voice programs are, the talk key |
| `CLAUDE_CODE_PATH`, `CLAUDE_CODE_WORKSPACE`, `CLAUDE_CODE_MODEL` | Code mode |

## Where things are kept

- **Logs** when started from the app menu: `~/.local/state/clicky/clicky.log` and `launcher.log`. `make run` logs to the terminal.
- **Saved state** (usage counts, switches, background tasks): `~/.local/state/clicky/`.
- Only one copy runs at a time. If it crashes, the launcher restarts it (at most 3 times a minute).
- Stop it from the tray (**Quit**), or run `pkill -TERM -f "python -m clicky"`.

**Want the details?** [docs/guide.md](docs/guide.md) explains how every part works: the model fallback, Write's safety rules, background drafts, voice, and Code mode.

## Roadmap

- **In progress:** turning Zov into an agent that does tasks for you in the background, so you can keep working.

## License

MIT. See [LICENSE](LICENSE).
