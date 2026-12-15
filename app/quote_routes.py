"""The pages of Website Translation Quote (app/quotes.py has the arithmetic).

A quote belongs to the signed-in owner of the count it was made from: one
site's finished count, or a project of several. A guest can read what the step
does and is asked to sign in, because a saved quote needs an owner. Anyone
else gets a 404, the same answer as for a count that doesn't exist.

The share link is the quote's id. It shows the quote, and the report it was
made from once that report's own link is on: turning a quote's link on turns
the report's on with it, and the page says so beside the switch.
"""

from __future__ import annotations

import time
from datetime import date, datetime
from urllib.parse import urlencode

from babel.dates import format_date
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from app import consolidation_job, db, i18n, quotes
from app.auth import get_current_user, get_viewer, require_user, require_user_api
from app.models import ShareToggleRequest, User
from app.notifications import absolute_url
from app.quotes import QuoteInput
from app.templates import templates

router = APIRouter()

# Saves per account in the last day, kept in memory like the guest limits in
# app/main.py: this app is one process by design (DEPLOY.md).
_saves: dict[int, list[float]] = {}


def _may_save(user_id: int) -> bool:
    now = time.time()
    recent = [t for t in _saves.get(user_id, []) if now - t < 86_400]
    _saves[user_id] = recent
    return len(recent) < quotes.QUOTES_PER_DAY


def _record_save(user_id: int) -> None:
    _saves.setdefault(user_id, []).append(time.time())


def _site(url: str) -> str:
    return url.replace("https://", "").replace("http://", "").rstrip("/")


def _long_date(iso: str | None, lang: str) -> str:
    if not iso:
        return ""
    try:
        day = date.fromisoformat(iso) if len(iso) == 10 else datetime.fromisoformat(iso).date()
    except ValueError:
        return ""
    return format_date(day, format="long", locale=i18n.locale_for(lang))


def _helpers(lang: str) -> dict:
    """What the quote templates format with, bound to the reader's language."""
    return {
        "qmoney": lambda amount, currency: quotes.money(amount, currency, lang),
        "qrate": lambda rate, currency: quotes.rate_text(rate, currency, lang),
        "lname": lambda code: quotes.language_name(code, lang),
        "long_date": lambda iso: _long_date(iso, lang),
        "site": _site,
    }


# ---------- The count a quote starts from ----------

async def _run_source(run_id: str, user: User) -> dict:
    run = await db.get_run(run_id)
    if run is None or run.user_id != user.id:
        raise HTTPException(status_code=404, detail="Crawl not found")
    return {
        "kind": "run", "id": run.id, "title": _site(run.shown_url), "back": f"/crawl/{run.id}",
        "ready": run.status == "completed",
        "snapshot": quotes.snapshot_from_run(run) if run.status == "completed" else None,
        "is_public": run.is_public,
    }


async def _project_source(project_id: str, user: User) -> dict:
    project = await db.get_project(project_id)
    if project is None or project["user_id"] != user.id:
        raise HTTPException(status_code=404, detail="Project not found")
    await consolidation_job.refresh(project_id, "viewed")
    row = await db.get_consolidation(project_id)
    result = row["result"] if row else None
    counted = bool(result and result.get("totals", {}).get("runs_counted"))
    sites = [_site(result["names"].get(run_id, run_id)) for run_id in result["order"]] if counted else []
    return {
        "kind": "project", "id": project["id"], "title": project["name"], "back": f"/projects/{project['id']}",
        "ready": counted,
        "snapshot": quotes.snapshot_from_project(project, result, sites) if counted else None,
        "is_public": project["is_public"],
    }


async def _source_of(quote: dict, user: User) -> dict:
    if quote["run_id"]:
        return await _run_source(quote["run_id"], user)
    return await _project_source(quote["project_id"], user)


async def _own_quote(quote_id: str, user: User) -> dict:
    quote = await db.get_quote(quote_id)
    if quote is None or quote["user_id"] != user.id:
        raise HTTPException(status_code=404, detail="Quote not found")
    return quote


def _quote_url(quote_id: str, request: Request) -> str:
    return i18n.localized_path(f"/quotes/{quote_id}", request.state.lang)


def _share_url(quote_id: str, request: Request) -> str | None:
    return absolute_url(i18n.localized_path(f"/quotes/share/{quote_id}", request.state.lang), request.state.surface)


def _summaries(rows: list[dict], lang: str) -> list[dict]:
    out = []
    for row in rows:
        data = QuoteInput.from_dict(row["input"])
        calc = quotes.compute(row["snapshot"], data)
        out.append({
            "id": row["id"], "title": _site(row["snapshot"]["title"]) if row["snapshot"]["kind"] == "run"
            else row["snapshot"]["title"],
            "client_name": data.client_name, "languages": len(data.languages),
            "total": quotes.money(calc["total"], data.currency, lang),
            "updated": _long_date(row["updated_at"], lang), "is_public": row["is_public"],
        })
    return out


# ---------- The form ----------

def _form_rows(data: QuoteInput) -> list[dict]:
    """The languages typed so far, then a few empty rows: the form works with
    scripts off, and app.js adds more when they are on."""
    return data.languages + [{"code": "", "rate": ""}] * (3 if data.languages else 4)


async def _form_page(request: Request, user: User, source: dict, data: QuoteInput, *, errors: dict | None = None,
                     action: str, editing: dict | None = None, logo: str | None = None, status_code: int = 200):
    lang = request.state.lang
    existing = [] if editing else _summaries(
        await db.list_quotes(user.id, **{f"{source['kind']}_id": source["id"]}, limit=10), lang)
    return templates.TemplateResponse(
        request,
        "quote/form.html",
        {
            "user": user,
            "mode": "edit" if editing else "new",
            "source": source,
            "snap": source["snapshot"],
            "q": data,
            "rows": _form_rows(data),
            "errors": errors or {},
            "action": action,
            "editing": editing,
            "has_logo": bool(quotes.logo_path(logo)),
            "logo_src": (f"/quotes/{editing['id']}/logo.png" if editing else "/account/quote-logo.png"),
            "language_choices": quotes.language_choices(lang),
            "currency_choices": quotes.currency_choices(lang),
            "existing": existing,
            "limits": {"languages": quotes.MAX_LANGUAGES, "name": quotes.MAX_NAME, "note": quotes.MAX_NOTE},
            **_helpers(lang),
        },
        status_code=status_code,
    )


def _explain_page(request: Request, *, user: User | None, reason: str, back: str, sign_in_url: str | None = None):
    return templates.TemplateResponse(
        request, "quote/form.html",
        {"user": user, "mode": reason, "back": back, "sign_in_url": sign_in_url, **_helpers(request.state.lang)},
    )


@router.get("/crawl/{run_id}/quote")
async def quote_for_run(run_id: str, request: Request, viewer: User | None = Depends(get_viewer)):
    lang = request.state.lang
    if viewer is None:
        raise HTTPException(status_code=303, headers={"Location": i18n.localized_path("/login", lang)})
    if viewer.is_guest:
        run = await db.get_run(run_id)
        if run is None or run.user_id != viewer.id:
            raise HTTPException(status_code=303, headers={"Location": i18n.localized_path("/login", lang)})
        # Signing in claims the guest's counts (app/auth.py), so they land back
        # here as the owner.
        next_path = i18n.localized_path(f"/crawl/{run_id}/quote", lang)
        return _explain_page(request, user=None, reason="guest", back=f"/crawl/{run_id}",
                             sign_in_url="/auth/login?" + urlencode({"next": next_path}))
    source = await _run_source(run_id, viewer)
    if not source["ready"]:
        return _explain_page(request, user=viewer, reason="unfinished", back=source["back"])
    card = await db.get_rate_card(viewer.id)
    return await _form_page(request, viewer, source, QuoteInput.from_dict(card["input"] if card else None),
                            action=f"/crawl/{run_id}/quote", logo=card["logo"] if card else None)


@router.get("/projects/{project_id}/quote")
async def quote_for_project(project_id: str, request: Request, user: User = Depends(require_user)):
    source = await _project_source(project_id, user)
    if not source["ready"]:
        return _explain_page(request, user=user, reason="unfinished", back=source["back"])
    card = await db.get_rate_card(user.id)
    return await _form_page(request, user, source, QuoteInput.from_dict(card["input"] if card else None),
                            action=f"/projects/{project_id}/quote", logo=card["logo"] if card else None)


async def _read_logo(form) -> tuple[bytes | None, str | None]:
    """(a clean PNG, None), (None, an error), or (None, None) when no file
    was sent. Only what the form uploaded is read: there is no address field."""
    upload = form.get("logo")
    if upload is None or isinstance(upload, str) or not getattr(upload, "filename", ""):
        return None, None
    data = await upload.read(quotes.LOGO_MAX_BYTES + 1)
    if not data:
        return None, None
    try:
        return quotes.prepare_logo(data), None
    except quotes.LogoError as exc:
        return None, str(exc)


async def _save(request: Request, user: User, source: dict, *, action: str, editing: dict | None = None):
    """Create or change a quote from the submitted form."""
    try:
        length = int(request.headers.get("content-length", ""))
    except ValueError:
        raise HTTPException(status_code=411, detail="Content-Length required")
    if length > quotes.MAX_FORM_BYTES:
        # Nothing has been read yet, so there is no form to hand back: the
        # page starts again from the saved quote or the rate card.
        card = await db.get_rate_card(user.id)
        data = QuoteInput.from_dict(editing["input"] if editing else (card["input"] if card else None))
        return await _form_page(request, user, source, data, errors={"logo": quotes.E_LOGO_SIZE}, action=action,
                                editing=editing, logo=editing["logo"] if editing else (card["logo"] if card else None),
                                status_code=413)
    form = await request.form()
    data, errors = quotes.parse_form(form)
    card = await db.get_rate_card(user.id)
    kept = editing["logo"] if editing else (card["logo"] if card else None)
    png, logo_error = await _read_logo(form)
    if logo_error:
        errors["logo"] = logo_error
    if not _may_save(user.id):
        errors["form"] = quotes.E_LIMIT
    if errors:
        return await _form_page(request, user, source, data, errors=errors, action=action, editing=editing,
                                logo=kept, status_code=429 if "form" in errors else 422)

    if png is not None:
        logo = quotes.save_logo(png)
    elif form.get("remove_logo") in ("1", "on", "true"):
        logo = None
    else:
        logo = kept
    _record_save(user.id)

    if editing:
        await db.update_quote(editing["id"], data.as_dict(), source["snapshot"], logo)
        quote_id = editing["id"]
    else:
        quote_id = quotes.new_id()
        await db.create_quote(quote_id, user.id, source["id"] if source["kind"] == "run" else None,
                              source["id"] if source["kind"] == "project" else None,
                              data.as_dict(), source["snapshot"], logo)
    await db.save_rate_card(user.id, data.rate_card(), logo)
    # A logo nothing points at any more (replaced or removed) goes now.
    in_use = await db.quote_logos_in_use()
    for old in {kept, card["logo"] if card else None} - {logo, None}:
        if old not in in_use:
            quotes.delete_logo(old)
    return RedirectResponse(_quote_url(quote_id, request), status_code=303)


@router.post("/crawl/{run_id}/quote")
async def create_quote_for_run(run_id: str, request: Request, user: User = Depends(require_user)):
    source = await _run_source(run_id, user)
    if not source["ready"]:
        raise HTTPException(status_code=409, detail="This count has not finished")
    return await _save(request, user, source, action=f"/crawl/{run_id}/quote")


@router.post("/projects/{project_id}/quote")
async def create_quote_for_project(project_id: str, request: Request, user: User = Depends(require_user)):
    source = await _project_source(project_id, user)
    if not source["ready"]:
        raise HTTPException(status_code=409, detail="This project has no finished count")
    return await _save(request, user, source, action=f"/projects/{project_id}/quote")


# ---------- A saved quote ----------

@router.get("/quotes")
async def quotes_home(request: Request, user: User = Depends(require_user)):
    return templates.TemplateResponse(
        request, "quote/list.html",
        {"user": user, "quotes": _summaries(await db.list_quotes(user.id, limit=100), request.state.lang),
         **_helpers(request.state.lang)},
    )


def _quote_page(request: Request, quote: dict, *, user: User | None, mode: str, report_url: str | None):
    lang = request.state.lang
    data = QuoteInput.from_dict(quote["input"])
    return templates.TemplateResponse(
        request,
        "quote/quote.html",
        {
            "user": user,
            "mode": mode,
            "quote": quote,
            "q": data,
            "snap": quote["snapshot"],
            "calc": quotes.compute(quote["snapshot"], data),
            "report_url": report_url,
            "share_link": _share_url(quote["id"], request) if quote["is_public"] else None,
            "has_logo": bool(quotes.logo_path(quote["logo"])),
            "logo_src": f"/quotes/{quote['id']}/logo.png?v={quote['logo'] or ''}",
            **_helpers(lang),
        },
    )


async def _public_report_path(quote: dict) -> str | None:
    """The shared quote links to its report only while that report is shared."""
    if quote["run_id"]:
        run = await db.get_run(quote["run_id"])
        return f"/share/{run.id}" if run is not None and run.is_public else None
    project = await db.get_project(quote["project_id"])
    return f"/projects/share/{project['id']}" if project is not None and project["is_public"] else None


@router.get("/quotes/share/{quote_id}")
async def shared_quote_page(quote_id: str, request: Request):
    quote = await db.get_quote(quote_id)
    if quote is None or not quote["is_public"]:
        raise HTTPException(status_code=404, detail="Quote not found")
    report = await _public_report_path(quote)
    return _quote_page(request, quote, user=None, mode="shared",
                       report_url=i18n.localized_path(report, request.state.lang) if report else None)


@router.get("/quotes/{quote_id}")
async def quote_page(quote_id: str, request: Request, user: User = Depends(require_user)):
    quote = await _own_quote(quote_id, user)
    back = f"/crawl/{quote['run_id']}" if quote["run_id"] else f"/projects/{quote['project_id']}"
    return _quote_page(request, quote, user=user, mode="owner",
                       report_url=i18n.localized_path(back, request.state.lang))


@router.get("/quotes/{quote_id}/edit")
async def edit_quote_page(quote_id: str, request: Request, user: User = Depends(require_user)):
    quote = await _own_quote(quote_id, user)
    source = await _source_of(quote, user)
    if not source["ready"]:
        # The count behind it is being redone: the quote keeps the figures it has.
        source = {**source, "snapshot": quote["snapshot"]}
    return await _form_page(request, user, source, QuoteInput.from_dict(quote["input"]),
                            action=f"/quotes/{quote_id}/edit", editing=quote, logo=quote["logo"])


@router.post("/quotes/{quote_id}/edit")
async def update_quote(quote_id: str, request: Request, user: User = Depends(require_user)):
    quote = await _own_quote(quote_id, user)
    source = await _source_of(quote, user)
    if not source["ready"]:
        source = {**source, "snapshot": quote["snapshot"]}
    return await _save(request, user, source, action=f"/quotes/{quote_id}/edit", editing=quote)


@router.post("/quotes/{quote_id}/share")
async def share_quote(quote_id: str, request: Request, payload: ShareToggleRequest | None = None,
                      user: User = Depends(require_user_api)):
    quote = await _own_quote(quote_id, user)
    new_state = payload.is_public if payload is not None and payload.is_public is not None else not quote["is_public"]
    await db.set_quote_public(quote_id, new_state)
    if new_state:
        # The quote names a report; a reader of the link can open it.
        if quote["run_id"]:
            await db.set_run_public(quote["run_id"], True)
        else:
            await db.set_project_public(quote["project_id"], True)
    return JSONResponse({"is_public": new_state, "share_url": _share_url(quote_id, request)})


@router.delete("/quotes/{quote_id}")
async def delete_quote(quote_id: str, user: User = Depends(require_user_api)):
    quote = await _own_quote(quote_id, user)
    await db.delete_quote(quote_id)
    if quote["logo"] and quote["logo"] not in await db.quote_logos_in_use():
        quotes.delete_logo(quote["logo"])
    return JSONResponse({"deleted": True})


def _logo_response(name: str | None) -> FileResponse:
    path = quotes.logo_path(name)
    if path is None:
        raise HTTPException(status_code=404, detail="No logo")
    # Always a PNG this app drew itself (quotes.prepare_logo), and told to be
    # read as nothing else.
    return FileResponse(path, media_type="image/png",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600",
                                 "Content-Security-Policy": "default-src 'none'"})


@router.get("/quotes/{quote_id}/logo.png")
async def quote_logo(quote_id: str, user: User | None = Depends(get_current_user)):
    quote = await db.get_quote(quote_id)
    if quote is None or not (quote["is_public"] or (user is not None and quote["user_id"] == user.id)):
        raise HTTPException(status_code=404, detail="Quote not found")
    return _logo_response(quote["logo"])


@router.get("/account/quote-logo.png")
async def rate_card_logo(user: User = Depends(require_user_api)):
    card = await db.get_rate_card(user.id)
    return _logo_response(card["logo"] if card else None)
