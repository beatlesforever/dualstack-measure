"""查询 A/AAAA 记录；查询耗时与 HTTP 测量分别保存。"""

from dataclasses import dataclass
from time import perf_counter

import dns.exception
import dns.resolver


@dataclass
class DnsResult:
    status: str
    addresses: list[str]
    elapsed_ms: float
    error: str = ""


def query_dns(resolver: dns.resolver.Resolver, domain: str, record_type: str,
              timeout_seconds: float) -> DnsResult:
    started = perf_counter()
    addresses = []
    error = ""
    try:
        answer = resolver.resolve(domain, record_type, lifetime=timeout_seconds, search=False)
        addresses = [record.address for record in answer]
        status = "ok"
    except dns.resolver.NoAnswer:
        status = "no_record"
    except dns.resolver.NXDOMAIN:
        status = "nxdomain"
    except dns.exception.Timeout as exc:
        status, error = "timeout", str(exc)
    except dns.resolver.NoNameservers as exc:
        status, error = "resolver_error", str(exc)
    return DnsResult(status, addresses, (perf_counter() - started) * 1000, error)

