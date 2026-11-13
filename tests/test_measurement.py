"""验证实际会影响结论的计时、失败分类、DNS 状态及采集流程。"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock

import dns.exception
import dns.resolver
import pytest

from dualstack.config import Settings, Target
from dualstack.dns_probe import query_dns
from dualstack.http_probe import build_command, find_curl, measure_http, parse_metrics


@pytest.fixture
def curl_result():
    return {"time_namelookup": .01, "time_connect": .03, "time_appconnect": .08,
            "time_pretransfer": .081, "time_starttransfer": .12, "time_total": .15,
            "http_code": 200, "remote_ip": "192.0.2.1", "http_version": "1.1",
            "size_download": 100, "num_redirects": 0, "url_effective": "https://example.com/"}


def test_stage_durations_are_differences(curl_result):
    metrics = parse_metrics(curl_result, 0, "")
    assert metrics["tcp_connect_ms"] == pytest.approx(20)
    assert metrics["tls_handshake_ms"] == pytest.approx(50)
    assert metrics["ttfb_ms"] == pytest.approx(120)
    assert metrics["request_total_ms"] == pytest.approx(150)
    assert metrics["access_success"] is True


@pytest.mark.parametrize("code,expected", [(200, True), (302, True), (403, False), (500, False)])
def test_http_response_and_access_success_are_different(curl_result, code, expected):
    curl_result["http_code"] = code
    metrics = parse_metrics(curl_result, 0, "")
    assert metrics["response_received"] is True
    assert metrics["access_success"] is expected


def test_failed_transfer_is_not_success(curl_result):
    metrics = parse_metrics(curl_result, 18, "partial response")
    assert metrics["outcome"] == "transfer_error"
    assert not metrics["access_success"]
    assert metrics["response_received"]


def test_failed_request_has_no_false_ttfb(curl_result):
    curl_result.update(time_connect=0, time_appconnect=0, http_code=0, time_starttransfer=.01)
    metrics = parse_metrics(curl_result, 28, "timeout")
    assert metrics["timed_out"] and metrics["outcome"] == "timeout"
    assert metrics["ttfb_ms"] is None
    assert metrics["tcp_connect_ms"] is None
    assert metrics["tls_handshake_ms"] is None


@pytest.mark.parametrize("exception,status", [(dns.resolver.NoAnswer(), "no_record"),
                                               (dns.resolver.NXDOMAIN(), "nxdomain"),
                                               (dns.exception.Timeout(), "timeout"),
                                               (dns.resolver.NoNameservers(), "resolver_error")])
def test_dns_failure_types(exception, status):
    resolver = Mock()
    resolver.resolve.side_effect = exception
    result = query_dns(resolver, "example.com", "AAAA", 1)
    assert result.status == status
    assert result.addresses == []
    assert result.elapsed_ms >= 0


def test_dns_retains_addresses():
    resolver = Mock()
    resolver.resolve.return_value = [SimpleNamespace(address="192.0.2.1"), SimpleNamespace(address="192.0.2.2")]
    assert query_dns(resolver, "example.com", "A", 1).addresses == ["192.0.2.1", "192.0.2.2"]


def test_ipv6_pinning_preserves_hostname():
    target = Target("example.com", "测试", "https://example.com/")
    command = build_command("curl", target, "IPv6", "2001:db8::1", Settings())
    assert "-6" in command
    assert command[command.index("--resolve") + 1] == "example.com:443:[2001:db8::1]"
    assert command[-1] == target.url
    assert "--location" not in command
    assert "--insecure" not in command


@pytest.fixture
def local_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/slow":
                time.sleep(.4)
                return
            code = 403 if self.path == "/forbidden" else 302 if self.path == "/redirect" else 200
            self.send_response(code)
            self.send_header("Content-Length", "0")
            if code == 302:
                self.send_header("Location", "/ok")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    yield server.server_port
    server.shutdown()
    server.server_close()
    worker.join()


@pytest.mark.parametrize("path,status,outcome", [("/ok", 200, "success"), ("/forbidden", 403, "http_error"),
                                                ("/redirect", 302, "success"), ("/slow", None, "timeout")])
def test_real_curl_against_local_server(local_server, path, status, outcome):
    # 本地 HTTP 服务控制响应，验证 curl 与解析器之间的真实接口；生产目标仍限定 HTTPS。
    target = Target("localhost", "测试", f"http://localhost:{local_server}{path}")
    result = measure_http(find_curl(), target, "IPv4", "127.0.0.1",
                          Settings(connect_timeout_seconds=.1, request_timeout_seconds=.2))
    assert result["http_status"] == status
    assert result["outcome"] == outcome
    assert result["tcp_connected"]
    assert result["tls_handshake_ms"] is None
    assert json.loads(result["curl_raw_json"])["num_redirects"] == 0


def test_real_curl_tls_failure(local_server):
    target = Target("localhost", "测试", f"https://localhost:{local_server}/")
    result = measure_http(find_curl(), target, "IPv4", "127.0.0.1", Settings())
    assert result["outcome"] == "tls_error"
    assert result["tcp_connected"] and not result["tls_connected"]
    assert result["ttfb_ms"] is None






