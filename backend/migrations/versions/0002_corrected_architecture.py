"""Add corrected architecture columns (audit_mode, owner_user_id, authorized_sources, plan revisions, verification, data coverage)."""

from alembic import op
import sqlalchemy as sa

revision = "0002_corrected_architecture"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def _existing_cols(bind, table_name: str) -> set[str]:
    insp = sa.inspect(bind)
    if table_name not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table_name)}


def _add_if_missing(bind, table: str, col: sa.Column) -> None:
    if col.name not in _existing_cols(bind, table):
        op.add_column(table, col)


def upgrade() -> None:
    bind = op.get_bind()

    # Client
    _add_if_missing(bind, "clients", sa.Column("owner_user_id", sa.String(64), nullable=True))
    _add_if_missing(bind, "clients", sa.Column("audit_mode", sa.String(16), nullable=False, server_default="demo"))
    _add_if_missing(bind, "clients", sa.Column("social_posts_json", sa.JSON(), nullable=False, server_default="[]"))
    _add_if_missing(bind, "clients", sa.Column("authorized_sources_json", sa.JSON(), nullable=False, server_default="{}"))

    # Plan
    _add_if_missing(bind, "plans", sa.Column("status", sa.String(32), nullable=False, server_default="pending_approval"))
    _add_if_missing(bind, "plans", sa.Column("planner_engine", sa.String(32), nullable=False, server_default="deterministic"))
    _add_if_missing(bind, "plans", sa.Column("revision_feedback", sa.Text(), nullable=True))

    # Run
    _add_if_missing(bind, "runs", sa.Column("audit_mode", sa.String(16), nullable=False, server_default="demo"))
    _add_if_missing(bind, "runs", sa.Column("review_required", sa.Boolean(), nullable=False, server_default=sa.false()))
    _add_if_missing(bind, "runs", sa.Column("review_decisions_json", sa.JSON(), nullable=False, server_default="[]"))
    _add_if_missing(bind, "runs", sa.Column("verification_json", sa.JSON(), nullable=True))
    _add_if_missing(bind, "runs", sa.Column("human_reviewed_at", sa.DateTime(timezone=True), nullable=True))

    # Task
    _add_if_missing(bind, "tasks", sa.Column("measured_duration_sec", sa.Float(), nullable=True))
    _add_if_missing(bind, "tasks", sa.Column("retry_policy_json", sa.JSON(), nullable=False, server_default="{}"))
    _add_if_missing(bind, "tasks", sa.Column("tool_calls_json", sa.JSON(), nullable=False, server_default="[]"))

    # Report
    _add_if_missing(bind, "reports", sa.Column("audit_mode", sa.String(16), nullable=False, server_default="demo"))
    _add_if_missing(bind, "reports", sa.Column("data_coverage_json", sa.JSON(), nullable=False, server_default="[]"))
    _add_if_missing(bind, "reports", sa.Column("verification_json", sa.JSON(), nullable=True))

    # Widen evidence code columns on PostgreSQL (SQLite does not enforce VARCHAR length or support ALTER COLUMN TYPE)
    if bind.dialect.name == "postgresql":
        for table, col_name in (
            ("evidence", "code"),
            ("peer_requests", "evidence_code"),
            ("findings", "peer_context_code"),
        ):
            if col_name in _existing_cols(bind, table):
                op.alter_column(
                    table,
                    col_name,
                    type_=sa.String(24),
                    existing_type=sa.String(16),
                    existing_nullable=(col_name != "code"),
                )


def downgrade() -> None:
    # Additive migration; downgrade intentionally omits destructive drops on live data.
    pass
