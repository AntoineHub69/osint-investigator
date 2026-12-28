"""Index global des sociétés, personnes et adresses de tous les dossiers."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('index_nodes',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('key', sa.String(length=300), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('label', sa.String(length=300), nullable=False),
    sa.Column('siren', sa.String(length=9), nullable=True),
    sa.Column('is_root', sa.Boolean(), nullable=False),
    sa.Column('data', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('investigation_id', 'key', name='uq_index_node')
    )
    op.create_index(op.f('ix_index_nodes_key'), 'index_nodes', ['key'], unique=False)
    op.create_table('index_links',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('source_key', sa.String(length=300), nullable=False),
    sa.Column('target_key', sa.String(length=300), nullable=False),
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('role', sa.String(length=200), nullable=False),
    sa.Column('pourcentage', sa.Float(), nullable=True),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    for col in ('investigation_id', 'source_key', 'target_key'):
        op.create_index(op.f(f'ix_index_links_{col}'), 'index_links', [col], unique=False)


def downgrade() -> None:
    op.drop_table('index_links')
    op.drop_table('index_nodes')
