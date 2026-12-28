"""配置加载模块。

支持从 ``config.yaml`` 或环境变量 ``LOCAL_DATASOURCE_CONFIG`` 读取配置；
若未提供配置文件，则使用默认配置。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class YahooConfig:
    """Yahoo/yfinance 相关配置。"""
    enabled: bool = True
    # 默认使用 akshare；yfinance 仅作为备选（当前网络下 Yahoo 容易限流）
    use_yfinance: bool = False


@dataclass
class ProvidersConfig:
    """所有 provider 的配置聚合。"""
    yahoo: YahooConfig = field(default_factory=YahooConfig)


@dataclass
class CacheConfig:
    """下载缓存配置。

    仅 ``download`` CLI(Task 10)使用;MCP 查询工具不读写缓存。
    """
    data_dir: str = "./datasource-cache"


@dataclass
class OutputConfig:
    """默认输出目录配置（当轻量工具未显式传入 file_path 时使用）。"""
    default_dir: str = "./output"


@dataclass
class RoutingConfig:
    """多源路由与熔断故障转移配置。"""
    disabled_sources: list[str] = field(default_factory=list)
    cooldown_steps: list[int] = field(default_factory=lambda: [180, 600, 1800])
    timeout_seconds: float = 15.0
    security_status_file: str | None = None
    allow_partial: bool = False


@dataclass
class Config:
    """全局配置对象。"""
    providers: ProvidersConfig = field(default_factory=ProvidersConfig)
    cache: CacheConfig = field(default_factory=CacheConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    routing: RoutingConfig = field(default_factory=RoutingConfig)


def _merge_defaults(data: dict[str, Any]) -> Config:
    """用用户配置覆盖默认值，返回完整的 Config 对象。"""
    yahoo = YahooConfig(**data.get("providers", {}).get("yahoo", {}))
    cache = CacheConfig(**(data.get("cache") or {}))
    output = OutputConfig(**(data.get("output") or {}))
    routing = RoutingConfig(**(data.get("routing") or {}))
    return Config(
        providers=ProvidersConfig(yahoo=yahoo),
        cache=cache,
        output=output,
        routing=routing,
    )


def load_config(path: str | None = None) -> Config:
    """加载配置文件。

    参数:
        path: 配置文件路径。为 None 时依次尝试 ``./config.yaml``、
              环境变量 ``LOCAL_DATASOURCE_CONFIG``、
              ``~/.config/local-datasource/config.yaml``；都找不到则返回默认配置。
    """
    if path is None:
        candidates = [
            Path("config.yaml"),
            Path(os.environ["LOCAL_DATASOURCE_CONFIG"]) if os.environ.get("LOCAL_DATASOURCE_CONFIG") else None,
            Path.home() / ".config" / "local-datasource" / "config.yaml",
        ]
        for candidate in candidates:
            if candidate is not None and candidate.exists():
                path = str(candidate)
                break

    if not path or not Path(path).exists():
        return _merge_defaults({})

    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    return _merge_defaults(raw)
