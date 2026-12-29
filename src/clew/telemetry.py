"""OpenTelemetry spans and state-change events for ClewKit.

ClewKit depends only on ``opentelemetry-api``. Without an SDK the calls here do nothing, so a
host that does not use OpenTelemetry pays nothing. A host that does sets up its own SDK
(``pip install clewkit[otel]`` adds the SDK and an OTLP exporter) and sees ClewKit's spans in its
own traces, nested under whatever span is active when it calls ClewKit.

Helpers:

- ``span(name, **attributes)``: a span around one unit of work. Exceptions are recorded on it.
- ``traced(name)``: the same as a decorator. ``annotate(**attributes)`` adds attributes to the
  current span.
- ``state_change(what, before, after)``: a span event (and a log line) for a change of state.
- ``extract_context(carrier)``: continue a trace sent by another process (for example the
  ``_meta`` of an MCP request), so ClewKit's spans join the caller's trace.

Span names are ``clew.<area>.<action>``. _Attribute names start with ``clew.``. See AGENTS.md
("Observability") for when a span is required.
"""

from __future__ import annotations

import functools
import logging
import os
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError, version
from typing import ParamSpec, TypeVar

from opentelemetry import context as otel_context
from opentelemetry import propagate, trace
from opentelemetry.trace import Span

__all__ = [
    "annotate",
    "configure_from_env",
    "extract_context",
    "set_attributes",
    "span",
    "state_change",
    "trace_carrier",
    "traced",
]

_Attribute = str | bool | int | float
_P = ParamSpec("_P")
_R = TypeVar("_R")

_MAX_TEXT = 200
_log = logging.getLogger("clew.state")


@functools.cache
def _version() -> str:
    try:
        return version("clewkit")
    except PackageNotFoundError:
        return "0"


def _clean(value: object) -> _Attribute:
    """OpenTelemetry attributes are primitives. Anything else becomes short text."""
    if isinstance(value, bool | int | float):
        return value

    text = str(value)

    return text if len(text) <= _MAX_TEXT else text[: _MAX_TEXT - 1] + "…"


def set_attributes(target: Span, attributes: Iterable[tuple[str, object]]) -> None:
    """Set name and value pairs on ``target``, skipping ``None`` values."""
    for key, value in attributes:
        if value is not None:
            target.set_attribute(key, _clean(value))


@contextmanager
def span(name: str, **attributes: object) -> Iterator[Span]:
    """Run a block inside a span called ``name``. Keyword arguments become attributes.

    _Attribute names are written with ``_`` for ``.``: ``clew_intent_count=3`` sets
    ``clew.intent.count``. Use ``set_attributes`` for names that need an underscore.
    """
    tracer = trace.get_tracer("clewkit", _version())

    with tracer.start_as_current_span(name) as current:
        set_attributes(
            current, ((key.replace("_", "."), value) for key, value in attributes.items())
        )

        yield current


def annotate(**attributes: object) -> None:
    """Add attributes to the current span (names as in ``span``). Does nothing with no span."""
    current = trace.get_current_span()

    if current.is_recording():
        set_attributes(
            current, ((key.replace("_", "."), value) for key, value in attributes.items())
        )


def traced(name: str) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Decorator: run the function inside ``span(name)``."""

    def wrap(func: Callable[_P, _R]) -> Callable[_P, _R]:
        @functools.wraps(func)
        def inner(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            with span(name):
                return func(*args, **kwargs)

        return inner

    return wrap


def state_change(what: str, before: object, after: object, **attributes: object) -> None:
    """Record that ``what`` changed from ``before`` to ``after``.

    Adds a ``clew.state.change`` event to the current span (if recording) and logs it on the
    ``clew.state`` logger, so the change shows up even when no SDK is installed.
    """
    # Callers report both observations. Only a difference is a state change.
    if before == after:  # colint: ignore[API-001]
        return

    _log.info('"%s": "%s" -> "%s"', what, before, after)
    current = trace.get_current_span()

    if current.is_recording():
        fields: dict[str, _Attribute] = {
            "clew.state.what": what,
            "clew.state.before": _clean(before),
            "clew.state.after": _clean(after),
        }
        fields.update({key.replace("_", "."): _clean(v) for key, v in attributes.items()})
        current.add_event("clew.state.change", fields)


def configure_from_env(service_name: str = "clewkit") -> bool:
    """Send spans to an OTLP collector when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set.

    For ClewKit's own entry points (``clew`` and the MCP server). A host that embeds ClewKit
    sets up its own SDK instead and does not call this. Needs ``clewkit[otel]``. Returns True
    if an exporter was installed; False (and a warning) if unset or the extra is missing.
    """
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False

    try:
        # NOTE: needs the optional `otel` extra, so only OTLP export imports it.
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # type: ignore[import-not-found,unused-ignore]
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        logging.getLogger("clew").warning(
            "OTEL_EXPORTER_OTLP_ENDPOINT is set but clewkit[otel] is not installed"
        )

        return False

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)

    return True


def trace_carrier() -> dict[str, str]:
    """Pass the current span to a worker without copying unrelated baggage."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)

    return {k: v for k, v in carrier.items() if k in ("traceparent", "tracestate")}


@contextmanager
def extract_context(carrier: Mapping[str, str] | None) -> Iterator[None]:
    """Make spans started inside the block children of the trace in ``carrier``.

    ``carrier`` holds W3C headers (``traceparent``, ``tracestate``), for example the ``_meta``
    of an MCP request. ``None`` or an empty carrier changes nothing.
    """
    if not carrier:
        yield

        return

    token = otel_context.attach(propagate.extract(dict(carrier)))

    try:
        yield
    finally:
        otel_context.detach(token)
