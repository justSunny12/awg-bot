"""_snapshot.py — снимок состояния шлюза для канала."""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.gw.mon._ports import Rec
from awgbot.common import idwire

if TYPE_CHECKING:
    from awgbot.agent.gw.mon.ops import Mon


def gw_snapshot(m: "Mon") -> Rec:
    """Снимок состояния для канала.

    Берёт то, что тик уже снял: своего `nft` не зовёт, в сеть не ходит
    (инвариант снимка: без сети). Чтения сверх этого — конфиг линка и
    `install/awg.lock`, оба локальные и оба по несколько сотен байт, и пир линка
    в ядре у службы хоста (новая форма канала: поле `srv_ep`).
    """
    h, g = m.p.hooks, m.p.guard
    st = h.cached_status(24 * 3600)
    missing = h.peer_nets_missing(m.p.mem.attr("_guard_info"))
    kw: Rec = {"mark_status": h.gateway_mark_status(),
               "egress_ok": st.egress_ok if st is not None else None,
               "peer_nets": None if missing is None else (not missing, missing)}
    if _spoken(m):
        # новая форма канала: вместо имени одного бота — перечень адаптеров
        # (бота нет — пустой), в отпечатках — разделы бота и администратора
        snap = m.p.snap.collect(**kw, adapters=_adapters(m), cfg=h.cfg_fingerprints())
        # сколько событий ждёт человека, которому шлюзу некуда написать, — только без своего канала
        # и только в новой форме: прежний сервер такого поля не знает
        n = _attn(m)
        if n is not None:
            snap["attn"] = n
        # где шлюз достучался до своего сервера — только при свежем рукопожатии линка: по этому факту
        # сервер пишет адрес в документ слота (сам он своего нового адреса не знает). Только в
        # новой форме; линк не свежий — поля нет, а не пустое значение
        try:
            ep = m.p.reserve.srv_ep()
        except Exception:                                 # noqa: BLE001 — не узнать: поля нет, сервер ничего не решает
            ep = ""
        if ep:
            snap["srv_ep"] = ep
    else:
        snap = m.p.snap.collect(**kw, agent_bot={"username": m.p.adapter.bot_username(),
                                                 "name": m.p.adapter.bot_name()},
                                cfg=h.cfg_fingerprints())
    # адрес шлюза в локальной сети — его знает только агент (LAN_ADDR из
    # статуса обвязки): сервер подставляет его в настройку роутера; транзит
    # выключен — пусто. Ключ верхнего уровня снимка, сервер разбирает его сам.
    snap["lan_addr"] = (g.script_status().get("LAN_ADDR", "") or "") if g.lan_mode() else ""
    # резерв глазами шлюза: связь по awgrsv, доля, пересылка — только из локального
    try:
        snap["rsv"] = m.p.reserve.snapshot()
    except Exception:                                     # noqa: BLE001
        snap["rsv"] = None
    try:
        snap["quo"] = m.p.reserve.quorum_snapshot()
    except Exception:                                     # noqa: BLE001
        snap["quo"] = None
    return snap


def _spoken(m: "Mon") -> bool:
    """Говорит ли шлюз с сервером новой формой. Сборка, у которой документа нет
    (подставной объект без части документа), — прежней."""
    spoken = getattr(m.p.hooks, "cfg_spoken", None)
    return bool(callable(spoken) and spoken())


def _adapters(m: "Mon") -> list[Rec]:
    """Адаптеры шлюза для снимка: бот Telegram — пока его токен в настройках
    процесса; имя — то, что сказал Telegram на старте (не узнали — пусто, а не
    выдуманное)."""
    on = getattr(m.p.adapter, "bot_on", None)
    if not (callable(on) and on()):
        return []
    return [{"p": idwire.PROVIDER, "handle": str(m.p.adapter.bot_username() or "")[:32],
             "name": str(m.p.adapter.bot_name() or "")[:64]}]


def _attn(m: "Mon") -> int | None:
    """Число ждущих событий для снимка; канал свой или счётчика у сборки нет — поля нет. Отказ
    чтения не глотается: снимок без поля сервер прочёл бы как «свой канал есть» и снял бы своё
    «непрочитанное» — пусть лучше снимок не соберётся (клиент канала отправит его следующим тактом)."""
    return None if m.attn is None else m.attn()
