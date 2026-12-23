import os

import pytest

# The app reads these at import and refuses to start without them. Tests never
# talk to Google, so a fresh clone runs `pytest` without a .env; a real .env's
# values are left alone.
for _name, _value in (("SESSION_SECRET", "test-session-secret"),
                      ("GOOGLE_CLIENT_ID", "test-client-id"),
                      ("GOOGLE_CLIENT_SECRET", "test-client-secret")):
    os.environ.setdefault(_name, _value)


@pytest.fixture(autouse=True)
def _local_sites_allowed(monkeypatch):
    """The tests crawl little sites served on 127.0.0.1, which is exactly what
    app/outbound.py refuses in production. Its rules are switched off here and
    switched back on by the tests that are about them (tests/test_outbound.py).
    Names are never looked up, so the suite runs offline, and lookups are
    remembered for a few seconds, so each test starts with none."""
    import socket

    from app import outbound

    def offline(host: str, port: int) -> list[str]:
        # An address written as numbers is itself; any name is a made-up one
        # (stg.example.com), so it gets a made-up public address and no lookup.
        if host == "localhost":
            return ["127.0.0.1"]
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST)
        except OSError:
            return ["93.184.216.34"]
        return [info[4][0] for info in infos]

    monkeypatch.setattr(outbound, "ALLOW_PRIVATE", True)
    monkeypatch.setattr(outbound, "_resolver", offline)
    monkeypatch.setattr(outbound, "_cache", {})


@pytest.fixture(autouse=True)
def _repetition_tallies_in_tmp(monkeypatch, tmp_path):
    """Crawls save their repetition tally next to the database; in tests that
    is a temporary folder, never the working copy's data/."""
    from app import repetition

    monkeypatch.setattr(repetition, "TALLY_DIR", tmp_path / "repetition")


@pytest.fixture(autouse=True)
def _translation_screenshots_in_tmp(monkeypatch, tmp_path):
    """The same for the translation check's screenshots, which a check also
    deletes when it prunes an old one."""
    from app import translation_shots

    monkeypatch.setattr(translation_shots, "SHOTS_DIR", tmp_path / "translation-shots")


@pytest.fixture(autouse=True)
def _consolidation_in_tmp(monkeypatch, tmp_path):
    """Sentence fingerprints and a project's consolidation CSVs go to a
    temporary folder too, and a consolidation runs inside the request that asks
    for it, so a test sees its result straight away."""
    from app import consolidation_job, segment_store

    monkeypatch.setattr(segment_store, "SEGMENT_DIR", tmp_path / "segments")
    monkeypatch.setattr(consolidation_job, "CONSOLIDATION_DIR", tmp_path / "consolidations")
    monkeypatch.setattr(consolidation_job, "INLINE", True)
    monkeypatch.setattr(consolidation_job, "_stopping", False)
    monkeypatch.setattr(consolidation_job, "_tasks", {})


@pytest.fixture(autouse=True)
def _quote_logos_in_tmp(monkeypatch, tmp_path):
    """Quote logos are files next to the database, swept at every start; in
    tests that is a temporary folder. The per-account save limit is kept in
    memory, so it starts empty for each test."""
    from app import quote_routes, quotes

    monkeypatch.setattr(quotes, "LOGO_DIR", tmp_path / "quote-logos")
    monkeypatch.setattr(quote_routes, "_saves", {})

