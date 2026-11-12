"""rsvkeys — главный ключ переезда `M`, его поколения, ящики и аварийный код
переехали в `awgbot/agent/kernel/rsvkeys.py` (SecretBox — PyNaCl, поэтому в ядро
агента, а не в common). Здесь — прежнее имя для импортов прежнего процесса и
тестов: те же объекты, не копии; уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.agent.kernel.rsvkeys import (ALPHABET, BOX_LEN, CODE_X, M_LEN, MF_LEN, RESERVE_X, CodeGen, QuorumGen,
                                         box_key, cbox_key, code_decode, code_encode, code_point, gateway_x,
                                         m_print, m_print_of, new_master, normalize, open_box, q_print, qbox_key,
                                         recover_m_code, recover_m_quorum, same_m, same_q, seal_box)
from awgbot.agent.kernel.rsvkeys import (_CODE_CHARS, _CODE_GROUP, _CODE_GROUPS, _CRC_POLY, _DROP,  # noqa: F401
                                         _FIX, _PERSON, _PERSON_C, _PERSON_F, _PERSON_Q, _PERSON_QF, _SUM_BITS,
                                         _key, _sum)

__all__ = ["ALPHABET", "BOX_LEN", "CODE_X", "M_LEN", "MF_LEN", "RESERVE_X", "CodeGen", "QuorumGen", "box_key",
           "cbox_key", "code_decode", "code_encode", "code_point", "gateway_x", "m_print", "m_print_of",
           "new_master", "normalize", "open_box", "q_print", "qbox_key", "recover_m_code", "recover_m_quorum",
           "same_m", "same_q", "seal_box"]
