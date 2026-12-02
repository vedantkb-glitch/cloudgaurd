"""Add agent lifecycle and extended telemetry fields."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
revision="0002_agent_and_telemetry_fields"
down_revision="0001_initial"
branch_labels=None
depends_on=None
def upgrade():
    inspector = inspect(op.get_bind())
    agent_cols = {c["name"] for c in inspector.get_columns("agents")}
    telemetry_cols = {c["name"] for c in inspector.get_columns("telemetry")}
    if "token_expires_at" not in agent_cols: op.add_column("agents", sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True))
    if "revoked_at" not in agent_cols: op.add_column("agents", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))
    for name in ("disk_read", "disk_write", "uptime"):
        if name not in telemetry_cols: op.add_column("telemetry", sa.Column(name, sa.Float(), nullable=True))
    if "host_info" not in telemetry_cols: op.add_column("telemetry", sa.Column("host_info", sa.Text(), nullable=True))
def downgrade():
    inspector = inspect(op.get_bind())
    telemetry_cols = {c["name"] for c in inspector.get_columns("telemetry")}
    agent_cols = {c["name"] for c in inspector.get_columns("agents")}
    if "host_info" in telemetry_cols: op.drop_column("telemetry", "host_info")
    for name in ("uptime", "disk_write", "disk_read"):
        if name in telemetry_cols: op.drop_column("telemetry", name)
    if "revoked_at" in agent_cols: op.drop_column("agents", "revoked_at")
    if "token_expires_at" in agent_cols: op.drop_column("agents", "token_expires_at")
