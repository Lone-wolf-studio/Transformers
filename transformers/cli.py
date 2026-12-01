"""Command-line entry point for MySQL inspection and JSON export."""

import argparse
import asyncio
import getpass
import os
import sys

from pymysql import MySQLError

from .config import DatabaseConfig
from .errors import TransformError
from .transformer import Transform


def _parser():
    parser = argparse.ArgumentParser(description="Export MySQL tables to JSON.")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=3306)
    parser.add_argument("--user", required=True)
    parser.add_argument("--database", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list-tables", help="List tables and views in the database")
    export = commands.add_parser("export", help="Export one table as a JSON array")
    export.add_argument("table")
    export.add_argument("destination")
    export.add_argument("--batch-size", type=int, default=1000)
    export.add_argument("--overwrite", action="store_true")
    return parser


async def _run(args, password):
    config = DatabaseConfig(
        username=args.user, password=password, database_name=args.database,
        host=args.host, port=args.port,
    )
    async with Transform(config) as transformer:
        if args.command == "list-tables":
            for table in await transformer.list_tables():
                print(table)
        else:
            count = await transformer.export_table(
                args.table, args.destination, batch_size=args.batch_size, overwrite=args.overwrite
            )
            print(f"Exported {count} rows to {args.destination}")


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "export" and args.batch_size <= 0:
        parser.error("--batch-size must be a positive integer")
    password = os.environ.get("TRANSFORMERS_MYSQL_PASSWORD")
    try:
        if password is None:
            if not sys.stdin.isatty():
                parser.error("set TRANSFORMERS_MYSQL_PASSWORD when running noninteractively")
            password = getpass.getpass("MySQL password: ")
        asyncio.run(_run(args, password))
    except (MySQLError, OSError, TransformError, ValueError, TypeError, EOFError) as exc:
        # Server errors can contain input values. Never echo the supplied password.
        message = str(exc)
        if password:
            message = message.replace(password, "***")
        print(f"Error: {message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 130
    return 0
