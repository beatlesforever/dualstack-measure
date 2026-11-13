"""平台分析使用首地址首次请求配对；完整地址与重试证据单独保留。"""

import json
import statistics

import pandas as pd

from dualstack.analysis import (deployment_table, dualstack_observations, paired_samples,
                                protocol_summary)


def records(frame):
    # pandas 的空统计值输出为 JSON null，页面显示为未获得指标。
    return json.loads(frame.to_json(orient="records", force_ascii=False))


def frame_for(items):
    frame = pd.DataFrame(items)
    # 原采集器的部署统计仍接受此空列，平台结果中不再提供它。
    if "category" not in frame:
        frame["category"] = ""
    for column in ["access_success", "tcp_connected", "tls_connected", "response_received", "timed_out",
                   "ttfb_ms", "tcp_connect_ms", "tls_handshake_ms", "request_total_ms", "remote_ip", "selected_ip"]:
        if column not in frame:
            frame[column] = None
    for column in ["ttfb_ms", "tcp_connect_ms", "tls_handshake_ms", "request_total_ms"]:
        frame[column] = pd.to_numeric(frame[column])
    return frame


def primary_rows(items):
    return [item for item in items if item["address_index"] == 0 and item["attempt_number"] == 1]


def stage_summary(frame):
    result = protocol_summary(frame)
    if result.empty:
        return result
    for index, row in result.iterrows():
        attempted = frame[(frame.protocol == row["协议"]) & (frame.attempted == 1)]
        result.loc[index, "TLS成功率(%)"] = attempted.tls_connected.mean() * 100 if len(attempted) else float("nan")
    return result


def endpoint_summary(items):
    """按实际选定 IP 分开计算首次与最终结果，重试不增加请求分母。"""
    attempts = [item for item in items if item.get("attempted")]
    if not attempts:
        return []
    frame = frame_for(attempts)
    first = frame[frame.attempt_number == 1]
    final = frame.sort_values("attempt_number").drop_duplicates(["task_id", "round_number", "domain", "protocol", "address_index"], keep="last")
    keys = ["domain", "protocol", "selected_ip"]
    result = first.groupby(keys).agg(requests=("domain", "size"), first_successes=("access_success", "sum"))
    result["final_successes"] = final.groupby(keys).access_success.sum()
    result["retry_attempts"] = frame[frame.attempt_number > 1].groupby(keys).size()
    result = result.fillna(0).astype(int).reset_index().rename(columns={"selected_ip": "address"})
    return records(result)


def site_statistics(frame):
    """整批分组统计，避免为榜单中的每个域名反复扫描全部观测。"""
    keys = ["domain", "protocol"]
    result = frame.groupby(keys).agg(**{"DNS观测数": ("domain", "size")})
    result["有地址记录数"] = frame[frame.dns_status == "ok"].groupby(keys).size()
    attempted = frame[frame.attempted == 1]
    successful = attempted[attempted.access_success == 1]
    counts = attempted.groupby(keys).agg(**{
        "请求数": ("domain", "size"), "TCP成功数": ("tcp_connected", "sum"),
        "收到HTTP响应数": ("response_received", "sum"), "超时数": ("timed_out", "sum")})
    result = result.join(counts)
    result["访问成功数"] = successful.groupby(keys).size()
    count_fields = ["有地址记录数", "请求数", "TCP成功数", "收到HTTP响应数", "超时数", "访问成功数"]
    result[count_fields] = result[count_fields].apply(pd.to_numeric).fillna(0).astype(int)
    denominator = result["请求数"].where(result["请求数"] > 0)
    for label, count in [("TCP成功率(%)", "TCP成功数"), ("HTTP响应率(%)", "收到HTTP响应数"),
                         ("访问成功率(%)", "访问成功数"), ("超时率(%)", "超时数")]:
        result[label] = result[count] / denominator * 100
    metrics = successful.groupby(keys)
    for label, column in [("TTFB中位数(ms)", "ttfb_ms"), ("TCP中位数(ms)", "tcp_connect_ms"),
                          ("TLS中位数(ms)", "tls_handshake_ms"), ("总耗时中位数(ms)", "request_total_ms")]:
        result[label] = metrics[column].median()
    result["TTFB_P95(ms)"] = metrics.ttfb_ms.quantile(.95)
    result["TTFB标准差(ms)"] = metrics.ttfb_ms.std(ddof=1)
    return result.reset_index().rename(columns={"domain": "域名", "protocol": "协议"})


def dataset_statistics(first, deployment):
    """来源按版本分别统计；排名分布按每个域名最近一次观测的排名统计。"""
    sources, latest = {}, {}
    for row in sorted(first, key=lambda item: item["measured_at"]):
        identity = row.get("dataset_id")
        source = sources.setdefault(identity, {
            "dataset_id": identity, "dataset_name": row.get("dataset_name") or "历史实验",
            "source": row.get("source") or "legacy", "list_id": row.get("list_id") or "",
            "list_date": row.get("list_date") or "", "observations": 0, "domains": set()})
        source["observations"] += 1
        source["domains"].add(row["domain"])
        latest[row["domain"]] = row.get("rank")
    dualstack = set(deployment.loc[deployment["部署情况"] == "双栈", "域名"])
    groups = [{"label": label, "sites": 0, "dualstack": 0} for label in
              ["1–100", "101–1,000", "1,001–10,000", "10,001 及以后", "未记录排名"]]
    for domain, rank in latest.items():
        index = 4 if rank is None else 0 if rank <= 100 else 1 if rank <= 1000 else 2 if rank <= 10000 else 3
        groups[index]["sites"] += 1
        groups[index]["dualstack"] += int(domain in dualstack)
    for source in sources.values():
        source["sites"] = len(source.pop("domains"))
    return list(sources.values()), groups


def analyze(items):
    first = primary_rows(items)
    if not first:
        return {"count": 0, "requests": 0, "sites": 0, "pairs": [], "summary": [], "comparable_summary": [],
                "deployment": [], "sources": [], "rank_groups": [], "websites": [], "batches": [], "distribution": [], "outcomes": [], "endpoints": [], "started_at": None, "finished_at": None}
    frame = frame_for(first)
    pairs = paired_samples(frame)
    deployment = deployment_table(frame).drop(columns=["类别"])
    sources, rank_groups = dataset_statistics(first, deployment)
    batches = []
    for task_id, group in frame.groupby("task_id"):
        batch_pairs = paired_samples(group)
        batches.append({"task_id": task_id, "summary": records(stage_summary(group)), "pair_count": len(batch_pairs),
                        "difference_median": float(batch_pairs["差值(ms)"].median()) if len(batch_pairs) else None})
    comparable = dualstack_observations(frame)
    pair_keys = pairs[["run_id", "round_number", "domain"]]
    distribution = frame.merge(pair_keys, on=["run_id", "round_number", "domain"])
    return {"count": len(first), "all_attempts": len(items), "requests": int(frame.attempted.sum()), "sites": int(frame.domain.nunique()),
            "started_at": min(row["measured_at"] for row in first), "finished_at": max(row.get("finished_at",row["measured_at"]) for row in first),
            "endpoints": endpoint_summary(items), "pairs": records(pairs), "summary": records(stage_summary(frame)),
            "comparable_summary": records(stage_summary(comparable)), "deployment": records(deployment),
            "sources": sources, "rank_groups": rank_groups, "websites": records(site_statistics(frame)), "batches": batches,
            "distribution": records(distribution[["domain", "protocol", "ttfb_ms", "tcp_connect_ms", "tls_handshake_ms", "request_total_ms"]]),
            "outcomes": records(frame.groupby(["protocol", "outcome"]).size().reset_index(name="count"))}


def batch_comparison(items, left_id, right_id):
    """比较共同网站，同时保留协议差值、各协议耗时和成功率。"""
    primary = primary_rows(items)
    left = [row for row in primary if row["task_id"] == left_id]
    right = [row for row in primary if row["task_id"] == right_id]
    common = sorted({row["domain"] for row in left} & {row["domain"] for row in right})
    if not common:
        return []
    pairs = paired_samples(frame_for(primary))
    differences = pairs.groupby(["run_id", "domain"])["差值(ms)"].median().to_dict()
    site_records = {}
    for item in primary:
        site_records.setdefault((item["task_id"], item["domain"]), []).append(item)

    def comparison_values(a, b):
        return {"left": a, "right": b, "change": b - a if a is not None and b is not None else None}

    def protocol_values(group, protocol):
        attempted = [row for row in group if row["protocol"] == protocol and row.get("attempted")]
        successful = [row for row in attempted if row.get("access_success")]
        ttfb = statistics.median(row["ttfb_ms"] for row in successful) if successful else None
        rate = len(successful) / len(attempted) * 100 if attempted else None
        return ttfb, rate

    result = []
    for domain in common:
        paired = comparison_values(differences.get((left_id, domain)), differences.get((right_id, domain)))
        row = {"domain": domain, "left_ms": paired["left"], "right_ms": paired["right"], "change_ms": paired["change"]}
        left_site = site_records[(left_id, domain)]
        right_site = site_records[(right_id, domain)]
        for protocol in ["IPv4", "IPv6"]:
            left_ttfb, left_rate = protocol_values(left_site, protocol)
            right_ttfb, right_rate = protocol_values(right_site, protocol)
            row[protocol.lower() + "_ttfb"] = comparison_values(left_ttfb, right_ttfb)
            row[protocol.lower() + "_success"] = comparison_values(left_rate, right_rate)
        result.append(row)
    return result


def anomaly_list(items, preferences):
    anomalies = []
    first = primary_rows(items)
    groups, histories, streaks = {}, {}, {}
    def append(row, kind, title, detail):
        anomalies.append({"key": f"{kind}-{row['id']}", "observation_id": row["id"], "task_id": row["task_id"],
                          "domain": row["domain"], "name": row["name"], "protocol": row["protocol"],
                          "measured_at": row["measured_at"], "kind": kind, "title": title, "detail": detail,
                          "outcome": row["outcome"], "round_number": row["round_number"]})
    for row in items:
        if row["outcome"] not in ("success", "dns_no_record"):
            stage = "DNS" if row["outcome"].startswith("dns_") else "TCP" if not row.get("tcp_connected") else "TLS" if not row.get("tls_connected") else "HTTP"
            detail = row.get("error") or (f"服务器返回的 HTTP 状态码为 {row['http_status']}。" if row.get("http_status") else "本次请求未收到 HTTP 响应。")
            append(row, "failure", f"{stage} 阶段异常", detail)
    for row in first:
        groups.setdefault((row["task_id"], row["round_number"], row["domain"]), {})[row["protocol"]] = row
        streak_key = (row["task_id"], row["domain"], row["protocol"])
        streaks[streak_key] = streaks.get(streak_key, 0) + 1 if row.get("attempted") and not row.get("access_success") else 0
        if streaks[streak_key] >= preferences["failure_streak"]:
            append(row, "consecutive", "连续访问失败", f"在本次实验中，该网站已连续 {streaks[streak_key]} 轮首次访问失败。")
        history = histories.setdefault((row["domain"], row["protocol"]), [])
        if row.get("access_success") and row.get("ttfb_ms") is not None:
            if len(history) >= 3:
                baseline = statistics.median(history[-20:])
                threshold = max(baseline * preferences["slow_multiplier"], baseline + preferences["slow_min_ms"])
                if row["ttfb_ms"] > threshold:
                    append(row, "slow", "首字节耗时升高", f"本次首字节耗时为 {row['ttfb_ms']:.1f} ms。该网站使用相同协议时，最近 {min(len(history),20)} 次成功请求的耗时中位数为 {baseline:.1f} ms，本次判定阈值为 {threshold:.1f} ms。")
            history.append(row["ttfb_ms"])
    for pair in groups.values():
        if len(pair) == 2 and all(row.get("attempted") for row in pair.values()):
            v4, v6 = pair["IPv4"], pair["IPv6"]
            if bool(v4.get("access_success")) != bool(v6.get("access_success")):
                failed = v6 if v4.get("access_success") else v4
                append(failed, "asymmetric", "两种协议访问结果不同", "在同一轮测量中，两种协议均解析到了地址，但只有一种协议的首次请求访问成功。")
    return sorted(anomalies, key=lambda item: item["measured_at"], reverse=True)
