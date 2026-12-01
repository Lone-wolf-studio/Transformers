"""Opt-in integration coverage against a disposable MySQL test database.

Set TRANSFORMERS_TEST_MYSQL=1 and the MYSQL_* variables described in README.md.
The test creates a uniquely named table and always attempts to remove it.
"""

import base64
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4


@unittest.skipUnless(
    os.environ.get("TRANSFORMERS_TEST_MYSQL") == "1",
    "set TRANSFORMERS_TEST_MYSQL=1 to run against a disposable MySQL database",
)
class MySQLIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_export_preserves_mysql_values_across_batches_and_empty_table(self):
        # Import inside the opt-in test so ordinary discovery needs no live server.
        import aiomysql

        from transformers import DatabaseConfig, Transform

        config = DatabaseConfig(
            username=os.environ.get("MYSQL_USER", "root"),
            password=os.environ.get("MYSQL_PASSWORD", "test"),
            database_name=os.environ.get("MYSQL_DATABASE", "transformers_test"),
            host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
            port=int(os.environ.get("MYSQL_PORT", "3306")),
        )
        connection = await aiomysql.connect(
            host=config.host,
            port=config.port,
            user=config.username,
            password=config.password,
            db=config.database_name,
            charset="utf8mb4",
            autocommit=True,
        )
        # Only this generated identifier is interpolated into fixture SQL.
        table = "transformers_test_" + uuid4().hex
        quoted_table = "`" + table + "`"
        created_at = datetime(2026, 1, 2, 3, 4, 5, 123456)
        birth_date = date(2001, 2, 3)
        duration = timedelta(hours=1, minutes=2, seconds=3, microseconds=500000)
        payload = b"\x00\x80\xffbinary"
        try:
            async with connection.cursor() as cursor:
                await cursor.execute(
                    f"CREATE TABLE {quoted_table} ("
                    "id INT PRIMARY KEY, "
                    "name VARCHAR(100) CHARACTER SET utf8mb4, "
                    "price DECIMAL(18, 4), "
                    "created_at DATETIME(6), "
                    "birth_date DATE, "
                    "duration TIME(6), "
                    "payload BLOB, "
                    "optional_value VARCHAR(50) NULL)"
                )
                await cursor.executemany(
                    f"INSERT INTO {quoted_table} VALUES "
                    "(%s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        (
                            row_id,
                            "Café 日本語 🚀",
                            Decimal("12.3400"),
                            created_at,
                            birth_date,
                            duration,
                            payload,
                            None,
                        )
                        for row_id in (1, 2, 3)
                    ],
                )

            with tempfile.TemporaryDirectory() as directory:
                destination = Path(directory) / "rows.json"
                async with Transform(config) as transformer:
                    self.assertIn(table, await transformer.list_tables())
                    count = await transformer.export_table(
                        table, destination, batch_size=2
                    )
                    self.assertEqual(count, 3)
                    rows = json.loads(destination.read_text(encoding="utf-8"))
                    by_id = {row["id"]: row for row in rows}
                    self.assertEqual(set(by_id), {1, 2, 3})
                    self.assertEqual(len(rows), 3)
                    for row_id, row in by_id.items():
                        self.assertEqual(
                            row,
                            {
                                "id": row_id,
                                "name": "Café 日本語 🚀",
                                "price": "12.3400",
                                "created_at": "2026-01-02T03:04:05.123456",
                                "birth_date": "2001-02-03",
                                "duration": "3723.5",
                                "payload": {
                                    "$binary": base64.b64encode(payload).decode("ascii")
                                },
                                "optional_value": None,
                            },
                        )

                    async with connection.cursor() as cursor:
                        await cursor.execute(f"DELETE FROM {quoted_table}")
                    empty_destination = Path(directory) / "empty.json"
                    self.assertEqual(
                        await transformer.export_table(table, empty_destination), 0
                    )
                    self.assertEqual(
                        json.loads(empty_destination.read_text(encoding="utf-8")), []
                    )
        finally:
            try:
                async with connection.cursor() as cursor:
                    await cursor.execute(f"DROP TABLE IF EXISTS {quoted_table}")
            finally:
                connection.close()


if __name__ == "__main__":
    unittest.main()
