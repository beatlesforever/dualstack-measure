"""只读复算报告中的正式实验结果；使用项目的 Python 环境运行。"""

import json
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
TASK_ID = "07ba9530888c"
OUTPUT = Path(__file__).with_name("results.json")


def summary(frame):
    attempted = frame[frame.attempted == True]
    successful = attempted[attempted.access_success == 1]
    counts = {key: int(attempted[key].eq(True).sum()) for key in
              ["tcp_connected", "tls_connected", "response_received", "access_success", "timed_out"]}
    return {
        "observations": len(frame), "requests": len(attempted),
        "dns": dict(Counter(frame.dns_status)), "counts": counts,
        "rates_percent": {key: value / len(attempted) * 100 for key, value in counts.items()},
        "outcomes": dict(Counter(frame.outcome)),
        "success_latency_ms": {key: {"median": float(successful[key].median()),
                                      "p95": float(successful[key].quantile(.95)),
                                      "std": float(successful[key].std(ddof=1))}
                               for key in ["tcp_connect_ms", "tls_handshake_ms", "ttfb_ms", "request_total_ms"]},
        "http_status": {str(k): int(v) for k, v in Counter(attempted.http_status.dropna().astype(int)).items()},
    }


def calculate():
    uri = (ROOT / "data/platform.sqlite3").as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        task = dict(connection.execute("SELECT * FROM tasks WHERE id=?", (TASK_ID,)).fetchone())
        raw = [dict(row) for row in connection.execute(
            "SELECT * FROM observations WHERE task_id=? ORDER BY measured_at,id", (TASK_ID,))]
        dataset_size = connection.execute("SELECT COUNT(*) FROM dataset_members WHERE dataset_id=?", (task["dataset_id"],)).fetchone()[0]
    items = []
    for row in raw:
        payload = json.loads(row.pop("payload_json"))
        items.append({**payload, **row})
    frame = pd.DataFrame(items)
    assert task["status"] == "completed" and len(frame) == 6000
    assert frame.domain.nunique() == 1000
    assert (frame.address_index == 0).all() and (frame.attempt_number == 1).all()
    assert frame.groupby(["domain", "protocol", "round_number"]).size().eq(1).all()
    key = ["domain", "round_number"]
    dns_pair = frame.pivot(index=key, columns="protocol", values="dns_status")
    comparable = dns_pair[(dns_pair.IPv4 == "ok") & (dns_pair.IPv6 == "ok")].index
    comparable_frame = frame.set_index(key).loc[comparable].reset_index()
    successes = frame[frame.access_success == 1]
    paired = successes.pivot(index=key, columns="protocol", values="ttfb_ms").dropna()
    difference = paired.IPv6 - paired.IPv4
    latest = frame.sort_values("measured_at").drop_duplicates(["domain", "protocol"], keep="last")
    latest_dns = latest.pivot(index="domain", columns="protocol", values="dns_status")
    deployment = Counter()
    for _, row in latest_dns.iterrows():
        a, aaaa = row.IPv4, row.IPv6
        label = ("双栈" if a == aaaa == "ok" else "仅IPv4" if a == "ok" and aaaa == "no_record"
                 else "仅IPv6" if aaaa == "ok" and a == "no_record" else "无A/AAAA" if a == aaaa == "no_record" else "待确认")
        deployment[label] += 1
    pair_success = comparable_frame.pivot(index=key, columns="protocol", values="access_success")
    combinations = Counter((bool(row.IPv4), bool(row.IPv6)) for _, row in pair_success.iterrows())
    metrics = {}
    for metric in ["tcp_connect_ms", "tls_handshake_ms", "ttfb_ms", "request_total_ms"]:
        values = successes.pivot(index=key, columns="protocol", values=metric).loc[paired.index]
        metrics[metric] = {"ipv4_median": float(values.IPv4.median()), "ipv6_median": float(values.IPv6.median()),
                           "difference_median": float((values.IPv6 - values.IPv4).median())}
    stability = {}
    for protocol, group in frame.groupby("protocol"):
        by_domain = group.groupby("domain")
        all_failed = by_domain.apply(lambda g: bool(g.attempted.all() and not g.access_success.fillna(0).any()), include_groups=False)
        all_success = by_domain.access_success.sum() == 3
        stability[protocol] = {"three_failed_domains": int(all_failed.sum()), "three_success_domains": int(all_success.sum())}
    examples = []
    for domain in ["www.google.com", "google.com", "cloudflare.com", "microsoft.com", "github.com", "baidu.com", "qq.com"]:
        if domain in set(frame.domain):
            values = frame[frame.domain == domain]
            examples.append({"domain": domain, "rank": int(values.iloc[0]["rank"]), "protocols": {
                protocol: {"outcomes": list(g.outcome), "dns": list(g.dns_status), "ttfb_ms": [None if pd.isna(v) else v for v in g.ttfb_ms]}
                for protocol, g in values.groupby("protocol")}})
    result = {
        "task_id": TASK_ID, "status": task["status"], "started_at": task["started_at"], "finished_at": task["finished_at"],
        "duration_seconds": (datetime.fromisoformat(task["finished_at"]) - datetime.fromisoformat(task["started_at"])).total_seconds(),
        "settings": json.loads(task["settings_json"]), "dataset": json.loads(task["dataset_json"]),
        "dataset_members": dataset_size, "domains": int(frame.domain.nunique()), "observations": len(frame),
        "protocols": {p: summary(g) for p, g in frame.groupby("protocol")},
        "rounds": {str(r): {p: summary(g) for p, g in group.groupby("protocol")} for r, group in frame.groupby("round_number")},
        "deployment": dict(deployment), "comparable_pairs": len(comparable),
        "comparable_domains": len(set(comparable.get_level_values("domain"))),
        "comparable_protocols": {p: summary(g) for p, g in comparable_frame.groupby("protocol")},
        "success_combinations": {f"IPv4={a},IPv6={b}": n for (a, b), n in combinations.items()},
        "paired_count": len(paired), "paired_domains": len(set(paired.index.get_level_values("domain"))),
        "paired_metrics_ms": metrics, "paired_ttfb_difference_ms": {"median": float(difference.median()),
            "p25": float(difference.quantile(.25)), "p75": float(difference.quantile(.75)),
            "ipv6_faster_count": int((difference < 0).sum()), "ipv4_faster_count": int((difference > 0).sum())},
        "stability": stability, "examples": examples,
    }
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(OUTPUT)
    return result


if __name__ == "__main__":
    calculate()
