"""Стенд порций S6 (сопряжение шлюза) и S7 (смена ключей линка, бот шлюза) поверх общего стенда слотов.

Что из договора (`agent/slots/api.py`, `model/**`, `core/link/api.py`,
`wire/gwchan/{kinds,jointoken}.py`, `wire/sas.py`):
- команда подключения несёт токен `AWGJ1.…` (`jointoken.find`); в токене — слот, выпуск (`Releases.for_join`),
  номер заявки, срок, хост сервера, порты линка и канала, адрес шлюза в /30, открытый ключ сервера и закрытый ключ
  шлюзовой стороны; шлюзовую сторону линка (с закрытым ключом и обфускацией) слоты читают операцией службы хоста
  `link.slot_side` — её ответ на стенде даёт подставной шлюз заявки (`JoinGw.side_conf`);
- ключ канала сессии сопряжения — `envelope.channel_key` от закрытого ключа токена; первое слово шлюза —
  `hello{join, eph, host}`, сервера — `join_eph{server, line, eph, slot, until}`, отказ — `join_refused{why}` или
  `need_release{need, line}`; код подтверждения — `sas.code` над эфемерными ключами обеих сторон;
- I1 интерфейса сервера — `peers.params(iface).opts` (ключ `I1`); I1 линка — строка шлюзовой стороны
  (`link.slot_side`).

Догадки (одно место на стыке):
- `JOIN_TTL_S` — срок заявки час; `SESSIONS_MAX` — 10 сессий на заявку (прежний `MAX_SESSIONS`; договор
  предел не называет числом); срок смены ключей без решения — сутки (`REKEY_TTL_H`, «отказ на сутки»);
- сроки заявок и смены ключей ведёт такт `slots.terms`;
- для нового слота шлюзовую сторону заранее кладёт `prepare(n)` (служба хоста после `slot_join(stage)` отдала бы
  новые ключи; на стенде их «держит» подставной шлюз заявки), конфиг линка со штампом сопряжения
  (`Head.joining`) появляется у `peers.heads` после `stage`;
- транспорт канала (как слушатель `slots.channel` получает соединение) — `dial`: стенд S8 должен дать
  `Slots.channel_dial(local=…, peer=…)` → соединение с `send(line)`, `read() -> list[bytes]` (строки сервера,
  написанные после того, как слушатель обработал всё присланное) и `closed`; пока его нет, тесты сессий падают
  здесь, одной строкой;
- перезапуск агента — `restart()`: та же база, тот же хост (служба хоста, нижние, файл секретов), новая память
  процесса и новая сборка.

Сведено со сборкой (докстроки `slots/build.py`, `jobs.py`, `model`):
- профиль администратора команда требует (`users.admin()`): `issue()` заводит его операциями нижних;
- команда на свободный номер выдаётся, когда слушатель прежнего владельца номера снят (`Stand._settled`): шлюз
  стенда подключается сразу, а сверку слушателей задача канала ведёт в своём потоке;
- порт `Releases` называет репозиторий выпусков (`JoinRelease.repo`) — стенд ставит `JOIN_REPO`;
- переключение стороны сервера через `COMMIT_DELAY_S` после `link_go` — просьба планировщику (`Timer.after` такта
  `slots.rekey_commit`); исполняет её тест — `due()`: часы стенда — на срок просьбы вперёд, по настоящим ничего
  не ждёт;
- закрытая заявка возвращает линк точным шагом: новый первый слот — `link.slot_reset`, новый следующий —
  `link.slot_rollback`, замена — `link.slot_join(revert)` (как в 4.2.0).
"""
from __future__ import annotations

import base64
import contextlib
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterator, Protocol

import pytest

from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.peers.model import Opt, Params
from awgbot.agent.slots import model as m
from awgbot.agent.wire import envelope, sas
from awgbot.agent.wire.gwchan import jointoken, kinds
from awgbot.core.link.model import Conf, ConfLine
from awgbot.proto.release import VERSION
from awgbot.proto.types import IfName, Port
from tests5.kit.clock import T0

from .._gw import Gw, key, sides
from .._make import TOKEN, Late, Slots, link_of, moment

JOIN_TTL_S = 3600
SESSIONS_MAX = 10
REKEY_TTL_H = 24
JOIN_REPO = "example-org/awg-bot"                         # репозиторий выпусков, который называет порт `Releases`
SERVER_IFACE = "awg0"
I1_LINE = "<b 0xDUMMY>"                                   # строка I1 (заглушка)
OBF = (("Jc", "4"), ("Jmin", "40"), ("Jmax", "70"), ("S1", "15"), ("S2", "25"), ("S3", "35"), ("S4", "45"),
       ("H1", "100-200"), ("H2", "300-400"), ("H3", "500-600"), ("H4", "700-800"))
GW_ME = BotIdentity(id=1234567890, username="gw_one_bot", name="Gw one")   # бот токена `TOKEN`
GW_ME_2 = BotIdentity(id=1234567891, username="gw_two_bot", name="Gw two")
SERVER_BOT_TOKEN = "1111111111:DUMMYdummyDUMMYdummyDUMMYdummyDUM"           # бот сервера (`Lower.adapter.number`)
OTHER_BOT_TOKEN = "1234567892:DUMMYdummyDUMMYdummyDUMMYdummyDUM"
SAME_BOT_TOKEN = "1234567890:DUMMYotherSECRETotherSECRETotherD"           # тот же бот, что `TOKEN`, новый секрет


def three_slots() -> dict[str, object]:
    """Настройки на три слота (потолок, порты и подсети линков)."""
    return {"app.routing.gateways_max": 3, "app.routing.link_ports": [443, 8443, 9443],
            "app.routing.link_cidrs": ["10.99.99.0/30", "10.99.99.4/30", "10.99.99.8/30"]}


class JoinGw(Gw):
    """Шлюз заявки сопряжения: шлюзовая сторона линка — с обфускацией (её везёт токен) и, по слову теста, с I1."""

    def __init__(self, slot: int, clock: Any, *, priv: str | None = None, i1: str | None = None, **kw: Any) -> None:
        super().__init__(slot, clock, priv=priv, **kw)
        self.i1 = i1

    def side_conf(self, cidr: str, port: int) -> Conf:
        base = super().side_conf(cidr, port)
        # `Table` у вида `link` вне белого списка (`install/gw-wg-allow.list`): служба хоста такой строки не отдаст
        lines = tuple(x for x in base.lines if x.key != "Table")
        extra = [ConfLine(section="Interface", index=0, key=k, value=v) for k, v in OBF]
        if self.i1 is not None:
            extra.append(ConfLine(section="Interface", index=0, key="I1", value=self.i1))
        return Conf(kind=base.kind, lines=lines + tuple(extra), stamp=base.stamp)

    def priv_bytes(self) -> bytes:
        return base64.b64decode(self.priv)


# ── транспорт канала (догадка S8) ────────────────────────────────────────────

class Conn(Protocol):
    closed: bool

    def send(self, line: bytes) -> None: ...

    def read(self) -> list[bytes]: ...


def dial(w: Any, *, local: str, peer: str) -> Conn:
    """Соединение подставного шлюза со слушателем слотов на адресе `local` (догадка: место стенда S8)."""
    hook = getattr(w, "channel_dial", None)
    if hook is None:
        pytest.fail("транспорт канала слотов на стенде не подключён (место — `Slots.channel_dial`, стенд S8)")
    return hook(local=local, peer=peer)


class Session:
    """Сессия подставного шлюза со слушателем: что шлюз послал и что сервер ответил словами настоящего провода."""

    def __init__(self, w: Any, gw: Gw, n: int) -> None:
        _, _, cidr = link_of(n)
        srv, gw_addr = sides(cidr)
        self.gw = fresh(gw)
        self.conn = dial(w, local=srv, peer=gw_addr)

    def send(self, line: bytes) -> list[kinds.Message]:
        """Строку шлюза — слушателю; ответ — слова сервера, разобранные шлюзом (подпись, нонс, `seq`)."""
        self.conn.send(line)
        return [self.gw.take(x) for x in self.conn.read()]

    def read(self) -> list[kinds.Message]:
        """Что сервер написал после последнего чтения (ответ на действие администратора)."""
        return [self.gw.take(x) for x in self.conn.read()]

    def raw(self, line: bytes) -> list[bytes]:
        """То же без разбора: сколько байт сервер написал в сокет (чужая форма — ни одного)."""
        self.conn.send(line)
        return self.conn.read()


def fresh(gw: Gw) -> Gw:
    """Новая сессия того же шлюза: свой нонс (повтор прежнего сервер отсёк бы), `seq` с нуля, первое слово
    сервера ещё не пришло."""
    gw.sessions = getattr(gw, "sessions", 0) + 1                  # type: ignore[attr-defined]
    gw.nonce = bytes([gw.slot, gw.sessions % 256]) * (envelope.NONCE_BYTES // 2)   # type: ignore[attr-defined]
    gw.seq, gw.last_in, gw.first, gw.server_nonce = -1, None, None, b""
    return gw


def first_of(got: list[kinds.Message], kind: str) -> kinds.Message:
    found = [x for x in got if x.kind == kind]
    assert found, f"сервер не прислал {kind}; пришло: {[x.kind for x in got]}"
    return found[0]


# ── стенд ────────────────────────────────────────────────────────────────────

class Stand(Slots):
    """Общий стенд слотов + шлюзовая сторона новых линков, I1 сервера, токен команды, перезапуск агента."""

    def __init__(self, tmp_path: str | Path, *, server_i1: str | None = None, **kw: Any) -> None:
        self._tmp = Path(tmp_path)
        self.server_i1 = server_i1
        self.issued_n = 0
        super().__init__(tmp_path, **kw)
        # порт `Releases` называет и репозиторий выпусков (`JoinRelease.repo` — настройка модуля обновлений)
        self.up.set("releases.for_join", m.JoinRelease(version=VERSION, kit=False, repo=JOIN_REPO))

    def _build(self) -> None:
        self._program()                     # до шагов старта: они могут спросить I1 сервера
        super()._build()

    def _program(self) -> None:
        self.low.peers.answer_with("params", self._params)
        self.host_answer("link.slot_join", self._join_step)

    def _params(self, iface: str) -> Params:
        opts = tuple(Opt(key=k, value=v) for k, v in OBF)
        if self.server_i1 is not None:
            opts += (Opt(key="I1", value=self.server_i1),)
        return Params(iface=IfName(iface), pub=key(0x20), psk=key(0x21), port=Port(51820), opts=opts)

    def _join_step(self, **a: Any) -> Any:
        from awgbot.core.model import Ran
        link = a["link"]
        if a["step"] == "stage":
            self.low.head(str(link.iface), int(link.port), str(link.net), joining=True)
            return Ran(end="ok", how="staged")
        return Ran(end="ok", how={"revert": "reverted", "drop": "dropped"}[a["step"]])

    # ── шлюзовая сторона ─────────────────────────────────────────────────────
    def prepare(self, n: int, *, byte: int | None = None, i1: str | None = None, **kw: Any) -> JoinGw:
        """Шлюзовая сторона линка слота `n` (новые ключи заявки): её отдаст `link.slot_side`."""
        self._links[n] = link_of(n)
        gw = JoinGw(n, self.clock, priv=key(byte if byte is not None else 0x60 + n), i1=i1, **kw)
        self.gws[n] = gw
        return gw

    def slot(self, n: int, device: Any = None, *, i1: str | None = None, **kw: Any) -> JoinGw:
        """Пригодный слот (как его оставило сопряжение) со шлюзовой стороной `JoinGw`; `device` — устройство
        слота (по умолчанию — новое устройство администратора)."""
        self.usable_slot(n, device, **kw)
        gw = JoinGw(n, self.clock, priv=self.gws[n].priv, i1=i1)
        self.gws[n] = gw
        return gw

    # ── действия администратора ──────────────────────────────────────────────
    def issue(self, kind: str = "new", slot: int | None = None, device: Any = None, *,
              carry_keep: bool | None = True) -> m.Issued:
        """Команда подключения от администратора: шлюзовая сторона нужного номера готова заранее. Профиля
        администратора нет — стенд заводит его операциями нижних (`People.admin`): без него команда не выдаётся
        (`no_admin` — по `users.admin()`), а этот отказ проверяет свой тест мимо `issue`. `carry_keep` — выбор
        замены (у `new` и `same` не читается); по умолчанию — «перенести»."""
        if self.users.admin() is None:
            self.admin()
        n = slot if slot is not None else self.slots.join_peek().slot
        self._settled(n)
        self.issued_n += 1
        self.prepare(n, byte=0x60 + n + 0x10 * self.issued_n)      # у каждой команды — свои ключи токена
        sec = self.secrets()
        if not sec.get(m.BOT_TOKENS[n - 1].key) and not sec.get(m.JOIN_BOT_TOKENS[n - 1].key):
            self.bot_ready(n)                                       # шлюз без бота не подключается
        with self.admin_acts():
            return self.slots.join_issue(kind, slot, device, carry_keep)

    def bot_ready(self, n: int, token: str | None = None) -> None:
        """Токен бота шлюза к заявке номера `n` до команды (порядок 4.2.0: токен, команда, код); по умолчанию — свой
        бот у каждого номера (`auto_token`)."""
        with self.admin_acts():
            self.slots.join_bot_put(m.SlotId(n), token or auto_token(n))

    def _settled(self, n: int) -> None:
        """Номер `n` свободен (ни слота, ни заявки) — слушатель прежнего владельца номера уже снят.

        Состав слушателей задача канала сверяет у себя в потоке по слову после фиксации: проход, прочитавший
        состояние до новой заявки, снимает слушатель освободившегося номера и сессии через него — в том числе
        сессию новой заявки на том же адресе, если шлюз успел подключиться между чтением и снятием. Настоящий шлюз
        подключается, когда человек перенёс команду, — задача к этому времени давно сверилась; шлюз стенда
        подключается сразу после выдачи, поэтому стенд дожидается факта «прежний слушатель снят», а не сверки."""
        if not self._running():
            return
        with self.admin_acts():
            busy = {int(s.id) for s in self.slots.list()} | {int(j.slot) for j in self.slots.joins()}
        if n in busy:
            return
        assert self.pipe.wait_listening(self.srv_side(n), self.port, up=False), \
            f"слушатель освободившегося номера {n} не снят"

    def due(self) -> list[str]:
        """Планировщик исполнил отложенные просьбы модуля (`Timer.after`): их срок вышел — такты сейчас, по порядку
        просьб; ответ — какие такты исполнены. Часы стенда идут на самый долгий срок просьб (такт сверяет момент
        сам), по настоящим ничего не ждёт."""
        sched = self.sched("slots")
        names = list(sched.pending)
        self.clock.shift(seconds=max((sched.pending[n][0] for n in names), default=0))
        for name in names:
            sched.tick(name)
        return names

    @contextlib.contextmanager
    def acts(self) -> Iterator[None]:
        with self.admin_acts():
            yield

    # ── перезапуск ───────────────────────────────────────────────────────────
    def restart(self) -> "Stand":
        """Агент перезапущен: та же база, хост и секреты; память процесса и сборка — новые."""
        from tests5.people.devices._make import Window, Wires
        new = object.__new__(type(self))
        for name in ("_tmp", "server_i1", "issued_n", "names", "role", "clock", "kernel", "_settings", "trail", "up", "low", "gws",
                     "_links", "secrets_path", "core", "host", "extra_lifecycle"):
            setattr(new, name, getattr(self, name))
        new._actor = [None]
        new.layers = {}
        new.binds = {}
        new.wires, new.window, new.reserved = Wires(), Window(), Late()
        new.ports = {"wires": new.wires, "window": new.window, "reserved": new.reserved}
        new.extra_dependents = ()
        new._build()
        new.trail.clear()
        return new


# ── чтения теста ─────────────────────────────────────────────────────────────

def auto_token(n: int) -> str:
    """Токен бота шлюза номера `n`, который стенд ставит к заявке сам (боты разных номеров разные; не `TOKEN`)."""
    return f"{1234500000 + n}:DUMMYdummyDUMMYdummyDUMMYdummyDUM"


def token_of(issued: m.Issued) -> jointoken.JoinToken:
    """Токен из команды подключения (как его найдёт `awg-bot join`)."""
    text = jointoken.find(issued.command)
    assert text, "в команде подключения нет токена AWGJ1"
    return jointoken.decode(text)


def expires_unix() -> int:
    return int(T0.timestamp()) + JOIN_TTL_S


def expires_moment() -> str:
    return moment(T0 + timedelta(seconds=JOIN_TTL_S))


def fields(e: Any) -> dict[str, Any]:
    """Поля события, ссылка на слот (запись `{id, name}` вида `slot` каталога) — номером."""
    out = dict(e.fields)
    if isinstance(out.get("slot"), dict):
        out["slot"] = out["slot"]["id"]
    return out


def link_steps(w: Any, iface: str) -> list[tuple[str, str]]:
    """Шаги линка `iface` у службы хоста по порядку: (операция, шаг)."""
    out = []
    for who, name, a in w.trail.calls:
        if who == "core" and name.startswith("link.slot_") and name not in ("link.slot_side", "link.slot_ping") \
                and str(a["link"].iface) == iface:
            out.append((name, str(a.get("step", ""))))
    return out


UNDO = {("link.slot_join", "revert"), ("link.slot_reset", ""), ("link.slot_rollback", "")}
# чем закрытая заявка возвращает линк (`join/_close.py`, как в 4.2.0): новый первый слот — линк обвязки на новые
# случайные ключи, новый следующий — снят, замена — отложенные прежние ключи на место
UNDO_NEW_FIRST = ("link.slot_reset", "")
UNDO_NEW_NEXT = ("link.slot_rollback", "")
UNDO_REPLACE = ("link.slot_join", "revert")


def secrets_in(values: Any, *secrets: str) -> list[str]:
    """Какие из секретов встретились в тексте значений (поля событий, данные отказа)."""
    text = repr(values)
    return [s for s in secrets if s and s in text]


def join_hello_as(gw: Gw, join_id: str) -> bytes:
    return gw.join_hello(join_id)


def code_for(gw: Gw, eph: kinds.Message, join_id: str) -> str:
    """Код, который шлюз показал бы на экране, — в виде, как его вводит человек."""
    return sas.show(gw.sas_code(str(eph.body["eph"]), join_id, int(eph.body["slot"])))   # type: ignore[arg-type]


def wrong_code(right: str) -> str:
    return "000-000" if right.replace("-", "") != "000000" else "111-111"


def pair_key(gw: Gw, eph: kinds.Message, join_id: str) -> bytes:
    k = sas.shared(gw.eph_priv, envelope.unb64u(str(eph.body["eph"])))
    return sas.pair_key(join_id, k)


def accepted(w: Any, **kw: Any) -> Any:
    """Команда выдана, шлюз прислал приветствие, администратор ввёл верный код."""
    j = w.issue(**kw).join
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id))
    return j


def tx_open(w: Any) -> bool:
    """Транзакция потока открыта: `after_commit` вне транзакции исполняет сразу, внутри — откладывает до коммита."""
    ran: list[int] = []
    w.kernel.after_commit(lambda: ran.append(1))
    return not ran


__all__ = ["GW_ME", "GW_ME_2", "I1_LINE", "JOIN_REPO", "JOIN_TTL_S", "UNDO_NEW_FIRST", "UNDO_NEW_NEXT",
           "UNDO_REPLACE", "accepted", "fields", "JoinGw", "OBF", "OTHER_BOT_TOKEN", "REKEY_TTL_H", "SAME_BOT_TOKEN",
           "SERVER_BOT_TOKEN", "SERVER_IFACE", "SESSIONS_MAX", "Session", "Stand", "TOKEN", "UNDO", "code_for",
           "dial", "expires_moment", "expires_unix", "first_of", "fresh", "join_hello_as", "link_steps", "pair_key",
           "secrets_in", "three_slots", "token_of", "tx_open", "wrong_code"]
