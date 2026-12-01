"""Database lifecycle and session factory shared by API and workers."""

from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .config import Settings
from .models import Base


class Database:
    def __init__(self, settings: Settings):
        opts = {"pool_pre_ping": True}
        if settings.database_url.startswith("sqlite"):
            opts["connect_args"] = {"timeout": 30}
        self.engine = create_async_engine(settings.database_url, **opts)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        if settings.database_url.startswith("sqlite"):

            @event.listens_for(self.engine.sync_engine, "connect")
            def sqlite_pragmas(connection, _record):
                cursor = connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=30000")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.close()

    async def create_schema(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def close(self) -> None:
        await self.engine.dispose()

