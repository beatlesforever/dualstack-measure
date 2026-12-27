# DualStack Measure · 双栈网络测量平台

这个项目用来测量同一域名通过 IPv4 和 IPv6 访问时的连接情况与响应速度。选择一份 Tranco 榜单和测量范围后，系统会查询每个域名的 A、AAAA 记录，分别发起 HTTPS 请求，并在网页中展示结果。

测量记录包含 DNS 查询、TCP 建连、TLS 握手和 HTTP 响应信息，可以用来比较两种协议的成功率、耗时和多轮访问情况。

[阅读实验报告](docs/实验报告.md) · [PDF 图表](docs/实验结果/PDF/) · [SVG 图表](docs/实验结果/SVG/) · [统计摘要](docs/实验结果/results.json) · [复现代码](docs/analysis/)

## 主要功能

- **管理测量样本：** 导入最新或指定版本的 Tranco 榜单，也可以上传 CSV、ZIP 文件。单份榜单最多包含 100 万个域名，一次实验可选排名前 1–10,000 名。
- **创建和控制实验：** 设置测量轮数、并发数、超时、地址模式和失败重试次数，查看进度与日志，停止实验或按原参数复测。
- **比较测量结果：** 查看地址配置、各阶段成功率和耗时分布，比较同一域名的双协议结果，也可以比较不同实验中的共同域名。
- **查看异常和原始记录：** 找出连续失败、双协议访问结果不同及首字节耗时升高的记录，按实验、域名、排名和日期筛选后导出 CSV。

![平台数据集管理界面](docs/report_assets/Tranco数据集_桌面.jpg)

## 系统架构

浏览器界面使用 Vue 3 和 ECharts，FastAPI 负责实验管理、数据查询和统计接口。榜单导入与网络测量分别在独立的 Python 进程中执行，结果写入 SQLite。DNS 查询使用 dnspython，HTTPS 请求由 curl 完成，统计计算使用 pandas。

![系统架构图](docs/report_assets/architecture.png)

测量任务与网页服务分开运行，刷新页面或重启网页服务时，已启动的实验会继续执行。界面通过数据库读取进度，测量进程每完成一次观测就保存结果。

每个实验都保存所用榜单的版本、域名名单和参数。更新榜单后，已有实验仍使用原来的样本；复测时也能沿用同一份名单。

## 开始使用

以下步骤适用于 Windows，需要 Git、Python 3.12 或更高版本，以及 curl 7.75 或更高版本。仓库已包含前端构建文件，运行平台时不需要安装 Node.js。

在 PowerShell 中执行：

```powershell
git clone https://github.com/beatlesforever/dualstack-measure.git
cd dualstack-measure
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
.\start_dashboard.cmd
```

双击 `start_dashboard.cmd` 后，服务就绪时会自动打开 <http://127.0.0.1:8765>。使用期间请保持启动窗口打开。再次双击脚本可重新打开网页。

1. 打开“数据集管理”，导入一份 Tranco 榜单。
2. 在“实验任务”中新建实验，选择榜单、前 N 名和测量参数，然后开始运行。
3. 在任务详情中查看进度和日志；完成后进入“结果分析”，查看图表或导出记录。

首次启动会自动创建 `data/platform.sqlite3`。数据库、下载的榜单和运行日志保存在本机的 `data/` 目录，不随 Git 提交。停止正在执行的测量，请在任务详情中点击“停止实验”。

## 测量方法

每轮分别查询域名的 A 和 AAAA 记录，有地址时再向 `https://域名/` 发起请求。curl 固定解析得到的 IP，分别使用 IPv4 和 IPv6，保留域名用于 Host 和 TLS SNI。请求采用 HTTPS GET、HTTP/1.1，每次建立独立连接，不跟随重定向。测量的是这一次 HTTPS 请求的耗时。

系统将“传输完成且 HTTP 状态码为 200–399”记为访问成功。没有解析到地址时，只保存 DNS 结果；访问成功率的分母是实际发起的请求数。DNS 单独计时，首字节耗时（TTFB）从 curl 请求开始计算，包含连接和 TLS 握手时间。

主要统计使用每轮首地址的首次请求。比较两种协议的成功率时，选取同一轮中同时解析到 A、AAAA 地址的域名。比较耗时时，再从中选取两种协议都访问成功的记录，按域名和轮次一一配对，计算 `IPv6 耗时 − IPv4 耗时`。

[测量流程图](docs/report_assets/measurement_flow.png)和[实验报告](docs/实验报告.md)介绍了地址选择、重试、统计方法与异常判定规则。

## 实验结果

2026 年 12 月 27 日，平台对 Tranco 榜单 `947W2`（2026 年 11 月 12 日）的前 1000 个域名完成了 5 轮测量。实验持续约 64 分钟，共保存 10000 条观测，发起 5650 次 HTTPS 请求。

| 实验 | 主要发现 |
| --- | --- |
| 地址部署 | 最后一轮有 344 个域名同时返回 A 和 AAAA，占 34.4%。其中 174 个通过 IPv6 访问成功。 |
| 可达性 | 同轮均有地址的 1720 组观测中，IPv4 成功率为 49.88%，IPv6 为 51.10%。12 个域名五轮都只有固定一种协议访问成功。 |
| 访问性能 | 在 825 对均成功的请求中，IPv6 有 553 对首字节耗时更短。逐对计算 IPv6 减 IPv4，差值中位数为 −63.86 ms。 |
| 短期稳定性 | 在双协议五轮均成功的 156 个域名中，有 118 个域名在多数轮次由 IPv6 领先，36 个域名五轮均由 IPv6 领先。 |

![825 对成功请求的 IPv4 和 IPv6 首字节耗时累积分布](docs/实验结果/SVG/图4_首字节耗时累积分布.svg)

在 825 对成功请求中，IPv4 有 386 次在 500 ms 内收到首字节，IPv6 有 466 次，相差 80 次。

完整的参数、分轮结果和分析过程见[实验报告](docs/实验报告.md)。报告图表和统计摘要随仓库提供，原始实验数据库保存在实验电脑上。

## 开发与测试

后端代码在 `dualstack/`，前端源码在 `frontend/src/`，测试在 `tests/`。系统设计图和界面示例在 `docs/report_assets/`。本次实验的统计和绘图代码在 `docs/analysis/`，图表与汇总数据在 `docs/实验结果/`。

修改前端后，在项目根目录安装依赖并重新构建：

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
```

开发时可以运行 `npm --prefix frontend run dev`。Vite 会把 `/api` 请求转发到本机的 8765 端口，后端需同时运行。

在项目根目录运行测试：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
```

接口文档位于 <http://127.0.0.1:8765/docs>。
