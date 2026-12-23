"""Poll a browser property through Playwright without the page calling eval()."""
import time


def wait_until(page, expression: str, timeout: float = 12):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if page.evaluate("() => (" + expression + ")"):
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"Timed out waiting for {expression}")
