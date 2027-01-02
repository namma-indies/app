"""Reports about what an animal is called.

Revision ID: 0055_name_reports
Revises: 0054_date_precision

A name is text one person writes and everyone sees, and until now the only
thing that could be reported was a sighting. One row per person per name per
animal, reopened if they report it again after a ruling. Keyed on the
normalised name (`app.names.name_key`) rather than a claim's id: two people's
"Kalu" are one name on the page, and a ruling is about the name.

`moderation_actions` learns the kind, so keeping or removing a name is in the
audit log like every other decision.
"""
from alembic import op

revision = "0055_name_reports"
down_revision = "0054_date_precision"
branch_labels = None
depends_on = None

_KINDS = "'sighting', 'observer', 'capture', 'grievance'"


def _kinds(kinds: str) -> None:
    op.execute("ALTER TABLE moderation_actions DROP CONSTRAINT moderation_actions_target_kind_check")
    # NOT VALID on the way down: the ledger is append-only, so rows of the new
    # kind stay and must not stop the downgrade.
    op.execute("ALTER TABLE moderation_actions ADD CONSTRAINT moderation_actions_target_kind_check "
               f"CHECK (target_kind IN ({kinds})) NOT VALID")


def upgrade():
    op.execute("""
        CREATE TABLE name_reports (
            individual_id uuid NOT NULL REFERENCES individuals(id),
            name_key text NOT NULL,
            reporter_id uuid NOT NULL REFERENCES observers(id),
            note text CHECK (length(note) <= 500),
            opened_at timestamptz NOT NULL DEFAULT now(),
            resolved_at timestamptz,
            PRIMARY KEY (individual_id, name_key, reporter_id)
        )""")
    op.execute("CREATE INDEX ix_name_reports_open ON name_reports (opened_at) WHERE resolved_at IS NULL")
    op.execute("CREATE INDEX ix_name_reports_reporter ON name_reports (reporter_id)")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON name_reports TO app_rw")
    _kinds(f"{_KINDS}, 'individual_name'")
    op.execute("ALTER TABLE moderation_actions VALIDATE CONSTRAINT moderation_actions_target_kind_check")


def downgrade():
    _kinds(_KINDS)
    op.execute("DROP TABLE name_reports")
