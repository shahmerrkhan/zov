"""Shared fakes for privacy B3 (plan-privacy): the suites never take a real look at the screen.

`install(st)`: Write's working-window check (privacy.capture.check_target) answers "clear, OCR clean"
without reading X11, accessibility or the screen, so the existing Write checks keep their meaning.
The open-window list (Write's places to open) is empty, so no real window title reaches a fake prompt.
The refusal paths (private, not checked, no screenshot) are tested in offline_privacy_gate."""


def install(st):
    from clicky.privacy import capture as PC

    async def clear_target(window_id, pid, sources=None):
        return PC.TargetCheck("clear", "", True)

    st.check_target = clear_target
    # no real window titles in the fake prompts; a suite's own fake list (set before or after) is kept
    if getattr(st.windows.list_windows, "__module__", "") == "clicky.acting.windows":
        st.windows.list_windows = lambda limit=20: []
    return clear_target


def jpeg(seed: int = 0, w: int = 32, h: int = 18):
    """A tiny screenshot as the gate makes it (masked, OCR passed, encoded): the only image the door
    lets out. `seed` gives a different picture (and bytes) per fake screen."""
    from PIL import Image

    from clicky.privacy import gate as G

    colour = ((seed * 67) % 256, (seed * 131 + 40) % 256, (seed * 29 + 90) % 256)
    return G.encode(G.from_mask(Image.new("RGB", (w, h), colour), (0, 0), True), 75)


def model(text: str):
    """Text as Gemini's own reply to a gated request (what a plan's pieces always are in Clicky):
    for fakes that stand in for the whole where-to-type check."""
    from clicky.privacy import gate as G

    return G.model_reply(text, G._new_serial())


def words(text: str):
    """Text marked as the user's own words, as Clicky's entry points mark it (the typed prompt, the
    voice transcript, the name reply): for suites that call a function directly with a request."""
    from clicky.privacy import gate as G

    return G.user_words(text)


def searched(text: str):
    """Text as a search result the door made (SearchText): for suites that frame results directly."""
    from clicky.privacy import gate as G

    return G.search_text(text)
