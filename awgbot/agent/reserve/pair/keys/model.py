"""model.py — типы ключей пары (`pair/keys`): поколения ключа переезда `M` и ключа пакета `K`, аварийный код,
доли ключа кворума, отметка «ключ мог стать известен второй стороне», объекты вызова действий автоматов и тело их
исхода.

`M` — 16 случайных байт поколения; ключ конвертов — растяжка `BLAKE2b(M)` до 32 байт. `K` — ключ пакета и записей
журнала, меняется после каждого возврата. Точек самого `M` нет: он лежит в двух ящиках — ящике кода (`cbox`:
прямая `Mc`, второй сервер x = `RESERVE_X`, аварийный код x = `CODE_X`) и ящике кворума (`qbox`: многочлен `Mq`
порога t, второй сервер x = 1, шлюзы — x = слот + 1). Арифметика точек — `common/shamir.py`.

Секретов в этих типах нет, кроме полей с пометой `Hidden` (точки, ящики, код): ни в события, ни в отказы, ни в
журнал они не идут. Поколения и отпечатки — открыты.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Hidden, Max, Min, Moment

Gen = Annotated[int, Min(0)]                             # поколение `M` или `K`; 0 — ключей нет (пары нет)
MPrint = Annotated[str, Max(16)]                         # отпечаток `M` (SHA-256, 8 байт hex) — открыт
HexSecret = Annotated[str, Max(256), Hidden()]           # точка, ящик — hex, секрет
CodeText = Annotated[str, Max(64), Hidden()]             # аварийный код, как его показывают (7 групп по 4 знака)

M_LEN: Final = 16
K_LEN: Final = 32
MF_LEN: Final = 8                                        # байт отпечатка `M`
RESERVE_X: Final = 1                                     # точка второго сервера — на обеих прямых и многочлене
CODE_X: Final = 255                                      # точка аварийного кода на прямой `Mc`
GATEWAY_X0: Final = 1                                    # точка шлюза — слот + 1 (слот 1 → x = 2, … слот 58 → 59)

# чем вторая сторона могла узнать мой текущий `M` без моего `K`: share — точки ключа кворума были у неё; code —
# подошёл аварийный код (и при сорванном открытии после сборки ключа)
ExposedBy = Literal["share", "code"]
# почему новое поколение: pairing — сопряжение (первое); renewed — «🔄 Сменить код»; gateway_removed,
# gateway_replaced — держатель точки снят или заменён; foreign_open — пакет открывали без моего `K` (возврат,
# «вернуть без второго сервера», зависший вебхук, остаток вебхука, срыв открытия после сборки ключа); restored —
# сервер восстановлен из копии: ящика кода нет (запись кода `rsv_code` в копию не идёт)
GenWhy = Literal["pairing", "renewed", "gateway_removed", "gateway_replaced", "foreign_open", "restored"]
# почему новый только `K`: back — возврат (второй сервер знал прежний); settle — отметка дома без хода
KWhy = Literal["back", "settle"]


@dataclass(frozen=True)
class Gens:
    """Поколения ключей сейчас: `m` — поколение `M`, `k` — поколение `K`; `mf` — отпечаток `M`; `code` — поколение
    прямой кода (меняется только с кодом); 0 — ключей нет."""
    m: Gen
    k: Gen
    mf: MPrint
    code: Gen


@dataclass(frozen=True)
class Exposure:
    """Отметка у основы: текущий `M` могла узнать вторая сторона (по её `st.exposed`) — новое поколение ждёт пути
    домой. `by` не понижается: `code` поверх `share` остаётся `code`."""
    by: ExposedBy
    why: GenWhy
    gen: Gen
    at: Moment


@dataclass(frozen=True)
class CodeBox:
    """Ящик кода текущего поколения — второму серверу (слово `qkeys`): его точка прямой `Mc` (x = `RESERVE_X`),
    ящик `cbox`, поколение `M` и отпечаток. Ключ без ящика кода (восстановление из копии) — `None` у источника."""
    point: HexSecret
    box: HexSecret
    gen: Gen
    mf: MPrint


@dataclass(frozen=True)
class Share:
    x: Annotated[int, Min(1), Max(254)]
    y: HexSecret


@dataclass(frozen=True)
class Shares:
    """Доли ключа кворума текущего `M`: новый `Mq` порога `t`, точка на каждого держателя (`x` — второй сервер
    `RESERVE_X`, шлюз — слот + `GATEWAY_X0`), ящик `qbox` и отпечаток `Mq` (открыт — по нему держатели сверяют, что
    точки одного многочлена). Хранит их кворум (`rsv_qkeys`), здесь не запоминаются."""
    t: Annotated[int, Min(2), Max(254)]
    points: Annotated[tuple[Share, ...], Min(2), Max(254)]
    box: HexSecret
    qf: MPrint
    gen: Gen


# ── действия автоматов над ключами: `Call(op=…)`; исполнитель — `Keys.execute` ──
@dataclass(frozen=True)
class KeysRenew:
    """Новое поколение `M` и `K` (оба ящика заново); `code` — и новая прямая кода с новым кодом (переезд по коду,
    «🔄 Сменить код», восстановление); событие о смене кода — отметкой у кворума, слова человеку — бота."""
    why: GenWhy
    code: bool


@dataclass(frozen=True)
class KeysNewK:
    """Новый `K` после возврата; журнал — снимком со сбросом (записи под прежним `K` новым не открыть)."""
    why: KWhy


@dataclass(frozen=True)
class KeysForeign:
    """Путь домой (возврат, «вернуть без второго сервера», зависший вебхук, остаток вебхука) и дома после срыва
    открытия. `own_go` — «`go` отдавал я сам»: пакет открывали моим `K`. Новое поколение — когда пакет открывали без
    моего `K`: `own_go = False` или отметка `Exposure` текущего поколения; с ним — и новый код, когда вторая сторона
    могла узнать прямую кода: `by_code` (переезд вида `code` или приём второй стороны кодом) либо отметка «по коду».
    Ни `own_go = False`, ни отметки — ничего (`KeysDone.renewed = False`), какой бы ни была `by_code`. Событие «смени
    токен DNS» (токен был у второго сервера в пакете) — не здесь: его выпускает переход автомата по исходу с
    `renewed`, когда запись меняется автоматически."""
    own_go: bool
    by_code: bool


@dataclass(frozen=True)
class KeysExposed:
    """Сторона резерва: ключ основы поколения `m_gen` (поколение её `M` из принятого пакета — его знает автомат,
    выпускающий действие) мне известен мимо её `K` (`by`) — отметка; основе — частью `st.exposed`. То же поколение
    второй раз или `m_gen = 0` (пакета нет) — отметки нет; исход всегда с `renewed = False`."""
    by: ExposedBy
    m_gen: Gen


KeysAct = KeysRenew | KeysNewK | KeysForeign | KeysExposed

EV_DONE: Final = "effect:keys"


@dataclass(frozen=True)
class KeysDone:
    """Тело `effect:keys`: какое действие, сменилось ли поколение (`M` — у `renew`, `foreign`; `K` — у `new_k`;
    у `exposed` — никогда) и каким стало (секретов нет)."""
    op: Literal["renew", "new_k", "foreign", "exposed"]
    renewed: bool
    gens: Gens


# почему ключи не сделаны: none — ключей нет (пары нет); store — не записались; seal — ящик не открылся (не тот
# ключ, порча); form — точка или код не по форме; link — ключи линка пары не прочитаны у службы хоста
KeysFault = Literal["none", "store", "seal", "form", "link"]


class KeysError(Exception):
    """Отказ ключей кодом; текста из ключей, кода и точек в отказе нет."""

    def __init__(self, fault: KeysFault) -> None:
        super().__init__(fault)
        self.fault: KeysFault = fault


__all__ = ["CODE_X", "CodeBox", "CodeText", "EV_DONE", "ExposedBy", "Exposure", "GATEWAY_X0", "Gen", "GenWhy",
           "Gens", "HexSecret", "KWhy", "K_LEN", "KeysAct", "KeysDone", "KeysError", "KeysExposed", "KeysFault",
           "KeysForeign", "KeysNewK", "KeysRenew", "MF_LEN", "MPrint", "M_LEN", "RESERVE_X", "Share", "Shares"]
