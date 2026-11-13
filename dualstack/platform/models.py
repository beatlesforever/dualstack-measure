"""页面输入模型；参数范围与界面一致。"""

from pydantic import BaseModel, Field, model_validator




class TaskSettings(BaseModel):
    rounds: int = Field(default=3, ge=1, le=100)
    interval_seconds: float = Field(default=30, ge=0, le=86400)
    dns_timeout_seconds: float = Field(default=3, gt=0, le=30)
    connect_timeout_seconds: float = Field(default=4, gt=0, le=60)
    request_timeout_seconds: float = Field(default=10, gt=0, le=120)
    concurrency: int = Field(default=3, ge=1, le=8)
    address_mode: str = Field(default="first", pattern="^(first|all)$")
    retries: int = Field(default=0, ge=0, le=3)
    network_label: str = Field(default="本机双栈网络", min_length=1)

    @model_validator(mode="after")
    def check_timeouts(self):
        if self.connect_timeout_seconds > self.request_timeout_seconds:
            raise ValueError("连接超时不能超过请求总超时")
        return self


class TaskInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    dataset_id: str
    top_n: int = Field(default=100, ge=1, le=10000)
    settings: TaskSettings = Field(default_factory=TaskSettings)




class TemplateInput(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    settings: TaskSettings




class DefaultsInput(BaseModel):
    measurement: TaskSettings
    slow_multiplier: float = Field(default=2, ge=1.5, le=10)
    slow_min_ms: float = Field(default=200, ge=0, le=10000)
    failure_streak: int = Field(default=3, ge=2, le=20)


class TrancoInput(BaseModel):
    name: str = Field(default="", max_length=100)
    selector: str = Field(default="latest", pattern="^(latest|date|id)$")
    value: str = ""

    @model_validator(mode="after")
    def selected_version(self):
        if self.selector != "latest" and not self.value.strip():
            raise ValueError("请填写榜单日期或列表 ID")
        return self


class DatasetUpdate(BaseModel):
    archived: bool
