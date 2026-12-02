"""Tracing with OpenTelemetry: a span per agent run (invoke_agent), model call (chat) and tool call (execute_tool),
named and tagged after the OpenTelemetry GenAI semantic conventions (gen_ai.*), plus `la.*` app attributes
(agent, purpose, cost, engine).

Off unless OTEL_EXPORTER_OTLP_ENDPOINT is set (any OTLP/HTTP collector: Grafana, Honeycomb, Jaeger, SigNoz…);
then spans are exported in the background. Everything here is a no-op when tracing is off.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator
from typing import Any

log = logging.getLogger(__name__)

_tracer: Any = None


def setup(*, exporter: Any = None, service_name: str | None = None) -> bool:
    """Start tracing. `exporter` (tests) or OTEL_EXPORTER_OTLP_ENDPOINT (production). Returns True when on."""
    global _tracer
    from app.config import get_settings

    s = get_settings()
    if exporter is None and not s.otel_exporter_otlp_endpoint:
        return False
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service_name or s.otel_service_name,
                                                        "service.version": s.app_version}))  # fmt: skip
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # endpoint/headers from the OTEL_* env vars
    _tracer = provider.get_tracer("la-agent-hq")
    if exporter is None:
        trace.set_tracer_provider(provider)
        log.info("OpenTelemetry tracing on → %s", s.otel_exporter_otlp_endpoint)
    return True


def shutdown() -> None:
    global _tracer
    _tracer = None


def _clean(attrs: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in attrs.items() if v is not None and isinstance(v, str | bool | int | float)}


@contextlib.contextmanager
def span(name: str, **attrs: Any) -> Iterator[Any]:
    """`with obs.span("chat claude-opus-5-5", **{"gen_ai.request.model": ...}) as sp:` (sp is None when off)."""
    if _tracer is None:
        yield None
        return
    with _tracer.start_as_current_span(name, attributes=_clean(attrs)) as sp:
        yield sp


def set_attrs(sp: Any, **attrs: Any) -> None:
    if sp is not None:
        sp.set_attributes(_clean(attrs))


def mark_error(sp: Any, message: str) -> None:
    if sp is not None:
        from opentelemetry.trace import Status, StatusCode

        sp.set_status(Status(StatusCode.ERROR, message[:300]))
        sp.set_attribute("error.type", "agent_error")
