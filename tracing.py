"""Local SDK tracing. Only explicitly configured private OTLP destinations are used."""

import os
from contextvars import ContextVar
from contextlib import contextmanager
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from offline import endpoint

job = ContextVar("job", default=None)


class JobIds(RandomIdGenerator):
    def generate_trace_id(self):
        return int(job.get(), 16) if job.get() else super().generate_trace_id()


def create_provider():
    provider = TracerProvider(
        resource=Resource(
            {"service.name": "agentops", "service.namespace": "intranet"}
        ),
        id_generator=JobIds(),
        sampler=ALWAYS_ON,
    )
    url = os.getenv("AGENTOPS_OTLP_URL")
    if url:
        endpoint(url)
        import requests
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        class InternalSession(requests.Session):
            def send(self, request, **kwargs):
                endpoint(request.url)
                kwargs["allow_redirects"] = False
                return super().send(request, **kwargs)

        session = InternalSession()
        session.trust_env = False
        exporter = OTLPSpanExporter(
            endpoint=url,
            session=session,
            certificate_file=os.getenv("AGENTOPS_OTLP_CA") or True,
            headers={"Content-Type": "application/x-protobuf"},
            timeout=4,
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider


provider = create_provider()
tracer = provider.get_tracer("agentops.runtime")


def headers():
    carrier = {}
    TraceContextTextMapPropagator().inject(carrier)
    return carrier


@contextmanager
def activity(key, layer):
    token = job.set(key)
    try:
        with tracer.start_as_current_span(
            layer, record_exception=False, set_status_on_exception=False
        ) as span:
            try:
                yield span
                span.set_status(trace.StatusCode.OK)
            except Exception as exc:
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(trace.StatusCode.ERROR)
                raise
    finally:
        job.reset(token)
