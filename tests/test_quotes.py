"""Website Translation Quote: a finished count priced by its owner.

The arithmetic first (app/quotes.py, no app needed), then the pages: who may
make, read, change and share a quote, what a logo upload may be, and the third
front door.

Run with:  .venv/bin/python -m pytest tests/test_quotes.py -q
"""

from __future__ import annotations

import io
import re
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_app_flows import app_env, run, save  # noqa: E402,F401
from test_projects import LIVE, STAGING, _project, _save  # noqa: E402

from app import quotes  # noqa: E402
from app.models import User  # noqa: E402
from app.quotes import QuoteInput  # noqa: E402

D = Decimal


def snap(new=1000, repeated=200, near=0, **kw):
    return {"kind": "run", "title": "https://x.com", "sites": ["https://x.com"], "pages": 8,
            "words": new + repeated + near, "new_words": new, "repeated_words": repeated, "near_words": near, **kw}


def quote(*languages, **kw):
    return QuoteInput(languages=[{"code": code, "rate": rate} for code, rate in languages], **kw)


# ------------------------------------------------------------------ the arithmetic

def test_new_words_pay_the_rate_and_repeated_words_the_rate_less_the_discount():
    calc = quotes.compute(snap(), quote(("de", "0.10"), discount="70"))
    line = calc["lines"][0]
    assert line["new_amount"] == D("100.00")
    assert line["repeated_amount"] == D("6.00"), "200 words at 30% of 0.10"
    assert line["total"] == D("106.00") == calc["total"]
    assert calc["saved"] == D("14.00"), "what the discount took off"


@pytest.mark.parametrize("discount, repeated_amount", [("0", "20.00"), ("100", "0.00"), ("50", "10.00"), ("33.33", "13.33")])
def test_the_discount_runs_from_nothing_to_everything(discount, repeated_amount):
    calc = quotes.compute(snap(), quote(("fr", "0.10"), discount=discount))
    assert calc["lines"][0]["repeated_amount"] == D(repeated_amount)
    assert calc["total"] == D("100.00") + D(repeated_amount)


def test_each_amount_is_rounded_half_up_and_the_total_adds_the_rounded_amounts():
    calc = quotes.compute(snap(new=333, repeated=7), quote(("es", "0.085"), discount="70"))
    line = calc["lines"][0]
    assert line["new_amount"] == D("28.31"), "28.305 rounds up, never to the even 28.30"
    assert line["repeated_amount"] == D("0.18"), "7 x 0.0255 = 0.1785"
    assert line["total"] == D("28.49") == line["new_amount"] + line["repeated_amount"]


def test_a_currency_without_cents_rounds_to_whole_units():
    calc = quotes.compute(snap(new=3, repeated=0), quote(("ja", "12.5"), currency="JPY"))
    assert calc["lines"][0]["total"] == D("38")
    assert quotes.minor_unit("JPY") == D("1") and quotes.minor_unit("USD") == D("0.01")


def test_a_minimum_fee_lifts_a_small_line_and_leaves_a_large_one():
    calc = quotes.compute(snap(new=100, repeated=0), quote(("de", "0.10"), ("fr", "0.90"), minimum="50"))
    small, large = calc["lines"]
    assert small["subtotal"] == D("10.00") and small["minimum_applied"] and small["total"] == D("50")
    assert large["total"] == D("90.00") and not large["minimum_applied"]
    assert calc["total"] == D("140.00") and calc["any_minimum"]


def test_several_languages_each_get_a_line_and_the_total_is_their_sum():
    calc = quotes.compute(snap(), quote(("de", "0.12"), ("fr", "0.11"), ("ja", "0.2"), discount="75"))
    assert [line["code"] for line in calc["lines"]] == ["de", "fr", "ja"]
    assert [line["total"] for line in calc["lines"]] == [D("126.00"), D("115.50"), D("210.00")]
    assert calc["total"] == sum(line["total"] for line in calc["lines"]) == D("451.50")


def test_text_that_differs_only_by_numbers_is_new_unless_the_owner_says_it_repeats():
    as_new = quotes.compute(snap(new=1000, repeated=200, near=100), quote(("de", "0.10"), discount="100"))
    as_repeated = quotes.compute(snap(new=1000, repeated=200, near=100),
                                 quote(("de", "0.10"), discount="100", include_near=True))
    assert (as_new["new_words"], as_new["repeated_words"], as_new["total"]) == (1100, 200, D("110.00"))
    assert (as_repeated["new_words"], as_repeated["repeated_words"], as_repeated["total"]) == (1000, 300, D("100.00"))


def test_no_amount_is_ever_a_float():
    calc = quotes.compute(snap(), quote(("de", "0.1"), discount="12.5", minimum="1"))

    def walk(value):
        if isinstance(value, dict):
            return [x for v in value.values() for x in walk(v)]
        if isinstance(value, list):
            return [x for v in value for x in walk(v)]
        return [value]

    assert not [v for v in walk(calc) if isinstance(v, float)]
    assert quotes.figures(snap(), quote(("de", "0.1")))["total"] == "120", "plain strings for an API"


def test_a_count_with_no_repetition_estimate_prices_every_word_as_new():
    from test_projects import page, record

    rec = record("r", "https://x.test", "2026-12-01T10:00:00", [page("https://x.test/", 500)])
    shot = quotes.snapshot_from_run(rec)
    assert (shot["new_words"], shot["repeated_words"], shot["repetition_checked"]) == (500, 0, False)

    rec.repetition = {"words_total": 500, "words_repeated": 120, "words_near": 30}
    shot = quotes.snapshot_from_run(rec)
    assert (shot["new_words"], shot["repeated_words"], shot["near_words"]) == (350, 120, 30)

    rec.repetition = {"words_repeated": 9999, "words_near": 9999}
    shot = quotes.snapshot_from_run(rec)
    assert shot["new_words"] == 0 and shot["repeated_words"] == 500, "never more repeated words than words"


def test_a_project_counts_each_page_and_sentence_once_across_its_sites():
    totals = {"added_up": 900, "same_pages": 150, "repeated_within": 60, "repeated_across": 40, "new_words": 650,
              "pages": 7, "duplicates": 1, "login_walls": 2, "each_page_once": 750}
    shot = quotes.snapshot_from_project({"id": "p", "name": "Acme", "updated_at": "2026-12-01"}, {"totals": totals},
                                        ["a.test", "b.test"])
    assert (shot["words"], shot["new_words"], shot["repeated_words"]) == (750, 650, 100)
    calc = quotes.compute(shot, quote(("de", "0.10"), discount="50"))
    assert calc["total"] == D("70.00"), "650 new at 0.10, 100 repeated at 0.05"


# ------------------------------------------------------------------ the form

class Form(dict):
    """Starlette's FormData, as far as parse_form uses it."""

    def getlist(self, key):
        value = dict.get(self, key, [])
        return value if isinstance(value, list) else [value]

    def get(self, key, default=None):
        value = dict.get(self, key, default)
        if isinstance(value, list):
            return value[0] if value else default
        return value


def test_rates_are_read_the_way_people_type_them():
    data, errors = quotes.parse_form(Form(language=["de", "fr", ""], rate=["0,12", "0.085", ""], currency="eur",
                                          discount="70", minimum="50,00", rate_mode="each"))
    assert errors == {}
    assert data.languages == [{"code": "de", "rate": "0.12"}, {"code": "fr", "rate": "0.085"}]
    assert (data.currency, data.discount, data.minimum) == ("EUR", "70", "50")
    assert quotes.parse_decimal("1.250,50") == D("1250.50") == quotes.parse_decimal("1,250.50")


def test_one_rate_for_every_language():
    data, errors = quotes.parse_form(Form(language=["de", "ja"], rate=["", ""], same_rate="0.1", rate_mode="same",
                                          currency="USD"))
    assert errors == {} and data.same_rate
    assert [l["rate"] for l in data.languages] == ["0.1", "0.1"]


@pytest.mark.parametrize("form, field", [
    (dict(language=[""], rate=[""], currency="USD"), "languages"),
    (dict(language=["de"], rate=["free"], currency="USD"), "rates"),
    (dict(language=["de"], rate=["0"], currency="USD"), "rates"),
    (dict(language=["de"], rate=["0.123456"], currency="USD"), "rates"),
    (dict(language=["de", "de"], rate=["0.1", "0.2"], currency="USD"), "languages"),
    (dict(language=["xx"], rate=["0.1"], currency="USD"), "languages"),
    (dict(language=["de"], rate=["0.1"], currency="USD", discount="101"), "discount"),
    (dict(language=["de"], rate=["0.1"], currency="BTC"), "currency"),
    (dict(language=["de"], rate=["0.1"], currency="USD", minimum="lots"), "minimum"),
    (dict(language=["de"], rate=["0.1"], currency="USD", valid_until="next week"), "valid_until"),
])
def test_what_the_form_refuses(form, field):
    _data, errors = quotes.parse_form(Form(form))
    assert field in errors


def test_the_form_knows_no_price():
    assert QuoteInput().languages == [] and QuoteInput().minimum == "" and QuoteInput().discount == "0"


# ------------------------------------------------------------------ the pages

REPETITION = {"words_total": 840, "words_repeated": 210, "words_near": 0, "segments_total": 90,
              "segments_unique": 70, "top": [], "partial": False, "capped": False}
FIELDS = {"rate_mode": "each", "language": ["de", "fr"], "rate": ["0.10", "0.20"], "currency": "USD",
          "discount": "50", "agency_name": "Lingo & Co", "client_name": "Acme GmbH"}


def make(env, path="/crawl/r/quote", files=None, **fields):
    res = env.client.post(path, data={**FIELDS, **fields}, files=files)
    assert res.status_code == 200, res.text[:400]
    return str(res.url).rstrip("/").split("/")[-1], res


def signed_out(env):
    from app.auth import get_current_user

    env.main.app.dependency_overrides.pop(get_current_user, None)


def png(size=(400, 200), fmt="PNG", color=(10, 120, 60, 255)):
    from PIL import Image

    out = io.BytesIO()
    image = Image.new("RGBA" if fmt in ("PNG", "WEBP") else "RGB", size, color if fmt in ("PNG", "WEBP") else color[:3])
    image.save(out, format=fmt)
    return out.getvalue()


def test_a_finished_report_offers_the_quote_step_to_its_owner(app_env):
    save(app_env, repetition=REPETITION)
    body = app_env.client.get("/crawl/r").text
    assert 'href="/crawl/r/quote"' in body and "Turn this count into a quote" in body
    app_env.client.post("/crawl/r/share", json={"is_public": True})
    assert "/crawl/r/quote" not in app_env.client.get("/share/r").text, "a shared report is not the owner's to quote"


def test_the_form_starts_with_the_count_and_empty_rates(app_env):
    save(app_env, repetition=REPETITION)
    body = app_env.client.get("/crawl/r/quote").text
    assert "840" in body and "630" in body and "210" in body, "words, new words, repeated words"
    assert re.findall(r'name="rate"[^>]*value="([^"]*)"', body) == ["", "", "", ""], "no rate is suggested"
    assert 'name="same_rate"' in body and not re.search(r'name="same_rate"[^>]*value="[^"]', body)
    assert not re.search(r"[$€£¥]\s?\d", body), "and no price anywhere on the page"


def test_a_quote_is_made_and_shows_every_figure(app_env):
    save(app_env, repetition=REPETITION)
    quote_id, res = make(app_env)
    body = res.text
    # 630 new and 210 repeated at half the rate: German 0.10, French 0.20.
    for figure in ("$63.00", "$10.50", "$73.50", "$126.00", "$21.00", "$147.00", "$220.50"):
        assert figure in body, figure
    assert "Lingo &amp; Co" in body and "Acme GmbH" in body and "German" in body and "French" in body
    assert "before tax" in body and "rounded to the smallest unit" in body
    assert "Counted with Website Word Counter" in body
    assert len(quote_id) >= 20, "the id is the share link, so it is long and random"


def test_only_the_owner_reads_changes_or_deletes_a_quote(app_env):
    save(app_env, repetition=REPETITION)
    quote_id, _ = make(app_env)
    app_env.current["user"] = app_env.other
    assert app_env.client.get("/crawl/r/quote").status_code == 404
    assert app_env.client.post("/crawl/r/quote", data=FIELDS).status_code == 404
    assert app_env.client.get(f"/quotes/{quote_id}").status_code == 404
    assert app_env.client.get(f"/quotes/{quote_id}/edit").status_code == 404
    assert app_env.client.post(f"/quotes/{quote_id}/edit", data=FIELDS).status_code == 404
    assert app_env.client.post(f"/quotes/{quote_id}/share", json={"is_public": True}).status_code == 404
    assert app_env.client.request("DELETE", f"/quotes/{quote_id}").status_code == 404
    assert quote_id not in app_env.client.get("/quotes").text
    assert run(app_env.db.get_quote(quote_id)) is not None and not run(app_env.db.get_quote(quote_id))["is_public"]


def test_a_guest_is_shown_the_step_and_asked_to_sign_in(app_env):
    from app.auth import get_viewer

    guest, _ = run(app_env.db.get_or_create_user("guest:abc", "", "Guest", None))
    save(app_env, run_id="g", user_id=guest.id, repetition=REPETITION)
    app_env.main.app.dependency_overrides[get_viewer] = lambda: guest
    body = app_env.client.get("/crawl/g/quote").text
    assert "sign in first" in body and "/auth/login?next=%2Fcrawl%2Fg%2Fquote" in body
    assert 'id="quote-form"' not in body, "the form needs an owner"
    assert 'href="/crawl/g/quote"' in app_env.client.get("/crawl/g").text, "and the report still shows the step"
    # Someone else's count is not theirs to look at.
    save(app_env, run_id="mine", repetition=REPETITION)
    assert app_env.client.get("/crawl/mine/quote", follow_redirects=False).status_code == 303


def test_the_share_link_shows_the_quote_and_its_report_and_nothing_else(app_env):
    save(app_env, repetition=REPETITION)
    save(app_env, run_id="private", repetition=REPETITION)
    quote_id, _ = make(app_env)
    other_id, _ = make(app_env, path="/crawl/private/quote")
    assert app_env.client.get(f"/quotes/share/{quote_id}").status_code == 404, "private until its owner shares it"

    shared = app_env.client.post(f"/quotes/{quote_id}/share", json={"is_public": True}).json()
    assert shared["is_public"] and shared["share_url"].endswith(f"/quotes/share/{quote_id}")
    assert run(app_env.db.get_run("r")).is_public, "the report it names opens with it"
    assert not run(app_env.db.get_run("private")).is_public

    signed_out(app_env)
    page = app_env.client.get(f"/quotes/share/{quote_id}")
    assert page.status_code == 200 and "$220.50" in page.text
    assert 'href="/share/r"' in page.text
    for owner_only in ("Edit", "quote-share-btn", "Delete the quote", "o@x.c", 'class="topbar"'):
        assert owner_only not in page.text, owner_only
    assert app_env.client.get(f"/quotes/share/{other_id}").status_code == 404
    assert app_env.client.get("/share/private").status_code == 404


def test_turning_the_link_off_closes_it(app_env):
    save(app_env, repetition=REPETITION)
    quote_id, _ = make(app_env)
    app_env.client.post(f"/quotes/{quote_id}/share", json={"is_public": True})
    assert app_env.client.post(f"/quotes/{quote_id}/share", json={"is_public": False}).json()["is_public"] is False
    signed_out(app_env)
    assert app_env.client.get(f"/quotes/share/{quote_id}").status_code == 404


def test_the_owner_edits_a_quote_and_the_next_one_starts_from_its_rates(app_env):
    save(app_env, repetition=REPETITION)
    save(app_env, run_id="second", repetition=REPETITION)
    quote_id, _ = make(app_env)
    edit = app_env.client.get(f"/quotes/{quote_id}/edit").text
    assert 'value="0.1"' in edit and 'value="Lingo &amp; Co"' in edit and "Acme GmbH" in edit

    res = app_env.client.post(f"/quotes/{quote_id}/edit", data={**FIELDS, "language": ["ja"], "rate": ["1"], "discount": "0"})
    assert str(res.url).endswith(f"/quotes/{quote_id}") and "$840.00" in res.text and "Japanese" in res.text

    fresh = app_env.client.get("/crawl/second/quote").text
    assert 'value="Lingo &amp; Co"' in fresh, "the rate card: name, rates and currency come back"
    assert re.search(r'<option value="ja" selected>', fresh) and 'name="rate"' in fresh and 'value="1"' in fresh
    assert "Acme GmbH" not in fresh, "but not the last client"
    assert quote_id in app_env.client.get("/quotes").text


def test_a_quote_goes_with_its_count(app_env):
    save(app_env, repetition=REPETITION)
    quote_id, _ = make(app_env)
    assert app_env.client.request("DELETE", "/crawl/r").status_code == 200
    assert run(app_env.db.get_quote(quote_id)) is None

    save(app_env, run_id="again", repetition=REPETITION)
    other_id, _ = make(app_env, path="/crawl/again/quote")
    assert app_env.client.request("DELETE", f"/quotes/{other_id}").json() == {"deleted": True}
    assert app_env.client.get(f"/quotes/{other_id}").status_code == 404


def test_a_count_that_has_not_finished_cannot_be_quoted(app_env):
    save(app_env, run_id="half", status="cancelled")
    assert "has not finished" in app_env.client.get("/crawl/half/quote").text
    assert app_env.client.post("/crawl/half/quote", data=FIELDS).status_code == 409
    assert "/crawl/half/quote" not in app_env.client.get("/crawl/half").text


def test_a_form_with_a_mistake_comes_back_with_what_was_typed(app_env):
    save(app_env, repetition=REPETITION)
    res = app_env.client.post("/crawl/r/quote", data={**FIELDS, "rate": ["0.10", "cheap"]})
    assert res.status_code == 422
    assert "Enter a rate per word for each language" in res.text and 'value="Lingo &amp; Co"' in res.text
    assert run(app_env.db.list_quotes(1)) == []


def test_a_project_of_several_sites_is_quoted_as_one(app_env):
    _save(app_env, "live", LIVE)
    _save(app_env, "stg", STAGING)
    project_id = _project(app_env, run_ids=["live", "stg"])
    assert f'href="/projects/{project_id}/quote"' in app_env.client.get(f"/projects/{project_id}").text
    form = app_env.client.get(f"/projects/{project_id}/quote").text
    assert "Acme" in form and "400" in form

    quote_id, res = make(app_env, path=f"/projects/{project_id}/quote", language=["de"], rate=["0.10"], discount="0")
    assert "$40.00" in res.text, "400 words, each page once across the two sites"
    assert "www.resort.test" in res.text and "stg.resort.test" in res.text
    app_env.client.post(f"/quotes/{quote_id}/share", json={"is_public": True})
    assert run(app_env.db.get_project(project_id))["is_public"]
    app_env.current["user"] = app_env.other
    assert app_env.client.get(f"/projects/{project_id}/quote").status_code == 404


def test_a_day_has_a_limit(app_env, monkeypatch):
    monkeypatch.setattr(quotes, "QUOTES_PER_DAY", 1)
    save(app_env, repetition=REPETITION)
    make(app_env)
    res = app_env.client.post("/crawl/r/quote", data=FIELDS)
    assert res.status_code == 429 and "Try again tomorrow" in res.text


# ------------------------------------------------------------------ the logo

def test_a_logo_is_drawn_again_as_a_small_png(app_env):
    save(app_env, repetition=REPETITION)
    original = png(size=(1600, 400))
    quote_id, res = make(app_env, files={"logo": ("logo.png", original, "image/png")})
    assert f"/quotes/{quote_id}/logo.png" in res.text
    logo = app_env.client.get(f"/quotes/{quote_id}/logo.png")
    assert logo.status_code == 200 and logo.headers["content-type"] == "image/png"
    assert logo.headers["x-content-type-options"] == "nosniff"
    from PIL import Image

    image = Image.open(io.BytesIO(logo.content))
    assert image.format == "PNG" and image.size == (640, 160), "resized to fit, never the bytes that were sent"
    assert logo.content != original
    assert app_env.client.get("/account/quote-logo.png").status_code == 200, "kept on the rate card"


def test_a_jpeg_or_webp_logo_is_fine_too(app_env):
    save(app_env, repetition=REPETITION)
    for fmt, mime in (("JPEG", "image/jpeg"), ("WEBP", "image/webp")):
        quote_id, _ = make(app_env, files={"logo": (f"logo.{fmt.lower()}", png(fmt=fmt), mime)})
        assert app_env.client.get(f"/quotes/{quote_id}/logo.png").headers["content-type"] == "image/png"


@pytest.mark.parametrize("name, payload, mime", [
    ("logo.png", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "image/png"),
    ("logo.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml"),
    ("logo.png", b"not an image at all", "image/png"),
    ("logo.gif", "gif", "image/gif"),
    ("logo.png", "huge", "image/png"),
    ("logo.png", "bomb", "image/png"),
])
def test_what_a_logo_may_not_be(app_env, name, payload, mime):
    if payload == "gif":
        payload = png(fmt="GIF", color=(1, 2, 3))
    elif payload == "huge":
        payload = b"\x89PNG\r\n\x1a\n" + b"0" * (quotes.LOGO_MAX_BYTES + 10)
    elif payload == "bomb":
        payload = png(size=(4000, 2000))
    save(app_env, repetition=REPETITION)
    res = app_env.client.post("/crawl/r/quote", data=FIELDS, files={"logo": (name, payload, mime)})
    assert res.status_code == 422 and "The logo" in res.text
    assert run(app_env.db.list_quotes(1)) == [] and not list(quotes.LOGO_DIR.glob("*")) if quotes.LOGO_DIR.exists() else True


def test_an_oversized_form_is_refused_before_it_is_read(app_env):
    save(app_env, repetition=REPETITION)
    blob = b"\x89PNG\r\n\x1a\n" + b"0" * (quotes.MAX_FORM_BYTES + 1000)
    res = app_env.client.post("/crawl/r/quote", data=FIELDS, files={"logo": ("logo.png", blob, "image/png")})
    assert res.status_code == 413 and "The logo is too large" in res.text
    assert 'id="quote-form"' in res.text, "and the form is there to try again"
    assert run(app_env.db.list_quotes(1)) == []


def test_a_logo_follows_its_quotes_access(app_env):
    save(app_env, repetition=REPETITION)
    quote_id, _ = make(app_env, files={"logo": ("logo.png", png(), "image/png")})
    app_env.current["user"] = app_env.other
    assert app_env.client.get(f"/quotes/{quote_id}/logo.png").status_code == 404
    assert app_env.client.get("/account/quote-logo.png").status_code == 404, "their own rate card has none"
    app_env.current["user"] = app_env.owner
    app_env.client.post(f"/quotes/{quote_id}/share", json={"is_public": True})
    signed_out(app_env)
    assert app_env.client.get(f"/quotes/{quote_id}/logo.png").status_code == 200


def test_a_logo_name_cannot_leave_its_folder(tmp_path):
    for name in ("../t.db", "..%2Ft.db", "/etc/passwd", "a.png", "x" * 30 + ".svg", ""):
        assert quotes.logo_path(name) is None
    quotes.LOGO_DIR.mkdir(parents=True)
    kept = quotes.save_logo(png())
    orphan = quotes.save_logo(png())
    assert quotes.logo_path(kept) is not None
    assert quotes.sweep_logos({kept}) == 1 and quotes.logo_path(orphan) is None and quotes.logo_path(kept)


def test_removing_and_replacing_a_logo_leaves_no_file_behind(app_env):
    save(app_env, repetition=REPETITION)
    quote_id, _ = make(app_env, files={"logo": ("logo.png", png(), "image/png")})
    assert len(list(quotes.LOGO_DIR.glob("*.png"))) == 1
    app_env.client.post(f"/quotes/{quote_id}/edit", data=FIELDS, files={"logo": ("new.png", png(color=(200, 0, 0, 255)), "image/png")})
    assert len(list(quotes.LOGO_DIR.glob("*.png"))) == 1, "the old file went when the new one came"
    app_env.client.post(f"/quotes/{quote_id}/edit", data={**FIELDS, "remove_logo": "1"})
    assert list(quotes.LOGO_DIR.glob("*.png")) == []
    assert app_env.client.get(f"/quotes/{quote_id}/logo.png").status_code == 404


# ------------------------------------------------------------------ the third front door

def test_the_quote_door_is_closed_until_a_hostname_is_set(app_env):
    surfaces = app_env.surfaces
    assert surfaces.QUOTE not in surfaces.SURFACES and surfaces.QUOTE_HOST == ""
    assert surfaces.for_host("quote.wxrks.com") is surfaces.COUNTER
    assert surfaces.for_key("quote") is surfaces.COUNTER


def test_the_quote_door_has_its_own_front_page_and_names_no_price(app_env, monkeypatch):
    import dataclasses

    surfaces = app_env.surfaces
    door = dataclasses.replace(surfaces.QUOTE, host="quote.test")
    monkeypatch.setitem(surfaces._BY_HOST, "quote.test", door)
    signed_out(app_env)
    page = app_env.client.get("/", headers={"host": "quote.test"})
    assert page.status_code == 200
    assert "Website Translation Quote" in page.text and "translation quote your client can check" in page.text
    assert "Count the site" in page.text and "Add your rates" in page.text
    assert not re.search(r"[$€£¥]\s?\d|\d\s?(?:USD|EUR)\b", page.text), "the rates are the visitor's own"
    assert "Website Translation Quote" not in app_env.client.get("/", headers={"host": surfaces.COUNTER.host}).text
