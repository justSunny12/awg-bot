"""_drift.py — сверка выдаваемого слоту с установленным на шлюзе по снимку канала."""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.slots.chan._ports import Gw
from awgbot.common import gwlink

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan


def cut(v: str) -> str:
    return v if len(v) <= 160 else v[:157] + "…"


def drift_items(c: "Chan", gw: Gw, do_cut: bool = True) -> list[tuple[str, str, str, str]]:
    """Чем установленное на шлюзе расходится с тем, что сервер выдал: (ключ,
    человеческое имя, у сервера, на шлюзе) — тексты рисуют его по-своему (подсети в <code>, режим словами).
    До 64 значений с каждой стороны — значение обрезается, иначе экран с
    несколькими расхождениями перерос бы лимит сообщения. Снимка нет —
    расхождений не выдумываем: пустой список значит «сказать нечего»."""
    snap = c.p.hooks.snapshot(gw.id)
    got = snap.get("bundle") if isinstance(snap.get("bundle"), dict) else None
    if not got:
        return []
    want = issued_env(c, gw)
    items = []
    for k in gwlink.BUNDLE_KEYS:
        mine = want[k]
        theirs = " ".join(str(got.get(gwlink.snap_field(k), "")).split())
        if mine != theirs:
            # do_cut=False — экран «весь список» расхождения: значения целиком
            items.append((k, gwlink.KEY_HUMAN[k], cut(mine) if do_cut else mine, cut(theirs) if do_cut else theirs))
    return items


def issued_env(c: "Chan", gw: Gw) -> dict[str, str]:
    """Что сервер выдал бы слоту сейчас — по ключам юнита обвязки, нормализовано.
    Те самые значения, из которых собираются документ конфигурации и файл
    первого применения: второй схемы нет, и расходиться им не с чего."""
    env = dict(c.p.slots.lan_env(gw))
    env["ADMIN_IPS"] = " ".join(c.p.slots.ssh_allow())
    return {k: " ".join(str(env.get(k, "")).split()) for k in gwlink.BUNDLE_KEYS}
