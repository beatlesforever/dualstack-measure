"""只读复算报告中的正式实验结果；使用项目的 Python 环境运行。"""

import json
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
TASK_ID = "5f5dbb72fc54"
OUTPUT = ROOT / "docs" / "实验结果" / "results.json"
RANKS = [(1, 100), (101, 500), (501, 1000)]
PAIR = ["domain", "round_number"]


def wide(frame, field):
    return frame.pivot(index=PAIR, columns="protocol", values=field)


def failure_stage(row):
    if not row.attempted:
        return "DNS"
    if row.access_success:
        return "success"
    if not row.tcp_connected:
        return "TCP"
    if not row.tls_connected:
        return "TLS"
    if not row.response_received:
        return "HTTP"
    return "status" if row.transfer_completed else "transfer"


def latency(values):
    return {"mean": float(values.mean()), "median": float(values.median()),
            "p90": float(values.quantile(.90)), "p95": float(values.quantile(.95)),
            "std": float(values.std(ddof=1))}


def paired_latency(values):
    p05, p25, p75 = values.quantile([.05, .25, .75])
    return {**latency(values), "p05": float(p05), "p25": float(p25), "p75": float(p75)}


def summary(frame):
    attempted = frame[frame.attempted == True]
    successful = attempted[attempted.access_success == 1]
    counts = {key: int(attempted[key].eq(True).sum()) for key in
              ["tcp_connected", "tls_connected", "response_received", "access_success", "timed_out"]}
    failures = attempted[attempted.access_success == 0]
    stages = Counter(failures.stage)
    timeouts = Counter(failures.loc[failures.timed_out.eq(True), "stage"])
    return {
        "observations": len(frame), "requests": len(attempted),
        "dns": dict(Counter(frame.dns_status)), "counts": counts,
        "rates_percent": {key: value / len(attempted) * 100 for key, value in counts.items()},
        "outcomes": dict(Counter(frame.outcome)),
        "failure_stage": dict(stages), "timeout_stage": dict(timeouts),
        "failed_status_codes": dict(Counter(failures.loc[failures.stage == "status", "http_status"].astype(int))),
        "success_latency_ms": {key: latency(successful[key])
                               for key in ["tcp_connect_ms", "tls_handshake_ms", "ttfb_ms", "request_total_ms"]},
        "http_status": {str(k): int(v) for k, v in Counter(attempted.http_status.dropna().astype(int)).items()},
    }


def paired_reachability(frame):
    status = wide(frame, "access_success")
    either = status.sum(axis=1) == 1
    failed = status.sum(axis=1) == 0
    stages = wide(frame, "stage")
    tcp = stages.eq("TCP").all(axis=1)
    timeouts = wide(frame, "timed_out").eq(True)
    # 单列本批中集中出现的两种首地址写法，保留原始样本作主统计。
    v6 = wide(frame, "selected_ip").IPv6
    prefix = v6.str.startswith("2001::")
    unspecified = v6.eq("::")
    return {
        "one_success_domains": status[either].index.get_level_values("domain").nunique(),
        "stage_matrix_ipv4_by_ipv6": pd.crosstab(stages.IPv4, stages.IPv6).to_dict(orient="index"),
        "same_failure_stage": int((failed & stages.IPv4.eq(stages.IPv6)).sum()),
        "both_tcp_failed": int(tcp.sum()),
        "both_tcp_timeout": int((tcp & timeouts.all(axis=1)).sum()),
        "ipv6_address_groups": {
            "starts_with_2001_double_colon": int(prefix.sum()),
            "unspecified": int(unspecified.sum()),
            "tcp_timeouts_in_prefix": int((prefix & stages.IPv6.eq("TCP") & timeouts.IPv6).sum()),
            "both_failed": int(((prefix | unspecified) & failed).sum()),
            "domains": v6[prefix | unspecified].index.get_level_values("domain").nunique(),
        },
    }


def response_detail(successes, paired):
    # curl 的累计计时同源。分段均值相加等于 TTFB 均值，分段中位数没有这个性质。
    raw = successes.curl_raw_json.map(json.loads)
    timing = successes[PAIR + ["protocol", "ttfb_ms", "tls_handshake_ms"]].copy()
    timing["to_tcp"] = raw.map(lambda r: r["time_connect"] * 1000)
    timing["to_tls"] = raw.map(lambda r: r["time_appconnect"] * 1000)
    timing["after_tls"] = timing.ttfb_ms - timing.to_tls
    steps = {m: wide(timing, m).loc[paired.index] for m in
             ["to_tcp", "tls_handshake_ms", "to_tls", "after_tls", "ttfb_ms"]}
    handshake = steps["to_tls"]
    delta = paired.IPv6 - paired.IPv4
    codes = wide(successes, "http_status").loc[paired.index]
    groups = {"both_200": codes.eq(200).all(axis=1),
              "both_3xx": (codes.ge(300) & codes.lt(400)).all(axis=1)}
    groups["other"] = ~(groups["both_200"] | groups["both_3xx"])
    return {
        "mean_ms": {m: values.mean().to_dict() for m, values in steps.items()},
        "tls_and_ttfb_same_leader": int(((handshake.IPv6 - handshake.IPv4) * delta > 0).sum()),
        "by_response": {label: {"pairs": int(mask.sum()), "ipv6_faster": int(delta[mask].lt(0).sum()),
                                "median_delta_ms": float(delta[mask].median())} for label, mask in groups.items()},
    }


def request_order(frame, all_success):
    # 根据 HTTPS 起始时间确定先后，逐域名逐轮比较两种协议。
    starts = wide(frame, "http_started_at").loc[all_success.index]
    assert starts.IPv4.ne(starts.IPv6).all()
    first6 = starts.IPv6.lt(starts.IPv4)
    rounds = starts.index.get_level_values("round_number")
    groups = {str(i): rounds == i for i in sorted(set(rounds))}
    groups["2-5"] = rounds >= 2
    assert first6[groups["2-5"]].groupby(level="domain").sum().eq(2).all()
    differences = {}
    for metric in ["tcp_connect_ms", "tls_handshake_ms", "ttfb_ms"]:
        values = wide(frame, metric).loc[all_success.index]
        differences[metric] = (values.IPv6 - values.IPv4).where(~first6, values.IPv4 - values.IPv6)
    result = {}
    for label, mask in groups.items():
        v6_wins = all_success.IPv6[mask] < all_success.IPv4[mask]
        result[label] = {
            "pairs": len(v6_wins), "ipv6_faster": int(v6_wins.sum()),
            "ipv6_first": int(first6[mask].sum()),
            "ipv6_faster_when_first": int((v6_wins & first6[mask]).sum()),
            "second_faster": int(differences["ttfb_ms"][mask].lt(0).sum()),
            "second_minus_first_median_ms": {m: float(d[mask].median()) for m, d in differences.items()},
            "ttfb_median_ms": all_success[mask].median().to_dict(),
            "ipv6_minus_ipv4_median_ms": float((all_success.IPv6[mask] - all_success.IPv4[mask]).median()),
        }
    return result


def selection_summary(all_success):
    # 每行是同一域名的五轮记录。用前一轮或首轮的结果选择第 2–5 轮的协议。
    times = all_success.unstack("round_number")
    v4, v6 = times.IPv4.to_numpy(), times.IPv6.to_numpy()
    faster6 = v6 < v4
    first6 = faster6[:, :1]
    wins = faster6.sum(axis=1)
    by_first = {p: np.bincount(wins[first6[:, 0] == is6], minlength=faster6.shape[1]+1).tolist()
                for p, is6 in [("IPv4", False), ("IPv6", True)]}
    choices = {"first_round": first6, "previous_round": faster6[:, :-1], "IPv4": False, "IPv6": True}
    comparison = {}
    for name, use6 in choices.items():
        chosen = np.where(use6, v6[:, 1:], v4[:, 1:])
        hits = use6 == faster6[:, 1:]
        comparison[name] = {"faster_by_round": hits.sum(axis=0).tolist(),
                            "faster_count": int(hits.sum()), "pairs": int(hits.size),
                            "mean_ttfb_ms": float(chosen.mean())}
    return {"ipv6_faster_rounds_by_first": by_first, "choices_rounds_2_to_5": comparison}


def stability_summary(group):
    # 同一域名五轮均有请求时才统计连续失败，单独保留地址有变化的域名数。
    outcomes = group.pivot(index="domain", columns="round_number", values="access_success")
    complete = outcomes.dropna()
    streaks = Counter()
    for row in complete.to_numpy():
        longest = current = 0
        for success in row:
            current = 0 if success else current + 1
            longest = max(longest, current)
        streaks[longest] += 1
    times = group[group.access_success == 1].groupby("domain").ttfb_ms.agg(["count", "std", "min", "max"])
    repeated = times[times["count"] >= 2]
    return {
        "requested_every_round": len(complete),
        "requested_some_rounds": int(outcomes.count(axis=1).between(1, outcomes.shape[1] - 1).sum()),
        "never_requested": int(outcomes.isna().all(axis=1).sum()),
        "success_count_histogram": dict(Counter(complete.sum(axis=1).astype(int))),
        "longest_failure_streak_histogram": dict(streaks),
        "repeated_success_domains": len(repeated),
        "median_domain_std_ms": float(repeated["std"].median()),
        "median_domain_range_ms": float((repeated["max"] - repeated["min"]).median()),
    }


def calculate():
    uri = (ROOT / "data/platform.sqlite3").as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        task = dict(connection.execute("SELECT * FROM tasks WHERE id=?", (TASK_ID,)).fetchone())
        raw = [dict(row) for row in connection.execute(
            "SELECT * FROM observations WHERE task_id=? ORDER BY measured_at,id", (TASK_ID,))]
        dataset_size = connection.execute("SELECT COUNT(*) FROM dataset_members WHERE dataset_id=?", (task["dataset_id"],)).fetchone()[0]
        targets = dict(connection.execute("SELECT rank,domain FROM dataset_members WHERE dataset_id=? AND rank<=?",
                                          (task["dataset_id"], task["top_n"])))
    items = []
    for row in raw:
        payload = json.loads(row.pop("payload_json"))
        items.append({**payload, **row})
    frame = pd.DataFrame(items)
    frame["stage"] = [failure_stage(row) for row in frame.itertuples()]
    settings = json.loads(task["settings_json"])
    assert task["status"] == "completed" and task["completed_units"] == task["planned_units"] == len(frame)
    assert task["target_count"] == frame.domain.nunique() == 1000 and settings["rounds"] == 5
    assert set(frame.protocol) == {"IPv4", "IPv6"} and set(frame.round_number) == set(range(1, 6))
    assert len(frame) == task["target_count"] * settings["rounds"] * 2
    assert (frame.address_index == 0).all() and (frame.attempt_number == 1).all()
    assert frame.groupby(["domain", "protocol", "round_number"]).size().eq(1).all()
    assert frame["rank"].map(targets).eq(frame.domain).all()
    assert frame.attempted.eq(frame.dns_status.eq("ok")).all()
    dns_pair = wide(frame, "dns_status")
    comparable = dns_pair[(dns_pair.IPv4 == "ok") & (dns_pair.IPv6 == "ok")].index
    comparable_frame = frame.set_index(PAIR).loc[comparable].reset_index()
    successes = frame[frame.access_success == 1]
    paired = wide(successes, "ttfb_ms").dropna()
    difference = paired.IPv6 - paired.IPv4
    latest = frame[frame.round_number == settings["rounds"]]
    latest_dns = latest.pivot(index="domain", columns="protocol", values="dns_status")
    last_success = latest.pivot(index="domain", columns="protocol", values="access_success").eq(1)
    ranks = latest.drop_duplicates("domain").set_index("domain")["rank"]
    paired_ranks = paired.index.get_level_values("domain").map(ranks)
    rank_groups = {}
    for first, last in RANKS:
        subset = latest_dns.loc[ranks.between(first, last)]
        reached = last_success.loc[subset.index]
        values = paired[(paired_ranks >= first) & (paired_ranks <= last)]
        rank_groups[f"{first}-{last}"] = {
            "domains": len(subset), "a": int(subset.IPv4.eq("ok").sum()),
            "aaaa": int(subset.IPv6.eq("ok").sum()), "dual": int(subset.eq("ok").all(axis=1).sum()),
            "last_round_ipv6_success": int(reached.IPv6.sum()),
            "last_round_both_success": int(reached.all(axis=1).sum()),
            "paired_count": len(values), "ipv4_median_ms": float(values.IPv4.median()),
            "ipv6_median_ms": float(values.IPv6.median()),
            "ipv6_faster_count": int((values.IPv6 < values.IPv4).sum())}
    deployment = Counter()
    for _, row in latest_dns.iterrows():
        a, aaaa = row.IPv4, row.IPv6
        label = ("双栈" if a == aaaa == "ok" else "仅IPv4" if a == "ok" and aaaa == "no_record"
                 else "仅IPv6" if aaaa == "ok" and a == "no_record" else "无A/AAAA" if a == aaaa == "no_record" else "待确认")
        deployment[label] += 1
    pair_success = wide(comparable_frame, "access_success")
    combinations = Counter((bool(row.IPv4), bool(row.IPv6)) for _, row in pair_success.iterrows())
    metrics = {}
    for metric in ["dns_elapsed_ms", "tcp_connect_ms", "tls_handshake_ms", "ttfb_ms", "request_total_ms"]:
        values = wide(successes, metric).loc[paired.index]
        metrics[metric] = {"ipv4_median": float(values.IPv4.median()), "ipv6_median": float(values.IPv6.median()),
                           "difference_median": float((values.IPv6 - values.IPv4).median()),
                           "IPv4": paired_latency(values.IPv4), "IPv6": paired_latency(values.IPv6)}
    dns = {}
    for protocol, group in frame.groupby("protocol"):
        resolved = group[group.dns_status == "ok"]
        addresses = resolved.dns_addresses_json.map(lambda s: len(json.loads(s)))
        dns[protocol] = {"elapsed_ms": latency(group.dns_elapsed_ms),
                         "mean_addresses_when_resolved": float(addresses.mean()),
                         "resolved_percent": len(resolved) * 100 / len(group)}
    stable_domains = pair_success.groupby(level="domain").size()
    fixed = comparable_frame[comparable_frame.domain.isin(stable_domains[stable_domains == settings["rounds"]].index)]
    all_success = paired.groupby(level="domain").filter(lambda g: len(g) == settings["rounds"])
    by_site = all_success.groupby(level="domain")
    wins = all_success.IPv6.lt(all_success.IPv4).groupby(level="domain").sum()
    assert all_success.IPv6.ne(all_success.IPv4).all()
    sustained = wide(fixed, "access_success").groupby(level="domain").sum()
    frequency = sustained.map(lambda n: "all" if n == 5 else "none" if n == 0 else "mixed")
    matrix = pd.crosstab(frequency.IPv4, frequency.IPv6)
    one_sided = sustained.index[(sustained.IPv4 - sustained.IPv6).abs() == 5]
    failed_side = fixed[fixed.domain.isin(one_sided) & fixed.access_success.eq(0)]
    persistent_failures = [
        {"domain": domain, "protocol": protocol, "stage": stage, "outcome": outcome, "rounds": len(g)}
        for (domain, protocol, stage, outcome), g in failed_side.groupby(["domain", "protocol", "stage", "outcome"])
    ]
    address_rounds = dns_pair.eq("ok").all(axis=1).groupby(level="domain").sum()
    examples = []
    for domain in ["cloudflare.com", "huawei.com", "wikimedia.org"]:
        if domain in set(frame.domain):
            values = frame[frame.domain == domain]
            examples.append({"domain": domain, "rank": int(values.iloc[0]["rank"]), "protocols": {
                protocol: {"outcomes": list(g.outcome), "stage": list(g.stage),
                           "http_status": [None if pd.isna(v) else int(v) for v in g.http_status],
                           "ttfb_ms": [v if ok == 1 else None for v, ok in zip(g.ttfb_ms, g.access_success)]}
                for protocol, g in values.groupby("protocol")}})
    result = {
        "task_id": TASK_ID, "status": task["status"], "started_at": task["started_at"], "finished_at": task["finished_at"],
        "duration_seconds": (datetime.fromisoformat(task["finished_at"]) - datetime.fromisoformat(task["started_at"])).total_seconds(),
        "settings": settings, "dataset": json.loads(task["dataset_json"]),
        "dns_queries": dns, "rank_groups": rank_groups,
        "rounds_with_both_addresses": dict(Counter(address_rounds)),
        "paired_reachability": paired_reachability(comparable_frame),
        "response_detail": response_detail(successes, paired),
        "request_order": request_order(frame, all_success),
        "dataset_members": dataset_size, "domains": int(frame.domain.nunique()), "observations": len(frame),
        "protocols": {p: summary(g) for p, g in frame.groupby("protocol")},
        "rounds": {str(r): {p: summary(g) for p, g in group.groupby("protocol")} for r, group in frame.groupby("round_number")},
        "deployment": dict(deployment), "comparable_pairs": len(comparable),
        "comparable_domains": len(set(comparable.get_level_values("domain"))),
        "comparable_protocols": {p: summary(g) for p, g in comparable_frame.groupby("protocol")},
        "success_combinations": {f"IPv4={a},IPv6={b}": n for (a, b), n in combinations.items()},
        "paired_count": len(paired), "paired_domains": len(set(paired.index.get_level_values("domain"))),
        "paired_count_by_round": paired.groupby(level="round_number").size().to_dict(),
        "paired_ttfb_ms": {domain: group.droplevel("domain").sort_index().reset_index().round(3).to_dict("list")
                           for domain, group in paired.groupby(level="domain")},
        "ttfb_within_ms": {t: {**paired.le(t).sum().to_dict(), "both": int(paired.le(t).all(axis=1).sum())}
                           for t in (200, 500, 1000)},
        "paired_metrics_ms": metrics, "paired_ttfb_difference_ms": {"median": float(difference.median()),
            "p25": float(difference.quantile(.25)), "p75": float(difference.quantile(.75)),
            "ipv6_faster_count": int((difference < 0).sum()), "ipv4_faster_count": int((difference > 0).sum())},
        "stability": {p: stability_summary(g) for p, g in frame.groupby("protocol")},
        "common_stability": {p: stability_summary(g) for p, g in fixed.groupby("protocol")},
        "common_domain_matrix_ipv4_by_ipv6": matrix.to_dict(orient="index"),
        "persistent_one_sided_failures": persistent_failures,
        "common_success_by_round": wide(fixed, "access_success").groupby(level="round_number").sum().astype(int).to_dict(orient="index"),
        "paired_all_rounds": {
            "domains": by_site.ngroups,
            **selection_summary(all_success),
            "ipv6_faster_rounds": dict(Counter(wins)),
            "ipv6_lower_std": int(by_site.std().IPv6.lt(by_site.std().IPv4).sum()),
            "median_domain_std_ms": by_site.std().median().to_dict(),
            "median_domain_range_ms": (by_site.max() - by_site.min()).median().to_dict()},
        "examples": examples,
    }
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(OUTPUT)
    return result


if __name__ == "__main__":
    calculate()
