from __future__ import annotations

import logging
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

logger = logging.getLogger(__name__)

# "minimal" is deliberately not allowed: the fast model skipped the [POINT]
# tag with no thinking, and gemini-3.8-flash doesn't support it at all.
ALLOWED_THINKING_LEVELS = ("low", "medium", "high")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = Field(
        default="",
        description=(
            "Gemini API key from Google AI Studio. Empty is allowed so Code mode "
            "still works; vision requests then show a 'key missing' message."
        ),
    )
    gemini_model: str = Field(
        default="gemini-3.8-flash",
        description="Strong Gemini model: backup when the fast one fails, or first with the strong button.",
    )
    gemini_thinking_level: str = Field(default="medium", description="Thinking level for GEMINI_MODEL.")
    gemini_fast_model: str = Field(
        default="gemini-3.5-flash-lite",
        description="Fast Gemini model, answers every question first (unless the strong button is on).",
    )
    gemini_fast_thinking_level: str = Field(
        default="medium",
        description="Thinking level for GEMINI_FAST_MODEL.",
    )
    fast_first_word_timeout_s: float = Field(
        default=10.0,
        description="Seconds the fast model (attempt + busy retry) gets to produce its first word.",
    )
    strong_takeover_timeout_s: float = Field(
        default=20.0,
        description="Seconds the strong model gets when it takes over from a failed fast model.",
    )
    strong_request_timeout_s: float = Field(
        default=90.0,
        description="Seconds the strong model gets when asked for with the strong button.",
    )
    fallback_rounds: int = Field(
        default=3,
        description="Rounds of fast-then-strong tries before giving up (default flow only).",
    )
    round_pause_s: float = Field(default=3.0, description="Pause between fallback rounds.")
    writing_strong_timeout_s: float = Field(
        default=30.0,
        description="Seconds the strong model gets to start a draft (writing) before the fast model takes over.",
    )
    retry_wait_s: float = Field(default=2.0, description="Wait before retrying a busy model.")

    tavily_api_key: str = Field(
        default="",
        description="Tavily API key for web search (search button). Empty = search off; everything else works.",
    )
    hotkey: str = Field(
        default="<ctrl>+<alt>+<space>",
        description=(
            "pynput-style global hotkey to open the input overlay. "
            "Examples: '<ctrl>+<alt>+<space>', '<ctrl>+<shift>+c', '<f12>'. "
            "Modifier-only combos (just ctrl+alt) are not supported reliably on Linux."
        ),
    )

    link_browser_command: str = Field(
        default="opera-gx",
        description=(
            "Command used to open links clicked in the bubble (search sources). "
            "The URL is appended as the last argument. Empty = system default browser."
        ),
    )
    my_name: str = Field(
        default="",
        description=(
            "Your name, for sign-offs in Write mode (\"Best regards,\" then this name). Empty = read it "
            "from the screen, else the name you gave Clicky before, else Clicky asks once."
        ),
    )
    max_tokens: int = Field(
        default=8192,
        description="Output token cap per answer. Includes Gemini's thinking tokens.",
    )

    # --- Local OCR check (tesseract, before any screenshot leaves) ----------------
    ocr_timeout_s: float = Field(
        default=6.0, gt=0,
        description="Seconds one tesseract run may take. Past it, no screenshot is sent.",
    )
    ocr_memory_cap_mb: int = Field(
        default=400, gt=0,
        description="Hard memory cap for one tesseract run, in MB. Past it the run is killed.",
    )
    ocr_threads: int = Field(default=1, gt=0, description="Threads each tesseract run may use.")

    # --- Answer shapes (Vision): what the answer looks like, when the strong model is used ---------
    # Lists are comma separated. Matching is by whole words, upper or lower case.
    answer_shapes_on: bool = Field(
        default=True,
        description="Master switch for the answer-shape picker (and the offer / auto-escalate steps).",
    )
    override_short_words: str = Field(
        default="short,shorter,brief,briefly,tl;dr,tldr,one line,one sentence,in a sentence,keep it short",
        description="Your own words that ask for a short answer: they beat the shape picker's own guess.",
    )
    override_full_words: str = Field(
        default="explain fully,fully explain,in detail,in depth,step by step,full solution,"
        "walk me through,thorough,thoroughly,every step,show your work,show the steps",
        description="Your own words that ask for a full answer: they beat the shape picker's own guess.",
    )
    auto_escalate_on: bool = Field(
        default=True,
        description="Hard-looking questions go straight to the strong model (the strong button still works).",
    )
    hard_strong_words: str = Field(
        default="derive,derivation,integrate,integral,differentiate,derivative,prove,proof,theorem,"
        "equation,equations,physics,velocity,acceleration,momentum,torque,voltage,resistance,"
        "kinematics,thermodynamics,eigenvalue,matrix,probability,traceback,stack trace,segfault,"
        "exception,compile error,compiler error,syntax error,type error,debug,debugging,"
        "doesn't compile,not working,crashes,crashing,algorithm complexity,time complexity",
        description="Words that strongly suggest a hard question (math, physics, debugging). Each counts 2.",
    )
    hard_weak_words: str = Field(
        default="why does,why is,why do,how does,how do,difference between,compare,calculate,"
        "solve,optimize,refactor,error,bug,fails,failing,figure out,work out",
        description="Words that mildly suggest a hard question. Each counts 1.",
    )
    hard_unit_words: str = Field(
        default="m/s,m/s2,kg,newton,newtons,joule,joules,watt,watts,volt,volts,amp,amps,ohm,ohms,hz,"
        "kelvin,pascal,pascals,mph,km/h,°c,°f,rad,mol",
        description="A number followed by one of these units counts 1 (a physics-style problem).",
    )
    hard_score_hard: int = Field(default=3, ge=1, description="This score or more: hard, strong model, no check.")
    hard_score_easy: int = Field(default=0, ge=0, description="This score or less: simple, fast model, no check.")
    hard_check_min_words: int = Field(
        default=4, ge=1, description="In between, a question shorter than this many words counts as simple."
    )
    hard_check_timeout_s: float = Field(
        default=4.0, gt=0, description="Seconds the fast model gets to say hard or easy when the score is unsure."
    )
    offer_yes_words: str = Field(
        default="yes,yeah,yep,yup,sure,ok,okay,please do,do it,go ahead,sounds good,absolutely,"
        "definitely,go for it,yes please",
        description="A short reply made of these (plus the filler words) says yes to Zov's offered next step.",
    )
    offer_yes_filler: str = Field(
        default="please,thanks,thank,you,now,do,it,that,go,ahead,of,course,and,then",
        description="Extra words allowed around a yes. A reply of only filler is not a yes.",
    )
    offer_no_words: str = Field(
        default="no,nope,not,don't,dont,never,stop,cancel,skip,without",
        description="Any of these in a reply means it is not a yes.",
    )
    spoken_line_solution: str = Field(
        default="here's the worked solution on your screen.",
        description="What Zov says aloud instead of reading a worked solution.",
    )
    spoken_line_fix: str = Field(
        default="here's the fix on your screen.",
        description="What Zov says aloud instead of reading a code fix.",
    )
    spoken_line_draft: str = Field(
        default="here's the draft on your screen.",
        description="What Zov says aloud instead of reading a draft.",
    )
    speech_equation_lines: int = Field(
        default=3, ge=1,
        description="An untagged answer with this many equation-like lines is spoken as a worked solution line.",
    )

    # --- Math on paper (solution and fix answers, bubble only) -------------------
    # The model writes plain math (a/b, x^2, v_0, sqrt(x), a*b); the bubble shows it as on paper.
    # The voice, the memory and the model never see the converted text. Lists are comma separated.
    math_display_on: bool = Field(
        default=True,
        description="Show worked solutions and fixes the way math looks on paper (stacked fractions, "
        "raised powers, lowered subscripts, the root and times signs). False = the text as written.",
    )
    math_display_shapes: str = Field(
        default="solution,fix",
        description="The answer shapes that get the paper look. Quick facts and normal chat never do.",
    )
    math_sup_from: str = Field(
        default="0123456789+-",
        description="Characters that can be raised. Pairs with MATH_SUP_TO, same length, same order.",
    )
    math_sup_to: str = Field(
        default="\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207a\u207b",
        description="The raised form of each MATH_SUP_FROM character.",
    )
    math_sub_from: str = Field(
        default="0123456789aehijklmnoprstuvx",
        description="Characters that can be lowered. Pairs with MATH_SUB_TO, same length, same order.",
    )
    math_sub_to: str = Field(
        default="\u2080\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089\u2090\u2091\u2095\u1d62"
        "\u2c7c\u2096\u2097\u2098\u2099\u2092\u209a\u1d63\u209b\u209c\u1d64\u1d65\u2093",
        description="The lowered form of each MATH_SUB_FROM character.",
    )
    math_root_sign: str = Field(default="\u221a", description="What sqrt(...) becomes.")
    math_times_sign: str = Field(default="\u00d7", description="What * between two values becomes.")
    math_divider_char: str = Field(default="\u2500", description="The line between a stacked top and bottom.")
    math_mono_on: bool = Field(
        default=True,
        description="Show a solution or a fix in a monospace font so stacked fractions line up. "
        "The rest of the bubble keeps its font.",
    )
    math_mono_family: str = Field(
        default="DejaVu Sans Mono",
        description="The monospace font for a solution or a fix (the system picks a fallback if missing).",
    )
    math_keep_prefixes: str = Field(
        default="now:,change to:",
        description="Lines starting with these (the fix's two code lines) are never changed.",
    )

    # --- Voice (push-to-talk) ---------------------------------------------------
    voice_enabled: bool = Field(
        default=True,
        description="Master switch for voice. False = no talk key, nothing spoken (tray toggle hidden).",
    )
    voice_dir: str = Field(
        default=str(Path.home() / ".local" / "share" / "clicky" / "voice"),
        description=(
            "Where whisper.cpp, the Whisper model, Piper's environment, its voice and "
            "error.wav live (see README for the layout)."
        ),
    )
    talk_key_code: int = Field(
        default=63,
        description=(
            "Linux key code of the hold-to-talk key, read straight from the keyboard. "
            "63 = F5 (Fn+F5 on keyboards whose top row sends media keys by default)."
        ),
    )
    voice_silence_level: int = Field(
        default=300,
        description=(
            "Loudness (RMS of 16-bit samples) below which a stretch of recording counts "
            "as silence. Raise it if room noise keeps being transcribed; lower it if "
            "quiet speech is skipped."
        ),
    )

    # --- Claude Code (Code mode) -----------------------------------------------
    claude_code_path: str = Field(
        default="claude",
        description="Path to the `claude` CLI. Override if not on PATH.",
    )
    claude_code_workspace: str = Field(
        default=str(PROJECT_ROOT),
        description=(
            "Default working directory for Code mode. Override per-prompt with "
            "an `@/path/to/dir` prefix in the input. Defaults to the Clicky repo "
            "itself so Clicky can hack on its own source out of the box."
        ),
    )
    claude_code_model: str = Field(
        default="",
        description="Optional model alias (e.g. 'sonnet', 'opus'). Empty = Claude Code default.",
    )
    claude_code_max_turns: int = Field(
        default=0,
        description="Hard cap on agent turns per prompt. 0 = no cap (let Claude Code decide).",
    )

    @field_validator("gemini_thinking_level", "gemini_fast_thinking_level", mode="after")
    @classmethod
    def _check_thinking_level(cls, value: str, info) -> str:
        level = value.strip().lower()
        if level in ALLOWED_THINKING_LEVELS:
            return level
        fallback = "medium"
        logger.warning(
            "%s=%r isn't one of %s; using %r",
            info.field_name.upper(),
            value,
            ", ".join(ALLOWED_THINKING_LEVELS),
            fallback,
        )
        return fallback


settings = Settings()
