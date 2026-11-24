"""api.py — внутренний договор подпакета пары (`pair`): автоматы `pair` (сопряжение, строка пары, удаление) и
`peer_admin` (администратор второго сервера); `Pairing`, `PeerAdmin`, сторона хоста `PairHost`.

Сопряжение: пригласивший выпускает строку приглашения `AWGP1` (линк пары на ключах приглашения под карантином, срок
`INVITE_S`), принявший поднимает свой линк по ней и начинает сессию сопряжения (`pair_hello`); обе стороны держат
разовую пару X25519 и выводят код сопряжения и ключ сопряжения (`wire/sas`) — только в памяти процесса (после
перезапуска сопряжение начинают заново); код вводит администратор пригласившего; после кода пригласивший отдаёт
`pair_ok` (новые ключи линка, параметры протокола, описатель своего администратора, собственный адрес, линия базы),
принявший — `pair_admin`; у каждой стороны пара встаёт одной транзакцией: строка пары, первое поколение ключей
(`pair/keys.init`), роль администратора второго сервера (`identity.peer_admin_put`), строка автомата. Пара без первой
сессии на новых ключах дольше `CONFIRM_S` снимается (`evt_reservePair_unconfirmed`).

Правила, которые держит подпакет:
- записи вне строки автомата (строка пары, ключи, роль) — в транзакции вызывающего вокруг
  `engine.send(…, cur=cur)`; пустой ответ движка («не мой переход») — откат всей транзакции;
- сопряжение отказывает без настроенного Telegram на этом сервере (`no_telegram`: адаптера `channels.telegram`
  нет или у администратора нет привязки Telegram) — и у пригласившего (`issue`), и у принявшего (`accept_check`,
  `accept_go`): резерву нужен бот на обоих серверах;
- принимающий другой линии — отказ `release` по `Invite.line` до линка; пригласивший, получив `pair_hello` другой
  линии, отвечает `need_release` (сессия), приглашение живо, в нём — `refused_peer`, `refused_version`, событие
  `evt_reservePair_invite_progress` варианта `refused_release`;
- удаление пары (`unpair`): слово `gone` второй стороне, линк пары прочь, стороны линков шлюзов зоны прочь, сама
  зона — только когда в ней гость второй стороны или пересылка его хвоста (фазы `taking`, `serving`, `relay`;
  оболочка зоны нужна готовности быть резервом, как в 4.2.0; фаза не прочитана — зона не трогается), пакет
  второй стороны прочь; строки всех автоматов (`Engine.clear_pair`), строка пары, роль администратора второго
  сервера и все ключи `st_reserve` подпакетов — одной фиксацией, **кроме `rsv_dns`** (провайдер и токен DNS-записи
  остаются) и итогов `reserve_traffic_monthly`; отказ — `UnpairRefusal` (`away` — мои пользователи у второго
  сервера, `hosting` — его у меня); слово `gone` второй стороны посреди переезда пару не снимает;
- секреты сопряжения (разовый ключ, код, ключ сопряжения, ключи из `pair_ok`) — только в памяти, не в событиях,
  отказах и строке автомата; строка приглашения и закрытый ключ принимающей стороны — в строке автомата (секрет);
  слово `pair_ok` второй стороне отдаёт исполнитель выпуска ключей (`LinkRekeyStage`) мимо очереди действий — в
  итогах переходов его нет; повтор тела при тех же ключах новых не выпускает;
- закрытие приглашения своим действием администратора в чате (кнопка отмены, третий неверный код) события
  `evt_reservePair_invite_progress` не выпускает: сообщение приглашения (`live:invite:{id}`) бот закрывает по
  ответу операции (`cancel` → `Invite`, `code_in` → `PairCode.invite`), как в 4.2.0; любое другое закрытие (срок,
  слово второй стороны, шлюзов нет ни у одной стороны) — событием `expired` либо `refused{reason}`; о неверном
  коде пригласившему говорит только ответ операции (`wrong{left}`), событие `wrong` — у принявшего.

Не занимается: сессией канала пары (`session`: она передаёт слова сопряжения сюда и ведёт `session:opened/closed`),
совместимостью (`pair/compat`), ключами переезда (`pair/keys`), смыслом `st` за пределами имени, адреса, бота и
направлений (сессия раздаёт части `st` подпакетам), удалением строк чужих автоматов (каждый — по событию движка
`unpair`).

Зовут: `ops` (`invite_issue` → `issue`, `accept_check`, `accept_go`, `pair_code` → `code_in`, `invite_cancel` →
`cancel`, `unpair`; ресурсы `invite`, `setup`), сессия (слова сопряжения и `st`, `gone` → `word_in`; роль в линке
— `role`; чем вести сессию сопряжения — `pairing_link`; события `session:*` — автомату `pair`), такт
`reserve.invite` (`tick`), `reserve/serves.py` (`backups.Pair.invite_live` — `live`; `identity.PeerNamed` —
`PeerAdmin.named`), сторож обновления без агента (идущее приглашение — по строке автомата).

Сборка (`build.py` подпакета): `Pairing(engine, kernel, store, compat, keys, host, identity, telegram, settings,
configs, slots, zone, rfpeer, clock)` — `engine: fsm.engine.Engine` (автоматы `pair`, `peer_admin`; исполнитель
`Host(LinkAct)`), `kernel: kernel.db.Kernel` (транзакции вокруг перехода), `store: pair.store.api.PairStore`,
`compat: pair.compat.api.Compat`, `keys: pair.keys.api.Keys`, `host: PairHost`, `identity` (`admin`, `peer_admin`,
`peer_admin_put`), `telegram` (`adapter()` — имя бота в `pair_hello`, настроен ли адаптер), `settings`
(`reserve.ready`, `reserve.pair_cidr`, `reserve.pair_port`, `reserve.rf_via_mine`, `reserve.pair_channel_port` —
порт в `pairing_link`), `configs` (`own_host`, `server_name`), `slots` (`list` — шлюз своей линии), `zone:
zone.api.Zone` (действия при удалении пары), `rfpeer: rfpeer.api.RfPeer` (`drop`), `clock: kernel.clock.Clock`.
Именованные: `firewall` (`needs.Firewall`: `firewall.sync()` — строго после приглашения и подключения, не строго
после пары, снятия линка и смены его ключей), `say` (`needs.Say`: слово второй стороне мимо очереди действий — тело
`pair_ok` в сессию сопряжения и `gone` перед удалением пары; у продукта — `Session.say`; сеанс собирается позже и
берёт `Pairing`, место под его слово связывает модуль), `base_line` (`needs.BaseLine | None`: линия своей базы;
`None` — сверки «одна база» нет), `leftovers` (`needs.Unpaired`: подпакеты, чьё состояние о паре не снимает событие
движка `unpair`), `link_live` (`needs.LinkLive | None`: адрес подключившегося к линку приглашения со слов ядра;
`None` — чтения нет, `Invitation.endpoints` пуст). Память сопряжения — объект подпакета (секреты не переживают
перезапуск). Ответ сборки — `(Pairing, PeerAdmin)`; второй сборки на тот же движок нет.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.reserve.acts.model import AcceptInfo, Invited, PairCode
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.model import PeerName
from awgbot.agent.reserve.pair.model import LinkAct, PairingLink, UnpairBy
from awgbot.agent.reserve.pair.store.model import Role
from awgbot.agent.reserve.res.model import Invite
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.pair.words import Gone, PairAdmin, PairEph, PairHello, PairOk, PairWrong
from awgbot.agent.wire.pair.words import PairRefused as PairRefusedWord
from awgbot.core.link.model import Endpoint, Obf, PairLink, PairSecret, PairStaged, PairState
from awgbot.proto.types import IfName, WgKey, WgPriv


class PairHost(Protocol):
    """Сторона хоста подпакета `pair/_host`: операции `core.link` линка пары (вход и отказы — договор службы
    хоста). Отказ службы хоста — `kernel.host.HostRefused` («не узнать» — не «линка нет»). Исход исполнителя
    скриптовых шагов: прошло — без исключения; отказ скрипта или снятие по сроку — `LinkRefused(code, detail)` (код
    исполнителя: `arg_missing`, `arg_shape`, `tool_missing`, `link_down`, `link_down_reverted`, `self_install`,
    `no_conf`, `rekey_running`, `no_next`, `write`); текст системы — хвост, вычищенный от ключей."""

    def stage(self, link: PairLink) -> PairStaged: ...

    def join(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, endpoint: Endpoint, obf: Obf) -> None: ...

    def peer_put(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, psk: WgPriv | None, obf: Obf) -> None: ...

    def endpoint_put(self, link: PairLink, endpoint: Endpoint) -> None:
        """«Запомнить адрес» и `peer_addr_put`: адрес второй стороны — в конфиг линка без переподъёма."""

    def rekey_stage(self, link: PairLink) -> PairStaged: ...

    def rekey(self, link: PairLink, step: str) -> None: ...

    def rollback(self, link: PairLink) -> None: ...

    def state(self, iface: IfName) -> PairState: ...

    def keys(self, iface: IfName) -> PairSecret:
        """Секрет: из него `pair/keys` выводит ключ подписи канала пары и отпечаток ключей линка."""


class LinkRefused(Exception):
    """Исполнитель службы хоста не сделал шаг линка пары: код исполнителя и текст системы (без ключей)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class WordRefused(Exception):
    """Слово сопряжения не принято: конверт `pair_ok` / `pair_admin` не по форме или не открылся ключом сопряжения.
    Сеанс рвёт сессию сопряжения; приглашение живо. Значений конверта и ключей в исключении нет."""


class Pairing(Protocol):
    # ── действия раздела ─────────────────────────────────────────────────────
    def issue(self) -> Invited:
        """«📤 Пригласить»: проверки до линка, в этом порядке (первые три — как в 4.2.0): пары нет — иначе
        `PairRefused("paired")`; собственный адрес задан — иначе `no_host`; «Готов быть резервом» — иначе
        `not_ready`; Telegram настроен — иначе `no_telegram`; прежнее
        приглашение снимается (`link.pair_rollback`), новый номер, линк пары на ключах приглашения
        (`link.pair_stage`; отказ — `PairRefused("link", step, code)`, после отказа — `rollback`), строка
        приглашения (срок `INVITE_S`), переход `button:invite_issue` одной транзакцией; разделы файервола
        сменились — `firewall.sync()` после фиксации (строгая перерисовка; отказ — откат приглашения). Ответ —
        приглашение, строка (секрет, показывается один раз) и номер прежнего (`stale`)."""

    def accept_check(self, token: str) -> AcceptInfo:
        """Строка приглашения разобрана и проверена, ничего не пишет: не приглашение — `not_token`; повреждено —
        `damaged`; формат новее — `newer_form`; срок вышел — `expired{expires}`; пара есть — `paired{peer}`; своё
        приглашение — `own`; другая линия — `release{need}`; готовность выключена — `not_ready`; поколения AWG
        разные — `awg_gen{mine, theirs}`; Telegram не настроен — `no_telegram` (`PairRefused` с кодом
        `acts.model.AcceptRefusal`). Предупреждение `no_gateway` — у этого сервера нет шлюза своей линии;
        `ask_version` — выпуск пригласившего (X.Y.Z) новее своего."""

    def accept_go(self, token: str, rf_via_mine: bool) -> Invite:
        """«🛟 Подключиться»: проверки `accept_check`; своё приглашение (другой номер) — снимается; линк принявшего
        на ключах приглашения (`link.pair_join`; отказ — `PairRefused("link", step, code)`); «Шлюзы для резерва» —
        `rf_via_mine`; разовая пара X25519 — в память; переход `button:accept_go`; сессия сопряжения — клиентом к
        адресу пригласившего."""

    def code_in(self, text: str) -> PairCode:
        """Код сопряжения из чата пригласившего: не код по форме — `format` (попыткой не считается); сопряжения
        нет — `gone`; срок вышел — `expired`; ещё не подключались — `wait`; сверка с памятью за постоянное время,
        переход `button:pair_code`: верный — `ok` (следом `pair_ok`), неверный — `wrong{left}`, третий неверный —
        `refused` (приглашение закрыто, `pair_refused{code}` принявшему). Ответы `refused` и `expired` несут
        приглашение, каким оно было до закрытия: по его номеру бот закрывает своё сообщение. События
        `evt_reservePair_paired`, `evt_reservePair_same_base` — переходами."""

    def cancel(self, id: str = "") -> Invite:
        """«⬅️ Отменить»: приглашение — сессия сопряжения закрыта (`pair_refused` принявшему по живой сессии),
        линк снят; подключение к чужому — линк прочь (второй стороне слова нет, как в 4.2.0). `id` под сообщением:
        идёт другое — `PairRefused("foreign")`; нет — `gone`."""

    def unpair(self, by: UnpairBy = "button") -> PeerName:
        """«🗑 Удалить резерв» (и терминал): отказы `UnpairRefusal` (`no_pair`, `away`, `hosting`) — до записи;
        иначе слово `gone` второй стороне (сессия, без ожидания ответа), переход `button:unpair` и
        `Engine.clear_pair` одной фиксацией (строки автоматов, строка пары, роль, ключи подпакетов кроме `rsv_dns`),
        после фиксации — действия зоны, линка, `rfpeer.drop`, `firewall.sync()`. Событие
        `evt_reservePair_unpaired`. Ответ — имя бывшего второго сервера."""

    # ── слова и такт ─────────────────────────────────────────────────────────
    def word_in(self, word: PairHello | PairEph | PairWrong | PairRefusedWord | PairOk | PairAdmin | Gone | St,
                *, sid: str) -> None:
        """Слово сессии сопряжения (`sid` — её номер: память сопряжения — на сессию) или `st`/`gone` обычной сессии
        — событием автомату `pair` (и `peer_admin` — описатель администратора). Конверт `pair_ok`/`pair_admin` не
        по форме или не открылся ключом сопряжения — `WordRefused`: сеанс рвёт сессию сопряжения, приглашение
        живо, ничего не пишется. `st` приходит после того, как сеанс записал его в свою строку: направления
        считаются по проекции `SessionView.peer_st`. Слово не к месту (памяти сопряжения нет, другая сессия, не та роль или
        состояние) не принимается молча — строка журнала, сессия остаётся."""

    def tick(self) -> None:
        """Такт `reserve.invite` (`Every(INVITE_TICK_S)`): срок приглашения — `tick:invite` (закрытие, событие);
        пара без первой сессии дольше `CONFIRM_S` — `tick:pair_confirm` (снятие как `unpair`, событие
        `evt_reservePair_unconfirmed`; мои пользователи у второго сервера или его у меня — снятие не идёт, строка
        журнала)."""

    def execute(self, op: LinkAct, key: str) -> Event:
        """Исполнитель `Host(op=LinkAct)` автомата `pair` (`key` — ключ действия в очереди движка: один исход на
        ключ держит очередь, исполнитель по ключу ничего не хранит и после сбоя может быть позван снова — шаги
        стороны хоста повтор переносят): шаг линка стороной хоста;
        исход — `effect:link{LinkDone}`: отказ шага (`LinkRefused`) — `ok=False` с кодом исполнителя. Служба хоста
        не ответила (`HostRefused`) — исключение: исхода нет, движок повторит действие."""

    # ── чтения ───────────────────────────────────────────────────────────────
    def invite(self) -> Invite | None:
        """Идущее приглашение или подключение (ресурс экрана; без секретов); нет — `None`."""

    def live(self) -> bool:
        """Автомат `pair` в `waiting`, `connected`, `accepted` (порт `backups.Pair.invite_live`, сторож обновления)."""

    def role(self) -> Role | None:
        """Роль в линке: идущее сопряжение — по приглашению (пригласивший слушает), иначе — по строке пары; ни того,
        ни другого — `None`."""

    def pairing_link(self) -> PairingLink | None:
        """Сеансу канала пары — чем вести сессию сопряжения (строки пары ещё нет): адрес пригласившего в /30 линка
        приглашения, порт канала (`reserve.pair_channel_port`), ключ подписи сессии сопряжения (из ключей линка
        приглашения), у принявшего — его `pair_hello` из памяти сопряжения. Сеанс читает это на каждое подключение
        и на каждое принятое соединение. Сопряжения нет, пара уже стоит или памяти сопряжения нет (у принявшего после
        перезапуска) — `None`. Секрет ключа — только в ответе: не в журнал и не в события."""


class PeerAdmin(Protocol):
    def named(self) -> tuple[BindingRef, ...]:
        """Привязки, которыми вторая сторона называет своего администратора (последнее применённое `st.admin`);
        пары нет — пусто. Исполнение порта `identity.PeerNamed`."""

    def st_in(self, st: St) -> None:
        """Описатель администратора из `st` второй стороны: другой отпечаток — применение к роли `peer_admin`
        (`identity.peer_admin_put`) и переход `peer_admin` одной транзакцией; в следовании — ждёт возврата эпохи;
        привязки у разных участников — отметка `clash` и `evt_reservePair_admin_clash` раз на значение; смена
        человека — `evt_reservePair_admin_changed`. Срыв транзакции ничего не меняет (следующий `st` повторит)."""


__all__ = ["LinkRefused", "PairHost", "Pairing", "PeerAdmin", "WordRefused"]
