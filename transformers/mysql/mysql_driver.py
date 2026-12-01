"""Async MySQL reads with an explicitly managed connection pool."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import aiomysql

from ..config import DatabaseConfig
from ..errors import ConfigurationError


class MysqlDriver:
    """Read a configured database, closing resources on context exit.

    A driver belongs to one event loop. Finish or close active table iterators
    before closing the driver; pool shutdown waits for acquired connections.
    """

    def __init__(self, config: DatabaseConfig):
        self.config = config
        self._pool = None
        self._pool_lock = asyncio.Lock()

    async def create_connectivity_pool(self):
        """Open the pool on first use and reuse it for subsequent operations."""
        async with self._pool_lock:
            if self._pool is None or self._pool.closed:
                self._pool = await aiomysql.create_pool(
                    host=self.config.host,
                    port=self.config.port,
                    user=self.config.username,
                    password=self.config.password,
                    db=self.config.database_name,
                    charset="utf8mb4",
                    autocommit=True,
                    connect_timeout=10,
                    minsize=1,
                    maxsize=5,
                )
            return self._pool

    async def close(self) -> None:
        """Close the pool and wait for all its connections to be released."""
        async with self._pool_lock:
            if self._pool is not None:
                self._pool.close()
                await self._pool.wait_closed()
                self._pool = None

    async def __aenter__(self):
        await self.create_connectivity_pool()
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        await self.close()

    async def list_tables(self) -> list[str]:
        """Return table and view names visible to the configured MySQL user."""
        pool = await self.create_connectivity_pool()
        async with pool.acquire() as connection:
            async with connection.cursor() as cursor:
                await cursor.execute("SHOW TABLES")
                return [row[0] for row in await cursor.fetchall()]

    async def iter_table(
        self, table: str, batch_size: int = 1000
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream a table's rows without buffering the full result in memory.

        ``table`` is a single identifier in the configured database, never SQL.
        Close this async generator when stopping iteration before exhaustion.
        """
        if not isinstance(table, str) or not table or "\x00" in table:
            raise ConfigurationError("table must be a non-empty name without NUL characters")
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0:
            raise ConfigurationError("batch_size must be a positive integer")

        quoted_table = "`" + table.replace("`", "``") + "`"
        pool = await self.create_connectivity_pool()
        async with pool.acquire() as connection:
            async with connection.cursor(aiomysql.SSDictCursor) as cursor:
                await cursor.execute(f"SELECT * FROM {quoted_table}")
                while rows := await cursor.fetchmany(batch_size):
                    for row in rows:
                        yield row
