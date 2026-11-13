"""根据只读查询和统计摘要绘制报告中的两幅结果图。"""

import json
import sqlite3
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
from matplotlib.ticker import PercentFormatter, ScalarFormatter
import numpy as np
import pandas as pd


DIRECTORY = Path(__file__).resolve().parent
ROOT = DIRECTORY.parents[1]
data = json.loads((DIRECTORY / "results.json").read_text(encoding="utf-8"))
font = FontProperties(fname="C:/Windows/Fonts/msyh.ttc")
plt.rcParams.update({"font.family": font.get_name(), "font.size": 10,
                     "axes.unicode_minus": False, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.titleweight": "bold",
                     "savefig.facecolor": "white", "svg.fonttype": "path"})
colors = ["#2675A6", "#D86B3C"]

fig, ax = plt.subplots(figsize=(8.6, 4.5), layout="constrained")
fields = ["tcp_connected", "tls_connected", "response_received", "access_success"]
x = np.arange(4)
for index, protocol in enumerate(["IPv4", "IPv6"]):
    values = data["comparable_protocols"][protocol]
    rates = [values["rates_percent"][key] for key in fields]
    bars = ax.bar(x + (index - .5) * .35, rates, width=.35, label=protocol, color=colors[index])
    for bar, rate, key in zip(bars, rates, fields):
        ax.text(bar.get_x() + bar.get_width() / 2, rate + 1.2,
                f"{rate:.2f}%\n{values['counts'][key]}/1029", ha="center", va="bottom", fontsize=8.5)
ax.set(xticks=x, xticklabels=["TCP 建连", "TLS 握手", "收到 HTTP 响应", "访问成功"],
       ylim=(0, 85), ylabel="成功比例", title="同轮双协议均有地址的请求结果")
ax.yaxis.set_major_formatter(PercentFormatter())
ax.grid(axis="y", alpha=.18)
ax.set_axisbelow(True)
ax.legend(loc="upper right", frameon=False)
fig.savefig(DIRECTORY / "reachability.png", dpi=180)
fig.savefig(DIRECTORY / "reachability.svg")
plt.close(fig)

with sqlite3.connect((ROOT / "data/platform.sqlite3").as_uri() + "?mode=ro", uri=True) as connection:
    connection.row_factory = sqlite3.Row
    records = [dict(row) for row in connection.execute(
        "SELECT domain,round_number,protocol,payload_json FROM observations "
        "WHERE task_id=? AND address_index=0 AND attempt_number=1 AND access_success=1", (data["task_id"],))]
for row in records:
    row["ttfb_ms"] = json.loads(row.pop("payload_json"))["ttfb_ms"]
frame = pd.DataFrame(records).pivot(index=["domain", "round_number"], columns="protocol", values="ttfb_ms").dropna()
delta = np.sort((frame.IPv6 - frame.IPv4).to_numpy())
fig, ax = plt.subplots(figsize=(8.6, 4.5), layout="constrained")
ax.step(delta, np.arange(1, len(delta) + 1) / len(delta) * 100, where="post", color=colors[0], linewidth=2)
median = float(np.median(delta))
ax.axvline(0, color="#777777", linewidth=1, linestyle="--")
ax.axvline(median, color=colors[1], linewidth=1.4, linestyle=":")
ax.scatter([median], [50], color=colors[1], zorder=4)
ax.annotate(f"差值中位数 +{median:.2f} ms", xy=(median, 50), xytext=(.57, .32), textcoords="axes fraction",
            arrowprops={"arrowstyle": "-", "color": colors[1]}, color=colors[1])
ax.text(.02, .96, f"{len(delta)} 对记录，涉及 {data['paired_domains']} 个域名\nIPv6 更快：152 对（{152/473*100:.2f}%）",
        transform=ax.transAxes, va="top", fontsize=10)
ax.set_xscale("symlog", linthresh=100)
ticks = [-5000, -1000, -200, 0, 200, 1000, 5000]
ax.set_xticks(ticks)
ax.xaxis.set_major_formatter(ScalarFormatter())
ax.set(ylim=(0, 101), xlabel="TTFB 差值：IPv6 − IPv4（ms；零附近线性，两侧对数刻度）",
       ylabel="累计比例", title="同域名、同轮双协议成功请求的首字节耗时差")
ax.yaxis.set_major_formatter(PercentFormatter())
ax.grid(alpha=.18)
fig.savefig(DIRECTORY / "paired_ttfb.png", dpi=180)
fig.savefig(DIRECTORY / "paired_ttfb.svg")
plt.close(fig)
print("已生成 reachability、paired_ttfb 的 PNG 和 SVG 图。")
