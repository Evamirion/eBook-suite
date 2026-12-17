from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

# Các chữ Hán hư từ / đại từ / số từ / động từ phổ biến đứng ngay trước hậu tố dễ gây bắt nhầm cụm <ne>
DEFAULT_STOP_CHARS: set[str] = set(
    "的了着过是在有和与及把被让给向往从到于对为以而则却虽但并或且之乎者也啊呢吧吗呀哦哇哈嗯唉咦呸哟喂"
    "我你他她它们咱您谁什啥哪怎几多少每各某该此其这那"
    "一二三四五六七八九十百千万亿两半第"
    "不没无非未别勿莫甭"
    "很太更最极挺真蛮颇较越"
    "就才都又再还仍已曾将要会能可敢肯愿得"
    "上下前后左右里外内间旁"
    "个只条张件本把块片双副套群批些种类次趟回遍下顿阵声口句"
)

# Các hư từ / trợ từ / đại từ thuần túy dùng để ngắt câu khi dò từ lặp bất quy tắc (không chứa chữ hay dùng đặt tên như 云, 风, 月, 星, 天, 海, 山, 林, 玉, 剑...)
IRREGULAR_BOUNDARY_CHARS: set[str] = set(
    "的了着过是在有和与及把被让给向往从到于对为以而则却虽但并或且之乎者也啊呢吧吗呀哦哇哈嗯唉咦呸哟喂"
    "我你他她它们咱您谁什啥哪怎几每各某该此这那"
    "一二三四五六七八九十百千万亿两半第"
    "不没无非未别勿莫甭"
    "很太更最极挺真蛮颇较越"
    "就才都又再还仍已曾将要会能可敢肯愿得"
    "个只条张件本把块片双副套群批些种类次趟回遍顿"
)

# Các động từ / từ nối đơn âm tiết hay dính vào sau tên nhân vật 3 chữ tạo thành cụm 4 chữ nhiễu (VD: 楚牧云推, 楚牧云坐, 楚牧云说)
IRREGULAR_TRAILING_ACTION_CHARS: set[str] = set(
    "说道路喊叫问笑哭看望盯瞪听闻想思知觉感走跑跳飞站坐躺卧来去进出回上下起落推拉抓拿握抱打杀斩刺轰"
    "点摇挥摆抬低转伸缩睁闭咬吃喝穿戴拿放给送接收买开关闭"
)

SINGLE_CHAR_SUFFIXES: set[str] = {
    "上", "下", "中", "内", "外", "前", "后", "里",
    "伯", "叔", "兄", "弟", "姐", "妹", "哥", "嫂", "姑", "婶", "母", "父", "爹", "娘", "爷", "奶",
    "城", "县", "省", "州", "郡", "国", "村", "镇", "乡", "山", "峰", "谷", "海", "江", "河", "湖", "岛",
    "宗", "派", "门", "帮", "会", "堂", "殿", "宫", "阁", "楼", "院", "府", "家", "族", "团", "队", "军",
    "王", "皇", "帝", "君", "公", "侯", "相", "将", "帅", "神", "仙", "魔", "妖", "鬼", "佛", "圣", "尊", "祖",
}

TAG_CATEGORY_MAP: dict[str, str] = {
    "<ne>": "Tên người",
    "<location>": "Địa danh",
    "<skill>": "Kỹ năng",
    "<item>": "Vật phẩm",
    "<sect>": "Môn phái",
}

ALL_PLACEHOLDER_TAGS: tuple[str, ...] = ("<ne>", "<location>", "<skill>", "<item>", "<sect>")

ORG_KEYWORDS = ("团", "派", "宗", "门", "会", "公司", "商行", "协会", "帮", "教", "盟", "院", "阁", "楼", "殿", "府", "军", "卫", "司", "局", "厅", "部", "署", "길드", "협회", "문파", "가문", "ギルド", "協会", "商会")
LOC_KEYWORDS = ("城", "县", "国", "公国", "谷", "堡", "地狱", "别墅", "山", "峰", "岛", "海", "江", "河", "湖", "州", "郡", "省", "镇", "村", "域", "界", "大陆", "시", "마을", "던전", "게이트", "제국", "왕국", "町", "森", "ダンジョン", "帝国", "王国")
SKILL_ITEM_KEYWORDS = ("仙法", "剑诀", "剑阵", "功法", "仙药", "心法", "神通", "秘术", "宝典", "丹", "剑", "刀", "枪", "印", "符", "阵", "诀", "스킬", "마법", "검법", "무공", "비급", "포션", "검", "반지", "스킬", "魔法", "剣", "刀", "薬", "ポーション", "スキル")

PRONOUN_LIST = [
    "伯母", "伯父", "叔叔", "姑姑", "哥哥", "姐姐", "弟弟", "妹妹",
    "兄", "弟", "姐", "妹", "哥", "叔", "伯", "姑", "嫂", "婶", "爷", "奶", "妈", "爸",
]


@dataclass
class CompiledRule:
    raw_line: str
    pattern_str: str
    tag: str
    vi_template: str
    prefix_literal: str
    suffix_literal: str
    has_pn: bool
    category: str
    is_single_char_rule: bool


@dataclass
class ExtractedName:
    term: str
    category: str
    count: int
    matched_rules: list[str] = field(default_factory=list)
    sample_contexts: list[str] = field(default_factory=list)
    phien_am: str = ""
    translation: str = ""


def _detect_rule_tag(zh_part: str) -> str:
    for tg in ALL_PLACEHOLDER_TAGS:
        if tg in zh_part:
            return tg
    return ""


def _infer_category(tag: str, suffix: str, prefix: str) -> str:
    if tag in TAG_CATEGORY_MAP:
        return TAG_CATEGORY_MAP[tag]
    combined = prefix + suffix
    if any(k in combined for k in SKILL_ITEM_KEYWORDS):
        return "Kỹ năng"
    if any(k in combined for k in ORG_KEYWORDS):
        return "Môn phái"
    if any(k in combined for k in LOC_KEYWORDS):
        return "Địa danh"
    return "Tên người"


def parse_rule_file(
    rule_path: str | Path,
    include_single_char_rules: bool = False,
) -> list[CompiledRule]:
    """Đọc file quy tắc hỗ trợ <ne>, <location>, <skill>, <item>, <sect> và biên dịch danh sách quy tắc."""
    path = Path(rule_path)
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy file quy tắc: {path}")

    raw_text = path.read_text(encoding="utf-8-sig", errors="replace")
    rules: list[CompiledRule] = []
    seen_patterns: set[str] = set()

    for line in raw_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("//") or "=" not in line:
            continue
        zh_part, vi_part = line.split("=", 1)
        zh_part = zh_part.strip()
        vi_part = vi_part.strip()
        tag = _detect_rule_tag(zh_part)
        if not tag or zh_part in seen_patterns:
            continue
        seen_patterns.add(zh_part)

        has_pn = "<pn>" in zh_part
        parts = zh_part.split(tag, 1)
        prefix_lit = parts[0]
        suffix_lit = parts[1]

        fixed_text = (prefix_lit + suffix_lit).replace("<pn>", "")
        is_single = len(fixed_text) <= 1 or (not prefix_lit and fixed_text in SINGLE_CHAR_SUFFIXES)

        if is_single and not include_single_char_rules:
            continue

        cat = _infer_category(tag, suffix_lit, prefix_lit)
        rules.append(
            CompiledRule(
                raw_line=line,
                pattern_str=zh_part,
                tag=tag,
                vi_template=vi_part,
                prefix_literal=prefix_lit,
                suffix_literal=suffix_lit,
                has_pn=has_pn,
                category=cat,
                is_single_char_rule=is_single,
            )
        )

    rules.sort(key=lambda r: len(r.prefix_literal) + len(r.suffix_literal), reverse=True)
    return rules



# Bảng ánh xạ Phồn thể <-> Giản thể phổ biến cho từ điển bỏ qua & tên đã có
_TRAD_TO_SIMP_STR = (
    "終這賊記掛著歸鍾軍官麼來給輕送陪當齊聲個為與說時後裡進過還道對開關問間門長東車馬風雲龍鳳劍師爺輩兄妹姐弟媽爸娘孫學國會社團幫派門閣樓殿府城鎮村山峰谷海江河湖島域界州禁秘法訣通術丹藥草兵寶簡符錄"
    "萬與專業叢絲丟兩嚴喪臨麗舉義烏樂喬習鄉書買亂乾了爭事二于虧雲互亞產享京亭亮親褻亶億什仁僅仆仇今介仍從倉仔仕他仗付仙代令以儀們仰件價任份仿企伊伍伏伐休眾優伙會傘偉傳傷倫偽佇伯估伴伸伺似伽佃但位低住體何余佛作你傭佩佬佯佰佳併佶侈例侍侏供依俠侶僥偵側僑儈儕儂盡侮侯侵便係促俄俊俗俘保俞俟信修俯俱俳俸俺俾倍們倒倔倖倘候倚借倡倦倩倪倫倬倭債值傾假偉偏做停健側偵偶偷偽償傀傅傍傑傘備傚催傭傲傳債傷傾僂僅僉僊像僑僕僖僚僥僧僭僱僵價僻儀儂億儆儉儒儘償優儲儷羅儺儻儼"
)
_SIMP_TO_TRAD_STR = (
    "终这贼记挂着归钟军官么来给轻送陪当齐声个为与说时后里进过还道对开关问间门长东车马风云龙凤剑师爷辈兄妹姐弟妈爸娘孙学国会社团帮派门阁楼殿府城镇村山峰谷海江河湖岛域界州禁秘法诀通术丹药草兵宝简符录"
    "万与专业丛丝丢两严丧临丽举义乌乐乔习乡书买乱干了争事二于亏云互亚产享京亭亮亲亵亶亿什仁仅仆仇今介仍从仓仔仕他仗付仙代令以仪们仰件价任份仿企伊伍伏伐休众优伙会伞伟传伤伦伪伫伯估伴伸伺似伽佃但位低住体何余佛作你佣佩佬佯佰佳并佶侈例侍侏供依侠侣侥侦侧侨侩侪侬尽侮侯侵便系促俄俊俗俘保俞俟信修俯俱俳俸俺俾倍们倒倔幸倘候倚借倡倦倩倪伦倬倭债值倾假伟偏做停健侧侦偶偷伪偿傀傅傍杰伞备效催佣傲传债伤倾偻仅佥仙像侨仆僖僚侥僧僭雇僵价僻仪侬亿儆俭儒尽偿优储俪罗傩傥俨"
)

_T2S_MAP: dict[str, str] = {}
_S2T_MAP: dict[str, str] = {}
for _tc, _sc in zip(_TRAD_TO_SIMP_STR, _SIMP_TO_TRAD_STR):
    if _tc != _sc:
        _T2S_MAP.setdefault(_tc, _sc)
        _S2T_MAP.setdefault(_sc, _tc)


def expand_chinese_variants(term: str) -> set[str]:
    """Sinh các biến thể gốc, Giản thể và Phồn thể của một cụm từ tiếng Trung để khớp không sót."""
    if not term:
        return set()
    simp = "".join(_T2S_MAP.get(ch, ch) for ch in term)
    trad = "".join(_S2T_MAP.get(ch, ch) for ch in term)
    return {term, simp, trad}


def append_entries_to_dict_file(
    target_path: str | Path,
    entries: list[tuple[str, str]],
    update_existing: bool = True,
) -> tuple[int, int]:
    """
    Thêm hoặc cập nhật danh sách (term, value) vào file từ điển (Names.txt hoặc ignore_words.txt).
    Trả về (số_mục_thêm_mới, số_mục_cập_nhật).
    """
    out = Path(target_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    if out.exists():
        lines = out.read_text(encoding="utf-8-sig", errors="replace").splitlines()

    key_to_line_idx: dict[str, int] = {}
    for idx, raw_ln in enumerate(lines):
        stripped = raw_ln.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue
        k = stripped.split("=", 1)[0].strip()
        if k and k not in key_to_line_idx:
            key_to_line_idx[k] = idx

    added = 0
    updated = 0
    for term, val in entries:
        t_clean = term.strip()
        v_clean = val.strip()
        if not t_clean:
            continue
        new_line = f"{t_clean}={v_clean}" if v_clean else t_clean
        if t_clean in key_to_line_idx:
            if update_existing:
                old_idx = key_to_line_idx[t_clean]
                if lines[old_idx].strip() != new_line:
                    lines[old_idx] = new_line
                    updated += 1
        else:
            key_to_line_idx[t_clean] = len(lines)
            lines.append(new_line)
            added += 1

    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return added, updated


def parse_ignore_words(
    ignore_path: str | Path | None = None,
    extra_text: str = "",
) -> list[str]:
    """Đọc danh sách cụm từ bỏ qua quy tắc (hỗ trợ cả '這個=Giá cá' hoặc '這個', phân cách dòng/dấu phẩy)."""
    words: set[str] = set()
    if ignore_path:
        p = Path(ignore_path)
        if p.exists():
            for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or line.startswith("//"):
                    continue
                zh = line.split("=", 1)[0].strip()
                if zh:
                    words.update(expand_chinese_variants(zh))

    if extra_text:
        for raw_item in re.split(r"[\r\n,;，；]+", extra_text):
            item = raw_item.strip()
            if not item or item.startswith("#"):
                continue
            zh = item.split("=", 1)[0].strip()
            if zh:
                words.update(expand_chinese_variants(zh))

    return sorted(words, key=len, reverse=True)


def _strip_ignore_prefix(
    candidate: str,
    ignore_words: list[str],
) -> str:
    """Loại bỏ cụm từ bỏ qua quy tắc ở đầu ứng viên."""
    if not candidate or not ignore_words:
        return candidate
    changed = True
    cur = candidate
    while changed and cur:
        changed = False
        for ig in ignore_words:
            if cur == ig:
                return ""
            if cur.startswith(ig):
                cur = cur[len(ig) :]
                changed = True
                break
    return cur


def _is_valid_ne_candidate(
    candidate: str,
    min_len: int,
    max_len: int,
    stop_chars: set[str],
) -> bool:
    if not (min_len <= len(candidate) <= max_len):
        return False
    if candidate[0] in stop_chars or candidate[-1] in stop_chars:
        return False
    if all(ch in stop_chars for ch in candidate):
        return False
    return True


JP_PARTICLES_LEAD: set[str] = set("はがをにでへとものややらろば")
JP_STOP_CHARS: set[str] = set("はがをにでへとものややらろばするしたていあるいるなる")
KO_PARTICLES_TAIL: tuple[str, ...] = (
    "에게서", "한테서", "에서는", "으로는", "께서", "에게", "한테", "에서",
    "으로", "은", "는", "이", "가", "을", "를", "의", "도", "만", "에", "와", "과", "로",
)
KO_STOP_CHARS: set[str] = set("그이저무엇누구어디언제모든각")


def detect_text_lang(text: str) -> str:
    """Tự động nhận diện ngôn ngữ chính của văn bản ('ja', 'ko', hoặc 'zh')."""
    sample = text[:8000]
    jp_kana = 0
    ko_hangul = 0
    for ch in sample:
        cp = ord(ch)
        if (0x3040 <= cp <= 0x309F) or (0x30A0 <= cp <= 0x30FF):
            jp_kana += 1
        elif 0xAC00 <= cp <= 0xD7AF or 0x1100 <= cp <= 0x11FF:
            ko_hangul += 1
    if ko_hangul > 15 and ko_hangul >= jp_kana:
        return "ko"
    if jp_kana > 12:
        return "ja"
    return "zh"


def _token_pattern_for_lang(lang: str) -> str:
    if lang == "ja":
        return r"[一-龯々ヶァ-ヴー]"
    if lang == "ko":
        return r"[가-힣]"
    return r"[一-鿿]"


def _clean_lang_candidate(cand: str, lang: str, min_len: int, max_len: int, stop_chars: set[str]) -> str:
    cur = cand.strip()
    if lang == "ja":
        while cur and cur[0] in JP_PARTICLES_LEAD:
            cur = cur[1:]
        while cur and cur[-1] in JP_PARTICLES_LEAD:
            cur = cur[:-1]
        if cur and (cur[0] in JP_STOP_CHARS or cur[-1] in JP_STOP_CHARS):
            return ""
    elif lang == "ko":
        changed = True
        while changed and cur:
            changed = False
            for pt in KO_PARTICLES_TAIL:
                if cur.endswith(pt) and len(cur) - len(pt) >= min_len:
                    cur = cur[: -len(pt)]
                    changed = True
                    break
        if cur and (cur[0] in KO_STOP_CHARS or cur[-1] in KO_STOP_CHARS):
            return ""
    else:
        if not _is_valid_ne_candidate(cur, min_len, max_len, stop_chars):
            return ""

    if not (min_len <= len(cur) <= max_len):
        return ""
    return cur


def parse_existing_names(
    existing_path: str | Path | None = None,
    extra_text: str = "",
) -> set[str]:
    """Đọc danh sách tên đã có (bỏ qua không quét) từ file hoặc chuỗi (hỗ trợ 'Tên=Nghĩa' hoặc chỉ 'Tên')."""
    existing: set[str] = set()
    if existing_path:
        p = Path(existing_path)
        if p.exists() and p.is_file():
            for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or line.startswith("//"):
                    continue
                zh = line.split("=", 1)[0].strip()
                if zh:
                    existing.update(expand_chinese_variants(zh))

    if extra_text:
        for raw_item in re.split(r"[\r\n,;，；]+", extra_text):
            item = raw_item.strip()
            if not item or item.startswith("#"):
                continue
            zh = item.split("=", 1)[0].strip()
            if zh:
                existing.update(expand_chinese_variants(zh))

    return existing


SUPPORTED_NOVEL_EXTS: set[str] = {".txt", ".md", ".html", ".htm", ".epub"}


def collect_input_files(
    input_path: str | Path,
    include_subfolders: bool = False,
) -> list[Path]:
    """Thu thập danh sách file truyện từ 1 file đơn hoặc từ cả thư mục (có hoặc không gồm thư mục con)."""
    p = Path(input_path)
    if not p.exists():
        raise FileNotFoundError(f"Không tìm thấy đường dẫn nguồn: {p}")
    if p.is_file():
        return [p]
    iterator = p.rglob("*") if include_subfolders else p.glob("*")
    files = [
        f
        for f in iterator
        if f.is_file() and f.suffix.lower() in SUPPORTED_NOVEL_EXTS and not f.name.startswith(".")
    ]
    files.sort(key=lambda x: str(x).lower())
    return files



IRREGULAR_RULE_LABEL = "(Bất quy tắc)"


def _mine_irregular_candidates_from_clauses(
    raw_text: str,
    clauses: list[str],
    eff_lang: str,
    min_len: int,
    max_len: int,
    custom_stop_chars: str,
    active_ignores: list[str],
    skip_existing: set[str],
    rule_matched_terms: set[str],
    min_freq_hint: int = 2,
) -> tuple[Counter[str], dict[str, list[str]]]:
    """
    Trích xuất nhanh các cụm từ lặp lại nhiều lần không khớp với bất kỳ quy tắc nào
    và không nằm trong danh sách Name có sẵn / VietPhrase / ignore_words.
    - Quét trực tiếp trên phân đoạn câu gốc (chỉ ngắt theo dấu câu & hư từ thuần túy)
      để bảo toàn trọn vẹn tên 3-4 chữ (như 楚牧云 - Sở Mục Vân) không bị spaCy hay chữ 云/风/月 chặt đôi.
    - Tự động gộp các mảnh cắt cụt 2 chữ (楚牧, 牧云) và cụm dính động từ (楚牧云推) về tên gốc 3 chữ (楚牧云).
    """
    irr_counts: Counter[str] = Counter()
    irr_samples: dict[str, list[str]] = defaultdict(list)
    ignore_set = set(active_ignores)
    combined_blocked = skip_existing | rule_matched_terms | ignore_set

    irr_stops = set(IRREGULAR_BOUNDARY_CHARS)
    if custom_stop_chars:
        irr_stops.update(ch for ch in custom_stop_chars if not ch.isspace())

    if eff_lang in ("ko", "ja"):
        source_segments = clauses
    else:
        # Với tiếng Trung, tách trực tiếp theo dấu câu / khoảng trắng để không bị spaCy chặt đôi tên 3 chữ
        source_segments = [m.group(0) for m in re.finditer(r"[\u4e00-\u9fff]{2,}", raw_text)]

    for idx_cl, raw_clause in enumerate(source_segments, 1):
        if idx_cl % 3000 == 0:
            time.sleep(0.001)

        clause = raw_clause.strip()
        if len(clause) < min_len:
            continue

        if eff_lang == "ko":
            words = re.findall(r"[가-힣]+", clause)
            for w in words:
                cand = _clean_lang_candidate(w, "ko", min_len, max_len, irr_stops)
                if not cand or cand in combined_blocked:
                    continue
                irr_counts[cand] += 1
                if len(irr_samples[cand]) < 4 and clause not in irr_samples[cand]:
                    irr_samples[cand].append(clause[:36])
        elif eff_lang == "ja":
            for m in re.finditer(r"[ァ-ヴー]{2,}|[一-龯々ヶ]{2,}", clause):
                seg = m.group(0)
                if len(seg) > max_len:
                    continue
                cand = _clean_lang_candidate(seg, "ja", min_len, max_len, irr_stops)
                if not cand or cand in combined_blocked:
                    continue
                irr_counts[cand] += 1
                if len(irr_samples[cand]) < 4 and clause not in irr_samples[cand]:
                    irr_samples[cand].append(clause[:36])
        else:
            # Tách đoạn chữ Hán liền mạch không chứa hư từ ngắt câu (giữ nguyên 云, 风, 月, 星, 天...)
            sub_parts: list[str] = []
            buf: list[str] = []
            for ch in clause:
                if ch in irr_stops:
                    if len(buf) >= min_len:
                        sub_parts.append("".join(buf))
                    buf = []
                else:
                    buf.append(ch)
            if len(buf) >= min_len:
                sub_parts.append("".join(buf))

            for sub in sub_parts:
                cleaned_sub = _strip_ignore_prefix(sub, active_ignores) if active_ignores else sub
                s_len = len(cleaned_sub)
                if s_len < min_len:
                    continue
                upper_n = min(max_len, s_len)
                for n in range(min_len, upper_n + 1):
                    for i in range(0, s_len - n + 1):
                        cand = cleaned_sub[i : i + n]
                        if cand in combined_blocked:
                            continue
                        # Bỏ qua ứng viên kết thúc bằng động từ đơn phổ biến khi độ dài >= 4 (VD: 楚牧云推 -> ưu tiên 楚牧云)
                        if n >= 4 and cand[-1] in IRREGULAR_TRAILING_ACTION_CHARS:
                            continue
                        irr_counts[cand] += 1
                        if len(irr_samples[cand]) < 4:
                            ctx_snip = cleaned_sub[max(0, i - 3) : min(s_len, i + n + 3)]
                            if ctx_snip not in irr_samples[cand]:
                                irr_samples[cand].append(ctx_snip)

    # Cắt tỉa ngay các cụm có tần suất < min_freq_hint trước khi khử trùng lặp chuỗi con
    floor_cnt = max(2, min_freq_hint)
    if floor_cnt > 1 and irr_counts:
        pruned_counts: Counter[str] = Counter()
        for t, c in irr_counts.items():
            if c >= floor_cnt:
                pruned_counts[t] = c
            else:
                irr_samples.pop(t, None)
        irr_counts = pruned_counts

    # Khử trùng lặp chuỗi con:
    # Nếu cụm dài hơn (VD: 楚牧云 - 920 lần) xuất hiện đủ mạnh, ẩn các mảnh con bị cắt đôi (楚牧, 牧云)
    # và nếu cụm 3 chữ (楚牧云) vượt trội cụm 4 chữ (楚牧云坐), ẩn cụm 4 chữ dính động từ
    if eff_lang == "zh" and len(irr_counts) > 1:
        frequent_set = set(irr_counts.keys())
        suppressed: set[str] = set()
        for term_a, cnt_a in list(irr_counts.items()):
            t_len = len(term_a)
            if t_len <= min_len:
                continue
            for sub_len in range(min_len, t_len):
                for start_i in range(0, t_len - sub_len + 1):
                    sub_term = term_a[start_i : start_i + sub_len]
                    if sub_term not in frequent_set or sub_term in suppressed:
                        continue
                    cnt_sub = irr_counts[sub_term]
                    # Nếu cụm dài (VD: 3 chữ 楚牧云) chiếm >= 45% số lần của mảnh 2 chữ (楚牧 / 牧云),
                    # nghĩa là mảnh 2 chữ chủ yếu sinh ra từ tên 3 chữ -> ẩn mảnh 2 chữ!
                    if cnt_a >= max(floor_cnt, int(cnt_sub * 0.45)):
                        suppressed.add(sub_term)
                    # Ngược lại, nếu cụm con (VD: 3 chữ 楚牧云 - 920 lần) chiếm >= 65% cụm dài hơn (VD: 4 chữ 楚牧云坐 - 25 lần),
                    # nghĩa là cụm 4 chữ chỉ là tên 3 chữ dính thêm 1 chữ ngữ cảnh -> ẩn cụm 4 chữ!
                    elif cnt_sub >= max(floor_cnt, int(cnt_a * 0.65)):
                        suppressed.add(term_a)
        for st in suppressed:
            irr_counts.pop(st, None)
            irr_samples.pop(st, None)

    return irr_counts, irr_samples


def scan_single_file_raw(
    text: str,
    rules: list[CompiledRule],
    min_len: int = 2,
    max_len: int = 5,
    custom_stop_chars: str = "",
    ignore_words: list[str] | None = None,
    existing_names: set[str] | None = None,
    lang: str = "auto",
    use_nlp_segmentation: bool = True,
    include_irregular_repeats: bool = True,
    min_irregular_hint: int = 2,
    workers: int = 1,
    progress_cb: Callable[[str], None] | None = None,
) -> tuple[Counter[str], dict[str, Counter[str]], dict[str, list[str]], dict[str, list[str]]]:
    """Quét 1 văn bản theo các thẻ <ne>, <location>, <skill>, <item>, <sect> và trả về thống kê thô."""
    counts: Counter[str] = Counter()
    cats: dict[str, Counter[str]] = defaultdict(Counter)
    matched_rules_map: dict[str, list[str]] = defaultdict(list)
    samples_map: dict[str, list[str]] = defaultdict(list)

    if not rules:
        return counts, cats, matched_rules_map, samples_map

    stop_chars = set(DEFAULT_STOP_CHARS)
    if custom_stop_chars:
        stop_chars.update(ch for ch in custom_stop_chars if not ch.isspace())
    active_ignores = ignore_words or []
    skip_existing = existing_names or set()
    max_ignore_len = max((len(w) for w in active_ignores), default=0)

    eff_lang = detect_text_lang(text) if lang in ("auto", "") else lang
    tok_ch_pat = _token_pattern_for_lang(eff_lang)

    simple_suffix_map: dict[str, CompiledRule] = {}
    complex_rules: list[CompiledRule] = []
    for r in rules:
        if not r.prefix_literal and not r.has_pn and r.suffix_literal:
            if r.suffix_literal not in simple_suffix_map:
                simple_suffix_map[r.suffix_literal] = r
        else:
            complex_rules.append(r)

    nlp_clauses: list[str] | None = None
    if use_nlp_segmentation:
        from core.nlp_tokenizer import extract_nlp_candidate_clauses

        nlp_clauses = extract_nlp_candidate_clauses(
            text,
            eff_lang,
            workers=workers,
            progress_cb=progress_cb,
        )

    if nlp_clauses is not None:
        clause_iter = nlp_clauses
    else:
        if eff_lang == "ko":
            block_re = re.compile(r"(?:[가-힣]+\s*)+")
        elif eff_lang == "ja":
            block_re = re.compile(r"[一-龯々ヶァ-ヴー]+")
        else:
            block_re = re.compile(r"[\u4e00-\u9fff]+")
        clause_iter = [m.group(0).strip() for m in block_re.finditer(text)]

    suffix_list = sorted(simple_suffix_map.keys(), key=len, reverse=True)
    if suffix_list:
        suff_alt = "|".join(re.escape(s) for s in suffix_list)
        suff_re = re.compile(f"({suff_alt})")

        for clause in clause_iter:
            clause = clause.strip()
            if len(clause) < min_len + 1:
                continue
            for sm in suff_re.finditer(clause):
                s_start, _ = sm.span()
                if s_start < min_len:
                    continue
                matched_suff = sm.group(1)
                rule_obj = simple_suffix_map[matched_suff]

                lookback = max_len + max_ignore_len + (4 if eff_lang == "ko" else 0)
                raw_left = clause[max(0, s_start - lookback) : s_start]
                if eff_lang == "ko":
                    ko_words = re.findall(r"[가-힣]+", raw_left)
                    ne_cand = ko_words[-1] if ko_words else ""
                elif eff_lang == "ja":
                    m_kat = re.search(r"[ァ-ヴー]+$", raw_left)
                    m_kan = re.search(r"[一-龯々ヶ]+$", raw_left)
                    if m_kat and (not m_kan or m_kat.start() >= m_kan.start()):
                        ne_cand = m_kat.group(0)
                    elif m_kan:
                        ne_cand = m_kan.group(0)
                    else:
                        ne_cand = raw_left
                else:
                    cut_pos = -1
                    for idx_c, ch in enumerate(raw_left):
                        if ch in stop_chars:
                            cut_pos = idx_c
                    ne_cand = raw_left[cut_pos + 1 :] if cut_pos >= 0 else raw_left

                ne_cand = _strip_ignore_prefix(ne_cand, active_ignores)
                if len(ne_cand) > max_len:
                    ne_cand = ne_cand[-max_len:]

                ne_cand = _clean_lang_candidate(ne_cand, eff_lang, min_len, max_len, stop_chars)
                if not ne_cand or ne_cand in skip_existing:
                    continue

                counts[ne_cand] += 1
                cats[ne_cand][rule_obj.category] += 1
                if len(matched_rules_map[ne_cand]) < 5 and rule_obj.pattern_str not in matched_rules_map[ne_cand]:
                    matched_rules_map[ne_cand].append(rule_obj.pattern_str)
                full_phrase = ne_cand + matched_suff
                if len(samples_map[ne_cand]) < 4 and full_phrase not in samples_map[ne_cand]:
                    samples_map[ne_cand].append(full_phrase)

    if complex_rules:
        for r in complex_rules:
            pref_re = re.escape(r.prefix_literal)
            suff_re = re.escape(r.suffix_literal)
            pat = re.compile(f"{pref_re}({tok_ch_pat}{{{min_len},{max_len}}}){suff_re}")
            for m in pat.finditer(text):
                ne_cand = m.group(1)
                if eff_lang == "zh" and not r.prefix_literal:
                    cut_pos = -1
                    for idx_c, ch in enumerate(ne_cand):
                        if ch in stop_chars:
                            cut_pos = idx_c
                    if cut_pos >= 0:
                        ne_cand = ne_cand[cut_pos + 1 :]
                ne_cand = _strip_ignore_prefix(ne_cand, active_ignores)
                ne_cand = _clean_lang_candidate(ne_cand, eff_lang, min_len, max_len, stop_chars)
                if not ne_cand or ne_cand in skip_existing:
                    continue
                counts[ne_cand] += 1
                cats[ne_cand][r.category] += 1
                if len(matched_rules_map[ne_cand]) < 5 and r.pattern_str not in matched_rules_map[ne_cand]:
                    matched_rules_map[ne_cand].append(r.pattern_str)
                full_phrase = m.group(0)
                if len(samples_map[ne_cand]) < 4 and full_phrase not in samples_map[ne_cand]:
                    samples_map[ne_cand].append(full_phrase)

    if include_irregular_repeats:
        irr_cnt, irr_smp = _mine_irregular_candidates_from_clauses(
            raw_text=text,
            clauses=clause_iter,
            eff_lang=eff_lang,
            min_len=min_len,
            max_len=max_len,
            custom_stop_chars=custom_stop_chars,
            active_ignores=active_ignores,
            skip_existing=skip_existing,
            rule_matched_terms=set(),
            min_freq_hint=min_irregular_hint,
        )
        for term, c_val in irr_cnt.items():
            if term in counts:
                # Nếu cụm này đã khớp quy tắc (VD: 楚牧云 khớp <ne>转身 9 lần, nhưng xuất hiện tổng 36 lần),
                # nâng tổng số lần lên mức thực tế và giữ nguyên quy tắc đã khớp!
                if c_val > counts[term]:
                    counts[term] = c_val
            else:
                counts[term] = c_val
                cats[term]["Tên người"] += c_val
                if IRREGULAR_RULE_LABEL not in matched_rules_map[term]:
                    matched_rules_map[term].append(IRREGULAR_RULE_LABEL)
            for sp_i in irr_smp.get(term, []):
                if len(samples_map[term]) < 4 and sp_i not in samples_map[term]:
                    samples_map[term].append(sp_i)

        # Khử trùng lặp chuỗi con trên toàn bộ tập kết quả (kể cả cụm khớp quy tắc lẫn bất quy tắc):
        # VD: 楚牧云 (36 lần) tự động ẩn các mảnh cắt cụt 楚牧 (36 lần), 牧云 (36 lần)
        if eff_lang == "zh" and len(counts) > 1:
            all_terms_set = set(counts.keys())
            suppressed_global: set[str] = set()
            floor_g = max(2, min_irregular_hint)
            for term_a, cnt_a in list(counts.items()):
                t_len = len(term_a)
                if t_len <= min_len:
                    continue
                for sub_len in range(min_len, t_len):
                    for start_i in range(0, t_len - sub_len + 1):
                        sub_term = term_a[start_i : start_i + sub_len]
                        if sub_term not in all_terms_set or sub_term in suppressed_global:
                            continue
                        cnt_sub = counts[sub_term]
                        if cnt_a >= max(floor_g, int(cnt_sub * 0.45)):
                            suppressed_global.add(sub_term)
                        elif cnt_sub >= max(floor_g, int(cnt_a * 0.65)):
                            suppressed_global.add(term_a)
            for st in suppressed_global:
                counts.pop(st, None)
                cats.pop(st, None)
                matched_rules_map.pop(st, None)
                samples_map.pop(st, None)

    return counts, cats, matched_rules_map, samples_map


def build_extracted_from_raw(
    term_counts: Counter[str],
    term_categories: dict[str, Counter[str]],
    term_rules: dict[str, list[str]],
    term_samples: dict[str, list[str]],
    min_count: int = 2,
    min_irregular_count: int = 5,
) -> list[ExtractedName]:
    """Tổng hợp và sắp xếp danh sách ExtractedName từ dữ liệu thô (áp dụng ngưỡng riêng cho từ bất quy tắc)."""
    results: list[ExtractedName] = []
    for term, cnt in term_counts.items():
        rules_for_term = term_rules[term]
        is_irregular_only = bool(rules_for_term) and all(r == IRREGULAR_RULE_LABEL for r in rules_for_term)
        req_threshold = max(1, min_irregular_count) if is_irregular_only else max(1, min_count)
        if cnt < req_threshold:
            continue
        best_cat = term_categories[term].most_common(1)[0][0]
        results.append(
            ExtractedName(
                term=term,
                category=best_cat,
                count=cnt,
                matched_rules=rules_for_term,
                sample_contexts=term_samples[term],
            )
        )

    cat_order = {
        "Tên người": 0,
        "Địa danh": 1,
        "Kỹ năng": 2,
        "Vật phẩm": 3,
        "Môn phái": 4,
    }
    results.sort(key=lambda x: (cat_order.get(x.category, 9), -x.count, x.term))
    return results


def extract_names_by_rules(
    text: str,
    rules: list[CompiledRule],
    min_len: int = 2,
    max_len: int = 5,
    min_count: int = 2,
    custom_stop_chars: str = "",
    ignore_words: list[str] | None = None,
    existing_names: set[str] | None = None,
    lang: str = "auto",
    progress_cb: Callable[[str], None] | None = None,
) -> list[ExtractedName]:
    """Quét toàn bộ văn bản theo danh sách quy tắc, gom nhóm & đếm tần suất siêu tốc."""
    if not rules:
        return []
    if progress_cb:
        eff_l = detect_text_lang(text) if lang in ("auto", "") else lang
        progress_cb(f"Đang quét văn bản [{eff_l}] với độ dài {min_len}..{max_len} (ngưỡng >= {min_count} lần)...")
    c_cnt, c_cat, c_rul, c_smp = scan_single_file_raw(
        text,
        rules,
        min_len=min_len,
        max_len=max_len,
        custom_stop_chars=custom_stop_chars,
        ignore_words=ignore_words,
        existing_names=existing_names,
        lang=lang,
        use_nlp_segmentation=True,
        progress_cb=progress_cb,
    )
    if progress_cb:
        progress_cb(f"Đang lọc ngưỡng >= {min_count} lần và tổng hợp {len(c_cnt):,} ứng viên...")
    return build_extracted_from_raw(c_cnt, c_cat, c_rul, c_smp, min_count=min_count)


def load_phien_am_dict(dict_path: str | Path | None = None) -> dict[str, str]:
    """Đọc từ điển phiên âm Hán Việt từ file (mặc định: ChinesePhienAmWords.txt cùng thư mục)."""
    candidates: list[Path] = []
    if dict_path:
        p_in = Path(dict_path)
        candidates.append(p_in)
        if p_in.suffix.lower() == ".txt":
            candidates.append(p_in.with_suffix(".md"))
        elif p_in.suffix.lower() == ".md":
            candidates.append(p_in.with_suffix(".txt"))
    base_root = Path(__file__).resolve().parent.parent
    shared_root = base_root.parent
    candidates.extend([
        shared_root / "WordData" / "ChinesePhienAmWords.txt",
        shared_root / "WordData" / "ChinesePhienAmWords.md",
        base_root / "WordData" / "ChinesePhienAmWords.txt",
        base_root / "WordData" / "ChinesePhienAmWords.md",
        base_root / "ChinesePhienAmWords.txt",
        base_root / "ChinesePhienAmWords.md",
        Path("WordData/ChinesePhienAmWords.txt"),
        Path("WordData/ChinesePhienAmWords.md"),
        Path("ChinesePhienAmWords.txt"),
    ])

    for p in candidates:
        if p.exists() and p.is_file():
            mapping: dict[str, str] = {}
            for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if k and v and k not in mapping:
                    mapping[k] = v
            return mapping
    return {}


def convert_to_phien_am(term: str, phien_am_map: dict[str, str]) -> str:
    """Chuyển chuỗi chữ Hán sang phiên âm Hán Việt (viết hoa chữ cái đầu mỗi âm tiết)."""
    if not term or not phien_am_map:
        return ""
    syllables: list[str] = []
    for ch in term:
        pa = phien_am_map.get(ch)
        if pa:
            first_pa = pa.split("/")[0].split(",")[0].strip().capitalize()
            syllables.append(first_pa)
        else:
            syllables.append(ch)
    return " ".join(syllables).strip()


def _call_dichngay_api(text: str, tl: str = "vi") -> str:
    """Gọi endpoint dịch văn bản của dichngay.com (tl='vi' hoặc tl='hv')."""
    import requests

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Origin": "https://dichngay.com",
        "Referer": "https://dichngay.com/",
        "X-Requested-With": "XMLHttpRequest",
    }
    resp = requests.post(
        "https://dichngay.com/translate/text",
        data=json.dumps({"content": text, "tl": tl}, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        content = data["data"].get("content")
        if isinstance(content, str):
            return content
    raise RuntimeError(f"dichngay.com trả về dữ liệu không hợp lệ: {resp.text[:200]}")


def _call_google_api(text: str, tl: str = "vi", sl: str = "zh-CN") -> str:
    """Dịch văn bản qua Google Translate theo ngôn ngữ nguồn sl ('zh-CN', 'ja', 'ko')."""
    import requests

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
    }
    target_tl = "vi" if tl == "hv" else tl
    resp = requests.get(
        "https://translate.googleapis.com/translate_a/single",
        params={"client": "gtx", "sl": sl, "tl": target_tl, "dt": "t", "q": text},
        headers=headers,
        timeout=15,
    )
    resp.raise_for_status()
    payload = resp.json()
    return "".join(seg[0] for seg in payload[0] if isinstance(seg, list) and seg and seg[0])



def _call_bing_api(text: str, sl: str = "zh-Hans", tl: str = "vi") -> str:
    """Dịch văn bản qua Bing Translator (tự động lấy token phiên làm việc từ bing.com/translator)."""
    import requests

    sess = requests.Session()
    ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
    sess.headers.update({"User-Agent": ua})

    # 1. Thử endpoint Edge Auth token -> api-edge.cognitive.microsofttranslator.com (nhanh, ổn định)
    try:
        tok_resp = sess.get("https://edge.microsoft.com/translate/auth", timeout=10)
        if tok_resp.status_code == 200 and tok_resp.text.strip():
            jwt = tok_resp.text.strip()
            api_resp = sess.post(
                "https://api-edge.cognitive.microsofttranslator.com/translate",
                params={"from": sl, "to": tl, "api-version": "3.0", "includeSentenceLength": "true"},
                headers={
                    "Authorization": f"Bearer {jwt}",
                    "Content-Type": "application/json",
                },
                json=[{"Text": text}],
                timeout=15,
            )
            if api_resp.status_code == 200:
                arr = api_resp.json()
                if isinstance(arr, list) and arr and isinstance(arr[0].get("translations"), list):
                    return arr[0]["translations"][0].get("text", "").strip()
    except Exception:
        pass

    # 2. Fallback qua trang web bing.com/translator (IG + IID + token)
    page = sess.get("https://www.bing.com/translator", timeout=12)
    page.raise_for_status()
    html = page.text
    ig_m = re.search(r'IG:"([^"]+)"', html)
    iid_m = re.search(r'data-iid="([^"]+)"', html)
    params_m = re.search(r'var params_AbusePreventionHelper\s*=\s*\[(\d+),"([^"]+)",(\d+)\]', html)
    if not (ig_m and params_m):
        raise RuntimeError("Không lấy được phiên Bing Translator.")

    ig = ig_m.group(1)
    iid = iid_m.group(1) if iid_m else "translator.5024"
    key_ts, token_str, _ = params_m.groups()

    resp = sess.post(
        "https://www.bing.com/ttranslatev3",
        params={"isVertical": "1", "IG": ig, "IID": f"{iid}.1"},
        data={
            "fromLang": sl,
            "text": text,
            "to": tl,
            "token": token_str,
            "key": key_ts,
            "tryFetchingGenderDebiasedTranslations": "true",
        },
        headers={
            "Origin": "https://www.bing.com",
            "Referer": "https://www.bing.com/translator",
        },
        timeout=15,
    )
    resp.raise_for_status()
    payload = resp.json()
    if isinstance(payload, list) and payload and isinstance(payload[0].get("translations"), list):
        return payload[0]["translations"][0].get("text", "").strip()
    raise RuntimeError(f"Bing Translator trả về dữ liệu không hợp lệ: {str(payload)[:200]}")


def translate_single_text(
    text: str,
    provider: str = "google",
    source_lang: str = "auto",
) -> str:
    """Dịch một cụm từ đơn lẻ sang tiếng Việt bằng Google Translate hoặc Bing Translator (viết hoa chữ cái đầu)."""
    clean = text.strip()
    if not clean:
        return ""
    eff_lang = detect_text_lang(clean) if source_lang in ("auto", "") else source_lang

    if provider == "bing":
        bing_sl_map = {"zh": "zh-Hans", "ja": "ja", "ko": "ko"}
        raw_tr = _call_bing_api(clean, sl=bing_sl_map.get(eff_lang, "auto-detect"), tl="vi")
    else:
        g_sl_map = {"zh": "zh-CN", "ja": "ja", "ko": "ko"}
        raw_tr = _call_google_api(clean, tl="vi", sl=g_sl_map.get(eff_lang, "auto"))

    raw_tr = raw_tr.strip()
    if not raw_tr:
        return ""
    return " ".join(w.capitalize() for w in raw_tr.split())


def translate_names_google(
    items: list[ExtractedName],
    batch_size: int = 25,
    delay_sec: float = 2.0,
    provider: str = "dichngay_vi",
    phien_am_dict_path: str | Path | None = None,
    source_lang: str = "zh",
    cache_path: Path = Path("name_translation_cache.json"),
    progress_cb: Callable[[str], None] | None = None,
) -> None:
    """
    Chỉ áp dụng phiên âm Hán Việt khi nguồn là tiếng Trung ('zh').
    Hỗ trợ dịch qua dichngay.com ('dichngay_vi' / 'dichngay_hv') hoặc Google ('google'),
    có dãn cách giữa các lượt gọi và tự động thử lại khi máy chủ trả về lỗi 503 / 429.
    """
    import time

    if not items:
        return

    is_chinese = source_lang == "zh"
    pa_map = load_phien_am_dict(phien_am_dict_path) if is_chinese else {}
    if is_chinese:
        for it in items:
            if not it.phien_am:
                it.phien_am = convert_to_phien_am(it.term, pa_map)

    if provider == "phien_am_only":
        if not is_chinese:
            if progress_cb:
                progress_cb("Chế độ 'Chỉ lấy Phiên âm' chỉ áp dụng cho nguồn tiếng Trung — giữ nguyên cụm gốc.")
            for it in items:
                if not it.translation:
                    it.translation = it.term
        else:
            for it in items:
                if not it.translation:
                    it.translation = it.phien_am
        return

    sl_map = {"zh": "zh-CN", "ja": "ja", "ko": "ko"}
    google_sl = sl_map.get(source_lang, "zh-CN")

    cache_key_prefix = f"{provider}:{source_lang}:"
    cache: dict[str, str] = {}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    pending: list[ExtractedName] = []
    for it in items:
        ck = cache_key_prefix + it.term
        if ck in cache:
            it.translation = cache[ck]
        else:
            pending.append(it)

    if not pending:
        if progress_cb:
            progress_cb("Đã nạp toàn bộ bản dịch Name từ cache.")
        return

    eff_batch_size = max(1, int(batch_size or 25))
    eff_delay = max(0.0, float(delay_sec if delay_sec is not None else 2.0))
    total_batches = (len(pending) + eff_batch_size - 1) // eff_batch_size

    for i in range(0, len(pending), eff_batch_size):
        batch = pending[i : i + eff_batch_size]
        cur_b = i // eff_batch_size + 1
        if progress_cb:
            progress_cb(
                f"Đang dịch Name nhóm {cur_b}/{total_batches} ({len(batch)} cụm, nghỉ {eff_delay:g}s)..."
            )
        joined = "\n".join(x.term for x in batch)

        success = False
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                if provider == "dichngay_hv" and is_chinese:
                    translated_text = _call_dichngay_api(joined, tl="hv")
                elif provider == "dichngay_vi" and is_chinese:
                    translated_text = _call_dichngay_api(joined, tl="vi")
                else:
                    translated_text = _call_google_api(joined, tl="vi", sl=google_sl)

                lines = [ln.strip() for ln in translated_text.splitlines()]
                if len(lines) == len(batch):
                    for item, tr in zip(batch, lines):
                        fallback_val = item.phien_am if is_chinese else item.term
                        titled = " ".join(w.capitalize() for w in tr.split()) if tr else fallback_val
                        item.translation = titled
                        cache[cache_key_prefix + item.term] = titled
                else:
                    for item in batch:
                        item.translation = item.phien_am if is_chinese else item.term
                success = True
                break
            except Exception as err:
                last_err = err
                err_str = str(err)
                is_rate_or_503 = ("503" in err_str) or ("429" in err_str) or ("502" in err_str) or ("504" in err_str)
                if attempt < 3 and is_rate_or_503:
                    backoff = max(eff_delay, 2.0) * attempt + 1.5
                    if progress_cb:
                        progress_cb(
                            f"  -> Máy chủ bận (lần {attempt}/3) ở nhóm {cur_b}, chờ {backoff:.1f}s rồi thử lại..."
                        )
                    time.sleep(backoff)
                else:
                    break

        if not success:
            if progress_cb:
                progress_cb(f"Cảnh báo dịch nhóm {cur_b} ({provider}): {last_err}.")
            for item in batch:
                if not item.translation:
                    item.translation = item.phien_am if is_chinese else item.term

        cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        if cur_b < total_batches and eff_delay > 0:
            time.sleep(eff_delay)


def export_names_txt(items: list[ExtractedName], output_txt: str | Path) -> Path:
    """Xuất file Names.txt chuẩn VietPhrase / QT dạng: <Gốc>=<Việt>."""
    out = Path(output_txt)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{it.term}={it.translation}" for it in items]
    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return out


def export_markdown(
    items: list[ExtractedName],
    output_md: str | Path,
    source_file: str | Path,
    rule_file: str | Path,
    phien_am_dict_path: str | Path | None = None,
    source_lang: str = "zh",
) -> Path:
    """Xuất bảng kiểm tra chi tiết dạng Markdown gồm phân loại <ne>/<location>/<skill>/<item>/<sect>."""
    out = Path(output_md)
    out.parent.mkdir(parents=True, exist_ok=True)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    is_chinese = source_lang == "zh"
    pa_map = load_phien_am_dict(phien_am_dict_path) if is_chinese else {}

    lines = [
        f"# Danh sách Name trích xuất theo quy tắc - {Path(source_file).name}",
        "",
        f"- **File truyện:** `{Path(source_file).name}`",
        f"- **File quy tắc:** `{Path(rule_file).name}`",
        f"- **Thời gian tạo:** {now_str}",
        f"- **Tổng số Name:** {len(items)}",
        "",
        "| Cụm từ | Phiên âm (Hán Việt) | Bản dịch | Quy tắc khớp | Ví dụ trong truyện | Phân loại | Số lần khớp |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | ---: |",
    ]
    for it in items:
        pa_val = (it.phien_am or convert_to_phien_am(it.term, pa_map)) if is_chinese else ""
        rules_str = ", ".join(f"`{r}`" for r in it.matched_rules)
        sample_pairs: list[str] = []
        for sp in it.sample_contexts:
            if is_chinese:
                sp_pa = convert_to_phien_am(sp, pa_map)
                sample_pairs.append(f"{sp} ({sp_pa})" if sp_pa and sp_pa != sp else sp)
            else:
                sample_pairs.append(sp)
        samples_str = ", ".join(sample_pairs)
        lines.append(
            f"| {it.term} | {pa_val} | {it.translation} | {rules_str} | {samples_str} | {it.category} | {it.count} |"
        )
    lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def parse_markdown_table(md_path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    """Đọc bảng Markdown *_Names.md thành (header_lines, danh_sách_dòng_dữ_liệu)."""
    p = Path(md_path)
    if not p.exists():
        raise FileNotFoundError(f"Không tìm thấy file Markdown: {p}")

    raw_lines = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    header_lines: list[str] = []
    rows: list[dict[str, str]] = []
    in_table = False

    for line in raw_lines:
        stripped = line.strip()
        if not in_table:
            if stripped.startswith("|") and ("Cụm từ" in stripped or "Cụm <ne>" in stripped):
                in_table = True
                continue
            header_lines.append(line)
        else:
            if stripped.startswith("| :---") or stripped.startswith("|---") or stripped.startswith("|:---"):
                continue
            if not stripped.startswith("|"):
                continue
            # Tách các cột | col0 | col1 | col2 | col3 | col4 | col5 | col6 |
            parts = [c.strip() for c in stripped.strip("|").split("|")]
            if len(parts) < 3:
                continue
            while len(parts) < 7:
                parts.append("")
            rows.append(
                {
                    "term": parts[0],
                    "phien_am": parts[1],
                    "translation": parts[2],
                    "rules": parts[3],
                    "samples": parts[4],
                    "category": parts[5],
                    "count": parts[6],
                }
            )

    return header_lines, rows


def save_markdown_rows(
    md_path: str | Path,
    header_lines: list[str],
    rows: list[dict[str, str]],
) -> Path:
    """Lưu lại danh sách dòng đã chỉnh sửa vào file *_Names.md (cập nhật tổng số Name nếu có)."""
    out = Path(md_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    updated_headers: list[str] = []
    for hl in header_lines:
        if hl.strip().startswith("- **Tổng số Name:**"):
            updated_headers.append(f"- **Tổng số Name:** {len(rows)}")
        else:
            updated_headers.append(hl)

    if not updated_headers:
        updated_headers = [
            f"# Danh sách Name trích xuất theo quy tắc - {out.stem}",
            "",
            f"- **Tổng số Name:** {len(rows)}",
            "",
        ]
    elif updated_headers[-1].strip() != "":
        updated_headers.append("")

    table_lines = [
        "| Cụm từ | Phiên âm (Hán Việt) | Bản dịch | Quy tắc khớp | Ví dụ trong truyện | Phân loại | Số lần khớp |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | ---: |",
    ]
    for r in rows:
        term = r.get("term", "").replace("|", "/").strip()
        if not term:
            continue
        pa = r.get("phien_am", "").replace("|", "/").strip()
        tr = r.get("translation", "").replace("|", "/").strip()
        rl = r.get("rules", "").replace("|", "/").strip()
        sp = r.get("samples", "").replace("|", "/").strip()
        cat = r.get("category", "").replace("|", "/").strip()
        cnt = r.get("count", "").replace("|", "/").strip()
        table_lines.append(f"| {term} | {pa} | {tr} | {rl} | {sp} | {cat} | {cnt} |")

    content = "\n".join(updated_headers + table_lines) + "\n"
    out.write_text(content, encoding="utf-8")
    return out


def export_names_from_rows(rows: list[dict[str, str]], output_txt: str | Path) -> Path:
    """Xuất file *_Names.txt chuẩn <Gốc>=<Việt> từ bảng dữ liệu đã chỉnh sửa trên giao diện."""
    out = Path(output_txt)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    seen: set[str] = set()
    for r in rows:
        term = r.get("term", "").strip()
        trans = r.get("translation", "").strip()
        if not term or term in seen:
            continue
        seen.add(term)
        lines.append(f"{term}={trans}")
    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return out


def parse_dict_file_entries(dict_path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    """
    Đọc file từ điển / quy tắc dạng `Key=Value` (hỗ trợ cả dòng chỉ có `Key` ở ignore_words)
    thành `(header_comments, rows)` với mỗi row có `key`, `value`, `comment`.
    """
    p = Path(dict_path)
    if not p.exists():
        return [], []

    raw_lines = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    header_comments: list[str] = []
    rows: list[dict[str, str]] = []
    seen_first_entry = False

    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            if not seen_first_entry:
                header_comments.append(line)
            continue
        if stripped.startswith("#") or stripped.startswith("//"):
            if not seen_first_entry:
                header_comments.append(line)
            continue

        seen_first_entry = True
        if "=" in stripped:
            k, v = stripped.split("=", 1)
            rows.append({"key": k.strip(), "value": v.strip()})
        else:
            rows.append({"key": stripped, "value": ""})

    return header_comments, rows


def save_dict_file_entries(
    dict_path: str | Path,
    header_comments: list[str],
    rows: list[dict[str, str]],
) -> Path:
    """Ghi lại danh sách `Key=Value` đã chỉnh sửa trên giao diện vào file `.md` / `.txt`."""
    out = Path(dict_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out_lines: list[str] = list(header_comments)
    if out_lines and out_lines[-1].strip() != "":
        out_lines.append("")

    for r in rows:
        k = r.get("key", "").strip()
        v = r.get("value", "").strip()
        if not k:
            continue
        out_lines.append(f"{k}={v}" if v else k)

    out.write_text("\n".join(out_lines) + ("\n" if out_lines else ""), encoding="utf-8")
    return out
