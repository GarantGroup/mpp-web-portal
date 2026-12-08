"""add resource_departments to projects

Revision ID: a8429f021abc
Revises: a4142aed2d97
Create Date: 2026-12-08 15:50:28.867747

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a8429f021abc'
down_revision: Union[str, Sequence[str], None] = 'a4142aed2d97'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Only the new column: calendar columns detected by autogenerate are managed by init_db._ensure_schema_columns
    op.add_column('projects', sa.Column('resource_departments', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('projects', 'resource_departments')
