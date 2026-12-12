from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.engine import make_url


@asynccontextmanager
async def open_workflow_checkpointer(
    database_url: str,
) -> AsyncGenerator[BaseCheckpointSaver, None]:
    if database_url.startswith("sqlite"):
        yield InMemorySaver()
        return

    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    connection_url = make_url(database_url).set(drivername="postgresql")
    async with AsyncPostgresSaver.from_conn_string(
        connection_url.render_as_string(hide_password=False)
    ) as saver:
        await saver.setup()
        yield saver
