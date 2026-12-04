"""Timetable data ending before the reference day: use the same weekday a week earlier."""

from datetime import date

import httpx
import pytest

from app import db
from app.services.transit import TransitError, TransitSettings
from tests.conftest import make_transit, make_transit_sample

START, END = (48.770, 9.180), (48.784, 9.171)
TODAY = date(2026, 12, 9)               # Wednesday; reference: Wednesday 16.12. 08:00
SETTINGS = TransitSettings(weekday=2, time="08:00")


class TimetableUntil:
    """Fake MOTIS: connections only up to `last_day`, nothing after it."""

    def __init__(self, last_day: str):
        self.last_day = last_day
        self.times: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        t = request.url.params["time"]
        self.times.append(t[:10])
        body = make_transit_sample() if t[:10] <= self.last_day else {"itineraries": []}
        return httpx.Response(200, json=body)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    yield c
    c.close()


def test_uses_earlier_week_when_timetable_ends(conn):
    fake = TimetableUntil("2026-12-12")
    plan, cached = make_transit(fake).plan(conn, START, END, SETTINGS, today=TODAY)
    assert fake.times == ["2026-12-16", "2026-12-09"]
    assert plan.reference.startswith("2026-12-09") and plan.requested.startswith("2026-12-16")
    assert plan.reference_date == date(2026, 12, 9) and not cached
    # from the cache: same result, the note survives
    plan, cached = make_transit(fake).plan(conn, START, END, SETTINGS, today=TODAY)
    assert cached and plan.requested.startswith("2026-12-16") and len(fake.times) == 2


def test_no_fallback_when_the_day_has_connections(conn):
    fake = TimetableUntil("2027-12-31")
    plan, _ = make_transit(fake).plan(conn, START, END, SETTINGS, today=TODAY)
    assert fake.times == ["2026-12-16"] and plan.requested == ""


def test_gives_up_after_two_earlier_weeks(conn):
    fake = TimetableUntil("2026-11-01")
    with pytest.raises(TransitError):
        make_transit(fake).plan(conn, START, END, SETTINGS, today=TODAY)
    assert fake.times == ["2026-12-16", "2026-12-09", "2026-12-02"]


def test_printout_shows_the_note(client):
    from app.main import app
    from app.services.transit import get_transit
    client.post("/locations", data={"name": "Unterkunft", "address": "x", "coords": "48.77, 9.18"})
    client.post("/destinations", data={"name": "Klinik", "address": "Weg 1", "coords": "48.784, 9.171",
                                       "phone": "", "website": "", "opening_hours": "",
                                       "google_maps_url": "", "note": "", "osm_type": "",
                                       "osm_id": "", "category": ""})
    fake = TimetableUntil(date.today().isoformat())   # the reference day lies after today
    app.dependency_overrides[get_transit] = lambda: make_transit(fake)
    page = client.get("/directions/print", params={"location_id": 1, "destination_id": 1,
                                                    "profile": "transit"}).text
    assert len(fake.times) == 2
    assert "Verbindung nach dem Fahrplan vom" in page and "Fahrplanstand:" not in page
