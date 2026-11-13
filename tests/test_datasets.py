"""榜单版本、分页、导入生命周期和来源追溯的集成测试。"""

import csv
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from dualstack.platform import datasets, worker
from dualstack.platform.api import create_app
from dualstack.platform.store import connect, initialize, rows


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(datasets, 'launch_import', datasets.run_import)
    with TestClient(create_app(tmp_path / 'platform.sqlite3')) as value:
        yield value


def upload(client, text='1,example.com\n3,third.example\n', **params):
    return client.post('/api/datasets/upload', params={'filename': 'ranking.csv', **params}, content=text.encode()).json()


def create_task(client, dataset, top_n=3):
    response = client.post('/api/tasks', json={'name': '榜单实验', 'dataset_id': dataset['id'], 'top_n': top_n, 'settings': {'rounds': 1}})
    assert response.status_code == 201
    return response.json()


def test_csv_and_zip_keep_version_and_rank_gaps(client):
    item = upload(client, list_id='ABC12', list_date='2026-11-12')
    assert item['status'] == 'completed' and item['count'] == 2
    assert item['list_id'] == 'ABC12' and item['list_date'] == '2026-11-12'
    preview = client.get(f"/api/datasets/{item['id']}/members", params={'top_n': 2}).json()
    assert preview['eligible_count'] == 1 and [row['rank'] for row in preview['items']] == [1]
    experiment = create_task(client, item, 2)
    assert experiment['target_count'] == 1 and experiment['targets'][0]['rank'] == 1
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as package:
        package.writestr('ranking.csv', 'rank,domain\n1,third.example\n2,example.com\n')
    other = client.post('/api/datasets/upload', params={'filename': 'ranking.zip', 'list_id': 'XYZ45'}, content=archive.getvalue()).json()
    assert other['status'] == 'completed' and other['list_date'] == ''
    second = create_task(client, other)
    assert second['targets'][0]['domain'] == 'third.example' and second['targets'][0]['rank'] == 1
    assert client.get(f"/api/tasks/{experiment['id']}").json()['targets'][0]['domain'] == 'example.com'
    directory = datasets.cache_directory(client.app.state.database, item['id'])
    assert (directory / 'source.csv').read_text() == '1,example.com\n3,third.example\n'


def test_members_search_pagination_and_large_task_stay_bounded(client):
    item = upload(client, ''.join(f'{rank},domain{rank}.example\n' for rank in range(1, 10002)))
    assert item['count'] == 10001
    page = client.get(f"/api/datasets/{item['id']}/members", params={'page': 2, 'page_size': 50}).json()
    assert len(page['items']) == 50 and page['items'][0]['rank'] == 51 and page['total'] == 10001
    search = client.get(f"/api/datasets/{item['id']}/members", params={'query': 'domain10001.'}).json()
    assert search['total'] == 1 and search['items'][0]['rank'] == 10001
    experiment = create_task(client, item, 10000)
    assert experiment['target_count'] == 10000
    light = client.get(f"/api/tasks/{experiment['id']}", params={'include_targets': 'false'}).json()
    assert 'targets' not in light and 'analysis' not in light
    assert 'targets' not in client.get('/api/tasks').json()[0]
    assert 'environment' not in client.get('/api/tasks').json()[0]
    targets = client.get(f"/api/tasks/{experiment['id']}/targets", params={'page': 200, 'page_size': 50}).json()
    assert len(targets['items']) == 50 and targets['items'][-1]['rank'] == 10000
    assert client.post('/api/tasks', json={'name': '超出上限', 'dataset_id': item['id'], 'top_n': 10001}).status_code == 422


@pytest.mark.parametrize('selector,value,endpoint', [('latest', '', 'date/latest'), ('date', '2026-11-12', 'date/20261112'), ('id', 'abc12', 'id/ABC12')])
def test_online_import_resolves_fixed_metadata_and_reuses_version(client, monkeypatch, selector, value, endpoint):
    urls = []
    metadata = {'list_id': 'ABC12', 'available': True, 'download': 'https://tranco-list.eu/download/ABC12/1000000', 'configuration': {'endDate': '2026-11-12'}}
    def urlopen(request, timeout):
        urls.append(request.full_url)
        return io.BytesIO(json.dumps(metadata).encode() if '/api/' in request.full_url else b'1,example.com\n2,second.example\n')
    monkeypatch.setattr(datasets.urllib.request, 'urlopen', urlopen)
    item = client.post('/api/datasets/tranco', json={'selector': selector, 'value': value}).json()
    assert urls[0] == 'https://tranco-list.eu/api/lists/' + endpoint
    assert item['status'] == 'completed' and item['list_id'] == 'ABC12' and item['list_date'] == '2026-11-12'
    again = client.post('/api/datasets/tranco', json={'selector': selector, 'value': value}).json()
    assert again['reused'] and again['id'] == item['id']
    assert len(client.get('/api/datasets').json()) == 1
    assert rows(client.app.state.database, 'SELECT COUNT(*) AS n FROM dataset_members')[0]['n'] == 2
    cached = datasets.cache_directory(client.app.state.database, item['id']) / 'metadata.json'
    assert json.loads(cached.read_text(encoding='utf-8')) == metadata


def test_failed_import_is_visible_retryable_and_has_no_partial_members(client):
    item = upload(client, '1,example.com\n1,second.example\n')
    assert item['status'] == 'failed' and '重复' in item['error'] and item['count'] == 0
    assert client.get(f"/api/datasets/{item['id']}/members").json()['total'] == 0
    path = datasets.cache_directory(client.app.state.database, item['id']) / 'upload.bin'
    path.write_text('1,example.com\n', encoding='utf-8')
    retried = client.post(f"/api/datasets/{item['id']}/retry").json()
    assert retried['status'] == 'completed' and retried['count'] == 1
    with connect(client.app.state.database) as connection:
        connection.execute("UPDATE datasets SET status='importing',worker_pid=999999999 WHERE id=?", (item['id'],))
    interrupted = client.get(f"/api/datasets/{item['id']}").json()
    assert interrupted['status'] == 'failed' and '请重试' in interrupted['error']


def test_archive_preserves_task_snapshot_and_rerun(client):
    item = upload(client, list_id='ABC12')
    experiment = create_task(client, item)
    assert client.patch(f"/api/datasets/{item['id']}", json={'archived': True}).json()['archived']
    assert client.post('/api/tasks', json={'name': '归档后创建', 'dataset_id': item['id'], 'top_n': 3}).status_code == 400
    clone = client.post(f"/api/tasks/{experiment['id']}/rerun").json()
    assert clone['targets'] == experiment['targets'] and clone['dataset'] == experiment['dataset']
    assert clone['top_n'] == 3
    client.patch(f"/api/datasets/{item['id']}", json={'archived': False})
    assert create_task(client, item)['target_count'] == 2


def test_observations_and_export_keep_sources_without_category(client):
    first, second = upload(client, list_id='ABC12'), upload(client, '2,example.com\n', list_id='XYZ45')
    for dataset in [first, second]:
        experiment = create_task(client, dataset)
        target = experiment['targets'][0]
        payload = {'measured_at': '2026-11-13T00:00:00+00:00', 'outcome': 'dns_no_record', 'attempted': False, 'dns_status': 'no_record', 'dns_elapsed_ms': 1, 'dns_addresses_json': '[]', 'category': '旧类别', 'nested': {'category': '旧类别'}}
        worker.save_observation(client.app.state.database, experiment['id'], target, 1, 'IPv4', 0, 1, payload)
    listed = client.get('/api/observations', params={'page_size': 1}).json()
    assert len(listed['items']) == 1 and listed['total'] == 2 and 'category' not in json.dumps(listed)
    assert client.get('/api/domains').json()['items'] == [{'domain': 'example.com', 'name': 'example.com'}]
    detail = client.get('/api/domain-detail', params={'domain': 'example.com'}).json()
    assert len(detail['sources']) == 2 and len(detail['observations']) == 2
    params = {'dataset_id': second['id'], 'rank_from': 2, 'rank_to': 2}
    assert client.get('/api/analysis', params=params).json()['count'] == 1
    exported = list(csv.DictReader(io.StringIO(client.get('/api/export.csv', params=params).text.lstrip('\ufeff'))))
    assert len(exported) == 1 and exported[0]['list_id'] == 'XYZ45' and exported[0]['rank'] == '2'
    assert 'category' not in json.dumps(exported)
    assert client.get('/api/analysis', params={'rank_from': 3, 'rank_to': 2}).status_code == 422
    assert client.get('/api/domain-detail', params={'domain': 'unmeasured.example'}).json()['observations'] == []


def test_migration_removes_old_catalog_once_and_retains_history(client):
    database = client.app.state.database
    item = upload(client)
    experiment = create_task(client, item)
    with connect(database) as connection:
        connection.execute("DELETE FROM preferences WHERE key='dataset_platform_v1'")
        connection.execute("INSERT INTO sites(name,domain,url,category,source,notes,created_at,updated_at) VALUES('旧样本','old.example','https://old.example/','旧类别','','','','')")
        connection.execute("INSERT INTO collections(name,site_ids) VALUES('旧集合','[1]')")
        connection.execute('DELETE FROM templates')
    initialize(database)
    assert rows(database, 'SELECT * FROM sites') == [] and rows(database, 'SELECT * FROM collections') == []
    assert rows(database, 'SELECT id,target_count FROM tasks') == [{'id': experiment['id'], 'target_count': 2}]
    with connect(database) as connection:
        connection.execute('DELETE FROM templates')
    initialize(database)
    assert rows(database, 'SELECT * FROM templates') == []


def test_service_restart_marks_interrupted_preparation_failed(tmp_path):
    database = tmp_path / 'platform.sqlite3'
    initialize(database)
    item = datasets.create_dataset(database, '中断的上传', 'upload', filename='ranking.csv')
    with TestClient(create_app(database)) as client:
        result = client.get(f"/api/datasets/{item['id']}").json()
        assert result['status'] == 'failed' and '中断' in result['error']
