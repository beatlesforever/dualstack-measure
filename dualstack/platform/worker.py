"""独立后台进程；按网站并发，网站内部依次完成双栈观测。"""

import argparse
import ipaddress
import json
import os
import platform
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import dns.resolver
import psutil

from dualstack.timeutils import utc_now
from dualstack.config import Settings, Target
from dualstack.dns_probe import query_dns
from dualstack.http_probe import find_curl, measure_http
from dualstack.platform.store import connect, encode, event, rows


def network_check():
    """检测两个参考端点；失败只表示参考请求未成功，不替目标网站下结论。"""
    executable = find_curl()
    resolver = dns.resolver.Resolver()
    addresses = []
    for interface, entries in psutil.net_if_addrs().items():
        for entry in entries:
            if entry.family in (socket.AF_INET, socket.AF_INET6):
                address = entry.address.split("%")[0]
                if not ipaddress.ip_address(address).is_loopback:
                    addresses.append({"interface": interface, "address": address,
                                      "version": ipaddress.ip_address(address).version,
                                      "global": ipaddress.ip_address(address).is_global})
    def probe(item):
        domain, protocol = item
        result = query_dns(dns.resolver.Resolver(), domain, "A" if protocol == "IPv4" else "AAAA", 3)
        record = {"domain": domain, "protocol": protocol, "dns_status": result.status,
                  "addresses": result.addresses, "response_received": False, "error": result.error}
        if result.addresses:
            record.update(measure_http(executable, Target(domain, "环境检查", f"https://{domain}/"), protocol,
                                       result.addresses[0], Settings(connect_timeout_seconds=3, request_timeout_seconds=5)))
            record.pop("curl_raw_json")
        return record
    with ThreadPoolExecutor(max_workers=4) as pool:
        probes = list(pool.map(probe, [(domain, protocol) for domain in ["www.tsinghua.edu.cn", "www.cloudflare.com"] for protocol in ["IPv4", "IPv6"]]))
    return {"checked_at": utc_now(), "platform": platform.platform(), "python": platform.python_version(),
            "curl": subprocess.check_output([executable, "--version"], text=True).splitlines()[0],
            "dns_nameservers": [str(value) for value in resolver.nameservers], "local_addresses": addresses,
            "probes": probes, "ipv4_observed": any(p["response_received"] for p in probes if p["protocol"] == "IPv4"),
            "ipv6_observed": any(p["response_received"] for p in probes if p["protocol"] == "IPv6")}


def stopped(database, task_id):
    return rows(database, "SELECT stop_requested FROM tasks WHERE id=?", (task_id,))[0]["stop_requested"] == 1


def save_observation(database, task_id, site, round_number, protocol, address_index, attempt, payload):
    payload = {**{key: site[key] for key in ('dataset_id', 'dataset_name', 'source', 'source_url', 'list_id', 'list_date', 'rank') if key in site}, **payload}
    with connect(database) as connection:
        connection.execute("INSERT INTO observations(task_id,site_id,round_number,domain,name,category,protocol,address_index,attempt_number,measured_at,outcome,access_success,payload_json,dataset_id,rank) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (task_id, site.get("id"), round_number, site["domain"], site["name"], site.get("category", ""), protocol,
                            address_index, attempt, payload["measured_at"], payload["outcome"], payload.get("access_success"), encode(payload), site.get("dataset_id"), site.get("rank")))


def measure_site(database, task_id, site, site_index, round_number, parameters):
    executable = find_curl()
    resolver = dns.resolver.Resolver()
    settings = Settings(**{key: parameters[key] for key in Settings.__dataclass_fields__})
    target = Target(site["domain"], site.get("category", ""), site["url"])
    protocols = ["IPv4", "IPv6"] if (round_number + site_index) % 2 else ["IPv6", "IPv4"]
    for protocol in protocols:
        if stopped(database, task_id):
            return
        started = utc_now()
        dns_result = query_dns(resolver, site["domain"], "A" if protocol == "IPv4" else "AAAA", settings.dns_timeout_seconds)
        base = {"url": site["url"], "measured_at": started, "dns_status": dns_result.status,
                "dns_elapsed_ms": dns_result.elapsed_ms, "dns_addresses_json": encode(dns_result.addresses),
                "attempted": False, "outcome": "dns_" + dns_result.status, "error": dns_result.error}
        if not dns_result.addresses:
            save_observation(database, task_id, site, round_number, protocol, 0, 1, {**base, "finished_at": utc_now()})
        selected = dns_result.addresses[:1] if parameters["address_mode"] == "first" else dns_result.addresses
        for address_index, address in enumerate(selected):
            for attempt in range(1, parameters["retries"] + 2):
                if stopped(database, task_id):
                    return
                payload = {**base, "selected_ip": address, "http_started_at": utc_now()}
                payload.update(measure_http(executable, target, protocol, address, settings))
                payload["finished_at"] = utc_now()
                save_observation(database, task_id, site, round_number, protocol, address_index, attempt, payload)
                if payload["access_success"]:
                    break
        # 进度单位是一个网站的一种协议；所有地址与重试都完成后才计数。
        with connect(database) as connection:
            connection.execute("UPDATE tasks SET completed_units=completed_units+1 WHERE id=?", (task_id,))


def run_task(database, task_id):
    task = rows(database, "SELECT * FROM tasks WHERE id=?", (task_id,))[0]
    parameters, sites = json.loads(task["settings_json"]), json.loads(task["targets_json"])
    status, error = "failed", ""
    try:
        event(database, task_id, "正在检查本机网络，并向参考网站发送请求。")
        environment = network_check()
        with connect(database) as connection:
            connection.execute("UPDATE tasks SET environment_json=?,worker_pid=? WHERE id=?", (encode(environment), os.getpid(), task_id))
        event(database, task_id, f"网络检查已完成。IPv4 {'已收到' if environment['ipv4_observed'] else '未收到'}参考网站的响应，IPv6 {'已收到' if environment['ipv6_observed'] else '未收到'}参考网站的响应。")
        with ThreadPoolExecutor(max_workers=parameters["concurrency"]) as pool:
            for round_number in range(1, parameters["rounds"] + 1):
                if stopped(database, task_id):
                    break
                with connect(database) as connection:
                    connection.execute("UPDATE tasks SET current_round=? WHERE id=?", (round_number, task_id))
                event(database, task_id, f"正在进行第 {round_number} 轮测量，本次实验共 {parameters['rounds']} 轮。")
                futures = [pool.submit(measure_site, database, task_id, site, index, round_number, parameters)
                           for index, site in enumerate(sites)]
                for future in as_completed(futures):
                    future.result()
                event(database, task_id, f"第 {round_number} 轮测量已结束。")
                if round_number < parameters["rounds"]:
                    deadline = time.monotonic() + parameters["interval_seconds"]
                    while time.monotonic() < deadline and not stopped(database, task_id):
                        time.sleep(min(.5, max(0, deadline - time.monotonic())))
        status = "stopped" if stopped(database, task_id) else "completed"
    except Exception as exc:
        # 后台任务的异常在任务详情中呈现，既不吞掉错误，也不伪造网站测量结果。
        error = f"{type(exc).__name__}: {exc}"
        event(database, task_id, error, "error")
        raise
    finally:
        with connect(database) as connection:
            connection.execute("UPDATE tasks SET status=?,finished_at=?,error=? WHERE id=?", (status, utc_now(), error, task_id))
        event(database, task_id, "实验已完成。" if status == "completed" else "实验已停止，已完成的测量记录仍可查看。" if status == "stopped" else "实验执行失败，请查看上方错误信息。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--task-id", required=True)
    args = parser.parse_args()
    run_task(args.database, args.task_id)
