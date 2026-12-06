"""Bounded, process-local metrics. No customer-derived labels."""
from __future__ import annotations

from contextvars import ContextVar

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

STAGES = frozenset({"inspect_assets", "understand", "plan", "bind_assets", "compile", "quality", "critique", "repair"})
ROUTES = frozenset({"/healthz", "/readyz", "/v1/models", "/v1/plans", "/v1/plans/{plan_id}",
                    "/v1/plans/{plan_id}/recompile", "/v1/plans/{plan_id}/keyframes", "/v1/plans/{plan_id}/revise-shot", "/v1/projects", "/v1/projects/{project_id}", "/metrics", "/docs", "/redoc", "/openapi.json"})
PROVIDERS = frozenset({"fake", "openai", "anthropic", "openrouter"})
REASONS = frozenset({"tenant_rate_limit", "tenant_concurrency_limit", "global_concurrency_limit"})
METHODS = frozenset({"GET", "POST", "OPTIONS", "HEAD", "PUT", "PATCH", "DELETE"})
BUCKETS = (0.005, 0.025, 0.1, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 180, 300)


def bounded(value: str, allowed: frozenset[str]) -> str:
    return value if value in allowed else "other"


class Metrics:
    def __init__(self) -> None:
        registry = self.registry = CollectorRegistry()
        self.http = Counter("director_http_requests_total", "Completed HTTP requests", ["method", "route", "status"], registry=registry)
        self.http_latency = Histogram("director_http_request_duration_seconds", "Time to response headers", ["method", "route"], buckets=BUCKETS, registry=registry)
        self.http_active = Gauge("director_http_in_flight", "Active HTTP requests before response headers", registry=registry)
        self.stage = Histogram("director_stage_duration_seconds", "Pipeline stage duration including errors", ["stage", "outcome"], buckets=BUCKETS, registry=registry)
        self.llm = Histogram("director_llm_call_duration_seconds", "Logical LLM attempts including validation", ["stage", "provider", "outcome"], buckets=BUCKETS, registry=registry)
        self.requested = Counter("director_llm_requested_output_tokens_total", "Requested output allowances", ["provider"], registry=registry)
        self.tokens = Counter("director_llm_reported_tokens_total", "Provider reported tokens; cache categories overlap input", ["provider", "kind"], registry=registry)
        self.usage = Counter("director_llm_usage_responses_total", "Logical attempts with or without reported usage", ["provider", "availability"], registry=registry)
        self.admission = Counter("director_admission_rejections_total", "Rejected admission attempts", ["reason"], registry=registry)
        self.replays = Counter("director_idempotency_replays_total", "Completed result replays", ["operation"], registry=registry)
        self.cleanup_failures = Counter("director_cleanup_failures_total", "Failed cleanup operations", ["operation"], registry=registry)

    def render(self) -> bytes:
        return generate_latest(self.registry)

    def observe_http(self, method: str, route: str, status: int, elapsed: float) -> None:
        method = bounded(method, METHODS)
        route = bounded(route, ROUTES)
        status_label = f"{status // 100}xx" if 100 <= status <= 599 else "other"
        self.http.labels(method, route, status_label).inc()
        self.http_latency.labels(method, route).observe(elapsed)


current_metrics: ContextVar[Metrics | None] = ContextVar("director_metrics", default=None)
