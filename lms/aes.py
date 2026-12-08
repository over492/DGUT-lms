"""纯 Python 的 AES-128-CBC（仅加密）+ PKCS7 + Base64。

学校统一身份认证（金智 CAS）的 encrypt.js 规则：

    key = pwdEncryptSalt（页面里的 16 位字符串，UTF-8）
    iv  = 16 位随机串（取自 $aes_chars）
    明文 = 64 位随机串 + 密码
    cipher = AES-128-CBC/PKCS7 → Base64

为了保持零第三方依赖，这里自己实现，只做加密方向。
"""
from __future__ import annotations

import base64
import secrets

# encrypt.js 里的 $aes_chars
CHARS = "ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz2345678"

_SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76"
    "ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d83115"
    "04c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f84"
    "53d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa8"
    "51a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d1973"
    "60814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479"
    "e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a"
    "703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df"
    "8ca1890dbfe6426841992d0fb054bb16"
)

_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _xtime(a: int) -> int:
    a <<= 1
    return (a ^ 0x11B) if a & 0x100 else a


def _expand_key(key: bytes) -> list[list[int]]:
    if len(key) != 16:
        raise ValueError("AES-128 需要 16 字节密钥")
    words = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = list(words[i - 1])
        if i % 4 == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= _RCON[i // 4 - 1]
        words.append([words[i - 4][j] ^ temp[j] for j in range(4)])
    return [sum(words[i:i + 4], []) for i in range(0, 44, 4)]


def _add_round_key(state: list[int], rk: list[int]) -> list[int]:
    return [s ^ k for s, k in zip(state, rk)]


def _sub_bytes(state: list[int]) -> list[int]:
    return [_SBOX[b] for b in state]


def _shift_rows(state: list[int]) -> list[int]:
    return [
        state[0], state[5], state[10], state[15],
        state[4], state[9], state[14], state[3],
        state[8], state[13], state[2], state[7],
        state[12], state[1], state[6], state[11],
    ]


def _mix_columns(state: list[int]) -> list[int]:
    out = [0] * 16
    for c in range(4):
        i = 4 * c
        a0, a1, a2, a3 = state[i], state[i + 1], state[i + 2], state[i + 3]
        total = a0 ^ a1 ^ a2 ^ a3
        out[i] = a0 ^ total ^ _xtime(a0 ^ a1)
        out[i + 1] = a1 ^ total ^ _xtime(a1 ^ a2)
        out[i + 2] = a2 ^ total ^ _xtime(a2 ^ a3)
        out[i + 3] = a3 ^ total ^ _xtime(a3 ^ a0)
    return out


def _encrypt_block(block: bytes, round_keys: list[list[int]]) -> bytes:
    state = list(block)
    state = _add_round_key(state, round_keys[0])
    for rnd in range(1, 10):
        state = _sub_bytes(state)
        state = _shift_rows(state)
        state = _mix_columns(state)
        state = _add_round_key(state, round_keys[rnd])
    state = _sub_bytes(state)
    state = _shift_rows(state)
    state = _add_round_key(state, round_keys[10])
    return bytes(state)


def _pkcs7(data: bytes, size: int = 16) -> bytes:
    pad = size - len(data) % size
    return data + bytes([pad]) * pad


def encrypt_cbc(key: bytes, iv: bytes, data: bytes) -> bytes:
    round_keys = _expand_key(key)
    data = _pkcs7(data)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        block = bytes(a ^ b for a, b in zip(data[i:i + 16], prev))
        prev = _encrypt_block(block, round_keys)
        out += prev
    return bytes(out)


def _random_chars(n: int) -> str:
    return "".join(secrets.choice(CHARS) for _ in range(n))


def encrypt_password(password: str, salt: str) -> str:
    """按 CAS 页面 encrypt.js 的规则加密密码，返回 Base64 串。"""
    if not salt:
        return password
    plain = (_random_chars(64) + password).encode("utf-8")
    iv = _random_chars(16).encode("utf-8")
    key = salt.strip().encode("utf-8")
    if len(key) != 16:  # 页面约定是 16 位；异常时退回明文，交由服务端报错
        return password
    return base64.b64encode(encrypt_cbc(key, iv, plain)).decode("ascii")
