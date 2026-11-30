"""Phase 9: multi-company. company_id on every company-owned table (existing rows -> the current company), and
names/keys unique per company instead of globally.

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

SCOPED = ["agent", "hire_request", "inbox_item", "goal", "task", "deliverable", "run", "approval", "conversation",
          "uploaded_file", "knowledge_doc", "memory", "lead", "llm_usage", "alert", "routine", "mcp_server", "skill",
          "eval_case", "feedback"]  # fmt: skip
# (table, old global unique constraint, old column(s), new per-company constraint, new columns)
UNIQUES = [
    ("agent", "uq_agent_name", ["name"], "uq_agent_company_name", ["company_id", "name"]),
    ("lead", "uq_lead_website_key", ["website_key"], "uq_lead_company_website", ["company_id", "website_key"]),
    ("lead", "uq_lead_phone_key", ["phone_key"], "uq_lead_company_phone", ["company_id", "phone_key"]),
    ("mcp_server", "uq_mcp_server_slug", ["slug"], "uq_mcp_server_company_slug", ["company_id", "slug"]),
    ("skill", "uq_skill_name", ["name"], "uq_skill_company_name", ["company_id", "name"]),
    ("alert", "uq_alert_key", ["key"], "uq_alert_company_key", ["company_id", "key"]),
]


def upgrade() -> None:
    bind = op.get_bind()
    company_id = bind.execute(sa.text("SELECT MIN(id) FROM company")).scalar()
    for table in SCOPED:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column("company_id", sa.Integer(), nullable=True))
        if company_id is not None:
            bind.execute(sa.text(f"UPDATE {table} SET company_id = :cid"), {"cid": company_id})  # noqa: S608 (fixed names)
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.alter_column("company_id", existing_type=sa.Integer(), nullable=False)
            batch_op.create_index(batch_op.f(f"ix_{table}_company_id"), ["company_id"], unique=False)
            batch_op.create_foreign_key(batch_op.f(f"fk_{table}_company_id_company"), "company", ["company_id"], ["id"], ondelete="CASCADE")
    for table, old, _old_cols, new, new_cols in UNIQUES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(old, type_="unique")
            batch_op.create_unique_constraint(new, new_cols)


def downgrade() -> None:
    for table, old, old_cols, new, _new_cols in UNIQUES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(new, type_="unique")
            batch_op.create_unique_constraint(old, old_cols)
    for table in SCOPED:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(f"fk_{table}_company_id_company", type_="foreignkey")
            batch_op.drop_index(f"ix_{table}_company_id")
            batch_op.drop_column("company_id")
