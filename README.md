# IPv4/IPv6 双栈网络测量与分析平台

当前主系统为 Vue 3 + ECharts 前端、FastAPI 接口、Python 独立测量进程和 SQLite 数据库。页面操作、后台测量、分析和导出使用同一份真实数据。

[实验报告](docs/实验报告.md)介绍系统架构、测量方法，以及 Tranco 前 1000 个域名的三轮实验结果。

![平台总览](docs/平台总览_桌面.jpg)

## 启动系统

首次使用时，先按下方“安装与运行”安装 Python 依赖。之后在项目目录双击 `start_dashboard.cmd`，浏览器打开 http://127.0.0.1:8765 。仓库包含构建后的前端，无须启动 Node 服务。

关闭服务窗口后，已经启动的实验继续在后台执行。再次启动平台即可查看进度；停止测量请使用任务详情中的“停止实验”。数据库保存在 `data/platform.sqlite3`，不要在任务运行时移动项目目录。

## 使用流程

1. 在“数据集管理”导入 Tranco 榜单。可以获取最新版本、指定日期或列表编号，也可以上传已有的 CSV 或 ZIP 文件。
2. 点击“新建实验”，选择数据集版本和排名前 N 个域名，设置轮数、间隔、并发、超时、地址模式和重试次数。
3. 保存待执行或立即运行。待执行任务可编辑或取消；开始后可查看进度、参数、网络环境、日志和全部测量记录。
4. 在“结果分析”按数据集、实验、排名区间、域名和日期筛选，查看阶段成功率、配对差值、耗时分布及跨实验比较。
5. 在网站详情查看地址变化、历史曲线、所有地址和重试结果；在“异常中心”查看失败、连续失败、双栈不对称和延迟升高的证据。
6. 导出当前已应用筛选范围内的 CSV 原始记录。日期按北京时间计算，包含开始和结束当天。模板和默认参数在“实验设置”管理，已有模板可直接编辑。

平台使用 Tranco 排名作为测量样本来源。每份榜单保存列表编号、榜单日期、来源链接和原始排名；不同版本独立保存，更新榜单不会修改已有实验的目标名单。榜单成员分页查询，不会一次向浏览器发送完整名单。已归档数据集仍可用于查看历史结果。

单个数据集最多导入 100 万个域名，单次实验可选择前 1–10,000 名。

“前 N 个”指榜单排名前 N 个域名，每个域名测量 `https://域名/`，不会自动添加 `www`。Tranco 标准榜单不提供网站内容分类，平台不再提供类别功能。原有手选样本和测试实验已从平台移除。

Tranco 官方网站：https://tranco-list.eu/ 。实验结果描述的是所选榜单样本在本机网络中的观测情况。

## 安装与运行

需要 Python 3.12+ 和 curl 7.75+。测量当前电脑所处网络的实际 IPv4/IPv6 状态。

```powershell
git clone https://github.com/beatlesforever/dualstack-measure.git
cd dualstack-measure
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
.\start_dashboard.cmd
```

也可以用 uv 创建环境与安装依赖。`requirements.txt` 固定当前验证版本，`pyproject.toml` 声明直接依赖。前端构建产物已放在 `frontend/dist`，普通运行不需要安装 Node。

首次启动会在 `data/` 中创建数据库，随后可从“数据集管理”导入榜单并创建实验。运行数据保存在本机，不随 Git 提交。仓库中的实验报告、统计摘要和图表记录了已完成实验的结果。

## 前端开发与测试

修改前端后执行：

```powershell
cd frontend
npm ci
npm run build
```

开发模式可运行 `npm run dev`；Vite 将 `/api` 转发到本机 8765 端口，需同时运行后端。生产模式由 FastAPI 直接提供构建后的页面。

后端与统计测试：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
```

交互式 API 文档：http://127.0.0.1:8765/docs 。指定独立数据库可设置 `DUALSTACK_PLATFORM_DATABASE` 环境变量。

## 测量与统计口径

- 每轮分别查询 A/AAAA，并以 curl 强制 IPv4/IPv6、固定解析所得地址，保留域名与 TLS SNI。
- HTTPS GET、HTTP/1.1、直接连接、不跟随重定向，每次请求独立建立连接。成功指完整传输且 HTTP 为 200–399。
- DNS 单独计时；TCP、TLS 采用 curl 阶段时间差；TTFB 和总耗时不包含独立 DNS 查询耗时。
- 无地址或 DNS 失败时不发 HTTP 请求，不进入请求成功率分母，仍保存 DNS 观测。
- 可选择首地址或全部返回地址；失败重试逐次保存，不覆盖首次失败。
- 协议主对比使用首地址首次请求；性能图只使用同实验、同轮、同网站且两种协议均成功的配对。全部地址和重试恢复另表展示。
- 双栈同轮成功率要求该轮两类地址都存在；“全部观测”展示全部首次请求口径。
- 跨批次比较只看两个实验共同测过的网站。可比较各协议的成功率和 TTFB 中位数，也可比较每站同轮配对的 IPv6 − IPv4 耗时差值；成功率变化以百分点表示。
- 系统将本次首字节耗时与该网站使用相同协议时的历史成功请求进行比较。比较最多使用最近 20 条成功记录，至少需要 3 条；历史记录可以来自此前的实验。连续失败次数则在每个实验内单独计算。
- 进度单位是“网站 × 协议 × 轮次”；该协议的所有地址和重试完成才计为一个单元。停止后保留已经完成的请求。

## 主要目录

| 路径 | 用途 |
| --- | --- |
| `frontend/src/` | 七个业务页面、图表和共用交互组件 |
| `frontend/dist/` | 可直接运行的前端构建产物 |
| `dualstack/platform/` | 平台 API、独立任务进程、SQLite 存储和分析 |
| `dualstack/dns_probe.py` / `http_probe.py` | DNS 与分阶段 HTTPS 测量 |
| `dualstack/platform/datasets.py` | Tranco 榜单导入、版本信息与成员查询 |
| `data/platform.sqlite3` | 平台数据、任务、观测、设置和日志 |
| `data/task_logs/` | 后台进程输出 |
| `data/datasets/` | 原始榜单 CSV、版本元数据与导入记录 |
| `tests/` | 测量、分析、任务状态、数据集与导出的测试 |
| `SYSTEM_CHECKLIST.md` | 系统验收记录 |

## 项目维护

旧版 Streamlit 页面、命令行采集器和报告生成器已移除，统一使用 `start_dashboard.cmd` 启动当前平台。根目录的开题报告 PDF 和 PPTX 是作业原始材料。

旧压缩包、旧数据库、测试备份、旧报告输出和旧截图已清理。当前系统的数据保存在 `data/platform.sqlite3`，榜单原始 CSV 和版本信息保存在 `data/datasets/`。
