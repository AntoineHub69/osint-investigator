"""File d'attente et reprise, score global, état des sources, purge du cache."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('investigation_checkpoints',
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('key', sa.String(length=80), nullable=False),
    sa.Column('value', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('investigation_id', 'key')
    )
    op.add_column('http_cache', sa.Column('size', sa.Integer(), nullable=True))
    length = "octet_length(body)" if op.get_bind().dialect.name == "postgresql" else "length(body)"
    op.execute(f"UPDATE http_cache SET size = {length}")
    op.create_index(op.f('ix_http_cache_fetched_at'), 'http_cache', ['fetched_at'], unique=False)
    op.add_column('investigations', sa.Column('queued_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('investigations', sa.Column('lease_owner', sa.String(length=64), nullable=True))
    op.add_column('investigations', sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True))
    op.add_column('investigations', sa.Column('attempts', sa.Integer(), server_default='0', nullable=False))
    op.add_column('investigations', sa.Column('risk_score', sa.Integer(), nullable=True))
    op.add_column('investigations', sa.Column('risk_detail', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True))
    op.add_column('investigations', sa.Column('sources_state', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True))
    op.create_index(op.f('ix_investigations_queued_at'), 'investigations', ['queued_at'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_investigations_queued_at'), table_name='investigations')
    op.drop_column('investigations', 'sources_state')
    op.drop_column('investigations', 'risk_detail')
    op.drop_column('investigations', 'risk_score')
    op.drop_column('investigations', 'attempts')
    op.drop_column('investigations', 'lease_until')
    op.drop_column('investigations', 'lease_owner')
    op.drop_column('investigations', 'queued_at')
    op.drop_index(op.f('ix_http_cache_fetched_at'), table_name='http_cache')
    op.drop_column('http_cache', 'size')
    op.drop_table('investigation_checkpoints')
