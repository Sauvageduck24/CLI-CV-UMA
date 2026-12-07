from datetime import datetime
import hashlib

from bs4 import BeautifulSoup
import pytest
import requests

from cli_anything.uma.core import parsing as p
from cli_anything.uma.core.cache import Cache
from cli_anything.uma.core.downloads import DownloadError, consume, safe_name
from cli_anything.uma.core.moodle import item_batch_progress
from cli_anything.uma.core.session import AccessError, BASE, moodle_config, Vault
from cli_anything.uma.utils.uma_backend import MoodleHTTP, ServiceUnavailable, same_file_url


def test_moodle_configuration_and_origin_restriction():
    assert moodle_config('<script>M.cfg = {"userId":13,"sesskey":"abc"};</script>')["userId"] == 13
    assert moodle_config("M.cfg = {invalid};") == {}
    http = MoodleHTTP({"user_id": 13, "cookies": []})
    with pytest.raises(AccessError):
        http.local("https://idp.uma.es/login")
    with pytest.raises(AccessError):
        http.local("https://test@informatica.cv.uma.es/my/")
    with pytest.raises(ValueError):
        http.ajax("core_course_edit_module", {})
    assert same_file_url(BASE + "/pluginfile.php/a?forcedownload=1", BASE + "/pluginfile.php/a")
    assert not same_file_url(BASE + "/pluginfile.php/a", BASE + "/pluginfile.php/b")


def test_persistent_session_is_encrypted_and_clearable(tmp_path):
    vault = Vault(tmp_path)
    state = {"user_id": 86, "cookies": [{"name": "MoodleSession", "value": "test-not-a-real-cookie"}]}
    vault.save(state)
    assert b"test-not-a-real-cookie" not in vault.path.read_bytes()
    assert vault.load() == state
    vault.clear()
    assert not vault.path.exists()


def test_sections_include_nested_sections_and_discard_extraneous_query_fields():
    html = '''<div id="region-main">
      <li data-for="section" data-id="10" data-number="0" data-sectionname="Start">
        <li data-for="cmitem" data-id="100"><span class="activityname">
          <a class="aalink" href="/mod/resource/view.php?id=100&amp;sesskey=private">
            <span class="instancename">Slides <span class="accesshide">File</span></span></a>
        </span></li>
        <li data-for="section" data-id="11" data-number="6" data-sectionname="Nested">
          <li data-for="cmitem" data-id="102" class="modtype_label">
            <div class="activity-description"><a href="/pluginfile.php/7/file.pdf?forcedownload=1">Notes</a></div>
          </li>
        </li>
      </li>
      <a class="nav-link" href="/course/view.php?id=2&amp;section=4">Next section</a>
      <a href="/course/view.php?id=3&amp;section=5">Other course</a>
      <a href="https://elsewhere.test/pluginfile.php/a">Other file</a>
    </div>'''
    page = BeautifulSoup(html, "html.parser")
    result = p.sections(page, BASE, 2)
    assert [len(row["activities"]) for row in result] == [1, 1]
    assert result[0]["activities"][0]["url"] == BASE + "/mod/resource/view.php?id=100"
    assert result[0]["activities"][0]["name"] == "Slides"
    assert result[1]["activities"][0]["attachments"][0]["name"] == "file.pdf"
    assert list(p.section_links(page, BASE, 2, {10: 0, 11: 6})) == [("number", 4)]


def test_dates_status_grades_and_calendar_fields():
    page = BeautifulSoup('''<main id="region-main">
        <div data-region="activity-dates"><div><strong>Cierre:</strong>
        lunes, 7 de diciembre de 2026, 15:30</div></div>
        <div class="submissionstatustable"><table><tr><th>Estado</th><td>Enviada</td></tr></table></div>
        <table class="user-grade"><tbody><tr><th class="itemname">Prueba</th>
        <td class="grade">9</td><td class="feedback">Bien</td></tr></tbody></table>
        </main>''', "html.parser")
    assert p.assignment(page)["status"] == {"Estado": "Enviada"}
    assert p.assignment(page)["due_at"] == "2026-12-07T15:30:00+01:00"
    assert p.grades(page, BASE)[0] == {"itemname": "Prueba", "grade": "9", "feedback": "Bien"}
    record = p.event_record({"id": 8, "name": "<b>Date</b>", "timestart": 1796636400,
                             "course": {"id": 42}, "url": "/my/"}, BASE)
    assert (record["name"], record["course_id"]) == ("Date", 42)
    assert datetime.fromisoformat(record["starts_at"]).utcoffset() is not None


def test_sqlite_search_separates_accounts_and_keeps_indexed_text(tmp_path):
    path = tmp_path / "cache.sqlite3"
    cache = Cache(path, 3)
    record = {"id": "test", "name": "Introducción", "text": "Propagación X", "sha256": "abc"}
    cache.index(1, [record])
    cache.index(1, [{"id": "test", "name": "Fichero"}])
    assert len(cache.search("propagacion fichero")) == 1
    assert "text" not in cache.search("propagacion")[0]
    assert Cache(path, 9).search("fichero") == []
    cache.save_snapshot(1, "monitor", {"test": record})
    assert Cache(path, 3, read_only=True).snapshot(1, "monitor")["test"] == record
    assert Cache(path, 3).snapshot(1, "different") == {}


@pytest.mark.parametrize(("name", "expected"), [("aux.txt", "_aux.txt"), ("..", "file"), ("résumé?.pdf", "résumé_.pdf")])
def test_windows_names(name, expected):
    assert safe_name(name) == expected


def test_pagination_requires_progress():
    assert item_batch_progress([1], 0, 1)
    assert not item_batch_progress([], 8, 8)
    with pytest.raises(ServiceUnavailable):
        item_batch_progress([1], 8, 8)


def test_atomic_file_with_length_mismatch(tmp_path):
    response = requests.Response()
    response.url = BASE + "/pluginfile.php/test.pdf"
    response.status_code = 200
    response._content = b"%PDF-1.7"
    response._content_consumed = True
    response.headers["Content-Length"] = "500"
    item = {"id": "abc", "name": "test.pdf"}
    with pytest.raises(DownloadError):
        consume(response, item, None, tmp_path, False)
    assert list(tmp_path.iterdir()) == []
    response.headers["Content-Length"] = str(len(response.content))
    result = consume(response, item, None, tmp_path, False)
    assert result["sha256"] == hashlib.sha256(response.content).hexdigest()
    assert list(tmp_path.iterdir())[0].read_bytes() == response.content
