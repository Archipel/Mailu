"""single sign-on identities coupled to a mailbox

Revision ID: 9e4b6d2a7c15
Revises: 7d2f1c0a9b31
Create Date: 2026-12-03 12:00:00

"""

# revision identifiers, used by Alembic.
revision = '9e4b6d2a7c15'
down_revision = '7d2f1c0a9b31'

from alembic import op
import sqlalchemy as sa


def upgrade():
    with op.batch_alter_table('user') as batch:
        batch.add_column(sa.Column('sso_identities', sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table('user') as batch:
        batch.drop_column('sso_identities')
