from alembic import context

from studio.config import get_settings
from studio.db import make_engine
from studio.models import Base, UtcDateTime


def _render(kind, value, _context):
    """Migrations must not depend on application code, so name the plain column type."""
    if kind == "type" and isinstance(value, UtcDateTime):
        return "sa.DateTime(timezone=True)"
    return False


engine = make_engine(get_settings().db_url)
with engine.connect() as connection:
    context.configure(
        connection=connection, target_metadata=Base.metadata,
        render_as_batch=engine.dialect.name == "sqlite", render_item=_render,
    )  # fmt: skip
    with context.begin_transaction():
        context.run_migrations()
