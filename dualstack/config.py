"""测量目标和实验参数。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Target:
    domain: str
    category: str
    url: str


@dataclass(frozen=True)
class Settings:
    rounds: int = 3
    interval_seconds: float = 30
    dns_timeout_seconds: float = 3
    connect_timeout_seconds: float = 4
    request_timeout_seconds: float = 10
    network_label: str = "本机网络"

    def __post_init__(self):
        # 配置错误在开始实验前提示，避免收集无效数据。
        if self.rounds < 1 or self.interval_seconds < 0:
            raise ValueError("轮数必须大于零，轮间等待不能为负数")
        if not 0 < self.connect_timeout_seconds <= self.request_timeout_seconds:
            raise ValueError("连接超时必须大于零且不大于请求超时")
        if self.dns_timeout_seconds <= 0:
            raise ValueError("DNS 超时必须大于零")




