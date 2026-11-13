"""
screen.py — часть пакета quorum (см. __init__): данные блока голосов карточки
«🛟 Резерв» (Т-К1…Т-К3, Т-К20) и экрана роли админа второго сервера (Т-К22)
— одним словарём, без расчётов в слое бота.
"""
from __future__ import annotations

from awgbot.common import probenet
from awgbot.common.quorum import members as qm
from typing import Any

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
ReserveQuorumScreenMixin: Any = None                # прежний класс-примесь: собирает прежний путь


def _quorum_node_name(self, node: str, line: str) -> str:
    """Имя узла в текстах: свой сервер, второй сервер, свой шлюз по имени, чужой
    шлюз — «шлюз N «Имя»» (имён второй стороне нет)."""
    from awgbot.common import config
    side = self.reserve_quorum_side()
    if node == side:
        return str(config.SERVER_NAME or "этот сервер")
    if node == probenet.other_side(side):
        return self.reserve_peer_name()
    try:
        s, slot = qm.parse_node(node)
    except ValueError:
        return node
    if s == side:
        for g in self.db.gateways():
            if int(g.id) == slot:
                return self._gw_name(g) if hasattr(self, "_gw_name") else f"Шлюз {slot}"
        return f"Шлюз {slot}"
    return f"шлюз {slot} «{self.reserve_peer_name()}»"

def reserve_quorum_card(self) -> dict:
    """Блок голосов карточки: {on, why, mine: {...}, peer: {...}}. Ничего не пишет: отметку «ключи
    подтверждены» ставит такт кворума."""
    from awgbot.agent.reserve.quorum.keys import CONFIRM_KEEP
    token = CONFIRM_KEEP.set(False)
    try:
        return self._quorum_card_build()
    finally:
        CONFIRM_KEEP.reset(token)

def _quorum_card_build(self) -> dict:
    side = self.reserve_quorum_side()
    if not side or not self.reserve_paired():
        return {}
    why = self.reserve_quorum_off_reasons()
    m = self.reserve_quorum_mine()
    out: dict = {"on": not why, "why": why, "side": side, "peer_name": self.reserve_peer_name(),
                 "pending": self.reserve_quorum_pending()}
    if m is not None:
        leader_host = self.reserve_quorum_leader_host()
        mine = {"g": int(m.g), "v": m.v(leader_host), "t": m.t(leader_host), "leader_here": leader_host == side,
                "voters": []}
        count = self.reserve_quorum_count() if leader_here(mine) else {}
        gw_views = self.reserve_quorum_gw_views(side)
        for node in m.voters(leader_host):
            seen = (count.get("voters") or {}).get(node) if count else None
            gv = gw_views.get(node) or {}
            w = (seen or {}).get("w") or gv.get("w") or ""
            age = int((seen or {}).get("age", -1)) if seen else -1
            if seen and age >= 0 and age > self.reserve_quorum_timing().yes_window_s:
                w = w or "silent"
            mine["voters"].append({"node": node, "name": self._quorum_node_name(node, side), "w": w,
                                   "since": str(gv.get("since") or ""), "age": age, "silent": bool(seen is None or age < 0 or
                                   age > self.reserve_quorum_timing().yes_window_s)})
        if count:
            # «видят N» — из тех же строк, что перечень под ним: одно чтение взглядов лидера. Счёт
            # правила лидера (`count["y"]`) берёт пробы вторым проходом и не засчитывает «вижу» под
            # обязательством, чужой эпохой или поколением, — перечень называет таких «видит», и
            # карточка говорила «видят 1 из 2» над двумя «видит». Решения лидера считают своё.
            mine.update(y=sum(1 for vt in mine["voters"] if _row_sees(vt)), role=str(count["role"]),
                        fenced_since=str(count.get("fenced_since") or ""))
            tie = self.reserve_quorum_tie_view() if hasattr(self, "reserve_quorum_tie_view") else {}
            if tie:
                mine["tie_since"] = str(tie.get("since") or "")
        else:
            guest = self.__dict__.get("_guest_qcount") or {}
            if guest:
                mine.update(y=int(guest.get("y") or 0), role=str(guest.get("r") or ""), from_guest=True)
        if hasattr(self, "reserve_quorum_correlation"):
            mine["correlation"] = self._quorum_correlation_cached()
        out["mine"] = mine
    if m is not None and self.reserve_out() == "away" and hasattr(self, "reserve_quorum_back_view"):
        back = self.reserve_quorum_back_view()
        if back.get("known"):
            out.setdefault("mine", {}).update(y=int(back["y"]), v=int(back["v"]), leader_here=False, back=True)
    peer = self.reserve_quorum_peer_line()
    if peer:
        other = probenet.other_side(side)
        view = self.reserve_quorum_other_view()
        try:
            pm = qm.Members.make(str(peer.get("l") or other), int(peer.get("g") or 1), peer.get("members") or [])
            v = pm.v(other)
        except ValueError:
            v = 0
        # слово шлюза второй линии — текущее, пока жив его гостевой канал (то же правило, что в счёте
        # кандидата); канал замолчал — взгляд неизвестен, последнее слово текущим не показывается
        gw_views = {n: (gv if self._quorum_gw_voice_current(n) else {**gv, "w": "silent"})
                    for n, gv in self.reserve_quorum_gw_views(other).items()}
        out["peer"] = {"active": bool(peer.get("active")), "why": list(peer.get("why") or []), "v": v,
                       "my_w": str(view.get("w") or ""), "my_since": str(view.get("since") or ""),
                       "y": int(view.get("y") or 0), "yv": int(view.get("v") or 0), "r": str(view.get("r") or ""),
                       "gw_views": [{"node": n, "name": self._quorum_node_name(n, other), "w": str(gv.get("w") or ""),
                                     "since": str(gv.get("since") or "")} for n, gv in sorted(gw_views.items())]}
        if hasattr(self, "reserve_quorum_own_blind_since") and peer.get("active"):
            out["peer"]["blind_since"] = self.reserve_quorum_own_blind_since()   # свой зонд слеп дольше предела
        if hasattr(self, "reserve_quorum_candidate_view"):
            out["peer"]["cand"] = self.reserve_quorum_candidate_view()
            out["peer"]["tie_since"] = str(self.reserve_quorum_tie_view("cand").get("since") or "")
    return out

def _quorum_gw_voice_current(self, node: str) -> bool:
    """Шлюз второй линии сейчас на гостевом канале: сессия открыта и живость не «недоступен».
    Узел не шлюз или счёта каналов нет — текущее (решать нечем)."""
    try:
        _s, slot = qm.parse_node(node)
    except ValueError:
        return True
    if not hasattr(self, "_quorum_gw_channel_alive"):
        return True
    return bool(self._quorum_gw_channel_alive(slot))

def _quorum_correlation_cached(self) -> list:
    """Т-К15 — не чаще раза в минуту: читает эндпоинты линков."""
    import time
    cache = self.__dict__.setdefault("_quo_corr", {})
    now = time.monotonic()
    if cache.get("at") and now - cache["at"] < 60:
        return list(cache.get("v") or [])
    try:
        v = [[list(names), net] for names, net in self.reserve_quorum_correlation()]
    except Exception:                                     # noqa: BLE001
        v = []
    cache.update(at=now, v=v)
    return v


def leader_here(mine: dict) -> bool:
    return bool(mine.get("leader_here"))


def _row_sees(vt: dict) -> bool:
    """Строка перечня голосующих скажет «видит»: взгляд «вижу» (и под обязательством) в
    пробе не старше окна «да». Молчащий — не «видит», каким бы ни было последнее слово."""
    return not vt.get("silent") and vt.get("w") in ("see", "held")
