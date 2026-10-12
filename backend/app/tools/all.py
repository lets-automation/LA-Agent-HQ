"""Import every tool module so the registry is complete (imported by the runtime and the API)."""

from app.tools import org, tasks  # noqa: F401
