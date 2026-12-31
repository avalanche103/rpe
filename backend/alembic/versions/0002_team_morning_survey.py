"""team morning questionnaires

Revision ID: 0002_team_morning_survey
Revises: 0001_initial
Create Date: 2026-12-30
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_team_morning_survey"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("questionnaires") as batch:
        batch.add_column(sa.Column("team_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_questionnaires_team_id", "teams", ["team_id"], ["id"])
    with op.batch_alter_table("questions") as batch:
        batch.add_column(sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table("questions") as batch:
        batch.drop_column("is_active")
    with op.batch_alter_table("questionnaires") as batch:
        batch.drop_constraint("fk_questionnaires_team_id", type_="foreignkey")
        batch.drop_column("team_id")
