"""Schéma des PR 1 à 21.

Les bases installées avant Alembic ont déjà ces tables : elles sont laissées telles quelles, seules les tables
absentes sont créées. La même commande convient donc à une base neuve et à la base de production."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    present = set(sa.inspect(bind).get_table_names())

    def create_table(name, *columns):
        if name not in present:
            op.create_table(name, *columns)

    def create_index(name, table, columns, unique):
        if table not in present:
            op.create_index(name, table, columns, unique=unique)

    create_table('act_citations',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('doc_url', sa.String(length=500), nullable=False),
    sa.Column('doc_kind', sa.String(length=40), nullable=False),
    sa.Column('doc_title', sa.String(length=500), nullable=False),
    sa.Column('doc_date', sa.String(length=10), nullable=True),
    sa.Column('owner_siren', sa.String(length=9), nullable=True),
    sa.Column('owner_label', sa.String(length=300), nullable=False),
    sa.Column('type', sa.String(length=10), nullable=False),
    sa.Column('label', sa.String(length=300), nullable=False),
    sa.Column('name_key', sa.String(length=200), nullable=False),
    sa.Column('siren', sa.String(length=9), nullable=True),
    sa.Column('naissance', sa.String(length=7), nullable=True),
    sa.Column('role', sa.String(length=200), nullable=False),
    sa.Column('statut', sa.String(length=12), nullable=False),
    sa.Column('page', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_act_citations_doc_url'), 'act_citations', ['doc_url'], unique=False)
    create_index(op.f('ix_act_citations_name_key'), 'act_citations', ['name_key'], unique=False)
    create_index(op.f('ix_act_citations_owner_siren'), 'act_citations', ['owner_siren'], unique=False)
    create_index(op.f('ix_act_citations_siren'), 'act_citations', ['siren'], unique=False)
    create_table('company_changes',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('siren', sa.String(length=9), nullable=False),
    sa.Column('label', sa.String(length=300), nullable=False),
    sa.Column('origin', sa.String(length=20), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=True),
    sa.Column('snapshot_id', sa.String(length=32), nullable=False),
    sa.Column('previous_snapshot_id', sa.String(length=32), nullable=True),
    sa.Column('previous_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('detected_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('kind', sa.String(length=30), nullable=False),
    sa.Column('severity', sa.String(length=10), nullable=False),
    sa.Column('title', sa.String(length=500), nullable=False),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('before', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('after', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_company_changes_detected_at'), 'company_changes', ['detected_at'], unique=False)
    create_index(op.f('ix_company_changes_investigation_id'), 'company_changes', ['investigation_id'], unique=False)
    create_index(op.f('ix_company_changes_siren'), 'company_changes', ['siren'], unique=False)
    create_table('company_snapshots',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('siren', sa.String(length=9), nullable=False),
    sa.Column('label', sa.String(length=300), nullable=False),
    sa.Column('origin', sa.String(length=20), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=True),
    sa.Column('taken_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('state', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_company_snapshots_investigation_id'), 'company_snapshots', ['investigation_id'], unique=False)
    create_index(op.f('ix_company_snapshots_siren'), 'company_snapshots', ['siren'], unique=False)
    create_index(op.f('ix_company_snapshots_taken_at'), 'company_snapshots', ['taken_at'], unique=False)
    create_table('elected_officials',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('match_key', sa.String(length=160), nullable=False),
    sa.Column('nom', sa.String(length=120), nullable=False),
    sa.Column('prenom', sa.String(length=120), nullable=False),
    sa.Column('date_naissance', sa.String(length=10), nullable=True),
    sa.Column('mandat', sa.String(length=80), nullable=False),
    sa.Column('fonction', sa.String(length=200), nullable=True),
    sa.Column('territoire', sa.String(length=200), nullable=True),
    sa.Column('code_territoire', sa.String(length=20), nullable=True),
    sa.Column('debut_mandat', sa.String(length=10), nullable=True),
    sa.Column('profession', sa.String(length=120), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_elected_officials_match_key'), 'elected_officials', ['match_key'], unique=False)
    create_table('http_cache',
    sa.Column('key', sa.String(length=64), nullable=False),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('status_code', sa.Integer(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('key')
    )
    create_table('investigations',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('query', sa.String(length=300), nullable=False),
    sa.Column('root_siren', sa.String(length=9), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('depth', sa.Integer(), nullable=False),
    sa.Column('options', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('progress', sa.Integer(), nullable=False),
    sa.Column('log', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('summary_engine', sa.String(length=100), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_investigations_root_siren'), 'investigations', ['root_siren'], unique=False)
    create_table('lobbyist_people',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('match_key', sa.String(length=160), nullable=False),
    sa.Column('nom', sa.String(length=120), nullable=False),
    sa.Column('prenom', sa.String(length=120), nullable=False),
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('fonction', sa.String(length=200), nullable=True),
    sa.Column('organisation', sa.String(length=300), nullable=False),
    sa.Column('siren', sa.String(length=9), nullable=True),
    sa.Column('hatvp_id', sa.String(length=40), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_lobbyist_people_match_key'), 'lobbyist_people', ['match_key'], unique=False)
    create_table('lobbyists',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('siren', sa.String(length=9), nullable=True),
    sa.Column('name_key', sa.String(length=200), nullable=False),
    sa.Column('denomination', sa.String(length=300), nullable=False),
    sa.Column('categorie', sa.String(length=200), nullable=True),
    sa.Column('hatvp_id', sa.String(length=40), nullable=True),
    sa.Column('client_de', sa.String(length=300), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_lobbyists_name_key'), 'lobbyists', ['name_key'], unique=False)
    create_index(op.f('ix_lobbyists_siren'), 'lobbyists', ['siren'], unique=False)
    create_table('referentials',
    sa.Column('name', sa.String(length=40), nullable=False),
    sa.Column('loaded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('rows', sa.Integer(), nullable=False),
    sa.Column('source_url', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('details', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.PrimaryKeyConstraint('name')
    )
    create_table('users',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('email', sa.String(length=200), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('password_hash', sa.String(length=300), nullable=False),
    sa.Column('is_admin', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_users_email'), 'users', ['email'], unique=True)
    create_table('watches',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('siren', sa.String(length=9), nullable=False),
    sa.Column('label', sa.String(length=300), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=True),
    sa.Column('emails', sa.String(length=500), nullable=False),
    sa.Column('baseline', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_watches_siren'), 'watches', ['siren'], unique=True)
    create_table('alerts',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('watch_id', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('kind', sa.String(length=30), nullable=False),
    sa.Column('severity', sa.String(length=10), nullable=False),
    sa.Column('title', sa.String(length=500), nullable=False),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('read', sa.Boolean(), nullable=False),
    sa.Column('emailed', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['watch_id'], ['watches.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_alerts_watch_id'), 'alerts', ['watch_id'], unique=False)
    create_table('entities',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('key', sa.String(length=200), nullable=False),
    sa.Column('label', sa.String(length=300), nullable=False),
    sa.Column('siren', sa.String(length=9), nullable=True),
    sa.Column('depth', sa.Integer(), nullable=False),
    sa.Column('is_root', sa.Boolean(), nullable=False),
    sa.Column('expanded', sa.Boolean(), nullable=False),
    sa.Column('data', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('source_ids', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('risk_score', sa.Float(), nullable=False),
    sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('investigation_id', 'key', name='uq_entity_key')
    )
    create_index(op.f('ix_entities_investigation_id'), 'entities', ['investigation_id'], unique=False)
    create_index(op.f('ix_entities_siren'), 'entities', ['siren'], unique=False)
    create_table('source_records',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('connector', sa.String(length=50), nullable=False),
    sa.Column('source_name', sa.String(length=200), nullable=False),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('public_url', sa.Text(), nullable=True),
    sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status_code', sa.Integer(), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('payload', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_source_records_investigation_id'), 'source_records', ['investigation_id'], unique=False)
    create_table('documents',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('entity_id', sa.String(length=32), nullable=True),
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('title', sa.String(length=500), nullable=False),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('date', sa.Date(), nullable=True),
    sa.Column('publisher', sa.String(length=200), nullable=True),
    sa.Column('excerpt', sa.Text(), nullable=True),
    sa.Column('qualification', sa.String(length=40), nullable=True),
    sa.Column('homonym_risk', sa.String(length=20), nullable=True),
    sa.Column('data', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('source_id', sa.String(length=32), nullable=True),
    sa.ForeignKeyConstraint(['entity_id'], ['entities.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_documents_investigation_id'), 'documents', ['investigation_id'], unique=False)
    create_table('events',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('entity_id', sa.String(length=32), nullable=True),
    sa.Column('date', sa.Date(), nullable=True),
    sa.Column('category', sa.String(length=50), nullable=False),
    sa.Column('title', sa.String(length=500), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('data', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('source_id', sa.String(length=32), nullable=True),
    sa.ForeignKeyConstraint(['entity_id'], ['entities.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_events_investigation_id'), 'events', ['investigation_id'], unique=False)
    create_table('financials',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('entity_id', sa.String(length=32), nullable=False),
    sa.Column('fiscal_year_end', sa.Date(), nullable=False),
    sa.Column('metrics', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('source_id', sa.String(length=32), nullable=True),
    sa.ForeignKeyConstraint(['entity_id'], ['entities.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('entity_id', 'fiscal_year_end', name='uq_fin')
    )
    create_index(op.f('ix_financials_investigation_id'), 'financials', ['investigation_id'], unique=False)
    create_table('red_flags',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('entity_id', sa.String(length=32), nullable=True),
    sa.Column('code', sa.String(length=60), nullable=False),
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('severity', sa.String(length=10), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('evidence', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('source_ids', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.ForeignKeyConstraint(['entity_id'], ['entities.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    create_index(op.f('ix_red_flags_investigation_id'), 'red_flags', ['investigation_id'], unique=False)
    create_table('relations',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('investigation_id', sa.String(length=32), nullable=False),
    sa.Column('source_id', sa.String(length=32), nullable=False),
    sa.Column('target_id', sa.String(length=32), nullable=False),
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('role', sa.String(length=200), nullable=False),
    sa.Column('data', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('source_ids', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_id'], ['entities.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['target_id'], ['entities.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('investigation_id', 'source_id', 'target_id', 'kind', 'role', name='uq_rel')
    )
    create_index(op.f('ix_relations_investigation_id'), 'relations', ['investigation_id'], unique=False)

    if bind.dialect.name == "postgresql":
        for table in ("documents", "events"):  # colonne créée à tort en NOT NULL par une version précédente
            if table in present:
                op.alter_column(table, "date", nullable=True)


def downgrade() -> None:
    raise RuntimeError("Migration initiale : un retour en arrière supprimerait toutes les données")
