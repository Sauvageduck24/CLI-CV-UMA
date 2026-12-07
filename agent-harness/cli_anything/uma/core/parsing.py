"""Parse Moodle pages using structural selectors and stable IDs."""

from datetime import datetime
import hashlib
import re
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from cli_anything.uma.core.session import origin

MODULE = re.compile(r"^/mod/([a-z0-9_]+)/view\.php$")
MADRID = ZoneInfo("Europe/Madrid")
MONTHS = dict(zip(
    "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(), range(1, 13)
))


def txt(node):
    return node.get_text(" ", strip=True) if node else ""


def formatted(value):
    return txt(BeautifulSoup(value or "", "html.parser"))


def numeric(value):
    return int(value) if str(value).isascii() and str(value).isdigit() else None


def query(url, name):
    return parse_qs(urlsplit(url).query).get(name, [""])[0]


def safe_link(base, href, keys=()):
    if not href:
        return None
    try:
        absolute = urljoin(base, href)
        parsed = urlsplit(absolute)
        local = origin(absolute) == origin(base)
    except ValueError:
        return None
    if not local or parsed.scheme not in {"https", "http"} or parsed.username or parsed.password:
        return None
    allowed = [(key, query(absolute, key)) for key in keys if query(absolute, key)]
    return parsed._replace(query=urlencode(allowed), fragment="").geturl()


def main_content(document):
    return document.select_one("#region-main") or document


def sections(document, url, course_id):
    root = main_content(document)
    groups = []
    for node in root.select('[data-for="section"][data-id]'):
        section_id = numeric(node.get("data-id"))
        number = numeric(node.get("data-number"))
        if section_id is None or number is None:
            continue
        heading = node.select_one('.sectionname, [data-for="section_title"], .section-title, h3')
        name = node.get("data-sectionname") or txt(heading) or f"Section {number}"
        activities = []
        for activity in node.select('[data-for="cmitem"][data-id], li.activity[id^="module-"]'):
            if activity.find_parent(attrs={"data-for": "section"}) is not node:
                continue
            activity_id = numeric(activity.get("data-id") or activity.get("id", "").removeprefix("module-"))
            if activity_id is None:
                continue
            link = activity.select_one('.activityname a[href], a.aalink[href]')
            title = activity.select_one('.instancename, .activityname, .activitytitle')
            if title:
                title = BeautifulSoup(str(title), "html.parser")
                for extra in title.select(".accesshide, .sr-only, .visually-hidden"):
                    extra.decompose()
            href = safe_link(url, link.get("href"), ("id",)) if link else None
            match = MODULE.fullmatch(urlsplit(href).path) if href else None
            card = activity.select_one('[data-activityname][data-modname], [data-modname]')
            custom_type = card.get("data-modname") if card else None
            classes = activity.get("class", [])
            kind = match[1] if match else custom_type or next((c[8:] for c in classes if c.startswith("modtype_")), "label")
            body = activity.select_one(".activity-description, .activity-altcontent, .description")
            activities.append({
                "id": activity_id, "course_id": course_id, "section_id": section_id,
                "type": kind, "name": txt(title) or (txt(body)[:150] if kind == "label" else "") or f"Activity {activity_id}",
                "url": href if match else None, "description": txt(body),
                "attachments": attachments(activity, url),
            })
        summary = node.select_one(".section-summary, .summarytext, .summary")
        groups.append({
            "id": section_id, "number": number, "name": name, "description": txt(summary),
            "activities": activities, "attachments": attachments(summary, url),
        })
    return groups


def section_links(document, url, course_id, known):
    root = main_content(document)
    links = {}
    for link in root.select("a[href]"):
        target = safe_link(url, link["href"], ("id", "section"))
        if not target:
            continue
        path = urlsplit(target).path
        section_id = numeric(query(target, "id"))
        section_number = numeric(query(target, "section"))
        if path == "/course/section.php" and section_id is not None and section_id not in known:
            key = "id", section_id
        elif path == "/course/view.php" and section_id == course_id and section_number is not None:
            if section_number in known.values():
                continue
            key = "number", section_number
        else:
            continue
        title = txt(link) if "nav-link" in link.get("class", []) else ""
        if key not in links or title:
            links[key] = (target, title)
    return links


def attachments(node, url):
    if not node:
        return []
    found = {}
    for element in node.select("a[href], img[src], source[src], video[src], audio[src], object[data], iframe[src]"):
        link = safe_link(url, element.get("href") or element.get("src") or element.get("data"), ("file",))
        if not link:
            continue
        path = urlsplit(link).path
        if not (path.startswith("/pluginfile.php/") or path == "/pluginfile.php"):
            continue
        tail = query(link, "file") or path
        name = unquote(tail.rsplit("/", 1)[-1])
        if name:
            found[link] = {"url": link, "name": name}
    return list(found.values())


def file_id(url):
    return hashlib.sha256(url.encode()).hexdigest()[:20]


def moodle_date(value):
    match = re.search(r"(\d{1,2}) de ([a-z]+) de (\d{4}),?\s+(\d{1,2}):(\d{2})", value.lower())
    if match and match[2] in MONTHS:
        return datetime(int(match[3]), MONTHS[match[2]], int(match[1]), int(match[4]), int(match[5]), tzinfo=MADRID).isoformat()
    match = re.search(r"([a-z]+)\s+(\d{1,2}),?\s+(\d{4}),?\s+(\d{1,2}):(\d{2})(?:\s*([ap]m))?", value.lower())
    if match:
        months = "january february march april may june july august september october november december".split()
        if match[1] in months:
            hour = int(match[4])
            if match[6]:
                hour = hour % 12 + (12 if match[6] == "pm" else 0)
            return datetime(int(match[3]), months.index(match[1]) + 1, int(match[2]), hour, int(match[5]), tzinfo=MADRID).isoformat()
    return None


def assignment(document):
    root = main_content(document)
    date_types = {
        "apertura": "opens", "opened": "opens", "opens": "opens",
        "cierre": "due", "fecha de entrega": "due", "due": "due", "closes": "due",
        "fecha límite": "cutoff", "cut-off date": "cutoff",
    }
    dates = []
    for item in root.select('[data-region="activity-dates"] > div, .activity-dates > div'):
        label = txt(item.select_one("strong, b")).rstrip(":")
        value = txt(item).removeprefix(label).lstrip(": ")
        if label and value:
            dates.append({"label": label, "kind": date_types.get(label.casefold()), "display": value, "at": moodle_date(value)})
    statuses = {}
    for row in root.select(".submissionstatustable tr"):
        heading, value = row.select_one("th"), row.select_one("td")
        if heading and value:
            statuses[txt(heading)] = txt(value)
    intro = root.select_one("#intro, .activity-description")
    return {"dates": dates, "due_at": next((d["at"] for d in dates if d["kind"] == "due"), None),
            "status": statuses, "description": txt(intro)}


def grades(document, url):
    root = main_content(document)
    table = root.select_one("table.user-grade, table.user-grade-report")
    if not table:
        return None
    headings = {th.get("id"): txt(th) for th in table.select("thead th[id]")}
    result = []
    for row in table.select("tbody tr"):
        cells = {}
        for cell in row.select(":scope > th, :scope > td"):
            classes = cell.get("class", [])
            if "spacer" in classes:
                continue
            header = next((headings[k] for k in cell.get("headers", []) if k in headings), None)
            key = next((c for c in classes if c in {
                "itemname", "grade", "range", "percentage", "rank", "average", "feedback", "weight", "contribution"
            }), None)
            if key or header:
                cells[key or header] = txt(cell)
        link = row.select_one('a[href*="/mod/"]')
        if cells:
            if link:
                cells["url"] = safe_link(url, link["href"], ("id",))
            result.append(cells)
    return result


def event_record(event, url):
    timestamp = event.get("timestart")
    course = event.get("course") or {}
    return {
        "id": event.get("id"), "name": formatted(event.get("name")), "description": formatted(event.get("description")),
        "starts_at": datetime.fromtimestamp(timestamp, MADRID).isoformat() if timestamp else None,
        "duration_seconds": event.get("timeduration"), "kind": event.get("eventtype"),
        "module": event.get("modulename"), "course_id": course.get("id") if isinstance(course, dict) else None,
        "url": safe_link(url, event.get("url") or event.get("viewurl"), ("id", "view", "course", "time")),
    }
