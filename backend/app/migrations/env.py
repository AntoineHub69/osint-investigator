"""Environnement Alembic. Les migrations sont lancées par app.db.init_db au démarrage de l'API ; en ligne de commande :
`alembic -c app/migrations/alembic.ini upgrade head` depuis le dossier backend."""
from alembic import context

from app import models  # noqa: F401  (enregistre les tables)
from app.db import Base, engine

target_metadata = Base.metadata


def run(connection):
    context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=connection.dialect.name == "sqlite",
                      compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


given = context.config.attributes.get("connection")
if given is not None:
    run(given)
else:
    with engine.connect() as conn:
        run(conn)
        conn.commit()
