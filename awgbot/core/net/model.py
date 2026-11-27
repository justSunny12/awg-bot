"""model.py — типы договора модуля net."""
from __future__ import annotations

from typing import Literal

# Назначение сокета — закрытый перечень: пространство, вид сокета и что из адреса, порта и
# интерфейса вызывающий называет сам, задаёт назначение, а не вызывающий.
#   uplink_dns     UDP в пространстве хоста, привязан к интерфейсу AWG аплинка шлюза; без адреса
Purpose = Literal["uplink_dns"]

__all__ = ["Purpose"]
