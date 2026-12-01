"""Public asynchronous API for database exports."""

from .config import DatabaseConfig
from .database_transform import export_table
from .mysql.mysql_driver import MysqlDriver


class Transform:
    def __init__(self, config: DatabaseConfig):
        self.driver = MysqlDriver(config)

    async def __aenter__(self):
        await self.driver.create_connectivity_pool()
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        await self.close()

    async def close(self):
        await self.driver.close()

    async def list_tables(self) -> list[str]:
        return await self.driver.list_tables()

    async def export_table(self, table, destination, *, batch_size=1000, overwrite=False) -> int:
        """Write a JSON array and return the number of rows exported."""
        return await export_table(
            self.driver, table, destination, batch_size=batch_size, overwrite=overwrite
        )
