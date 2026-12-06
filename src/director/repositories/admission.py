"""Admission policy for authenticated plan mutations."""
from __future__ import annotations

from dataclasses import dataclass

from director.core.errors import AdmissionRejected


@dataclass(frozen=True)
class AdmissionLimits:
    requests_per_minute: int
    tenant_concurrency: int
    global_concurrency: int

    def check(self, *, admitted: int, tenant_active: int, global_active: int) -> None:
        if admitted >= self.requests_per_minute:
            raise AdmissionRejected("tenant_rate_limit", "Tenant request rate limit reached.", 60)
        if tenant_active >= self.tenant_concurrency:
            raise AdmissionRejected("tenant_concurrency_limit", "Tenant concurrency limit reached.", 2)
        if global_active >= self.global_concurrency:
            raise AdmissionRejected("global_concurrency_limit", "Director concurrency limit reached.", 2)
