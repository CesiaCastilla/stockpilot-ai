"""add agent run started_at

Revision ID: 7d2b9c4e1f30
Revises: 3c1d2e7f9a10
Create Date: 2026-12-04 12:00:00.000000

On AWS the agent runs in its own Lambda function, which may receive the same
task twice; started_at is set by the delivery that runs it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7d2b9c4e1f30"
down_revision: str | Sequence[str] | None = "3c1d2e7f9a10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("agent_runs", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    # Every run before this one was started in the API process right away.
    op.execute("UPDATE agent_runs SET started_at = created_at")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("agent_runs", "started_at")
