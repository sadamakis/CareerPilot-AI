"""Alembic environment. The application passes a connection; the command line opens its own."""

import sqlalchemy as sa
from alembic import context

from careerpilot.db import Base, UtcDateTime
from careerpilot.settings import load_settings


def _render(kind, item, autogen_context):
    if kind == "type" and isinstance(item, UtcDateTime):
        return "sa.DateTime(timezone=True)"
    return False


def _run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,  # SQLite cannot alter most columns in place.
        render_item=_render,
    )
    with context.begin_transaction():
        context.run_migrations()


if connection := context.config.attributes.get("connection"):
    _run(connection)
else:
    with sa.create_engine(load_settings().database_url).begin() as connection:
        _run(connection)
