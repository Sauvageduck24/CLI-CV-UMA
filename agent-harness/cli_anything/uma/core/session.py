"""Manual browser login and a Windows-protected Moodle cookie vault."""

import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from filelock import FileLock

BASE = "https://informatica.cv.uma.es"


class UmaError(Exception):
    code = "uma_error"


class AuthError(UmaError):
    code = "authentication_required"


class AccessError(UmaError):
    code = "access_denied"


def moodle_config(html):
    match = re.search(r"M\.cfg\s*=\s*(\{[^\r\n]*?\});", html)
    if match:
        try:
            return json.loads(match[1])
        except ValueError:
            pass
    return {}


def origin(url):
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port or 443


def data_dir():
    override = os.environ.get("UMA_DATA_DIR")
    return Path(override) if override else Path(os.environ["LOCALAPPDATA"]) / "UmaMoodle"


class Vault:
    def __init__(self, directory):
        self.directory = directory
        self.path = directory / "session.dpapi"

    def load(self):
        import win32crypt

        try:
            return json.loads(win32crypt.CryptUnprotectData(
                self.path.read_bytes(), None, None, None, 1
            )[1])
        except Exception as exc:
            raise AuthError("Run 'uma login' to start a local Moodle session.") from exc

    def save(self, data):
        import win32crypt

        self.directory.mkdir(parents=True, exist_ok=True)
        encrypted = win32crypt.CryptProtectData(json.dumps(data).encode(), "UMA Moodle", None, None, None, 1)
        with FileLock(str(self.path) + ".lock", timeout=15):
            fd, name = tempfile.mkstemp(dir=self.directory)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(encrypted)
                os.replace(name, self.path)
            finally:
                Path(name).unlink(missing_ok=True)

    def clear(self):
        if self.directory.exists():
            with FileLock(str(self.path) + ".lock", timeout=15):
                self.path.unlink(missing_ok=True)


def login(vault, timeout=600, channel="msedge", dry_run=False):
    from playwright.sync_api import Error, sync_playwright

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(
                channel=None if channel == "chromium" else channel, headless=False,
                args=["--disable-save-password-bubble", "--disable-features=PasswordManagerOnboarding"],
            )
        except Error as exc:
            raise UmaError("Could not launch the browser. Install Edge or run 'python -m playwright install chromium' and use --browser chromium.") from exc
        try:
            context = browser.new_context()
            page = context.new_page()
            try:
                page.goto(BASE + "/login/index.php", wait_until="domcontentloaded", timeout=45000)
            except Error:
                if page.is_closed():
                    raise AuthError("The sign-in window was closed.")
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and not page.is_closed():
                if origin(page.url) == origin(BASE) and not urlsplit(page.url).path.startswith("/login/"):
                    try:
                        config = moodle_config(page.content())
                    except Error:
                        config = {}
                    if int(config.get("userId") or 0) > 0 and config.get("sesskey"):
                        host = urlsplit(BASE).hostname
                        cookies = [c for c in context.cookies(BASE) if c['domain'].lstrip('.') == host]
                        if not cookies:
                            raise AuthError("Moodle did not issue a session cookie.")
                        data = {"user_id": int(config["userId"]), "cookies": cookies}
                        if not dry_run:
                            vault.save(data)
                        return {"authenticated": True, "saved": not dry_run}
                try:
                    page.wait_for_timeout(750)
                except Error:
                    break
        finally:
            browser.close()
    raise AuthError("Sign-in window closed or timed out before Moodle confirmed login.")


if __name__ == "__main__":
    print(login(Vault(data_dir())))
