"""wire.py — слова переходного пути: семейство `u42` формы 5.x и единственное слово прежней формы канала.

**Семейство `u42`** (строка словаря `wire/gwchan/kinds.py`: вид, сторона, потолок тела `forms.U42_MAX`; формы
тел — здесь). Возит канал слота как любое слово семейства: на сервере — `slots.Rider` семейства `u42`
(`serves.Rider`), на шлюзе — `gw.channel.Part` семейства `u42` (`serves.Part`). Поля приветствия у пакета нет:
шлюз 5.0.0 со снимком шлёт `u42_state` первым своим словом из `Part.opened` (после `role` сервера своей линии).

| слово | кто → кому | поля | когда |
|---|---|---|---|
| `u42_state` | шлюз → сервер | `run` (8 hex или пусто — обновлён вне хода), `state` (`STATES`), `until?` (срок аренды), `why?` (`GwBackWhy` при `returning`; `SnapPart` при `bad`) | первым словом сессии, если у шлюза есть журнал (`journal.GW`); при смене состояния посреди сессии; ответом на `u42_check` |
| `u42_wait` | сервер → шлюз | `run`, `until` | ответом на `u42_state{waiting}` участника хода; затем раз в `WAIT_EVERY_S` ± 40 % |
| `u42_ok` | сервер → шлюз | `run`, `keep_until?` (нет — снимок стереть сейчас) | ответом на `u42_state{waiting}` в confirming, вне хода и в одиночном обновлении |
| `u42_check` | сервер → шлюз | `run` | фаза checking |
| `u42_back` | сервер → шлюз | `run` | фаза returning |

Разбор строгий, по форме ниже: лишнее поле, поле не по форме, `state` вне перечня — `WireError` (слово
отброшено строкой журнала раз на вид за сессию, сессия цела); тело длиннее `forms.U42_MAX` отбросил канал.
Сервер отвечает на каждое `u42_state{waiting}` ровно одним словом (`u42_wait`, `u42_ok`, `u42_check` или
`u42_back`): поэтому шлюз, не услышавший за `SELF_CONFIRM_S` ни одного `u42_*` при живой сессии формы 5.x,
вправе заключить «у сервера пакета нет» и подтвердить себя сам.

**Прежняя форма** (только `ForeignSession` на сервере и проба на шлюзе; словаря 5.x не касается). Конверт `GL1`
и ключ канала у линий одни (`wire/envelope.py`, `wire/keys.py`). Тела — форма выпуска 4.2.0:
- приветствие шлюза 4.2.x: `proto`, `agent`, `nonce`,
  `lists_hash`, `svc_hash`, `own_hash`, `caps`, при сопряжении `join`/`eph`/`host`, копия настроек `keep_*`;
- `upd` сервера: `id`, `target`, `digest`, `why`, `hold`,
  `tries`; шлюз 4.2.0 берёт `id` по `[0-9a-f]{8}`, `target` по `v?X.Y.Z[.P]`;
- `upd_ack` шлюза: `id`, `state`, `step`, `version`, `error`;
- `role` сервера 4.2.0: `active`, `standby`, `name`,
  `lan_virtual`?, `caps`, `server`, `bot`; поля `line` нет (по нему и только по нему его отличают от `role` 5.x).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal, Mapping

from awgbot.agent.slots.model import Version
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.types import Moment
from awgbot.upgrade42.model import CmdId, GwBackWhy, RunId, SnapPart, Tag

# ── семейство u42 ────────────────────────────────────────────────────────────
# waiting — ждёт подтверждения (аренда до `until`); confirmed — подтверждён; ready — снимок цел (ответ на
# u42_check); bad — снимок испорчен (`why` — часть); returning — уходит на 4.2.x (`why` — почему); none — снимка нет
State = Literal["waiting", "confirmed", "ready", "bad", "returning", "none"]
STATES: Final[tuple[State, ...]] = ("waiting", "confirmed", "ready", "bad", "returning", "none")


class WireError(ValueError):
    """Слово не по форме: `kind` — вид, `field` — первое негодное поле."""

    def __init__(self, kind: str, field: str) -> None:
        super().__init__(f"{kind}.{field}")
        self.kind = kind
        self.field = field


@dataclass(frozen=True)
class U42State:
    run: RunId | None
    state: State
    until: Moment | None = None
    why: GwBackWhy | SnapPart | None = None


@dataclass(frozen=True)
class U42Wait:
    run: RunId
    until: Moment


@dataclass(frozen=True)
class U42Ok:
    run: RunId | None                 # `None` — шлюз обновлён вне хода (его `run` пуст)
    keep_until: Moment | None


@dataclass(frozen=True)
class U42Check:
    run: RunId | None


@dataclass(frozen=True)
class U42Back:
    run: RunId | None


Word = U42State | U42Wait | U42Ok | U42Check | U42Back


def build(word: Word) -> tuple[str, dict[str, Json]]:
    """Вид и тело к отправке (`slots.say` / `gw.channel.send`). Пустое необязательное поле не кладётся; `run`
    `None` — поле пустой строкой."""
    ...


def parse(kind: str, body: Mapping[str, Json]) -> Word:
    """Тело принятого слова семейства (после разбора каналом: `t`, `seq`, `ts` сняты) — в слово. Строго:
    `WireError`."""
    ...


# ── прежняя форма: сервер 5.0.0 ↔ шлюз 4.2.x ────────────────────────────────
WHY_FLEET: Final = "fleet"            # поле `why` команды: слова панели шлюза 4.2.0 — как у шага хода
HOLD: Final = False                   # удержание набора 4.2.0 не берётся: возврат — по снимку данных
TRIES: Final = 0

AckState = Literal["accepted", "done", "refused", "failed", "rolled_back", "reverted", "revert_failed"]


@dataclass(frozen=True)
class Hello42:
    """Что пакет берёт из приветствия прежней формы: выпуск агента шлюза (`agent`), есть ли `upd1` в `caps`,
    проба ли это второй половины 5.0.0 (поле `u42 = "probe"`; шлюз 4.2.0 такого поля не шлёт, сервер 4.2.0 его
    пропускает). Подпись и нонс проверили слоты."""
    agent: Version | None
    upd1: bool
    probe: bool


@dataclass(frozen=True)
class Ack42:
    """`upd_ack` шлюза 4.2.x: `error` — строка как есть (≤ 300, переводит `reasons.member_why`)."""
    id: CmdId
    state: AckState
    step: Tag
    version: Version
    error: str


def hello42(body: Mapping[str, Json]) -> Hello42:
    """Разбор приветствия прежней формы. `agent` не по форме `X.Y.Z[.P]` — `None`; прочее не проверяется
    (поля, которые пакет не читает, не нужны). Не словарь — `WireError("hello", "*")`."""
    ...


def upd42(cmd: CmdId, target: Tag, digest: str) -> dict[str, Json]:
    """Тело `upd` прежней формы: `{id, target, digest, why: "fleet", hold: false, tries: 0}`. `digest` —
    `sha256:<hex>` архива выпуска сервера (`updates.installed().digest`) либо пусто (шлюз 4.2.0 тогда сверку
    digest пропускает, `domain/gateway/upd.py:164-166`)."""
    ...


def ack42(body: Mapping[str, Json]) -> Ack42 | None:
    """`upd_ack` прежней формы; `None` — слово другого вида (снимок, службы, списки, копия настроек, `installed`
    — пакет их читает и пропускает) или `upd_ack` не по форме (`id` не 8 hex, `state` вне `AckState`)."""
    ...


def role42(body: Mapping[str, Json]) -> Version | None:
    """Шлюз 5.0.0: первое подписанное слово сервера чужой формы — `role` сервера 4.2.x? Ответ — выпуск сервера
    из поля `server`, если: `t == "role"`, поля `line` нет, `caps` — список, `server` по форме `X.Y.Z[.P]` и его
    X.Y — `4.2`. Иначе `None` (чужая форма, но не 4.2.x — самовозврата нет)."""
    ...


def probe_hello(agent42: Version, nonce_b64: str) -> dict[str, Json]:
    """Приветствие пробы G2 (вторая половина 5.0.0 на шлюзе, служба 4.2.0 остановлена): тело прежней формы,
    как у шлюза 4.2.0 вне сопряжения, без копии настроек и без `upd1` в `caps` (сервер 4.2.0 не пошлёт команд), и
    поле `u42: "probe"`. Сервер 4.2.0 отвечает `role` (слово 4.2.x — G2 отказывает `server42`); сервер 5.x
    закрывает соединение молча — приветствие чужой формы (с пакетом и без); пакет на сервере пробу участником не
    считает (`Hello42.probe`)."""
    ...


__all__ = ["Ack42", "AckState", "HOLD", "Hello42", "STATES", "State", "TRIES", "U42Back", "U42Check", "U42Ok",
           "U42State", "U42Wait", "WHY_FLEET", "WireError", "Word", "ack42", "build", "hello42", "parse",
           "probe_hello", "role42", "upd42"]
