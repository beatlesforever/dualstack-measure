"""验证榜单版本来源、排名分组与批量统计的实际含义。"""

import pytest

from dualstack.platform.analytics import analyze


def record(domain="a.example", protocol="IPv4", round_number=1, success=True, rank=1,
           dataset_id=1, task_id="task1", attempted=True, attempt=1, ttfb=100):
    return {"domain": domain, "protocol": protocol, "round_number": round_number,
            "task_id": task_id, "run_id": task_id, "dataset_id": dataset_id, "rank": rank,
            "dataset_name": "榜单一" if dataset_id == 1 else "榜单二", "source": "Tranco",
            "list_id": "LIST1" if dataset_id == 1 else "LIST2", "list_date": "2026-11-13",
            "measured_at": f"2026-11-13T08:{round_number:02d}:00+00:00",
            "address_index": 0, "attempt_number": attempt, "attempted": attempted,
            "selected_ip": "192.0.2.1" if protocol == "IPv4" else "2001:db8::1",
            "dns_status": "ok" if attempted else "no_record",
            "access_success": success if attempted else None,
            "tcp_connected": success if attempted else None, "tls_connected": success if attempted else None,
            "response_received": success if attempted else None, "timed_out": not success if attempted else None,
            "ttfb_ms": ttfb if success and attempted else None, "tcp_connect_ms": 10 if attempted else None,
            "tls_handshake_ms": 20 if attempted else None, "request_total_ms": 200 if attempted else None,
            "outcome": "dns_no_record" if not attempted else "success" if success else "timeout"}


def test_sources_preserve_versions_and_rank_groups_use_latest_observation():
    result = analyze([record(), record(protocol="IPv6"),
                      record(dataset_id=2, rank=150, task_id="task2", round_number=2),
                      record(domain="b.example", rank=5000)])
    assert [(s["dataset_id"], s["sites"], s["observations"]) for s in result["sources"]] == [(1, 2, 3), (2, 1, 1)]
    groups = {g["label"]: g for g in result["rank_groups"]}
    assert groups["1–100"]["sites"] == 0
    assert groups["101–1,000"] == {"label": "101–1,000", "sites": 1, "dualstack": 1}
    assert groups["1,001–10,000"]["sites"] == 1
    assert "categories" not in result
    assert "类别" not in result["deployment"][0]


def test_site_statistics_keep_failed_requests_and_ignore_retries_in_denominator():
    result = analyze([record(ttfb=100), record(round_number=2, success=False),
                      record(round_number=2, attempt=2, ttfb=900), record(round_number=3, ttfb=300),
                      record(protocol="IPv6", attempted=False)])
    by_protocol = {r["协议"]: r for r in result["websites"]}
    ipv4, ipv6 = by_protocol["IPv4"], by_protocol["IPv6"]
    assert ipv4["请求数"] == 3 and ipv4["访问成功数"] == 2
    assert ipv4["访问成功率(%)"] == pytest.approx(200 / 3)
    assert ipv4["TTFB中位数(ms)"] == 200 and ipv4["TTFB_P95(ms)"] == 290
    assert ipv4["TTFB标准差(ms)"] == pytest.approx(141.4213562373)
    assert ipv6["请求数"] == 0 and ipv6["访问成功率(%)"] is None
    assert result["endpoints"][0]["first_successes"] == 2
    assert result["endpoints"][0]["final_successes"] == 3
    assert result["endpoints"][0]["retry_attempts"] == 1


def test_all_dns_failures_have_no_fabricated_performance_values():
    result = analyze([record(attempted=False), record(protocol="IPv6", attempted=False)])
    assert result["requests"] == 0 and result["pairs"] == []
    assert all(row["TTFB_P95(ms)"] is None for row in result["websites"])
