"""forms.py — формы полей слов канала: имя формы → проверка и приведение значения.

Одна таблица на оба конца: словарь слов (`kinds.WORDS`) называет форму поля по имени, `kinds.build` и
`kinds.parse` зовут её. Форма только проверяет и приводит (обрезает строку до предела, чистит hex, отбрасывает
лишнее); решений о смысле нет. Формы составных полей — у их файлов: разделы документа — `check.py`,
снимок — `snapshot.py`, копия настроек — `keep.py`, свои списки — `ownlists.py`, службы — `services.py`,
части передачи — `relay.py`, слова кворума — `agent/wire/quorum`, причины — `reasons.py`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.wire.gwchan.kinds import Json

STR_MAX: Final = 512                             # предел строки поля без своего предела
LABEL_MAX: Final = 64
HOST_MAX: Final = 63
LIST_MAX: Final = 64
CONF_MAX: Final = 16 * 1024                      # текст конфига в поле
U42_MAX: Final = 4096                            # тело слова семейства `u42` в записи JSON (закрытая строка)
# где может лежать пространство адресов в туннеле (частная /12; 192.168/16 его не вместит): по ним шлюз
# принимает адреса своей сети из `role.lan_virtual`, сервер проверяет настройку пространства
SPACE_RANGES: Final = ("10.0.0.0/8", "172.16.0.0/12")
PRIVATE_RANGES: Final = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")


class FormError(ValueError):
    """Значение не по форме; `form` — имя формы."""

    def __init__(self, form: str) -> None:
        super().__init__(form)
        self.form = form


# Имена форм словаря. Простые: int, bool, ver (X.Y.Z[.P]), moment (ISO 8601 до секунд со смещением), nonce
# (base64url 16 байт), b64key (base64url 32 байт), hex16, hex16_or_empty, hex64, hex64_or_empty, str16, str32,
# label (≤ LABEL_MAX, печатные), host63, join_id (16 hex), slot (1…64), tag (vX.Y.Z[.P]), tag_or_empty,
# digest_or_empty (sha256 hex или пусто), upd_id, rekey_id, run, key_fp, conf_text (≤ CONF_MAX), zblob
# (base64 zlib), sealed (hex ящика `wire/sas.seal`), gw1_token (`sign.PREFIX`…),
# nets_space (подсети внутри SPACE_RANGES, ≤ LIST_MAX), sections, section_prints, adapters (`check.check_adapters`).
# Перечни: ask_what, keep_why, rekey_auto, rekey_ack, rekey_keys, join_why, upd_why, upd_state (`kinds`).
# Составные: snapshot, snapshot_delta, sec_* (разделы документа), section_reasons и reason_<семейство>
# (`reasons.py`), keep_items, keep_traffic, own_events, own_items, own_upto, own_rejects, svc_items, part,
# quorum. Переходная (закрытая строка `u42` словаря, снимается вместе с ней): u42 — объект JSON не длиннее
# `U42_MAX` знаков в записи, поля как есть (форму полей проверяет исполнитель семейства — переходный пакет).
FORM_NAMES: Final = (
    "int", "bool", "ver", "moment", "nonce", "b64key", "hex16", "hex16_or_empty", "hex64", "hex64_or_empty", "str16",
    "str32", "label", "host63", "join_id", "slot", "tag", "tag_or_empty", "digest_or_empty", "upd_id", "rekey_id",
    "run", "key_fp", "conf_text", "zblob", "sealed", "gw1_token", "nets_space", "sections", "section_prints",
    "adapters", "ask_what", "keep_why", "rekey_auto", "rekey_ack", "rekey_keys", "join_why", "upd_why", "upd_state",
    "snapshot", "snapshot_delta", "sec_server", "sec_env", "sec_link", "sec_mail", "sec_admin", "sec_bot",
    "sec_uplink", "sec_reserve", "sec_quorum", "section_reasons", "reason_lists", "reason_own", "reason_svc",
    "reason_rekey", "reason_upd", "reason_rst", "keep_items", "keep_traffic", "own_events", "own_items", "own_upto",
    "own_rejects", "svc_items", "part", "quorum", "u42")
# Таблица «имя формы → функция приведения» — тело этого файла и файлов составных форм, в договор не входит;
# договор — имена `FORM_NAMES` и `take`. Сторож: `take` принимает ровно имена `FORM_NAMES` (прочее — `KeyError`),
# и они же — ровно формы, названные в `kinds.WORDS`.


def take(form: str, value: Json) -> Json:
    """Привести значение по имени формы (не по форме — `FormError`); имени нет в `FORM_NAMES` — `KeyError`
    (ошибка словаря, не провода)."""
    ...


def clean_str(value: Json, limit: int = STR_MAX) -> str:
    """Строка из чужого слова: только печатные знаки, не длиннее `limit`; не строка — пусто."""
    ...


def in_space(net: str) -> bool:
    """Подсеть целиком внутри одного из `SPACE_RANGES`."""
    ...
