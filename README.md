<p align="center">
  <img src="docs/banner.svg" alt="Zov: an AI helper next to your cursor, on Linux" width="100%">
</p>

<p align="center">
  <b>Zov</b> (say <i>zohv</i>, Russian for <i>the call</i>) is an AI helper that lives next to your cursor on Linux.
  <br>
  Linux · X11 · MIT
</p>

<p align="center">
  <a href="#requirements">Requirements</a> · <a href="#install">Install</a> · <a href="#browser-extension-for-development">Browser extension</a> · <a href="#tests">Tests</a> · <a href="#contributing">Contributing</a>
</p>

---

Press a key and ask about anything on your screen, or hold a key and just say it. The answer streams into a small bubble next to your cursor, and if Zov wants to show you something, it points at it. It can also write the message you're struggling with and type it into the right box in your browser, or hand a coding job to Claude Code.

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

- Dump what you mean, typed or spoken. Zov writes a ready-to-send message (through the same providers as Vision, screenshot included), shows it in the bubble and, when you were in a web browser, **types it into the page**: email fields, chat boxes, forms. From any other app the draft is shown and copied, ready to paste.
- Open the place first and click into the box: Zov doesn't open apps or press buttons on your desktop. **You press Send yourself. Zov never does.**
- Follow-ups like "make it shorter" rewrite only the text Zov typed, never yours.
- **Long drafts finish in the background**, so you can keep working. Zov puts the draft in once you pause.

### Code: hand a job to Claude Code

- Your prompt goes to [Claude Code](https://docs.anthropic.com/en/docs/claude-code) (`claude -p`), running in a folder you pick. Its progress and the files it edits stream into the bubble.
- The folder is `~/zov-code` unless you pick another, and it can't be Zov's own repo. Code mode needs `bubblewrap`.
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

- Write never presses Send, Post, Delete, Buy or anything like them, in any language. The browser extension asks you in the bubble first and presses only after your click on yes. Zov never presses Enter, and never types a password.
- **Esc** stops typing, speaking or what the browser extension is doing at once.
- The bubble and the listening pill never take focus, so the window you were in stays yours.
- Write types only in web browser windows. In every other app, a terminal included, it shows and copies the draft and touches nothing.
- Text already in a box is never removed unless you clearly ask for it.

## Requirements

- Linux on **X11** (developed and tested on XFCE). Wayland isn't supported yet. On GNOME 45+ the tray icon needs the [AppIndicator extension](https://extensions.gnome.org/extension/615/appindicator-support/).
- Debian or Ubuntu for the commands below. On another distribution, install the same programs with your own package manager; tesseract must end up at `/usr/bin/tesseract`.
- Python 3.11+ and [uv](https://docs.astral.sh/uv/getting-started/installation/).
- An API key: see [step 3](#3-add-your-own-api-keys).

## Install

### 1. System packages

```bash
sudo apt install git make build-essential python3-dev python3-venv \
  tesseract-ocr tesseract-ocr-script-latn xdotool xclip python3-gi gir1.2-atspi-2.0 bubblewrap
```

- `tesseract-ocr` **and** `tesseract-ocr-script-latn` are both needed by the screen privacy check. Without either one, no screenshot is ever sent.
- `xdotool`, `xclip` and the AT-SPI bindings let Zov find text boxes and type drafts.
- `bubblewrap` is the sandbox Code mode runs in.
- `build-essential` and `python3-dev` are there because one Python package (`evdev`) is compiled during install.

Then install [uv](https://docs.astral.sh/uv/getting-started/installation/).

### 2. Get the code

```bash
git clone https://github.com/shahmerrkhan/zov
cd zov
git switch privacy       # the branch this README describes, and the one to work from

make check-system        # checks Python and the Qt libraries and prints the apt line for anything missing
make install             # creates .venv and installs the Python packages
```

`make check-system` doesn't check the tesseract, `xdotool`, `xclip` or AT-SPI packages from step 1.

### 3. Add your own API keys

```bash
cp .env.example .env     # then open .env and fill in your keys
```

| Key | Where to get it | What you get |
|---|---|---|
| `GEMINI_API_KEY` | [Google AI Studio](https://aistudio.google.com/apikey) | Everything: answers, pointing, typing drafts into web pages |
| `GROQ_API_KEY` (optional) | [console.groq.com](https://console.groq.com/keys) | Questions and drafts go to Groq first, with Gemini as the backup |
| `TAVILY_API_KEY` (optional) | [tavily.com](https://tavily.com) | Web search |

The free tiers of Gemini and Tavily are enough to get started.

With a Groq key and no Gemini key, Zov can still answer and write drafts, but it can't point, choose a text box or type: the draft is copied to your clipboard. The tray notice at startup still says Vision answers won't work; that message only looks at the Gemini key.

`.env` is ignored by git. Never commit it.

`LINK_BROWSER_COMMAND` is empty in the example file, so links open in your system default browser. Set it to a browser's command to use another one. If the line is missing altogether, Zov tries `opera-gx` first. A command that isn't installed falls back to the system default.

Optional extras: [Claude Code](https://docs.anthropic.com/en/docs/claude-code) for Code mode (sign in with `claude auth login`), and the voice programs below.

### 4. Run it

```bash
make run                 # or: make dev, for debug logs and the browser-extension commands
```

Zov appears in the system tray. Press **Ctrl+Alt+Space** to ask something. The tray menu has the voice switch, **Clear memory**, background tasks, **Restart** and **Quit**.

To add it to your app menu and start it at login:

```bash
make desktop-install     # app-menu entry + start at login (5 s after the desktop is up)
make desktop-uninstall   # removes both again
```

> **About the name inside the code:** the program is still named `clicky` inside the code (the Python package, its folders and `python -m clicky`). That name changes in a later release. If you installed the app-menu entry before, run `make desktop-install` again so it shows Zov.

<details>
<summary><b>Setting up voice (once)</b></summary>

Everything goes in `~/.local/share/clicky/voice/` (`VOICE_DIR`), outside the repo. First the tools:

```bash
sudo apt install cmake g++ curl pulseaudio-utils
sudo usermod -aG input "$USER"   # so the talk key can be read; log out and in again
```

Membership of the `input` group lets any program you run read your keyboard, so skip voice if you don't want that.

```bash
V=~/.local/share/clicky/voice
# whisper.cpp, built as one self-contained program, plus the English base model
git clone https://github.com/ggml-org/whisper.cpp /tmp/whisper.cpp
cmake -S /tmp/whisper.cpp -B /tmp/whisper.cpp/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF
cmake --build /tmp/whisper.cpp/build -j4 --target whisper-cli
install -Dm755 /tmp/whisper.cpp/build/bin/whisper-cli $V/whisper/bin/whisper-cli
mkdir -p $V/whisper/models
sh /tmp/whisper.cpp/models/download-ggml-model.sh base.en $V/whisper/models
# Piper in its own Python environment, the lessac voice, and the error sound
python3 -m venv $V/piper/venv
$V/piper/venv/bin/pip install piper-tts==1.8.0
$V/piper/venv/bin/python -m piper.download_voices --data-dir $V/piper/voices en_US-lessac-medium
mkdir -p $V/sounds && echo "Error." | $V/piper/venv/bin/python -m piper -m $V/piper/voices/en_US-lessac-medium.onnx -f $V/sounds/error.wav
```

If anything is missing, Zov says so in a tray notice at startup.

</details>

## Browser extension (for development)

`extension/` is a browser extension that lets Zov click, type, scroll and open pages. For now only terminal commands use it (Zov's three modes don't), and only when Zov was started with `make dev`. It works with **Google Chrome** (`google-chrome-stable`) and **Opera GX** (`opera-gx`).

**Try it in a throwaway browser** (a fresh empty profile with the extension already loaded, deleted when you close it):

```bash
make dev                                              # terminal 1
.venv/bin/python -m clicky.webhands browser chrome    # terminal 2 (or: browser opera)
```

In that browser window press **Ctrl+Shift+Y** to allow Zov (the icon's badge shows **ON**). Then, in a third terminal:

```bash
.venv/bin/python -m clicky.webhands request "open https://example.com and follow the link"
.venv/bin/python -m clicky.webhands open https://example.com
.venv/bin/python -m clicky.webhands list      # numbers the things on that page
.venv/bin/python -m clicky.webhands click 1
.venv/bin/python -m clicky.webhands end       # let go of the tab
```

Zov shows your request in its bubble, and only your mouse click on **Use it** there counts. After that it opens only
addresses written in that request. `.venv/bin/python -m clicky.webhands` on its own lists every command.

**What it won't do:** click or type on a sign-in, password, payment or captcha page; click send, pay, delete, merge or
comment without asking you in the bubble first; type an address, phone number or link you didn't write; press Enter;
go on after **Esc**, while you're away for a minute, or past 30 actions, 5 minutes or 4 new tabs for one request. The
[guide](docs/guide.md#browser-extension) has the details.

**Load it into your everyday browser** (this lets the commands act on pages where you're signed in, so only do it if you mean to):

1. `.venv/bin/python -m clicky.webhands install` shows the one file it will write (under `~/.config/google-chrome/NativeMessagingHosts/`, which Opera GX reads too) and asks before writing it.
2. Open `chrome://extensions` or `opera://extensions`, turn on **Developer mode**, click **Load unpacked** and pick the repo's `extension` folder.
3. Click the Zov icon, or press **Ctrl+Shift+Y**. It stays allowed until you click again.

To undo it, remove the extension and run `.venv/bin/python -m clicky.webhands uninstall`. If you move the repo, run `install` again.

## Tests

Zov's tests are plain Python scripts in `tests/` (not pytest). They use fakes, so they need no network,
no API key and no `.env`, and they never type into your apps. `make test` never uses your own screen:
it runs on a private virtual one.

```bash
sudo apt install xvfb                                  # once, for the virtual screen
make install                                           # once
make test                                              # every offline suite (over 10 minutes)
CLICKY_SUITES="offline_test3 offline_fill" make test   # just a few
```

Have more than 1 GB free on the disk that holds `/tmp`. With less, Zov's own low-disk stop makes
`offline_test6` and `offline_speak` crash.

**Two suites are expected to fail on `privacy` today**, so `make test` ends with an error even when your
change is fine:

| Suite | Result today | Why |
|---|---|---|
| `offline_privacy_gate` | 455/457 | call sites that are still waiting for the maintainer's review |
| `offline_privacy_ocr` | 143/194 | the checks are out of date and waiting for a rewrite |

Anything else failing, or a different count in these two, is worth a look. Some `SKIP` lines are normal
(parts that need the voice programs or a test clip, and speed work that isn't on this branch).

[tests/README.md](tests/README.md) has the rest: the settings (another Python, keeping the state folder,
the voice programs), what is skipped or failing today and why, and the live suite you run by hand on a
second X desktop.

## Contributing

Work from the **`privacy`** branch and send pull requests **into `privacy`**, not `main`.

1. Fork [the repo](https://github.com/shahmerrkhan/zov) on GitHub.
2. Clone your fork and start a branch from the latest `privacy`:

   ```bash
   git clone https://github.com/YOUR-USERNAME/zov
   cd zov
   git remote add upstream https://github.com/shahmerrkhan/zov
   git fetch upstream
   git switch -c my-change upstream/privacy
   ```

   Then set it up as in [Install](#install) (skip the `git clone` and `git switch privacy` lines).

3. Make your change.
4. Check it:

   ```bash
   make test                        # see Tests for the two expected failures
   .venv/bin/ruff check clicky      # older files already have warnings; don't add new ones
   git status                       # .env and keys must not be in there
   ```

5. Commit and push to your fork:

   ```bash
   git add path/to/changed_file
   git commit -m "Say what changed and why"
   git push -u origin my-change
   ```

6. Open a pull request on GitHub and **change the base branch to `privacy`** (GitHub offers `main` by
   default). With the [GitHub CLI](https://cli.github.com/): `gh pr create --repo shahmerrkhan/zov --base privacy`.
   Say what you changed, how you tested it and what you couldn't try.

To pick up new work on `privacy` later: `git fetch upstream && git merge upstream/privacy`.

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
| `GEMINI_API_KEY` | Answers, drafts, pointing and typing. Without it, only a Groq key can answer or draft, and Zov can't type the draft (it copies it to the clipboard) |
| `GEMINI_FAST_MODEL`, `GEMINI_MODEL` | The fast and strong models (defaults `gemini-3.5-flash-lite`, `gemini-3.8-flash`) |
| `GROQ_API_KEY` | Groq, ahead of Gemini for questions and drafts (empty = not used) |
| `GROQ_FAST_MODEL`, `GROQ_MODEL` | Groq's fast and strong text models (defaults `openai/gpt-oss-20b`, `openai/gpt-oss-120b`) |
| `GROQ_VISION_MODEL` | Groq's model for screenshots (default `qwen/qwen3.8-27b`; empty = Groq gets no screenshots) |
| `TAVILY_API_KEY` | Web search |
| `LINK_BROWSER_COMMAND` | Browser for links you click in the bubble (default `opera-gx`; empty or not installed = system default) |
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
