"""The authenticated HTTP transport for the UMA Moodle origin."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re
import time
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup
import requests

from cli_anything.uma.core.session import AccessError, AuthError, BASE, UmaError, moodle_config, origin

COURSE_LIST = "core_course_get_enrolled_courses_by_timeline_classification"
MONTH = "core_calendar_get_calendar_monthly_view"
UPCOMING = "core_calendar_get_calendar_upcoming_view"
READ_METHODS = frozenset({COURSE_LIST, MONTH, UPCOMING})


class ServiceUnavailable(UmaError):
    code = "service_unavailable"


class NetworkError(UmaError):
    code = "network_error"


class RateLimitError(NetworkError):
    code = "rate_limited"


def retry_delay(value):
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 2


class MoodleHTTP:
    def __init__(self, state, base=BASE, interval=0.4):
        self.base = base
        self.user_id = state["user_id"]
        self.session = requests.Session()
        self.session.trust_env = False
        for cookie in state["cookies"]:
            expiry = cookie.get("expires", -1)
            self.session.cookies.set(
                cookie["name"], cookie["value"], domain=cookie["domain"], path=cookie["path"],
                secure=cookie.get("secure", True), expires=int(expiry) if expiry and expiry > 0 else None,
            )
        self.interval = interval
        self.next_request = 0.0
        self.config = {}

    def close(self):
        self.session.close()

    def local(self, url):
        absolute = urljoin(self.base + "/", url)
        parsed = urlsplit(absolute)
        if parsed.username is not None or parsed.password is not None or origin(absolute) != origin(self.base):
            raise AccessError("The operation points outside the Informatics Moodle site.")
        return absolute

    def request(self, url, *, params=None, headers=None, payload=None, validators=None):
        target = self.local(url)
        retries = 0
        for _ in range(10):
            time.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + self.interval
            request_headers = headers
            if validators and same_file_url(target, validators[0]):
                request_headers = {**(headers or {}), **validators[1]}
            try:
                response = self.session.request(
                    "POST" if payload is not None else "GET", target, params=params,
                    headers=request_headers, json=payload, stream=True, allow_redirects=False, timeout=(10, 40),
                )
            except requests.RequestException as exc:
                if retries == 0:
                    retries += 1
                    self.next_request = max(self.next_request, time.monotonic() + 1)
                    continue
                raise NetworkError("Connection to Moodle failed.") from exc
            status = response.status_code
            if status in {301, 302, 303, 307, 308} and response.headers.get("Location"):
                destination = urljoin(response.url, response.headers["Location"])
                response.close()
                if urlsplit(destination).path.startswith("/login/") or urlsplit(destination).hostname == "idp.uma.es":
                    raise AuthError("Moodle session expired. Run 'uma login'.")
                target = self.local(destination)
                if payload is not None:
                    raise ServiceUnavailable("Moodle redirected the AJAX service.")
                params = None
                continue
            if status == 401:
                response.close()
                raise AuthError("Moodle session expired. Run 'uma login'.")
            if status == 403:
                response.close()
                raise AccessError("Moodle denied access to this item.")
            if status in {429, 502, 503, 504} and retries == 0:
                delay = retry_delay(response.headers.get("Retry-After"))
                response.close()
                if delay <= 15:
                    retries += 1
                    self.next_request = max(self.next_request, time.monotonic() + delay)
                    continue
                raise RateLimitError("Moodle asked the client to retry later.")
            if status == 429:
                response.close()
                raise RateLimitError("Moodle is rate-limiting requests. Try again later.")
            if status >= 400:
                response.close()
                raise NetworkError(f"Moodle returned HTTP {status}.")
            return response
        raise NetworkError("Moodle returned too many redirects.")

    def html(self, url, params=None):
        with self.request(url, params=params) as response:
            if "html" not in response.headers.get("Content-Type", "").lower():
                raise NetworkError("Moodle returned an unexpected page format.")
            html = response.text
            document = BeautifulSoup(html, "html.parser")
            config = moodle_config(html)
            if not config or config.get("userId") != self.user_id:
                raise AuthError("The saved Moodle session expired or could not be verified. Run 'uma login'.")
            if document.select_one("body#page-login-index"):
                raise AuthError("Moodle session expired. Run 'uma login'.")
            if document.select_one("#region-main .alert-danger, #region-main .errormessage, body#page-error"):
                raise AccessError("Moodle reported an error opening this page.")
            self.config = config
            return response.url, document

    def ajax(self, method, args):
        if method not in READ_METHODS:
            raise ValueError("Method is outside the read-only AJAX allowlist.")
        if not self.config:
            self.html("/my/")
        sesskey = self.config.get("sesskey")
        if not sesskey:
            raise ServiceUnavailable("The Moodle page supplied no AJAX session key.")
        payload = [{"index": 0, "methodname": method, "args": args}]
        with self.request("/lib/ajax/service.php", params={"info": method, "sesskey": sesskey}, payload=payload) as response:
            try:
                packet = response.json()
            except ValueError as exc:
                raise ServiceUnavailable("Moodle AJAX did not return JSON.") from exc
        record = packet[0] if isinstance(packet, list) and packet else packet
        if not isinstance(record, dict):
            raise ServiceUnavailable("Moodle AJAX returned an unexpected result.")
        if record.get("error") or "data" not in record:
            error = record.get("exception") or record
            code = error.get("errorcode", "") if isinstance(error, dict) else ""
            if code in {"invalidsesskey", "requireloginerror", "notloggedin"}:
                raise AuthError("Moodle session expired. Run 'uma login'.")
            if code in {"nopermissions", "requirecapability"}:
                raise AccessError("Moodle denied access to this feature.")
            code = code if re.fullmatch(r"[a-z0-9_]+", code or "") else "unavailable"
            raise ServiceUnavailable(f"Moodle AJAX did not provide {method} ({code}).")
        return record["data"]

def same_file_url(first, second):
    a, b = urlsplit(first), urlsplit(second)
    if origin(first) != origin(second) or a.path != b.path:
        return False
    return parse_qs(a.query).get("file") == parse_qs(b.query).get("file")
