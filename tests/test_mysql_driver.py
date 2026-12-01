import asyncio
from contextlib import aclosing
import unittest
from unittest.mock import AsyncMock, Mock, patch

import aiomysql

from transformers.config import DatabaseConfig
from transformers.errors import ConfigurationError
from transformers.mysql import MysqlDriver


class AsyncResource:
    def __init__(self, value):
        self.value = value
        self.entered = 0
        self.exits = []

    async def __aenter__(self):
        self.entered += 1
        return self.value

    async def __aexit__(self, exc_type, exc_value, traceback):
        self.exits.append(exc_type)


class MysqlDriverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = DatabaseConfig(
            username="reader", password="secret", database_name="warehouse",
            host="db.example", port=3307,
        )
        self.cursor = Mock()
        self.cursor.execute = AsyncMock()
        self.cursor.fetchall = AsyncMock(return_value=(("customers",), ("orders",)))
        self.cursor.fetchmany = AsyncMock(side_effect=[[]])
        self.cursor_context = AsyncResource(self.cursor)
        self.connection = Mock()
        self.connection.cursor.return_value = self.cursor_context
        self.connection_context = AsyncResource(self.connection)
        self.pool = Mock(closed=False)
        self.pool.acquire.return_value = self.connection_context
        self.pool.wait_closed = AsyncMock()
        self.create_pool = AsyncMock(return_value=self.pool)
        self.patch_pool = patch(
            "transformers.mysql.mysql_driver.aiomysql.create_pool", self.create_pool
        )
        self.patch_pool.start()
        self.addCleanup(self.patch_pool.stop)
        self.driver = MysqlDriver(self.config)

    async def test_opens_live_pool_once_with_configuration(self):
        first = await self.driver.create_connectivity_pool()
        second = await self.driver.create_connectivity_pool()
        self.assertIs(first, self.pool)
        self.assertIs(second, first)
        self.create_pool.assert_awaited_once_with(
            host="db.example", port=3307, user="reader", password="secret",
            db="warehouse", charset="utf8mb4", autocommit=True,
            connect_timeout=10, minsize=1, maxsize=5,
        )
        self.pool.close.assert_not_called()
        await self.driver.close()
        await self.driver.close()
        self.pool.close.assert_called_once_with()
        self.pool.wait_closed.assert_awaited_once_with()

    async def test_concurrent_first_use_creates_only_one_pool(self):
        async def open_pool(**kwargs):
            await asyncio.sleep(0)
            return self.pool

        self.create_pool.side_effect = open_pool
        pools = await asyncio.gather(
            self.driver.create_connectivity_pool(), self.driver.create_connectivity_pool()
        )
        self.assertEqual(pools, [self.pool, self.pool])
        self.create_pool.assert_awaited_once()
        await self.driver.close()

    async def test_context_closes_pool_when_body_fails(self):
        with self.assertRaisesRegex(RuntimeError, "consumer failed"):
            async with self.driver as driver:
                self.assertIs(driver, self.driver)
                raise RuntimeError("consumer failed")
        self.pool.close.assert_called_once()
        self.pool.wait_closed.assert_awaited_once()

    async def test_failed_open_can_be_retried(self):
        self.create_pool.side_effect = [OSError("connection refused"), self.pool]
        with self.assertRaisesRegex(OSError, "connection refused"):
            await self.driver.create_connectivity_pool()
        self.pool.close.assert_not_called()
        self.assertIs(await self.driver.create_connectivity_pool(), self.pool)
        await self.driver.close()

    async def test_closed_driver_can_reopen(self):
        await self.driver.create_connectivity_pool()
        await self.driver.close()
        await self.driver.create_connectivity_pool()
        self.assertEqual(self.create_pool.await_count, 2)
        await self.driver.close()

    async def test_list_tables_opens_lazily_and_releases_resources(self):
        self.assertEqual(await self.driver.list_tables(), ["customers", "orders"])
        self.cursor.execute.assert_awaited_once_with("SHOW TABLES")
        self.connection.cursor.assert_called_once_with()
        self.assertEqual(self.cursor_context.exits, [None])
        self.assertEqual(self.connection_context.exits, [None])
        await self.driver.close()

    async def test_streams_multiple_batches_using_unbuffered_cursor(self):
        self.cursor.fetchmany.side_effect = [
            [{"id": 1}, {"id": 2}], [{"id": 3}], []
        ]
        rows = [row async for row in self.driver.iter_table("orders", batch_size=2)]
        self.assertEqual(rows, [{"id": 1}, {"id": 2}, {"id": 3}])
        self.connection.cursor.assert_called_once_with(aiomysql.SSDictCursor)
        self.cursor.execute.assert_awaited_once_with("SELECT * FROM `orders`")
        self.assertEqual(self.cursor.fetchmany.await_count, 3)
        self.assertEqual(self.cursor.fetchmany.await_args.args, (2,))
        self.assertEqual(self.cursor_context.exits, [None])
        self.assertEqual(self.connection_context.exits, [None])
        await self.driver.close()

    async def test_empty_table_yields_no_rows(self):
        self.assertEqual([row async for row in self.driver.iter_table("empty")], [])
        await self.driver.close()

    async def test_table_name_is_quoted_as_one_identifier(self):
        table = "odd`name; DROP TABLE users; --"
        self.assertEqual([row async for row in self.driver.iter_table(table)], [])
        self.cursor.execute.assert_awaited_once_with(
            "SELECT * FROM `odd``name; DROP TABLE users; --`"
        )
        await self.driver.close()

    async def test_invalid_names_and_batch_sizes_do_not_connect(self):
        for table in ("", "bad\x00name", None, 123):
            with self.subTest(table=table), self.assertRaises(ConfigurationError):
                await anext(self.driver.iter_table(table))
        for size in (0, -1, True, False, 1.5, "10", None):
            with self.subTest(batch_size=size), self.assertRaises(ConfigurationError):
                await anext(self.driver.iter_table("orders", size))
        self.create_pool.assert_not_awaited()

    async def test_query_error_releases_cursor_and_connection(self):
        self.cursor.execute.side_effect = RuntimeError("query failed")
        with self.assertRaisesRegex(RuntimeError, "query failed"):
            await anext(self.driver.iter_table("orders"))
        self.assertEqual(self.cursor_context.exits, [RuntimeError])
        self.assertEqual(self.connection_context.exits, [RuntimeError])
        await self.driver.close()

    async def test_closing_partial_iteration_releases_resources(self):
        self.cursor.fetchmany.side_effect = [[{"id": 1}, {"id": 2}], []]
        async with aclosing(self.driver.iter_table("orders")) as rows:
            self.assertEqual(await anext(rows), {"id": 1})
        self.assertEqual(self.cursor_context.exits, [GeneratorExit])
        self.assertEqual(self.connection_context.exits, [GeneratorExit])
        await self.driver.close()


if __name__ == "__main__":
    unittest.main()
