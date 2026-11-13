"""
vote.py — часть стороны резерва на шлюзе (класс — в `ops`): гостевой канал со
стороны шлюза — словарь `pairproto.GUEST_KINDS`: `hello{slot, caps}` в начале
сессии, `pong` на `ping`; входящие `state`, `ping` и слова кворума (`q*` —
quorum.py), подсказка адреса сервера AWG (`addr` — srvaddr.py). Взгляд шлюза на
сервер AWG — только зонд кворума (`qview` первым словом новой сессии, quorum.py);
событие о переезде (Т-РА3) — по своему взгляду зонда в момент открытия
пересылки, в очередь событий агента.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.gw._kit import log
from awgbot.agent.gw.reserve._ports import Action, Rec
from awgbot.common import srvaddr as srvaddr_rule
from awgbot.proto import events as ev
from awgbot.render import timeutil

if TYPE_CHECKING:
    from awgbot.agent.gw.reserve.ops import GwReserve


GW_CAPS: tuple[str, ...] = ("rsv1", "quo1", "rsvtg1", srvaddr_rule.CAP)
# quo1 — кворум: зонды, взгляды, точка ключа кворума; rsvtg1 — выход в Telegram через awgrsv при мёртвом
# аплинке; addr1 — знаю слово `addr`: адрес сервера AWG, с которого его видит резерв


def reserve_guest_hello_body(self: "GwReserve") -> Rec | None:
    """Тело hello гостевого канала; None — раздела резерва нет."""
    cur = self.reserve_section()
    if not cur:
        return None
    return {"slot": int(cur.get("slot") or 0), "caps": list(GW_CAPS)}

def reserve_guest_channel_key(self: "GwReserve") -> bytes:
    """Ключ подписи гостевого канала — из PSK линка к резерву."""
    import re
    from awgbot.agent.kernel import chankeys
    conf = str(self.reserve_section().get("conf") or "")
    m = re.search(r"(?m)^\s*PresharedKey\s*=\s*(\S+)", conf)
    return chankeys.guest_key(m.group(1)) if m else b""

def reserve_guest_target(self: "GwReserve") -> tuple[str, int]:
    """(адрес стороны зоны, порт гостевого канала)."""
    from awgbot.common import settings
    cur = self.reserve_section()
    port = int(cur.get("chan") or 0) or int(settings.get_int("app.gateway.guest_channel_port", 8787) or 8787)
    return str(cur.get("peer_addr") or ""), port

def reserve_guest_in(self: "GwReserve", kind: str, body: Rec) -> list[Action]:
    """Сообщение резерва по гостевому каналу → действия (как в watch)."""
    self.reserve_guest_word()
    if kind == "ping":
        return [("guest", "pong", {"n": str(body.get("n") or "")})]
    if kind == "pong":
        self.reserve_guest_pong_in(str(body.get("n") or ""))
        return []
    if kind == "state":
        actions = self.reserve_state_in(str(body.get("state") or ""), int(body.get("move") or 0),
                                        str(body.get("reason") or ""), e=int(body.get("e") or 0))
        return actions + [("push",)]                      # Т-РА3 выпускает само открытие (reserve_forward_decide)
    if kind == "addr":
        # адрес сервера AWG глазами резерва — подсказка: пробовать ли, решает правило (srvaddr)
        self.srvaddr.hint(body.get("ip"))
        return []
    if kind.startswith("q") and hasattr(self, "quorum_guest_in"):
        return self.quorum_guest_in(kind, body)           # кворум: qask, qtake, qrel, qneed, qpause, qstate
    return []

def reserve_guest_session_opened(self: "GwReserve") -> None:
    """Исполнитель гостевого канала открыл сессию с резервом. Номер сессии — такту голосующего:
    быстрый обрыв и подъём между тактами отметка «на связи» не покажет, а взгляд о сервере новой
    сессии сказать надо (у резерва он в памяти)."""
    self._quo_guest_session = int(self._quo_guest_session or 0) + 1

def reserve_guest_online(self: "GwReserve", online: bool) -> None:
    """Исполнитель гостевого канала: сессия с резервом сейчас открыта или нет — панели (Т-К17)
    и такту голосующего."""
    self._quo_reserve_online = bool(online)

def _moved_notice(self: "GwReserve") -> None:
    """Т-РА3: пересылка открылась — пользователи переехали. По своему взгляду зонда на
    сервер AWG: «не вижу» — громкое событие с письмом (`dead`); «вижу» — без звука (`seen`,
    Т-РА3б: так решило большинство). Зовёт его только открытие пересылки."""
    from awgbot.agent.gw.reserve.section import STORE_LOCK
    with STORE_LOCK:
        self._moved_notice_locked()

def _moved_notice_locked(self: "GwReserve") -> None:
    from awgbot.agent.gw.reserve.section import _moment
    cur = self.reserve_section()
    move = int(cur.get("reserve_move") or 0)
    if cur.get("moved_told") == move and move:
        return                                            # этот переезд уже объявлен
    cur["moved_told"] = move
    w, since = self.quorum_own_view() if hasattr(self, "quorum_own_view") else ("", "")
    sees = w in ("see", "held")
    cur["open_at"] = cur.get("open_at") or timeutil.now_iso()
    since = _moment(since)
    record, address = str(cur.get("record") or ""), str(cur.get("peer_host") or "")
    fields = {"move": move, "reserve": str(cur.get("name") or ""), **({"since": since} if since else {}),
              **({"record": record} if record else {}), **({"address": address} if address else {})}
    # в очередь — до записи раздела, в той же блокировке, что запись открытой пересылки: событие не
    # теряется, если запись сорвётся (повтор открытия выпустит его снова — нить переезда оставит одно);
    # доставку и повтор (бот агента ходит по аплинку, который сейчас может молчать) держит очередь,
    # нить переезда снимает закрытие пересылки
    if sees:
        self.events.emit(ev.evt_gateway_users_moved_to_reserve, "seen", fields)
    else:
        self.events.emit(ev.evt_gateway_users_moved_to_reserve, "dead", fields)
    self._rsv_moved_withdrawn = None                      # новая заметка — её нить снимет конец переезда
    self._write(cur, self._RSV_STORE)
    log.info("reserve: пользователи переехали на резерв (взгляд зонда: %s)", w or "нет")
