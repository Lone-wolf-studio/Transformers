"""Validated connection settings, with passwords excluded from repr output."""

from dataclasses import dataclass, field

from .errors import ConfigurationError


@dataclass(frozen=True)
class DatabaseConfig:
    username: str
    password: str = field(repr=False)
    database_name: str
    host: str = "localhost"
    port: int = 3306

    def __post_init__(self):
        for name in ("username", "database_name", "host"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise ConfigurationError(f"{name} must be a nonempty string without NUL characters")
        if not isinstance(self.password, str):
            raise ConfigurationError("password must be a string")
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 1 <= self.port <= 65535:
            raise ConfigurationError("port must be an integer between 1 and 65535")
