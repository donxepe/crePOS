# Tasks

## 1. Staff-screen copy family (P2 findings)

- [x] 1.1 Fix the stock page heading skip (F9): the page's headings run in
  unbroken level order, and an integration test pins the heading levels of the
  rendered page.
- [x] 1.2 Replace the dashboard "Backup status" placeholder (F7) with the
  shipped backup feature's true state — whether automatic backups are
  configured now — and pin both states in an integration test.
- [x] 1.3 Fix the "1 item(s) have no price recorded" pluralization (F14) on the
  dashboard valuation line; pin both the singular and the plural form.
- [x] 1.4 Trim rendered em-dash density in the intro copy of the recipes,
  production, stock and ingredient pages to within the detector's advisory
  threshold, checking rendered text rather than template comments.
- [x] 1.5 Pin the settle form's payment-radio kitchen words in an integration
  test, with the value attributes staying the stored names.

## 2. Verification

- [x] 2.1 Run the full pytest suite and ruff: green after the copy fixes.
- [x] 2.2 Re-run the impeccable detector baseline on the changed templates and
  confirm no new findings beyond the known Jinja-comment false positives.
- [x] 2.3 Re-capture screenshots of the dashboard and stock pages and confirm
  the copy and heading changes visually.
- [x] 2.4 Confirm every display-language scenario is pinned or manually
  verified: unit tests cover kitchen-language times, enum words with raw
  machine hooks and the verbatim-figures boundary; the reader's-zone hydration
  scenario is verified by screenshot because the repo has no JavaScript test
  harness.