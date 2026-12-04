from alembic import context
from sqlalchemy.engine import make_url

from nexus_server.config import Settings
from nexus_server.db import Base, build_engine

database_url = Settings.from_env().database_url
url = make_url(database_url)
is_sqlite = url.get_backend_name() == "sqlite"

if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, render_as_batch=is_sqlite)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = build_engine(database_url)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=Base.metadata,
                render_as_batch=is_sqlite,
                transactional_ddl=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
