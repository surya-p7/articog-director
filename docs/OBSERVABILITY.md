# Operational observability

Enable the optional endpoint with DIRECTOR_METRICS_ENABLED=true and a distinct,
strong DIRECTOR_METRICS_TOKEN (minimum 16 characters). Scrape GET /metrics with
Authorization: Bearer <token>. Keep it on a private network, use TLS and secret
management. The endpoint is absent by default and excluded from OpenAPI.
Do not share the token with Studio clients or put it in a repository. Example:

    curl -H "Authorization: Bearer $DIRECTOR_METRICS_TOKEN" http://localhost:8000/metrics

The Prometheus registry is per app/process. Deploy one worker per scrape target;
do not put multiple workers behind one scrape address. Aggregate across targets
in Prometheus. Counters reset on restart. No multiprocess collector, exporter
service, tracing backend, tenant-level billing, or dashboard deployment is included.

Metrics cover HTTP status class and time to response headers, pipeline stage
duration/outcome, logical LLM attempt duration/outcome, requested output allowance,
provider-reported input/output/cache tokens and response coverage, admission
rejections, idempotency replays and cleanup failures. Failed and retried LLM
attempts are included. SDK internal retries and remote work after cancellation
are not visible. Fake or absent usage is counted as missing, not measured zero
consumption. Cache categories overlap input totals; do not sum them as separate
input charges. Direct engine invocations outside HTTP are not automatically
instrumented. Scrapes are excluded, as are preflights handled outside middleware.

Example PromQL (choose alert thresholds from real traffic):
- sum(rate(director_http_requests_total{status="5xx"}[5m]))
- histogram_quantile(0.95, sum by (le, route) (rate(director_http_request_duration_seconds_bucket[5m])))
- sum by (reason) (rate(director_admission_rejections_total[5m]))
- sum by (provider, availability) (rate(director_llm_usage_responses_total[5m]))
- sum(rate(director_cleanup_failures_total[5m]))

Only bounded route templates, methods, status classes, known stage/provider
labels and fixed outcomes are used. No prompts, URLs, IDs, tokens or tenant names
are metric labels. Director access logs now use bounded route templates rather
than raw paths; unexpected pipeline/API error logs omit exception text and
tracebacks. Request IDs are still logged, so clients must use opaque IDs, never
secrets. SDK, ASGI server, proxy and infrastructure logs remain separate privacy
boundaries; audit their configuration and disable sensitive request logging.
No external telemetry service is contacted. No production load test performed.

Route labels are classified from a fixed allowlist of known URL shapes rather than
relying on a router object being available in outer middleware. Dynamic plan IDs
are replaced by a constant template; unknown path shapes use other. Route shapes
can include rejected requests, so use the status class to distinguish outcomes.
