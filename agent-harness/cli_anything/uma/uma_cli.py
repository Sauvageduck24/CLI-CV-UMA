"""Command line entry points for the read-only UMA Moodle harness."""

from datetime import datetime
import functools
import json
from pathlib import Path
import shlex
import sqlite3
import sys

import click
from filelock import Timeout
from requests import RequestException

from cli_anything.uma.core.cache import Cache
from cli_anything.uma.core.downloads import public_file, synchronize, transfer
from cli_anything.uma.core.moodle import Moodle
from cli_anything.uma.core.session import AuthError, Vault, data_dir, login, UmaError
from cli_anything.uma.utils.repl_skin import ReplSkin
from cli_anything.uma.utils.uma_backend import MoodleHTTP

ID = click.IntRange(min=1)
DEST = click.Path(path_type=Path, file_okay=False)
COURSE = click.argument("course_id", type=ID)
COURSE_OPTION = click.option("--course", "course_id", type=ID, help="Limit the operation to an enrolled course.")


class App:
    def __init__(self, use_json, dry_run):
        self.use_json = use_json
        self.dry_run = dry_run
        self.directory = data_dir()
        self.vault = Vault(self.directory)
        self.client = None

    def online(self):
        if self.client is None:
            http = MoodleHTTP(self.vault.load())
            click.get_current_context().call_on_close(http.close)
            self.client = Moodle(http)
        return self.client

    def cache(self, *, read_only=False):
        user_id = self.vault.load()["user_id"]
        return Cache(self.directory / "cache.sqlite3", user_id, read_only=read_only or self.dry_run)


def emit(result, as_json):
    if as_json:
        click.echo(json.dumps(result, indent=2))
        return
    if isinstance(result, list):
        if not result:
            click.echo("No results.")
        for item in result:
            if isinstance(item, dict):
                heading = item.get("name") or item.get("title") or item.get("subject") or item.get("itemname")
                if heading:
                    line = f"[{item['id']}] {heading}" if item.get("id") is not None else heading
                    details = [str(item[k]) for k in ("type", "starts_at", "due_at", "grade", "path", "url") if item.get(k)]
                    click.echo("  ".join([line, *details]))
                    continue
            show(item)
        return
    show(result)


def show(value, indent=0):
    prefix = " " * indent
    if isinstance(value, dict):
        for key, item in value.items():
            label = key.replace("_", " ").capitalize()
            if isinstance(item, (dict, list)):
                if item:
                    click.echo(prefix + label)
                    show(item, indent + 2)
            elif item is not None:
                click.echo(f"{prefix}{label}  {item}")
    elif isinstance(value, list):
        for row in value:
            show(row, indent)
            click.echo()
    else:
        click.echo(prefix + str(value))


@click.group(invoke_without_command=True, context_settings={"help_option_names": ["-h", "--help"]})
@click.option("--json", "use_json", is_flag=True, help="Emit JSON results and errors.")
@click.option("--dry-run", is_flag=True, help="Read live data without saving files, sessions, or cache updates.")
@click.version_option("0.1.0")
@click.pass_context
def cli(ctx, use_json, dry_run):
    """Read your University of Malaga Informatics Moodle."""
    ctx.obj = App(use_json, dry_run)
    if ctx.invoked_subcommand is None:
        if use_json or not sys.stdin.isatty() or not sys.stdout.isatty():
            if use_json:
                emit({"commands": sorted(cli.commands)}, True)
            else:
                click.echo(ctx.get_help())
        else:
            ctx.invoke(repl)


def result_command(*args, **kwargs):
    def register(func):
        @click.option("--json", "command_json", is_flag=True, help="Emit JSON.")
        @click.pass_obj
        @functools.wraps(func)
        def run(app, command_json, **params):
            emit(func(app, **params), app.use_json or command_json)
        return cli.command(*args, **kwargs)(run)
    return register


@result_command("login")
@click.option("--timeout", type=click.IntRange(10, 3600), default=600, show_default=True)
@click.option("--browser", type=click.Choice(["msedge", "chrome", "chromium"]), default="msedge", show_default=True)
def login_command(app, timeout, browser):
    """Open iDUMA for manual sign-in and save the Moodle session."""
    click.echo("Complete iDUMA sign-in in the browser window.", err=True)
    return login(app.vault, timeout, browser, dry_run=app.dry_run)


@result_command("status")
def status(app):
    """Check whether your saved session is active."""
    try:
        app.online().http.html("/my/")
    except AuthError as exc:
        return {"authenticated": False, "message": str(exc)}
    return {"authenticated": True, "site": app.online().http.base}


@result_command("logout")
def logout(app):
    """Forget local session cookies."""
    if not app.dry_run:
        app.vault.clear()
    return {"cleared": not app.dry_run}


@result_command("courses")
def courses(app):
    """List enrolled courses and their IDs."""
    return app.online().courses()


@result_command("discover")
@COURSE_OPTION
def discover(app, course_id):
    """Inventory visible activity types and course navigation."""
    client = app.online()
    ids = [course_id] if course_id else [course["id"] for course in client.courses()]
    return [client.discover(value) for value in ids]


@result_command("sections")
@COURSE
def sections(app, course_id):
    """List visible sections and activity counts."""
    return [{**{k: v for k, v in section.items() if k != "activities"}, "activity_count": len(section["activities"])}
            for section in app.online().sections(course_id)]


@result_command("resources")
@COURSE
@click.option("--type", "kind", help="Filter by Moodle activity type.")
def resources(app, course_id, kind):
    """List all visible course activities and resources."""
    return [row for row in app.online().resources(course_id) if not kind or row["type"] == kind]


@result_command("materials")
@COURSE
def materials(app, course_id):
    """Discover downloadable documents and populate the search cache."""
    client = app.online()
    result = client.materials(course_id)
    update_index(client, app.cache(), course_id, result)
    return result


@result_command("download")
@COURSE
@click.argument("document")
@click.option("-o", "--output", type=DEST, default=Path("downloads"), show_default=True)
@click.option("--overwrite", is_flag=True, help="Replace a different local file with this name.")
def download(app, course_id, document, output, overwrite):
    """Download a document by material ID or a resource's module ID."""
    client = app.online()
    resource_id = int(document) if len(document) < 20 and document.isascii() and document.isdigit() else None
    candidates = client.materials(course_id, module_id=resource_id)
    if resource_id is None:
        candidates = [item for item in candidates if item["id"] == document]
    if len(candidates) != 1:
        raise UmaError("Choose exactly one document ID from 'uma materials COURSE_ID'.")
    item = candidates[0]
    fetched = transfer(client.http, item, output=None if app.dry_run else output, overwrite=overwrite)
    return public_file(fetched)


@result_command("sync")
@COURSE
@click.option("-o", "--output", type=DEST, default=Path("downloads"), show_default=True)
def sync(app, course_id, output):
    """Incrementally download all available course documents."""
    return synchronize(app.online(), app.cache(), course_id, destination=output, dry_run=app.dry_run)


@result_command("changes")
@COURSE
def changes(app, course_id):
    """Compare live documents with the last change check."""
    return synchronize(app.online(), app.cache(), course_id, dry_run=app.dry_run)


@result_command("assignments")
@COURSE_OPTION
def assignments(app, course_id):
    """List visible assignments, dates, and submission summaries."""
    client = app.online()
    ids = [course_id] if course_id else [course["id"] for course in client.courses()]
    return [row for value in ids for row in client.assignments(value)]


@result_command("submission")
@COURSE
@click.argument("module_id", type=ID)
def submission(app, course_id, module_id):
    """Check your current status for an assignment."""
    return app.online().submission(course_id, module_id)


@result_command("grades")
@COURSE
def grades(app, course_id):
    """Read your course grade report."""
    return app.online().grades(course_id)


@result_command("forums")
@COURSE
def forums(app, course_id):
    """List forums and identify announcement boards."""
    return app.online().forums(course_id)


@result_command("topics")
@COURSE
@click.argument("forum_id", type=ID)
def topics(app, course_id, forum_id):
    """List discussions in a course forum."""
    return app.online().topics(course_id, forum_id)


@result_command("discussion")
@COURSE
@click.argument("forum_id", type=ID)
@click.argument("topic_id", type=ID)
def discussion(app, course_id, forum_id, topic_id):
    """Read the visible posts in a discussion."""
    return app.online().discussion(course_id, forum_id, topic_id)


@result_command("announcements")
@COURSE
@click.option("--read", "read_posts", is_flag=True, help="Include post content for each announcement.")
def announcements(app, course_id, read_posts):
    """List course announcements."""
    client = app.online()
    result = []
    for forum in client.forums(course_id):
        if forum["announcements"] and forum["url"]:
            topics = client.topics(course_id, forum["id"])
            result.extend(client.discussion(course_id, forum["id"], item["id"], item=item) if read_posts else item for item in topics)
    return result


@result_command("calendar")
@COURSE_OPTION
@click.option("--month", metavar="YYYY-MM", help="Select a month instead of upcoming events.")
def calendar(app, course_id, month):
    """List upcoming or monthly Moodle calendar events."""
    try:
        date = datetime.strptime(month, "%Y-%m") if month else None
    except ValueError as exc:
        raise click.BadParameter("use YYYY-MM", param_hint="--month") from exc
    return app.online().calendar(date, course_id)


@result_command("search")
@click.argument("query")
@COURSE_OPTION
@click.option("--refresh", is_flag=True, help="Reindex titles, descriptions, and materials from Moodle first.")
@click.option("--limit", type=click.IntRange(1, 2000), default=100, show_default=True)
def search(app, query, course_id, refresh, limit):
    """Search indexed Moodle material by words, without accent sensitivity."""
    if refresh and app.dry_run:
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            client = app.online()
            cache = Cache(Path(directory) / "preview.sqlite3", client.http.user_id)
            ids = [course_id] if course_id else [course["id"] for course in client.courses()]
            for value in ids:
                update_index(client, cache, value, client.materials(value))
            return cache.search(query, course_id, limit)
    cache = app.cache(read_only=not refresh)
    if refresh:
        client = app.online()
        ids = [course_id] if course_id else [course["id"] for course in client.courses()]
        for value in ids:
            update_index(client, cache, value, client.materials(value))
    return cache.search(query, course_id, limit)


def update_index(client, cache, course_id, files):
    entries = [
        {**row, "id": f"activity-{row['id']}", "module_id": row["id"], "record_kind": "activity"}
        for row in client.resources(course_id)
    ]
    cache.index(course_id, entries + [{**row, "record_kind": "document"} for row in files])


@cli.command()
@click.option("--json", "use_json", is_flag=True, help="List commands as JSON instead of opening the REPL.")
@click.pass_obj
def repl(app, use_json=False):
    """Open an interactive shell with the same commands."""
    if app.use_json or use_json:
        emit({"commands": sorted(cli.commands)}, True)
        return
    skin = ReplSkin("uma", version="0.1.0")
    skin.print_banner()
    prompt = skin.create_prompt_session()
    while True:
        try:
            line = skin.get_input(prompt, project_name="UMA Moodle")
        except (EOFError, KeyboardInterrupt):
            break
        if not line or not line.strip():
            continue
        if line.strip() in {"exit", "quit"}:
            break
        if line.strip() == "help":
            skin.help({name: command.get_short_help_str() for name, command in cli.commands.items()})
            continue
        try:
            lexer = shlex.shlex(line, posix=True)
            lexer.whitespace_split = True
            lexer.escape = ""
            lexer.commenters = ""
            args = list(lexer)
            if args and args[0] != "repl":
                execute((["--dry-run"] if app.dry_run else []) + args)
        except ValueError as exc:
            skin.error(str(exc))
    skin.print_goodbye()


def execute(args):
    as_json = "--json" in args
    try:
        result = cli.main(args=args, prog_name="uma", standalone_mode=False)
        return result if isinstance(result, int) else 0
    except click.ClickException as exc:
        code, message, exit_code = "usage_error", exc.format_message(), exc.exit_code
    except click.Abort:
        code, message, exit_code = "aborted", "Command cancelled.", 1
    except UmaError as exc:
        code, message, exit_code = exc.code, str(exc), 3 if isinstance(exc, AuthError) else 1
    except RequestException:
        code, message, exit_code = "network_error", "A Moodle request was interrupted.", 1
    except (Timeout, sqlite3.Error):
        code, message, exit_code = "local_state_error", "The local cache or session is busy or unavailable.", 1
    except OSError as exc:
        code, message, exit_code = "filesystem_error", exc.strerror or "A local file operation failed.", 1
    if as_json:
        emit({"error": {"code": code, "message": message}}, True)
    else:
        click.echo(f"Error: {message}", err=True)
    return exit_code


def main():
    raise SystemExit(execute(sys.argv[1:]))
