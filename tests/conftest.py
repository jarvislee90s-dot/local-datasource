"""全局测试夹具：每个用例执行前重置进程内 SourceRouter 冷却状态，避免跨用例污染。"""
import pytest

from local_datasource.providers.router import get_router


@pytest.fixture(autouse=True)
def _reset_source_router():
    get_router().reset()
    yield
    get_router().reset()
