from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from urllib.parse import parse_qs, urlsplit

from click.testing import CliRunner
from pypdf import PdfReader, PdfWriter
import pytest

from cli_anything.uma.core.session import data_dir, Vault
from cli_anything.uma.uma_cli import cli
from cli_anything.uma.utils import uma_backend
import cli_anything.uma.uma_cli as entry

CONFIG = '<script>M.cfg = {"userId": 15, "sesskey": "fixture"};</script>'
COURSE_HTML = CONFIG + '''<body id="page-course-view"><main id="region-main">
    <ul><li data-for="section" data-id="10" data-number="0" data-sectionname="Tema uno">
    <ul><li data-for="cmitem" data-id="101"><div class="activityname"><a href="/mod/resource/view.php?id=101">
    <span class="instancename">Documento de prueba</span></a></div></li></ul></li></ul></main></body>'''


def _resolve_cli(name):
    command = shutil.which(name)
    if command:
        return [command]
    if os.environ.get("CLI_ANYTHING_FORCE_INSTALLED") == "1":
        raise RuntimeError(f"Install the console script {name} before testing.")
    return [sys.executable, "-m", "cli_anything.uma"]


def run_cli(name, *args, env=None):
    return subprocess.run(_resolve_cli(name) + list(args), capture_output=True, encoding="utf-8",
                          env={**os.environ, "PYTHONUTF8": "1", **(env or {})}, timeout=180)


def test_installed_entrypoints_json_and_help(tmp_path):
    for name in ("uma", "cli-anything-uma"):
        assert run_cli(name, "--help").returncode == 0
        version = run_cli(name, "--version")
        assert version.returncode == 0 and "0.1.0" in version.stdout
        env = {"UMA_DATA_DIR": str(tmp_path)}
        status = run_cli(name, "status", "--json", env=env)
        assert not json.loads(status.stdout)["authenticated"]
        result = run_cli(name, "--json", "courses", env=env)
        assert result.returncode == 3
        assert json.loads(result.stdout)["error"]["code"] == "authentication_required"
        wrong = run_cli(name, "--json", "sections", "abc", env=env)
        assert wrong.returncode == 2 and json.loads(wrong.stdout)["error"]["code"] == "usage_error"


def pdf_bytes(width=72):
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=72)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@contextmanager
def fixture_site():
    state = {"file": pdf_bytes(), "etag": '"version-1"', "downloaded": 0, "revalidated": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, body, content_type="text/html; charset=utf-8"):
            if isinstance(body, str):
                body = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert payload[0]["methodname"] == uma_backend.COURSE_LIST
            args = payload[0]["args"]
            courses = []
            if not args["offset"] and args["classification"] == "all":
                courses = [{"id": 2, "fullname": "Curso", "viewurl": "/course/view.php?id=2"}]
            data = {"courses": courses, "nextoffset": args["offset"] + len(courses)}
            self.send(json.dumps([{"error": False, "data": data}]), "application/json")

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/my/":
                self.send(CONFIG)
            elif path == "/course/view.php":
                assert parse_qs(urlsplit(self.path).query)["id"] == ["2"]
                self.send(COURSE_HTML)
            elif path == "/mod/resource/view.php":
                self.send_response(303)
                self.send_header("Location", "/pluginfile.php/10/mod_resource/content/0/sample.pdf")
                self.end_headers()
            elif path.startswith("/pluginfile.php/"):
                if self.headers.get("If-None-Match") == state["etag"]:
                    state["revalidated"] += 1
                    self.send_response(304)
                    self.end_headers()
                    return
                state["downloaded"] += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("ETag", state["etag"])
                self.send_header("Content-Length", str(len(state["file"])))
                self.end_headers()
                self.wfile.write(state["file"])
            else:
                self.send_error(404)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", state
        finally:
            server.shutdown()
            thread.join()


def test_http_download_sync_changes_search_and_dry_run(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    monkeypatch.setenv("UMA_DATA_DIR", str(state_dir))
    Vault(state_dir).save({"user_id": 15, "cookies": []})

    def call(*args, flags=()):
        result = CliRunner().invoke(cli, ["--json", *flags, *map(str, args)])
        assert result.exit_code == 0, (result.output, result.exception)
        return json.loads(result.stdout)

    with fixture_site() as (base, backend):
        monkeypatch.setattr(entry, "MoodleHTTP", lambda state: uma_backend.MoodleHTTP(state, base, 0))
        assert call("courses")[0]["id"] == 2
        path = tmp_path / "direct"
        item = call("download", 2, 101, "-o", path)
        assert Path(item["path"]).read_bytes() == backend["file"]
        assert PdfReader(item["path"]).pages[0].mediabox.width == 72
        print("PDF:", item["path"])
        material = call("materials", 2)[0]
        assert call("search", "DOCUMENTO prueba", "--course", 2)
        assert not (tmp_path / "dry").exists()
        assert call("sync", 2, "-o", tmp_path / "dry", flags=("--dry-run",))["counts"]["new"] == 1
        assert not (tmp_path / "dry").exists()
        destination = tmp_path / "sync"
        first = call("sync", 2, "-o", destination)
        assert first["counts"]["new"] == 1
        assert call("sync", 2, "-o", destination)["counts"]["unchanged"] == 1
        assert backend["revalidated"] == 1
        assert call("changes", 2)["counts"]["new"] == 1
        backend["etag"] = '"version-2"'
        backend["file"] = pdf_bytes(width=100)
        changed = call("changes", 2)
        assert changed["counts"]["modified"] == 1
        second = call("sync", 2, "-o", destination)
        assert second["counts"]["modified"] == 1
        archived = Path(second["files"][0]["path"])
        assert archived.read_bytes() == backend["file"]
        with archived.open("rb") as stream:
            assert second["files"][0]["sha256"] == hashlib.file_digest(stream, "sha256").hexdigest()
        assert second["files"][0]["id"] == material["id"]


@pytest.mark.skipif(os.environ.get("UMA_LIVE_TEST") != "1", reason="Run with UMA_LIVE_TEST=1 and an active iDUMA session")
def test_live_moodle_enrollment_and_genuine_download(tmp_path):
    source = data_dir() / "session.dpapi"
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    shutil.copyfile(source, state_dir / source.name)

    def call(*args):
        process = run_cli("uma", "--json", *args, env={"UMA_DATA_DIR": str(state_dir)})
        assert process.returncode == 0, process.stdout
        return json.loads(process.stdout)

    assert call("status")["authenticated"]
    courses = call("courses")
    assert courses and all(course["id"] > 1 for course in courses)
    requested = os.environ.get("UMA_LIVE_COURSE")
    ordered = [int(requested)] if requested else [course["id"] for course in courses]
    for course_id in ordered:
        resources = call("resources", str(course_id), "--type", "resource")
        if resources:
            item = call("download", str(course_id), str(resources[0]["id"]), "-o", str(tmp_path))
            path = Path(item["path"])
            assert path.stat().st_size == item["bytes"] > 0
            with path.open("rb") as stream:
                assert hashlib.file_digest(stream, "sha256").hexdigest() == item["sha256"]
            if item["mime_type"] == "application/pdf":
                with path.open("rb") as stream:
                    assert stream.read(5) == b"%PDF-"
                assert len(PdfReader(path).pages) > 0
            print(f"Verified Moodle document: {path} ({item['bytes']} bytes)")
            return
    pytest.fail("The account exposed no downloadable Moodle File activity.")
