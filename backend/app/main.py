import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import asyncpg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.abuse import router as abuse_router, sweep as abuse_sweep, upload_guard
from app.db import effective_dsn
from app.deps import get_storage
from app.logprivacy import PlaceSearchAccessFilter
from app.static import FrontendStaticFiles
from app.routes.auth import router as auth_router
from app.routes.imports import router as imports_router
from app.routes.health import router as health_router
from app.operational_errors import ErrorCaptureMiddleware, errors, flush_loop
from app.routes.store_review import router as store_review_router
from app.routes.dex import router as dex_router
from app.routes.dogs import router as dogs_router
from app.routes.names import router as names_router
from app.routes.recognised import router as recognised_router
from app.routes.erase import router as erase_router
from app.routes.account import router as account_router
from app.routes.blocks import router as blocks_router
from app.routes.join import router as join_router
from app.routes.support import router as support_router
from app.routes.consent import router as consent_router
from app.routes.sighting import router as sighting_router
from app.routes.places import router as places_router
from app.routes.stats import router as stats_router
from app.routes.map import router as map_router
from app.routes.unmatched import router as unmatched_router
from app.routes.match import router as match_router
from app.routes.moderation import router as moderation_router
from app.routes.grievances import router as grievances_router
from app.screening import router as screening_router
from app.routes.photo_metadata import router as photo_metadata_router
from app.media_jobs import cpu_consumer, router as media_jobs_router
from app.routes.capture import router as capture_router
from app.routes.social import router as social_router
from app.routes.voice_notes import router as voice_notes_router
from app.describe import router as describe_router
from app.note_language import router as note_language_router
from app.name_privacy import router as name_privacy_router
from app.shared_photos import router as shared_photos_router
from app.capture_jobs import router as capture_jobs_router
from app.transcription_jobs import router as transcription_jobs_router
from app.suggestions import (consumer as suggestion_consumer, router as suggestions_router,
                             suggestions_running, worker_router as suggestion_jobs_router)

logger = logging.getLogger(__name__)


def configure_logging() -> None:
    """Let the app's own INFO lines out under plain `uvicorn app.main:app`.

    uvicorn configures only its own loggers, so everything under `app.` would
    otherwise inherit the root's WARNING level and drop its INFO lines (the
    per-transcript suggestion counts among them). Idempotent.
    """
    app_logger = logging.getLogger("app")
    if not app_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        app_logger.addHandler(handler)
    app_logger.setLevel(logging.INFO)
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, PlaceSearchAccessFilter) for f in access_logger.filters):
        access_logger.addFilter(PlaceSearchAccessFilter())

    if errors not in app_logger.handlers:
        app_logger.addHandler(errors)


configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.email_open_signup and (settings.email_sender != "ses" or not settings.rate_limit_enabled):
        raise RuntimeError("Open sign-up requires EMAIL_SENDER=ses and RATE_LIMIT_ENABLED=true")
    # asyncpg defaults to max_size=10, and this pool is shared by two very
    # different consumers: request handlers (which hold a connection for the
    # whole request via the get_conn dependency) and the background tasks that
    # embed and match afterwards. Concurrent uploads exhaust it silently --
    # measured at 16 at once, exactly 10 were served and 6 were never handed to
    # the app at all, sitting suspended on pool.acquire() until the client gave
    # up. They do not appear in a faulthandler dump either, because a suspended
    # coroutine has no thread stack, which is what made this look like a hang
    # with no cause.
    app.state.pool = await asyncpg.create_pool(
        effective_dsn(),
        min_size=settings.db_pool_min,
        max_size=settings.db_pool_max,
    )
    # ensure_bucket talks to S3 (or a bogus/unreachable endpoint in some
    # deployments). Storage isn't touched again until a request actually
    # needs it, so a failure here shouldn't block the app from booting --
    # log a warning and continue instead of crashing the whole process.
    try:
        await get_storage().ensure_bucket()
    except Exception:
        logger.warning("storage.ensure_bucket failed at startup; continuing", exc_info=True)
    consumer = None
    if settings.media_jobs_enabled and settings.media_cpu_fallback_enabled:
        consumer = asyncio.create_task(cpu_consumer(app.state.pool, get_storage()))
    suggester = None
    if suggestions_running():
        suggester = asyncio.create_task(suggestion_consumer(app.state.pool, get_storage()))
    # Accounts whose grace period is over are erased (#179). Always on: a
    # deletion someone asked for must happen whatever else is switched off.
    from app.accounts import consumer as account_purger
    purger = asyncio.create_task(account_purger(app.state.pool, get_storage()))
    # Token history has its own expiry window (#209), independent of whether
    # anybody requests account deletion. It must run with optional workers off.
    from app.auth.logintoken import consumer as token_housekeeping
    token_cleaner = asyncio.create_task(token_housekeeping(app.state.pool))
    from app.moderator_alerts import consumer as moderation_mail_consumer
    moderator_mail = asyncio.create_task(moderation_mail_consumer(app.state.pool))
    error_flusher = (asyncio.create_task(flush_loop(app.state.pool))
                     if settings.ops_error_monitoring_enabled else None)
    from app.ratelimit import sweeper as limiter_sweeper
    limiter_cleanup = asyncio.create_task(limiter_sweeper(app.state.pool))
    abuse_cleanup = asyncio.create_task(abuse_sweep(app.state.pool))
    from app.place_labels import consumer as place_label_worker
    place_labeller = (asyncio.create_task(place_label_worker(app.state.pool))
                      if settings.place_labels_enabled else None)
    try:
        yield
    finally:
        for task in (consumer, suggester, purger, token_cleaner, moderator_mail, error_flusher,
                     limiter_cleanup, abuse_cleanup, place_labeller):
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        if error_flusher is not None:
            with suppress(Exception):
                await errors.flush_to_db(app.state.pool)
        await app.state.pool.close()


app = FastAPI(lifespan=lifespan)
app.add_middleware(ErrorCaptureMiddleware)
app.middleware("http")(upload_guard)
app.include_router(abuse_router)
# The native iOS app's webview loads from capacitor://localhost -- a real
# cross-origin request the web PWA (same-origin) never had to make. Only
# that scheme is allowed; the web app doesn't need CORS at all.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["capacitor://localhost"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After"],
)
app.include_router(auth_router)
app.include_router(health_router)
app.include_router(store_review_router)
app.include_router(join_router)
app.include_router(support_router)
app.include_router(consent_router)
app.include_router(dex_router)
app.include_router(dogs_router)
app.include_router(names_router)
app.include_router(recognised_router)
app.include_router(erase_router)
app.include_router(account_router)
app.include_router(blocks_router)
app.include_router(sighting_router)
app.include_router(map_router)
app.include_router(unmatched_router)
app.include_router(stats_router)
app.include_router(places_router)
app.include_router(match_router)
app.include_router(moderation_router)
app.include_router(grievances_router)
app.include_router(screening_router)
app.include_router(photo_metadata_router)
app.include_router(imports_router)
app.include_router(media_jobs_router)
app.include_router(capture_router)
app.include_router(social_router)
app.include_router(capture_jobs_router)
app.include_router(transcription_jobs_router)
app.include_router(suggestions_router)
app.include_router(suggestion_jobs_router)
app.include_router(voice_notes_router)
app.include_router(describe_router)
app.include_router(note_language_router)
app.include_router(name_privacy_router)
app.include_router(shared_photos_router)


@app.get("/.well-known/apple-app-site-association")
async def apple_app_site_association():
    # Proves to iOS that this app owns this domain, so a magic-link email
    # opens directly in the native app instead of Safari (which can't share
    # the app's session cookie anyway -- separate cookie storage entirely).
    # Scoped to /auth/* only: a shared sighting or dex link shouldn't yank
    # someone with the app installed out of their browser.
    return JSONResponse(
        {
            "applinks": {
                "details": [
                    {
                        "appIDs": ["8365J7N4CZ.org.nammaindies.app"],
                        "components": [{"/": "/auth/*"}],
                    }
                ]
            }
        }
    )


@app.exception_handler(RequestValidationError)
async def log_validation_error(request: Request, exc: RequestValidationError):
    """Record *which* field a 422 rejected, then answer exactly as FastAPI would.

    A 422 is indistinguishable from any other in the access log, so a client
    sending one malformed field looks the same as a client sending none at
    all. That gap made a real field failure -- every capture rejected, the
    app reporting only "couldn't sync" -- impossible to diagnose from the box.

    The submitted values are deliberately not logged: they carry photos and
    location. Field paths and error types are enough to identify the bug.
    """
    # Content-type and length separate the three ways a body goes wrong:
    # never sent (no length), sent unparseable (wrong/absent content-type),
    # or cut off mid-stream (length present but every field missing).
    logger.warning(
        "422 on %s %s: content_type=%r content_length=%r ua=%r errors=%s",
        request.method,
        request.url.path,
        request.headers.get("content-type"),
        request.headers.get("content-length"),
        request.headers.get("user-agent"),
        [
            {"loc": e.get("loc"), "type": e.get("type"), "msg": e.get("msg")}
            for e in exc.errors()
        ],
    )
    return await request_validation_exception_handler(request, exc)

# Serve the built frontend PWA (frontend/dist) if present, e.g. after
# `cd frontend && npm run build`. Mounted last so the API routes above still
# take priority; falls back to index.html for any other path (SPA routing).
# Guarded so tests/dev without a build don't break.
_frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _frontend_dist.is_dir():
    app.mount("/", FrontendStaticFiles(directory=_frontend_dist, html=True), name="frontend")
