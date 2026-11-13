"""统计口径：未发起请求不进入访问成功率分母，延迟只统计成功请求。"""

import pandas as pd


DNS_LABELS = {"ok": "有地址", "no_record": "无记录", "nxdomain": "域名不存在",
              "timeout": "查询超时", "resolver_error": "解析服务错误"}
PAIR_KEYS = ["run_id", "round_number", "domain"]


def protocol_summary(measurements: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for protocol, group in measurements.groupby("protocol", sort=True):
        attempted = group[group.attempted == 1]
        successful = attempted[attempted.access_success == 1]
        count = len(attempted)
        rows.append({
            "协议": protocol, "DNS观测数": len(group), "有地址记录数": int((group.dns_status == "ok").sum()),
            "请求数": count, "TCP成功数": int(attempted.tcp_connected.sum()),
            "收到HTTP响应数": int(attempted.response_received.sum()), "访问成功数": len(successful),
            "超时数": int(attempted.timed_out.sum()),
            "TCP成功率(%)": attempted.tcp_connected.mean() * 100 if count else float("nan"),
            "HTTP响应率(%)": attempted.response_received.mean() * 100 if count else float("nan"),
            "访问成功率(%)": len(successful) / count * 100 if count else float("nan"),
            "超时率(%)": attempted.timed_out.mean() * 100 if count else float("nan"),
            "TTFB中位数(ms)": successful.ttfb_ms.median(),
            "TTFB_P95(ms)": successful.ttfb_ms.quantile(.95),
            "TTFB标准差(ms)": successful.ttfb_ms.std(ddof=1),
            "TCP中位数(ms)": successful.tcp_connect_ms.median(),
            "TLS中位数(ms)": successful.tls_handshake_ms.median(),
            "总耗时中位数(ms)": successful.request_total_ms.median(),
        })
    return pd.DataFrame(rows)


def dualstack_observations(measurements: pd.DataFrame) -> pd.DataFrame:
    """只保留同一实验、同轮、同域名两类 DNS 都成功返回地址的观测。"""
    resolved = measurements[measurements.dns_status == "ok"]
    counts = resolved.groupby(PAIR_KEYS).protocol.nunique()
    keys = counts[counts == 2].reset_index()[PAIR_KEYS]
    return measurements.merge(keys, on=PAIR_KEYS, how="inner")


def paired_samples(measurements: pd.DataFrame, metric: str = "ttfb_ms") -> pd.DataFrame:
    successful = measurements[measurements.access_success == 1]
    if successful.empty:
        return pd.DataFrame(columns=PAIR_KEYS + ["IPv4", "IPv6", "差值(ms)"])
    paired = successful.pivot(index=PAIR_KEYS, columns="protocol", values=metric)
    paired = paired.reindex(columns=["IPv4", "IPv6"]).dropna().reset_index()
    # 正值表示这一对观测中 IPv6 更慢，负值表示 IPv6 更快。
    paired["差值(ms)"] = paired.IPv6 - paired.IPv4
    return paired




def deployment_table(measurements: pd.DataFrame) -> pd.DataFrame:
    latest = measurements.sort_values("measured_at").drop_duplicates(["domain", "protocol"], keep="last")
    status = latest.pivot(index="domain", columns="protocol", values="dns_status").reindex(columns=["IPv4", "IPv6"])
    categories = latest.drop_duplicates("domain").set_index("domain").category
    rows = []
    for domain, result in status.iterrows():
        v4, v6 = result.IPv4, result.IPv6
        if v4 == "ok" and v6 == "ok":
            deployment = "双栈"
        elif v4 == "ok" and v6 == "no_record":
            deployment = "仅 IPv4"
        elif v6 == "ok" and v4 == "no_record":
            deployment = "仅 IPv6"
        elif v4 == "no_record" and v6 == "no_record":
            deployment = "无 A/AAAA"
        else:
            deployment = "待确认"
        rows.append({"域名": domain, "类别": categories[domain], "A记录": DNS_LABELS.get(v4, "未测"),
                     "AAAA记录": DNS_LABELS.get(v6, "未测"), "部署情况": deployment})
    return pd.DataFrame(rows)





