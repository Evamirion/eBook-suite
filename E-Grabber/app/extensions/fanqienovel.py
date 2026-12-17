"""
Extension for FanqieNovel / 番茄小说 (fanqienovel.com / changdunovel.com) - Chinese web novel platform.

Ported from Tomato-Novel-Downloader v2.5.0 architecture with built-in multi-channel content fetching:
  - URL / ID parsing (book_id.rs):
      Supports /page/{book_id}, /reader/{item_id}, ?book_id={book_id}, plain numeric book_id,
      and short share redirects (changdunovel.com/t/..., fanqienovel.com/t/..., fqnovel.com/t/...).
  - Book metadata & directory (network.rs + plan.rs):
      Parses https://fanqienovel.com/page/{book_id} (__NEXT_DATA__, window.__INITIAL_STATE__,
      application/ld+json non-HEIC signed cover, .info-label-yellow status, .info-label-grey tags)
      with fallback to https://api.fqnovel.com/novel_ug/share/landing_page.
      Fetches full chapter list from https://fanqienovel.com/api/reader/directory/detail?bookId={book_id}
      (0.8s throttling, 403 page warmup, volume flattening, recursive array fallback, local JSON cache).
  - Chapter content (4-channel waterfall + 30-chapter batch prefetch cache):
      1) Third-party batch_full endpoints (if configured via FANQIE_API_ENDPOINTS or config.yml)
      2) Official Fanqie APP gateway (reading.snssdk.com: TTEncrypt anonymous device_register +
         registerkey + x-argus/x-ladon signed batch_full/v + AES-128-CBC/gzip decryption; includes
         a zero-dependency pure-Python AES-128-CBC fallback if cryptography is not installed)
      3) Share landing_page plaintext chapters (first 10 chapters)
      4) Web PC reader (https://fanqienovel.com/reader/{item_id}) with embedded 362-char PUA FONT_MAP
"""
from __future__ import annotations

import base64
from collections import OrderedDict
import gzip
import hashlib
import html as html_lib
import json
import os
from pathlib import Path
import random
import re
import tempfile
import threading
import time
from urllib.parse import urlparse, urlencode, parse_qs, urlsplit
import requests
from bs4 import BeautifulSoup
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent

# Optional fast C AES-128-CBC backend (falls back to built-in pure-Python AES-128-CBC below)
try:
    from cryptography.hazmat.primitives.ciphers import Cipher as _CryptoCipher, algorithms as _crypto_alg, modes as _crypto_modes
except ImportError:
    _CryptoCipher = _crypto_alg = _crypto_modes = None

# ───────────────────────── Pure-Python FIPS-197 AES-128-CBC Fallback ─────────────────────────

_AES_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_AES_INV_SBOX = [0] * 256
for _idx, _val in enumerate(_AES_SBOX):
    _AES_INV_SBOX[_val] = _idx
_AES_RCON = (0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else (a << 1)


def _aes128_expand_key(key: bytes) -> list[list[int]]:
    w = [list(key[i : i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = list(w[i - 1])
        if i % 4 == 0:
            temp = [
                _AES_SBOX[temp[1]] ^ _AES_RCON[i // 4],
                _AES_SBOX[temp[2]],
                _AES_SBOX[temp[3]],
                _AES_SBOX[temp[0]],
            ]
        w.append([w[i - 4][j] ^ temp[j] for j in range(4)])
    return [[w[r * 4 + c][b] for c in range(4) for b in range(4)] for r in range(11)]


def _aes128_encrypt_block(block: bytes, rkeys: list[list[int]]) -> bytes:
    s = [block[i] ^ rkeys[0][i] for i in range(16)]
    for rnd in range(1, 10):
        # SubBytes + ShiftRows
        s = [
            _AES_SBOX[s[0]], _AES_SBOX[s[5]], _AES_SBOX[s[10]], _AES_SBOX[s[15]],
            _AES_SBOX[s[4]], _AES_SBOX[s[9]], _AES_SBOX[s[14]], _AES_SBOX[s[3]],
            _AES_SBOX[s[8]], _AES_SBOX[s[13]], _AES_SBOX[s[2]], _AES_SBOX[s[7]],
            _AES_SBOX[s[12]], _AES_SBOX[s[1]], _AES_SBOX[s[6]], _AES_SBOX[s[11]],
        ]
        # MixColumns + AddRoundKey
        rk = rkeys[rnd]
        for c in range(0, 16, 4):
            a0, a1, a2, a3 = s[c], s[c + 1], s[c + 2], s[c + 3]
            t = a0 ^ a1 ^ a2 ^ a3
            s[c] = a0 ^ t ^ _xtime(a0 ^ a1) ^ rk[c]
            s[c + 1] = a1 ^ t ^ _xtime(a1 ^ a2) ^ rk[c + 1]
            s[c + 2] = a2 ^ t ^ _xtime(a2 ^ a3) ^ rk[c + 2]
            s[c + 3] = a3 ^ t ^ _xtime(a3 ^ a0) ^ rk[c + 3]
    s = [
        _AES_SBOX[s[0]], _AES_SBOX[s[5]], _AES_SBOX[s[10]], _AES_SBOX[s[15]],
        _AES_SBOX[s[4]], _AES_SBOX[s[9]], _AES_SBOX[s[14]], _AES_SBOX[s[3]],
        _AES_SBOX[s[8]], _AES_SBOX[s[13]], _AES_SBOX[s[2]], _AES_SBOX[s[7]],
        _AES_SBOX[s[12]], _AES_SBOX[s[1]], _AES_SBOX[s[6]], _AES_SBOX[s[11]],
    ]
    rk = rkeys[10]
    return bytes(s[i] ^ rk[i] for i in range(16))


def _aes128_decrypt_block(block: bytes, rkeys: list[list[int]]) -> bytes:
    s = [block[i] ^ rkeys[10][i] for i in range(16)]
    for rnd in range(9, 0, -1):
        # InvShiftRows + InvSubBytes
        s = [
            _AES_INV_SBOX[s[0]], _AES_INV_SBOX[s[13]], _AES_INV_SBOX[s[10]], _AES_INV_SBOX[s[7]],
            _AES_INV_SBOX[s[4]], _AES_INV_SBOX[s[1]], _AES_INV_SBOX[s[14]], _AES_INV_SBOX[s[11]],
            _AES_INV_SBOX[s[8]], _AES_INV_SBOX[s[5]], _AES_INV_SBOX[s[2]], _AES_INV_SBOX[s[15]],
            _AES_INV_SBOX[s[12]], _AES_INV_SBOX[s[9]], _AES_INV_SBOX[s[6]], _AES_INV_SBOX[s[3]],
        ]
        # AddRoundKey + InvMixColumns
        rk = rkeys[rnd]
        for i in range(16):
            s[i] ^= rk[i]
        for c in range(0, 16, 4):
            a0, a1, a2, a3 = s[c], s[c + 1], s[c + 2], s[c + 3]
            u = _xtime(_xtime(a0 ^ a2))
            v = _xtime(_xtime(a1 ^ a3))
            a0 ^= u
            a1 ^= v
            a2 ^= u
            a3 ^= v
            t = a0 ^ a1 ^ a2 ^ a3
            s[c] = a0 ^ t ^ _xtime(a0 ^ a1)
            s[c + 1] = a1 ^ t ^ _xtime(a1 ^ a2)
            s[c + 2] = a2 ^ t ^ _xtime(a2 ^ a3)
            s[c + 3] = a3 ^ t ^ _xtime(a3 ^ a0)
    s = [
        _AES_INV_SBOX[s[0]], _AES_INV_SBOX[s[13]], _AES_INV_SBOX[s[10]], _AES_INV_SBOX[s[7]],
        _AES_INV_SBOX[s[4]], _AES_INV_SBOX[s[1]], _AES_INV_SBOX[s[14]], _AES_INV_SBOX[s[11]],
        _AES_INV_SBOX[s[8]], _AES_INV_SBOX[s[5]], _AES_INV_SBOX[s[2]], _AES_INV_SBOX[s[15]],
        _AES_INV_SBOX[s[12]], _AES_INV_SBOX[s[9]], _AES_INV_SBOX[s[6]], _AES_INV_SBOX[s[3]],
    ]
    rk = rkeys[0]
    return bytes(s[i] ^ rk[i] for i in range(16))


def _aes_cbc_encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    pad = 16 - (len(data) % 16)
    padded = data + bytes([pad]) * pad
    if _CryptoCipher is not None:
        enc = _CryptoCipher(_crypto_alg.AES(key), _crypto_modes.CBC(iv)).encryptor()
        return enc.update(padded) + enc.finalize()
    rkeys = _aes128_expand_key(key)
    out = bytearray()
    prev = iv
    for off in range(0, len(padded), 16):
        xored = bytes(padded[off + i] ^ prev[i] for i in range(16))
        prev = _aes128_encrypt_block(xored, rkeys)
        out.extend(prev)
    return bytes(out)


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    if not data:
        return b""
    if _CryptoCipher is not None:
        dec = _CryptoCipher(_crypto_alg.AES(key), _crypto_modes.CBC(iv)).decryptor()
        out = dec.update(data) + dec.finalize()
    else:
        rkeys = _aes128_expand_key(key)
        buf = bytearray()
        prev = iv
        for off in range(0, len(data), 16):
            blk = data[off : off + 16]
            dec_blk = _aes128_decrypt_block(blk, rkeys)
            buf.extend(dec_blk[i] ^ prev[i] for i in range(16))
            prev = blk
        out = bytes(buf)
    pad_len = out[-1]
    if 1 <= pad_len <= 16 and out[-pad_len:] == bytes([pad_len]) * pad_len:
        return out[:-pad_len]
    return out


# ───────────────────────── Fanqie Web PUA Font Map (362 chars) ─────────────────────────

FONT_MAP: dict[int, str] = {
    0xE3E8: "D", 0xE3E9: "在", 0xE3EA: "主", 0xE3EB: "特", 0xE3EC: "家", 0xE3ED: "军",
    0xE3EE: "然", 0xE3EF: "表", 0xE3F0: "场", 0xE3F1: "4", 0xE3F2: "要", 0xE3F3: "只",
    0xE3F4: "v", 0xE3F5: "和", 0xE3F7: "6", 0xE3F8: "别", 0xE3F9: "还", 0xE3FA: "g",
    0xE3FB: "现", 0xE3FC: "儿", 0xE3FD: "岁", 0xE400: "此", 0xE401: "象", 0xE402: "月",
    0xE403: "3", 0xE404: "出", 0xE405: "战", 0xE406: "工", 0xE407: "相", 0xE408: "o",
    0xE409: "男", 0xE40A: "直", 0xE40B: "失", 0xE40C: "世", 0xE40D: "F", 0xE40E: "都",
    0xE40F: "平", 0xE410: "文", 0xE411: "什", 0xE412: "V", 0xE413: "0", 0xE414: "将",
    0xE415: "真", 0xE416: "T", 0xE417: "那", 0xE418: "当", 0xE41A: "会", 0xE41B: "立",
    0xE41C: "些", 0xE41D: "u", 0xE41E: "是", 0xE41F: "十", 0xE420: "张", 0xE421: "学",
    0xE422: "气", 0xE423: "大", 0xE424: "爱", 0xE425: "两", 0xE426: "命", 0xE427: "全",
    0xE428: "后", 0xE429: "东", 0xE42A: "性", 0xE42B: "通", 0xE42C: "被", 0xE42D: "1",
    0xE42E: "它", 0xE42F: "乐", 0xE430: "接", 0xE431: "而", 0xE432: "感", 0xE433: "车",
    0xE434: "山", 0xE435: "公", 0xE436: "了", 0xE437: "常", 0xE438: "以", 0xE439: "何",
    0xE43A: "可", 0xE43B: "话", 0xE43C: "先", 0xE43D: "p", 0xE43E: "i", 0xE43F: "叫",
    0xE440: "轻", 0xE441: "M", 0xE442: "士", 0xE443: "w", 0xE444: "着", 0xE445: "变",
    0xE446: "尔", 0xE447: "快", 0xE448: "l", 0xE449: "个", 0xE44A: "说", 0xE44B: "少",
    0xE44C: "色", 0xE44D: "里", 0xE44E: "安", 0xE44F: "花", 0xE450: "远", 0xE451: "7",
    0xE452: "难", 0xE453: "师", 0xE454: "放", 0xE455: "t", 0xE456: "报", 0xE457: "认",
    0xE458: "面", 0xE459: "道", 0xE45A: "S", 0xE45C: "克", 0xE45D: "地", 0xE45E: "度",
    0xE45F: "I", 0xE460: "好", 0xE461: "机", 0xE462: "U", 0xE463: "民", 0xE464: "写",
    0xE465: "把", 0xE466: "万", 0xE467: "同", 0xE468: "水", 0xE469: "新", 0xE46A: "没",
    0xE46B: "书", 0xE46C: "电", 0xE46D: "吃", 0xE46E: "像", 0xE46F: "斯", 0xE470: "5",
    0xE471: "为", 0xE472: "y", 0xE473: "白", 0xE474: "几", 0xE475: "日", 0xE476: "教",
    0xE477: "看", 0xE478: "但", 0xE479: "第", 0xE47A: "加", 0xE47B: "候", 0xE47C: "作",
    0xE47D: "上", 0xE47E: "拉", 0xE47F: "住", 0xE480: "有", 0xE481: "法", 0xE482: "r",
    0xE483: "事", 0xE484: "应", 0xE485: "位", 0xE486: "利", 0xE487: "你", 0xE488: "声",
    0xE489: "身", 0xE48A: "国", 0xE48B: "问", 0xE48C: "马", 0xE48D: "女", 0xE48E: "他",
    0xE48F: "Y", 0xE490: "比", 0xE491: "父", 0xE492: "x", 0xE493: "A", 0xE494: "H",
    0xE495: "N", 0xE496: "s", 0xE497: "X", 0xE498: "边", 0xE499: "美", 0xE49A: "对",
    0xE49B: "所", 0xE49C: "金", 0xE49D: "活", 0xE49E: "回", 0xE49F: "意", 0xE4A0: "到",
    0xE4A1: "z", 0xE4A2: "从", 0xE4A3: "j", 0xE4A4: "知", 0xE4A5: "又", 0xE4A6: "内",
    0xE4A7: "因", 0xE4A8: "点", 0xE4A9: "Q", 0xE4AA: "三", 0xE4AB: "定", 0xE4AC: "8",
    0xE4AD: "R", 0xE4AE: "b", 0xE4AF: "正", 0xE4B0: "或", 0xE4B1: "夫", 0xE4B2: "向",
    0xE4B3: "德", 0xE4B4: "听", 0xE4B5: "更", 0xE4B7: "得", 0xE4B8: "告", 0xE4B9: "并",
    0xE4BA: "本", 0xE4BB: "q", 0xE4BC: "过", 0xE4BD: "记", 0xE4BE: "L", 0xE4BF: "让",
    0xE4C0: "打", 0xE4C1: "f", 0xE4C2: "人", 0xE4C3: "就", 0xE4C4: "者", 0xE4C5: "去",
    0xE4C6: "原", 0xE4C7: "满", 0xE4C8: "体", 0xE4C9: "做", 0xE4CA: "经", 0xE4CB: "K",
    0xE4CC: "走", 0xE4CD: "如", 0xE4CE: "孩", 0xE4CF: "c", 0xE4D0: "G", 0xE4D1: "给",
    0xE4D2: "使", 0xE4D3: "物", 0xE4D5: "最", 0xE4D6: "笑", 0xE4D7: "部", 0xE4D9: "员",
    0xE4DA: "等", 0xE4DB: "受", 0xE4DC: "k", 0xE4DD: "行", 0xE4DE: "一", 0xE4DF: "条",
    0xE4E0: "果", 0xE4E1: "动", 0xE4E2: "光", 0xE4E3: "门", 0xE4E4: "头", 0xE4E5: "见",
    0xE4E6: "往", 0xE4E7: "自", 0xE4E8: "解", 0xE4E9: "成", 0xE4EA: "处", 0xE4EB: "天",
    0xE4EC: "能", 0xE4ED: "于", 0xE4EE: "名", 0xE4EF: "其", 0xE4F0: "发", 0xE4F1: "总",
    0xE4F2: "母", 0xE4F3: "的", 0xE4F4: "死", 0xE4F5: "手", 0xE4F6: "入", 0xE4F7: "路",
    0xE4F8: "进", 0xE4F9: "心", 0xE4FA: "来", 0xE4FB: "h", 0xE4FC: "时", 0xE4FD: "力",
    0xE4FE: "多", 0xE4FF: "开", 0xE500: "已", 0xE501: "许", 0xE502: "d", 0xE503: "至",
    0xE504: "由", 0xE505: "很", 0xE506: "界", 0xE507: "n", 0xE508: "小", 0xE509: "与",
    0xE50A: "Z", 0xE50B: "想", 0xE50C: "代", 0xE50D: "么", 0xE50E: "分", 0xE50F: "生",
    0xE510: "口", 0xE511: "再", 0xE512: "妈", 0xE513: "望", 0xE514: "次", 0xE515: "西",
    0xE516: "风", 0xE517: "种", 0xE518: "带", 0xE519: "J", 0xE51B: "实", 0xE51C: "情",
    0xE51D: "才", 0xE51E: "这", 0xE520: "E", 0xE521: "我", 0xE522: "神", 0xE523: "格",
    0xE524: "长", 0xE525: "觉", 0xE526: "间", 0xE527: "年", 0xE528: "眼", 0xE529: "无",
    0xE52A: "不", 0xE52B: "亲", 0xE52C: "关", 0xE52D: "结", 0xE52E: "O", 0xE52F: "友",
    0xE530: "信", 0xE531: "下", 0xE532: "却", 0xE533: "重", 0xE534: "己", 0xE535: "老",
    0xE536: "2", 0xE537: "音", 0xE538: "字", 0xE539: "m", 0xE53A: "呢", 0xE53B: "明",
    0xE53C: "之", 0xE53D: "前", 0xE53E: "高", 0xE53F: "P", 0xE540: "B", 0xE541: "目",
    0xE542: "太", 0xE543: "e", 0xE544: "9", 0xE545: "起", 0xE546: "棱", 0xE547: "她",
    0xE548: "也", 0xE549: "W", 0xE54A: "用", 0xE54B: "方", 0xE54C: "子", 0xE54D: "英",
    0xE54E: "每", 0xE54F: "理", 0xE550: "便", 0xE551: "四", 0xE552: "数", 0xE553: "期",
    0xE554: "中", 0xE555: "C", 0xE556: "外", 0xE557: "样", 0xE558: "a", 0xE559: "海",
    0xE55A: "们", 0xE55B: "任",
}
_PUA_RE = re.compile(r"[\uE000-\uF8FF]")


def decrypt_pua_text(text: str) -> str:
    if not text or not _PUA_RE.search(text):
        return text
    return "".join(FONT_MAP.get(ord(ch), ch) for ch in text)


# ───────────────────────── Fanqie Official APP Gateway Signer & Client ─────────────────────────

_MASK64 = (1 << 64) - 1
_AID = "1967"
_LICENSE_ID = "1611921764"
_SDK_VERSION = "v04.04.05-ov-android"
_SDK_VERSION_INT = 134744640
_CALL_TYPE = 738
_SIGN_KEY = bytes.fromhex("ac1adaae95a7af94a5114ab3b3a97dd80050aa0a39314c40528caec95256c28c")
_SHARED_KEY = bytes([172, 37, 198, 125, 221, 143, 56, 193, 179, 122, 35, 72, 130, 142, 34, 46])
_FIXED_STRING = base64.b64decode(
    "TdTC5rgxYgkOUrPHpnM7pByyRiuCmrWKGWs521cXdST0m69/COjWjSanLjfBqVovHwwlGJku8pSXMrYqOKrdWA=="
)
_LOW_RAND = bytes([0xF2, 0x81])
_HIGH_RAND = bytes([0x61, 0x6F])
_XOR_PREFIX = bytes([0xF2, 0xF7, 0xFC, 0xFF, 0xF2, 0xF7, 0xFC, 0xFF])
_ARGUS_HEADER = bytes([0xA6, 0x6E, 0xAD, 0x9F, 0x77, 0x01, 0xD0, 0x0C, 0x18])
_APP_BASE = "https://reading.snssdk.com/reading"
_APP_UA = "com.dragon.read"
_REGISTER_URL = "https://i.snssdk.com/service/2/device_register/?tt_data=a"

_ANDROID_VERSIONS = [("9", 29), ("10", 30), ("11", 31), ("12", 32), ("13", 33), ("14", 34)]
_DEVICE_MODELS = [
    "RMX1931", "MI8", "Honor10", "P30", "V1921A", "Redmi Note 7", "Redmi K20 Pro",
    "MI 9", "Mi 10 Pro", "SM-G9750", "Pixel 6", "HD1910", "M2011K2C", "LIO-AN00",
]
_DEVICE_BRANDS = ["realme", "Xiaomi", "Huawei", "OPPO", "vivo", "samsung", "OnePlus", "Redmi", "HONOR"]
_HEX_LOW = "0123456789abcdef"


def _rotl32(x: int, n: int) -> int:
    n &= 31
    return ((x << n) | (x >> (32 - n))) & 0xFFFFFFFF


def _sm3(data: bytes) -> bytes:
    """SM3 cryptographic hash (GB/T 32905-2016)."""
    bit_len = len(data) * 8
    padded = bytearray(data) + b"\x80"
    while len(padded) % 64 != 56:
        padded += b"\x00"
    padded += bit_len.to_bytes(8, "big")

    state = [
        0x7380166F, 0x4914B2B9, 0x172442D7, 0xDA8A0600,
        0xA96F30BC, 0x163138AA, 0xE38DEE4D, 0xB0FB0E4E,
    ]
    for off in range(0, len(padded), 64):
        block = padded[off : off + 64]
        w = [int.from_bytes(block[i * 4 : i * 4 + 4], "big") for i in range(16)]
        for i in range(16, 68):
            x = w[i - 16] ^ w[i - 9] ^ _rotl32(w[i - 3], 15)
            p1 = (x ^ _rotl32(x, 15) ^ _rotl32(x, 23)) & 0xFFFFFFFF
            w.append(p1 ^ _rotl32(w[i - 13], 7) ^ w[i - 6])
        w1 = [w[i] ^ w[i + 4] for i in range(64)]

        a, b, c, d, e, f, g, h = state
        for i in range(64):
            t = 0x79CC4519 if i <= 15 else 0x7A879D8A
            ss1 = _rotl32((_rotl32(a, 12) + e + _rotl32(t, i)) & 0xFFFFFFFF, 7)
            ss2 = ss1 ^ _rotl32(a, 12)
            if i <= 15:
                ff, gg = a ^ b ^ c, e ^ f ^ g
            else:
                ff, gg = (a & b) | (a & c) | (b & c), (e & f) | (~e & g)
            tt1 = (ff + d + ss2 + w1[i]) & 0xFFFFFFFF
            tt2 = (gg + h + ss1 + w[i]) & 0xFFFFFFFF
            d, c, b, a = c, _rotl32(b, 9), a, tt1
            p0 = (tt2 ^ _rotl32(tt2, 9) ^ _rotl32(tt2, 17)) & 0xFFFFFFFF
            h, g, f, e = g, _rotl32(f, 19), e, p0
        state = [x ^ y for x, y in zip(state, (a, b, c, d, e, f, g, h))]
    return b"".join(x.to_bytes(4, "big") for x in state)


def _rol64(v: int, n: int) -> int:
    return ((v << n) | (v >> (64 - n))) & _MASK64


def _ror64(v: int, n: int) -> int:
    return ((v << (64 - n)) | (v >> n)) & _MASK64


def _simon_encrypt(pt: tuple[int, int], key: tuple[int, int, int, int]) -> tuple[int, int]:
    z4 = 0x3DC94C3A046D678B
    k = list(key)
    for i in range(4, 72):
        tmp = _ror64(k[i - 1], 3) ^ k[i - 3]
        tmp ^= _ror64(tmp, 1)
        bit = (z4 >> ((i - 4) % 62)) & 1
        k.append((~k[i - 4] & _MASK64) ^ tmp ^ bit ^ 3)
    x, y = pt[0] & _MASK64, pt[1] & _MASK64
    for i in range(72):
        tmp = y
        f = _rol64(y, 1) & _rol64(y, 8)
        y = (x ^ f ^ _rol64(y, 2) ^ k[i]) & _MASK64
        x = tmp
    return x, y


def _speck_encrypt(key: bytes, plaintext: bytes) -> bytes:
    pad = 16 - (len(plaintext) % 16)
    padded = plaintext + bytes([pad]) * pad
    ks = [int.from_bytes(key[0:8], "little")]
    ls = [int.from_bytes(key[i * 8 : (i + 1) * 8], "little") for i in range(1, len(key) // 8)]
    for x in range(33):
        rs_x = ((ls[x] << 56) | (ls[x] >> 8)) & _MASK64
        new_x = (x ^ ((rs_x + ks[x]) & _MASK64)) & _MASK64
        ls_y = ((ks[x] >> 61) | (ks[x] << 3)) & _MASK64
        ls.append(new_x)
        ks.append((new_x ^ ls_y) & _MASK64)
    out = bytearray()
    for i in range(0, len(padded), 16):
        y = int.from_bytes(padded[i : i + 8], "little")
        x = int.from_bytes(padded[i + 8 : i + 16], "little")
        for k in ks:
            x = (k ^ ((((x << 56) | (x >> 8)) & _MASK64) + y) & _MASK64) & _MASK64
            y = (x ^ (((y >> 61) | (y << 3)) & _MASK64)) & _MASK64
        out += y.to_bytes(8, "little") + x.to_bytes(8, "little")
    return bytes(out)


class _ProtobufWriter:
    def __init__(self) -> None:
        self.buf = bytearray()

    def _varint(self, value: int) -> "_ProtobufWriter":
        value &= 0xFFFFFFFFFFFFFFFF
        while value >= 0x80:
            self.buf.append((value & 0x7F) | 0x80)
            value >>= 7
        self.buf.append(value & 0x7F)
        return self

    def varint(self, field: int, value: int) -> "_ProtobufWriter":
        return self._varint((field << 3) | 0)._varint(value)

    def bytes_(self, field: int, data: bytes) -> "_ProtobufWriter":
        self._varint((field << 3) | 2)._varint(len(data))
        self.buf += data
        return self

    def string(self, field: int, value: str) -> "_ProtobufWriter":
        return self.bytes_(field, value.encode("utf-8"))

    def message(self, field: int, build) -> "_ProtobufWriter":
        sub = _ProtobufWriter()
        build(sub)
        return self.bytes_(field, bytes(sub.buf))


def _sign_app_request(url: str, body: bytes | None = None) -> dict[str, str]:
    raw_query = urlsplit(url).query
    xss_stub = hashlib.md5(body).hexdigest() if body else ""
    now_ms = int(time.time() * 1000)
    ts = now_ms // 1000

    params = dict(part.split("=", 1) for part in raw_query.split("&") if "=" in part)
    body_hash = _sm3(bytes(16) if not xss_stub else bytes.fromhex(xss_stub[:32]))[:6]
    query_hash = _sm3(raw_query.encode("utf-8") if raw_query else bytes(16))[:6]

    pb = _ProtobufWriter()
    pb.varint(1, 0x20200929 * 2)
    pb.varint(2, 2)
    pb.varint(3, random.getrandbits(31))
    pb.string(4, _AID)
    pb.string(5, params.get("device_id", ""))
    pb.string(6, _LICENSE_ID)
    pb.string(7, params.get("version_name", ""))
    pb.string(8, _SDK_VERSION)
    pb.varint(9, _SDK_VERSION_INT)
    pb.bytes_(10, bytes(8))
    pb.varint(11, 0)
    pb.varint(12, ts * 2)
    pb.bytes_(13, body_hash)
    pb.bytes_(14, query_hash)
    pb.message(15, lambda sub: (sub.varint(1, 1), sub.varint(2, 1), sub.varint(3, 1), sub.varint(7, 3348294860)))
    pb.string(16, "")
    pb.string(20, "none")
    pb.varint(21, _CALL_TYPE)
    pb.message(23, lambda sub: (sub.string(1, "NX551J"), sub.varint(2, 8196), sub.varint(4, 2162219008)))
    pb.varint(25, 2)

    protobuf = bytes(pb.buf)
    pad = 16 - (len(protobuf) % 16)
    protobuf += bytes([pad]) * pad

    digest = _sm3(_SIGN_KEY + _LOW_RAND + _HIGH_RAND + _SIGN_KEY)
    skey = tuple(int.from_bytes(digest[i * 8 : (i + 1) * 8], "little") for i in range(4))
    encrypted = bytearray()
    for off in range(0, len(protobuf), 16):
        lo = int.from_bytes(protobuf[off : off + 8], "little")
        hi = int.from_bytes(protobuf[off + 8 : off + 16], "little")
        elo, ehi = _simon_encrypt((lo, hi), skey)
        encrypted += elo.to_bytes(8, "little") + ehi.to_bytes(8, "little")

    data = bytearray(_XOR_PREFIX + bytes(encrypted))
    for i in range(8, len(data)):
        data[i] ^= data[i % 8]
    data.reverse()

    pt = _ARGUS_HEADER + bytes(data) + _HIGH_RAND
    ct = _aes_cbc_encrypt(hashlib.md5(_SIGN_KEY[:16]).digest(), hashlib.md5(_SIGN_KEY[16:]).digest(), pt)
    x_argus = base64.b64encode(_LOW_RAND + ct).decode()

    rnd4 = os.urandom(4)
    l_key = hashlib.md5(rnd4 + _AID.encode()).hexdigest().encode()
    x_ladon = base64.b64encode(rnd4 + _speck_encrypt(l_key, f"{ts}-{_LICENSE_ID}-{_AID}".encode())).decode()

    headers = {
        "x-argus": x_argus,
        "x-ladon": x_ladon,
        "x-khronos": str(ts),
        "x-ss-req-ticket": str(now_ms),
    }
    if body:
        headers["X-SS-STUB"] = xss_stub
    return headers


def _tt_encrypt(data: bytes) -> bytes:
    rnd = os.urandom(32)
    hv = hashlib.sha512(hashlib.sha512(rnd).digest() + _FIXED_STRING).digest()
    compressed = gzip.compress(data, mtime=0)
    enc = _aes_cbc_encrypt(hv[:16], hv[16:32], hashlib.sha512(compressed).digest() + compressed)
    return bytes([116, 99, 5, 16, 0, 0]) + rnd + enc


def _rand_hex(k: int) -> str:
    return "".join(_HEX_LOW[b % 16] for b in os.urandom(k))


def _rand_uuid() -> str:
    b = bytearray(os.urandom(16))
    b[6] = (b[6] & 0x0F) | 0x40
    b[8] = (b[8] & 0x3F) | 0x80
    h = b.hex()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def _build_device_register_body() -> dict:
    os_version, os_api = random.choice(_ANDROID_VERSIONS)
    brand = random.choice(_DEVICE_BRANDS)
    gen_time = int(time.time() * 1000)
    rom_ver = (
        f"coloros__{_rand_hex(4).upper()}.{random.randrange(1_000_000):06d}"
        f".{random.randrange(100_000_000):08d} release-keys"
    )
    ipv6 = lambda: f"fd{_rand_hex(2)}" + "".join(f":{random.randrange(1 << 16):04x}" for _ in range(7))
    return {
        "magic_tag": "ss_app_log",
        "header": {
            "display_name": "番茄免费小说", "aid": 1967, "channel": "43536163a",
            "package": "com.dragon.read", "sdk_version": "3.7.0-rc.25-fanqie-xiaoshuo",
            "sdk_target_version": 29, "git_hash": "711d1a7", "density_dpi": 240,
            "display_density": "hdpi", "resolution": "720x1280", "language": "zh",
            "timezone": 8, "access": "wifi", "not_request_sender": 0,
            "carrier": "CHINA MOBILE", "mcc_mnc": "46000", "region": "CN",
            "tz_name": "Asia/Shanghai", "tz_offset": 28800, "sim_region": "cn",
            "sim_serial_number": [], "oaid_may_support": False, "device_platform": "android",
            "custom": {"host_bit": 32, "dragon_device_type": 0},
            "pre_installed_channel": "", "is_system_app": 0, "sdk_flavor": "china",
            "guest_mode": 0, "os": "Android", "os_version": os_version, "os_api": os_api,
            "device_model": random.choice(_DEVICE_MODELS), "device_brand": brand,
            "device_manufacturer": brand, "cpu_abi": "arm64-v8a",
            "release_build": _rand_hex(7), "cdid": _rand_uuid(),
            "sig_hash": "a4a27c2633195374c15651ffc3c4a497", "openudid": _rand_hex(20),
            "clientudid": _rand_uuid(), "req_id": _rand_uuid(),
            "rom": _rand_hex(14).upper(), "rom_version": rom_ver,
            "apk_first_install_time": gen_time - random.randrange(365) * 86_400_000,
            "ipv6_list": [
                {"type": "client_anpi", "value": "::1"},
                {"type": "client_anpi", "value": ipv6()},
                {"type": "client_anpi", "value": ipv6()},
            ],
        },
        "_gen_time": gen_time,
    }


class _FanqieAppGateway:
    """Official Fanqie APP gateway client (supports full/VIP/App-exclusive novels without login)."""

    def __init__(self, cache_file: Path, interval: float = 5.5, batch_size: int = 25):
        self.cache_file = cache_file
        self.interval = max(0.0, float(interval))
        self.batch_size = max(1, min(30, int(batch_size)))
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": _APP_UA, "Accept": "*/*"})
        self.device: dict | None = None
        self.key: bytes | None = None
        self.key_version: int | None = None
        self.devices_made = 0
        self._last_req = 0.0

    def _load_cache(self) -> bool:
        if not self.cache_file.is_file():
            return False
        try:
            data = json.loads(self.cache_file.read_text(encoding="utf-8"))
            dev = data.get("device") or {}
            if not dev.get("device_id") or not dev.get("install_id"):
                return False
            self.device = dev
            if data.get("key"):
                self.key = bytes.fromhex(data["key"])
                self.key_version = data.get("key_version")
            return True
        except Exception:
            return False

    def _save_cache(self) -> None:
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_file.with_suffix(".tmp")
            payload = {
                "device": self.device,
                "key": self.key.hex() if self.key else "",
                "key_version": self.key_version,
                "updated_at": int(time.time()),
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.cache_file)
        except OSError:
            pass

    def _build_query(self, extra: dict | None = None) -> str:
        dev = self.device or {}
        params = {
            "iid": dev.get("install_id", "0"),
            "device_id": dev.get("device_id", "0"),
            "ac": "wifi", "channel": "43536163a", "aid": _AID, "app_name": "novelapp",
            "version_code": "70132", "version_name": "7.0.1.32",
            "device_platform": "android", "os": "android", "ssmix": "a", "os_version": "10",
            "device_type": dev.get("device_type") or "P30",
            "device_brand": dev.get("device_brand") or "realme",
            "update_version_code": "70132", "manifest_version_code": "70132", "pv_player": "70132",
        }
        if extra:
            params.update(extra)
        # Keep commas unescaped in item_ids
        parts = [f"{k}={v}" if k == "item_ids" else urlencode({k: v}) for k, v in params.items()]
        return "&".join(parts)

    def _register_device(self) -> dict:
        body = _build_device_register_body()
        plain = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        resp = self.session.post(
            _REGISTER_URL,
            data=_tt_encrypt(plain),
            headers={"User-Agent": "okhttp/4.10.0", "Content-Type": "application/octet-stream; tt-data=a"},
            timeout=25,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not payload.get("device_id_str") or not payload.get("install_id_str"):
            raise RuntimeError("Fanqie APP device_register missing device_id / install_id")
        self.devices_made += 1
        return {
            "device_id": str(payload["device_id_str"]),
            "install_id": str(payload["install_id_str"]),
            "device_type": body["header"]["device_model"],
            "device_brand": body["header"]["device_brand"],
        }

    def _register_key(self) -> None:
        url = f"{_APP_BASE}/crypt/registerkey?{self._build_query()}"
        iv = "".join(
            random.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")
            for _ in range(16)
        ).encode("ascii")
        be = format(int(self.device["device_id"]), "x").zfill(32)
        rev_hex = "".join(be[i - 2 : i] for i in range(len(be), 0, -2))
        dev_bytes = bytes.fromhex(rev_hex)[:8]
        body = json.dumps(
            {"content": base64.b64encode(iv + _aes_cbc_encrypt(_SHARED_KEY, iv, dev_bytes)).decode("ascii")},
            separators=(",", ":"),
        ).encode("utf-8")
        headers = _sign_app_request(url, body)
        headers["Content-Type"] = "application/json; charset=utf-8"
        resp = self.session.post(url, data=body, headers=headers, timeout=25)
        resp.raise_for_status()
        data_obj = (resp.json() or {}).get("data") or {}
        if not data_obj.get("key"):
            raise RuntimeError("Fanqie APP registerkey missing key")
        raw = base64.b64decode(data_obj["key"])
        self.key = _aes_cbc_decrypt(_SHARED_KEY, raw[:16], raw[16:])
        self.key_version = data_obj.get("keyver")

    def ensure_ready(self) -> None:
        if self.device and self.key:
            return
        if not self.device and not self._load_cache():
            self.device = self._register_device()
        if not self.key:
            self._register_key()
        self._save_cache()

    def _recover_device(self) -> None:
        if self.devices_made >= 3:
            raise RuntimeError("Fanqie APP device rotation limit reached")
        self.device = self._register_device()
        self.key = None
        self._register_key()
        self._save_cache()

    def fetch_batch(self, item_ids: list[str], book_id: str) -> dict[str, tuple[str, str]]:
        """Fetch up to 30 chapters at once; returns {item_id: (raw_xhtml, api_title)}."""
        self.ensure_ready()
        wait = self.interval - (time.time() - self._last_req)
        if wait > 0:
            time.sleep(wait)

        for attempt in range(2):
            url = f"{_APP_BASE}/reader/batch_full/v?" + self._build_query({
                "item_ids": ",".join(item_ids),
                "book_id": book_id or "0",
                "novel_text_type": "1",
                "req_type": "1",
            })
            headers = _sign_app_request(url)
            resp = self.session.get(url, headers=headers, timeout=30)
            self._last_req = time.time()
            resp.raise_for_status()

            payload = resp.json() if resp.content else {}
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict) or not data:
                if attempt == 0:
                    time.sleep(3.0)
                    self._recover_device()
                    continue
                raise RuntimeError("Fanqie APP batch_full returned empty data")

            out: dict[str, tuple[str, str]] = {}
            invalid_count = 0
            for cid, item in data.items():
                if not isinstance(item, dict):
                    continue
                enc_content = item.get("content")
                if not enc_content or enc_content == "Invalid":
                    if enc_content == "Invalid":
                        invalid_count += 1
                    continue
                raw = base64.b64decode(enc_content)
                plain = _aes_cbc_decrypt(self.key, raw[:16], raw[16:])
                if item.get("compress_status") == 1:
                    plain = gzip.decompress(plain)
                xhtml = plain.decode("utf-8", errors="replace")
                ch_title = str(item.get("title") or item.get("origin_chapter_title") or "").strip()
                out[str(cid)] = (xhtml, ch_title)

            if not out and invalid_count > 0 and attempt == 0:
                self.key = None
                self._register_key()
                self._save_cache()
                continue
            return out
        return {}


# ───────────────────────── Content Parser (ported from parser.rs) ─────────────────────────

_RE_NEXT_DATA = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL)
_RE_INIT_STATE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;", re.DOTALL)
_RE_LD_JSON = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>\s*([\s\S]*?)\s*</script>')
_RE_LABEL_GREY = re.compile(r'<span[^>]*class="info-label-grey"[^>]*>([^<]+)</span>')
_RE_LABEL_YELLOW = re.compile(r'<span[^>]*class="info-label-yellow"[^>]*>([^<]+)</span>')

_RE_HEADER_SCRIPT_STYLE = re.compile(r"<(header|script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_RE_COMMENTS = re.compile(r"<!--.*?-->", re.DOTALL)
_RE_BODY = re.compile(r"<body[^>]*>(.*?)</body>", re.IGNORECASE | re.DOTALL)
_RE_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.IGNORECASE | re.DOTALL)
_RE_PARA = re.compile(r"<p(?:\s[^>]*)?>(.*?)</p>", re.IGNORECASE | re.DOTALL)
_RE_BLK = re.compile(r"<blk(?:\s[^>]*)?>(.*?)</blk>", re.IGNORECASE | re.DOTALL)
_RE_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_RE_TAGS = re.compile(r"<[^>]+>")
_RE_DECIMAL_ENT = re.compile(r"&#(\d+);")
_RE_HEX_ENT = re.compile(r"&#[xX]([0-9a-fA-F]+);")

_ALLOWED_SHORT_HOSTS = {
    "changdunovel.com", "www.changdunovel.com",
    "fanqienovel.com", "www.fanqienovel.com",
    "fqnovel.com", "www.fqnovel.com",
}


def _unescape_entities(text: str) -> str:
    """Multi-pass entity unescaping matching Tomato-Novel-Downloader parser.rs."""
    if "&" not in text:
        return text
    cur = text
    for _ in range(4):
        nxt = _RE_DECIMAL_ENT.sub(
            lambda m: chr(int(m.group(1))) if int(m.group(1)) <= 0x10FFFF else m.group(0),
            cur,
        )
        nxt = _RE_HEX_ENT.sub(
            lambda m: chr(int(m.group(1), 16)) if int(m.group(1), 16) <= 0x10FFFF else m.group(0),
            nxt,
        )
        nxt = (
            nxt.replace("&nbsp;", " ")
            .replace("&quot;", '"')
            .replace("&apos;", "'")
            .replace("&ldquo;", "\u201C")
            .replace("&rdquo;", "\u201D")
            .replace("&lsquo;", "\u2018")
            .replace("&rsquo;", "\u2019")
            .replace("&ndash;", "\u2013")
            .replace("&mdash;", "\u2014")
            .replace("&hellip;", "\u2026")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&amp;", "&")
        )
        if nxt == cur or "&" not in nxt:
            cur = nxt
            break
        cur = nxt
    return cur


def _norm_title_cmp(s: str) -> str:
    return re.sub(r"[\s\u3000：:，,。！!？?、]", "", s or "").lower()


def _clean_chapter_xhtml(raw_xhtml: str, fallback_title: str = "", decode_pua: bool = False) -> tuple[str, str]:
    """Convert raw Fanqie XHTML/HTML into (chapter_title, clean_<p>_html)."""
    if not raw_xhtml:
        return fallback_title, ""

    title = fallback_title or ""
    h1_m = _RE_H1.search(raw_xhtml)
    if h1_m:
        extracted_h1 = _unescape_entities(_RE_TAGS.sub("", h1_m.group(1))).strip()
        if decode_pua:
            extracted_h1 = decrypt_pua_text(extracted_h1)
        if extracted_h1:
            title = extracted_h1

    cleaned = _RE_HEADER_SCRIPT_STYLE.sub("", raw_xhtml)
    body_m = _RE_BODY.search(cleaned)
    if body_m:
        cleaned = body_m.group(1)
    cleaned = _RE_COMMENTS.sub("", cleaned)
    cleaned = _RE_H1.sub("", cleaned)

    raw_blocks = _RE_PARA.findall(cleaned)
    if not raw_blocks:
        raw_blocks = _RE_BLK.findall(cleaned)

    lines: list[str] = []
    if raw_blocks:
        for blk in raw_blocks:
            with_nl = _RE_BR.sub("\n", blk)
            plain = _unescape_entities(_RE_TAGS.sub("", with_nl))
            if decode_pua:
                plain = decrypt_pua_text(plain)
            for subline in plain.splitlines():
                t = subline.replace("\u200b", "").replace("\ufeff", "").strip(" \t\r\u3000")
                if t:
                    lines.append(t)
    else:
        with_nl = _RE_BR.sub("\n", cleaned)
        plain = _unescape_entities(_RE_TAGS.sub("", with_nl))
        if decode_pua:
            plain = decrypt_pua_text(plain)
        for subline in plain.splitlines():
            t = subline.replace("\u200b", "").replace("\ufeff", "").strip(" \t\r\u3000")
            if t:
                lines.append(t)

    # Remove duplicated leading chapter title line (matching parser.rs lines 147-160)
    norm_t = _norm_title_cmp(title)
    while lines and norm_t and _norm_title_cmp(lines[0]) == norm_t:
        lines.pop(0)

    html_out = "\n".join(f"<p>{html_lib.escape(ln)}</p>" for ln in lines)
    return title, html_out


# ───────────────────────── Main Extension Class ─────────────────────────


class FanqieNovelExtension(BaseExtension):

    WEB_UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    MOBILE_UA = (
        "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
    )
    MAX_CACHED_CHAPTERS = 400

    def __init__(self):
        cache_root = Path(tempfile.gettempdir()) / "tomato-novel-downloader"
        self._dir_cache_dir = cache_root / "dir_cache"
        interval = float(os.environ.get("FANQIE_APP_INTERVAL", "5.5") or "5.5")
        self._app_gateway = _FanqieAppGateway(cache_root / "fanqie_device.json", interval=interval, batch_size=25)
        self._app_disabled = os.environ.get("FANQIE_NO_APP_API", "").strip() == "1"

        self._last_dir_ts = 0.0
        self._dir_lock = threading.Lock()
        self._batch_lock = threading.Lock()

        # book_id -> ordered list of (item_id, title)
        self._book_chapters: dict[str, list[tuple[str, str]]] = {}
        # item_id -> (book_id, index_in_book)
        self._item_index: dict[str, tuple[str, int]] = {}
        # LRU cache of prefetched chapters: item_id -> (title, content_html)
        self._chapter_cache: OrderedDict[str, tuple[str, str]] = OrderedDict()
        # Landing page cache: book_id -> dict
        self._landing_cache: dict[str, dict] = {}

    @property
    def name(self) -> str:
        return "FanqieNovel"

    @property
    def site_url(self) -> str:
        return "https://fanqienovel.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["fanqienovel.com", "changdunovel.com", "fqnovel.com"]

    @property
    def icon(self) -> str:
        return "🍅"

    # ───────────────────────── URL & Book ID Resolution (book_id.rs) ─────────────────────────

    def _web_session(self, session=None) -> requests.Session:
        s = session or requests.Session()
        if hasattr(s, "headers") and hasattr(s.headers, "setdefault"):
            s.headers.setdefault("User-Agent", self.WEB_UA)
            s.headers.setdefault("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.8,vi;q=0.7")
        return s

    def _resolve_book_id(self, url_or_id: str, session=None) -> str:
        raw = (url_or_id or "").strip()
        if not raw:
            raise ValueError("URL hoặc mã truyện trống.")
        if raw.isdigit():
            return raw

        m_url = re.search(r"https?://\S+", raw)
        target = m_url.group(0) if m_url else raw

        m_qs = re.search(r"(?i)(?:book_id|bookId)=(\d+)", target)
        if m_qs:
            return m_qs.group(1)

        m_page = re.search(r"/page/(\d+)", target)
        if m_page:
            return m_page.group(1)

        # Short share link: https://changdunovel.com/t/<token>/
        parsed = urlparse(target)
        if (parsed.hostname or "").lower() in _ALLOWED_SHORT_HOSTS and re.match(r"^/t/[A-Za-z0-9_-]+/?$", parsed.path):
            s = self._web_session(session)
            resp = s.get(target, allow_redirects=True, timeout=15)
            return self._resolve_book_id(resp.url, s)

        # Reader chapter URL: https://fanqienovel.com/reader/<item_id>
        m_reader = re.search(r"/reader/(\d+)", target)
        if m_reader:
            item_id = m_reader.group(1)
            if item_id in self._item_index:
                return self._item_index[item_id][0]
            s = self._web_session(session)
            resp = s.get(f"https://fanqienovel.com/reader/{item_id}", timeout=20)
            resp.encoding = "utf-8"
            m_bid = (
                re.search(r'"bookId"\s*:\s*"(\d+)"', resp.text)
                or re.search(r'"book_id"\s*:\s*"(\d+)"', resp.text)
                or re.search(r"/page/(\d+)", resp.text)
            )
            if m_bid:
                return m_bid.group(1)

        raise ValueError(f"Không thể trích xuất book_id từ URL Fanqie: {url_or_id}")

    @staticmethod
    def _parse_reader_url(chapter_url: str) -> tuple[str, str]:
        """Return (item_id, book_id_or_empty) from a chapter URL."""
        m_item = re.search(r"/reader/(\d+)", chapter_url or "")
        item_id = m_item.group(1) if m_item else ""
        if not item_id and (chapter_url or "").strip().isdigit():
            item_id = chapter_url.strip()
        qs = parse_qs(urlparse(chapter_url or "").query)
        book_id = (qs.get("book_id") or qs.get("bookId") or [""])[0]
        return item_id, book_id

    # ───────────────────────── JSON Search Helpers (network.rs) ─────────────────────────

    @classmethod
    def _find_str(cls, val, keys: tuple[str, ...]) -> str:
        for k in keys:
            found = cls._walk_str(val, k)
            if found:
                return found
        return ""

    @classmethod
    def _walk_str(cls, val, key: str) -> str:
        if isinstance(val, dict):
            v = val.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
            for sub in val.values():
                res = cls._walk_str(sub, key)
                if res:
                    return res
        elif isinstance(val, list):
            for sub in val:
                res = cls._walk_str(sub, key)
                if res:
                    return res
        return ""

    @classmethod
    def _find_str_list(cls, val, keys: tuple[str, ...]) -> list[str]:
        for k in keys:
            found = cls._walk_str_list(val, k)
            if found:
                return found
        return []

    @classmethod
    def _walk_str_list(cls, val, key: str) -> list[str]:
        if isinstance(val, dict):
            v = val.get(key)
            if isinstance(v, list):
                out = [x.strip() for x in v if isinstance(x, str) and x.strip()]
                if out:
                    return out
            for sub in val.values():
                res = cls._walk_str_list(sub, key)
                if res:
                    return res
        elif isinstance(val, list):
            for sub in val:
                res = cls._walk_str_list(sub, key)
                if res:
                    return res
        return []

    @classmethod
    def _find_finished(cls, val) -> bool | None:
        mapping = (
            ("status", {1: True, 2: True, 0: False}),
            ("serial_status", {2: True, 1: False}),
            ("CreationStatus", {0: True, 1: False}),
            ("creation_status", {0: True, 1: False}),
            ("finish_status", {1: True, 2: True, 0: False}),
            ("is_finish", {1: True, 2: True, 0: False}),
        )
        for key, table in mapping:
            num = cls._walk_int(val, key)
            if num is not None and num in table:
                return table[num]
        return None

    @classmethod
    def _walk_int(cls, val, key: str) -> int | None:
        if isinstance(val, dict):
            if key in val:
                v = val[key]
                if isinstance(v, int) and not isinstance(v, bool):
                    return v
                if isinstance(v, str) and v.lstrip("-").isdigit():
                    return int(v)
            for sub in val.values():
                res = cls._walk_int(sub, key)
                if res is not None:
                    return res
        elif isinstance(val, list):
            for sub in val:
                res = cls._walk_int(sub, key)
                if res is not None:
                    return res
        return None

    # ───────────────────────── Book Metadata (network.rs + landing_page) ─────────────────────────

    @staticmethod
    def _parse_ld_json_cover(html: str) -> str:
        for m in _RE_LD_JSON.finditer(html or ""):
            try:
                obj = json.loads(m.group(1))
            except ValueError:
                continue
            items = obj if isinstance(obj, list) else [obj]
            for it in items:
                if not isinstance(it, dict):
                    continue
                for key in ("image", "images"):
                    val = it.get(key)
                    if isinstance(val, list) and val and isinstance(val[0], str):
                        u = val[0].strip()
                        if u.startswith(("http://", "https://")) and ".heic" not in u.lower():
                            return u
                    elif isinstance(val, str) and val.strip().startswith(("http://", "https://")):
                        if ".heic" not in val.lower():
                            return val.strip()
        return ""

    def _fetch_landing_data(self, book_id: str, session=None) -> dict:
        if book_id in self._landing_cache:
            return self._landing_cache[book_id]
        s = self._web_session(session)
        try:
            resp = s.get(
                "https://api.fqnovel.com/novel_ug/share/landing_page",
                params={
                    "aid": "1967",
                    "series_id": "0",
                    "performance_optimization": "1",
                    "share_type": "11",
                    "book_id": book_id,
                },
                headers={"User-Agent": self.MOBILE_UA, "Referer": "https://changdunovel.com/"},
                timeout=20,
            )
            if resp.status_code == 200:
                payload = resp.json()
                if payload.get("err_no") in (None, 0):
                    book_data = ((payload.get("data") or {}).get("book_data")) or {}
                    if isinstance(book_data, dict) and book_data:
                        self._landing_cache[book_id] = book_data
                        return book_data
        except Exception:
            pass
        return {}

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book_id = self._resolve_book_id(url, session)
        book_url = f"{self.site_url}/page/{book_id}"
        s = self._web_session(session)

        html = ""
        try:
            resp = s.get(
                book_url,
                headers={
                    "User-Agent": self.WEB_UA,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Encoding": "identity",
                },
                timeout=20,
            )
            if resp.status_code == 200:
                resp.encoding = "utf-8"
                html = resp.text
        except requests.RequestException:
            pass

        title = ""
        author = ""
        description = ""
        cover_url = ""
        genres: list[str] = []
        finished: bool | None = None

        if html:
            # Prefer yellow label in HTML (network.rs: finished_should_prefer_html_label_over_numeric_status)
            m_yellow = _RE_LABEL_YELLOW.search(html)
            if m_yellow:
                lbl = m_yellow.group(1).strip()
                if "未完结" in lbl or "连载" in lbl:
                    finished = False
                elif "完结" in lbl:
                    finished = True

            for m_grey in _RE_LABEL_GREY.finditer(html):
                tag = m_grey.group(1).strip()
                if tag and tag not in genres:
                    genres.append(tag)

            ld_cover = self._parse_ld_json_cover(html)

            # Parse __NEXT_DATA__ or window.__INITIAL_STATE__
            state_objs = []
            for rx in (_RE_NEXT_DATA, _RE_INIT_STATE):
                m_st = rx.search(html)
                if m_st:
                    try:
                        state_objs.append(json.loads(m_st.group(1).strip()))
                    except ValueError:
                        pass

            for st in state_objs:
                title = title or self._find_str(st, ("bookName", "book_name", "title", "name"))
                author = author or self._find_str(st, ("author", "authorName", "author_name"))
                description = description or self._find_str(st, ("abstract", "description", "intro", "introduce"))
                if not cover_url:
                    c = self._find_str(
                        st,
                        (
                            "detail_page_thumb_url", "thumb_url", "expand_thumb_url",
                            "cover_url", "horiz_thumb_url", "audio_thumb_url_hd",
                        ),
                    )
                    if not c:
                        uri = self._find_str(st, ("thumb_uri",))
                        if uri:
                            c = uri if uri.startswith("http") else f"https://p3-reading-sign.fqnovelpic.com/{uri}"
                    if c and ".heic" not in c.lower():
                        cover_url = c
                for g in self._find_str_list(st, ("tags", "tagNames", "tag_names")):
                    if g not in genres:
                        genres.append(g)
                if finished is None:
                    finished = self._find_finished(st)

            cover_url = ld_cover or cover_url

            # Soup fallback for direct HTML elements
            if not (title and author and description):
                soup = BeautifulSoup(html, "lxml")
                if not title:
                    h1 = soup.select_one(".info-name h1, h1")
                    if h1:
                        title = decrypt_pua_text(h1.get_text(" ", strip=True))
                if not author:
                    au = soup.select_one(".author-name-text, .author-name")
                    if au:
                        author = decrypt_pua_text(au.get_text(" ", strip=True))
                if not description:
                    ab = soup.select_one(".page-abstract-content, .abstract")
                    if ab:
                        description = decrypt_pua_text(ab.get_text("\n", strip=True))
                if not cover_url:
                    img = soup.select_one("img.book-cover-img, .page-header-info img")
                    if img and (img.get("src") or "").startswith("http"):
                        cover_url = img["src"]

        # Enrich / fallback via mobile share landing_page API (essential for APP-exclusive books)
        if not (title and author and description):
            ld = self._fetch_landing_data(book_id, s)
            if ld:
                title = title or str(ld.get("book_name") or ld.get("title") or "").strip()
                author = author or str(ld.get("author") or "").strip()
                description = description or str(ld.get("abstract") or ld.get("description") or "").strip()
                if not cover_url:
                    c = str(ld.get("thumb_url") or ld.get("expand_thumb_url") or "").strip()
                    if c.startswith("http"):
                        cover_url = c
                cat = str(ld.get("category") or "").strip()
                if cat and cat not in genres:
                    genres.insert(0, cat)
                if finished is None:
                    finished = self._find_finished(ld)

        status = "Hoàn thành" if finished is True else ("Đang ra" if finished is False else "")
        desc_html = "\n".join(
            f"<p>{html_lib.escape(line.strip())}</p>"
            for line in (description or "").splitlines()
            if line.strip()
        )

        return NovelInfo(
            title=title or "Không rõ",
            author=author or "Không rõ",
            cover_url=cover_url,
            description=desc_html,
            genres=genres,
            status=status,
            url=book_url,
        )

    # ───────────────────────── Chapter Directory (network.rs) ─────────────────────────

    @classmethod
    def _extract_chapter_array(cls, payload: dict) -> list[dict]:
        root = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        if not isinstance(root, dict):
            return []

        # 1) Flatten chapterListWithVolume (preferred on fanqienovel.com/api/reader/directory/detail)
        vols = root.get("chapterListWithVolume")
        if isinstance(vols, list):
            flat = [ch for vol in vols if isinstance(vol, list) for ch in vol if isinstance(ch, dict)]
            if flat:
                return flat

        # 2) Direct list keys
        for key in ("chapterList", "chapter_list", "chapters", "item_list", "items", "list"):
            arr = root.get(key)
            if isinstance(arr, list) and arr and isinstance(arr[0], dict):
                return arr

        inner = root.get("data")
        if isinstance(inner, dict):
            for key in ("list", "chapterList", "chapter_list", "items", "item_list", "chapters"):
                arr = inner.get(key)
                if isinstance(arr, list) and arr and isinstance(arr[0], dict):
                    return arr

        # 3) Recursive best-candidate chapter object array
        best: list[dict] = []

        def walk(node):
            nonlocal best
            if isinstance(node, list):
                dicts = [x for x in node if isinstance(x, dict)]
                if dicts and any(
                    any(k in d for k in ("itemId", "item_id", "chapterId", "chapter_id", "catalog_id"))
                    for d in dicts
                ):
                    if len(dicts) > len(best):
                        best = dicts
                for x in node:
                    walk(x)
            elif isinstance(node, dict):
                for x in node.values():
                    walk(x)

        walk(root)
        return best

    @staticmethod
    def _parse_chapter_obj(obj: dict) -> tuple[str, str] | None:
        cid = ""
        for k in ("itemId", "item_id", "chapterId", "chapter_id", "catalogId", "catalog_id", "id"):
            v = obj.get(k)
            if v is not None and str(v).strip().isdigit():
                cid = str(v).strip()
                break
        if not cid:
            return None
        title = ""
        for k in ("title", "chapter_title", "chapterTitle", "name", "chapter_name"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                title = v.strip()
                break
        return cid, (title or f"Chương {cid}")

    def _fetch_directory_items(self, book_id: str, session=None) -> list[tuple[str, str]]:
        if book_id in self._book_chapters and self._book_chapters[book_id]:
            return self._book_chapters[book_id]

        s = self._web_session(session)
        api_url = f"{self.site_url}/api/reader/directory/detail?bookId={book_id}"
        cache_path = self._dir_cache_dir / f"{book_id}.json"

        with self._dir_lock:
            gap = 0.8 - (time.time() - self._last_dir_ts)
            if gap > 0:
                time.sleep(gap)
            self._last_dir_ts = time.time()

        raw_data = None
        backoff = 0.6
        for attempt in range(1, 4):
            try:
                resp = s.get(
                    api_url,
                    headers={
                        "Accept": "application/json, text/plain, */*",
                        "Content-Type": "application/json",
                        "Accept-Encoding": "identity",
                        "User-Agent": self.WEB_UA,
                        "Referer": f"{self.site_url}/page/{book_id}",
                    },
                    timeout=20,
                )
                if resp.status_code == 403 and attempt == 1:
                    # Warm up cookies on book page then retry (network.rs lines 276-294)
                    try:
                        s.get(f"{self.site_url}/page/{book_id}", headers={"User-Agent": self.WEB_UA}, timeout=15)
                    except requests.RequestException:
                        pass
                    time.sleep(backoff)
                    backoff *= 2
                    continue

                resp.raise_for_status()
                raw_data = resp.json()
                arr = self._extract_chapter_array(raw_data)
                if arr:
                    try:
                        self._dir_cache_dir.mkdir(parents=True, exist_ok=True)
                        cache_path.write_text(json.dumps(raw_data, ensure_ascii=False), encoding="utf-8")
                    except OSError:
                        pass
                    break
            except Exception:
                if attempt < 3:
                    time.sleep(backoff)
                    backoff *= 2

        if not raw_data and cache_path.is_file():
            try:
                raw_data = json.loads(cache_path.read_text(encoding="utf-8"))
            except Exception:
                raw_data = None

        chapters: list[tuple[str, str]] = []
        seen: set[str] = set()
        if isinstance(raw_data, dict):
            for obj in self._extract_chapter_array(raw_data):
                parsed = self._parse_chapter_obj(obj)
                if parsed and parsed[0] not in seen:
                    seen.add(parsed[0])
                    chapters.append(parsed)

        # Fallback: parse chapter links from /page/{book_id} HTML
        if not chapters:
            resp = s.get(f"{self.site_url}/page/{book_id}", headers={"User-Agent": self.WEB_UA}, timeout=20)
            resp.raise_for_status()
            resp.encoding = "utf-8"
            soup = BeautifulSoup(resp.text, "lxml")
            for a in soup.select('a[href*="/reader/"]'):
                m = re.search(r"/reader/(\d+)", a.get("href") or "")
                if m and m.group(1) not in seen:
                    cid = m.group(1)
                    seen.add(cid)
                    t = decrypt_pua_text(a.get_text(" ", strip=True)) or f"Chương {len(chapters) + 1}"
                    chapters.append((cid, t))

        if chapters:
            self._book_chapters[book_id] = chapters
            for idx, (cid, _) in enumerate(chapters):
                self._item_index[cid] = (book_id, idx)
        return chapters

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book_id = self._resolve_book_id(url, session)
        chapters = self._fetch_directory_items(book_id, session)
        return [
            ChapterInfo(
                index=i + 1,
                title=title,
                url=f"{self.site_url}/reader/{cid}?book_id={book_id}",
            )
            for i, (cid, title) in enumerate(chapters)
        ]

    # ───────────────────────── Chapter Content (4-Channel Waterfall) ─────────────────────────

    def _put_cache(self, item_id: str, title: str, content_html: str) -> None:
        self._chapter_cache[item_id] = (title, content_html)
        self._chapter_cache.move_to_end(item_id)
        while len(self._chapter_cache) > self.MAX_CACHED_CHAPTERS:
            self._chapter_cache.popitem(last=False)

    @staticmethod
    def _configured_third_party_endpoints() -> list[str]:
        env_eps = os.environ.get("FANQIE_API_ENDPOINTS", "")
        out = [x.strip().rstrip("/") for x in re.split(r"[,;\s]+", env_eps) if x.strip()]
        if out:
            return out
        # Also honor Tomato-Novel-Downloader's config.yml if present in working directory
        cfg_file = Path("config.yml")
        if cfg_file.is_file():
            try:
                raw = cfg_file.read_text(encoding="utf-8")
                in_block = False
                for line in raw.splitlines():
                    s = line.strip()
                    if s.startswith("api_endpoints:"):
                        in_block = True
                        continue
                    if in_block:
                        if s.startswith("- "):
                            ep = s[2:].strip().strip("'\"").rstrip("/")
                            if ep.startswith("http"):
                                out.append(ep)
                        elif s and not s.startswith("#"):
                            break
            except OSError:
                pass
        return out

    def _try_third_party_batch(self, batch_ids: list[str], title_hints: dict[str, str]) -> dict[str, tuple[str, str]]:
        """Port of src/third_party/content_client.rs."""
        endpoints = self._configured_third_party_endpoints()
        if not endpoints:
            return {}
        joined = ",".join(batch_ids)
        for ep in endpoints:
            base = ep if "/reading/reader/batch_full" in ep else f"{ep}/reading/reader/batch_full/v"
            sep = "&" if "?" in base else "?"
            url = (
                f"{base}{sep}item_ids={joined}&update_version_code=0&aid=1967"
                "&key_register_ts=0&device_platform=android&iid=0&epub=0"
            )
            try:
                resp = requests.get(
                    url,
                    headers={
                        "User-Agent": self.WEB_UA,
                        "Accept": "application/json, text/plain, */*",
                        "Accept-Encoding": "identity",
                    },
                    timeout=25,
                )
                if resp.status_code != 200:
                    continue
                payload = resp.json()
                data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
                if not isinstance(data, dict):
                    continue
                parsed_out: dict[str, tuple[str, str]] = {}
                for cid, info in data.items():
                    if not isinstance(info, dict):
                        continue
                    raw_c = str(info.get("content") or "")
                    if not raw_c.strip():
                        continue
                    api_t = str(
                        info.get("title") or info.get("origin_chapter_title") or title_hints.get(str(cid), "")
                    ).strip()
                    ch_t, ch_html = _clean_chapter_xhtml(raw_c, fallback_title=api_t, decode_pua=False)
                    if ch_html:
                        parsed_out[str(cid)] = (ch_t, ch_html)
                if parsed_out:
                    return parsed_out
            except Exception:
                continue
        return {}

    def _fetch_web_reader_chapter(self, item_id: str, fallback_title: str = "", session=None) -> ChapterContent:
        """Fallback channel: PC web /reader/{item_id} + 362-char PUA FONT_MAP decryptor."""
        s = self._web_session(session)
        url = f"{self.site_url}/reader/{item_id}"
        headers = {
            "User-Agent": self.WEB_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "identity",
        }
        cookie = os.environ.get("FANQIE_COOKIE", "").strip()
        if cookie:
            headers["Cookie"] = cookie

        resp = s.get(url, headers=headers, timeout=20)
        if resp.status_code == 404:
            raise PermissionError("Chương này chỉ mở trên APP Fanqie (không khả dụng trên giao diện web).")
        resp.raise_for_status()
        resp.encoding = "utf-8"
        page_html = resp.text

        # Extract title from reader state or <h1>
        title = fallback_title
        if not title:
            m_t = re.search(r'"title"\s*:\s*"([^"]+)"', page_html)
            if m_t:
                try:
                    title = decrypt_pua_text(json.loads(f'"{m_t.group(1)}"'))
                except ValueError:
                    title = decrypt_pua_text(m_t.group(1))
        if not title:
            soup_h = BeautifulSoup(page_html, "lxml")
            h1 = soup_h.select_one("h1.muye-reader-title, .muye-reader-box h1, h1")
            if h1:
                title = decrypt_pua_text(h1.get_text(" ", strip=True))

        # Locate muye-reader-content
        idx = page_html.find("muye-reader-content noselect")
        if idx < 0:
            idx = page_html.find("muye-reader-content")

        segment = ""
        if idx >= 0:
            gt = page_html.find(">", idx)
            if gt >= 0:
                sub = page_html[gt + 1 : gt + 600_000]
                end = sub.find("</div></div>")
                segment = sub[: end + len("</div>")] if end >= 0 else sub
        if not segment:
            # Also check JSON "content" inside __INITIAL_STATE__ on reader page
            m_c = re.search(r'"content"\s*:\s*"((?:[^"\\]|\\.)*)"', page_html)
            if m_c:
                try:
                    segment = json.loads(f'"{m_c.group(1)}"')
                except ValueError:
                    segment = ""

        ch_title, content_html = _clean_chapter_xhtml(segment, fallback_title=title, decode_pua=True)

        is_paywall = any(
            marker in page_html
            for marker in ("muye-to-vip", "扫码下载APP", "扫码下载番茄小说", "会员登录后")
        )
        if is_paywall and len(re.sub(r"<[^>]+>", "", content_html)) < 120:
            raise PermissionError(
                "Chương VIP/giới hạn trên web (cổng APP tạm thời bị giới hạn tốc độ, hãy thử lại sau ít giây)."
            )

        return ChapterContent(title=ch_title, content_html=content_html)

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        item_id, book_id = self._parse_reader_url(chapter_url)
        if not item_id:
            raise ValueError(f"Không tìm thấy item_id chương từ URL: {chapter_url}")

        if not book_id and item_id in self._item_index:
            book_id = self._item_index[item_id][0]

        with self._batch_lock:
            if item_id in self._chapter_cache:
                self._chapter_cache.move_to_end(item_id)
                t, h = self._chapter_cache[item_id]
                return ChapterContent(title=t, content_html=h)

            # Build 25-chapter prefetch batch if book directory is known (or load directory once)
            if book_id and book_id not in self._book_chapters:
                try:
                    self._fetch_directory_items(book_id, session)
                except Exception:
                    pass

            batch_ids = [item_id]
            title_hints: dict[str, str] = {}
            if book_id and book_id in self._book_chapters:
                toc = self._book_chapters[book_id]
                title_hints = dict(toc)
                start_idx = self._item_index.get(item_id, (book_id, -1))[1]
                if start_idx >= 0:
                    window = [
                        cid for cid, _ in toc[start_idx : start_idx + 25]
                        if cid not in self._chapter_cache
                    ]
                    if window:
                        batch_ids = window

            # Channel 1: Configured Third-Party API endpoints (Tomato-Novel-Downloader compatible)
            tp_got = self._try_third_party_batch(batch_ids, title_hints)
            for cid, (ch_t, ch_html) in tp_got.items():
                self._put_cache(cid, ch_t, ch_html)
            if item_id in self._chapter_cache:
                t, h = self._chapter_cache[item_id]
                return ChapterContent(title=t, content_html=h)

            # Channel 2: Official Fanqie APP Gateway (full book + VIP/App-exclusive without login)
            if not self._app_disabled:
                try:
                    app_got = self._app_gateway.fetch_batch(batch_ids, book_id)
                    for cid, (raw_xhtml, api_t) in app_got.items():
                        hint_t = api_t or title_hints.get(cid, "")
                        ch_t, ch_html = _clean_chapter_xhtml(raw_xhtml, fallback_title=hint_t, decode_pua=False)
                        if ch_html:
                            self._put_cache(cid, ch_t, ch_html)
                    if item_id in self._chapter_cache:
                        t, h = self._chapter_cache[item_id]
                        return ChapterContent(title=t, content_html=h)
                except Exception:
                    pass

        # Channel 3: Share landing_page plaintext chapters (first 10 chapters)
        hint_title = self._book_chapters.get(book_id, [])
        fallback_title = dict(hint_title).get(item_id, "") if hint_title else ""
        if book_id:
            ld = self._fetch_landing_data(book_id, session)
            first_chaps = ld.get("first_chapters_content")
            if isinstance(first_chaps, dict) and item_id in first_chaps:
                raw_txt = str(first_chaps[item_id] or "")
                ch_t, ch_html = _clean_chapter_xhtml(raw_txt, fallback_title=fallback_title, decode_pua=False)
                if ch_html:
                    return ChapterContent(title=ch_t, content_html=ch_html)

        # Channel 4: Web PC reader (/reader/{item_id}) + 362-char PUA font decryptor
        return self._fetch_web_reader_chapter(item_id, fallback_title=fallback_title, session=session)

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        """Fanqie uses 19-digit item_ids rather than sequential chapter URLs."""
        return base_url