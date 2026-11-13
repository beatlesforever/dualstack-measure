"""平台数据持久化；目标快照使历史实验独立于网站管理。"""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from dualstack.timeutils import utc_now
from dualstack.platform.models import DefaultsInput, TaskSettings

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE = ROOT / "data/platform.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL,
 list_id TEXT NOT NULL DEFAULT '', list_date TEXT NOT NULL DEFAULT '', source_url TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL, member_count INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, finished_at TEXT, archived INTEGER NOT NULL DEFAULT 0,
 original_filename TEXT NOT NULL DEFAULT '', cache_path TEXT NOT NULL DEFAULT '',
 selector TEXT NOT NULL DEFAULT '', selector_value TEXT NOT NULL DEFAULT '',
 imported_rows INTEGER NOT NULL DEFAULT 0, downloaded_bytes INTEGER NOT NULL DEFAULT 0,
 worker_pid INTEGER, error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS dataset_members(
 dataset_id TEXT NOT NULL REFERENCES datasets(id), rank INTEGER NOT NULL,
 domain TEXT NOT NULL, PRIMARY KEY(dataset_id,rank), UNIQUE(dataset_id,domain));
CREATE INDEX IF NOT EXISTS dataset_version ON datasets(source,list_id,status);
CREATE TABLE IF NOT EXISTS sites(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, domain TEXT NOT NULL UNIQUE,
 url TEXT NOT NULL, category TEXT NOT NULL, source TEXT NOT NULL, notes TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS collections(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, site_ids TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS templates(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, settings_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
 started_at TEXT, finished_at TEXT, settings_json TEXT NOT NULL, targets_json TEXT NOT NULL,
 environment_json TEXT NOT NULL DEFAULT '{}', planned_units INTEGER NOT NULL, completed_units INTEGER NOT NULL DEFAULT 0,
 current_round INTEGER NOT NULL DEFAULT 0, worker_pid INTEGER, stop_requested INTEGER NOT NULL DEFAULT 0,
 error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS observations(
 id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id), site_id INTEGER,
 round_number INTEGER NOT NULL, domain TEXT NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL,
 protocol TEXT NOT NULL, address_index INTEGER NOT NULL, attempt_number INTEGER NOT NULL,
 measured_at TEXT NOT NULL, outcome TEXT NOT NULL, access_success INTEGER, payload_json TEXT NOT NULL,
 UNIQUE(task_id, round_number, domain, protocol, address_index, attempt_number));
CREATE INDEX IF NOT EXISTS observation_task ON observations(task_id);
CREATE INDEX IF NOT EXISTS observation_domain ON observations(domain, measured_at);
CREATE TABLE IF NOT EXISTS task_events(id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
 created_at TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL);
"""


@contextmanager
def connect(path=DEFAULT_DATABASE):
    connection = sqlite3.connect(path, timeout=20)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def rows(path, sql, parameters=()):
    with connect(path) as connection:
        return [dict(row) for row in connection.execute(sql, parameters)]


def event(path, task_id, message, level="info"):
    with connect(path) as connection:
        connection.execute("INSERT INTO task_events(task_id,created_at,level,message) VALUES(?,?,?,?)",
                           (task_id, utc_now(), level, message))


def initialize(path=DEFAULT_DATABASE):
    """首次升级移除旧样本库；已经保存的实验及观测保持不变。"""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript(SCHEMA)
        task_columns = {row["name"] for row in connection.execute("PRAGMA table_info(tasks)")}
        for name, declaration in [("dataset_id", "TEXT"), ("dataset_json", "TEXT NOT NULL DEFAULT '{}'"),
                                  ("top_n", "INTEGER"), ("target_count", "INTEGER NOT NULL DEFAULT 0")]:
            if name not in task_columns:
                connection.execute(f"ALTER TABLE tasks ADD COLUMN {name} {declaration}")
        observation_columns = {row["name"] for row in connection.execute("PRAGMA table_info(observations)")}
        for name, declaration in [("dataset_id", "TEXT"), ("rank", "INTEGER")]:
            if name not in observation_columns:
                connection.execute(f"ALTER TABLE observations ADD COLUMN {name} {declaration}")
        connection.execute("CREATE INDEX IF NOT EXISTS observation_dataset_rank ON observations(dataset_id,rank)")
        if not connection.execute("SELECT 1 FROM preferences WHERE key='defaults'").fetchone():
            defaults = DefaultsInput(measurement=TaskSettings()).model_dump()
            connection.execute("INSERT INTO preferences VALUES('defaults',?)", (encode(defaults),))
        if not connection.execute("SELECT 1 FROM preferences WHERE key='dataset_platform_v1'").fetchone():
            connection.execute("DELETE FROM sites")
            connection.execute("DELETE FROM collections")
            connection.execute("UPDATE tasks SET target_count=json_array_length(targets_json)")
            connection.execute("INSERT INTO preferences VALUES('dataset_platform_v1','true')")
            if not connection.execute("SELECT 1 FROM templates").fetchone():
                connection.execute("INSERT INTO templates(name,settings_json) VALUES(?,?)", ("标准双栈实验", encode(TaskSettings().model_dump())))


def public_data(value):
    """旧记录中的类别只供旧采集器兼容，不再出现在平台接口与导出中。"""
    if isinstance(value, dict):
        return {key: public_data(item) for key, item in value.items() if key not in ("category", "categories", "类别")}
    if isinstance(value, list):
        return [public_data(item) for item in value]
    return value




def observations(path, task_ids=None, domain=None, dataset_id=None, rank_from=None, rank_to=None):
    conditions, parameters = [], []
    if task_ids:
        conditions.append("task_id IN (" + ",".join("?" for _ in task_ids) + ")")
        parameters.extend(task_ids)
    if domain:
        conditions.append("domain=?")
        parameters.append(domain)
    for condition, value in [('dataset_id=?', dataset_id), ('rank>=?', rank_from), ('rank<=?', rank_to)]:
        if value is not None:
            conditions.append(condition)
            parameters.append(value)
    sql = "SELECT * FROM observations" + (" WHERE " + " AND ".join(conditions) if conditions else "") + " ORDER BY measured_at,id"
    result = []
    for row in rows(path, sql, parameters):
        payload = json.loads(row.pop("payload_json"))
        result.append({**payload, **row, "run_id": row["task_id"]})
    return result
