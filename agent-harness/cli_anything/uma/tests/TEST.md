# Test plan

- test_core.py covers Moodle configuration, course and activity parsing, file identity, Windows filenames, authentication origin isolation, paging, cache snapshots and search, conditional transfer and aborted downloads.
- test_full_e2e.py runs the installed commands against Moodle-shaped HTTP responses and an actual PDF transfer. It checks JSON errors, download content and integrity, course sync revalidation, and search.
- Live checks exercise the actual UMA site. Run unauthenticated expiration detection and, when a student completes browser sign-in, course discovery and a temporary real Moodle document download with type and checksum verification. Live inspection reads only the pages that the signed-in student can normally open.

## Verification on Windows 11

Both installed entry points were exercised with CLI_ANYTHING_FORCE_INSTALLED=1, including the live Moodle download with an active iDUMA session.

```text
============================= test session starts =============================
collecting ... collected 13 items

cli_anything/uma/tests/test_core.py::test_moodle_configuration_and_origin_restriction PASSED [  7%]
cli_anything/uma/tests/test_core.py::test_persistent_session_is_encrypted_and_clearable PASSED [ 15%]
cli_anything/uma/tests/test_core.py::test_sections_include_nested_sections_and_discard_extraneous_query_fields PASSED [ 23%]
cli_anything/uma/tests/test_core.py::test_dates_status_grades_and_calendar_fields PASSED [ 30%]
cli_anything/uma/tests/test_core.py::test_sqlite_search_separates_accounts_and_keeps_indexed_text PASSED [ 38%]
cli_anything/uma/tests/test_core.py::test_windows_names[aux.txt-_aux.txt] PASSED [ 46%]
cli_anything/uma/tests/test_core.py::test_windows_names[..-file] PASSED  [ 53%]
cli_anything/uma/tests/test_core.py::test_windows_names[r\xe9sum\xe9?.pdf-r\xe9sum\xe9_.pdf] PASSED [ 61%]
cli_anything/uma/tests/test_core.py::test_pagination_requires_progress PASSED [ 69%]
cli_anything/uma/tests/test_core.py::test_atomic_file_with_length_mismatch PASSED [ 76%]
cli_anything/uma/tests/test_full_e2e.py::test_installed_entrypoints_json_and_help PASSED [ 84%]
cli_anything/uma/tests/test_full_e2e.py::test_http_download_sync_changes_search_and_dry_run PASSED [ 92%]
cli_anything/uma/tests/test_full_e2e.py::test_live_moodle_enrollment_and_genuine_download PASSED [100%]

============================= 13 passed in 23.10s =============================
```

All 13 automated cases passed. The live test checked the actual file's size and SHA-256, plus its PDF header and page structure where applicable. The tests use temporary storage for downloads and session copies.

The live manual validation also inventoried 8 enrolled courses, 78 visible sections and 13 activity types. It checked the assignment list, personal submission status, grade rows, announcements and posts, and a monthly calendar. A real course sync downloaded 6 files, the second run reported all 6 unchanged, and the change check and local search succeeded. The fixture site covers changed bytes, ETag and interrupted transfers because modifying the Moodle backend is outside the read-only workflow.
