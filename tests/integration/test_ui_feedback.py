"""Integration coverage for the micro-feedback and the CLI promise hygiene (tasks 5, 6).

Both are asserted at the HTTP/file boundary, the only boundary `TestClient` can
reach: `TestClient` runs no JavaScript, so the behaviours that live in
`/static/app.js` and `/static/app.css` are pinned by the markup and the assets the
server ships, exactly the way the stock filter and the deduction preview are pinned
elsewhere (contracts/pages.md §4, research R11).

* **micro-feedback (task 5).** After a successful write the page reloads and re-reads
  every figure from the database (FR-012); the flash that marks the row the write
  touched is presentation only. It must be gated behind
  `@media (prefers-reduced-motion: reduce)` so users who ask for less motion see no
  animation (WCAG 2.3.3), and the shared script must own it (one script, §2).
* **CLI promise hygiene (task 6, flipped by database-backup task 5.5).**
  `cli.py`'s docstring and the `crepos` mise task once advertised
  `backup-now` / `backup-status` / `backup-verify` that feature 002 never wired
  up, and the guard pinned their absence. The database-backup change ships
  those commands (design §"CLI and restore check"), so the guard flips: the
  parser, the help, the docstring, and the mise task must advertise the
  commands they ship.
"""

import importlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import build_parser

REPO_ROOT = Path(__file__).resolve().parents[2]


# --- task 5: the flash is gated behind reduced motion -------------------------


def test_the_flash_is_gated_behind_prefers_reduced_motion(client: TestClient):
    css = client.get("/static/app.css").text
    assert ".flash" in css, "a highlight class must exist for the write feedback"
    assert "@keyframes crepos-flash" in css, "the flash must be an animation"
    assert re.search(r"prefers-reduced-motion:\s*reduce", css), (
        "the stylesheet must carry a reduced-motion media query"
    )
    assert re.search(r"\.flash\s*\{\s*animation:\s*none", css), (
        "the flash must be suppressed under prefers-reduced-motion: reduce (WCAG 2.3.3)"
    )


def test_the_write_feedback_is_owned_by_the_shared_script(client: TestClient):
    """One script for all pages (§2): the reload-then-flash logic lives in app.js, not inline."""
    script = client.get("/static/app.js").text
    assert "crepos-highlight:" in script, "the target row is carried across the reload"
    assert 'classList.add("flash")' in script, "the updated row is marked after the reload"
    # The existing full reload is kept: figures are re-read from the database (FR-012).
    assert "window.location.reload()" in script, "the page still re-reads every figure from the DB"


def test_a_successful_submission_clears_the_form_before_the_reload(client: TestClient):
    """A recorded entry must not leave its values sitting in the fields (§4b).

    The reload resets the markup, but the script also empties the form explicitly
    so a cook never sees the values they just recorded still in the inputs. The
    clear runs on the success path, before the reload that re-reads the figures
    (FR-012).
    """
    script = client.get("/static/app.js").text
    assert "function clearForm" in script, "the shared script must own the clear-after-submit"
    assert "form.reset()" in script, "the form's fields are emptied back to the server defaults"
    # Ordering matters: the clear must happen on the success path, before the reload.
    assert script.index("clearForm(form)") < script.index("window.location.reload()"), (
        "the form is cleared before the reload that re-reads the figures"
    )
    # A refusal must NOT clear: the typed values are kept for the cook to fix (FR-024).
    assert script.index("show(region, lines") < script.index("clearForm(form)"), (
        "a refusal keeps the typed values; only a success clears"
    )


# --- task 6: the advertised commands are the shipped backup commands ----------


def test_the_cli_parser_accepts_the_backup_commands():
    parser = build_parser()
    for command in ("backup-now", "backup-status"):
        assert parser.parse_args([command]).command == command
    assert parser.parse_args(["backup-verify", "kitchen-2026.db"]).command == "backup-verify"
    # `backup-verify <file>`: the file positional is required, never guessed.
    with pytest.raises(SystemExit):
        parser.parse_args(["backup-verify"])


def test_the_cli_help_and_docstring_advertise_the_backup_commands():
    help_text = build_parser().format_help()
    # `importlib.import_module` returns the `app.cli` submodule itself —
    # `__import__("app.cli")` would return the top-level `app` package and
    # check the wrong docstring.
    doc = importlib.import_module("app.cli").__doc__ or ""
    for command in ("backup-now", "backup-status", "backup-verify"):
        assert command in help_text, f"the CLI help must advertise the shipped {command}"
        assert command in doc, f"cli.py's docstring must advertise the shipped {command}"


def test_the_mise_task_advertises_the_backup_subcommands():
    text = (REPO_ROOT / "mise.toml").read_text()
    for command in ("backup-now", "backup-status", "backup-verify"):
        assert command in text, f"the `crepos` mise task must advertise the shipped {command}"
