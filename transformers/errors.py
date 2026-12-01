"""Errors raised by Transformers configuration and export operations."""


class TransformError(Exception):
    """Base class for package-specific errors."""


class ConfigurationError(TransformError, ValueError):
    """Invalid database or export configuration."""
