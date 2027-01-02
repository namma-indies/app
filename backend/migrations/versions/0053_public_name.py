"""A name people choose, apart from the one sign-in gave them.

Revision ID: 0053_public_name
Revises: 0052_name_hidden

Nobody who signs up by email was ever asked for a name: the account took the
part of the address before the @, and everyone else was shown it. Testers who
joined with the passcode were told to type their email as the name, and that
was shown whole.

`display_name` stays as sign-in wrote it, because it is what finds a passcode
account when its person later signs in by email (auth/email_login.py).
`public_name` is what they chose to be called. What others see is worked out
from the two when a view is built (app/name_privacy.py), so nothing is
rewritten here. Downgrade drops the chosen names.
"""
from alembic import op

revision = "0053_public_name"
down_revision = "0052_name_hidden"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE observers ADD COLUMN public_name text "
               "CHECK (length(public_name) BETWEEN 1 AND 40)")


def downgrade():
    op.execute("ALTER TABLE observers DROP COLUMN public_name")
