"""Account-scoped student material index and synchronization snapshots."""

from contextlib import closing
import json
import sqlite3
import unicodedata


def searchable(value):
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


class Cache:
    def __init__(self, path, user_id, read_only=False):
        self.path = path
        self.user_id = user_id
        self.read_only = read_only
        if not read_only:
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self.connect()) as db, db:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS materials (
                        user INTEGER, course INTEGER, id TEXT, record TEXT, search TEXT,
                        PRIMARY KEY(user, course, id)
                    );
                    CREATE TABLE IF NOT EXISTS snapshots (
                        user INTEGER, course INTEGER, scope TEXT, id TEXT, record TEXT,
                        PRIMARY KEY(user, course, scope, id)
                    );
                """)

    def connect(self):
        if self.read_only:
            return sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
        return sqlite3.connect(self.path, timeout=15)

    def index(self, course_id, materials, replace=True):
        if self.read_only:
            return
        with closing(self.connect()) as db, db:
            previous = {
                key: json.loads(value) for key, value in db.execute(
                    "SELECT id,record FROM materials WHERE user=? AND course=?", (self.user_id, course_id)
                )
            }
            if replace:
                db.execute("DELETE FROM materials WHERE user=? AND course=?", (self.user_id, course_id))
            rows = []
            for item in materials:
                prior = previous.get(item["id"], {})
                if "text" not in item and prior.get("text") and (
                    "sha256" not in item or prior.get("sha256") == item["sha256"]
                ):
                    item = {**item, "text": prior["text"], "sha256": prior.get("sha256")}
                terms = [item.get(field) or "" for field in ("name", "activity", "section", "description", "text")]
                rows.append((self.user_id, course_id, item["id"], json.dumps(item, ensure_ascii=False), searchable(" ".join(terms))))
            db.executemany("INSERT OR REPLACE INTO materials VALUES (?,?,?,?,?)", rows)

    def search(self, query, course_id=None, limit=100):
        if not self.path.exists():
            return []
        tokens = searchable(query).split()
        if not tokens:
            return []
        sql = "SELECT record FROM materials WHERE user=?"
        args = [self.user_id]
        if course_id is not None:
            sql += " AND course=?"
            args.append(course_id)
        for token in tokens:
            sql += " AND instr(search, ?) > 0"
            args.append(token)
        sql += " ORDER BY course,id LIMIT ?"
        with closing(self.connect()) as db:
            records = [json.loads(row[0]) for row in db.execute(sql, [*args, limit])]
        return [{k: v for k, v in record.items() if k not in {"text", "etag", "last_modified", "resolved_url"}}
                for record in records]

    def snapshot(self, course_id, scope):
        if not self.path.exists():
            return {}
        with closing(self.connect()) as db:
            return {key: json.loads(value) for key, value in db.execute(
                "SELECT id,record FROM snapshots WHERE user=? AND course=? AND scope=?",
                (self.user_id, course_id, scope),
            )}

    def save_snapshot(self, course_id, scope, records):
        if self.read_only:
            return
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM snapshots WHERE user=? AND course=? AND scope=?",
                       (self.user_id, course_id, scope))
            db.executemany("INSERT INTO snapshots VALUES (?,?,?,?,?)", [
                (self.user_id, course_id, scope, item_id, json.dumps(record, ensure_ascii=False))
                for item_id, record in records.items()
            ])
