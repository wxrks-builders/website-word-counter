"""The front page as a search result.

People who want this tool search for a "website word counter". A "word
counter" on its own is the box you paste an essay into, so the product is named
Website Word Counter. These tests hold the page to saying what it is in the
words people search for, in English and in each language's own words, without
costing a translated page its translation.
"""

import json
import re

import pytest

from app import i18n, seo, surfaces


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "s.db"))
    monkeypatch.setenv("MARKDOWN_DIR", str(tmp_path / "markdown"))
    import importlib

    import app.db as db
    import app.main as main
    importlib.reload(db)
    importlib.reload(main)
    from fastapi.testclient import TestClient

    with TestClient(main.app) as test_client:
        test_client.headers["host"] = surfaces.COUNTER.host
        yield test_client


def _title(html: str) -> str:
    return re.search(r"<title>(.*?)</title>", html, re.S).group(1)


def _description(html: str) -> str:
    return re.search(r'<meta name="description" content="([^"]*)"', html).group(1)


def _h1(html: str) -> str:
    return re.sub(r"<[^>]+>", "", re.search(r"<h1>(.*?)</h1>", html, re.S).group(1))


def _structured(html: str) -> dict:
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert block, "the front page carries no structured data"
    return json.loads(block.group(1))


def _only(lang_strings: dict[str, str]):
    """A catalogue that knows `lang_strings` and nothing else, the state a
    language is in between an English rewording and its translation."""
    return lambda message: lang_strings.get(message, message)


class TestTheTitleSaysWhatPeopleSearchFor:
    def test_it_leads_with_the_search_phrase(self, client):
        title = _title(client.get("/").text)
        assert title.startswith("Website Word Counter"), title
        assert "Count every word on a website" in title

    def test_it_fits_a_search_result(self, client):
        """Google cuts a title at roughly 60 characters."""
        assert len(_title(client.get("/").text)) <= 60

    def test_the_description_starts_with_what_the_tool_is(self, client):
        description = _description(client.get("/").text)
        assert description.startswith("Free website word counter"), description
        assert len(description) <= 160, len(description)

    def test_shared_links_carry_the_same_words(self, client):
        html = client.get("/").text
        og_title = re.search(r'<meta property="og:title" content="([^"]*)"', html).group(1)
        assert og_title.startswith("Website Word Counter")

    def test_the_page_itself_says_the_phrase(self, client):
        """A title the page never repeats is a promise the page doesn't keep."""
        body = client.get("/").text.split("</head>", 1)[1].lower()
        assert "website word counter" in body
        assert "count the words on a website" in body

    def test_the_headline_names_the_tool(self, client):
        """A heading says what a page is. This one says it first, in a small
        line, and keeps the headline it had."""
        headline = _h1(client.get("/").text)
        assert headline.startswith("Website Word Counter"), headline
        assert "Know how much content" in headline

    def test_every_page_carries_the_same_name(self, client):
        """The name is what people search for, so no page shortens it."""
        title = _title(client.get("/login").text)
        assert "Website Word Counter" in title, title

    def test_the_name_stays_as_written_in_every_language(self):
        """A product name is not translated. What a language types into a
        search box is a separate entry, in that language's own words."""
        for lang in i18n.LANGUAGES:
            assert i18n.gettext_for(lang)(surfaces.COUNTER.name) == "Website Word Counter", lang

    def test_a_published_language_leads_with_its_own_search_phrase(self, client):
        for lang in i18n.published_languages():
            if lang == i18n.DEFAULT_LANG:
                continue
            phrase = i18n.if_translated(lang, surfaces.COUNTER.search_name)
            assert phrase and phrase != "Website Word Counter", lang
            html = client.get(f"/{lang}/").text
            assert _title(html).startswith(phrase), (lang, _title(html))
            assert _h1(html).startswith(phrase), (lang, _h1(html))

    def test_the_markdown_site_says_what_people_search_for_too(self, client):
        """People type "website to markdown", so that is its name, its title
        and the small line over its headline. It carries no structured data."""
        client.headers["host"] = surfaces.MARKDOWN.host
        html = client.get("/").text
        assert _title(html).startswith("Website to Markdown")
        assert _h1(html).startswith("Website to Markdown"), _h1(html)
        assert "Website Word Counter —" not in _title(html)
        assert "application/ld+json" not in html

    def test_the_markdown_name_stays_as_written_in_every_language(self):
        for lang in i18n.LANGUAGES:
            assert i18n.gettext_for(lang)(surfaces.MARKDOWN.name) == "Website to Markdown", lang

    def test_a_published_language_leads_the_markdown_site_with_its_own_phrase(self, client):
        client.headers["host"] = surfaces.MARKDOWN.host
        for lang in i18n.published_languages():
            if lang == i18n.DEFAULT_LANG:
                continue
            phrase = i18n.if_translated(lang, surfaces.MARKDOWN.search_name)
            assert phrase and phrase != "Website to Markdown", lang
            assert "Markdown" in phrase, (lang, phrase)
            html = client.get(f"/{lang}/").text
            assert _title(html).startswith(phrase), (lang, _title(html))
            assert _h1(html).startswith(phrase), (lang, _h1(html))


class TestATranslatedPageKeepsItsTranslation:
    """The new English lines reach each language only when wxrks returns them.
    Until then a translated page must not show English where it had its own
    words a release ago."""

    def test_english_always_gets_the_new_line(self):
        assert i18n.first_translated("en", "new", "old") == "new"

    def test_a_language_without_the_new_line_keeps_the_old_one(self, monkeypatch):
        monkeypatch.setattr(i18n, "gettext_for", lambda lang: _only({"old": "alt"}))
        assert i18n.first_translated("de", "new", "old") == "alt"

    def test_a_language_with_the_new_line_uses_it(self, monkeypatch):
        monkeypatch.setattr(i18n, "gettext_for", lambda lang: _only({"old": "alt", "new": "neu"}))
        assert i18n.first_translated("de", "new", "old") == "neu"

    def test_a_surface_without_a_search_name_falls_back_to_its_name(self):
        assert i18n.first_translated("en", "", "Website to Markdown") == "Website to Markdown"

    def test_a_line_the_page_can_do_without_is_left_out_until_translated(self, monkeypatch):
        """The line over the headline: a gap reads better than English there."""
        monkeypatch.setattr(i18n, "gettext_for", lambda lang: _only({}))
        assert i18n.if_translated("de", "Website Word Counter") == ""
        assert i18n.if_translated("en", "Website Word Counter") == "Website Word Counter"
        assert i18n.if_translated("de", "") == ""

    def test_and_shown_once_the_language_has_it(self, monkeypatch):
        monkeypatch.setattr(
            i18n, "gettext_for", lambda lang: _only({"Website Word Counter": "Website-Wortzähler"})
        )
        assert i18n.if_translated("de", "Website Word Counter") == "Website-Wortzähler"

    def test_words_with_a_context_are_looked_up_with_it(self, monkeypatch):
        """The name and the search phrase are the same words in English. The
        context is what keeps a language's phrase out of its product name."""
        phrase = i18n.NP_("search phrase", "Website Word Counter")
        known = {("search phrase", "Website Word Counter"): "Website-Wortzähler"}
        monkeypatch.setattr(
            i18n, "pgettext_for", lambda lang: lambda context, message: known.get((context, message), message)
        )
        monkeypatch.setattr(i18n, "gettext_for", lambda lang: _only({}))
        assert i18n.if_translated("de", phrase) == "Website-Wortzähler"
        assert i18n.if_translated("de", "Website Word Counter") == ""
        assert i18n.first_translated("de", phrase, "Website Word Counter") == "Website-Wortzähler"

    def test_in_english_the_phrase_is_the_name(self):
        phrase = i18n.NP_("search phrase", "Website Word Counter")
        assert i18n.first_translated("en", phrase, "old") == "Website Word Counter"
        assert i18n.if_translated("en", phrase) == "Website Word Counter"

    def test_a_language_without_the_phrase_falls_back_to_the_name(self, monkeypatch):
        phrase = i18n.NP_("search phrase", "Website Word Counter")
        monkeypatch.setattr(i18n, "pgettext_for", lambda lang: lambda context, message: message)
        monkeypatch.setattr(i18n, "gettext_for", lambda lang: _only({}))
        assert i18n.if_translated("de", phrase) == ""
        assert i18n.first_translated("de", phrase, "Website Word Counter") == "Website Word Counter"

    def test_the_pseudo_locale_counts_as_translated(self):
        """It wraps every string, which is what makes unextracted text show."""
        assert i18n.is_translated(i18n.PSEUDO_LANG, "anything")

    def test_an_untranslated_card_is_left_out_not_shown_in_english(self, monkeypatch):
        _icon, old_question, old_answer, _surface = seo.FAQ[1]
        monkeypatch.setattr(
            i18n, "gettext_for", lambda lang: _only({old_question: "Frage", old_answer: "Antwort"})
        )
        assert seo.faq("de") == [(seo.FAQ[1][0], "Frage", "Antwort")]

    def test_english_shows_every_card(self):
        assert len(seo.faq("en")) == len(seo.FAQ)

    def test_the_markdown_site_asks_nothing_about_counting_words(self, client):
        """How a crawl behaves is the same on both sites. What a word counter
        costs is not the Markdown site's question."""
        assert [question for _icon, question, _answer in seo.faq("en", "markdown")] == [
            "Why does a crawl take a while?", "What if the site blocks bots?",
        ]
        client.headers["host"] = surfaces.MARKDOWN.host
        # The counter's name may still appear there, as the other product.
        page = client.get("/").text
        assert "Is the website word counter free?" not in page
        assert "How do I count the words on a website?" not in page

    def test_no_language_drops_below_the_publishing_line(self):
        """Six new strings must not unpublish a language that was live."""
        for lang in i18n.LANGUAGES:
            if lang != i18n.DEFAULT_LANG and i18n.coverage(lang) > 0:
                assert i18n.coverage(lang) >= i18n.PUBLISH_AT, lang


class TestStructuredData:
    def test_it_describes_a_free_web_application(self, client):
        graph = {node["@type"]: node for node in _structured(client.get("/").text)["@graph"]}
        app = graph["WebApplication"]
        assert app["name"] == "Website Word Counter"
        # In English the name is the search phrase, so there is no second name.
        assert "alternateName" not in app
        assert app["url"] == surfaces.COUNTER.url("/")
        assert app["offers"]["price"] == "0" and app["isAccessibleForFree"] is True
        assert app["publisher"]["name"] == "wxrks"

    def test_its_questions_are_the_ones_on_the_page(self, client):
        """Structured data that says more than the page does is what search
        engines penalise, so both come from one list."""
        html = client.get("/").text
        faq = next(n for n in _structured(html)["@graph"] if n["@type"] == "FAQPage")
        asked = [entry["name"] for entry in faq["mainEntity"]]
        assert asked == [question for _icon, question, _answer in seo.faq("en")]
        body = html.split("</head>", 1)[1]
        for entry in faq["mainEntity"]:
            assert entry["name"] in body, entry["name"]
            assert entry["acceptedAnswer"]["text"].split(".")[0] in body

    def test_it_cannot_break_out_of_its_script_tag(self):
        """A translation containing </script> would end the block early."""
        from app.templates import templates

        hostile = {"name": "</script><script>alert(1)</script>"}
        rendered = templates.env.from_string("{{ data | tojson }}").render(data=hostile)
        assert "</script>" not in rendered

    def test_a_language_names_itself(self):
        data = seo.structured_data(surfaces.COUNTER, "de", surfaces.COUNTER.url("/de/"), seo.faq("de"))
        assert data["@graph"][0]["inLanguage"] == "de-DE"
        assert data["@graph"][0]["url"].endswith("/de/")

    def test_a_language_adds_its_search_phrase_beside_the_name(self):
        """The name is the same everywhere; the words people search with are
        the language's own, given as a second name."""
        app = seo.structured_data(surfaces.COUNTER, "de", surfaces.COUNTER.url("/de/"), [])["@graph"][0]
        assert app["name"] == "Website Word Counter"
        if i18n.coverage("de") > 0:
            assert app["alternateName"] not in ("", "Website Word Counter")
