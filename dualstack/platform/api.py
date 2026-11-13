"""本机平台 API 与静态界面；测量任务由独立 Python 进程执行。"""

import csv
import io
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import psutil
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from dualstack.timeutils import utc_now
from dualstack.platform import analytics, datasets
from dualstack.platform.models import (DefaultsInput, TaskInput,
                                       TemplateInput, TrancoInput, DatasetUpdate)
from dualstack.platform.store import (DEFAULT_DATABASE, ROOT, connect, encode, event, initialize,
                                      observations, rows, public_data)
from dualstack.platform.worker import network_check


FIELD_NAMES = {"name": "名称", "domain": "域名", "url": "测量 URL",
               "dataset_id": "数据集", "top_n": "前 N 名", "rank_from": "起始排名", "rank_to": "结束排名", "rounds": "测量轮数", "interval_seconds": "轮间等待时间",
               "concurrency": "并发网站数", "dns_timeout_seconds": "DNS 超时",
               "connect_timeout_seconds": "连接超时", "request_timeout_seconds": "请求总超时",
               "retries": "重试次数", "network_label": "网络名称", "address_mode": "地址测量模式",
               "failure_streak": "连续失败轮数", "slow_multiplier": "延迟增长倍数",
               "slow_min_ms": "延迟最小增量", "date_from": "开始日期", "date_to": "结束日期"}


def validation_message(error):
    """把表单校验结果转成可直接阅读的字段提示。"""
    field = str(error["loc"][-1]) if error["loc"] else ""
    label = FIELD_NAMES.get(field, "输入内容")
    kind, context = error["type"], error.get("ctx", {})
    if kind == "value_error":
        return str(context["error"])
    if kind in ("missing", "string_too_short"):
        return f"请填写{label}"
    if kind == "string_too_long":
        return f"{label}不能超过 {context['max_length']} 个字符"
    if kind in ("greater_than_equal", "less_than_equal", "greater_than"):
        comparison, key = {"greater_than_equal": ("不能小于", "ge"), "less_than_equal": ("不能大于", "le"), "greater_than": ("必须大于", "gt")}[kind]
        return f"{label}{comparison} {context[key]}"
    return f"{label}格式不正确"


def create_app(database=DEFAULT_DATABASE):
    database = Path(database).resolve()
    @asynccontextmanager
    async def lifespan(app):
        initialize(database)
        # 上传或版本查询在服务退出时中断，还没有创建独立导入进程。
        with connect(database) as connection:
            connection.execute("UPDATE datasets SET status='failed',error=?,finished_at=? WHERE status='importing' AND worker_pid IS NULL",
                               ("上次导入在文件准备阶段中断，请重试或重新上传。", utc_now()))
        yield
    app = FastAPI(title="双栈观测平台", lifespan=lifespan)
    app.state.database = database

    @app.exception_handler(RequestValidationError)
    async def input_error(request, exc):
        return JSONResponse(status_code=422, content={"detail": validation_message(exc.errors()[0])})

    @app.exception_handler(sqlite3.IntegrityError)
    async def duplicate_error(request, exc):
        return JSONResponse(status_code=409, content={"detail": "域名或名称已存在，请修改后保存"})

    def required(table, identity):
        found = rows(database, f"SELECT * FROM {table} WHERE id=?", (identity,))
        if not found:
            raise HTTPException(404, "记录不存在")
        return found[0]

    def defaults():
        return json.loads(rows(database, "SELECT value FROM preferences WHERE key='defaults'")[0]["value"])

    def decode_task(task):
        task = dict(task)
        task["settings"] = json.loads(task.pop("settings_json"))
        if "targets_json" in task:
            task["targets"] = json.loads(task.pop("targets_json"))
        if "environment_json" in task:
            task["environment"] = json.loads(task.pop("environment_json"))
        task["dataset"] = json.loads(task.pop("dataset_json", "{}"))
        # 服务重启后仍从真实进程判断任务；异常退出的任务明确标为失败。
        if task["status"] in ("running", "stopping") and task["worker_pid"] and not psutil.pid_exists(task["worker_pid"]):
            task.update(status="failed", error="后台进程已退出，已保存的数据仍可查看", finished_at=utc_now())
            with connect(database) as connection:
                connection.execute("UPDATE tasks SET status=?,error=?,finished_at=? WHERE id=?", (task["status"], task["error"], task["finished_at"], task["id"]))
        task["progress"] = round(task["completed_units"] / task["planned_units"] * 100, 1)
        return public_data(task)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": "2.0", "time": utc_now()}

    def required_dataset(identity):
        item = datasets.get_dataset(database, identity)
        if not item:
            raise HTTPException(404, "数据集不存在")
        return item

    @app.get("/api/datasets")
    def dataset_list():
        return [datasets.summary(required_dataset(row['id'])) for row in rows(database, "SELECT id FROM datasets ORDER BY created_at DESC")]

    @app.post("/api/datasets/tranco", status_code=201)
    def import_tranco(value: TrancoInput):
        item = datasets.create_dataset(database, value.name, 'tranco', selector=value.selector, value=value.value)
        return datasets.prepare_online(database, item['id'])

    @app.post("/api/datasets/upload", status_code=201)
    async def upload_dataset(request: Request, filename: str, name: str = '', list_id: str = '', list_date: date | None = None):
        if Path(filename).suffix.lower() not in ('.csv', '.zip'):
            raise HTTPException(422, "请选择 CSV 或 ZIP 榜单文件")
        item = datasets.create_dataset(database, name, 'upload', filename=filename, list_id=list_id.strip(), list_date=str(list_date) if list_date else '')
        destination = datasets.cache_directory(database, item['id']) / 'upload.bin'
        size = 0
        with destination.open('wb') as output:
            async for chunk in request.stream():
                output.write(chunk)
                size += len(chunk)
        with connect(database) as connection:
            connection.execute('UPDATE datasets SET downloaded_bytes=? WHERE id=?', (size, item['id']))
        datasets.launch_import(database, item['id'])
        return datasets.summary(required_dataset(item['id']))

    @app.get("/api/datasets/{identity}")
    def dataset_detail(identity: str):
        return datasets.summary(required_dataset(identity))

    @app.get("/api/datasets/{identity}/members")
    def dataset_members(identity: str, query: str = '', page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), top_n: int | None = Query(None, ge=1)):
        required_dataset(identity)
        conditions, parameters = ['dataset_id=?'], [identity]
        if top_n:
            conditions.append('rank<=?')
            parameters.append(top_n)
        clause = ' AND '.join(conditions)
        eligible = rows(database, 'SELECT COUNT(*) AS n FROM dataset_members WHERE ' + clause, parameters)[0]['n']
        if query.strip():
            conditions.append('domain LIKE ?')
            parameters.append('%' + query.strip() + '%')
        clause = ' AND '.join(conditions)
        total = rows(database, 'SELECT COUNT(*) AS n FROM dataset_members WHERE ' + clause, parameters)[0]['n']
        items = rows(database, 'SELECT rank,domain FROM dataset_members WHERE ' + clause + ' ORDER BY rank LIMIT ? OFFSET ?', [*parameters, page_size, (page-1)*page_size])
        return {'items': [{**item, 'name': item['domain'], 'url': 'https://' + item['domain'] + '/'} for item in items], 'total': total, 'eligible_count': eligible, 'page': page, 'page_size': page_size}

    @app.patch("/api/datasets/{identity}")
    def update_dataset(identity: str, value: DatasetUpdate):
        required_dataset(identity)
        with connect(database) as connection:
            connection.execute('UPDATE datasets SET archived=? WHERE id=?', (value.archived, identity))
        return datasets.summary(required_dataset(identity))

    @app.post("/api/datasets/{identity}/retry")
    def retry_dataset(identity: str):
        item = required_dataset(identity)
        if item['status'] != 'failed':
            raise HTTPException(409, "只有导入失败的数据集需要重试")
        with connect(database) as connection:
            connection.execute("UPDATE datasets SET status='importing',worker_pid=NULL,error='',finished_at=NULL WHERE id=?", (identity,))
        if item['source'] == 'tranco' and not item['source_url']:
            return datasets.prepare_online(database, identity)
        datasets.launch_import(database, identity)
        return datasets.summary(required_dataset(identity))

    @app.get("/api/templates")
    def templates():
        return [{"id": row["id"], "name": row["name"], "settings": json.loads(row["settings_json"])} for row in rows(database, "SELECT * FROM templates")]

    @app.post("/api/templates", status_code=201)
    def save_template(template: TemplateInput):
        with connect(database) as connection:
            identity = connection.execute("INSERT INTO templates(name,settings_json) VALUES(?,?)", (template.name, encode(template.settings.model_dump()))).lastrowid
        return {"id": identity}

    @app.put("/api/templates/{identity}")
    def update_template(identity: int, template: TemplateInput):
        required("templates", identity)
        with connect(database) as connection:
            connection.execute("UPDATE templates SET name=?,settings_json=? WHERE id=?", (template.name, encode(template.settings.model_dump()), identity))
        return {"id": identity}

    @app.delete("/api/templates/{identity}")
    def delete_template(identity: int):
        with connect(database) as connection:
            connection.execute("DELETE FROM templates WHERE id=?", (identity,))
        return {"deleted": identity}

    @app.get("/api/tasks")
    def tasks():
        columns = [row['name'] for row in rows(database, 'PRAGMA table_info(tasks)') if row['name'] not in ('targets_json', 'environment_json')]
        return [decode_task(task) for task in rows(database, "SELECT " + ','.join(columns) + " FROM tasks ORDER BY created_at DESC")]

    def new_task(name, settings, targets, dataset=None, top_n=None):
        identity = uuid4().hex[:12]
        targets = [{"name": target["domain"], **target} for target in targets]
        dataset = dataset or {}
        with connect(database) as connection:
            connection.execute("INSERT INTO tasks(id,name,status,created_at,settings_json,targets_json,planned_units,dataset_id,dataset_json,top_n,target_count) VALUES(?,?,'pending',?,?,?,?,?,?,?,?)",
                               (identity, name, utc_now(), encode(settings), encode(targets), len(targets)*settings["rounds"]*2, dataset.get('id'), encode(dataset), top_n, len(targets)))
        event(database, identity, f"实验已创建，将对 {len(targets)} 个域名进行 {settings['rounds']} 轮测量。")
        return decode_task(required("tasks", identity))

    def task_targets(value):
        try:
            return datasets.select_targets(database, value.dataset_id, value.top_n)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/tasks", status_code=201)
    def add_task(task: TaskInput):
        targets, dataset = task_targets(task)
        return new_task(task.name, task.settings.model_dump(), targets, dataset, task.top_n)

    @app.put("/api/tasks/{identity}")
    def update_task(identity: str, task: TaskInput):
        required("tasks", identity)
        targets, dataset = task_targets(task)
        with connect(database) as connection:
            changed = connection.execute("UPDATE tasks SET name=?,settings_json=?,targets_json=?,planned_units=?,dataset_id=?,dataset_json=?,top_n=?,target_count=? WHERE id=? AND status='pending'",
                                         (task.name, encode(task.settings.model_dump()), encode(targets), len(targets)*task.settings.rounds*2, dataset['id'], encode(dataset), task.top_n, len(targets), identity)).rowcount
            if not changed:
                raise HTTPException(409, "只能修改待执行的实验；已启动的实验请重新创建")
        event(database, identity, "已更新实验名称、测量参数和目标域名")
        return decode_task(required("tasks", identity))

    @app.get("/api/tasks/{identity}")
    def task_detail(identity: str, include_targets: bool = True):
        raw = required("tasks", identity)
        if not include_targets:
            raw.pop('targets_json')
        task = decode_task(raw)
        task["events"] = rows(database, "SELECT * FROM task_events WHERE task_id=? ORDER BY id DESC LIMIT 200", (identity,))
        task["observation_count"] = rows(database, 'SELECT COUNT(*) AS n FROM observations WHERE task_id=?', (identity,))[0]['n']
        return task

    @app.get("/api/tasks/{identity}/targets")
    def target_list(identity: str, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
        targets = json.loads(required('tasks', identity)['targets_json'])
        return public_data({'items': targets[(page-1)*page_size:page*page_size], 'total': len(targets), 'page': page, 'page_size': page_size})

    @app.post("/api/tasks/{identity}/start")
    def start_task(identity: str):
        required("tasks", identity)
        with connect(database) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM tasks WHERE status IN ('running','stopping')").fetchone():
                raise HTTPException(409, "已有实验运行中，请完成或停止后再启动，避免实验互相影响")
            updated = connection.execute("UPDATE tasks SET status='running',started_at=? WHERE id=? AND status='pending'", (utc_now(), identity)).rowcount
            if not updated:
                raise HTTPException(409, "任务已经启动；再次测量请使用重新执行")
        log_dir = database.parent / "task_logs"
        log_dir.mkdir(exist_ok=True)
        # Windows 脱离服务所在的 Job，关闭启动窗口也不会连带终止测量进程。
        options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB} if os.name == "nt" else {"start_new_session": True}
        with (log_dir / f"{identity}.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "dualstack.platform.worker", "--database", str(database), "--task-id", identity],
                                       cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)
        with connect(database) as connection:
            connection.execute("UPDATE tasks SET worker_pid=? WHERE id=?", (process.pid, identity))
        return decode_task(required("tasks", identity))

    @app.post("/api/tasks/{identity}/stop")
    def stop_task(identity: str):
        task = required("tasks", identity)
        if task["status"] not in ("pending", "running", "stopping"):
            raise HTTPException(409, "任务已结束")
        with connect(database) as connection:
            if task["status"] == "pending":
                connection.execute("UPDATE tasks SET status='stopped',finished_at=? WHERE id=?", (utc_now(), identity))
            else:
                connection.execute("UPDATE tasks SET status='stopping',stop_requested=1 WHERE id=?", (identity,))
        event(database, identity, "待执行的实验已取消。" if task["status"] == "pending" else "已请求停止实验。当前请求结束后，系统将不再测量后续域名。")
        return decode_task(required("tasks", identity))

    @app.post("/api/tasks/{identity}/rerun", status_code=201)
    def rerun_task(identity: str):
        task = required("tasks", identity)
        return new_task(task["name"] + " · 复测", json.loads(task["settings_json"]), json.loads(task["targets_json"]), json.loads(task["dataset_json"]), task["top_n"])

    @app.get("/api/observations")
    def observation_list(task_id: list[str] = Query(default=[]), domain: str | None = None, protocol: str | None = None,
                         page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
        conditions, parameters = [], []
        if task_id:
            conditions.append('task_id IN (' + ','.join('?' for _ in task_id) + ')')
            parameters.extend(task_id)
        for field, value in [('domain', domain), ('protocol', protocol)]:
            if value:
                conditions.append(field + '=?')
                parameters.append(value)
        clause = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        total = rows(database, 'SELECT COUNT(*) AS n FROM observations' + clause, parameters)[0]['n']
        selected = rows(database, 'SELECT * FROM observations' + clause + ' ORDER BY measured_at DESC,id DESC LIMIT ? OFFSET ?', [*parameters, page_size, (page-1)*page_size])
        items = [{**json.loads(row.pop('payload_json')), **row, 'run_id': row['task_id']} for row in selected]
        return public_data({'items': items, 'total': total, 'page': page, 'page_size': page_size})

    @app.get("/api/observations/{identity}")
    def observation_detail(identity: int):
        row = required("observations", identity)
        task = required("tasks", row["task_id"])
        return public_data({**json.loads(row.pop("payload_json")), **row, "environment": json.loads(task["environment_json"]),
                "settings": json.loads(task["settings_json"]), "task_name": task["name"]})

    @app.get('/api/domains')
    def domain_list(query: str = '', task_id: list[str] = Query(default=[]), dataset_id: str | None = None,
                    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
        conditions, parameters = [], []
        if task_id:
            conditions.append('task_id IN (' + ','.join('?' for _ in task_id) + ')')
            parameters.extend(task_id)
        if dataset_id:
            conditions.append('dataset_id=?')
            parameters.append(dataset_id)
        if query.strip():
            conditions.append('domain LIKE ?')
            parameters.append('%' + query.strip() + '%')
        clause = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        total = rows(database, 'SELECT COUNT(DISTINCT domain) AS n FROM observations' + clause, parameters)[0]['n']
        items = rows(database, 'SELECT domain,MAX(name) AS name FROM observations' + clause + ' GROUP BY domain ORDER BY domain LIMIT ? OFFSET ?', [*parameters, page_size, (page-1)*page_size])
        return {'items': items, 'total': total, 'page': page, 'page_size': page_size}

    def filtered_observations(task_id, dataset_id, domain, date_from, date_to, rank_from, rank_to):
        if date_from and date_to and date_from > date_to:
            raise HTTPException(422, "开始日期不能晚于结束日期")
        if rank_from and rank_to and rank_from > rank_to:
            raise HTTPException(422, "起始排名不能大于结束排名")
        data = observations(database, task_id, domain, dataset_id, rank_from, rank_to)
        if date_from or date_to:
            local_zone = timezone(timedelta(hours=8))
            data = [row for row in data if (not date_from or datetime.fromisoformat(row["measured_at"]).astimezone(local_zone).date() >= date_from)
                    and (not date_to or datetime.fromisoformat(row["measured_at"]).astimezone(local_zone).date() <= date_to)]
        return data

    @app.get("/api/analysis")
    def analysis(task_id: list[str] = Query(default=[]), dataset_id: str | None = None, domain: str | None = None,
                 date_from: date | None = None, date_to: date | None = None,
                 rank_from: int | None = Query(None, ge=1), rank_to: int | None = Query(None, ge=1)):
        return public_data(analytics.analyze(filtered_observations(task_id, dataset_id, domain, date_from, date_to, rank_from, rank_to)))

    @app.get("/api/comparison")
    def comparison(left: str, right: str):
        return public_data(analytics.batch_comparison(observations(database, [left, right]), left, right))

    @app.get("/api/anomalies")
    def anomalies(task_id: list[str] = Query(default=[]), domain: str | None = None):
        # 实验筛选只改变显示范围，响应变慢仍与该网站的完整历史比较。
        result = analytics.anomaly_list(observations(database, domain=domain), defaults())
        return public_data([item for item in result if not task_id or item["task_id"] in task_id])

    @app.get("/api/domain-detail")
    def domain_detail(domain: str):
        data = observations(database, domain=domain)
        latest = data[-1] if data else {'name': domain, 'domain': domain, 'url': f'https://{domain}/', 'source': ''}
        analyzed = analytics.analyze(data)
        return public_data({"site": {key: latest.get(key, '') for key in ['name', 'domain', 'url', 'source']},
                "observations": data, "analysis": analyzed, "sources": analyzed.get('sources', []),
                "anomalies": analytics.anomaly_list(data, defaults())})

    @app.get("/api/settings")
    def settings():
        return defaults()

    @app.put("/api/settings")
    def update_settings(value: DefaultsInput):
        with connect(database) as connection:
            connection.execute("UPDATE preferences SET value=? WHERE key='defaults'", (encode(value.model_dump()),))
        return value

    @app.post("/api/network-check")
    def check_network():
        result = network_check()
        with connect(database) as connection:
            connection.execute("INSERT INTO preferences VALUES('last_network_check',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (encode(result),))
        return result

    @app.get("/api/network-check")
    def last_check():
        result = rows(database, "SELECT value FROM preferences WHERE key='last_network_check'")
        return json.loads(result[0]["value"]) if result else None

    @app.get("/api/export.csv")
    def export_csv(task_id: list[str] = Query(default=[]), domain: str | None = None, dataset_id: str | None = None,
                   date_from: date | None = None, date_to: date | None = None,
                   rank_from: int | None = Query(None, ge=1), rank_to: int | None = Query(None, ge=1)):
        data = public_data(filtered_observations(task_id, dataset_id, domain, date_from, date_to, rank_from, rank_to))
        buffer = io.StringIO()
        if data:
            fields = list(dict.fromkeys(key for row in data for key in row))
            writer = csv.DictWriter(buffer, fieldnames=fields)
            writer.writeheader()
            writer.writerows(data)
        return Response(content="\ufeff" + buffer.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="dualstack-observations.csv"'})

    dist = ROOT / "frontend/dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return app


app = create_app(os.environ.get("DUALSTACK_PLATFORM_DATABASE", DEFAULT_DATABASE))
