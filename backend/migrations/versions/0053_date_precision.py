"""How exactly a sighting's date is known.

Revision ID: 0053_date_precision
Revises: 0052_name_hidden

Akash, 2027-01-01: an old photo may be given a rough date ("summer 2023"), and
it is shown as rough, never as an invented day.

`captured_at` stays the one instant everything sorts by. For a rough date it is
the middle of the period, and this column says how wide the period is.
Every existing row is 'exact'. Downgrade drops the column, after which a rough
date would read as an exact one.
"""
from alembic import op

revision = "0053_date_precision"
down_revision = "0052_name_hidden"
branch_labels = None
depends_on = None

_TRIGGER = """
    CREATE OR REPLACE FUNCTION attach_legacy_capture() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.capture_id IS NULL THEN
            INSERT INTO captures(id,observer_id,client_token,kind,processing_state,captured_at,
                reported_at,geog,geo_source,geo_accuracy_m,attrs,published_at{column})
            VALUES(NEW.id,NEW.observer_id,NEW.client_token,'photo','legacy',NEW.captured_at,
                NEW.reported_at,NEW.geog,NEW.geo_source,NEW.geo_accuracy_m,NEW.attrs,now(){value});
            NEW.capture_id := NEW.id;
        END IF;
        RETURN NEW;
    END $$;
"""


def upgrade():
    for table in ("captures", "sightings"):
        op.execute(f"""ALTER TABLE {table} ADD COLUMN date_precision text NOT NULL DEFAULT 'exact'
            CHECK (date_precision IN ('exact','day','month','season','year'))""")
    op.execute(_TRIGGER.format(column=",date_precision", value=",NEW.date_precision"))


def downgrade():
    op.execute(_TRIGGER.format(column="", value=""))
    for table in ("sightings", "captures"):
        op.execute(f"ALTER TABLE {table} DROP COLUMN date_precision")
