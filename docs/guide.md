# Zov: how it works

This is the detailed guide. For a quick overview, install steps, running the tests and sending a pull request, see the [README](../README.md).

> Inside the code the program is still named `clicky` (the Python package, its folders and `python -m clicky`). Paths and commands below are written exactly as they are today. An app-menu entry installed earlier shows Zov after `make desktop-install` runs again.

- [Modes](#modes)
- [Input bar buttons](#input-bar-buttons)
- [Fast model, strong model, and the strong button](#fast-model-strong-model-and-the-strong-button)
- [Web search](#web-search)
- [Screen privacy](#screen-privacy)
- [Write mode](#write-mode)
- [Voice (hold to talk)](#voice-hold-to-talk)
- [Code mode](#code-mode)
- [Browser extension](#browser-extension)
- [Usage estimates](#usage-estimates)
- [The look and the bubble](#the-look-and-the-bubble)
- [Running it as a desktop app](#running-it-as-a-desktop-app)
- [Linux notes](#linux-notes)
- [How it fits together](#how-it-fits-together)

## Modes

Zov has three modes. Switch between them on the input bar or with **Alt+1 / Alt+2 / Alt+3**. It always starts in **Vision**, and the mode you pick isn't saved.

- **Vision** (default): screenshot + question → Groq or Gemini (see [Fast model, strong model](#fast-model-strong-model-and-the-strong-button)). The **strong** button asks the strong model first, and **search** adds Tavily web search results. The answer streams into a bubble and can point at something on screen.
- **Write**: messy thoughts → a ready-to-send message, shown in the bubble and typed into the right boxes of the window you were in.
- **Code**: prompt → `claude -p` ([Claude Code](https://docs.anthropic.com/en/docs/claude-code)) in a workspace you choose. Its progress (text and tool calls) streams into the same bubble.

No proxy or server is needed: Zov calls the Gemini API directly, and the Groq API too when `GROQ_API_KEY` is set. Without a `GEMINI_API_KEY` or `TAVILY_API_KEY` Zov still starts (Code mode works), and a tray notification says what's off until the key is set. That notice only looks at the Gemini key: with just a Groq key, questions and drafts are still answered.

## Input bar buttons

There are no typed commands: what you type is sent exactly as typed (`/p` or `//s` is just text). Instead, a second row under the text box has buttons. None of them takes focus, so you keep typing.

```
[Vision|Code|Write]  ask anything…                                     ◫ area
[strong] [search] [write]  [extra short|short|medium|long]  [clear memory] [speak: off]
```

| Button | Key | Shown in | What it does |
|---|---|---|---|
| **strong** | Alt+P | Vision | Strong model first (see below) |
| **search** | Alt+S | Vision, Write | Tavily web search first (see [Web search](#web-search)) |
| **write** | Alt+W | Vision | A one-off draft (see [Write mode](#write-mode)) |
| **extra short / short / medium / long** | Alt+4 / 5 / 6 / 7 | all modes | Answer length (below) |
| **speak** | Alt+K | all modes | Read typed answers aloud (below) |

- **strong**, **search**, **write** and the length button last for **one question**: they reset after you send and whenever the bar opens fresh.
- **Length**: one is lit at a time, and clicking the lit one turns it off. None lit means the normal length. Typed text is never searched for length words; only the buttons set it.

  | | Questions and search | Write drafts | Code: Claude Code's closing report |
  |---|---|---|---|
  | none | normal | normal | normal |
  | extra short | 1 sentence, ≤ ~25 words | 1–2 sentences, ≤ ~35 words | 1 sentence, ≤ ~25 words |
  | short | 3–5 sentences, ~60–110 words | 3–6 sentences, ~60–120 words | 2–4 sentences, ~40–80 words |
  | medium | 2 short paragraphs, ~120–180 words | 2 short paragraphs, ~120–170 words | 1–2 short paragraphs, ~100–160 words |
  | long | 3–6 short paragraphs, ~200–400 words | 2–4 paragraphs, ~200–300 words | 3–5 short paragraphs, ~200–350 words |

  It's one instruction line at the end of the system prompt (in Code mode it goes in `--append-system-prompt` and covers only the closing report, never the work itself). There's no token cap and nothing is cut, so sizes are approximate. The line is never saved into chat memory. In Write mode a length button wins over "make it shorter" in your text.
- **speak** (on/off, remembered across restarts, off on first run) reads a **typed** answer aloud with Piper once it's complete. Answers over 600 spoken characters get a short summary from the fast model instead. Code mode says which files were edited, then Claude's closing report, never code. Write mode says whether the draft was typed, then reads it. If something fails you hear one short failure line. Esc (held while Zov speaks), × or Fn+F5 stop it. Sending a new question cuts it off; opening the input bar doesn't. With voice off or Piper missing, the bubble says why nothing was spoken. Fn+F5 voice answers don't use the switch (see [Voice](#voice-hold-to-talk)), except a Code-mode transcript sent from the bar, which follows it.
- **clear memory** (on the input bar, and **Clear memory** in the tray) forgets the chat so far (the last 5 exchanges and the summary) and what Zov remembers typing, at once, with no confirm step. Saved settings, your sign-off name and pending background tasks stay.

## Fast model, strong model, and the strong button

Zov uses two providers, Gemini and Groq. With `GROQ_API_KEY` set (and `GROQ_FAST_MODEL` and `GROQ_MODEL` not empty), Groq is tried first where it can be. Some jobs are always Gemini's: pointing, choosing where to type, checking a button before pressing it, and small helpers such as the memory summary and the spoken summary of a long answer. Without a Gemini key those are skipped.

**Questions without a screenshot**

- With Groq: Groq, then Gemini, one try each. The first word must arrive within 3 s from Groq or 5 s from Gemini, and within 20 s overall.
- With **strong**: each provider's strong model, with 15 s each and 30 s overall.
- A provider that just failed is skipped for a while. After a bad key or a bad request it is skipped until Zov restarts.

**Questions with a screenshot**

- With Groq: one try with `GROQ_VISION_MODEL` (3 s), then Gemini's own order (below).
- With **strong**: Gemini's strong model, then Groq (10 s), then Gemini's fast model.
- Groq is left out when `GROQ_VISION_MODEL` is empty, when there are more than 3 pictures, or for a while after it failed on a screenshot.
- Without a `GEMINI_API_KEY`, Groq is the only one that can answer.
- Only Gemini answers can point at something on screen.

**Gemini's own order** (screenshots, and everything when Groq isn't set up)

- The **fast model** first (`GEMINI_FAST_MODEL`, default `gemini-3.5-flash-lite`, medium thinking) with a 10-second first-word timer. If it fails, the **strong model** (`GEMINI_MODEL`, default `gemini-3.8-flash`, medium thinking) takes over with a 15-second timer. They alternate fast → strong for 3 rounds, with a 3-second pause between rounds, and then Zov shows an error.
- Each try gets one retry after 2 seconds if the model says it's busy.
- Busy, a used-up limit, too slow (no first word in time) and an empty answer all move on to the other model. A blocked answer (safety filter) is shown with its reason. A bad key, an unknown model or a bad request stops right away.
- A model that reports its **daily** limit used up is skipped until midnight Pacific, so later questions go straight to the other one. If both are at their daily limits you get the error immediately.
- With **strong** (the button, Alt+P or "power mode"): the strong model first, with a 15-second timer. If it fails, the footer says why and the fast model answers instead (no alternating after that).

The footer names the model that answered. While switching, the bubble shows `trying <name>…`. Once an answer starts it is never cut off. Closing the bubble cancels everything in flight. All models share one conversation history.

The model names and Gemini's fast timer, rounds and pauses are settings in `.env` (see [`.env.example`](../.env.example)). The Groq limits and the 15-second cap on strong tries are fixed.

## Web search

Click **search** (or Alt+S, or say "web search") to search the web first. A typed question goes to [Tavily](https://tavily.com) as typed (advanced depth, 10 results, 2 passages per site). The results go to the model as untrusted reference text, and a **sources:** line with one link per site appears under the answer. Links open in the browser set by `LINK_BROWSER_COMMAND`.

Without `TAVILY_API_KEY`, or when the month's credits are used up, questions with search on are answered without search and the bubble footer says why.

## Screen privacy

Every screenshot is checked **on your machine** before it can be sent.

- Each window on screen is checked by its title and, for the active window, by what accessibility can read in it. The text in the picture is read locally with tesseract.
- Private windows and private text found this way (such as banking and sign-in pages and password boxes) are blacked out. Pop-ups, dialogs, menus, panels and Zov's own windows are always black.
- If the check can't be done, for example without tesseract, no screenshot is sent and the bubble says so. Write also types nothing into a window that is private or couldn't be checked.
- The check can miss things, so don't treat it as a guarantee. The word lists and rules are in `clicky/privacy/` and `clicky/acting/`.

## Write mode

Dump messy thoughts, typed or spoken, and get a ready-to-send message, shown in the bubble **and typed straight into the right boxes of the window you were in**, with no confirm step. If Zov can't tell which box is meant, it asks you to click it.

- **Starting it**: the **Write** mode (click it or **Alt+3**), the **write** button in Vision (Alt+W, a one-off draft), or **"write mode"** at the start of a voice request (a one-off draft: you stay in Vision or Code). In Write mode, voice goes straight to drafting. **search** still searches first. There's no strong button in Write mode.
- **Tone**: professional by default, short (about 2–5 sentences, or what a length button says), plain text. Zov then fits it to the app you're in (see **Where it types**). Say a different tone in the request ("make it casual") to override it.
- **Model**: a draft written from words only goes to Groq first when it is set up, then Gemini, as above. With a screenshot, or without Groq: Gemini's fast model first (with low thinking, so the draft starts sooner), the fast model once more, then the strong model; with the **strong** button, the strong model first (15 s to start), then the fast model. Choosing where to type is always Gemini.
- **The screen is read only when needed**: typed requests go to the model as words only. If it can't write without seeing the screen ("reply to this"), it asks, and only then is a screenshot taken, of the window you were in only, with Zov's own windows hidden. Voice requests that say "reply to this", "answer this email" and similar grab that window right away.
- **Where it types**: the window that was active when you pressed Ctrl+Alt+Space or Fn+F5. Zov switches back to it; if it was closed, nothing is typed, and nothing is ever typed into Zov's own windows. First Zov takes a screenshot of that window (its own windows hidden) and lists that window's text boxes. The fast model (3 s; the same request is sent once more after 1.8 s with no answer), then the strong model (3 s), then one quick retry of the fast model (2 s) decides what goes in which box, in what order, and writes the final text for that app: in an email app a full email (To, Subject, then "Hey Sam," / the message / "Thanks," or "Best regards," and your name), in a text editor the message only, in a chat app a plain message. Terminals skip this.
- **Safety rules**: text already in a box is never removed unless your request clearly asks for it, in your own words. Text can be added before or after it. Email addresses, phone numbers and links must appear in your words, the draft or the window. Focus is confirmed in each box before typing (through accessibility first; otherwise one click inside that window, with the pointer put back). If anything fails, nothing more is typed: the bubble says why, shows the text and copies it to your clipboard.
- **Not sure where**: the bubble asks you to click the box, then reply "done" (in the input box or with Fn+F5). With several pieces, each box you click gets the piece that fits it. Any other message ends the wait and runs as a new question. Esc or × ends it, and after 30 s it stops waiting.
- **Your name** for sign-offs: `MY_NAME` in .env, else read from the screen, else the name you gave before, else Zov asks once (reply in the input box or by voice; it's remembered).
- **How it types**, first that works: direct insert through accessibility (AT-SPI) → paste (your clipboard text is put back about a second later; if the clipboard holds an image or file, paste is skipped) → key by key (line breaks as Shift+Enter, so chat apps don't send early). If focus moves away while typing key by key, typing stops (at most one 24-character chunk may still land in the new window).
- **Terminals**: line breaks become spaces and Enter is **never** pressed. The bubble explains that pressing Enter would run the text as a command.
- **Esc while typing** stops it, and the app you're typing into never sees that Esc (Zov holds Esc only while typing; the X server releases it even if Zov crashes). If Esc can't be held, nothing is typed. The bubble stays open, says how far it got and shows the rest. Esc while Zov checks where to type stops the check, and nothing is typed.
- **Follow-ups** ("make it shorter", "also write the subject"): in the same window, a follow-up goes through the same where-to-type check, which is also told what Zov typed last time and into which boxes. Zov rewrites only the part it typed itself, and only when it finds that text in the box exactly once (in Chrome and Opera this needs the launcher flag below). Everything else in the box stays, such as a signature, a quoted reply, or your own lines around it. It can also fill boxes that are still empty. If Zov can't find its own text, nothing is typed and the new version is shown and copied to your clipboard. In a terminal, a follow-up isn't replaced in place; the new version is copied to your clipboard. Zov never deletes anything of yours.
- Whenever a draft isn't typed, or only partly, the part that wasn't typed is copied to your clipboard and the bubble says why.

Chrome and Opera don't let accessibility insert text, so drafts are pasted there. Nothing has to be set up for that. Optionally, starting them with `--force-renderer-accessibility=form-controls` lets Zov also *read* their text boxes, which a follow-up rewrite ("make it shorter") needs.

### Opening the right place first

With the tray switch **Open apps and press buttons (Write)** on (the default), Zov gets the place ready before it types. Say "write me a gmail to sam about the meeting" while you're on another site: it opens Gmail's compose page, fills To, Subject and the body, and tells you it's ready. **You press Send yourself. Zov never does.**

- **How it gets there**, cheapest first: a link from a fixed table in the code (Gmail and Outlook compose, Google Docs/Sheets/Forms/Calendar/Keep, WhatsApp, Telegram, Slack, Discord, GitHub, Notion; opened with `LINK_BROWSER_COMMAND`, else your default browser) → an open window or an installed app from your app menu → pressing one button through accessibility ("Compose", "Reply") → for apps that show accessibility nothing (Slack, Discord and other Electron apps), one click on a button Gemini sees on the screenshot. Nothing Gemini writes is ever opened: it can only pick from the lists Zov gives it.
- **What it never does**: press or click Send, Post, Publish, Share, Delete, Buy, Pay, Confirm, Submit, Accept, Install, Sign in or anything like them, in any language (`clicky/acting/forbidden_words.txt`); press Enter or Ctrl+Enter; type a password. A button is pressed only when the word list allows it **and** Gemini calls it safe. Before a click on a spot of the screenshot, that spot is looked at a second time (through accessibility, or a close-up read by Gemini again), and both looks must agree. Some apps have extra never-press words (`clicky/acting/services.py`; on GitHub: Comment, Merge, Create, Commit…).
- **Limits**: 8 steps, 60 seconds and 2 new windows or tabs per task. **Esc** stops everything at once; your own typing or clicking doesn't.
- **Sign-in, captcha or payment page**: Zov stops and asks you to deal with it, then reply "done".
- **Waiting for pages**: Zov waits until the browser window shows the page and its text boxes are listed, instead of a fixed pause. A window counts as a browser by a list of known browsers, then by name, and for anything else by one quick yes/no question to the fast model (asked once per app).
- **No browser setup is needed**: no extension, no debugging port, no special launcher.
- If anything fails or isn't certain, nothing is clicked: the bubble shows the draft, copies it and says what happened.

### Drafts in the background

A Write request that takes long finishes in the background, so you get your hands back.

**When a request goes to the background**

- At once, when you ask for a long job in your own words ("write a **very long** email to Sam about…", "…**in the background**", "**take your time**").
- By itself, when it is still running **30 seconds** after you sent it and is less than 60% done. A request that is 60% done or more stays in front; if it is still not typing at **90 seconds**, it goes to the background anyway. Typing that has started always finishes in front. Both clocks stand still while Zov waits for you (to click a box, for your name, or for the reminder below).
- How far a request is comes from a short list of steps (write the draft, check where it goes, open or press something, type), each weighted by how long it usually takes (`clicky/progress.py`). The where-to-type reply may add a hint about the steps still to come; that only changes the percent, never what Zov does. The percent is not shown.
- Nothing starts over at the handoff: a draft the model is still writing carries on as the same request, a where-to-type check in flight is cancelled and never used, and a step that is opening or pressing something finishes first.

**How the draft is put in**

- The bubble says "This is taking a while, so I'll finish it in the background. Keep working; I'll put it in once you pause." When the draft is ready it is shown in the bubble.
- A try only starts once you have left the keyboard and mouse alone for 3 seconds and no question is running. Each try looks at the screen again: the window (same window, same app), its boxes, a fresh screenshot, the where-to-type check and the safety rules. With the tray switch on, a try may also open a page, switch windows, press Compose or Reply, or click a button it sees on the screenshot, through the same guard and limits as in front (8 steps and 60 seconds per try). Focus goes back to the window you were in after every try. **It never presses Send or Enter.**
- **10 tries** over about 5 minutes (5, 10, 15, 20, 30, 40, 50, 60 and 70 seconds apart). A failed try is one where no box was found, the model said "stop", or the window was closed or hidden. Waiting for your pause and Gemini giving no answer don't count as tries.
- A safety rule that refuses (the box already has text, a button on the never-press list) ends the task at once and says why. It is not tried again.
- After the 10th failed try, or 10 minutes after the draft was ready, the bubble comes back and says it couldn't get your draft in, with the last reason. The draft stays in the bubble and is copied to your clipboard. Nothing is spoken for failed tries.
- If the draft can't be written, it is asked again up to 5 times (5, 10, 20, 30 and 60 seconds apart). If all fail, the bubble says the draft couldn't be written.
- Two background drafts never go into the same box, and a draft is never typed twice. Text already in the box is never overwritten.
- **Esc** stops a try for good. The tray menu has one line per task ("Draft for opera: try 3 of 10") with its own Cancel, and one entry that cancels them all. At most 3 tasks run at once.

**Restart, crash and Quit**

- Pending tasks are saved in a private file (`~/.local/state/clicky/background.json`, readable only by you, deleted when no task is left). It holds the request and the draft, so delete it if that matters to you. Nothing from it is ever written to the log.
- After a crash or the tray's **Restart** the tasks carry on. A task that had started typing is never typed again: its draft goes to the bubble and the clipboard. If the window it was for is gone, nothing is typed anywhere else.
- **Quit** drops them: the newest finished draft is copied to your clipboard and the file is deleted.

**Reminder before something new**

If a background task is still unfinished when you send a new request, Zov says so first ("You still have an unfinished task: …"), once per task, with three buttons: **Finish it** (try it now, once you pause, then run the new request), **Wait** (run the new request now, leave the task pending) and **Drop it** (cancel the task, then run the new request). Your new request is never lost.

### Quick-reply buttons

When Zov asks you something ("click the box you want", your name, a page only you can deal with), the bubble shows 2 to 4 short buttons. Gemini suggests them inside the reply Zov already has (no extra request); without suggestions they are a plain **Done** and **Not now**. Pressing one only sends that text as your answer. It never presses anything on the page and never takes focus. In the click-the-box wait, **Not now** hands the draft to the background.

## Voice (hold to talk)

Hold **Fn+F5** (Linux key code 63, i.e. F5), say your question, let go. Zov transcribes it on your machine, shows **you said: …**, and answers. Answers to spoken questions are read aloud sentence by sentence, in full; Esc stops them. Voice drafts in Write mode stay silent. Typed questions are spoken only with the **speak** switch on.

- **Keywords** at the very start: **"power mode"** = strong model (like the strong button), **"web search"** = search (like the search button), **"write mode"** = a one-off draft (like the write button), in any order. For a voice web search the fast model first turns your transcript plus the screenshot into a short search query (the footer shows `searched for: …`); a typed search uses your text as typed.
- **Length words** anywhere in what you say ("briefly", "in detail", "tl;dr", "walk me through"…; the full list is in `clicky/llm/length.py`) only wake a check. They never set a length on their own. The fast model judges whether each one is an instruction about the answer or part of what you're saying ("tell Sam I'll explain briefly" doesn't count), text only, 3 s. If that fails (busy, limits, timeout, unreadable), the strong model tries (5 s); a model known to be daily-limited is skipped. If both fail, simple rules decide: after "tell X", "say that", "write that" or inside quotes it doesn't count; at the start or end, after "explain", "tell me", "give me", "can you"… or before "please" it does. If the rules can't tell, Vision uses the word anyway and Write and Code use the normal length. The bubble shows "checking length words…" meanwhile (usually under 2 s, worst case about 8 s), and the footer says what was applied: `length: short`, `length: short (checked by simple rules)`, `length: short (not double-checked)`, `length words not checked, so normal length`, or `heard two lengths, so normal length`. The check costs one extra fast-model request, only when a length word is heard, and isn't counted in the questions estimate.
- **Code mode**: the transcript (keywords removed) lands in the input bar so you can fix misheard words. Length words light the matching length button (the hint line says how they were read), and you can change it. Enter runs it. The answer is spoken only with the **speak** switch on (edited files, then the closing report); otherwise it's silent.
- **Stopping**: pressing the talk key again, Esc (from any app), closing the bubble, the input-bar hotkey, the tray's **Stop listening / speaking**, or quitting all stop the recorder, Whisper, Piper and playback.
- **Silence**: if nothing is heard, the bubble says "didn't catch that" and there's no model call. Silent stretches skip Whisper.
- **No length limit.** There are safety nets instead: the key is re-checked once a second (a lost release stops listening), 2 minutes of pure silence stops it, less than 1 GB of free disk stops it, a piece Whisper can't finish in 60 s becomes `[part missing]`, and phrases Whisper repeats more than 3 times in a row are collapsed. Each piece's audio is deleted right after it's transcribed; no recording is kept.
- **Memory**: voice and typed questions share one chat memory: the last 5 exchanges in full and a ~150-word summary of older ones, written by the fast model in the background after an answer.
- The tray has a **Voice** on/off switch (remembered). `VOICE_ENABLED=false` in `.env` turns voice off completely.

How it works: `parec` records the default microphone (16 kHz mono). While you talk, the audio is cut into 20–30 s pieces at the quietest moment (so no word is split), and each piece goes through a fresh `whisper-cli` run (base.en, timestamps on, lower CPU priority). Whisper only holds its ~285 MB while a piece is being transcribed. The screenshot is taken when you let go. Piper (lessac medium voice) starts once per answer and streams raw audio into `pacat`. Whisper and Piper share one slot so they never run at the same time; pressing the talk key stops Piper first.

The talk key is read straight from the keyboard (`/dev/input`; your user must be in the `input` group, no sudo needed), and F5 is grabbed in X11 so apps don't receive it. Ctrl+F5 and similar combinations still work, but browsers' F5 refresh doesn't; use Ctrl+R.

The install commands for whisper.cpp and Piper are in the [README](../README.md#install) under "Setting up voice". Everything lives in `~/.local/share/clicky/voice/` (`VOICE_DIR`), outside the repo. Whisper (MIT) and Piper (GPL-3.0) run as separate programs. `parec` and `pacat` come with PipeWire's PulseAudio support (`pulseaudio-utils`). If anything is missing, Zov says so in a tray notice at startup.

## Code mode

Click **Code** on the input bar's mode switch (or press **Alt+2**) to switch. In Code mode:

- Your prompt is handed to a `claude -p` subprocess in the workspace shown under the input (`~/zov-code` until you choose another; it's created when first used). Click the workspace chip to pick a different directory.
- Claude Code runs inside a `bwrap` sandbox. Zov's own folder, or one inside it, is never used as the workspace and can't be written to.
- For one-off overrides, start your prompt with `@/path/to/dir ` (or `@"/path with spaces" `). That directory is used as the working directory for that single call.
- The bubble streams Claude Code's prose and shows compact tool chips (`› Read foo.py`, `✎ Edit bar.py` and so on) so you can see what it's doing.
- **Shell commands are blocked by default**. Flip the `shell: off` pill to `shell: on` to allow `Bash`. You'll get a confirmation dialog the first time, because this opens the door to `rm`, `git push`, package installs, and anything else the model decides to run. Turn it off when you don't need it.
- File edits go through with `--permission-mode acceptEdits`; check `git diff` if you want to review what changed.

Requirements: the `bubblewrap` package, and [Claude Code](https://docs.anthropic.com/en/docs/claude-code) installed and signed in (`claude auth login`). Zov calls the `claude` binary from PATH; override it with `CLAUDE_CODE_PATH` in `.env`. `CLAUDE_CODE_WORKSPACE`, `CLAUDE_CODE_MODEL` and `CLAUDE_CODE_MAX_TURNS` set the default workspace, the model and a turn cap.

## Browser extension

`extension/` holds a Manifest V3 extension ("Zov hands") that lets Zov list, click, type, scroll and open pages in Google Chrome or Opera GX. Today only terminal commands drive it (`python -m clicky.webhands`); Vision, Write and Code don't use it. How to load it is in the [README](../README.md#browser-extension-for-development).

- **Two locks.** The browser only obeys after you click the Zov icon or press **Ctrl+Shift+Y**, and that stays on until you click again or press Cancel on the browser's debugging bar. Zov only takes terminal commands when started with `make dev`.
- **One locked tab.** `list` and `open` lock onto a tab and number what's on it; `click N` and `type N` use those numbers.
- **Limits.** `type` only adds after the text already in a box. It never presses Enter and never types in a password box. Dropdown lists and file pickers aren't used.
- **How it connects.** The browser starts a small relay (`clicky/webhands/host.py`, run by `/usr/bin/python3`) that talks to Zov over a private socket in `$XDG_RUNTIME_DIR`.
- **Logs** hold the command, the result and the time taken, never page text, addresses or typed text.

## Usage estimates

One quiet line under every vision answer:

`today (estimate): 12 questions, 3 with search, resets 09:00 · search credits: 46 / 1000, back on nov 1`

- Questions count successful answers only (failed, blocked and cut-off ones don't count; a retry or model switch never counts twice) and reset at midnight Pacific (shown in your local time). Google only shows the real numbers in [AI Studio](https://aistudio.google.com).
- Search credits are the Tavily credits used by successful searches (2 per search), reset on the 1st. Tavily's free plan has 1,000 a month.

Both are saved to `~/.local/state/clicky/usage.json`.

## The look and the bubble

Dark glass cards with Noto Sans type, and one colour per mode (**Vision** blue, **Code** green, **Write** amber) used on the mode switch and the bubble's tag.

- **Input bar**: a Vision / Code / Write switch (click, or **Alt+1** / **Alt+2** / **Alt+3**), a box that grows with your text up to 8 lines and then scrolls (**Enter** sends, **Shift+Enter** adds a line, **Esc** closes), the ◫ area button, and a row of buttons under it (see [Input bar buttons](#input-bar-buttons)). In Code mode a third row shows the workspace and the `shell: off` switch.
- **Listening pill**: while you hold the talk key, a small pill near the cursor shows a red dot and the time.
- **Bubble**: 600 px wide (`BUBBLE_MAX_WIDTH`), with the mode tag and × at the top, a quiet *you said: …* line for voice questions, the answer, and the footer. It never takes focus, so the window you were in stays focused.
  - Long answers scroll inside the bubble. It follows the streaming text and stays put when you scroll up to re-read.
  - Text is selectable: drag across it to copy.
  - **Drag** the bubble by its header or padding (any spot that isn't the answer text, scrollbar, footer links or × button). The cursor turns into a move handle when you can grab.
  - **Resize** from the bottom-right corner. Once you've resized, the bubble keeps its size for that response. Sending a new prompt resets it to auto-fit.

## Running it as a desktop app

```bash
make desktop-install     # app-menu entry + start at login (5 s after the desktop is up)
make desktop-uninstall   # removes both again
```

This writes two small files, with the repo's path filled in at install time: `~/.local/share/applications/clicky.desktop` (the app menu) and `~/.config/autostart/clicky.desktop` (login). Both run `scripts/clicky-launch`, which starts `.venv/bin/python -m clicky` from the repo with no terminal. It still reads `.env` and uses the project's `.venv`. Neither file is overwritten or removed if it wasn't written by `make desktop-install`.

- **Only one copy runs.** A second start (menu, login or `make run`) sees the lock in `$XDG_RUNTIME_DIR/clicky.lock`, logs "already running" and exits before touching the talk key or the hotkey.
- **Tray menu:** **Restart** shuts down cleanly and starts a fresh copy (after 5 s it restarts even if the shutdown hangs). **Quit** stops it, and it doesn't come back until you open it again or log in.
- **Crashes:** the launcher restarts Zov after 2 s, at most 3 times within a minute. After that it gives up and shows one notification. Before a restart it clears keycode 8 if a crash left it bound (Write mode briefly borrows keycode 8 to type some symbols, so a crash mid-symbol can leave it set; `xmodmap -e "keycode 8 ="` clears it by hand).
- **Logs** (no terminal): `~/.local/state/clicky/clicky.log` (1 MB x 3 files) and `launcher.log` next to it (starts, exits, restarts, crash traces). From a terminal, `make run` logs to the terminal.
- **Stop it:** tray > Quit, or `pkill -TERM -f "python -m clicky"` (a clean stop, no restart). **Don't start it at login:** untick it in Settings > Session and Startup > Application Autostart, or run `make desktop-uninstall`.

## Linux notes

- **X11** is the target (developed and tested on XFCE). On Wayland, global hotkeys don't work reliably on most setups, so Wayland isn't supported yet.
- **The default hotkey is `Ctrl+Alt+Space`** (a modifier-only `Ctrl+Alt` doesn't trigger reliably on Linux). Change it with `HOTKEY` in `.env`.
- **GNOME 45+**: you need the [AppIndicator and KStatusNotifierItem Support](https://extensions.gnome.org/extension/615/appindicator-support/) extension for the tray icon to show up.
- **Screenshot size**: each monitor is resized to a 1600 px long edge before sending, to keep payloads small. The model points on a 0–1000 scale, so the downscale never affects where the cursor lands.
- **Cursor**: Zov never moves the real system cursor. It draws its own blue pointer on a transparent overlay.
- **System libraries**: `make check-system` checks Python, bubblewrap and the Qt runtime libraries and prints the `sudo apt install` line for anything missing (you run it yourself). The rest of the packages Zov needs are listed in the [README](../README.md#1-system-packages).

## How it fits together

```
Hotkey (pynput, X11)                 Talk key (evdev, F5 grabbed in X11)
   ↓                                    ↓ hold: parec → 20-30 s pieces → whisper-cli
Overlay (transparent fullscreen PyQt6 window)   ↓ let go: screenshot, transcript ("power mode" / "web search")
   ↓ user types and presses Enter       ↓ (web search: fast model writes the query)
Screenshot (mss, all monitors)
   ↓
Screen-privacy check, on your machine: window titles and accessibility → private windows blacked → OCR
   ↓ (if the check fails, the question goes without a screenshot)
(search button / "web search" only) Tavily web search → results as untrusted text
   ↓
Door: accepts only checked content, hides card numbers, IBANs and API keys, seals the request
   ↓
Providers: Groq (when set up) and Gemini, in the order described above
   ↓ streamed chunks
Bubble UI (text streaming, then sources + notes + usage footer)
   ↓ [POINT:x,y] if present, Gemini answers only (0-1000 scale, x across then y down)
Convert to screen pixels (clamped) → pointer animation
   Piper reads the answer aloud → pacat (voice questions sentence by sentence; typed ones with speak on, once complete)
   (Write mode) where-to-type check: box list + screenshot → Gemini fast model → typing chain (AT-SPI → paste → key by key)
```

| Part | File |
|---|---|
| State machine | `clicky/state.py` |
| Screen-privacy check, masking, OCR | `clicky/privacy/` |
| The one way out to a model or search | `clicky/llm/door.py` |
| Groq client, provider order, cooldowns | `clicky/llm/providers/` |
| Gemini streaming client | `clicky/llm/gemini.py` |
| Gemini fast/strong order, retry, fallback | `clicky/llm/model_router.py` |
| Input bar choices, spoken keywords | `clicky/llm/prefixes.py` |
| Answer length, voice length check | `clicky/llm/length.py` |
| Chat memory (last 5 + summary) | `clicky/llm/memory.py` |
| Voice search query | `clicky/llm/search_query.py` |
| Web search (Tavily) | `clicky/llm/web_search.py` |
| Spoken summaries (speak switch) | `clicky/llm/spoken.py` |
| POINT parser | `clicky/llm/point_parser.py` |
| Claude Code agent | `clicky/llm/claude_code.py` |
| Talk key | `clicky/input/push_to_talk.py` |
| Hotkey | `clicky/input/hotkey.py` |
| Recording, cutting at quiet moments | `clicky/audio/recorder.py` |
| Speech → text (whisper.cpp) | `clicky/transcription/whisper.py`, `listener.py` |
| Text → speech (Piper) | `clicky/tts/piper.py` |
| Screenshot, model → screen coordinates | `clicky/screen/capture.py` |
| Tray | `clicky/ui/tray.py` |
| Panel | `clicky/ui/panel.py` |
| Overlay + pointer | `clicky/ui/overlay.py`, `cursor.py` |
| Listening pill | `clicky/ui/listening.py` |
| Colours, fonts, sizes | `clicky/ui/design.py` |
| Response bubble | `clicky/ui/response_bubble.py` |
| Write mode: where to type | `clicky/writing/fields.py` |
| Write mode: safety rules, click wait | `clicky/writing/fill.py` |
| Your name for sign-offs | `clicky/writing/my_name.py` |
| Typing chain, follow-up rewrite | `clicky/writing/typer.py`, `atspi_helper.py` |
| Target window | `clicky/writing/target.py` |
| Esc held while typing or speaking | `clicky/writing/esc_guard.py` |
| Opening apps and pressing buttons, its limits | `clicky/acting/`, `clicky/acting/guard.py` |
| Background drafts | `clicky/tasks.py`, `clicky/taskstore.py` |
| Draft progress | `clicky/progress.py` |
| Usage estimates (daily Gemini, monthly Tavily) | `clicky/usage_store.py` |
| Saved settings (workspace, shell switch, voice and speak switches, your name; the mode is never saved) | `clicky/state_store.py` |
| Only one copy runs | `clicky/single_instance.py` |
| Browser extension and its relay | `extension/`, `clicky/webhands/` |
| Desktop launcher | `scripts/clicky-launch` |
