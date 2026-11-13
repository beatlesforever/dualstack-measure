"""统一记录测量、任务和导入操作的 UTC 时间。"""

from datetime import datetime, timezone


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")
