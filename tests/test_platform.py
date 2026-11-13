"""平台闭环测试：网站、快照、任务状态、重试和分析口径。"""

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from dualstack.timeutils import utc_now
from dualstack.dns_probe import DnsResult
from dualstack.http_probe import parse_metrics
from dualstack.platform import analytics, worker, datasets
from dualstack.platform.api import create_app
from dualstack.platform.store import connect, observations, rows


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(datasets, "launch_import", datasets.run_import)
    with TestClient(create_app(tmp_path / "platform.sqlite3")) as client:
        yield client


def site(client, domain="example.com"):
    result = client.post("/api/datasets/upload", params={"filename": "test.csv", "name": "测试榜单", "list_id": "TEST"}, content=f"1,{domain}\n".encode())
    assert result.status_code == 201 and result.json()['status'] == 'completed'
    return datasets.select_targets(client.app.state.database, result.json()['id'], 1)[0][0]


def task(client, target, **settings):
    result = client.post("/api/tasks", json={"name": "测试实验", "dataset_id": target["dataset_id"], "top_n": 1, "settings": {"rounds": 1, "interval_seconds": 0, **settings}})
    assert result.status_code == 201
    return result.json()


def metrics(success=True, ttfb=100):
    raw = {"time_namelookup": .001, "time_connect": .01, "time_appconnect": .03,
           "time_pretransfer": .031, "time_starttransfer": ttfb/1000, "time_total": ttfb/1000+.01,
           "http_code": 200 if success else 503, "remote_ip": "192.0.2.1", "http_version": "1.1",
           "size_download": 10, "num_redirects": 0, "url_effective": "https://example.com/"}
    return parse_metrics(raw, 0, "")


def test_template_and_defaults_are_reused_without_mutating_tasks(client):
    target = site(client)
    experiment = task(client, target)
    settings = client.get("/api/settings").json()
    settings["measurement"]["rounds"] = 7
    assert client.put("/api/settings", json=settings).status_code == 200
    assert client.get(f"/api/tasks/{experiment['id']}").json()["settings"]["rounds"] == 1
    template = client.post("/api/templates", json={"name": "七轮实验", "settings": settings["measurement"]}).json()
    assert next(row for row in client.get("/api/templates").json() if row["id"] == template["id"])["settings"]["rounds"] == 7
    assert client.delete(f"/api/templates/{template['id']}").status_code == 200


def test_pending_task_and_template_can_be_edited_without_changing_started_tasks(client):
    first, second = site(client), site(client, 'second.example')
    experiment = task(client, first)
    template = client.post('/api/templates', json={"name": "原模板", "settings": {"rounds": 1}}).json()
    assert client.put(f"/api/templates/{template['id']}", json={"name": "已修改模板", "settings": {"rounds": 4}}).status_code == 200
    assert next(row for row in client.get('/api/templates').json() if row['id'] == template['id'])['settings']['rounds'] == 4
    updated = client.put(f"/api/tasks/{experiment['id']}", json={"name": "已修改实验", "dataset_id": second['dataset_id'], "top_n": 1, "settings": {"rounds": 4}})
    assert updated.status_code == 200
    assert updated.json()['planned_units'] == 8 and updated.json()['targets'][0]['domain'] == 'second.example'
    client.post(f"/api/tasks/{experiment['id']}/stop")
    assert client.put(f"/api/tasks/{experiment['id']}", json={"name": "不允许", "dataset_id": first['dataset_id'], "top_n": 1}).status_code == 409
    assert client.get(f"/api/tasks/{experiment['id']}").json()['name'] == '已修改实验'


def test_pending_stop_and_rerun_preserve_targets(client):
    target = site(client)
    experiment = task(client, target, retries=2, address_mode="all")
    assert client.post(f"/api/tasks/{experiment['id']}/stop").json()["status"] == "stopped"
    clone = client.post(f"/api/tasks/{experiment['id']}/rerun").json()
    assert clone["id"] != experiment["id"] and clone["status"] == "pending"
    assert clone["settings"] == experiment["settings"] and clone["targets"] == experiment["targets"]


def test_legacy_target_snapshot_can_be_rerun(client, monkeypatch):
    """原版目标没有名称和站点编号，复测仍应完成并保留原 URL。"""
    target = site(client)
    experiment = task(client, target)
    original_target = {key: target[key] for key in ["domain", "category", "url"]}
    database = client.app.state.database
    with connect(database) as connection:
        connection.execute("UPDATE tasks SET targets_json=? WHERE id=?", (json.dumps([original_target]), experiment["id"]))
    clone = client.post(f"/api/tasks/{experiment['id']}/rerun").json()
    assert clone["targets"][0] == {"name": target["domain"], "domain": target["domain"], "url": target["url"]}
    monkeypatch.setattr(worker, "network_check", lambda: {"ipv4_observed": True, "ipv6_observed": True})
    monkeypatch.setattr(worker, "query_dns", lambda *args: DnsResult("ok", ["192.0.2.1"], 2))
    monkeypatch.setattr(worker, "measure_http", lambda *args: metrics())
    worker.run_task(database, clone["id"])
    result = client.get(f"/api/tasks/{clone['id']}").json()
    assert result["status"] == "completed" and result["observation_count"] == 2


def test_worker_all_addresses_and_retries_remain_separate(client, monkeypatch):
    target = site(client)
    experiment = task(client, target, address_mode="all", retries=1)
    database = client.app.state.database
    monkeypatch.setattr(worker, "query_dns", lambda *args: DnsResult("ok", ["192.0.2.1", "192.0.2.2"], 2))
    calls = {}
    def fake_http(executable, target, protocol, address, settings):
        key = protocol, address
        calls[key] = calls.get(key, 0) + 1
        return metrics(success=calls[key] == 2)
    monkeypatch.setattr(worker, "measure_http", fake_http)
    worker.measure_site(database, experiment["id"], target, 0, 1, experiment["settings"])
    records = observations(database)
    assert len(records) == 8  # 两种协议 × 两个地址 × 两次尝试。
    assert {row["attempt_number"] for row in records} == {1, 2}
    assert sum(row["access_success"] for row in records) == 4
    analysis = client.get("/api/analysis").json()
    assert analysis["requests"] == 2 and analysis["pairs"] == []
    assert all(row["访问成功率(%)"] == 0 for row in analysis["summary"])
    assert len(analysis["endpoints"]) == 4
    assert all(row["requests"] == 1 and row["first_successes"] == 0 and row["final_successes"] == 1 and row["retry_attempts"] == 1 for row in analysis["endpoints"])
    assert rows(database, "SELECT completed_units FROM tasks")[0]["completed_units"] == 2


def test_stop_during_measurement_retains_partial_data(client, monkeypatch):
    target = site(client)
    experiment = task(client, target, address_mode="all", retries=1)
    database = client.app.state.database
    monkeypatch.setattr(worker, "query_dns", lambda *args: DnsResult("ok", ["192.0.2.1", "192.0.2.2"], 2))
    def stop_after_first(*args):
        with connect(database) as connection:
            connection.execute("UPDATE tasks SET stop_requested=1 WHERE id=?", (experiment["id"],))
        return metrics(False)
    monkeypatch.setattr(worker, "measure_http", stop_after_first)
    worker.measure_site(database, experiment["id"], target, 0, 1, experiment["settings"])
    assert len(observations(database)) == 1
    assert rows(database, "SELECT completed_units FROM tasks")[0]["completed_units"] == 0


def test_worker_no_dns_record_does_not_attempt_http(client, monkeypatch):
    target = site(client)
    experiment = task(client, target)
    monkeypatch.setattr(worker, "query_dns", lambda *args: DnsResult("no_record", [], 2))
    monkeypatch.setattr(worker, "measure_http", lambda *args: pytest.fail("无地址不应发起请求"))
    worker.measure_site(client.app.state.database, experiment["id"], target, 0, 1, experiment["settings"])
    data = client.get("/api/analysis").json()
    assert data["count"] == 2 and data["requests"] == 0
    assert all(row["访问成功率(%)"] is None for row in data["summary"])


def test_worker_completes_and_records_environment(client, monkeypatch):
    target = site(client)
    experiment = task(client, target, rounds=2)
    monkeypatch.setattr(worker, "network_check", lambda: {"ipv4_observed": True, "ipv6_observed": True})
    monkeypatch.setattr(worker, "query_dns", lambda *args: DnsResult("ok", ["192.0.2.1"], 2))
    monkeypatch.setattr(worker, "measure_http", lambda *args: metrics())
    worker.run_task(client.app.state.database, experiment["id"])
    result = client.get(f"/api/tasks/{experiment['id']}").json()
    assert result["status"] == "completed" and result["progress"] == 100
    assert result["observation_count"] == 4 and len(client.get("/api/analysis", params={"task_id": experiment["id"]}).json()["pairs"]) == 2
    assert result["environment"]["ipv6_observed"] is True
    export = client.get("/api/export.csv").text
    assert "attempt_number" in export and "example.com" in export


def test_worker_program_error_is_task_failure(client, monkeypatch):
    target = site(client)
    experiment = task(client, target)
    def broken():
        raise RuntimeError("明确的测试错误")
    monkeypatch.setattr(worker, "network_check", broken)
    with pytest.raises(RuntimeError):
        worker.run_task(client.app.state.database, experiment["id"])
    result = client.get(f"/api/tasks/{experiment['id']}").json()
    assert result["status"] == "failed" and "明确的测试错误" in result["error"]
    assert result["observation_count"] == 0


def test_anomaly_rules_and_batch_comparison(client):
    target = site(client)
    experiment = task(client, target, rounds=4)
    database = client.app.state.database
    for round_number in range(1, 5):
        for protocol in ["IPv4", "IPv6"]:
            payload = {**metrics(protocol == "IPv4", 500 if round_number == 4 else 100),
                       "measured_at": utc_now(), "dns_status": "ok", "dns_elapsed_ms": 1,
                       "dns_addresses_json": '["192.0.2.1"]'}
            worker.save_observation(database, experiment["id"], target, round_number, protocol, 0, 1, payload)
    alerts = client.get("/api/anomalies").json()
    kinds = {row["kind"] for row in alerts}
    assert kinds == {"failure", "asymmetric", "consecutive", "slow"}
    assert len([row for row in alerts if row["kind"] == "asymmetric"]) == 4
    assert len([row for row in alerts if row["kind"] == "slow"]) == 1
    assert client.get("/api/comparison", params={"left": experiment["id"], "right": "missing"}).json() == []


def test_empty_platform_api_is_useful(client):
    assert client.get("/api/analysis").json()["count"] == 0
    assert client.get("/api/anomalies").json() == []
    assert client.get("/api/observations/99999").status_code == 404


def test_filtering_anomalies_does_not_change_historical_baseline(client):
    target = site(client)
    previous, current = task(client, target, rounds=3), task(client, target)
    for experiment, numbers, delay in [(previous, [1, 2, 3], 100), (current, [1], 500)]:
        for number in numbers:
            payload = {**metrics(ttfb=delay), "measured_at": utc_now(), "dns_status": "ok",
                       "dns_elapsed_ms": 1, "dns_addresses_json": '["192.0.2.1"]'}
            worker.save_observation(client.app.state.database, experiment["id"], target, number, "IPv4", 0, 1, payload)
    all_alerts = client.get("/api/anomalies").json()
    selected = client.get("/api/anomalies", params={"task_id": current["id"]}).json()
    assert len(selected) == 1 and selected[0]["kind"] == "slow"
    assert selected == [item for item in all_alerts if item["task_id"] == current["id"]]


def test_batch_comparison_uses_common_sites_and_within_site_medians(client):
    """批次比较先配对再按站汇总；多出的站点不能进入共同样本。"""
    target = site(client)
    extra = site(client, "extra.example")
    left, right = task(client, target, rounds=3), task(client, target, rounds=3)
    database = client.app.state.database
    for experiment, differences in [(left, [10, 20, 90]), (right, [40, 50, 60])]:
        for number, difference in enumerate(differences, 1):
            for protocol in ["IPv4", "IPv6"]:
                payload = {**metrics(ttfb=100 + (difference if protocol == "IPv6" else 0)),
                           "measured_at": utc_now(), "dns_status": "ok", "dns_elapsed_ms": 1,
                           "dns_addresses_json": '["192.0.2.1"]', "selected_ip": "192.0.2.1"}
                worker.save_observation(database, experiment["id"], target, number, protocol, 0, 1, payload)
                if experiment is left:
                    worker.save_observation(database, experiment["id"], extra, number, protocol, 0, 1, payload)
    result = client.get("/api/comparison", params={"left": left["id"], "right": right["id"]}).json()
    assert len(result) == 1
    assert {key: result[0][key] for key in ["domain", "left_ms", "right_ms", "change_ms"]} == {"domain": "example.com", "left_ms": 20.0, "right_ms": 50.0, "change_ms": 30.0}
    assert result[0]["ipv4_ttfb"] == {"left": 100.0, "right": 100.0, "change": 0.0}
    assert result[0]["ipv6_ttfb"] == {"left": 120.0, "right": 150.0, "change": 30.0}
    assert result[0]["ipv6_success"] == {"left": 100.0, "right": 100.0, "change": 0.0}


def test_batch_comparison_preserves_single_protocol_and_failure_changes(client):
    """没有双栈成功配对时，仍可比较实际测到的协议与成功率。"""
    target = site(client)
    left, right = task(client, target, rounds=2), task(client, target, rounds=2)
    for experiment, delays in [(left, [(True, 100), (True, 100)]), (right, [(True, 300), (False, 300)])]:
        for number, (success, delay) in enumerate(delays, 1):
            payload = {**metrics(success, delay), "measured_at": utc_now(), "dns_status": "ok",
                       "dns_elapsed_ms": 1, "dns_addresses_json": '["192.0.2.1"]'}
            worker.save_observation(client.app.state.database, experiment["id"], target, number, "IPv4", 0, 1, payload)
    result = client.get("/api/comparison", params={"left": left["id"], "right": right["id"]}).json()[0]
    assert result["change_ms"] is None
    assert result["ipv4_ttfb"] == {"left": 100.0, "right": 300.0, "change": 200.0}
    assert result["ipv4_success"] == {"left": 100.0, "right": 50.0, "change": -50.0}
    assert result["ipv6_success"] == {"left": None, "right": None, "change": None}


def test_export_matches_dataset_filter_and_evidence_keeps_environment(client, monkeypatch):
    target = site(client)
    experiment = task(client, target)
    database = client.app.state.database
    monkeypatch.setattr(worker, "network_check", lambda: {"network": "测试环境", "ipv4_observed": True, "ipv6_observed": True})
    monkeypatch.setattr(worker, "query_dns", lambda *args: DnsResult("ok", ["192.0.2.1"], 2))
    monkeypatch.setattr(worker, "measure_http", lambda *args: metrics())
    worker.run_task(database, experiment["id"])
    export = client.get("/api/export.csv", params={"dataset_id": target["dataset_id"]})
    exported = list(csv.DictReader(io.StringIO(export.text.lstrip('\ufeff'))))
    assert len(exported) == 2 and {row["domain"] for row in exported} == {"example.com"}
    assert client.get("/api/export.csv", params={"dataset_id": "不存在"}).text == '\ufeff'
    detail = client.get(f"/api/observations/{exported[0]['id']}").json()
    assert detail["environment"]["network"] == "测试环境"
    assert detail["settings"]["rounds"] == 1


def test_analysis_and_export_share_beijing_date_boundaries(client):
    target = site(client)
    experiment = task(client, target, rounds=4)
    timestamps = ['2026-11-12T15:59:59+00:00', '2026-11-12T16:00:00+00:00',
                  '2026-11-13T15:59:59+00:00', '2026-11-13T16:00:00+00:00']
    for number, timestamp in enumerate(timestamps, 1):
        payload = {**metrics(), "measured_at": timestamp, "dns_status": "ok", "dns_elapsed_ms": 1,
                   "dns_addresses_json": '["192.0.2.1"]'}
        worker.save_observation(client.app.state.database, experiment['id'], target, number, 'IPv4', 0, 1, payload)
    params = {'date_from': '2026-11-13', 'date_to': '2026-11-13'}
    assert client.get('/api/analysis', params=params).json()['count'] == 2
    exported = list(csv.DictReader(io.StringIO(client.get('/api/export.csv', params=params).text.lstrip('\ufeff'))))
    assert [int(row['round_number']) for row in exported] == [2, 3]
    invalid = client.get('/api/analysis', params={'date_from':'2026-11-14', 'date_to':'2026-11-13'})
    assert invalid.status_code == 422 and invalid.json()['detail'] == '开始日期不能晚于结束日期'
