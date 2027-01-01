"""Keep your name off what other people see.

Revision ID: 0052_name_hidden
Revises: 0051_place_labels

`observers.name_hidden` is the person's own choice, off by default: names show
as they always have until someone asks for theirs not to. It is read when a
surface is built, never copied onto a sighting, so turning it on covers every
past sighting at once and turning it off brings the name back.

Not null, so no surface has to decide what "unknown" means. Downgrade drops
the column, and with it everyone's choice: names show again.
"""
from alembic import op

revision = "0052_name_hidden"
down_revision = "0051_place_labels"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE observers ADD COLUMN name_hidden boolean NOT NULL DEFAULT false")


def downgrade():
    op.execute("ALTER TABLE observers DROP COLUMN name_hidden")
