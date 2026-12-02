"""Add separate application instrumentation credentials and telemetry."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
revision = "0003_application_instrumentation"
down_revision = "0002_agent_and_telemetry_fields"
branch_labels = None
depends_on = None

def upgrade():
    inspector=inspect(op.get_bind()); tables=set(inspector.get_table_names())
    if "instrumentation_credentials" not in tables:
        op.create_table("instrumentation_credentials",
            sa.Column("id",sa.Integer(),primary_key=True), sa.Column("app_id",sa.Integer(),sa.ForeignKey("applications.id"),nullable=False),
            sa.Column("token_hash",sa.String(128),nullable=False), sa.Column("runtime",sa.String(40)), sa.Column("framework",sa.String(80)),
            sa.Column("last_seen",sa.DateTime(timezone=True)), sa.Column("revoked_at",sa.DateTime(timezone=True)), sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        )
        op.create_index("ix_instrumentation_credentials_app_id","instrumentation_credentials",["app_id"],unique=True)
    if "application_telemetry" not in tables:
        op.create_table("application_telemetry",
            sa.Column("id",sa.Integer(),primary_key=True), sa.Column("app_id",sa.Integer(),sa.ForeignKey("applications.id"),nullable=False),
            sa.Column("recorded_at",sa.DateTime(timezone=True),nullable=False), sa.Column("requests_per_min",sa.Float()), sa.Column("exceptions",sa.Integer()),
            sa.Column("request_duration_ms",sa.Float()), sa.Column("http_4xx",sa.Integer()), sa.Column("http_5xx",sa.Integer()),
            sa.Column("endpoint",sa.String(500)), sa.Column("runtime",sa.String(40)), sa.Column("framework",sa.String(80)), sa.Column("source",sa.String(30),nullable=False,server_default="application"),
        )
        op.create_index("ix_application_telemetry_app_id","application_telemetry",["app_id"])
        op.create_index("ix_application_telemetry_recorded_at","application_telemetry",["recorded_at"])

def downgrade():
    op.drop_index("ix_application_telemetry_recorded_at",table_name="application_telemetry"); op.drop_index("ix_application_telemetry_app_id",table_name="application_telemetry"); op.drop_table("application_telemetry")
    op.drop_index("ix_instrumentation_credentials_app_id",table_name="instrumentation_credentials"); op.drop_table("instrumentation_credentials")
