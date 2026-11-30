"""Shared fakes for privacy B3 (plan-privacy): the suites never take a real look at the screen.

`install(st)`: Write's working-window check (privacy.capture.check_target) answers "clear, OCR clean"
without reading X11, accessibility or the screen, so the existing Write checks keep their meaning.
The refusal paths (private, not checked, no screenshot) are tested in offline_privacy_gate."""


def install(st):
    try:
        from clicky.privacy import capture as PC
    except ModuleNotFoundError as e:
        # A branch without the privacy package has no check_target to fake: skip.
        if e.name in ("clicky.privacy", "clicky.privacy.capture"):
            return None
        raise

    async def clear_target(window_id, pid, sources=None):
        return PC.TargetCheck("clear", "", True)

    st.check_target = clear_target
    return clear_target
