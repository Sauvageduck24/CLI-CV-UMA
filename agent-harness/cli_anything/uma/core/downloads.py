"""Verified local downloads, conditional revalidation, and course snapshots."""

from contextlib import nullcontext
from email.message import Message
import hashlib
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from filelock import FileLock
from requests import RequestException
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from cli_anything.uma.core import parsing as p
from cli_anything.uma.core.session import AccessError, UmaError, moodle_config
from cli_anything.uma.utils.uma_backend import NetworkError


class DownloadError(UmaError):
    code = "download_error"


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    stem, suffix = os.path.splitext(name)
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)", stem.split(".")[0]):
        name = "_" + name
        stem = "_" + stem
    return (stem[:96].rstrip(" .") + suffix[:20].rstrip(" .")) or "file"


def filename(response, fallback):
    message = Message()
    if response.headers.get("Content-Disposition"):
        message["Content-Disposition"] = response.headers["Content-Disposition"]
    name = message.get_filename()
    if not name and "/pluginfile.php/" in urlsplit(response.url).path:
        name = unquote(urlsplit(response.url).path.rsplit("/", 1)[-1])
    return safe_name((name or fallback).replace("\\", "/").rsplit("/", 1)[-1])


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def transfer(http, item, previous=None, output=None, *, overwrite=False):
    """Fetch or revalidate, then publish the verified file atomically."""
    target = item["url"]
    validators = None
    if previous:
        available = True
        if output is not None:
            existing = Path(previous.get("path") or output / "missing")
            available = (existing.is_file() and existing.stat().st_size == previous["bytes"]
                         and checksum(existing) == previous["sha256"])
        headers = {}
        if available and previous.get("etag"):
            headers["If-None-Match"] = previous["etag"]
        if available and previous.get("last_modified"):
            headers["If-Modified-Since"] = previous["last_modified"]
        if headers and previous.get("resolved_url"):
            validators = (previous["resolved_url"], headers)

    with http.request(target, validators=validators) as first:
        mime = first.headers.get("Content-Type", "").split(";")[0].lower()
        wrapped = mime == "text/html" and item.get("resource") and "/mod/resource/" in urlsplit(first.url).path
        if not wrapped:
            return consume(first, item, previous, output, overwrite)
        html = first.text
        document = BeautifulSoup(html, "html.parser")
        config = moodle_config(html)
        if config.get("userId") != http.user_id:
            raise AccessError("Moodle did not show an authenticated file link on this resource page.")
        attachments = p.attachments(p.main_content(document), first.url)
        resource = [entry for entry in attachments if "/mod_resource/content/" in entry["url"]]
        if len(resource) != 1:
            raise DownloadError("Moodle did not provide one identifiable file for this resource.")
    with http.request(resource[0]["url"], validators=validators) as response:
        return consume(response, item, previous, output, overwrite)


def consume(response, item, previous, output, overwrite):
    if response.status_code == 304:
        if previous is None:
            raise DownloadError("Moodle returned a cache response without local metadata.")
        return {**previous, **item, "name": previous["name"]}

    mime = response.headers.get("Content-Type", "").split(";")[0].lower()
    if mime == "text/html" and "attachment" not in response.headers.get("Content-Disposition", "").lower():
        name = filename(response, item["name"])
        if Path(name).suffix.lower() not in {".htm", ".html"} or "/pluginfile.php" not in urlsplit(response.url).path:
            raise DownloadError("Moodle rendered a page where a document was expected.")
    if response.status_code != 200:
        raise DownloadError(f"Unexpected document response HTTP {response.status_code}.")
    name = filename(response, item["name"])
    destination = None
    if output is not None:
        destination = output / f"{item['id']}-{name}"
        output.mkdir(parents=True, exist_ok=True)
    state = hashlib.sha256()
    size = 0
    temp = None
    try:
        if destination:
            fd, temp = tempfile.mkstemp(dir=output, suffix=".part")
            stream = os.fdopen(fd, "wb")
        else:
            stream = nullcontext()
        with stream as writer:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                size += len(chunk)
                state.update(chunk)
                if writer:
                    writer.write(chunk)
        expected = response.headers.get("Content-Length")
        if expected and expected.isdigit() and not response.headers.get("Content-Encoding") and size != int(expected):
            raise DownloadError("Document transfer ended before the expected byte count.")
        digest = state.hexdigest()
        if destination:
            if destination.exists() and checksum(destination) == digest:
                pass
            elif overwrite:
                os.replace(temp, destination)
            else:
                try:
                    if os.name == 'nt':
                        os.rename(temp, destination)
                    else:
                        os.link(temp, destination)
                except FileExistsError as exc:
                    raise DownloadError(f"A different file already exists at {destination.name}. Use --overwrite to replace it.") from exc
    except RequestException as exc:
        raise NetworkError("The document transfer was interrupted.") from exc
    finally:
        if temp:
            Path(temp).unlink(missing_ok=True)
    resolved_url = p.safe_link(response.url, response.url, ("file",))
    return {**item, "name": name, "bytes": size, "sha256": digest, "mime_type": mime,
            "etag": response.headers.get("ETag"), "last_modified": response.headers.get("Last-Modified"),
            "path": str(destination.resolve()) if destination else None, "resolved_url": resolved_url}


def synchronize(client, cache, course_id, *, destination=None, dry_run=False):
    if destination:
        destination = destination.resolve() / f"course-{course_id}"
    scope = "monitor" if destination is None else "sync:" + os.path.normcase(str(destination))
    lock_name = p.file_id(str(client.http.user_id) + ":" + str(course_id) + ":" + scope)
    lock = nullcontext() if dry_run else FileLock(str(cache.path.parent / f"sync-{lock_name}.lock"), timeout=15)
    with lock:
        previous = cache.snapshot(course_id, scope)
        output = None if dry_run else destination
        current = {}
        counts = {"new": 0, "modified": 0, "removed": 0, "unchanged": 0}
        changes = []
        for item in client.materials(course_id):
            old = previous.get(item["id"])
            result = transfer(client.http, item, old, output, overwrite=True)
            if output and result.get("path"):
                if old and old["sha256"] == result["sha256"] and "text" in old:
                    result["text"] = old["text"]
                else:
                    result["text"] = extract_text(Path(result["path"]), result["mime_type"])
            current[item["id"]] = result
            if not old:
                change = "new"
            elif result["sha256"] != old["sha256"] or any(result[k] != old.get(k) for k in ("name", "section_id", "activity")):
                change = "modified"
            else:
                change = "unchanged"
            counts[change] += 1
            if change != "unchanged":
                changes.append({"change": change, **public_file(result)})
        for key in previous.keys() - current.keys():
            counts["removed"] += 1
            changes.append({"change": "removed", **public_file(previous[key])})
        activity_entries = [
            {**row, "id": f"activity-{row['id']}", "module_id": row["id"], "record_kind": "activity"}
            for row in client.resources(course_id)
        ]
        cache.index(course_id, activity_entries + [{**row, "record_kind": "document"} for row in current.values()])
        cache.save_snapshot(course_id, scope, current)
        return {"course_id": course_id, "directory": str(destination) if destination else None,
                "dry_run": dry_run, "counts": counts, "changes": changes,
                "files": [public_file(record) for record in current.values()] if destination else None}


def public_file(item):
    return {k: v for k, v in item.items() if k not in {"etag", "last_modified", "resolved_url", "text"}}

def extract_text(path, mime):
    """Index a bounded amount of text from supported, downloaded documents."""
    max_chars = 150_000
    if path.stat().st_size > 25 * 1024 * 1024:
        return ""
    try:
        if mime == "application/pdf":
            with path.open("rb") as stream:
                reader = PdfReader(stream, strict=False)
                if reader.is_encrypted:
                    return ""
                parts, length = [], 0
                for page in reader.pages[:100]:
                    part = (page.extract_text() or "")[:max_chars - length]
                    parts.append(part)
                    length += len(part)
                    if length >= max_chars:
                        break
                return " ".join(parts)[:max_chars]
        if mime in {"text/plain", "text/html"}:
            with path.open(encoding="utf-8-sig", errors="replace") as stream:
                value = stream.read(max_chars)
            return p.formatted(value) if mime == "text/html" else value
    except (OSError, PyPdfError, ValueError, RecursionError):
        return ""
    return ""
