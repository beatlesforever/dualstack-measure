"""下载和导入 Tranco 榜单；成员按排名存储，页面只读取当前页。"""

import argparse
import csv
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from uuid import uuid4

import psutil

from dualstack.timeutils import utc_now
from dualstack.platform.store import ROOT, connect, encode, rows

MAX_MEMBERS = 1_000_000


def summary(row):
    result = {key: value for key, value in dict(row).items() if key not in ('cache_path', 'worker_pid', 'selector_value')}
    result['count'] = result.pop('member_count')
    result['archived'] = bool(result['archived'])
    return result


def get_dataset(database, identity):
    found = rows(database, 'SELECT * FROM datasets WHERE id=?', (identity,))
    if not found:
        return None
    dataset = found[0]
    # 导入进程意外退出后允许重试，不能一直显示正在导入。
    if dataset['status'] == 'importing' and dataset['worker_pid'] and not psutil.pid_exists(dataset['worker_pid']):
        mark_failed(database, identity, '导入进程已结束，但榜单尚未导入完成，请重试。')
        dataset = rows(database, 'SELECT * FROM datasets WHERE id=?', (identity,))[0]
    return dataset


def create_dataset(database, name, source, *, selector='', value='', filename='', list_id='', list_date=''):
    identity = uuid4().hex[:12]
    with connect(database) as connection:
        connection.execute("""INSERT INTO datasets(id,name,source,list_id,list_date,status,created_at,selector,selector_value,original_filename)
            VALUES(?,?,?,?,?,'importing',?,?,?,?)""",
            (identity, name or ('Tranco 榜单' if source == 'tranco' else Path(filename).stem), source,
             list_id, list_date, utc_now(), selector, value, Path(filename).name))
    return get_dataset(database, identity)


def cache_directory(database, identity):
    directory = Path(database).parent / 'datasets' / identity
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def resolve_tranco(selector, value):
    if selector == 'id':
        version = value.strip().upper()
        if not re.fullmatch(r'[A-Z0-9]+', version):
            raise ValueError('列表 ID 只能包含英文字母和数字。')
        address = f'https://tranco-list.eu/api/lists/id/{version}'
    else:
        version = 'latest' if selector == 'latest' else value.replace('-', '')
        if version != 'latest' and not re.fullmatch(r'\d{8}', version):
            raise ValueError('请按 YYYY-MM-DD 填写榜单日期。')
        address = f'https://tranco-list.eu/api/lists/date/{version}'
    request = urllib.request.Request(address, headers={'User-Agent': 'DualStackCourse/2.0'})
    with urllib.request.urlopen(request, timeout=30) as response:
        metadata = json.load(response)
    if not metadata['available']:
        raise ValueError('这个版本的 Tranco 榜单尚不可下载，请换一个日期或列表 ID。')
    return metadata


def mark_failed(database, identity, message):
    with connect(database) as connection:
        connection.execute("UPDATE datasets SET status='failed',error=?,finished_at=? WHERE id=?", (message, utc_now(), identity))


def prepare_online(database, identity):
    """先取得固定版本信息，再交给独立进程下载大文件。"""
    dataset = get_dataset(database, identity)
    try:
        metadata = resolve_tranco(dataset['selector'], dataset['selector_value'])
        existing = rows(database, "SELECT * FROM datasets WHERE source='tranco' AND list_id=? AND status='completed' AND id<>?", (metadata['list_id'], identity))
        if existing:
            with connect(database) as connection:
                connection.execute('DELETE FROM datasets WHERE id=?', (identity,))
            return {**summary(existing[0]), 'reused': True}
        directory = cache_directory(database, identity)
        (directory / 'metadata.json').write_text(encode(metadata), encoding='utf-8')
        list_date = metadata.get('configuration', {}).get('endDate', '')
        name = dataset['name'] if dataset['name'] != 'Tranco 榜单' else f"Tranco {list_date or metadata['list_id']}"
        with connect(database) as connection:
            connection.execute('UPDATE datasets SET name=?,list_id=?,list_date=?,source_url=?,original_filename=? WHERE id=?',
                               (name, metadata['list_id'], list_date, metadata['download'], f"tranco_{metadata['list_id']}.csv", identity))
        launch_import(database, identity)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        mark_failed(database, identity, import_error(exc))
    return summary(get_dataset(database, identity))


def import_error(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return f'Tranco 服务器返回 HTTP {exc.code}，请检查日期或列表 ID 后重试。'
    if isinstance(exc, (urllib.error.URLError, TimeoutError)):
        return '无法连接 Tranco，请检查网络后重试，也可以下载榜单后上传 CSV 或 ZIP 文件。'
    if isinstance(exc, sqlite3.IntegrityError):
        return '榜单包含重复的排名或域名，请检查文件后重新导入。'
    if isinstance(exc, UnicodeError):
        return '文件编码无法读取，请使用 UTF-8 编码的 CSV 文件。'
    if isinstance(exc, zipfile.BadZipFile):
        return 'ZIP 文件无法读取，请确认文件已完整下载。'
    return str(exc)


def launch_import(database, identity):
    directory = cache_directory(database, identity)
    options = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB} if os.name == 'nt' else {'start_new_session': True}
    with (directory / 'import.log').open('w', encoding='utf-8') as log:
        process = subprocess.Popen([sys.executable, '-X', 'utf8', '-m', 'dualstack.platform.datasets', '--database', str(Path(database).resolve()), '--dataset-id', identity],
                                   cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)
    with connect(database) as connection:
        connection.execute('UPDATE datasets SET worker_pid=? WHERE id=?', (process.pid, identity))


def download_file(database, dataset, directory):
    destination = directory / 'download.bin'
    request = urllib.request.Request(dataset['source_url'], headers={'User-Agent': 'DualStackCourse/2.0'})
    total = 0
    with urllib.request.urlopen(request, timeout=60) as response, destination.open('wb') as output:
        while chunk := response.read(512 * 1024):
            output.write(chunk)
            total += len(chunk)
            with connect(database) as connection:
                connection.execute('UPDATE datasets SET downloaded_bytes=? WHERE id=?', (total, dataset['id']))
    return destination


def csv_file(source, directory):
    """保留原始文件，另存一份实际导入的 CSV，便于核对榜单。"""
    target = directory / 'source.csv'
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as archive:
            files = [name for name in archive.namelist() if name.lower().endswith('.csv') and not name.endswith('/')]
            if len(files) != 1:
                raise ValueError('ZIP 中应包含一个榜单 CSV 文件。')
            with archive.open(files[0]) as content, target.open('wb') as output:
                shutil.copyfileobj(content, output)
    else:
        shutil.copyfile(source, target)
    return target


def import_csv(database, identity, source):
    """逐批写入百万域名，避免把完整榜单同时读入内存。"""
    batch, count = [], 0
    with connect(database) as connection:
        connection.execute('DELETE FROM dataset_members WHERE dataset_id=?', (identity,))
        connection.execute('UPDATE datasets SET member_count=0,imported_rows=0 WHERE id=?', (identity,))
    with Path(source).open(encoding='utf-8-sig', newline='') as content:
        for line, fields in enumerate(csv.reader(content), 1):
            if not fields:
                continue
            if line == 1 and fields[0].strip().lower() in ('rank', 'ranking', '排名'):
                continue
            if len(fields) < 2 or not fields[0].strip().isdigit():
                raise ValueError(f'第 {line} 行格式不正确，每行应为“排名,域名”。')
            rank, domain = int(fields[0]), fields[1].strip().lower().rstrip('.')
            if rank < 1 or '.' not in domain or any(char in domain for char in ' /:?@'):
                raise ValueError(f'第 {line} 行的排名或域名不正确，请填写正整数排名和完整域名。')
            count += 1
            if count > MAX_MEMBERS:
                raise ValueError('单个数据集最多导入 100 万个域名。')
            batch.append((identity, rank, domain))
            if len(batch) == 5000:
                save_members(database, identity, batch, count)
                batch = []
        if batch:
            save_members(database, identity, batch, count)
    if not count:
        raise ValueError('CSV 文件中没有可导入的域名。')
    return count


def save_members(database, identity, batch, count):
    with connect(database) as connection:
        connection.executemany('INSERT INTO dataset_members(dataset_id,rank,domain) VALUES(?,?,?)', batch)
        connection.execute('UPDATE datasets SET member_count=?,imported_rows=? WHERE id=?', (count, count, identity))


def run_import(database, identity):
    dataset = get_dataset(database, identity)
    directory = cache_directory(database, identity)
    with connect(database) as connection:
        connection.execute('UPDATE datasets SET worker_pid=?,error=?,finished_at=NULL WHERE id=?', (os.getpid(), '', identity))
    try:
        source = download_file(database, dataset, directory) if dataset['source'] == 'tranco' else directory / 'upload.bin'
        source_csv = csv_file(source, directory)
        count = import_csv(database, identity, source_csv)
        with connect(database) as connection:
            connection.execute("UPDATE datasets SET status='completed',member_count=?,cache_path=?,finished_at=? WHERE id=?", (count, str(source_csv), utc_now(), identity))
    except Exception as exc:
        # 导入失败保留原文件与原因，重新导入时清除未完成的成员记录。
        with connect(database) as connection:
            connection.execute('DELETE FROM dataset_members WHERE dataset_id=?', (identity,))
            connection.execute('UPDATE datasets SET member_count=0 WHERE id=?', (identity,))
        mark_failed(database, identity, import_error(exc))


def select_targets(database, identity, top_n):
    dataset = get_dataset(database, identity)
    if not dataset or dataset['status'] != 'completed':
        raise ValueError('请选择已经导入完成的数据集。')
    if dataset['archived']:
        raise ValueError('这个数据集已归档，请先恢复后再创建实验。')
    members = rows(database, 'SELECT rank,domain FROM dataset_members WHERE dataset_id=? AND rank<=? ORDER BY rank', (identity, top_n))
    if not members:
        raise ValueError('所选排名范围没有域名，请调整前 N 名的范围。')
    source = {key: dataset[key] for key in ['id', 'name', 'source', 'list_id', 'list_date', 'source_url']}
    targets = [{'name': member['domain'], 'domain': member['domain'], 'url': f"https://{member['domain']}/", 'category': '',
                'dataset_id': identity, 'dataset_name': dataset['name'], 'source': dataset['source'],
                'list_id': dataset['list_id'], 'list_date': dataset['list_date'], 'source_url': dataset['source_url'], 'rank': member['rank']} for member in members]
    return targets, source


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', required=True)
    parser.add_argument('--dataset-id', required=True)
    arguments = parser.parse_args()
    run_import(arguments.database, arguments.dataset_id)
