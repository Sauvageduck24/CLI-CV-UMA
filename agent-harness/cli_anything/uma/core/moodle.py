"""Read-only workflows over the Moodle API and student-facing pages."""

from collections import Counter, deque
from datetime import datetime
import re
from urllib.parse import urlsplit

from cli_anything.uma.core import parsing as p
from cli_anything.uma.core.session import AccessError, UmaError
from cli_anything.uma.utils.uma_backend import COURSE_LIST, MONTH, UPCOMING, ServiceUnavailable

DOCUMENT_PAGES = {"assign", "book", "folder", "imscp", "lesson", "page", "resource", "url"}


class Moodle:
    def __init__(self, http):
        self.http = http
        self._catalog = None
        self._sections = {}

    def courses(self):
        if self._catalog is not None:
            return self._catalog
        found = {}
        try:
            for classification in ("all", "hidden"):
                offset = 0
                while True:
                    data = self.http.ajax(COURSE_LIST, {"classification": classification, "limit": 50, "offset": offset})
                    for item in data["courses"]:
                        known = p.numeric(item.get("id"))
                        if known:
                            found[known] = {
                                "id": known, "name": p.formatted(item.get("fullname")),
                                "shortname": p.formatted(item.get("shortname")), "category": p.formatted(item.get("coursecategory")),
                                "url": p.safe_link(self.http.base, item.get("viewurl") or f"/course/view.php?id={known}", ("id",)),
                                "hidden_from_overview": bool(item.get("hidden")), "progress": item.get("progress"),
                            }
                    next_offset = data.get("nextoffset")
                    if not item_batch_progress(data["courses"], offset, next_offset):
                        break
                    offset = next_offset
        except ServiceUnavailable:
            if found:
                raise
            url, page = self.http.html("/my/courses.php")
            root = p.main_content(page)
            for link in root.select('.coursebox a[href], [data-region="course-content"] a[href], .course-list a[href]'):
                target = p.safe_link(url, link["href"], ("id",))
                if target and urlsplit(target).path == "/course/view.php":
                    course_id = p.numeric(p.query(target, "id"))
                    if course_id and course_id > 1:
                        found[course_id] = {"id": course_id, "name": p.txt(link), "url": target}
            if not found:
                raise
        self._catalog = sorted(found.values(), key=lambda c: (c["name"].casefold(), c["id"]))
        return self._catalog

    def course(self, course_id):
        for record in self.courses():
            if record["id"] == course_id:
                return record
        raise AccessError(f"Course {course_id} is absent from the enrollment list.")

    def sections(self, course_id):
        if course_id in self._sections:
            return self._sections[course_id]
        course = self.course(course_id)
        sections = {}
        names = {}
        seen = set()
        queue = deque([course["url"]])
        while queue:
            link = queue.popleft()
            if link in seen:
                continue
            seen.add(link)
            url, document = self.http.html(link)
            shown_course = self.http.config.get("courseId")
            if shown_course is not None and shown_course != course_id:
                if link == course["url"]:
                    raise AccessError("Moodle opened a different course.")
                continue
            parsed_sections = p.sections(document, url, course_id)
            body = document.body
            if not parsed_sections and (body is None or (
                body.get("id") not in {"page-course-view", "page-course-section"}
                and "path-course-view" not in body.get("class", [])
            )):
                raise AccessError("Moodle did not show the requested course sections.")
            for section in parsed_sections:
                prior = sections.get(section["id"])
                if prior:
                    activities = {item["id"]: item for item in prior["activities"] + section["activities"]}
                    section["activities"] = list(activities.values())
                    section["attachments"] = list({f["url"]: f for f in prior["attachments"] + section["attachments"]}.values())
                sections[section["id"]] = section
            links = p.section_links(document, url, course_id, {s["id"]: s["number"] for s in sections.values()})
            for (_, number), (target, name) in links.items():
                if p.query(target, "section") and name:
                    names[number] = name
                if target not in seen:
                    queue.append(target)
        for section in sections.values():
            if section["name"] == f"Section {section['number']}":
                section["name"] = names.get(section["number"], section["name"])
        self._sections[course_id] = list(sections.values())
        return self._sections[course_id]

    def resources(self, course_id):
        return [item for section in self.sections(course_id) for item in section["activities"]]

    def materials(self, course_id, *, module_id=None):
        found = {}
        for section in self.sections(course_id):
            def register(file, module=None, description=""):
                record = {
                    **file, "id": p.file_id(file["url"]), "course_id": course_id,
                    "section_id": section["id"], "section": section["name"],
                    "module_id": module["id"] if module else None, "activity": module["name"] if module else None,
                    "description": description,
                }
                found.setdefault(record["id"], record)

            if module_id is None:
                for file in section["attachments"]:
                    register(file, description=section["description"])
            for module in section["activities"]:
                if module_id is not None and module["id"] != module_id:
                    continue
                for file in module["attachments"]:
                    register(file, module, module["description"])
                if module["type"] not in DOCUMENT_PAGES or not module["url"] or module["type"] == "url":
                    continue
                if module["type"] == "resource":
                    register({"url": module["url"], "name": module["name"], "resource": True}, module, module["description"])
                    continue
                for url, root in self.document_pages(module):
                    for file in p.attachments(root, url):
                        register(file, module, module["description"] or p.txt(root)[:500])
        return list(found.values())

    def document_pages(self, module):
        url, document = self.http.html(module["url"])
        root = p.main_content(document)
        if module["type"] == "assign":
            for node in root.select(".submissionstatustable, .feedback, .assignfeedback, .submissionaction, .submissionstatus"):
                node.decompose()
        yield url, root
        if module["type"] == "book":
            chapters = {}
            for link in document.select('.book_toc a[href], [data-region="book-toc"] a[href], .block_booktoc a[href]'):
                chapter = p.safe_link(url, link["href"], ("id", "chapterid"))
                if chapter and urlsplit(chapter).path == "/mod/book/view.php" and p.numeric(p.query(chapter, "id")) == module["id"] and chapter != url:
                    chapters[chapter] = None
            for chapter in chapters:
                target, view = self.http.html(chapter)
                yield target, p.main_content(view)

    def assignments(self, course_id):
        return [self.submission(course_id, item["id"], item) for item in self.resources(course_id)
                if item["type"] == "assign" and item["url"]]

    def submission(self, course_id, module_id, module=None):
        item = module or self.module(course_id, module_id, "assign")
        if not item["url"]:
            raise AccessError("Moodle displays this assignment with access restrictions.")
        _, page = self.http.html(item["url"])
        record = p.assignment(page)
        return {**item, **record}

    def module(self, course_id, module_id, kind=None):
        item = next((row for row in self.resources(course_id) if row["id"] == module_id and (kind is None or row["type"] == kind)), None)
        if item is None:
            raise AccessError(f"Activity {module_id} is absent from the visible course inventory.")
        return item

    def grades(self, course_id):
        self.course(course_id)
        url, document = self.http.html("/grade/report/user/index.php", {"id": course_id})
        result = p.grades(document, url)
        if result is None:
            raise AccessError("Moodle did not display a personal grades table for this course.")
        return result

    def forums(self, course_id):
        forums = []
        for item in self.resources(course_id):
            if item["type"] != "forum":
                continue
            title = item["name"].casefold().strip()
            news = bool(re.search(r"\b(avisos|anuncios|announcements|novedades|news)\b", title))
            if item["url"] and not news:
                _, document = self.http.html(item["url"])
                news = document.select_one('[data-forumtype="news"], .forumtype-news') is not None
            forums.append({**item, "announcements": news})
        return forums

    def topics(self, course_id, forum_id):
        forum = self.module(course_id, forum_id, "forum")
        if not forum["url"]:
            raise AccessError("Moodle displays this forum with access restrictions.")
        url = forum["url"]
        seen = set()
        topics = {}
        forum_queries = {"id": str(forum_id)}
        while url and url not in seen:
            seen.add(url)
            url, document = self.http.html(url)
            root = p.main_content(document)
            for link in root.select('.discussion-list a[href*="discuss.php"], .discussionname a[href*="discuss.php"]') or root.select('a[href*="discuss.php"]'):
                target = p.safe_link(url, link["href"], ("d",))
                if not target or urlsplit(target).path != "/mod/forum/discuss.php":
                    continue
                topic_id = p.numeric(p.query(target, "d"))
                title = p.txt(link)
                if "parent" in p.parse_qs(urlsplit(link["href"]).query) or urlsplit(link["href"]).fragment.startswith("p"):
                    continue
                row = link.find_parent("tr")
                if topic_id and title and topic_id not in topics:
                    topics[topic_id] = {"id": topic_id, "forum_id": forum_id, "title": title, "url": target,
                                       "summary": p.txt(row) if row else ""}
            instance_ids = {
                p.query(link["href"], "f") for link in root.select('a[href*="view.php?f="]')
                if p.query(link["href"], "f")
            }
            url = None
            for link in root.select('a[rel="next"][href], .pagination .page-item a[href]'):
                target = p.safe_link(forum["url"], link["href"], ("id", "f", "page"))
                if target and urlsplit(target).path == "/mod/forum/view.php" and target not in seen and p.numeric(p.query(target, "page")) is not None:
                    if p.query(target, "id") == forum_queries["id"] or p.query(target, "f") in instance_ids:
                        url = target
                        break
        return list(topics.values())

    def discussion(self, course_id, forum_id, topic_id, item=None):
        item = item or next((t for t in self.topics(course_id, forum_id) if t["id"] == topic_id), None)
        if item is None:
            raise AccessError("The discussion is absent from the visible forum.")
        url, document = self.http.html(item["url"])
        posts = []
        for node in p.main_content(document).select(".forumpost"):
            content = node.select_one('[data-region="post-content"], .post-content-container, .posting')
            if not content:
                continue
            posts.append({
                "id": p.numeric(node.get("data-post-id") or node.get("id", "").removeprefix("p")),
                "subject": p.txt(node.select_one('[data-region="post-subject"], .subject, h3')),
                "author": p.txt(node.select_one(".author-info, .author, header a[href*='/user/']")),
                "content": p.txt(content), "posted_at": (node.select_one("time") or {}).get("datetime"),
                "attachments": p.attachments(node, url),
            })
        return {**item, "posts": posts}

    def calendar(self, month=None, course_id=None):
        if course_id:
            self.course(course_id)
        params = {"courseid": course_id} if course_id else {}
        try:
            if month:
                data = self.http.ajax(MONTH, {**params, "year": month.year, "month": month.month})
                values = [event for week in data["weeks"] for day in week["days"] for event in day["events"]]
            else:
                values = self.http.ajax(UPCOMING, params)["events"]
            records = {e["id"]: p.event_record(e, self.http.base) for e in values}
            return sorted(records.values(), key=lambda event: event["starts_at"] or "")
        except ServiceUnavailable:
            query = {"view": "month" if month else "upcoming"}
            if course_id:
                query["course"] = course_id
            if month:
                query["time"] = int(datetime(month.year, month.month, 1, 12, tzinfo=p.MADRID).timestamp())
            url, document = self.http.html("/calendar/view.php", query)
            result = []
            for node in p.main_content(document).select('[data-event-id], .event'):
                heading = node.select_one("h3, h4, .eventname, a")
                if heading:
                    result.append({"id": p.numeric(node.get("data-event-id")), "name": p.txt(heading),
                                   "display": p.txt(node), "url": p.safe_link(url, heading.get("href"), ("id", "view", "course", "time"))})
            return result

    def discover(self, course_id):
        course = self.course(course_id)
        items = self.resources(course_id)
        _, document = self.http.html(course["url"])
        links = {}
        for link in document.select("nav a[href], #page-header a[href], #region-main a[href]"):
            url = p.safe_link(course["url"], link["href"], ("id", "course", "view"))
            if not url:
                continue
            path = urlsplit(url).path
            if path in {"/user/index.php", "/grade/report/index.php", "/grade/report/user/index.php", "/calendar/view.php",
                        "/completion/progress.php", "/course/index.php", "/report/outline/user.php",
                        "/badges/view.php", "/group/index.php", "/search/index.php"}:
                links[url] = {"name": p.txt(link), "url": url}
        return {
            "course": course, "sections": len(self.sections(course_id)),
            "activity_types": dict(Counter(item["type"] for item in items)),
            "activity_access": {"linked": sum(bool(item["url"]) for item in items),
                                "without_link": sum(not item["url"] for item in items)},
            "navigation": list(links.values()),
        }


def item_batch_progress(batch, offset, next_offset):
    if not batch:
        return False
    if next_offset is None:
        return False
    if not isinstance(next_offset, int) or next_offset <= offset:
        raise ServiceUnavailable("Moodle course pagination did not advance.")
    return True
