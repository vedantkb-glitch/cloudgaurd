"""Register the built-in CloudCart app and persist its events and OTLP signals."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0004_cloudcart_builtin_telemetry"
down_revision = "0003_application_instrumentation"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())

    if "applications" in tables:
        cols = {c["name"] for c in inspector.get_columns("applications")}
        if "builtin_key" not in cols:
            op.add_column("applications", sa.Column("builtin_key", sa.String(80), nullable=True))
        inspector = inspect(bind)
        indexes = {i["name"] for i in inspector.get_indexes("applications")}
        if "ix_applications_builtin_key" not in indexes:
            op.create_index("ix_applications_builtin_key", "applications", ["builtin_key"], unique=False)
        uniques = {tuple(u.get("column_names") or []) for u in inspect(bind).get_unique_constraints("applications")}
        if ("owner_id", "builtin_key") not in uniques:
            op.create_index("uq_app_owner_builtin_idx", "applications", ["owner_id", "builtin_key"], unique=True)

    if "application_telemetry" in tables:
        cols = {c["name"] for c in inspect(bind).get_columns("application_telemetry")}
        for name in ("cpu_percent", "memory_percent", "status_codes"):
            if name not in cols:
                op.add_column("application_telemetry", sa.Column(name, sa.Text() if name == "status_codes" else sa.Float(), nullable=True))

    if "cloudcart_events" not in tables:
        op.create_table(
            "cloudcart_events",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("app_id", sa.Integer(), sa.ForeignKey("applications.id"), nullable=False),
            sa.Column("event_id", sa.String(80), nullable=False),
            sa.Column("event_name", sa.String(80), nullable=False),
            sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("session_id", sa.String(80), nullable=False),
            sa.Column("request_id", sa.String(80), nullable=True),
            sa.Column("trace_id", sa.String(80), nullable=True),
            sa.Column("detail", sa.String(180), nullable=True),
            sa.Column("value", sa.Float(), nullable=True),
            sa.Column("attributes", sa.Text(), nullable=False, server_default="{}"),
            sa.UniqueConstraint("app_id", "event_id", name="uq_cloudcart_event_app_id"),
        )
        op.create_index("ix_cloudcart_events_app_id", "cloudcart_events", ["app_id"])
        op.create_index("ix_cloudcart_events_event_name", "cloudcart_events", ["event_name"])
        op.create_index("ix_cloudcart_events_recorded_at", "cloudcart_events", ["recorded_at"])
        op.create_index("ix_cloudcart_events_session_id", "cloudcart_events", ["session_id"])

    if "otel_signal_payloads" not in tables:
        op.create_table(
            "otel_signal_payloads",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("app_id", sa.Integer(), sa.ForeignKey("applications.id"), nullable=False),
            sa.Column("signal", sa.String(16), nullable=False),
            sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("content_type", sa.String(120), nullable=False),
            sa.Column("payload_b64", sa.Text(), nullable=False),
        )
        op.create_index("ix_otel_signal_payloads_app_id", "otel_signal_payloads", ["app_id"])
        op.create_index("ix_otel_signal_payloads_signal", "otel_signal_payloads", ["signal"])
        op.create_index("ix_otel_signal_payloads_received_at", "otel_signal_payloads", ["received_at"])


def downgrade():
    bind = op.get_bind()
    tables = set(inspect(bind).get_table_names())
    if "otel_signal_payloads" in tables:
        for name in ("ix_otel_signal_payloads_received_at", "ix_otel_signal_payloads_signal", "ix_otel_signal_payloads_app_id"):
            op.drop_index(name, table_name="otel_signal_payloads")
        op.drop_table("otel_signal_payloads")
    if "cloudcart_events" in tables:
        for name in ("ix_cloudcart_events_session_id", "ix_cloudcart_events_recorded_at", "ix_cloudcart_events_event_name", "ix_cloudcart_events_app_id"):
            op.drop_index(name, table_name="cloudcart_events")
        op.drop_table("cloudcart_events")
    if "application_telemetry" in tables:
        cols = {c["name"] for c in inspect(bind).get_columns("application_telemetry")}
        for name in ("status_codes", "memory_percent", "cpu_percent"):
            if name in cols:
                op.drop_column("application_telemetry", name)
    if "applications" in tables:
        app_indexes = {i["name"] for i in inspect(bind).get_indexes("applications")}
        if "uq_app_owner_builtin_idx" in app_indexes:
            op.drop_index("uq_app_owner_builtin_idx", table_name="applications")
        uniques = {u.get("name") for u in inspect(bind).get_unique_constraints("applications")}
        if "uq_app_owner_builtin" in uniques:
            with op.batch_alter_table("applications") as batch:
                batch.drop_constraint("uq_app_owner_builtin", type_="unique")
        if "ix_applications_builtin_key" in app_indexes:
            op.drop_index("ix_applications_builtin_key", table_name="applications")
        cols = {c["name"] for c in inspect(bind).get_columns("applications")}
        if "builtin_key" in cols:
            with op.batch_alter_table("applications") as batch:
                batch.drop_column("builtin_key")
