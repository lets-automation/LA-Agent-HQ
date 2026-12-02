"""Import every tool module so the registry is complete (imported by the runtime and the API)."""

from app.tools import claude_code, external, files, knowledge, leads, learning, missions, org, outreach, reports, tasks  # noqa: F401
