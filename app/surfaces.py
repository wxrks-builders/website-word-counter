"""Product identities served from one app, selected by the request's Host header.

The word counter and the Markdown extractor are marketed as two products, but
they are one crawl: Markdown is a flag on it, and a page's Markdown is only ever
saved after that page's words have been counted (see _capture_markdown in
crawler.py). Splitting them into two deployments would duplicate the crawler for
a boolean, and two instances can't share this app's state — job progress lives
in process memory, and the startup orphan sweep would delete the other
instance's saved Markdown.

So both hostnames hit the same service and the same account. A surface only
changes what the visitor is told and what the form defaults to; everything
behind it is shared, which is the point — someone who arrives for Markdown and
signs in still sees their history, and can be shown the other half.

Each surface also answers on its old hostnames (the wxrks.app ones, before the
move to wxrks.com), so a link, bookmark or connected assistant from before keeps
working. Once the new hostnames are live, REDIRECT_OLD_HOSTS=true sends people
there with a 301; until then the old ones are simply served — turning redirects
on before DNS exists would send every visitor to a hostname that doesn't resolve.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from app.i18n import N_, NP_


@dataclass(frozen=True)
class Surface:
    key: str
    host: str
    name: str
    tagline: str
    # Landing page
    headline: str
    lede: str
    points: list[tuple[str, str]]
    demo_label: str
    # Social + search
    description: str
    og_image: str
    default_capture_markdown: bool = False
    demo_run_id: str = field(default="")
    # Hostnames this surface used to live on. Requests there are still this
    # surface's; see moved_from() for when they're redirected instead.
    old_hosts: tuple[str, ...] = ()
    # What people type into a search box when they want this, in each
    # language's own words. Leads the front page's title and sits over its
    # headline. In English that is the product's name, so only its translations
    # differ from the name; empty means the name above already says it.
    search_name: str | tuple[str, str] = ""
    # The front page's description in search results; empty means the
    # description above.
    search_description: str = ""
    # The front page's button, where it is not one of the two written into
    # the template; empty means the template's own.
    start_label: str = ""

    @property
    def origin(self) -> str:
        return f"https://{self.host}"

    def url(self, path: str = "/") -> str:
        return f"{self.origin}/{path.lstrip('/')}"


def _hosts(name: str, default: str) -> tuple[str, ...]:
    raw = os.environ.get(name, default)
    return tuple(h.strip().lower() for h in raw.split(",") if h.strip())


COUNTER = Surface(
    key="counter",
    host=os.environ.get("COUNTER_HOST", "wordcount.wxrks.com"),
    # Translators: the product's name, in titles and running text (the logo
    # keeps it as written). Keep it as written; translate it only where your
    # market knows the product by a translated name.
    name=N_("Website Word Counter"),
    # Translators: shown after the product name in page titles
    # ("Website Word Counter — Count every word on a website") and on the
    # sign-in page.
    tagline=N_("Count every word on a website"),
    headline=N_("Nobody knows how many words are on their website."),
    lede=N_(
        "Not the marketing lead, not the person who built it, and not the agency about to "
        "quote you for translating it. Point this at a URL and find out — page by page, "
        "folder by folder."
    ),
    points=[
        (
            N_("Built for translation quotes"),
            N_(
                "Translation is priced per word, so the first question is one most site owners "
            "can only guess at. Guessing wrong by a factor of three is a budget that runs "
            "out halfway through."
            ),
        ),
        (
            N_("It counts what a translator is handed"),
            # Translators: write the numbers the way your language does.
            N_(
                "Navigation, footers, sidebars and forms are stripped before counting, so a "
            "500-page site doesn't inflate by the same menu repeated 500 times."
            ),
        ),
        (
            N_("It sees pages the way a reader does"),
            N_(
                "Every page is rendered in a real browser, so content built by JavaScript is "
            "counted. Tools that only fetch HTML report a fraction of the truth."
            ),
        ),
        (
            N_("Broken down where it's useful"),
            N_(
                "Totals per folder and per page, your longest pages ranked, and a CSV of every "
            "URL — so a quote turns into a plan you can phase."
            ),
        ),
    ],
    demo_label=N_("See a real report"),
    description=N_(
        "Crawl any website and count every word — per page, per folder, in total. Built for "
        "sizing translation projects, with CSV export and a shareable report."
    ),
    # ?v= changes with the image, so social networks fetch it again instead of
    # showing their cached copy (they cache by URL).
    og_image="/static/brand/og-counter.png?v=3",
    default_capture_markdown=False,
    demo_run_id=os.environ.get("COUNTER_DEMO_RUN_ID", ""),
    old_hosts=_hosts("COUNTER_OLD_HOSTS", "wordcount.wxrks.app,wordcounter.wxrks.app"),
    # "Word counter" alone is the box you paste an essay into. People looking
    # for this type "website word counter" or "website word count", which is
    # why the product is named that. Other languages keep the name as written
    # and say the search phrase in their own words, so the phrase has its own
    # entry in the catalogue, apart from the name.
    # Translators: not the product's name here, but what people in your
    # language type into a search box when they want a tool like this. Shown
    # first in the front page's title and as a small line over its headline.
    search_name=NP_("search phrase", "Website Word Counter"),
    # Translators: the front page's description in search results. Keep it
    # under about 155 characters, and start with what the tool is.
    search_description=N_(
        "Free website word counter. Count every word on any site, by page, by folder and in "
        "total. Built to size translation projects, with CSV export."
    ),
)


MARKDOWN = Surface(
    key="markdown",
    host=os.environ.get("MARKDOWN_HOST", "markdown.wxrks.com"),
    # Translators: the name of the companion product. Keep it as written;
    # translate it only where your market knows the product by a translated
    # name. Markdown is a file format and stays as written.
    name=N_("Website to Markdown"),
    tagline=N_("Turn any website into clean Markdown"),
    headline=N_("Your website, as clean text a language model can actually read."),
    lede=N_(
        "Point this at a URL and get every page back as Markdown, in one ZIP — main content "
        "only, no navigation, no cookie banners, no markup burning tokens without carrying "
        "meaning."
    ),
    points=[
        (
            N_("Main content, not the whole page"),
            N_(
                "Each page runs through a content filter that drops navigation and repeated "
            "chrome. That's the difference between a corpus you can search and one where "
            "every document matches the phrase “Book Now”."
            ),
        ),
        (
            N_("One file per page, provenance intact"),
            N_(
                "Every file opens with the URL it came from, so nothing loses its source on the "
            "way into a retrieval pipeline."
            ),
        ),
        (
            N_("The token arithmetic is the argument"),
            # Translators: write the numbers the way your language does
            # (662.000 in German, 662 000 in French). "Tokens" are the units a
            # language model reads.
            N_(
                "English runs near 1.3 tokens per word. A 662,000-word site is about 880,000 "
            "tokens of clean text — as raw HTML it would be several times that, nearly all "
            "of it markup."
            ),
        ),
        (
            N_("Ready for whatever comes next"),
            N_(
                "Ground a support assistant in your own answers, audit content at a scale nobody "
            "can read, brief translators with real terminology, or move platforms without "
            "losing the writing."
            ),
        ),
    ],
    demo_label=N_("See what comes out"),
    description=N_(
        "Crawl any website and export every page as clean Markdown in a single ZIP. Main "
        "content only — ready to feed a language model, a RAG pipeline or a CMS migration."
    ),
    og_image="/static/brand/og-markdown.png?v=3",
    default_capture_markdown=True,
    demo_run_id=os.environ.get("MARKDOWN_DEMO_RUN_ID", ""),
    old_hosts=_hosts("MARKDOWN_OLD_HOSTS", "markdown.wxrks.app"),
    # People looking for this type "website to markdown", which is why the
    # product is named that. As with the counter, other languages keep the name
    # as written and say the search phrase in their own words.
    # Translators: not the product's name here, but what people in your
    # language type into a search box when they want to turn a website into
    # Markdown. Shown first in the front page's title and as a small line over
    # its headline. Markdown stays as written.
    search_name=NP_("search phrase", "Website to Markdown"),
)


# Website Translation Quote: the same count, with the owner's rates on top
# (app/quotes.py). A third front door for people who arrive wanting a quote,
# not a count. It answers only on QUOTE_HOST, which is unset by default: until
# someone sets it nothing here is reachable by hostname, and the quote step is
# still on every finished report on the other two.
#
# Its text is plain strings, not N_(): version one is in English, and these stay
# out of the catalogue until they are translated (LOCALIZATION.md). The
# templates read them through _() like the others, which hands English back.
QUOTE_HOST = os.environ.get("QUOTE_HOST", "").strip().lower()

QUOTE = Surface(
    key="quote",
    host=QUOTE_HOST,
    name="Website Translation Quote",
    tagline="Quote a website translation from its word count",
    headline="Turn a website into a translation quote your client can check.",
    lede=(
        "Enter the site’s address. Every page is counted, repeated text is found, and you add "
        "your rates. You get a quote with your name and logo, to send as a link or a PDF."
    ),
    points=[
        (
            "The whole site, counted",
            "Every linked page is opened in a real browser and counted once. Menus, footers and "
            "duplicate pages stay out of the total.",
        ),
        (
            "Pages behind a sign-in too",
            "Give the count a sign-in for a member area or a staging site, and those pages are "
            "counted with the rest.",
        ),
        (
            "Repeated text gets its own rate",
            "The count finds sentences that appear on more than one page. You set the discount, "
            "and the quote shows new words and repeated words on separate lines.",
        ),
        (
            "Your name on it",
            "Add your logo, your rate per word for each language and a minimum fee. Your rates are "
            "saved for the next quote.",
        ),
    ],
    demo_label="See a real report",
    description=(
        "Count every word on a website and turn the count into a translation quote, with your "
        "rate per word, a discount for repeated text and your logo. Send it as a link or a PDF."
    ),
    og_image="/static/brand/og-quote.png?v=1",
    default_capture_markdown=False,
    demo_run_id=os.environ.get("QUOTE_DEMO_RUN_ID", ""),
    search_name="Website translation quote",
    search_description=(
        "Free website translation quote tool. Count every word on a site, set your rate per word "
        "and a discount for repeated text, and send a quote with your logo."
    ),
    start_label="Count the site",
)


SURFACES = (COUNTER, MARKDOWN) + ((QUOTE,) if QUOTE_HOST else ())
DEFAULT = COUNTER

# Old hostnames first, so a surface's current host always wins: while the
# deploy still sets COUNTER_HOST to an old name, that name is simply current.
_OLD = {old: s for s in SURFACES for old in s.old_hosts}
_BY_HOST = {**_OLD, **{s.host.lower(): s for s in SURFACES}}

REDIRECT_OLD_HOSTS = os.environ.get("REDIRECT_OLD_HOSTS", "false").strip().lower() in ("1", "true", "yes", "on")


def _bare(host: str | None) -> str:
    # Host carries the port in development (localhost:8000).
    return (host or "").split(":")[0].strip().lower()


def for_host(host: str | None) -> Surface:
    """The surface a request belongs to.

    Falls back to the default rather than erroring: local development, Render's
    own *.onrender.com hostname and health checks all arrive on hosts nobody
    configured, and none of them should 500.
    """
    if not host:
        return DEFAULT
    return _BY_HOST.get(_bare(host), DEFAULT)


def moved_from(host: str | None) -> Surface | None:
    """The surface a request should be redirected to, when it arrived on one of
    that surface's old hostnames and redirects are on. None otherwise —
    including for a surface's current host, even if it's also listed as old."""
    if not REDIRECT_OLD_HOSTS:
        return None
    bare = _bare(host)
    surface = _OLD.get(bare)
    if surface is None or bare == surface.host.lower():
        return None
    return surface


def for_key(key: str | None) -> Surface:
    """Used where only a stored key is available — a crawl-finished email is sent
    from a background task with no request to read a host from."""
    for surface in SURFACES:
        if surface.key == key:
            return surface
    return DEFAULT
