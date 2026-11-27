"""Фикстуры обвязки службы хоста — для её собственных тестов."""
from tests5.kit.core.fixtures import (core_as, core_built, core_dispatcher, core_env, core_fast, core_faster,
                                      core_gateway, core_system, core_tick)

__all__ = ["core_system", "core_env", "core_gateway", "core_fast", "core_faster", "core_built", "core_tick",
           "core_dispatcher", "core_as"]
