"""What the front page says to people who arrive from a search.

Two things live here. The cards under "Questions people ask", so the same
questions are on the page and in its structured data without being written
twice. And that structured data: what the tool is, that it is free to use, and
the questions with their answers, in the form search engines read.

The page's title and description for searchers are on the surface
(`search_name`, `search_description` in app/surfaces.py), next to the name and
tagline they sit beside.
"""

from __future__ import annotations

from app import i18n
from app.i18n import N_

# (icon, question, answer, surface), in the order the cards are shown. The
# surface is the one product a card is about, or None for both: how a crawl
# behaves is the same on either hostname, but a question about counting words
# has no business on the Markdown site.
#
# The first and last are written the way people type the question into a search
# box: nobody searches for "word counter" and means this, they search for a
# website word counter.
FAQ: tuple[tuple[str, str, str, str | None], ...] = (
    (
        "globe",
        N_("How do I count the words on a website?"),
        N_(
            "Enter the site’s address above and start the count. Website Word Counter opens "
            "every page it can reach, counts the words on each one, and gives you the website’s "
            "word count in total, by folder and by page. Menus and footers are left out, "
            "and each page is counted once."
        ),
        "counter",
    ),
    (
        "timer",
        N_("Why does a crawl take a while?"),
        N_(
            "Each page is opened in a real browser and counted only once it has finished "
            "loading — usually a second or two more per page. Tools that read a page the "
            "moment it appears finish sooner, but miss text that loads afterwards; on some "
            "sites that’s whole sections. You don’t have to wait: if you’re signed in, "
            "you’ll get an email when the crawl finishes."
        ),
        None,
    ),
    (
        "shield-alert",
        N_("What if the site blocks bots?"),
        N_(
            "Some sites use bot protection such as Cloudflare or Akamai. Pages it blocks "
            "are listed separately, never counted as empty, so you can see the total is "
            "incomplete. If it’s your site, a staging copy often works best — including one "
            "behind a browser username-and-password pop-up."
        ),
        None,
    ),
    (
        "check",
        N_("Is the website word counter free?"),
        N_(
            "Yes. It’s free to use, and you can start without signing up. Larger sites ask "
            "you to sign in with Google to finish. Website Word Counter is also open source, "
            "so you can run it on your own server."
        ),
        "counter",
    ),
)

PUBLISHER = {"@type": "Organization", "name": "wxrks", "url": "https://wxrks.com"}


def faq(lang: str, surface_key: str = "counter") -> list[tuple[str, str, str]]:
    """The cards for one product's page in `lang`: (icon, question, answer).

    A card whose question or answer has no translation yet is left out of that
    language, not shown in English between translated ones. English shows all
    of its product's cards.
    """
    _ = i18n.gettext_for(lang)
    return [
        (icon, _(question), _(answer))
        for icon, question, answer, only in FAQ
        if only in (None, surface_key)
        and i18n.is_translated(lang, question)
        and i18n.is_translated(lang, answer)
    ]


def structured_data(surface, lang: str, url: str, cards: list[tuple[str, str, str]]) -> dict:
    """schema.org JSON-LD for the front page at `url`, in the page's language.

    The tool as a WebApplication, with an Offer at zero because it is free to
    use, and the visible cards as a FAQPage. The questions are the ones on the
    page and nothing else: structured data that says more than the page does
    is the kind search engines penalise.
    """
    _ = i18n.gettext_for(lang)
    app = {
        "@type": "WebApplication",
        "@id": surface.url("/") + "#app",
        "name": _(surface.name),
        "url": url,
        "description": i18n.first_translated(lang, surface.search_description, surface.description),
        "applicationCategory": "BusinessApplication",
        "operatingSystem": "Any",
        "isAccessibleForFree": True,
        "inLanguage": i18n.HREFLANG.get(lang, lang),
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        "publisher": PUBLISHER,
    }
    # The search phrase, in a language whose words for it differ from the name.
    alternate_name = i18n.if_translated(lang, surface.search_name)
    if alternate_name and alternate_name != app["name"]:
        app["alternateName"] = alternate_name
    graph: list[dict] = [app]
    if cards:
        graph.append({
            "@type": "FAQPage",
            "@id": url + "#faq",
            "inLanguage": i18n.HREFLANG.get(lang, lang),
            "mainEntity": [
                {"@type": "Question", "name": question, "acceptedAnswer": {"@type": "Answer", "text": answer}}
                for _icon, question, answer in cards
            ],
        })
    return {"@context": "https://schema.org", "@graph": graph}
