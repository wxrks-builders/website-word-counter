"""Website Translation Quote: a finished count turned into a priced quote.

The count already says how many words a site has and how many of them repeat.
A quote adds what only the person quoting knows: the target languages, a rate
per word for each, what repeated text pays, a minimum fee and a currency. The
page that comes out is the one a client reads: the words, each language's
line, the total, and what was counted and what was left out.

Nothing here knows a price. The form ships with empty rates, and the figures
are whatever the owner typed.

Money is never a float. Rates and amounts are Decimal from the form to the
page; every amount shown is rounded to the currency's smallest unit (half
up), and a total is the sum of the rounded amounts above it, so a reader who
adds the lines gets the total.

Version one is in English: its text is written through `_()` in the templates
under app/templates/quote/ and marked `Q_()` here, and both are left out of the
catalogue until they are translated (see LOCALIZATION.md).
"""

from __future__ import annotations

import io
import os
import re
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from babel import Locale, UnknownLocaleError
from babel.numbers import format_currency, get_currency_name, get_currency_precision

from app import i18n
from app.models import RunRecord


def Q_(message: str) -> str:
    """Marks text for the catalogue later. Not one of pybabel's keywords, on
    purpose: renaming it to N_ is what brings these strings into the ten
    languages, once someone is ready to translate them."""
    return message


# ---------- What a quote may hold ----------

# Target languages offered in the form, as BCP 47 tags. Region where the trade
# quotes it separately (Brazil and Portugal, Simplified and Traditional).
TARGET_LANGUAGES: tuple[str, ...] = (
    "ar", "bg", "bn", "ca", "cs", "da", "de", "el", "en-GB", "en-US", "es", "es-419", "es-MX",
    "et", "fa", "fi", "fil", "fr", "fr-CA", "he", "hi", "hr", "hu", "id", "it", "ja", "ko",
    "lt", "lv", "ms", "nb", "nl", "pl", "pt-BR", "pt-PT", "ro", "ru", "sk", "sl", "sr", "sv",
    "sw", "ta", "th", "tr", "uk", "ur", "vi", "zh-Hans", "zh-Hant",
)
CURRENCIES: tuple[str, ...] = (
    "USD", "EUR", "GBP", "CAD", "AUD", "BRL", "MXN", "CHF", "SEK", "NOK", "DKK", "PLN", "CZK",
    "HUF", "JPY", "CNY", "KRW", "INR", "SGD", "HKD", "NZD", "ZAR", "AED", "SAR", "ILS", "TRY",
    "ARS", "CLP", "COP",
)

MAX_LANGUAGES = 30
MAX_RATE = Decimal("1000")
RATE_PLACES = 5
MAX_MINIMUM = Decimal("1000000000")
MAX_NAME = 120
MAX_NOTE = 1000

# The logo: read from an upload only, never from an address.
LOGO_MAX_BYTES = 1_000_000
LOGO_MAX_PIXELS = 4_000_000   # checked from the header, before it is opened in full
LOGO_BOX = (640, 240)         # what it is resized to fit
LOGO_FORMATS = ("PNG", "JPEG", "WEBP")
# The whole form with its logo. Checked from Content-Length before anything is
# read, so an oversized upload is refused without being spooled to disk.
MAX_FORM_BYTES = LOGO_MAX_BYTES + 200_000
LOGO_DIR = Path(os.environ.get("QUOTE_LOGO_DIR")
                or (Path(os.environ.get("DB_PATH", "data/wordcount.db")).parent / "quote-logos"))
_LOGO_NAME = re.compile(r"^[A-Za-z0-9_-]{16,64}\.png$")

# Quotes one account may save or change in a day, and logos it may upload.
QUOTES_PER_DAY = int(os.environ.get("QUOTES_PER_DAY", "200"))


def new_id() -> str:
    """Unguessable: the share link is this id and nothing else."""
    return secrets.token_urlsafe(18)


def language_name(code: str, lang: str = i18n.DEFAULT_LANG) -> str:
    """"Portuguese (Brazil)" for pt-BR, in the reader's language."""
    try:
        name = Locale.parse(code, sep="-").get_display_name(i18n.locale_for(lang))
    except (UnknownLocaleError, ValueError):
        name = None
    name = name or code
    return name[:1].upper() + name[1:]


def language_choices(lang: str = i18n.DEFAULT_LANG) -> list[tuple[str, str]]:
    return sorted(((code, language_name(code, lang)) for code in TARGET_LANGUAGES), key=lambda c: c[1].casefold())


def currency_choices(lang: str = i18n.DEFAULT_LANG) -> list[tuple[str, str]]:
    locale = i18n.locale_for(lang)
    return [(code, get_currency_name(code, locale=locale)) for code in CURRENCIES]


def minor_unit(currency: str) -> Decimal:
    """0.01 for dollars, 1 for yen."""
    return Decimal(1).scaleb(-get_currency_precision(currency))


def round_money(amount: Decimal, currency: str) -> Decimal:
    return amount.quantize(minor_unit(currency), rounding=ROUND_HALF_UP)


def money(amount: Decimal, currency: str, lang: str = i18n.DEFAULT_LANG) -> str:
    """An amount of the quote's currency, written the reader's way."""
    return format_currency(amount, currency, locale=i18n.locale_for(lang))


def rate_text(rate: Decimal, currency: str, lang: str = i18n.DEFAULT_LANG) -> str:
    """A rate per word keeps its own decimals (0.085), never cut to the
    currency's two. Shown to five places at most."""
    locale = i18n.locale_for(lang)
    rate = rate.quantize(Decimal(1).scaleb(-RATE_PLACES), rounding=ROUND_HALF_UP).normalize()
    if -rate.as_tuple().exponent <= get_currency_precision(currency):
        return format_currency(rate, currency, locale=locale)
    return format_currency(rate, currency, locale=locale, currency_digits=False, decimal_quantization=False)


# ---------- The count a quote is made from ----------

def snapshot_from_run(run: RunRecord) -> dict:
    """The figures of one site's count, as the quote keeps them. Words that
    were never checked for repetition are new: a quote must not discount text
    it has not seen repeat."""
    words = max(0, run.total_words)
    repetition = run.repetition or {}
    repeated = min(max(0, int(repetition.get("words_repeated") or 0)), words)
    near = min(max(0, int(repetition.get("words_near") or 0)), words - repeated)
    return {
        "kind": "run",
        "source_id": run.id,
        "title": run.shown_url,
        "sites": [run.shown_url],
        "counted_at": run.created_at,
        "pages": run.page_count,
        "words": words,
        "new_words": words - repeated - near,
        "repeated_words": repeated,
        "near_words": near,
        "repetition_checked": bool(repetition),
        "repetition_partial": bool(repetition.get("partial") or repetition.get("capped")),
        "duplicates": run.duplicate_count,
        "login_blocked": run.login_blocked_count,
        "signed_in": run.signed_in,
        "password_protected": run.password_protected,
        "other_languages": sorted((run.other_languages or {}).keys()),
        "language": run.language,
    }


def snapshot_from_project(project: dict, result: dict, sites: list[str]) -> dict:
    """The same figures for a project: several sites of one client, each page
    and each sentence counted once across them (app/consolidation.py)."""
    totals = result["totals"]
    words = max(0, int(totals.get("each_page_once", totals["added_up"] - totals["same_pages"])))
    new = min(max(0, int(totals["new_words"])), words)
    return {
        "kind": "project",
        "source_id": project["id"],
        "title": project["name"],
        "sites": sites,
        "counted_at": project.get("cached_at") or project.get("updated_at"),
        "pages": int(totals.get("pages") or 0),
        "words": words,
        "new_words": new,
        "repeated_words": words - new,
        "near_words": 0,
        "repetition_checked": True,
        "repetition_partial": bool(totals.get("estimated_words") or totals.get("page_only_words")),
        "duplicates": int(totals.get("duplicates") or 0),
        "login_blocked": int(totals.get("login_walls") or 0),
        "signed_in": False,
        "password_protected": False,
        "other_languages": [],
        "language": None,
    }


# ---------- The form ----------

@dataclass
class QuoteInput:
    languages: list[dict] = field(default_factory=list)   # [{"code": "de", "rate": "0.12"}]
    same_rate: bool = False
    discount: str = "0"            # percent of the rate taken off repeated words
    include_near: bool = False     # text that differs only by numbers pays the repeated rate
    minimum: str = ""              # per language, in the currency; "" for none
    currency: str = "USD"
    valid_until: str = ""          # ISO date
    note: str = ""
    agency_name: str = ""
    client_name: str = ""

    def as_dict(self) -> dict:
        return {
            "languages": self.languages, "same_rate": self.same_rate, "discount": self.discount,
            "include_near": self.include_near, "minimum": self.minimum, "currency": self.currency,
            "valid_until": self.valid_until, "note": self.note, "agency_name": self.agency_name,
            "client_name": self.client_name,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "QuoteInput":
        data = data or {}
        known = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        return cls(**known)

    def rate_card(self) -> dict:
        """What the next quote starts from: everything but this client."""
        card = self.as_dict()
        for name in ("valid_until", "note", "client_name"):
            card.pop(name)
        return card


def parse_decimal(text: str | None) -> Decimal | None:
    """"0.12", "0,12" and "1.250,50" as people type them. None when it is not
    a number; the caller decides whether empty is allowed."""
    raw = (text or "").strip().replace(" ", "").replace(" ", "")
    if not raw or not re.fullmatch(r"[0-9.,]+", raw):
        return None
    if "," in raw and "." in raw:
        # The one that comes last is the decimal mark; the other groups thousands.
        decimal_mark = "," if raw.rfind(",") > raw.rfind(".") else "."
        raw = raw.replace("." if decimal_mark == "," else ",", "").replace(decimal_mark, ".")
    elif "," in raw:
        raw = raw.replace(",", ".")
    if raw.count(".") > 1:
        return None
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def _plain(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


# Errors, by field. English for now, like the rest of the quote step.
E_LANGUAGES = Q_("Choose at least one target language.")
E_TOO_MANY = Q_("A quote holds up to %(n)s languages.")
E_LANGUAGE = Q_("Choose each language from the list.")
E_TWICE = Q_("Each language goes in once.")
E_RATE = Q_("Enter a rate per word for each language, such as 0.12.")
E_RATE_RANGE = Q_("A rate per word is more than 0, with up to five decimals.")
E_DISCOUNT = Q_("The discount is a percentage from 0 to 100.")
E_MINIMUM = Q_("The minimum fee is an amount, such as 50.")
E_CURRENCY = Q_("Choose a currency from the list.")
E_DATE = Q_("Enter the date as year, month and day.")
E_LOGO_SIZE = Q_("The logo is too large. Use an image under 1 MB and 4 megapixels.")
E_LOGO_TYPE = Q_("The logo has to be a PNG, JPEG or WebP image.")
E_LIMIT = Q_("That is a lot of quotes for one day. Try again tomorrow.")


def parse_form(form) -> tuple[QuoteInput, dict[str, str]]:
    """The submitted form as a QuoteInput, and what is wrong with it by field.
    `form` is anything with .get() and .getlist() (Starlette's FormData)."""
    errors: dict[str, str] = {}
    same_rate = form.get("rate_mode") == "same"
    codes = [str(c).strip() for c in form.getlist("language")]
    rates = [str(r) for r in form.getlist("rate")]
    shared = parse_decimal(form.get("same_rate"))

    languages: list[dict] = []
    seen: set[str] = set()
    for index, code in enumerate(codes):
        if not code:
            continue
        if code not in TARGET_LANGUAGES:
            errors["languages"] = E_LANGUAGE
            continue
        if code in seen:
            errors["languages"] = E_TWICE
            continue
        seen.add(code)
        rate = shared if same_rate else parse_decimal(rates[index] if index < len(rates) else "")
        if rate is None:
            errors.setdefault("rates", E_RATE)
            languages.append({"code": code, "rate": ""})
            continue
        if not (Decimal(0) < rate <= MAX_RATE) or -rate.as_tuple().exponent > RATE_PLACES:
            errors.setdefault("rates", E_RATE_RANGE)
        languages.append({"code": code, "rate": _plain(rate)})
    if not languages and "languages" not in errors:
        errors["languages"] = E_LANGUAGES
    if len(languages) > MAX_LANGUAGES:
        errors["languages"] = E_TOO_MANY % {"n": MAX_LANGUAGES}
        languages = languages[:MAX_LANGUAGES]

    discount_text = (form.get("discount") or "").strip()
    discount = parse_decimal(discount_text) if discount_text else Decimal(0)
    if discount is None or not (Decimal(0) <= discount <= Decimal(100)) or -discount.as_tuple().exponent > 2:
        errors["discount"] = E_DISCOUNT
        discount = Decimal(0)

    currency = (form.get("currency") or "").strip().upper()
    if currency not in CURRENCIES:
        errors["currency"] = E_CURRENCY
        currency = CURRENCIES[0]

    minimum_text = (form.get("minimum") or "").strip()
    minimum = ""
    if minimum_text:
        value = parse_decimal(minimum_text)
        if value is None or not (Decimal(0) <= value <= MAX_MINIMUM):
            errors["minimum"] = E_MINIMUM
        else:
            minimum = _plain(round_money(value, currency)) if value else ""

    valid_until = (form.get("valid_until") or "").strip()
    if valid_until:
        try:
            valid_until = date.fromisoformat(valid_until).isoformat()
        except ValueError:
            errors["valid_until"] = E_DATE
            valid_until = ""

    return QuoteInput(
        languages=languages,
        same_rate=same_rate,
        discount=_plain(discount),
        include_near=form.get("include_near") in ("1", "on", "true"),
        minimum=minimum,
        currency=currency,
        valid_until=valid_until,
        note=(form.get("note") or "").strip()[:MAX_NOTE],
        agency_name=(form.get("agency_name") or "").strip()[:MAX_NAME],
        client_name=(form.get("client_name") or "").strip()[:MAX_NAME],
    ), errors


# ---------- The arithmetic ----------

def compute(snapshot: dict, quote: QuoteInput) -> dict:
    """Every figure the quote page shows, as Decimal and int.

    New words pay the rate. Repeated words pay the rate less the discount.
    Text that differs only by numbers is new unless the owner says it repeats.
    Each amount is rounded to the currency's smallest unit, and a line's total
    is the sum of its two rounded amounts, raised to the minimum fee when that
    is higher. The quote's total is the sum of its lines.
    """
    currency = quote.currency
    discount = Decimal(quote.discount or "0")
    pays = (Decimal(100) - discount) / Decimal(100)
    minimum = Decimal(quote.minimum) if quote.minimum else None
    near = int(snapshot.get("near_words") or 0)
    new_words = int(snapshot["new_words"]) + (0 if quote.include_near else near)
    repeated_words = int(snapshot["repeated_words"]) + (near if quote.include_near else 0)

    lines = []
    total = Decimal(0)
    saved = Decimal(0)
    for language in quote.languages:
        rate = Decimal(language["rate"])
        repeated_rate = rate * pays
        new_amount = round_money(rate * new_words, currency)
        repeated_amount = round_money(repeated_rate * repeated_words, currency)
        without_discount = round_money(rate * repeated_words, currency)
        subtotal = new_amount + repeated_amount
        line_total = subtotal
        minimum_applied = minimum is not None and subtotal < minimum
        if minimum_applied:
            line_total = minimum
        total += line_total
        saved += without_discount - repeated_amount
        lines.append({
            "code": language["code"],
            "rate": rate,
            "repeated_rate": repeated_rate,
            "new_amount": new_amount,
            "repeated_amount": repeated_amount,
            "discount_amount": without_discount - repeated_amount,
            "subtotal": subtotal,
            "minimum_applied": minimum_applied,
            "total": line_total,
        })
    return {
        "currency": currency,
        "discount": discount,
        "pays": pays * 100,
        "minimum": minimum,
        "new_words": new_words,
        "repeated_words": repeated_words,
        "words": new_words + repeated_words,
        "lines": lines,
        "total": total,
        "saved": saved,
        "any_minimum": any(line["minimum_applied"] for line in lines),
    }


def figures(snapshot: dict, quote: QuoteInput) -> dict:
    """compute(), with every Decimal as a plain string: what an API hands out."""
    result = compute(snapshot, quote)

    def plain(value):
        if isinstance(value, Decimal):
            return _plain(value)
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items()}
        if isinstance(value, list):
            return [plain(v) for v in value]
        return value

    return plain(result)


# ---------- The logo ----------

class LogoError(ValueError):
    pass


def prepare_logo(data: bytes) -> bytes:
    """An uploaded image as a clean PNG, or LogoError.

    Checked by what the bytes are, not by the name or type the browser sent,
    then drawn again into a new image: whatever else the file carried
    (metadata, a second payload, an animation) is not copied."""
    if len(data) > LOGO_MAX_BYTES:
        raise LogoError(E_LOGO_SIZE)
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in LOGO_FORMATS:
                raise LogoError(E_LOGO_TYPE)
            if probe.size[0] * probe.size[1] > LOGO_MAX_PIXELS or min(probe.size) < 1:
                raise LogoError(E_LOGO_SIZE)
            probe.load()
            image = probe.convert("RGBA")
    except LogoError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise LogoError(E_LOGO_TYPE) from None
    image.thumbnail(LOGO_BOX, Image.LANCZOS)
    clean = Image.new("RGBA", image.size)
    clean.paste(image)
    out = io.BytesIO()
    clean.save(out, format="PNG", optimize=True)
    return out.getvalue()


def save_logo(png: bytes) -> str:
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_urlsafe(18)}.png"
    tmp = LOGO_DIR / f"{name}.tmp"
    tmp.write_bytes(png)
    os.replace(tmp, LOGO_DIR / name)
    return name


def logo_path(name: str | None) -> Path | None:
    """The file for a stored logo name, or None. The name is checked against
    its own shape first, so nothing a request sends can walk out of the folder."""
    if not name or not _LOGO_NAME.fullmatch(name):
        return None
    path = LOGO_DIR / name
    return path if path.is_file() else None


def delete_logo(name: str | None) -> None:
    if name and _LOGO_NAME.fullmatch(name):
        (LOGO_DIR / name).unlink(missing_ok=True)


def sweep_logos(in_use: set[str]) -> int:
    """Logos no quote and no rate card points at any more: a quote deleted
    with its crawl leaves its file behind, and this collects them at startup."""
    if not LOGO_DIR.is_dir():
        return 0
    removed = 0
    for path in LOGO_DIR.glob("*.png"):
        if path.name not in in_use:
            path.unlink(missing_ok=True)
            removed += 1
    for path in LOGO_DIR.glob("*.tmp"):
        path.unlink(missing_ok=True)
    return removed


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
