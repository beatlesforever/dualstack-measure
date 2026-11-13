"""用明确的小样本验证统计分母、同轮配对和连续失败。"""

import pandas as pd
import pytest

from dualstack.analysis import (deployment_table, dualstack_observations,
                                paired_samples, protocol_summary)


def observation(protocol="IPv4", round_number=1, domain="a.example", success=True, dns_status="ok", run_id="r1", ttfb=100):
    attempted = dns_status == "ok"
    return {"protocol": protocol, "round_number": round_number, "domain": domain, "category": "测试", "run_id": run_id,
            "measured_at": f"2026-11-13T08:00:{round_number:02d}+00:00", "dns_status": dns_status,
            "attempted": int(attempted), "tcp_connected": int(success) if attempted else None,
            "response_received": int(success) if attempted else None, "access_success": int(success) if attempted else None,
            "timed_out": int(not success) if attempted else None, "ttfb_ms": ttfb if success and attempted else None,
            "tcp_connect_ms": 10 if success and attempted else None, "tls_handshake_ms": 20 if success and attempted else None,
            "request_total_ms": 150 if attempted else None}


def test_missing_dns_not_in_success_denominator():
    rows = pd.DataFrame([observation(), observation(round_number=2, success=False),
                         observation(round_number=3, dns_status="no_record")])
    result = protocol_summary(rows).iloc[0]
    assert result["DNS观测数"] == 3 and result["请求数"] == 2
    assert result["访问成功率(%)"] == 50
    assert result["超时率(%)"] == 50
    assert result["TTFB中位数(ms)"] == 100
    assert pd.isna(result["TTFB标准差(ms)"])


def test_zero_requests_is_undefined_rate():
    rows = pd.DataFrame([observation(dns_status="no_record")])
    assert pd.isna(protocol_summary(rows).iloc[0]["访问成功率(%)"])


def test_pairing_requires_same_run_round_domain_and_both_successful():
    rows = pd.DataFrame([observation(ttfb=100), observation("IPv6", ttfb=80),
                         observation(round_number=2), observation("IPv6", round_number=2, success=False),
                         observation(domain="b.example"), observation("IPv6", domain="b.example", run_id="r2")])
    pairs = paired_samples(rows)
    assert len(pairs) == 1
    assert pairs.iloc[0]["差值(ms)"] == -20
    comparable = dualstack_observations(rows)
    assert len(comparable) == 4
    assert protocol_summary(comparable).set_index("协议").loc["IPv6", "访问成功率(%)"] == 50


def test_empty_performance_pairs_are_supported():
    rows = pd.DataFrame([observation(success=False), observation("IPv6", dns_status="no_record")])
    assert paired_samples(rows).empty
    assert dualstack_observations(rows).empty




def test_dns_timeout_does_not_mean_ipv4_only():
    rows = pd.DataFrame([observation(), observation("IPv6", dns_status="timeout")])
    assert deployment_table(rows).iloc[0]["部署情况"] == "待确认"
    rows.loc[1, "dns_status"] = "no_record"
    assert deployment_table(rows).iloc[0]["部署情况"] == "仅 IPv4"


def test_latest_dns_observation_is_used():
    rows = pd.DataFrame([observation(), observation("IPv6", dns_status="no_record"),
                         observation("IPv6", round_number=2)])
    assert deployment_table(rows).iloc[0]["部署情况"] == "双栈"
