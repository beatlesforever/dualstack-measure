"""以 results.json 为输入，输出可直接插入论文的 SVG 和矢量 PDF。"""

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Rectangle
import numpy as np


OUT = Path(__file__).resolve().parents[1] / "实验结果"
PROTOCOLS = ("IPv4", "IPv6")
COLORS = ("#24649B", "#C65324")
INK = "#192C40"
GRID = "#DDE4EA"
METRICS = {
    "dns_elapsed_ms": "DNS 查询",
    "tcp_connect_ms": "TCP 建连",
    "tls_handshake_ms": "TLS 握手",
    "ttfb_ms": "TTFB",
    "request_total_ms": "总耗时",
}

plt.rcParams.update({
    "font.family": ["Times New Roman", "SimSun"],
    "font.size": 11, "text.color": INK, "axes.labelcolor": INK,
    "axes.edgecolor": INK, "axes.linewidth": .8, "axes.axisbelow": True,
    "xtick.color": INK, "ytick.color": INK, "xtick.direction": "in",
    "ytick.direction": "in", "xtick.major.pad": 6, "ytick.major.pad": 5,
    "axes.spines.right": False, "axes.spines.top": False, "axes.labelpad": 7,
    "axes.labelsize": 12, "lines.solid_capstyle": "round", "path.simplify": False,
    "legend.frameon": False, "legend.handlelength": 1.55,
    "legend.handletextpad": .55, "legend.columnspacing": 1.8,
    "pdf.fonttype": 42, "svg.fonttype": "path", "savefig.facecolor": "white",
})


def save(fig, name):
    for ext in ("pdf", "svg"):
        directory = OUT / ext.upper()
        directory.mkdir(exist_ok=True)
        fig.savefig(directory / f"{name}.{ext}", bbox_inches="tight", pad_inches=.12)
    plt.close(fig)


def three_lines(name, headers, rows, widths, groups=()):
    """按列宽排版。分组表头下方只画局部横线，表身不画网格。"""
    boundaries = np.r_[0, np.cumsum(widths)]
    centers = (boundaries[1:] + boundaries[:-1]) / 2
    head = 2 if groups else 1.25
    height = head + len(rows) + .25
    fig = plt.figure(figsize=(7.25, height * .332))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set(xlim=(0, boundaries[-1]), ylim=(height, 0))
    ax.axis("off")
    for y, lw in [(0, 1.2), (head, .68), (height, 1.2)]:
        ax.axhline(y, color=INK, linewidth=lw, clip_on=False, solid_capstyle="butt")
    subcolumns = set()
    for label, start, end in groups:
        left, right = boundaries[start], boundaries[end]
        subcolumns.update(range(start, end))
        ax.text((left+right)/2, .5, label, ha="center", va="center")
        ax.hlines(1, left+.12, right-.12, colors=INK, linewidth=.52)
    for j, label in enumerate(headers):
        y = 1.5 if j in subcolumns else head/2
        ax.text(centers[j], y, label, ha="center", va="center", fontsize=10.8)
    if rows[-1][0] == "合计":
        ax.axhline(head + len(rows) - .875, color=INK, linewidth=.5)
    for i, row in enumerate(rows):
        for x, value in zip(centers, row, strict=True):
            ax.text(x, head+i+.625, value, ha="center", va="center", fontsize=11)
    save(fig, name)


def result_tables(data):
    ranks = data["rank_groups"]
    rows = []
    fields = ["domains", "a", "aaaa", "last_round_ipv6_success", "last_round_both_success"]
    counts = np.array([[g[field] for field in fields] for g in ranks.values()])
    names = [r.replace("-", "–") for r in ranks] + ["合计"]
    for name, values in zip(names, np.vstack([counts, counts.sum(axis=0)]), strict=True):
        n = values[0]
        rows.append([name, str(n)] + [f"{v} ({v/n:.2%})" for v in values[1:]])
    three_lines("表1_地址覆盖与访问", ["Tranco 排名", "域名数", "返回 A", "返回 AAAA",
                                    "IPv6 访问成功", "双协议均成功"],
                rows, [1.06, .72, 1.36, 1.36, 1.36, 1.36])

    rows = []
    for metric, label in METRICS.items():
        m = data["paired_metrics_ms"][metric]
        cells = [f"{m[p][q]:.2f}" for p in PROTOCOLS for q in ("median", "p95")]
        rows.append([label, *cells, f"{m['difference_median']:+.2f}".replace("-", "−")])
    three_lines("表2_配对耗时统计", ["指标", "中位数", "P95", "中位数", "P95", "配对差值中位数\n(ms)"],
                rows, [1.4, 1, 1, 1, 1, 1.56], [("IPv4 (ms)", 1, 3), ("IPv6 (ms)", 3, 5)])

    rows = []
    for i, protocols in data["rounds"].items():
        cells = []
        for p in PROTOCOLS:
            stats = protocols[p]
            rates = stats["rates_percent"]
            cells.extend([str(stats["counts"]["access_success"]),
                          f"{rates['access_success']:.2f}", f"{rates['timed_out']:.2f}"])
        rows.append([i, *cells, str(data["paired_count_by_round"][i])])
    head = ["成功数", "成功率 (%)", "超时率 (%)"]
    three_lines("表3_五轮访问统计", ["轮次", *head, *head, "成功配对数"], rows,
                [.62, .79, 1.04, 1.04, .79, 1.04, 1.04, 1.11],
                [(f"{p} (n = {data['rounds']['1'][p]['requests']})", j, j+3)
                 for p, j in zip(PROTOCOLS, (1, 4))])


def axes(width=7.25, height=3.7, grid="y"):
    fig, ax = plt.subplots(figsize=(width, height))
    ax.grid(axis=grid, color=GRID, lw=.65)
    ax.tick_params(length=3, width=.7, direction="out")
    return fig, ax


def legend_above(ax, handles):
    ax.legend(handles=handles, loc="lower center", bbox_to_anchor=(.5, 1.02),
              borderaxespad=0, ncols=len(handles))


def coverage(data):
    ranks = data["rank_groups"]
    groups = [name.replace("-", "–") for name in ranks] + ["全部"]
    n, resolved, success = np.array([[g["domains"], g["aaaa"], g["last_round_ipv6_success"]]
                                     for g in ranks.values()]).T
    counts = np.column_stack([success, resolved-success, n-resolved])
    counts = np.vstack([counts, counts.sum(axis=0)])
    shares = 100 * counts / counts.sum(axis=1, keepdims=True)
    labels = ["IPv6 访问成功", "有 AAAA，访问失败", "未获得 AAAA"]
    colors = ["#147875", "#F1BD72", "#E0E8EF"]
    fig, ax = axes(7.65, 3.2, "x")
    y = np.arange(len(groups), dtype=float)
    y[-1] += .22
    left = np.zeros(len(y))
    for j, color in enumerate(colors):
        widths = shares[:, j]
        ax.barh(y, widths, left=left, height=.63, color=color, edgecolor="white", lw=.9)
        for row, w, x in zip(y, widths, left, strict=True):
            label = f"{w:.2f}".rstrip("0").rstrip(".") + "%"
            ax.text(x+w/2, row, label, ha="center", va="center", fontsize=11.4,
                    color="white" if j == 0 else INK)
        left += widths
    ax.set(xlim=(0, 100), xticks=np.arange(0, 101, 20), yticks=y, yticklabels=groups,
           ylim=(y[-1]+.55, -.52), ylabel="Tranco 排名", xlabel="域名占比 (%)")
    ax.axhline((y[-2]+y[-1])/2, lw=.7, color=GRID)
    ax.spines.left.set_visible(False)
    ax.tick_params(axis="y", length=0, pad=9)
    legend_above(ax, [Patch(fc=c, label=l) for c, l in zip(colors, labels)])
    save(fig, "图1_各排名区间的IPv6访问结果")


def outcome_matrix(data):
    stages = ["success", "TCP", "TLS", "HTTP", "transfer", "status"]
    labels = ["成功", "TCP 失败", "TLS 失败", "无响应", "传输中断", "状态码异常", "合计"]
    raw = data["paired_reachability"]["stage_matrix_ipv4_by_ipv6"]
    counts = np.array([[raw[r][c] for c in stages] for r in stages])
    n = len(stages)
    totals = np.vstack([counts, counts.sum(axis=0)])
    totals = np.column_stack([totals, totals.sum(axis=1)])
    fig, ax = plt.subplots(figsize=(8.15, 4.65))
    ax.set(xlim=(0, n+1), ylim=(n+1, 0), xlabel="IPv6 访问结果", ylabel="IPv4 访问结果")
    ticks = np.arange(n+1)+.5
    ax.set(xticks=ticks, xticklabels=labels, yticks=ticks, yticklabels=labels)
    ax.xaxis.tick_top()
    ax.xaxis.set_label_position("top")
    ax.tick_params(length=0, pad=7, labelsize=10.5)
    ax.spines[:].set_visible(False)
    for (r, c), value in np.ndenumerate(totals):
        total = n in (r, c)
        # 对数色阶让几十次的非对角项在数百次的主对角项旁仍可辨认。
        level = np.log1p(value) / np.log1p(counts.max())
        if not total:
            rgb = plt.cm.Blues(.035 + .9*level)
            ax.add_patch(Rectangle((c, r), 1, 1, fc=rgb, ec="white", lw=1.5))
        color = INK if total else ("white" if level > .73 else INK if value else "#657B8E")
        ax.text(c+.5, r+.5, str(value), ha="center", va="center", color=color,
                fontsize=12 if value else 10.5, fontweight="bold" if total else "normal")
    ax.axvline(n, color="#73889A", lw=.75)
    ax.axhline(n, color="#73889A", lw=.75)
    save(fig, "图2_双协议访问结果矩阵")


def latency_axis(axis):
    ticks = [25, 50, 100, 200, 500, 1000, 2000, 4000]
    axis.set_ticks(ticks, labels=[str(t) for t in ticks])
    axis.set_minor_locator(plt.NullLocator())


def paired_scatter(v4, v6):
    fig, ax = axes(6.4, 6.4, "both")
    bounds = (22, 4650)
    ax.set(xscale="log", yscale="log", xlim=bounds, ylim=bounds,
           xlabel="IPv4 首字节耗时 (ms)", ylabel="IPv6 首字节耗时 (ms)")
    ax.set_aspect("equal", adjustable="box")
    latency_axis(ax.xaxis)
    latency_axis(ax.yaxis)
    line, = ax.plot(bounds, bounds, lw=1.2, color="#637588", ls=(0, (4, 3)),
                    label="耗时相同", zorder=1)
    handles = []
    for p, c, mask in zip(PROTOCOLS, COLORS, [v4 < v6, v6 < v4]):
        ax.scatter(v4[mask], v6[mask], s=16, fc=c, ec="none", alpha=.58)
        handles.append(Line2D([], [], ls="none", marker="o", color=c, markersize=6,
                              label=f"{p} 更快 ({mask.sum()})"))
    legend_above(ax, [*handles, line])
    save(fig, "图3_首字节耗时配对散点")


def latency_cdf(data, v4, v6):
    fig, ax = axes(7.4, 4.15)
    ax.set(xscale="log", xlim=(22, 4650), ylim=(0, 102), yticks=np.arange(0, 101, 20),
           xlabel="首字节耗时 (ms)", ylabel="累计请求占比 (%)")
    latency_axis(ax.xaxis)
    thresholds = [int(t) for t in data["ttfb_within_ms"]]
    for x in thresholds:
        ax.axvline(x, color="#A6B5C5", ls=(0, (3, 3)), lw=.85, zorder=1)
    for p, values, c, marker in zip(PROTOCOLS, [v4, v6], COLORS, ["o", "s"]):
        x = np.sort(values)
        y = 100 * np.arange(len(x)+1) / len(x)
        ax.step(np.r_[22, x, 4650], np.r_[y, 100], where="post", color=c, lw=1.55)
        levels = y[np.searchsorted(x, thresholds, side="right")]
        ax.plot(thresholds, levels, ls="none", color=c, marker=marker,
                markersize=6, mec="white", mew=.85, zorder=3)
    ax.legend(handles=[Line2D([], [], color=c, marker=m, label=p, lw=1.6, markersize=5)
                       for p, c, m in zip(PROTOCOLS, COLORS, ["o", "s"])], loc="upper left")
    save(fig, "图4_首字节耗时累积分布")


def round_boxes(data):
    n = data["settings"]["rounds"]
    fixed = [g for g in data["paired_ttfb_ms"].values() if len(g["round_number"]) == n]
    rounds = np.arange(1, n+1)
    fig, ax = axes(7.5, 3.9)
    handles = []
    for i, (p, c, fill) in enumerate(zip(PROTOCOLS, COLORS, ["#AFD2ED", "#FAC5A6"])):
        values = np.array([g[p] for g in fixed])
        quantiles = np.percentile(values, [5, 25, 50, 75, 95], axis=0)
        stats = [dict(whislo=a, q1=b, med=m, q3=d, whishi=e) for a, b, m, d, e in quantiles.T]
        ax.bxp(stats, positions=rounds+(i-.5)*.35, widths=.27, manage_ticks=False,
               patch_artist=True, showfliers=False, boxprops=dict(fc=fill, ec=c, lw=1.05),
               medianprops=dict(color=c, lw=2), whiskerprops=dict(color=c, lw=1.1),
               capprops=dict(color=c, lw=1.1))
        handles.append(Patch(fc=fill, ec=c, label=p))
    ax.set(xticks=rounds, xlim=(.5, n+.5), ylim=(0, 1660), yticks=np.arange(0, 1601, 200),
           xlabel="测量轮次", ylabel="首字节耗时 (ms)")
    ax.tick_params(axis="x", length=0)
    legend_above(ax, handles)
    save(fig, "图5_五轮首字节耗时分布")


def faster_rounds(data):
    n = data["settings"]["rounds"]
    by_first = data["paired_all_rounds"]["ipv6_faster_rounds_by_first"]
    x = np.arange(n+1)
    bottom = np.zeros(n+1, dtype=int)
    fig, ax = axes(7.1, 3.65)
    for p, c in zip(PROTOCOLS, COLORS):
        counts = np.array(by_first[p])
        bars = ax.bar(x, counts, bottom=bottom, width=.6, color=c, ec="white", lw=.7)
        labels = [str(k) if k and 0 < i < n else "" for i, k in enumerate(counts)]
        ax.bar_label(bars, labels, label_type="center", color="white", fontsize=10.5)
        bottom += counts
    for i, total in enumerate(bottom):
        ax.text(i, total + 1.2, str(total), ha="center", va="bottom", fontsize=12)
    ax.set(xticks=x, xlim=(-.6, n+.6), ylim=(0, 60), yticks=np.arange(0, 61, 10),
           xlabel="五轮中 IPv6 首字节耗时更短的轮数", ylabel="域名数")
    ax.tick_params(axis="x", length=0)
    legend_above(ax, [Patch(fc=c, label=f"首轮 {p} 更快") for p, c in zip(PROTOCOLS, COLORS)])
    save(fig, "图6_IPv6响应更快的轮数")


if __name__ == "__main__":
    results = json.loads((OUT / "results.json").read_text(encoding="utf-8"))
    samples = results["paired_ttfb_ms"].values()
    v4, v6 = [np.concatenate([group[p] for group in samples]) for p in PROTOCOLS]
    result_tables(results)
    coverage(results)
    outcome_matrix(results)
    paired_scatter(v4, v6)
    latency_cdf(results, v4, v6)
    round_boxes(results)
    faster_rounds(results)
