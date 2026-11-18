"""Тесты службы хоста (`awgbot/core/**`) — фикстуры обвязки `tests5/kit/core` (README там же)."""
from tests5.kit.core.fixtures import (core_as, core_built, core_dispatcher, core_env, core_fast, core_faster,
                                      core_gateway, core_guest, core_system, core_tick, core_zone)

__all__ = ["core_system", "core_env", "core_gateway", "core_fast", "core_faster", "core_built", "core_tick",
           "core_dispatcher", "core_as", "core_zone", "core_guest"]
