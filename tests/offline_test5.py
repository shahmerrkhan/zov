"""Offline unit tests for voice: talk key, Whisper runner, cutter, listener, Piper streaming,
spoken keywords, tool-line stripping, search query step, chat memory. No network.
Real whisper-cli / Piper from ~/.local/share/clicky/voice are used where noted (no sound played)."""
import asyncio, os, struct, sys, tempfile, time, wave
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

TMP = Path(tempfile.mkdtemp(prefix="voice5-", dir=sys.argv[2]))
# VOICE_DIR: the voice programs (same setting as Clicky's); CLICKY_TEST_CLIP: a 5-min 16 kHz mono speech clip.
# Without them the checks that need them print SKIP (never a pass) and the rest still run.
VOICE = Path(os.environ.get("VOICE_DIR") or Path.home() / ".local/share/clicky/voice")
CLIP = Path(os.environ.get("CLICKY_TEST_CLIP") or Path.home() / ".local/share/clicky/test-files/clip16k.wav")
WHISPER = (VOICE / "whisper/bin/whisper-cli", VOICE / "whisper/models/ggml-base.en.bin")
PIPER = (VOICE / "piper/venv/bin/python", VOICE / "piper/voices/en_US-lessac-medium.onnx")
HAVE_WHISPER = all(p.exists() for p in WHISPER)
HAVE_PIPER = all(p.exists() for p in PIPER)
HAVE_CLIP = CLIP.is_file()
VOICE_SKIPS = []
def skip(name, why):
    print(f"SKIP {name}  [skipped ({why})]")
    VOICE_SKIPS.append(name)
PCM = b""
if HAVE_CLIP:
    with wave.open(str(CLIP)) as w:
        PCM = w.readframes(w.getnframes())
SEC = 32000

# ---------- talk key monitor (fake keyboard = a pipe)
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky.input import push_to_talk as P

devfile = TMP / "devices"
devfile.write_text(
    "N: Name=\"AT Translated Set 2 keyboard\"\nH: Handlers=sysrq kbd event3 leds\nB: KEY=402000000 3803078f800d001 feffffdfffefffff fffffffffffffffe\n\n"
    "N: Name=\"Power Button\"\nH: Handlers=kbd event1\nB: KEY=10000000000000 0\n\n"
    "N: Name=\"Mouse\"\nH: Handlers=mouse0 event4\nB: KEY=1f0000 0 0 0 0\n")
check("keyboard_devices: only keyboards that have F5 (63)", P.keyboard_devices(63, devfile) == ["/dev/input/event3"], P.keyboard_devices(63, devfile))
real = P.keyboard_devices(63)
if os.path.isdir("/dev/input"):
    check("real machine: F5 keyboards found and readable without sudo", bool(real) and all(os.access(p, os.R_OK) for p in real), real)
else:  # a container or CI box with no input devices at all
    skip("real machine: F5 keyboards found and readable without sudo", "no /dev/input on this machine")

def ev(code, value):
    return struct.pack("llHHi", 0, 0, 1, code, value) + struct.pack("llHHi", 0, 0, 0, 0, 0)

r, wfd = os.pipe()
held = {"down": True}
mon = P.PushToTalkMonitor(63, find_devices=lambda c: [f"/proc/self/fd/{r}"], check_key_down=lambda fd, c: held["down"], grab_in_x11=False)
got = []
mon.pressed.connect(lambda: got.append("press")); mon.released.connect(lambda why: got.append(f"release:{why}"))
mon.escape_pressed.connect(lambda: got.append("esc")); mon.problem.connect(lambda m: got.append(f"problem:{m}"))
mon.start()
def pump(seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents(); time.sleep(0.02)
pump(0.3)
os.write(wfd, ev(63, 1) + b"".join(ev(63, 2) for _ in range(20)) + ev(63, 0)); pump(0.5)
check("hold with key repeat = one press + one release", got == ["press", "release:key"], got)
got.clear(); os.write(wfd, ev(30, 1) + ev(30, 0) + ev(1, 1) + ev(1, 0)); pump(0.4)
check("other keys ignored, Esc reported", got == ["esc"], got)
got.clear(); os.write(wfd, ev(63, 1)); pump(0.3); held["down"] = False; pump(1.6)
check("missed release caught by the once-a-second check", got == ["press", "release:lost"], got)
held["down"] = True; got.clear(); os.write(wfd, ev(63, 0)); pump(0.3)
check("stray release after a 'lost' one is ignored", got == [], got)
os.write(wfd, ev(63, 1)); pump(0.3); got.clear(); mon.stop(); pump(0.3)
check("stopping while held reports a release (nothing left recording)", got == ["release:lost"], got)
os.close(wfd)
mon2 = P.PushToTalkMonitor(63, find_devices=lambda c: ["/dev/input/nope"], grab_in_x11=False)
probs = []; mon2.problem.connect(probs.append); mon2.start(); pump(0.4); mon2.stop(); pump(0.1)
check("unreadable keyboard -> clear problem message", probs and "input' group" in probs[0], probs)
import subprocess
SKIPPED = []
try:
    g = P._X11KeyGrab(63); g.drain(); g.close(); ok = True
except Exception as exc:  # noqa
    ok = repr(exc)
# A running Clicky holds F5 for the talk key: then this check can't run here. It's skipped, never a pass.
clicky_running = subprocess.run(["pgrep", "-f", "python -m clicky"], capture_output=True).returncode == 0
if ok is not True and "already grabbed" in ok and clicky_running:
    print("SKIP X11: F5 can be grabbed and released on this display  [skipped (F5 held by running Clicky)]")
    SKIPPED.append("F5 grab")
else:
    check("X11: F5 can be grabbed and released on this display", ok is True, ok)

# ---------- whisper runner
from clicky.audio.heavy_slot import HeavySlot
from clicky.transcription import whisper as Wh
raw = "\n[00:00:00.000 --> 00:00:02.000]   Hello there.\n[00:00:02.000 --> 00:00:04.000]   [BLANK_AUDIO] (wind blowing) How are you?\n"
check("clean: timestamps and non-speech labels removed", Wh.clean_transcript(raw) == "Hello there. How are you?", Wh.clean_transcript(raw))
check("clean: runaway repeats collapsed", Wh.drop_repeated_phrases("thank you. thank you. thank you. thank you. thank you. ok") == "thank you. ok")
check("clean: up to 3 genuine repeats kept", Wh.drop_repeated_phrases("no no no stop") == "no no no stop")
check("clean: long repeated phrase collapsed", Wh.drop_repeated_phrases(("a b c d e f " * 6) + "end") == "a b c d e f end")

slot = HeavySlot()
work = TMP / "work"
if HAVE_WHISPER and HAVE_CLIP:
    tr = Wh.WhisperTranscriber(*WHISPER, work, slot)
    t0 = time.time(); text = asyncio.run(tr.transcribe(PCM[: 12 * SEC])); took = time.time() - t0
    check("real whisper-cli: 12 s piece transcribed", text.lower().startswith("okay, so i want to walk you through"), f"{took:.1f}s {text[:70]!r}")
    check("piece audio file deleted afterwards", list(work.glob("*.wav")) == [])
else:
    why = "no voice programs" if not HAVE_WHISPER else "no test clip"
    skip("real whisper-cli: 12 s piece transcribed", why)
    skip("piece audio file deleted afterwards", why)

fake = TMP / "fake-whisper"
fake.write_text("#!/bin/sh\nexec sleep 30\n"); fake.chmod(0o755)
trs = Wh.WhisperTranscriber(fake, Path("m"), work, slot, timeout_s=1)
async def timeout_case():
    t0 = time.time()
    try:
        await trs.transcribe(b"\0\0" * 1600); return "no error", 0
    except Wh.PieceFailed as exc:
        return str(exc), time.time() - t0
msg, secs = asyncio.run(timeout_case())
check("piece time limit -> PieceFailed, Whisper killed", "longer than 1 s" in msg and secs < 3, (msg, round(secs, 1)))
check("no piece file left after a timeout", list(work.glob("*.wav")) == [])

# ---------- piece cutter
from clicky.audio.recorder import PieceCutter, Recorder
if HAVE_CLIP:
    cut = PieceCutter(silence_level=300)
    pieces = []
    for i in range(0, len(PCM), 3200):
        pieces += cut.feed(PCM[i:i + 3200])
    pieces.append(cut.finish())
    lens = [round(len(p) / SEC, 1) for p in pieces]
    check("5-min clip: pieces 20-30 s (last one shorter)", all(20 <= l <= 30 for l in lens[:-1]) and lens[-1] <= 30, lens)
    check("no audio lost or duplicated", sum(len(p) for p in pieces) == len(PCM))
    check("silent piece detected", cut.is_silent(b"\0\0" * 16000) and not cut.is_silent(PCM[:SEC * 3]))
    c2 = PieceCutter(300); c2.feed(PCM[:SEC * 2]); c2.feed(b"\0" * SEC * 5)
    check("silence timer counts quiet seconds", 4.8 <= c2.silent_for_s <= 5.2, c2.silent_for_s)
else:
    for name in ("5-min clip: pieces 20-30 s (last one shorter)", "no audio lost or duplicated", "silent piece detected",
                 "silence timer counts quiet seconds"):
        skip(name, "no test clip")

# ---------- real recorder process (fake parec = a script printing audio)
fake_parec = TMP / "fake-parec"
fake_parec.write_text("#!/usr/bin/env python3\nimport sys, time\nwhile True:\n    sys.stdout.buffer.write(b'\\x10\\x27' * 1600); sys.stdout.buffer.flush(); time.sleep(0.1)\n")
fake_parec.chmod(0o755)
async def rec_case():
    got = []
    rec = Recorder(got.append, [str(fake_parec)])
    await rec.start(); await asyncio.sleep(0.6); proc = rec._proc
    await rec.stop()
    return sum(len(g) for g in got), proc.returncode
n, rc = asyncio.run(rec_case())
check("recorder delivers audio and stops the recorder process", n >= 3200 * 3 and rc is not None, (n, rc))

# ---------- listener (fake recorder + fake transcribe)
from clicky.transcription.listener import PART_MISSING, AutoStop, VoiceListener
class FeedRecorder:
    def __init__(self, on_audio): self.on_audio = on_audio; self.stopped = False
    async def start(self): pass
    async def stop(self): self.stopped = True

async def listener_case(audio, fail_on=(), **kw):
    calls, stops = [], []
    async def transcribe(pcm):
        calls.append(len(pcm)); await asyncio.sleep(0.01)
        if len(calls) in fail_on: raise Wh.PieceFailed("boom")
        return f"p{len(calls)}"
    lst = VoiceListener(transcribe, TMP / "lw", 300, stops.append, make_recorder=FeedRecorder, **kw)
    await lst.start()
    for i in range(0, len(audio), 3200):
        lst._recorder.on_audio(audio[i:i + 3200])
        if i % (SEC * 10) == 0: await asyncio.sleep(0)
    text = await lst.finish()
    return text, calls, stops, lst
if HAVE_CLIP:
    text, calls, stops, lst = asyncio.run(listener_case(PCM))
    check("listener: pieces transcribed in order while talking", text == " ".join(f"p{i}" for i in range(1, len(calls) + 1)) and len(calls) >= 10, (text[:40], len(calls)))
    text, calls, stops, lst = asyncio.run(listener_case(PCM[: SEC * 70], fail_on=(2,)))
    check("failed piece -> [part missing], rest kept", text == f"p1 {PART_MISSING} p3", text)
else:
    skip("listener: pieces transcribed in order while talking", "no test clip")
    skip("failed piece -> [part missing], rest kept", "no test clip")
text, calls, stops, lst = asyncio.run(listener_case(b"\0\0" * SEC * 40))
check("all-silent recording: Whisper never runs, empty transcript", text == "" and calls == [] and lst.pieces_skipped_silent >= 1, (text, calls))
if HAVE_CLIP:
    text, calls, stops, lst = asyncio.run(listener_case(PCM[: SEC * 5] + b"\0\0" * SEC * 8, silence_stop_s=6))
    check("silence safety net fires (2 min in the app; 6 s here)", stops == [AutoStop.SILENCE], stops)
    text, calls, stops, lst = asyncio.run(listener_case(PCM[: SEC * 5], min_free_disk_bytes=10**18))
    check("disk under the limit -> stops right away", stops == [AutoStop.DISK], stops)
else:
    skip("silence safety net fires (2 min in the app; 6 s here)", "no test clip")
    skip("disk under the limit -> stops right away", "no test clip")

# ---------- Piper: sentence splitting, cleaning, streaming
from clicky.tts import piper as Pi
sp = Pi.SentenceSplitter()
seq = ["Hel", "Hello there. How", "Hello there. How are you? I'm fi", "Hello there. How are you? I'm fine, version 3.14 works."]
outs = [sp.feed(s) for s in seq]
check("splitter: each sentence once, decimals not split", outs == [[], ["Hello there."], ["How are you?"], []] and sp.flush() == ["I'm fine, version 3.14 works."], (outs, ))
check("speakable: no POINT tag, links, markdown", Pi.speakable("**Click** the `Send` button at https://x.com/a. [POINT:10,20:send]") == "Click the Send button at .")
check("speakable: symbols-only line dropped", Pi.speakable("```\ncode\n```") == "")

LOG = TMP / "piper.log"
fake_piper = TMP / "fake-piper"
fake_piper.write_text(f"""#!/usr/bin/env python3
import os, sys, time
log = open({str(LOG)!r}, "a", buffering=1)
log.write(f"start {{os.getpid()}}\\n")
for line in sys.stdin:
    log.write("say " + line)
    sys.stdout.buffer.write(b"\\0\\0" * 2205); sys.stdout.buffer.flush()
    time.sleep(float(os.environ.get("FAKE_PIPER_SLEEP", "0")))
log.write("end\\n")
""")
fake_piper.chmod(0o755)
PLAYED = TMP / "played.raw"
player = ["sh", "-c", f"cat > {PLAYED}"]

async def speak_case(chunks, stop_after=None):
    LOG.write_text("")
    ans = Pi.SpokenAnswer(lambda: Pi.PiperSpeaker(Path("x"), Path("v"), slot, player_command=player, piper_command=[str(fake_piper)]))
    for c in chunks:
        ans.feed(c); await asyncio.sleep(0.05)
    if stop_after is not None:
        await asyncio.sleep(stop_after); await ans.stop()
    else:
        ans.end(chunks[-1]); await ans.wait()
    return LOG.read_text()
log = asyncio.run(speak_case(["First one. Sec", "First one. Second one! And", "First one. Second one! And the last"]))
check("one Piper run per answer, sentences in order", log.count("start") == 1 and log.endswith("say First one.\nsay Second one!\nsay And the last\nend\n"), log)
check("audio reached the player", PLAYED.stat().st_size == 3 * 4410)
os.environ["FAKE_PIPER_SLEEP"] = "5"
log = asyncio.run(speak_case(["One. Two. Three. Four."], stop_after=0.3))
pid = int(log.split()[1])
alive = os.path.exists(f"/proc/{pid}") and "zombie" not in open(f"/proc/{pid}/status").read().lower()
check("stop() kills Piper mid-answer", not alive and "end" not in log, log)
check("slot released after stop", not slot._lock.locked())
os.environ["FAKE_PIPER_SLEEP"] = "0"

async def exclusive_case():
    order = []
    os.environ["FAKE_PIPER_SLEEP"] = "0.4"
    ans = Pi.SpokenAnswer(lambda: Pi.PiperSpeaker(Path("x"), Path("v"), slot, player_command=player, piper_command=[str(fake_piper)]))
    ans.feed("A. B. C. ")
    await asyncio.sleep(0.2)
    async def whisper_like():
        async with slot.hold("whisper"):
            order.append(("whisper", time.time()))
    t = asyncio.ensure_future(whisper_like())
    await asyncio.sleep(0.3)
    order.append(("whisper waited", t.done() is False))
    ans.end(); await ans.wait(); order.append(("piper done", time.time()))
    await t
    os.environ["FAKE_PIPER_SLEEP"] = "0"
    return order
order = asyncio.run(exclusive_case())
check("Whisper waits while Piper holds the slot", order[0] == ("whisper waited", True) and order[2][1] >= order[1][1], order)

# real Piper streaming into a fake player (no sound): one process, raw audio produced
async def real_piper():
    ans = Pi.SpokenAnswer(lambda: Pi.PiperSpeaker(*PIPER, slot, player_command=player))
    t0 = time.time(); ans.feed("Testing one two. "); ans.end("Testing one two. And three."); await ans.wait()
    return time.time() - t0
if HAVE_PIPER:
    secs = asyncio.run(real_piper())
    check("real Piper -> raw audio stream (two sentences)", PLAYED.stat().st_size > 22050 * 2, f"{PLAYED.stat().st_size} bytes in {secs:.1f}s")
else:
    skip("real Piper -> raw audio stream (two sentences)", "no voice programs")

# ---------- spoken keywords, tool lines
from clicky.llm.prefixes import parse_spoken_prefixes as sp_
cases = {
    "Power mode, what is this?": (True, False, "What is this?"),
    "Web search. Who won the cup?": (False, True, "Who won the cup?"),
    "web search power mode latest python": (True, True, "Latest python"),
    "Power-mode websearch: x": (True, True, "X"),
    "What is power mode?": (False, False, "What is power mode?"),
    "is a web search better": (False, False, "is a web search better"),
    "Power mode.": (True, False, ""),
}
bad = [(k, (r.strong, r.search, r.question)) for k, v in cases.items() if ((r := sp_(k)).strong, r.search, r.question) != v]
check(f"spoken keywords at the start only ({len(cases)} cases)", not bad, bad)
from clicky.llm.claude_code import strip_tool_lines
cc = "Looking.\n\n› Read: README.md\n\nThe project is fine.\n\n✎ Edit: ~/x.py\n\n$ Bash: ls -la\n\n🔎 Grep: foo in ~/src\n\nDone."
check("Code mode: tool lines removed before speaking", strip_tool_lines(cc) == "Looking.\n\nThe project is fine.\n\nDone.", repr(strip_tool_lines(cc)))
check("prose starting with › kept unless it looks like a tool", strip_tool_lines("› this is prose here") == "› this is prose here")

# ---------- search query step
from clicky.llm import search_query as SQ
from clicky.llm.gemini import LabeledImage
class FakeGem:
    def __init__(self, result): self.result = result; self.calls = []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append((request, model, thinking_level))
        if isinstance(self.result, Exception): raise self.result
        if self.result == "slow": await asyncio.sleep(5)
        return self.result
img = [LabeledImage(b"\xff\xd8", "screen 1 (primary focus)")]
g = FakeGem('"Python 3.14 release date."\n')
q, by_model = asyncio.run(SQ.write_search_query(g, "gemini-3.5-flash-lite", __import__("gate_fakes").words("um so what's the newest python like the release date"), img))
check("query step: short query from the model, quotes and dot stripped", (q, by_model) == ("Python 3.14 release date", True), q)
check("query step: fast model, low thinking, screenshot included", g.calls[0][1:] == ("gemini-3.5-flash-lite", "low") and g.calls[0][0].images == img)
long_t = __import__("gate_fakes").words(" ".join(f"w{i}" for i in range(500)))
q, by_model = asyncio.run(SQ.write_search_query(FakeGem(RuntimeError("503")), "m", long_t, img))
check("query step fails -> start of transcript (30 words)", q == " ".join(f"w{i}" for i in range(30)) and not by_model)
q, by_model = asyncio.run(SQ.write_search_query(FakeGem("slow"), "m", __import__("gate_fakes").words("find x"), img, timeout_s=0.2))
check("query step too slow -> transcript", q == "find x" and not by_model)
q, _ = asyncio.run(SQ.write_search_query(FakeGem("x" * 900), "m", __import__("gate_fakes").words("q"), img))
check("query capped at 400 characters", len(q) == 400)

# ---------- chat memory
from clicky.llm import memory as M
from clicky.privacy import gate as GT
def answer_text(t): return GT.model_reply(t, GT._new_serial())  # an answer from a gated request (B3)
async def mem_case(writer):
    m = M.ChatMemory(writer)
    for i in range(1, 8):
        m.add(GT.user_words(f"q{i}"), answer_text(f"a{i}")); await asyncio.sleep(0)
    await m.wait_idle()
    return m
seen = []
async def writer(req, sp):
    seen.append(req.user_prompt); await asyncio.sleep(0.05); return answer_text("summary v" + str(len(seen)))
m = asyncio.run(mem_case(writer))
check("memory: last 5 kept word for word", [t.user_text for t in m.recent] == ["q3", "q4", "q5", "q6", "q7"])
check("memory: older ones summarized in the background, batched", m.summary.startswith("summary v") and "q1" in seen[0] and any("q2" in s for s in seen), seen)
check("memory: summary prompt asks for ~150 words", "150 words" in M.SUMMARY_SYSTEM_PROMPT)
async def bad_writer(req, sp): raise RuntimeError("busy")
async def keep_case():
    m = M.ChatMemory(bad_writer); m.summary = "old"
    for i in range(7): m.add(GT.user_words(f"q{i}"), answer_text("a"))
    await m.wait_idle(); return m
m = asyncio.run(keep_case())
check("memory: failed summary keeps the old one, drops the fallen-out exchange", m.summary == "old" and len(m.recent) == 5)
check("summary goes into the system prompt", "earlier part of this conversation" in M.summary_for_system_prompt(answer_text("x")) and M.summary_for_system_prompt("") == "")

print(f"\n{sum(PASS)}/{len(PASS)} passed" + (", 1 skipped (F5 held by running Clicky)" if SKIPPED else "")
      + (f", {len(VOICE_SKIPS)} skipped (each SKIP line says why)" if VOICE_SKIPS else ""))
sys.exit(0 if all(PASS) else 1)
