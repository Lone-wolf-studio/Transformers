"""Streaming JSON exports with atomic destination publication."""

import base64
from contextlib import aclosing
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile


def _json_default(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        seconds = Decimal(value.days * 86400 + value.seconds)
        seconds += Decimal(value.microseconds) / Decimal(1_000_000)
        return format(seconds, "f")
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$binary": base64.b64encode(value).decode("ascii")}
    raise TypeError(f"Cannot export values of type {type(value).__name__} to JSON")


async def export_table(driver, table, destination, *, batch_size=1000, overwrite=False) -> int:
    """Publish a complete JSON file; on failure remove only our temporary file.

    The temporary file is on the destination filesystem. A hard link publishes
    without replacing an existing path; os.replace handles explicit overwrites.
    """
    destination = Path(destination)
    if not overwrite and os.path.lexists(destination):
        raise FileExistsError(f"Destination already exists: {destination}")
    temporary = None
    count = 0
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", delete=False,
            dir=destination.parent, prefix=f".{destination.name}.", suffix=".tmp",
        ) as output:
            temporary = Path(output.name)
            output.write("[\n")
            async with aclosing(driver.iter_table(table, batch_size=batch_size)) as rows:
                async for row in rows:
                    encoded = json.dumps(row, default=_json_default, ensure_ascii=False, allow_nan=False)
                    if count:
                        output.write(",\n")
                    output.write("  " + encoded)
                    count += 1
            output.write("\n]\n")
            output.flush()
            os.fsync(output.fileno())
        if overwrite:
            os.replace(temporary, destination)
        else:
            os.link(temporary, destination)
        return count
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
