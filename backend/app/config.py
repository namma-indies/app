import math
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def pair_slack_m(cell_m: float) -> float:
    """The most two points can add to a distance by being moved to their cell
    centres: half a cell diagonal each.

    Here rather than in app/precision.py, which lays the cells out, because
    the GPU worker ships this module without that one.

    Cells are laid out with a spherical metres-per-degree, so on the ground a
    side can run a fraction of a percent longer than `cell_m` (the WGS84
    ellipsoid, and a point's latitude differing from its cell centre's). The 1%
    margin covers that for any city-scale cell away from the poles. Anything
    that widens a radius to make up for coarsening uses this as its floor.
    """
    return max(cell_m, 0.0) * math.sqrt(2) * 1.01


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: str = "postgresql://postgres:dev@localhost:5432/indiedex"
    database_url_sync: str = "postgresql+psycopg://postgres:dev@localhost:5432/indiedex"
    test_database_url: str = "postgresql://postgres:dev@localhost:5432/indiedex_test"
    test_database_url_sync: str = (
        "postgresql+psycopg://postgres:dev@localhost:5432/indiedex_test"
    )

    join_passcode: str = "dev-join"  # shared passcode for the /join closed-pilot gate

    # Comma-separated. Empty allowlist allows nobody -- fail closed.
    email_allowlist_domains: str = "dognosis.tech"
    email_allowlist_addresses: str = ""

    # Stage 2 of the rollout ladder: anyone with a working address can sign in,
    # no allowlist. A flag of its own rather than "empty allowlist means
    # everyone", because `is_allowed` fails closed on purpose -- inverting that
    # would make deleting a line in `.env` a silent public launch. Opening the
    # door should take a deliberate act. Requires SES production access and
    # confirmation of the live regional sending quotas; comments are not quotas.
    email_open_signup: bool = False

    # A separate store-review door. No inbox, one non-moderator account.
    store_review_enabled: bool = False
    store_review_secret: SecretStr = SecretStr("")
    rl_store_review_times: int = Field(default=5, ge=1, le=100)
    rl_store_review_window_s: int = Field(default=900, ge=60, le=3600)

    # "console" (default) prints the link to the log; "ses" actually sends.
    # Fails safe: any other value means console.
    email_sender: str = "console"
    ses_region: str = "ap-south-1"
    ses_configuration_set: str = ""
    # Conservative defaults, not a claim about this account's live quota.
    # Reserve headroom for every other sender using the same SES region.
    email_daily_budget: int = Field(default=200, ge=1, le=1_000_000)
    # Account mail (deletion links and notices) has its own cap, and may never
    # use the share of the daily budget held back for sign-in links: a stream
    # of deletion requests must not lock people out of signing in.
    email_account_daily_budget: int = Field(default=40, ge=1, le=1_000_000)
    email_signin_floor_fraction: float = Field(default=0.5, ge=0, le=1)
    # Provider rate as a shared token bucket. SES's per-second rate for this
    # account is in ops (about 14/s); 10 leaves headroom for other senders.
    # A send that finds the bucket briefly empty waits up to max_wait_s
    # (without holding a database connection) instead of being told "busy".
    email_send_rate_per_s: float = Field(default=10.0, gt=0, le=1000)
    email_send_burst: int = Field(default=10, ge=1, le=1000)
    email_send_max_wait_s: float = Field(default=2.0, ge=0, le=10)
    # Requests that may ask for mail, per source per day (IPv6: per /64),
    # across sign-in and deletion. Counted before the address is looked up.
    rl_email_ip_day_times: int = Field(default=100, ge=1)
    # Deletion-link requests across all sources per day. Counted for every
    # request, known address or not, so the answer never depends on whether
    # an account exists -- while unknown addresses spend no provider budget.
    rl_delete_request_day_times: int = Field(default=200, ge=1)
    email_send_attempts: int = Field(default=3, ge=1, le=5)
    email_backoff_max_s: int = Field(default=60, ge=1, le=300)
    email_quota_backoff_s: int = Field(default=3600, ge=60, le=86400)
    # SES refusing for the whole account (suspended, sending paused, MAIL FROM
    # domain unverified) needs a human; stop calling it meanwhile.
    email_account_pause_s: int = Field(default=3600, ge=60, le=86400)
    email_from: str = "IndieDex <hello@nammaindies.org>"
    public_base_url: str = "http://localhost:8000"

    # Final documents are published separately. Empty values show an honest
    # unavailable page; no draft legal text is shipped with the app. The
    # privacy and support defaults are what the app linked to before these
    # became settings, so deploying them changes nothing visible.
    terms_url: str = ""
    privacy_url: str = "https://nammaindies.org/privacy"
    community_guidelines_url: str = ""
    # The grievance form (#215) is served by this app.
    grievance_url: str = "/grievances"
    support_contact_name: str = ""
    support_contact_email: str = "nammaindies@gmail.com"
    support_contact_details: str = ""

    @field_validator("terms_url", "privacy_url", "community_guidelines_url", "grievance_url")
    @classmethod
    def _public_document_url(cls, value: str) -> str:
        if not value:
            return value
        if any(c.isspace() or ord(c) < 32 for c in value) or "\\" in value:
            raise ValueError("policy URLs must not contain whitespace or backslashes")
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname and parts.username is None and parts.password is None:
            return value
        # Allows the separately implemented /grievances page on this server.
        if value.startswith("/") and not value.startswith("//") and not parts.scheme and not parts.netloc:
            if parts.path.startswith("/policies/"):
                raise ValueError("a policy URL cannot redirect to another policy redirect")
            return value
        raise ValueError("policy URLs must be HTTPS or a path on this server")

    @field_validator("support_contact_email")
    @classmethod
    def _support_email(cls, value: str) -> str:
        if value and ("@" not in value or any(c.isspace() or c in "?#%" for c in value)):
            raise ValueError("support contact must be an email address without URL parameters")
        return value

    # Enable only after finalized public documents and matching client flows
    # are available. Versions are opaque publication identifiers, never drafts.
    consent_enabled: bool = False
    terms_version: str = Field(default="", max_length=100)
    privacy_version: str = Field(default="", max_length=100)
    community_guidelines_version: str = Field(default="", max_length=100)
    # A self-assertion only; no birth date is collected. Product decides N.
    consent_minimum_age: int | None = Field(default=None, ge=1, le=120)
    # Clients from before the consent flow (#228) don't send the consent
    # capability header and treat 428 as a permanent failure (their upload
    # queue marks uploads failed). Until this instant they are let through
    # instead of answered 428; unset means no grace, every client is held to
    # consent. Give it a timezone (e.g. 2027-01-31T00:00:00+05:30).
    consent_legacy_clients_until: datetime | None = None

    @field_validator("consent_legacy_clients_until")
    @classmethod
    def _aware_cutoff(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("consent_legacy_clients_until needs a timezone")
        return value

    @model_validator(mode="after")
    def _turnstile_both_or_neither(self):
        if bool(self.turnstile_site_key.strip()) != bool(self.turnstile_secret_key.strip()):
            raise ValueError("set both TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY, or neither")
        return self

    @model_validator(mode="after")
    def _consent_has_versions(self):
        if self.consent_enabled and not all(value.strip() for value in (
            self.terms_version, self.privacy_version, self.community_guidelines_version,
        )):
            raise ValueError("consent requires current terms, privacy and community guidelines versions")
        return self

    # Launch moderation operations (#198). Addresses belong in deployment
    # settings, never in the repository. Empty retains alerts for later.
    moderator_alert_emails: str = ""
    moderation_digest_minutes: int = Field(default=60, ge=1, le=1440)
    moderation_mail_poll_s: float = Field(default=5, ge=0.1, le=60)
    # Provisional operational targets; product/coverage must confirm them.
    moderation_response_hours: float = Field(default=24, gt=0, le=720)
    moderation_severe_response_hours: float = Field(default=2, gt=0, le=168)
    # Give up on one outbox message after this many failed sends (about two
    # hours with the capped exponential backoff) instead of retrying a
    # permanent provider error forever. Failed messages surface in health.
    moderation_mail_max_attempts: int = Field(default=8, ge=1, le=50)
    # Escalation for severe reports and urgent grievances still open as their
    # clock runs down: one urgent reminder once this fraction of the window has
    # elapsed, one more at the deadline. Checked every reminder_check_s.
    moderation_reminder_fraction: float = Field(default=0.75, gt=0, lt=1)
    moderation_reminder_check_s: int = Field(default=60, ge=5, le=3600)

    # Public grievance contact (#199). Honest placeholders until people are
    # appointed; never commit personal contact details here.
    grievance_officer_name: str = ""
    grievance_officer_email: str = ""
    grievance_officer_contact: str = ""
    # All provisional: confirm applicability and classification with a lawyer.
    # Captured on each complaint so changing settings cannot rewrite its clocks.
    grievance_acknowledge_hours: float = Field(default=24, gt=0, le=720)
    grievance_resolve_hours: float = Field(default=168, gt=0, le=2160)
    grievance_removal_hours: float = Field(default=36, gt=0, le=720)
    grievance_intimate_hours: float = Field(default=2, gt=0, le=168)
    grievance_government_hours: float = Field(default=3, gt=0, le=168)
    rl_grievance_ip_times: int = Field(default=20, ge=1)
    rl_grievance_email_times: int = Field(default=5, ge=1)
    rl_grievance_window_s: int = Field(default=3600, ge=1)
    # Optional Cloudflare Turnstile bot check on the public grievance form
    # (docs/moderation-operations.md). Both empty (the default) = off, and
    # the form behaves exactly as without it. Set both or neither: the site
    # key is public (rendered into the page), the secret is a private
    # deployment setting. Verification fails closed.
    turnstile_site_key: str = ""
    turnstile_secret_key: str = ""
    turnstile_timeout_s: float = Field(default=5, gt=0, le=30)
    # Moderator grievance queue page; older pages are fetched on demand.
    grievance_queue_page_size: int = Field(default=100, ge=1, le=500)
    # Reports per observer per window, across all sightings. Generous for a
    # person flagging a bad batch; caps one account cycling severe holds/alerts.
    rl_report_times: int = Field(default=30, ge=1)
    rl_report_window_s: int = Field(default=3600, ge=1)
    # Once a moderator has approved/cleared a capture, reports only take it
    # down again when this many distinct accounts report it after that ruling.
    # Every report still reaches the queue, and severe ones still alert
    # urgently. Before any ruling, one severe (or two ordinary) reports hide it.
    report_rehide_min_reporters: int = Field(default=3, ge=1)

    phone_hash_secret: str = "dev-phone-secret"
    # Key for `banned_emails` hashes (security.email_hash, #180), kept apart
    # from `phone_hash_secret` so rotating that one does not lift every email
    # ban. Empty falls back to `phone_hash_secret`, which is what existing bans
    # were hashed with: set this to the current PHONE_HASH_SECRET value before
    # ever rotating that, then never change it.
    ban_hash_secret: str = Field(default="", repr=False)
    session_secret: str = "dev-session-secret"
    magic_link_secret: str = "dev-magic-secret"

    # Both sign-in and account-deletion email tokens, used or unused (#209).
    # Keep seven days AFTER expiry, then delete on the next successful pass.
    # Housekeeping runs at startup and hourly; this is separate from account
    # deletion grace, sessions, email-provider logs and database backups.
    login_token_retention_days: int = Field(default=7, ge=0)
    login_token_cleanup_interval_s: float = Field(default=3600.0, gt=0)

    # Private operational diagnostics. An empty token disables the route.
    health_check_token: str = Field(default="", repr=False)
    health_check_timeout_s: float = Field(default=3.0, ge=0.1, le=15)
    health_worker_stale_s: int = Field(default=600, ge=60, le=86400)
    health_queue_stale_s: int = Field(default=1800, ge=60, le=604800)
    health_backfill_stale_s: int = Field(default=86400, ge=60, le=2592000)
    health_backup_stale_s: int = Field(default=129600, ge=3600, le=2592000)
    # Moderation/grievance outbox: the oldest unsent message older than this
    # means delivery is stuck; a message given up on within the window degrades.
    # Last restore-drill pass (monitoring/restore-drill.json, written by the
    # drill with --record-pass). Not required by default: until the drill is
    # enabled the check reports "disabled" with the age if one exists.
    # Database disk. Free space is not visible through SQL without superuser
    # shell-outs, so it is read with statvfs on a path where the Postgres data
    # volume is mounted read-only into the API container (empty = not checked).
    # Below the ratio is "low". The database's own size is always reported and
    # compared to health_db_size_max_bytes when that is set (0 = off).
    health_db_disk_path: str = ""
    health_db_disk_min_free_ratio: float = Field(default=0.10, ge=0, le=0.9)
    health_db_size_max_bytes: int = Field(default=0, ge=0)
    health_restore_drill_required: bool = False
    health_restore_drill_stale_s: int = Field(default=691200, ge=3600, le=7776000)
    health_moderation_mail_stale_s: int = Field(default=3600, ge=60, le=604800)
    health_moderation_mail_failed_window_s: int = Field(default=86400, ge=60, le=2592000)
    ops_error_monitoring_enabled: bool = False
    ops_error_alert_threshold: int = Field(default=5, ge=1, le=100000)

    s3_endpoint: str = "http://localhost:9000"
    # Host the browser fetches objects from, when it differs from where the
    # server writes them (dev proxy, or a CDN in front of S3). Empty means
    # "same as s3_endpoint".
    s3_public_endpoint: str = ""

    # Default-off: deploy schema and worker before deliberately changing intake.
    media_jobs_enabled: bool = False
    multi_animal_enabled: bool = False
    # Grouping boxes of one capture into animals (app/tracking.py; Akash's
    # 2026-11-19 policy: a confident grouping publishes, an unsure one asks the
    # person). Sent to the worker with every capture job, so they are tuned
    # here. Conservative, NOT calibrated on street clips -- see the module
    # docstring and docs/specs/2026-11-19-multi-animal-grouping.md.
    grouping_accept_min: float = 0.35
    grouping_confident_min: float = 0.65
    grouping_margin_min: float = 0.20
    grouping_new_animal_max: float = 0.20
    grouping_cosine_floor: float = 0.20
    grouping_cosine_ceiling: float = 0.80
    grouping_appearance_weight: float = 0.75
    grouping_motion_speed_scale: float = 2.0
    grouping_motion_horizon_s: float = 3.0
    grouping_species_mismatch_penalty: float = 0.15
    grouping_species_share_min: float = 0.70
    # The daily @nammaindies post. Off means a dry run: the timer still fires
    # and logs what it would have posted, and nothing reaches X. The four X
    # values are OAuth 1.0a for the @nammaindies account and live only in the
    # box .env -- this repo is public.
    # Write an id-only record of every erasure to `erasures/` in the media
    # bucket (app/erasure.py), so a database restored from a backup taken
    # before an erasure can have it re-applied (scripts/replay_erasures.py).
    # Off until ops decides it is wanted; see docs/ops/media-deletion.md.
    erasure_ledger_enabled: bool = False
    # Deleting an account (#179, app/accounts.py): how long it stays hidden
    # but recoverable before it is erased (Q1), and how often the API looks
    # for accounts whose time is up.
    account_deletion_grace_days: int = 7
    account_purge_interval_s: float = 300.0
    # How many object-store purges (app/media_purges.py) run at once in the
    # background. Each holds a pool connection (no transaction) while it waits
    # on the store, so this bounds what an erased account with thousands of
    # uploads can take from the pool (default size 10).
    media_purge_concurrency: int = Field(default=2, ge=1, le=8)
    social_posting_enabled: bool = False
    x_api_key: str = ""
    x_api_secret: str = ""
    x_access_token: str = ""
    x_access_token_secret: str = ""
    # Which `areas` kind names the place in a caption, and the calendar a
    # "day" is counted in for one-post-a-day.
    social_area_kind: str = "bbmp_ward"
    social_timezone: str = "Asia/Kolkata"
    media_gpu_token: str = ""
    media_cpu_fallback_enabled: bool = True
    media_cpu_grace_s: int = Field(default=5, ge=0, le=3600)
    media_lease_s: int = Field(default=120, ge=15, le=600)
    media_url_s: int = Field(default=60, ge=1, le=300)
    media_poll_s: float = Field(default=1.0, ge=0.1, le=60)
    media_max_attempts: int = Field(default=8, ge=1, le=100)
    media_max_video_bytes: int = Field(default=100 * 1024 * 1024, gt=0, le=500 * 1024 * 1024)
    media_max_photo_bytes: int = Field(default=20 * 1024 * 1024, gt=0, le=50 * 1024 * 1024)
    # A voice note is capped at 60 s on the client; even uncompressed 16-bit
    # mono at 48 kHz is ~5.8 MB, and the AAC/Opus a phone actually records is
    # well under 1 MB.
    # Voice notes and clip sound go to the GPU worker's whisper.cpp
    # (app/transcription_jobs.py). Off until a worker with the model is running:
    # with nothing to drain it, the queue would only grow.
    transcription_enabled: bool = False
    # Suggested animal details from a transcript (app/suggestions.py), via an
    # OpenAI-compatible chat endpoint. Off unless enabled AND a key is set.
    # The base URL takes OpenRouter too; the model must take image input and
    # strict json_schema output (photos tell multi-animal notes apart).
    suggestions_enabled: bool = False
    suggest_api_key: str = ""
    suggest_base_url: str = "https://api.openai.com/v1"
    suggest_model: str = "gpt-6-luna"
    # Reading a few sentences for four fields needs little reasoning; empty
    # omits the parameter for endpoints that do not take it.
    suggest_reasoning_effort: str = "low"
    # Where the model runs: "worker" is the local Qwen3.8 on the DGX slice
    # (needs no key; the worker must be rendered with the llama_* pins),
    # "api" is the endpoint above.
    suggest_via: Literal["worker", "api"] = "worker"
    # Recorded on each suggestion made on the worker path.
    suggest_local_model: str = "qwen3.8-27b-ud-q4_k_xl"
    suggest_timeout_s: int = Field(default=60, ge=5, le=600)
    suggest_poll_s: float = Field(default=5.0, ge=0.5, le=600)
    # The same request also asks for an English translation of a non-English
    # transcript, but only up to this many characters: the worker caps the
    # answer at 1024 tokens, and one cut off mid-JSON would cost the note its
    # suggestions. 2,000 covers a 60 s note in any script; 0 turns it off.
    suggest_translate_max_chars: int = Field(default=2000, ge=0, le=20_000)
    # AI-written descriptions of the animal in a sighting with no note (#160),
    # on the local model only (SUGGEST_VIA=worker, SUGGESTIONS_ENABLED). Off
    # until deliberately switched on.
    describe_enabled: bool = False
    # Descriptions for sightings from before (scripts/describe_backfill.py)
    # are handed out at most this many an hour, after all other work. 0
    # leaves any queued backfill waiting.
    describe_backfill_per_hour: int = Field(default=0, ge=0, le=10_000)
    # Today's model pass over transcripts made before it (scripts/
    # transcript_backfill.py, #176): at most this many an hour, after all
    # other model work. 0 leaves any queued backfill waiting.
    transcript_backfill_per_hour: int = Field(default=0, ge=0, le=10_000)
    media_max_audio_bytes: int = Field(default=8 * 1024 * 1024, gt=0, le=50 * 1024 * 1024)
    # Voice notes added to a sighting after it was uploaded (#156): this many
    # per sighting (or per capture, from its details sheet), on top of the
    # note recorded at upload.
    later_voice_notes_max: int = Field(default=5, ge=0, le=50)
    # "Wrong language? Redo in <yours>" (#169). Off until the DGX worker
    # honours the language hint: before that a redo would only hear the same
    # wrong language again.
    language_hints_enabled: bool = False

    # --- re-identification -------------------------------------------------
    # Candidate scope for a new sighting. Street dogs hold small territories,
    # so a wide radius mostly buys look-alike collisions.
    # 1 km. A free-roaming street dog's range is typically a few hundred metres
    # around a food source, so this is generous rather than tight, and every
    # extra kilometre mostly buys look-alike collisions from dogs that cannot
    # be the same animal. Narrow enough that the vector check is asked to
    # separate neighbours, not strangers.
    reid_radius_m: float = 1000.0
    # Added to reid_radius_m because the vicinity is measured between the two
    # sightings' grid cell centres, never from an exact point (app/matching.py
    # says why). Each point is at most half a cell diagonal from its centre, so
    # the two together can add a whole diagonal; widening by at least that
    # keeps every candidate the exact radius would have admitted.
    #
    # Unset, it follows map_coarsen_cell_m (`pair_slack_m` above: ~1428 m
    # for 1000 m cells), so the two cannot drift apart. Set, it may only be
    # larger -- startup refuses a value too small for the cell. Read it through
    # `reid_slack_m()`.
    reid_cell_slack_m: float | None = None
    reid_recent_days: int = 365

    # Two-threshold merge rule, on cosine similarity of L2-normalised
    # MiewID-msv3 vectors (1.0 = identical).
    #
    # THESE NUMBERS ARE NOT CALIBRATED. Observed on a handful of real captures:
    # same dog ~0.36, different dogs ~0.10-0.15 -- a real gap but far narrower
    # than offline benchmarks imply, and measured on kennel footage rather than
    # street sightings. The defaults below are deliberately conservative: auto
    # merge is effectively disabled (1.01 can never be reached) so every
    # plausible match goes to a human instead of being silently merged.
    # Fit these to real verdicts in `confirmations` before lowering.
    reid_auto_merge_min: float = 1.01   # >= this: link automatically
    reid_propose_min: float = 0.40      # >= this: engage a human
    reid_max_candidates: int = 5

    # WHY 0.40
    # --------
    # Lowered from 0.50 on street data (2026-10-23). Of 102 embedded sightings
    # in production, only 7 had any non-duplicate look-alike at >= 0.50, while
    # 45 sat between 0.40 and 0.50 -- 25 of those within reid_radius_m. The
    # best genuine pair ever measured scored 0.5532, so real re-sightings were
    # landing just under the bar and never reaching anyone. At 0.50 the queue
    # was nearly empty, which is the 0.71 failure below in a milder form.
    # The lab table puts 0.40 at 64.3% of true matches for 24.0% precision:
    # three in four prompts wrong, answered by a person looking at two photos.
    # Lowering it does not re-ask about sightings already resolved. Resolution
    # runs once per upload, and `backfill_embeddings.py --resolve` only
    # resolves sightings it has just embedded, so existing pairs stay unasked
    # until something re-resolves them.
    #
    # WHY 0.50 WAS CHOSEN, AND WHAT IT COST
    # -------------------------------------
    # Lowered from 0.71 once merging had a surface (#29, #30). At 0.71 this
    # system raises almost nothing -- two prompts in the measured run, both
    # wrong -- so a review queue built on it is empty on the first day and every
    # day after. A threshold nothing reaches is not conservative, it is off.
    #
    # 0.50 is the point where the exchange below stops being a coin flip: 22
    # prompts at 36.4% precision, the best precision anywhere on the curve. It
    # finds 28.6% of true matches rather than 89.3%, which is the deliberate
    # half of the trade -- a queue people trust and work through beats a longer
    # one they learn to ignore.
    #
    # This is expected to move again, and downward, once real verdicts exist.
    # The circularity is the whole problem: the numbers below come from lab
    # footage, fitting them properly needs street verdicts, and street verdicts
    # need a queue with something in it. 0.50 breaks that loop by accepting a
    # known-imperfect number long enough to collect the data that replaces it.
    # Refit against `confirmations` once a few hundred rows exist.
    #
    # 0.7122 is what two dogs who genuinely resemble each other score. Brandi
    # and cheetah are different animals that look alike, and the number is not
    # a fluke of shared lighting: the 0.7122 pair was photographed seven days
    # apart (2026-06-08 and 2026-06-15), while a same-day pair of the same two
    # dogs scored only 0.5625. The resemblance is stable across time, so this is
    # a real look-alike ceiling rather than the highest noise we happened to see.
    #
    # The rule it encodes -- below the ceiling at which two look-alikes are
    # indistinguishable, you cannot claim sameness, so do not ask -- is sound.
    # What the same run also shows is that no genuine pair ever got near it: the
    # best score between two sightings of the SAME dog was 0.5532.
    #
    #   threshold  prompts  true  false  precision   true matches found
    #      0.30      130     25    105      19.2%      89.3%
    #      0.40       75     18     57      24.0%      64.3%
    #      0.50       22      8     14      36.4%      28.6%
    #      0.55        8      2      6      25.0%       7.1%
    #      0.71        2      0      2       0.0%       0.0%
    #
    # At 0.71 this system raised two prompts, both wrong, and never linked two
    # sightings of the same dog -- re-ID contributed nothing at all. That was
    # defensible while there was no way to act on a proposal; it stopped being
    # defensible once there was.
    #
    # At 0.50 roughly two thirds of what surfaces is still wrong. That is the
    # cost, and it is why the reviewer is asked "same dog?" rather than told.
    # Move to ~0.40 to trade precision for recall (64.3% of true matches at
    # 24.0% precision); the table above is the exchange rate. Change it here,
    # not in code.
    #
    # WHERE THIS NUMBER CAME FROM, AND WHY IT EXPIRES
    # -----------------------------------------------
    # Every figure above comes from the Dognosis v2 clips: 10 dogs filmed in a
    # single indoor scent-detection room. Constant background, constant
    # lighting, fixed camera positions, animals in harnesses, and a population
    # skewed to a few breeds -- several beagles and several black labs, which is
    # why look-alikes are so prominent in it.
    #
    # Street sightings share none of that. Backgrounds, lighting, distance,
    # angle and weather all vary; free-roaming indies vary far more in coat,
    # markings and size than a kennel of beagles; and the population is much
    # larger, so genuine look-alikes are rarer per pair but more numerous
    # overall. Those pull in opposite directions and neither is measured. The
    # honest position is that 0.71 is a placeholder shaped by a lab dataset,
    # not a property of MiewID or of dogs.
    #
    # So: recalibrate weekly against real verdicts as they arrive. The data is
    # already being collected -- every row in `confirmations` is a labelled pair
    # (sighting, verdict) and `match_proposals.score` holds what the model said
    # about it. Fit the threshold to those two columns; do not port a number
    # from the research repo, and do not treat this default as evidence.

    # Below this many embedded frames, a sighting is thin evidence: one photo
    # matches the right dog 37% of the time, eight frames 83%. When a candidate
    # clears propose_min on a thin sighting, asking for a short clip is worth
    # more than asking for a yes/no the contributor cannot answer confidently.
    reid_thin_evidence_frames: int = 4

    # --- re-ID evaluation snapshot (scripts/reid_eval.py) -------------------
    # Per-statement ceiling inside the snapshot's read-only transaction, so a
    # pathological plan is cut off rather than holding a snapshot open for
    # hours. Overridable per run with --statement-timeout-ms.
    reid_eval_statement_timeout_ms: int = Field(default=120_000, ge=1_000)
    # How many index rows the ANN replay may walk per probe for a located
    # query before giving up, the stand-in for pgvector's iterative-scan cap
    # (hnsw.max_scan_tuples, default 20,000).
    reid_eval_ann_walk: int = Field(default=20_000, ge=50)

    # --- animal presence ---------------------------------------------------
    # A sighting whose photos score below this does not appear on /map, /dogs,
    # the public counts, or in re-ID candidate search. It stays in its owner's
    # /dex, and nothing is deleted.
    #
    # DELIBERATELY 0.0 -- the filter ships switched off. `dog_confidence` was
    # scored by two detectors that disagree badly (v8n scored a real dog at
    # 0.021 where 26x gives 0.800, see #67), so any number picked before the
    # corpus is rescored would hide real dogs. Choose it by walking
    # /moderation/animals from the bottom: where you stop being able to say
    # "no animal" is the threshold.
    animal_confidence_min: float = 0.0

    # The review queue's ceiling: `/moderation/animals` shows only sightings
    # scoring BELOW this. Nothing else reads it.
    #
    # A SECOND number about the same column, which is the exact confusion #67
    # was about -- so be clear which is which. `animal_confidence_min` decides
    # what the world sees and is still 0.0. This one decides only what a
    # moderator is asked to look at, changes nothing for anyone else, and is
    # safe to move at any time: the queue filters on it at request time, so
    # raising it surfaces more and lowering it surfaces less, with no effect
    # on a ruling already made.
    #
    # 0.60 because the queue exists to find where the detector starts being
    # wrong, and that is not up here -- on the measured corpus 0.60+ is the
    # confident bulk. Raise it if the boundary turns out to sit higher than
    # expected.
    animal_review_max: float = 0.60

    # --- upload screening (#181, app/screening.py) ----------------------------
    # Off: uploads go public as soon as they are saved, as before #181.
    screening_enabled: bool = True
    # Hold when a confident person box covers at least this share of a frame.
    # A guess until a pass over real uploads sets it: lower holds feeders'
    # photos, higher lets close-up selfies through.
    screening_person_area_min: float = 0.20
    # Hold when indoor-only furniture (app/scene.py) scores at least this.
    screening_indoor_min: float = 0.50
    # Hold a new account's uploads until this many of them have gone public
    # (screened clear or approved by a moderator). 0 turns the rule off, which
    # is the default (product decision 2026-11: new accounts do not wait for a
    # moderator, as in most apps; the person/indoor/detector/model holds still
    # apply to everyone). Set it above 0 to bring the new-account hold back.
    screening_trusted_after: int = Field(default=0, ge=0)
    # An upload still unscreened after this long (worker down, process
    # restarted) is put in front of a moderator as "not screened". It stays
    # hidden either way.
    screening_stale_s: int = 1800
    # The local model as a second look (app/model_screening.py): it can only
    # add a hold. On the local model only (SUGGEST_VIA=worker,
    # SUGGESTIONS_ENABLED), as a street photo is never sent to a third party.
    # Off until deliberately switched on, like descriptions.
    screening_model_enabled: bool = False
    # How long an upload the detector cleared waits, hidden, for the model.
    # After this it shows on the detector's verdict alone, so a model that is
    # down never blanks the map; a later "hold" from the model still takes
    # it back down.
    screening_model_wait_s: int = Field(default=600, ge=0, le=86_400)

    # --- aggregates --------------------------------------------------------
    # Which boundary scheme a public count is labelled with when the caller
    # does not say. A data question, not a code one: falling back from wards
    # to PIN codes is this line plus a loader run.
    area_default_kind: str = "bbmp_ward"

    # Small-cell suppression. An area is reported only if it clears BOTH.
    # Per kind, because the threshold protects a privacy property and that
    # property depends on cell size: a Bangalore PIN code and a BBMP ward
    # differ by roughly an order of magnitude in area, so one number cannot be
    # right for both. A global threshold would also silently become the wrong
    # number the moment the PIN-code fallback happened, with no code change to
    # notice it. JSON in the environment: AREA_MIN_SIGHTINGS='{"bbmp_ward":5}'
    area_min_sightings: dict[str, int] = {"bbmp_ward": 5, "pin_code": 20}
    area_min_observers: dict[str, int] = {"bbmp_ward": 2, "pin_code": 3}
    # Applied to any kind not named above, including one loaded tomorrow. A
    # new kind gets the ward defaults and should be given its own entry before
    # anything derived from it is published.
    area_min_sightings_default: int = 5
    area_min_observers_default: int = 2

    # --- place search (#80) -------------------------------------------------
    # OpenStreetMap's public Nominatim by default; its terms want an
    # identifying User-Agent with a contact. Point the URL at a self-hosted
    # Nominatim (or anything with the same /search reply) to move off it.
    geocode_url: str = "https://nominatim.openstreetmap.org/search"
    geocode_user_agent: str = "NammaIndies/1.0 (+https://nammaindies.org; nammaindies@gmail.com)"
    geocode_timeout_s: float = Field(default=8.0, gt=0, le=60)
    # Neighbourhood names for map cells (app/place_labels.py), from the same
    # provider's reverse endpoint, filled in by a background worker. Off, the
    # app shows coordinates as before and asks the provider nothing.
    geocode_reverse_url: str = "https://nominatim.openstreetmap.org/reverse"
    place_labels_enabled: bool = True
    place_labels_idle_s: float = Field(default=5.0, gt=0, le=3600)

    # --- rate limiting -----------------------------------------------------
    # Postgres-backed: shared across processes and retained across deploys.
    rate_limit_enabled: bool = True

    # A separate rolling cooldown, even when the fixed address window has room.
    auth_email_cooldown_s: int = Field(default=60, ge=1, le=3600)
    # Third failure starts at 5 seconds, doubling to 15 minutes. A blocked
    # request does not extend the block; an hour without failure resets it.
    auth_backoff_after: int = Field(default=3, ge=1, le=20)
    auth_backoff_base_s: int = Field(default=5, ge=1, le=60)
    auth_backoff_max_s: int = Field(default=900, ge=60, le=3600)
    auth_failure_window_s: int = Field(default=3600, ge=3600, le=86400)
    # Every route key is an IP, and one carrier NAT is many people: backoff on
    # an IP key starts only after this many failures in the window.
    auth_ip_backoff_after: int = Field(default=10, ge=1, le=100)
    # Sign-in link consumption: tokens are high-entropy, so no failure
    # backoff -- only this plain per-source window.
    rl_consume_times: int = Field(default=60, ge=1, le=10000)
    rl_consume_window_s: int = Field(default=900, ge=60, le=86400)
    # First-party SHA-256 proof-of-work, required on every passcode join.
    # No third-party script, cookie, service or transfer of visitor data.
    join_pow_bits: int = Field(default=16, ge=8, le=22)
    join_pow_ttl_s: int = Field(default=300, ge=30, le=600)
    # Added to join_pow_bits while the door-wide wrong-passcode budget below
    # is exhausted: every extra bit doubles the work, so +4 is ~16x per guess
    # for whoever is guessing, and seconds rather than minutes for a person.
    # The sum may not pass 22, the most the app's solver (and proof.consume)
    # will accept -- an older app handed more would refuse the challenge.
    join_pow_escalated_bits: int = Field(default=4, ge=0, le=14)
    # How long a client is told it has to solve an escalated challenge. The
    # app's solver stops at this deadline with "timed out -- try again or sign
    # in by email", so it bounds how long anyone, on any app version, sits on
    # "Checking...". The server still accepts a solution for join_pow_ttl_s.
    join_pow_escalated_wait_s: int = Field(default=120, ge=30, le=600)
    rl_join_challenge_times: int = Field(default=60, ge=1, le=1000)

    # Admission happens before multipart parsing, keyed by account, shared by
    # /sighting and /capture (voice-note and re-transcription doors have
    # buckets of their own at the same sizes). Replays of an accepted upload
    # and requests the route turns away (4xx) are refunded.
    rl_upload_hour_times: int = Field(default=60, ge=1, le=10000)
    rl_upload_day_times: int = Field(default=200, ge=1, le=100000)
    # Per source address (IPv6: per /64) and for the whole service, across
    # every guarded door. Generous: one carrier NAT is many field testers.
    rl_upload_ip_hour_times: int = Field(default=600, ge=1)
    rl_upload_global_hour_times: int = Field(default=5000, ge=1)
    abuse_signup_warn_hour: int = Field(default=20, ge=1)
    abuse_signin_warn_hour: int = Field(default=50, ge=1)
    abuse_upload_spike_hour: int = Field(default=20, ge=1)

    # Generous. Exists so a runaway client cannot spin the database, not to
    # ration anything.
    rl_stats_times: int = 60
    rl_stats_window_s: int = 60

    # Place search on the pick-on-a-map screen (#80). Per person, and loose:
    # a few tries to find a street is normal. The geocoder's own 1/s ceiling
    # is enforced separately, for the whole service, in routes/places.py.
    rl_places_times: int = 30
    rl_places_window_s: int = 60

    # Voice notes added after upload (#156). Per person: each one is a whisper
    # pass and a model pass on the shared GPU, so a runaway client must not
    # be able to queue hours of them. Far above anyone talking about dogs.
    rl_voice_note_times: int = 20
    # Blocking someone (#180): plenty for a person, too few to make blocking
    # the whole cohort a way to flood moderators' "blocked by" counts.
    rl_block_times: int = 30
    rl_block_window_s: int = 86400
    rl_voice_note_window_s: int = 3600

    # The reason rate limiting is in this change at all: this path had no
    # throttle of any kind and sits in front of production SES, so it was both
    # a cost exposure and a way to mail-bomb a third party.
    #
    # Two keys doing two different jobs, at two different tightnesses.
    #
    # Per address is the anti-mail-bomb control and stays tight: nobody's inbox
    # takes more than this however many machines ask.
    rl_email_addr_times: int = 5
    rl_email_addr_window_s: int = 900
    # Per IP is the anti-enumeration and cost control, and is deliberately
    # looser, because an IP here is not a person. Indian mobile carriers put
    # many subscribers behind one public address (CGNAT), and field testers
    # recruited over WhatsApp are on mobile data by definition -- at 5 per
    # quarter-hour the sixth tester to ask for a link during an onboarding
    # push gets a 429 they did nothing to earn. One office's wifi has the same
    # shape. 20 still caps a single source at 80 mails an hour, and per-address
    # above means the volume cannot be aimed at anyone.
    rl_email_ip_times: int = 20
    rl_email_ip_window_s: int = 900

    # A shared passcode with unlimited attempts is a shared passcode with no
    # passcode -- but only *failed* attempts are counted (see routes/join.py),
    # so this is a brute-force budget rather than a cap on how many people may
    # join from one carrier NAT in a quarter of an hour.
    rl_join_times: int = 10
    rl_join_window_s: int = 900
    # The same budget for the whole door, across every source. Exhausting it
    # does not shut the door: for the rest of the window every passcode join
    # needs join_pow_escalated_bits more proof-of-work, moderators see it on
    # the abuse-signals screen, and correct passcodes keep getting in.
    rl_join_global_wrong_times: int = Field(default=100, ge=1)
    rl_join_global_wrong_window_s: int = Field(default=3600, ge=60)
    # Successful passcode joins per source per day: a leaked code must not
    # let one source mint accounts without end.
    rl_join_success_ip_day_times: int = Field(default=50, ge=1)

    # Read the client IP from X-Real-IP, which Caddy sets from the real peer
    # and overwrites on every request (deploy/Caddyfile -- verified against
    # caddy:2 with a forged header).
    #
    # True by default, and that default is load-bearing rather than lax. In
    # the deployed topology the app publishes no ports and is reachable only
    # through the caddy service over the compose bridge, so
    # `request.client.host` is *Caddy's container IP* -- the same value for
    # every user on the internet. Defaulting to False there would not weaken
    # the limiter, it would collapse both IP-keyed buckets into one global
    # bucket: five login emails per fifteen minutes for the entire cohort,
    # and a sign-in path that locks out the sixth person to ask.
    #
    # Safe in dev and in tests because it is a fallback, not a requirement:
    # with no proxy there is no X-Real-IP to read and the peer address is
    # used. Set this to False only in a deployment where the app is reachable
    # without a proxy that overwrites the header -- there, and only there, a
    # caller could set it themselves.
    trust_proxy_header: bool = True

    # Sized for request handlers plus the background tasks that run after the
    # response; see the comment in main.py's lifespan.
    db_pool_min: int = 5
    db_pool_max: int = 30

    # How coarse another observer's sightings look on the map and on a dog
    # card. Also used for place-search bias, on the client and before a query
    # leaves the server (#208). Full precision is reserved for sightings you
    # photographed yourself.
    #
    # 1 km is a neighbourhood in Bangalore: enough to show where dogs are and
    # how varied they are, not enough to find one. The number is a product
    # judgement rather than a derived one, and it is here so it can move
    # without a code change. See app/precision.py for why this is a grid cell
    # and not a jittered point -- jitter averages away under refresh, and leaks
    # further the more sightings a dog has, which protects the best-documented
    # animals least.
    map_coarsen_cell_m: float = 1000.0

    s3_bucket: str = "indiedex-dev"

    # Where the pre-exported ONNX models live, inside s3_bucket. They are
    # gitignored and not baked into the image (~430 MB, and MiewID declares no
    # upstream licence), so the container fetches them on boot instead --
    # see scripts/fetch_models.py.
    models_s3_prefix: str = "models/"
    s3_access_key: str = "minio"
    s3_secret_key: str = "minio123"
    s3_region: str = "ap-south-1"

    def reid_slack_m(self) -> float:
        """How far the re-ID radius is widened; see reid_cell_slack_m."""
        if self.reid_cell_slack_m is None:
            return pair_slack_m(self.map_coarsen_cell_m)
        return self.reid_cell_slack_m

    @model_validator(mode="after")
    def _store_review_has_secret(self):
        secret = self.store_review_secret.get_secret_value()
        if self.store_review_enabled and (not secret.isascii() or not 32 <= len(secret) <= 512):
            raise ValueError("STORE_REVIEW_ENABLED requires a random ASCII STORE_REVIEW_SECRET of 32 to 512 characters")
        return self

    @model_validator(mode="after")
    def _escalated_proof_is_solvable(self):
        if self.join_pow_bits + self.join_pow_escalated_bits > 22:
            raise ValueError(
                f"join_pow_bits + join_pow_escalated_bits = "
                f"{self.join_pow_bits + self.join_pow_escalated_bits}; the app's solver "
                "accepts at most 22")
        return self

    @model_validator(mode="after")
    def _slack_covers_the_cell(self):
        floor = pair_slack_m(self.map_coarsen_cell_m)
        if self.reid_cell_slack_m is not None and self.reid_cell_slack_m < floor:
            raise ValueError(
                f"reid_cell_slack_m={self.reid_cell_slack_m} is too small for "
                f"map_coarsen_cell_m={self.map_coarsen_cell_m}; it must be at least "
                f"{floor:.0f} or unset"
            )
        return self


# --- fail closed on unset secrets ---------------------------------------
#
# Every secret below has a working dev default, which is what makes `uv run
# uvicorn app.main:app` work on a fresh clone. It is also the failure this
# guards: a missing line in the box's `.env` does not crash, it silently falls
# back to a value published in this public repo. `session_secret` is the one
# that matters most -- the session cookie is nothing but a signed observer id,
# so anyone who knows the default can mint a valid session for any observer in
# the database and read or write as them.
#
# There is no env var to remember, deliberately. Requiring `APP_ENV=prod` to
# arm this would reproduce the original bug one level up: forget that line and
# the guard silently disarms. Instead production is inferred from
# `public_base_url`, which must already be correct in production -- it is what
# magic links and photo URLs are signed against, and a wrong one is the
# documented "dangerous one" in the runbook. An app that believes it is
# reachable at a public URL is not a dev box.
#
# Fails at import, so it stops `alembic upgrade head` in the entrypoint before
# uvicorn is ever exec'd, rather than serving forgeable sessions.

_DEV_SECRETS = {
    "session_secret": "dev-session-secret",
    "magic_link_secret": "dev-magic-secret",
    "phone_hash_secret": "dev-phone-secret",
    "join_passcode": "dev-join",
}

_LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "[::1]", "testserver")


class InsecureDefaultSecret(RuntimeError):
    """A public deployment is still using a secret published in this repo."""


def is_public_deployment(public_base_url: str) -> bool:
    """True when the app believes the public internet can reach it.

    Empty or unparseable counts as local: this guard should refuse to boot a
    real deployment, not a malformed string.

    A private or loopback address is local too, and that case is not
    hypothetical -- README's phone-testing flow sets PUBLIC_BASE_URL to the
    developer's LAN IP so the handset can load photos and magic links. Treating
    192.168.x.x as "public" would refuse to start on exactly the setup the docs
    tell people to use, which is how a safety check gets deleted.
    """
    import ipaddress
    from urllib.parse import urlsplit

    host = urlsplit(public_base_url.strip()).hostname
    if not host:
        return False
    host = host.lower()
    if host in _LOCAL_HOSTS or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True  # a real hostname
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved)


def check_secrets(s: "Settings") -> None:
    """Refuse to run a public deployment on the dev defaults.

    Raises rather than warning. A warning in a container log is a thing nobody
    reads until after the incident, and the whole point of this check is that
    the insecure state is indistinguishable from the secure one at runtime.
    """
    if not is_public_deployment(s.public_base_url):
        return
    unset = sorted(
        name for name, dev_value in _DEV_SECRETS.items()
        if getattr(s, name) == dev_value
    )
    if not unset:
        return
    raise InsecureDefaultSecret(
        "refusing to start: "
        + ", ".join(n.upper() for n in unset)
        + f" still {'has' if len(unset) == 1 else 'have'} the dev default from "
        "app/config.py, and PUBLIC_BASE_URL="
        + s.public_base_url
        + " says this is a public deployment. Those defaults are published in a "
        "public repo; with SESSION_SECRET among them anyone can forge a session "
        "for any observer. Set them in the box's .env and redeploy."
    )


settings = Settings()
check_secrets(settings)
