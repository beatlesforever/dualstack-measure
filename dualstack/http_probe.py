"""使用 curl 测量指定地址的一次 HTTPS 请求。"""

import json
import os
import shutil
import subprocess
from urllib.parse import urlsplit

from dualstack.config import Settings, Target


def find_curl() -> str:
    # Windows 显式使用可执行文件，避免 PowerShell 的同名命令别名。
    executable = shutil.which("curl.exe" if os.name == "nt" else "curl")
    if executable is None:
        raise FileNotFoundError("未找到 curl，请安装 curl 并加入 PATH")
    return executable


def build_command(executable: str, target: Target, protocol: str,
                  selected_ip: str, settings: Settings) -> list[str]:
    port = urlsplit(target.url).port or 443
    address = f"[{selected_ip}]" if protocol == "IPv6" else selected_ip
    return [
        executable, "--disable", "-4" if protocol == "IPv4" else "-6",
        "--noproxy", "*", "--http1.1", "--silent", "--show-error",
        "--connect-timeout", str(settings.connect_timeout_seconds),
        "--max-time", str(settings.request_timeout_seconds),
        "--resolve", f"{target.domain}:{port}:{address}",
        "--user-agent", "DualStackCourse/1.0", "--output", os.devnull,
        "--write-out", "%{json}", target.url,
    ]


def parse_metrics(raw: dict, exit_code: int, error: str) -> dict:
    """累计时间差分为阶段时间；未完成的阶段用空值表示。"""
    tcp_connected = raw["time_connect"] > 0
    tls_connected = raw["time_appconnect"] > 0
    http_status = int(raw["http_code"])
    response_received = http_status > 0
    transfer_completed = exit_code == 0
    access_success = transfer_completed and 200 <= http_status < 400

    # HTTP 状态和传输状态是两条独立证据：403 也说明收到了 HTTP 响应。
    if access_success:
        outcome = "success"
    elif exit_code == 28:
        outcome = "timeout"
    elif response_received and not transfer_completed:
        outcome = "transfer_error"
    elif response_received:
        outcome = "http_error"
    elif not tcp_connected:
        outcome = "tcp_error"
    elif not tls_connected:
        outcome = "tls_error"
    else:
        outcome = "http_error"

    # 只保存研究所需的 curl 字段，不保存证书正文等无关输出。
    raw_fields = ["time_namelookup", "time_connect", "time_appconnect", "time_pretransfer",
                  "time_starttransfer", "time_total", "http_code", "remote_ip",
                  "http_version", "size_download", "num_redirects", "url_effective"]
    return {
        "attempted": True,
        "remote_ip": raw["remote_ip"],
        "http_status": http_status or None,
        "http_version": raw["http_version"],
        "curl_exit_code": exit_code,
        "tcp_connected": tcp_connected,
        "tls_connected": tls_connected,
        "response_received": response_received,
        "transfer_completed": transfer_completed,
        "access_success": access_success,
        "timed_out": exit_code == 28,
        "tcp_connect_ms": (raw["time_connect"] - raw["time_namelookup"]) * 1000 if tcp_connected else None,
        "tls_handshake_ms": (raw["time_appconnect"] - raw["time_connect"]) * 1000 if tls_connected else None,
        # 某些失败请求也会产生非零 starttransfer，必须以收到响应为前提。
        "ttfb_ms": raw["time_starttransfer"] * 1000 if response_received else None,
        "request_total_ms": raw["time_total"] * 1000,
        "download_bytes": int(raw["size_download"]),
        "outcome": outcome,
        "error": error.strip(),
        "curl_raw_json": json.dumps({key: raw[key] for key in raw_fields}, ensure_ascii=False),
    }


def measure_http(executable: str, target: Target, protocol: str,
                 selected_ip: str, settings: Settings) -> dict:
    result = subprocess.run(build_command(executable, target, protocol, selected_ip, settings),
                            capture_output=True)
    # curl 的 JSON 使用 UTF-8；Windows Schannel 的本地化错误使用系统 ANSI 编码。
    raw = json.loads(result.stdout.decode("utf-8", errors="replace"))
    error = result.stderr.decode("mbcs" if os.name == "nt" else "utf-8", errors="replace")
    return parse_metrics(raw, result.returncode, error)

