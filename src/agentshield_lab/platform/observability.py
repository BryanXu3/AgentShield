"""OpenTelemetry SDK spans persisted with an allowlist of non-content attributes."""

import time

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

from .store import Store


class SafeExporter(SpanExporter):
    def __init__(self, store):
        self.store = store

    def export(self, spans):
        with self.store.connect(write=True) as db:
            for span in spans:
                attrs = dict(span.attributes or {})
                tenant = attrs.get("tenant", "")
                if not tenant:
                    continue
                identity = f"{span.context.trace_id:032x}:{span.context.span_id:016x}"
                Store.put(
                    db,
                    tenant,
                    "span",
                    identity,
                    {
                        "id": identity,
                        "name": span.name,
                        "duration_ms": (span.end_time - span.start_time) / 1e6,
                        "attributes": {
                            k: attrs[k] for k in ["tenant", "operation", "status"] if k in attrs
                        },
                        "time": time.time(),
                    },
                )
        return SpanExportResult.SUCCESS


def tracer_for(store):
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SafeExporter(store)))
    return provider, provider.get_tracer("agentshield-control")
