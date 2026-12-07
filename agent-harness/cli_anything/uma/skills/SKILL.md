---
name: cli-anything-uma
description: Use the uma CLI to read the University of Málaga Informatics Moodle and download authorized course materials on Windows.
---

Use Python 3.11 or later. Install from the CLI-CV-UMA repository with `python -m pip install ./agent-harness`. Use `uma login` for manual iDUMA sign-in in Edge. `uma --json status` reports whether Moodle accepts the encrypted local session.

- `uma --json courses` gives enrolled course IDs. `uma --json discover --course COURSE` inventories visible activity types.
- `uma --json sections COURSE`, `uma --json resources COURSE` and `uma --json materials COURSE` list sections, activities and documents.
- `uma --json download COURSE DOCUMENT -o DIRECTORY` downloads one material. Use a material ID or the numeric module ID of a single-file resource.
- `uma --json sync COURSE -o DIRECTORY` downloads and revalidates the course documents. `uma --json changes COURSE` reports new, modified and removed documents against its own last check.
- `uma --json assignments --course COURSE`, `uma --json submission COURSE MODULE` and `uma --json grades COURSE` read tasks, personal submission status and the course grade report.
- `uma --json forums COURSE`, `uma --json topics COURSE FORUM`, `uma --json discussion COURSE FORUM TOPIC` and `uma --json announcements COURSE` read discussions. Add `--read` to announcements to fetch message bodies.
- `uma --json calendar --month YYYY-MM` reads a calendar month. Omit the month for upcoming events and supply `--course COURSE` to filter when needed.
- `uma --json search "WORDS" --course COURSE --refresh` refreshes and searches the SQLite material index. Omit `--refresh` to read the existing index.

`--json` returns JSON with `error.code` and `error.message` on errors. If a command exits 3 with `authentication_required`, let the user complete `uma login` before retrying. `uma --dry-run sync ...` evaluates changes without writing files or state. `uma logout` clears the local cookie vault. `uma --help` lists commands.
