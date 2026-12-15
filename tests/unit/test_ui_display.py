"""Unit tests for the render-side display helpers (theme critique F5).

The API contract keeps ISO-8601 with offset (contracts/http-api.md §Times); the
staff screens must not print machine values. These tests pin the render-side
format so a cook never reads a microsecond timestamp or a raw enum again, and
so the helpers never raise on input they do not recognise: a page must not die
over a label.
"""

from datetime import datetime

from app.ui.display import (
    channel_label,
    human_time,
    iso_time,
    movement_label,
    payment_label,
    status_label,
)


def test_human_time_names_the_zone_at_minute_precision():
    assert human_time("2026-12-12T05:21:12.764370+00:00") == "2026-12-12 05:21 UTC"


def test_human_time_keeps_the_date_a_ticket_assertion_reads():
    # tests/integration/test_order_ticket_ui.py pins created_at[:10] on the page.
    assert human_time("2026-12-12T05:21:12.764370+00:00")[:10] == "2026-12-12"


def test_human_time_takes_a_naive_value_as_utc():
    assert human_time("2026-12-12T05:21:12") == "2026-12-12 05:21 UTC"


def test_human_time_converts_an_aware_value_to_utc():
    assert human_time("2026-12-12T00:30:00-06:00") == "2026-12-12 06:30 UTC"


def test_human_time_returns_unparseable_text_unchanged():
    assert human_time("not a timestamp") == "not a timestamp"


def test_human_time_takes_a_datetime_as_well_as_a_string():
    # ORM-built page contexts carry datetimes; API rows carry ISO-8601 strings.
    assert human_time(datetime(2026, 12, 12, 5, 21, 12, 764370)) == "2026-12-12 05:21 UTC"
    assert iso_time(datetime(2026, 12, 12, 5, 21, 12, 764370)) == "2026-12-12T05:21:12.764370+00:00"


def test_iso_time_attaches_the_offset_a_naive_value_lacks():
    # A browser parses an offset-less datetime string as local wall time, which
    # would print the stored UTC digits under the reader's own zone label.
    assert iso_time("2026-12-12 05:21:12.764370") == "2026-12-12T05:21:12.764370+00:00"


def test_iso_time_keeps_an_aware_value_as_it_stands():
    assert iso_time("2026-12-12T00:30:00-06:00") == "2026-12-12T00:30:00-06:00"


def test_iso_time_returns_unparseable_text_unchanged():
    assert iso_time("not a timestamp") == "not a timestamp"


def test_channel_labels_are_the_kitchens_words():
    assert channel_label("whatsapp") == "WhatsApp"
    assert channel_label("uber_eats") == "Uber Eats"
    assert channel_label("counter") == "Counter"


def test_status_labels_name_the_lifecycle():
    assert status_label("received") == "Received"
    assert status_label("accepted") == "Accepted"
    assert status_label("handed_off") == "Handed off"
    assert status_label("cancelled") == "Cancelled"


def test_movement_labels_name_the_kind_plainly():
    assert movement_label("RECEIPT") == "Receipt"
    assert movement_label("PRODUCTION_USAGE") == "Production"
    assert movement_label("WASTE") == "Waste"
    assert movement_label("CORRECTION") == "Correction"


def test_payment_labels_name_the_form_plainly():
    assert payment_label("CASH") == "Cash"
    assert payment_label("CARD") == "Card"
    assert payment_label("TRANSFER") == "Transfer"
    assert payment_label("PLATFORM") == "Platform"


def test_unknown_values_fall_back_to_a_readable_form():
    assert channel_label("mystery") == "Mystery"
    assert status_label("some_state") == "Some state"
    assert movement_label("SOMETHING_NEW") == "Something new"