"""One-picture step 4 by hand, on the Xephyr test desktop :7 only: the early read racing the Enter look.

Real grabs of :7, the real window list and the real tesseract; no model, no network. The windows are our own
made-up ones (a small Qt "stage" process inside :7, driven over its stdin): they are not part of the look's
process, so they are ordinary windows to it. Your session is only read for idle time; nothing is typed or
clicked anywhere. Refused if :7 is in use; never --replace.
Usage: CLICKY_LIVE=1 CLICKY_SUITES=xephyr_onepic_race tests/live/run_live.sh
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAGE = {"text": "PURPLE HARBOR NOTES", "secret": False, "blink": False, "private": None, "note": False}
PRIVATE_A, PRIVATE_B = (780, 330), (780, 560)
PRIVATE_SIZE = (400, 150)


def stage_main():
    """Runs inside :7: the made-up windows. One JSON state per stdin line; "ok" once it is painted."""
    import queue
    import threading

    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

    app = QApplication([])

    def window(title, geometry, *texts):
        w = QWidget()
        w.setWindowTitle(title)
        w.setStyleSheet("background: white; color: black; font-family: 'DejaVu Sans'; font-size: 24px;")
        layout = QVBoxLayout(w)
        labels = [QLabel(t) for t in texts]
        for label in labels:
            layout.addWidget(label)
        w.setGeometry(*geometry)
        return w, labels

    main, (text, still, secret) = window("Scratch stage", (40, 60, 640, 420), "", "Quiet grey river stones", "")
    blink, (spin,) = window("Scratch blink", (780, 60, 400, 160), "Loading please wait")
    private, _ = window("Sign in - Scratch Bank", (*PRIVATE_A, *PRIVATE_SIZE), "Saved total $4,821.50")
    note, _ = window("Scratch note", (60, 600, 400, 120), "Garden shed number 7315")
    main.show()
    blink.show()
    turn = [0]

    def tick():
        turn[0] += 1
        glyph = "|/-\\"[turn[0] % 4]
        spin.setText(f"{glyph} Loading please wait {glyph}")
        spin.setStyleSheet("background: " + ("yellow" if turn[0] % 2 else "white"))
        blink.setWindowTitle(f"Scratch blink {glyph}")

    timer = QTimer()
    timer.timeout.connect(tick)
    lines: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line) for line in sys.stdin], daemon=True).start()

    def apply():
        try:
            state = json.loads(lines.get_nowait())
        except queue.Empty:
            return
        text.setText(state["text"])
        secret.setText("Card 4111 1111 1111 1111" if state["secret"] else "")
        if state["blink"]:
            timer.start(60)
        else:
            timer.stop()
            spin.setText("Loading please wait")
            spin.setStyleSheet("background: white")
            blink.setWindowTitle("Scratch blink")
        if state["private"]:
            private.move(*state["private"])
            private.show()
        else:
            private.hide()
        note.setVisible(state["note"])
        app.processEvents()
        QTimer.singleShot(300, lambda: print("ok", flush=True))

    poll = QTimer()
    poll.timeout.connect(apply)
    poll.start(20)
    app.exec()


def probe_main(repo):
    """Runs inside :7: the eight cases, with Clicky's own privacy code."""
    if os.environ.get("DISPLAY") != ":7" or not os.environ.get("CLICKY_TEST_WORLD"):
        print("FAIL refused: not inside the :7 test world")
        return 2
    sys.path.insert(0, repo)
    os.environ["GEMINI_API_KEY"] = "fake"
    os.environ["TAVILY_API_KEY"] = ""
    import asyncio
    import logging

    from PIL import ImageChops

    from clicky.config import settings
    from clicky.privacy import capture as C
    from clicky.privacy import ocr as O

    settings.one_picture = True
    settings.ocr_reread_s = 60.0  # one early pass per job
    lines: list[str] = []

    class Catch(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    logging.getLogger("clicky").addHandler(Catch())
    logging.getLogger("clicky").setLevel(logging.DEBUG)

    def check(name, cond, extra=""):
        print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""), flush=True)

    stage = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--stage"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
    state = dict(STAGE)

    def show(**change):
        state.update(change)
        stage.stdin.write(json.dumps(state) + "\n")
        stage.stdin.flush()
        if stage.stdout.readline().strip() != "ok":
            raise RuntimeError("the stage died")
        time.sleep(0.4)

    grabbed = []

    def sources(between=None):
        src = C.Sources()
        real_grab, real_tree = src.grab, src.tree
        lists = [0]

        def grab(*box):
            grabbed.append(real_grab(*box))
            return grabbed[-1]

        def tree(disp):
            found = real_tree(disp)
            lists[0] += 1
            if between is not None and lists[0] == 1:
                between()
            return found

        src.grab, src.tree = grab, tree
        return src

    def look(between=None):
        grabbed.clear()
        lines.clear()
        shot = asyncio.run(C.look(sources(between)))
        return shot, shot.local_image(), len(grabbed), grabbed[-1] if grabbed else None

    def same(a, b):
        return a.size == b.size and ImageChops.difference(a, b).getbbox() is None

    def words(image):
        return " ".join(w.text for w in O.read(image.convert("L"), "Latin", 11, time.monotonic() + 20))

    def counts():
        """(read, reused) of the look's own picture read."""
        for m in lines:
            if "picture ocr:" in m and " cell(s) (" in m:
                part = m.split(" cell(s) (")[1].split(")")[0].replace(" read", "").replace(" reused", "")
                return tuple(int(v) for v in part.split(","))
        return (-1, -1)

    def no_lack_of_time():
        return not any(("out of time" in m or "not read in time" in m or "slot busy" in m) and "ocr pass (early)"
                       not in m for m in lines)

    def fresh(**change):
        O.cancel_early()
        until(lambda: O._early is None)
        O.clear_cache()
        show(**{**STAGE, **change})

    def until(cond, limit=30.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.01)
        return False

    def early_done():
        lines.clear()
        job = C.warm_start()
        ok = until(lambda: any("early: one picture:" in m for m in lines))
        return job, ok

    try:
        fresh(blink=True)
        shot, sent, grabs, raw = look()
        check("1 blinking window, changing title, spinner: one grab, sendable, nothing blacked",
              grabs == 1 and shot.sendable and same(sent, raw), (grabs, shot.sendable, shot.note()))

        fresh()
        lines.clear()
        job = C.warm_start()
        running = until(lambda: O._running_job is job)
        time.sleep(0.1)
        C.warm_finish()  # what Enter does in state.py
        began = time.monotonic()
        shot, sent, grabs, raw = look()
        took = time.monotonic() - began
        check("2 Enter while the early read runs: one grab, sendable, nothing blacked for lack of time",
              running and grabs == 1 and shot.sendable and same(sent, raw) and no_lack_of_time(),
              (running, grabs, shot.note(), f"look {took:.2f} s", [m for m in lines if "waited" in m], counts()))

        fresh()
        job, done = early_done()
        shot, sent, grabs, raw = look()
        read, reused = counts()
        check("3 unchanged screen: every cell is reused", done and shot.sendable and read == 0 and reused > 0,
              (read, reused))

        fresh()
        job, done = early_done()
        show(text="ORANGE MEADOW NOTES")
        shot, sent, grabs, raw = look()
        read, reused = counts()
        seen = words(sent.crop((0, 0, 720, 520)))
        check("4 text changed after the early read: the sent picture has the new text",
              done and shot.sendable and same(sent, raw) and "MEADOW" in seen and "PURPLE" not in seen
              and read > 0 and reused > 0, (read, reused, "MEADOW" in seen, "PURPLE" in seen))

        fresh()
        job, done = early_done()
        show(secret=True)
        shot, sent, grabs, raw = look()
        check("5 a made-up card number that appears after the early read is blacked",
              done and shot.sendable and not same(sent, raw) and "4111" in words(raw.crop((0, 0, 720, 520)))
              and "4111" not in words(sent.crop((0, 0, 720, 520))), (shot.sendable, shot.note()))

        fresh(secret=True)
        job, done = early_done()
        show(secret=False)
        shot, sent, grabs, raw = look()
        check("6 a secret that disappears after the early read: nothing is blacked for it",
              done and shot.sendable and same(sent, raw), (shot.sendable, shot.note()))

        fresh(private=PRIVATE_A)
        shot, sent, grabs, raw = look(between=lambda: show(private=PRIVATE_B, note=True))
        diff = ImageChops.difference(sent, raw)
        outside = diff.copy()
        for x, y in (PRIVATE_A, PRIVATE_B):  # the frame (title bar and borders) plus the hint's margin
            outside.paste((0, 0, 0), (x - 16, y - 48, x + PRIVATE_SIZE[0] + 16, y + PRIVATE_SIZE[1] + 16))
        x, y = PRIVATE_B
        spot = (x, y, x + PRIVATE_SIZE[0], y + PRIVATE_SIZE[1])
        in_raw, in_sent = words(raw.crop(spot)), words(sent.crop(spot))
        check("7 a private window moves and another opens between the two lists: one grab, boxes only added",
              grabs == 1 and shot.sendable and "4,821" in in_raw and "4,821" not in in_sent
              and "7315" in words(sent.crop((40, 560, 480, 740))) and outside.getbbox() is None,
              (grabs, shot.sendable, "4,821" in in_raw, "4,821" in in_sent, outside.getbbox()))

        fresh()
        O.CHUNK_PX = 100  # several small runs, so some cells are finished when Esc comes
        lines.clear()
        job = C.warm_start()
        mid = until(lambda: len(O._band_store) > 0 and O._running_job is job)
        kept = len(O._band_store)
        C.warm_cancel()
        ended = job.done.wait(5)
        gone = len(O._band_store)
        shot, sent, grabs, raw = look()
        read, reused = counts()
        check("8 Esc in the middle: its cells are gone, the next look reads them itself",
              mid and ended and kept > 0 and gone == 0 and reused == 0 and read > 0 and shot.sendable
              and same(sent, raw), (kept, gone, read, reused))
    finally:
        O.cancel_early()
        stage.terminate()
        stage.wait(5)
    return 0


def main():
    sys.path.insert(0, str(HERE))
    import xephyr_desk as X
    from xephyr_hands import IDLE_NEEDED_S, IDLE_WAIT_MAX_S, idle_s

    repo = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[1]
    why = X.display_in_use(X.DISPLAY_NUM, probe=X._xdpyinfo_answers)
    if why:
        print(f"REFUSED: :{X.DISPLAY_NUM} is in use ({why}); nothing was started.\n0/0 passed")
        return 2
    if X.marked(X.Proc()):
        print("REFUSED: processes from an earlier test world still run (xephyr_desk.py --sweep)\n0/0 passed")
        return 2
    waited = 0
    while idle_s() < IDLE_NEEDED_S:
        if waited >= IDLE_WAIT_MAX_S:
            print("STOPPED: you were not idle long enough; nothing started.")
            return 3
        time.sleep(1)
        waited += 1
    print(f"Starting the test desktop on :{X.DISPLAY_NUM} now (a black window appears; it takes no keys).", flush=True)
    results = []
    desk = X.Desk()
    try:
        desk.start()
        done = desk.run_in_world([str(repo / ".venv/bin/python"), str(Path(__file__).resolve()), "--probe",
                                  str(repo)], timeout=420, CLICKY_TEST_WORLD="1")
        for line in done.stdout.splitlines():
            if line.startswith(("PASS ", "FAIL ")):
                print(line)
                results.append(line.startswith("PASS "))
        if len(results) != 8:
            print("FAIL the probe did not finish all 8 cases")
            print(done.stderr[-2000:])
            results.append(False)
    finally:
        report = desk.stop()
    clean = not report["left"] and report["root_removed"]
    print(("PASS " if clean else "FAIL ") + "clean up: nothing left, test root removed")
    results.append(clean)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    if "--stage" in sys.argv:
        sys.exit(stage_main())
    if len(sys.argv) > 2 and sys.argv[1] == "--probe":
        sys.exit(probe_main(sys.argv[2]))
    sys.exit(main())
