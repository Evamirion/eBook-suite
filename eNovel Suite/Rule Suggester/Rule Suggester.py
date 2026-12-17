import os
import re
import sys
import html
import json
import ctypes
import zipfile
import posixpath
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from bisect import bisect_right
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox
from collections import Counter, defaultdict

if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
WORD_DATA_DIR = os.path.join(ROOT_DIR, "WordData") if os.path.isdir(os.path.join(ROOT_DIR, "WordData")) else BASE_DIR
SETTINGS_FILE = os.path.join(BASE_DIR, "rule_suggester_settings.json")

SUFFIX_MAP = {
    "zh": {
        "<ne>": {
            "先生": "{0} tiên sinh", "小姐": "{0} tiểu thư", "公子": "{0} công tử",
            "前辈": "{0} tiền bối", "长老": "{0} trưởng lão", "宗主": "{0} tông chủ",
            "掌门": "{0} chưởng môn", "城主": "{0} thành chủ", "陛下": "{0} bệ hạ",
            "殿下": "{0} điện hạ", "大人": "{0} đại nhân", "道友": "{0} đạo hữu",
            "真人": "{0} chân nhân", "天尊": "{0} thiên tôn", "剑圣": "{0} kiếm thánh",
            "魔尊": "{0} ma tôn", "师兄": "{0} sư huynh", "师姐": "{0} sư tỷ",
            "师弟": "{0} sư đệ", "师妹": "{0} sư muội", "师父": "{0} sư phụ",
            "师尊": "{0} sư tôn", "少爷": "{0} thiếu gia", "少主": "{0} thiếu chủ",
            "圣女": "{0} thánh nữ", "圣子": "{0} thánh tử", "老祖": "{0} lão tổ",
            "道长": "{0} đạo trưởng", "仙子": "{0} tiên tử", "仙帝": "{0} tiên đế",
            "神帝": "{0} thần đế", "魔帝": "{0} ma đế", "大帝": "{0} đại đế",
            "尊者": "{0} tôn giả", "阁下": "{0} các hạ", "大师": "{0} đại sư",
            "夫人": "{0} phu nhân", "王爷": "{0} vương gia", "将军": "{0} tướng quân",
            "法师": "{0} pháp sư", "导师": "{0} đạo sư", "院长": "{0} viện trưởng",
            "会长": "{0} hội trưởng", "阁主": "{0} các chủ", "楼主": "{0} lâu chủ",
            "殿主": "{0} điện chủ", "宫主": "{0} cung chủ", "谷主": "{0} cốc chủ",
            "岛主": "{0} đảo chủ", "庄主": "{0} trang chủ", "帮主": "{0} bang chủ",
            "盟主": "{0} minh chủ", "教主": "{0} giáo chủ", "家主": "{0} gia chủ",
            "族长": "{0} tộc trưởng", "护法": "{0} hộ pháp", "执事": "{0} chấp sự",
            "供奉": "{0} cung phụng", "老怪": "{0} lão quái", "老魔": "{0} lão ma",
            "皇帝": "{0} hoàng đế", "皇后": "{0} hoàng hậu", "皇子": "{0} hoàng tử",
            "公主": "{0} công chúa", "太子": "{0} thái tử", "王妃": "{0} vương phi",
            "沉声道": "{0} trầm giọng nói", "冷冷道": "{0} lạnh lùng nói",
            "苦笑道": "{0} cười khổ nói", "微笑道": "{0} mỉm cười nói",
            "淡然道": "{0} đạm nhiên nói", "冷笑道": "{0} cười lạnh nói",
            "摇头道": "{0} lắc đầu nói", "淡淡道": "{0} nhàn nhạt nói",
            "叹息道": "{0} thở dài nói", "喃喃道": "{0} lẩm bẩm nói",
            "沉吟道": "{0} trầm ngâm nói", "点头道": "{0} gật đầu nói",
            "皱眉道": "{0} nhíu mày nói", "邪笑道": "{0} tà cười nói",
            "怒吼道": "{0} giận dữ hét", "低声道": "{0} thấp giọng nói",
            "缓缓道": "{0} chậm rãi nói", "冷哼道": "{0} hừ lạnh nói",
            "大笑道": "{0} cười to nói", "开口道": "{0} mở miệng nói",
            "抱拳道": "{0} chắp tay nói", "拱手道": "{0} chắp tay nói",
        },
        "<location>": {
            "城": "thành {0}", "镇": "trấn {0}", "村": "thôn {0}", "市": "thành phố {0}",
            "山": "núi {0}", "峰": "đỉnh {0}", "谷": "cốc {0}", "海": "biển {0}",
            "江": "giang {0}", "河": "hà {0}", "湖": "hồ {0}", "岛": "đảo {0}",
            "域": "vực {0}", "界": "giới {0}", "州": "châu {0}", "郡": "quận {0}",
            "县": "huyện {0}", "国": "nước {0}", "关": "ải {0}", "岭": "lĩnh {0}",
            "崖": "nhai {0}", "渊": "vực sâu {0}", "林": "rừng {0}", "森林": "rừng rậm {0}",
            "沙漠": "sa mạc {0}", "平原": "đồng bằng {0}", "山脉": "dãy núi {0}",
            "峡谷": "hẻm núi {0}", "洞府": "động phủ {0}", "秘境": "bí cảnh {0}",
            "禁地": "cấm địa {0}", "遗迹": "di tích {0}", "深渊": "thâm uyên {0}",
            "大陆": "đại lục {0}", "位面": "vị diện {0}", "星域": "tinh vực {0}",
            "王国": "vương quốc {0}", "帝国": "đế quốc {0}", "公国": "công quốc {0}",
        },
        "<skill>": {
            "剑诀": "kiếm quyết {0}", "剑法": "kiếm pháp {0}", "剑术": "kiếm thuật {0}",
            "剑阵": "kiếm trận {0}", "刀法": "đao pháp {0}", "刀诀": "đao quyết {0}",
            "功法": "công pháp {0}", "心法": "tâm pháp {0}", "神通": "thần thông {0}",
            "秘术": "bí thuật {0}", "秘法": "bí pháp {0}", "禁术": "cấm thuật {0}",
            "仙法": "tiên pháp {0}", "仙术": "tiên thuật {0}", "道法": "đạo pháp {0}",
            "魔功": "ma công {0}", "神功": "thần công {0}", "圣法": "thánh pháp {0}",
            "宝术": "bảo thuật {0}", "拳法": "quyền pháp {0}", "掌法": "chưởng pháp {0}",
            "指法": "chỉ pháp {0}", "腿法": "thối pháp {0}", "枪法": "thương pháp {0}",
            "身法": "thân pháp {0}", "步法": "bộ pháp {0}", "遁术": "độn thuật {0}",
            "阵法": "trận pháp {0}", "大阵": "đại trận {0}", "法诀": "pháp quyết {0}",
            "真经": "chân kinh {0}", "心经": "tâm kinh {0}", "秘典": "bí điển {0}",
            "魔法": "ma pháp {0}", "禁咒": "cấm chú {0}", "奥义": "áo nghĩa {0}",
            "领域": "lĩnh vực {0}", "战技": "chiến kỹ {0}", "斗技": "đấu kỹ {0}",
            "武技": "võ kỹ {0}", "绝学": "tuyệt học {0}", "绝技": "tuyệt kỹ {0}",
        },
        "<item>": {
            "丹": "đan {0}", "丹药": "đan dược {0}", "神丹": "thần đan {0}",
            "仙丹": "tiên đan {0}", "灵丹": "linh đan {0}", "仙药": "tiên dược {0}",
            "神药": "thần dược {0}", "灵药": "linh dược {0}", "圣药": "thánh dược {0}",
            "灵草": "linh thảo {0}", "仙草": "tiên thảo {0}", "神草": "thần thảo {0}",
            "灵果": "linh quả {0}", "仙果": "tiên quả {0}", "灵石": "linh thạch {0}",
            "仙石": "tiên thạch {0}", "晶石": "tinh thạch {0}", "魔晶": "ma tinh {0}",
            "魔核": "ma hạch {0}", "妖丹": "yêu đan {0}", "内丹": "nội đan {0}",
            "神兵": "thần binh {0}", "法宝": "pháp bảo {0}", "灵宝": "linh bảo {0}",
            "至宝": "chí bảo {0}", "古宝": "cổ bảo {0}", "秘宝": "bí bảo {0}",
            "神器": "thần khí {0}", "仙器": "tiên khí {0}", "灵器": "linh khí {0}",
            "圣器": "thánh khí {0}", "魔器": "ma khí {0}", "法器": "pháp khí {0}",
            "灵剑": "linh kiếm {0}", "飞剑": "phi kiếm {0}", "神剑": "thần kiếm {0}",
            "魔剑": "ma kiếm {0}", "宝典": "bảo điển {0}", "玉简": "ngọc giản {0}",
            "符箓": "phù lục {0}", "玉符": "ngọc phù {0}", "战甲": "chiến giáp {0}",
            "宝甲": "bảo giáp {0}", "令牌": "lệnh bài {0}", "玉佩": "ngọc bội {0}",
            "阵盘": "trận bàn {0}", "丹炉": "đan lô {0}", "药鼎": "dược đỉnh {0}",
            "魔杖": "ma trượng {0}", "法杖": "pháp trượng {0}", "卷轴": "quyển trục {0}",
            "药剂": "dược tề {0}", "魔药": "ma dược {0}",
        },
        "<sect>": {
            "宗": "tông {0}", "神宗": "thần tông {0}", "仙宗": "tiên tông {0}",
            "魔宗": "ma tông {0}", "剑宗": "kiếm tông {0}", "派": "phái {0}",
            "剑派": "kiếm phái {0}", "门": "môn {0}", "仙门": "tiên môn {0}",
            "帮": "bang {0}", "盟": "minh {0}", "联盟": "liên minh {0}",
            "教": "giáo {0}", "阁": "các {0}", "殿": "điện {0}",
            "神殿": "thần điện {0}", "圣殿": "thánh điện {0}", "楼": "lâu {0}",
            "府": "phủ {0}", "王府": "vương phủ {0}", "宫": "cung {0}",
            "仙宫": "tiên cung {0}", "神宫": "thần cung {0}", "皇宫": "hoàng cung {0}",
            "世家": "thế gia {0}", "家族": "gia tộc {0}", "公会": "công hội {0}",
            "商会": "thương hội {0}", "协会": "hiệp hội {0}", "山庄": "sơn trang {0}",
            "家庄": "gia trang {0}", "圣地": "thánh địa {0}", "学院": "học viện {0}",
            "书院": "thư viện {0}", "武院": "võ viện {0}", "王朝": "vương triều {0}",
            "皇朝": "hoàng triều {0}", "神朝": "thần triều {0}", "联邦": "liên bang {0}",
            "军团": "quân đoàn {0}", "骑士团": "kỵ sĩ đoàn {0}", "佣兵团": "đoàn lính đánh thuê {0}",
            "镖局": "tiêu cục {0}", "钱庄": "tiền trang {0}", "拍卖行": "đấu giá hành {0}",
            "集团": "tập đoàn {0}", "公司": "công ty {0}",
        }
    },
    "ja": {
        "<ne>": {
            "さん": "{0}-san", "様": "{0}-sama", "さま": "{0}-sama",
            "ちゃん": "{0}-chan", "くん": "{0}-kun", "君": "{0}-kun",
            "殿": "{0}-dono", "先生": "{0} sensei", "先輩": "{0} senpai",
            "後輩": "{0} kouhai", "会長": "{0} hội trưởng", "団長": "{0} đoàn trưởng",
            "隊長": "{0} đội trưởng", "魔導師": "{0} ma đạo sư", "勇者": "{0} dũng giả",
            "聖女": "{0} thánh nữ", "騎士": "{0} kỵ sĩ", "剣聖": "{0} kiếm thánh",
            "国王": "{0} quốc vương", "王女": "{0} công chúa", "王子": "{0} hoàng tử",
            "皇帝": "{0} hoàng đế", "陛下": "{0} bệ hạ", "殿下": "{0} điện hạ",
            "公爵": "{0} công tước", "侯爵": "{0} hầu tước", "伯爵": "{0} bá tước",
            "魔王": "{0} ma vương", "女神": "{0} nữ thần", "師匠": "{0} sư phụ",
        },
        "<location>": {
            "市": "thành phố {0}", "町": "thị trấn {0}", "村": "thôn {0}",
            "城": "thành {0}", "王都": "vương đô {0}", "帝都": "đế đô {0}",
            "王国": "vương quốc {0}", "帝国": "đế quốc {0}", "大陸": "đại lục {0}",
            "島": "đảo {0}", "山": "núi {0}", "森": "rừng {0}",
            "ダンジョン": "hầm ngục {0}", "迷宮": "mê cung {0}", "遺跡": "di tích {0}",
        },
        "<skill>": {
            "スキル": "kỹ năng {0}", "魔法": "ma pháp {0}", "魔術": "ma thuật {0}",
            "禁呪": "cấm chú {0}", "剣技": "kiếm kỹ {0}", "奥義": "áo nghĩa {0}",
            "必殺技": "tất sát kỹ {0}", "結界": "kết giới {0}", "固有スキル": "kỹ năng cố hữu {0}",
        },
        "<item>": {
            "剣": "kiếm {0}", "聖剣": "thánh kiếm {0}", "魔剣": "ma kiếm {0}",
            "刀": "đao {0}", "盾": "khiên {0}", "鎧": "giáp {0}",
            "指輪": "nhẫn {0}", "ポーション": "thuốc hồi phục {0}", "魔導書": "ma đạo thư {0}",
            "魔石": "ma thạch {0}", "神器": "thần khí {0}",
        },
        "<sect>": {
            "ギルド": "công hội {0}", "協会": "hiệp hội {0}", "商会": "thương hội {0}",
            "学園": "học viện {0}", "学院": "học viện {0}", "騎士団": "kỵ sĩ đoàn {0}",
            "教団": "giáo đoàn {0}", "一族": "gia tộc {0}", "流派": "lưu phái {0}",
        }
    },
    "ko": {
        "<ne>": {
            "씨": "{0}-ssi", "님": "{0}-nim", "선배": "{0} tiền bối",
            "후배": "{0} hậu bối", "형": "{0} huynh", "형님": "{0} huynh trưởng",
            "누나": "{0} tỷ", "오빠": "{0} ca", "언니": "{0} tỷ",
            "사부": "{0} sư phụ", "장로": "{0} trưởng lão", "문주": "{0} môn chủ",
            "가주": "{0} gia chủ", "맹주": "{0} minh chủ", "회장": "{0} hội trưởng",
            "길드장": "{0} hội trưởng công hội", "단장": "{0} đoàn trưởng",
            "대장": "{0} đội trưởng", "교수": "{0} giáo sư", "박사": "{0} tiến sĩ",
            "헌터": "{0} thợ săn", "각성자": "{0} người thức tỉnh",
            "마법사": "{0} pháp sư", "황제": "{0} hoàng đế", "공작": "{0} công tước",
            "백작": "{0} bá tước", "폐하": "{0} bệ hạ", "전하": "{0} điện hạ",
        },
        "<location>": {
            "시": "thành phố {0}", "마을": "làng {0}", "성": "thành {0}",
            "왕국": "vương quốc {0}", "제국": "đế quốc {0}", "대륙": "đại lục {0}",
            "던전": "hầm ngục {0}", "게이트": "cổng {0}", "탑": "tháp {0}",
            "산맥": "dãy núi {0}", "숲": "rừng {0}", "신전": "thần điện {0}",
        },
        "<skill>": {
            "스킬": "kỹ năng {0}", "마법": "ma pháp {0}", "검법": "kiếm pháp {0}",
            "권법": "quyền pháp {0}", "무공": "võ công {0}", "심법": "tâm pháp {0}",
            "오의": "áo nghĩa {0}", "오라": "hào quang {0}", "권능": "quyền năng {0}",
        },
        "<item>": {
            "검": "kiếm {0}", "성검": "thánh kiếm {0}", "마검": "ma kiếm {0}",
            "단검": "đoản kiếm {0}", "방패": "khiên {0}", "갑옷": "giáp {0}",
            "반지": "nhẫn {0}", "포션": "thuốc hồi phục {0}", "비급": "bí kíp {0}",
            "마석": "ma thạch {0}", "아티팩트": "tạo vật cổ đại {0}",
        },
        "<sect>": {
            "길드": "công hội {0}", "협회": "hiệp hội {0}", "문파": "môn phái {0}",
            "가문": "gia tộc {0}", "세가": "thế gia {0}", "종파": "tông phái {0}",
            "아카데미": "học viện {0}", "기사단": "kỵ sĩ đoàn {0}", "교단": "giáo đoàn {0}",
            "상단": "thương đoàn {0}", "그룹": "tập đoàn {0}",
        }
    }
}

CONTEXT_TRIGGERS = {
    "zh": [
        (re.compile(r"(?:施展|使出|催动|运转|修炼)([一-龥]{2,6})(?:！|。|，|”)"), "<skill>"),
        (re.compile(r"(?:加入|拜入|创建|创立|灭掉)([一-龥]{2,5})(?:。|，|！|后|之)"), "<sect>"),
        (re.compile(r"(?:前往|赶往|抵达|来到|离开|踏入)([一-龥]{2,5})(?:。|，|！|后|之)"), "<location>"),
        (re.compile(r"(?:服用|吞服|炼化|祭出|拔出)(?:一[枚颗株柄把口道张块])?([一-龥]{2,6})(?:。|，|！)"), "<item>"),
    ]
}

STOP_PREFIXES_ZH = {
    "这个", "那个", "这些", "那些", "所有", "许多", "很多", "一些", "每个", "各位",
    "本座", "老夫", "在下", "贫道", "晚辈", "弟子", "属下", "奴婢", "微臣", "末将",
    "他们", "她们", "我们", "你们", "自己", "别人", "众人", "大家", "有人", "无人",
    "什么", "怎么", "为何", "如此", "这样", "那样", "一样", "不同", "普通", "一般",
    "真正", "所谓", "传说", "整个", "全部", "第一", "第二", "第三", "无数", "不少",
    "肮脏", "他的", "她的", "我的", "你的", "它的", "脸前", "眼前", "面前", "身后",
    "手指", "喉咙", "心中", "脑海", "身体", "双手", "双眼", "脚步", "声音"
}

STOP_CHARS_ZH = set("的了着过在他她它们我你这那哪谁什么怎么把被让给向往从到和与及并或但而却就都也还又再更最很太真好")

RE_KO_DETECT = re.compile(r"[가-힯]")
RE_JA_DETECT = re.compile(r"[぀-ヿ]")
RE_ZH_DETECT = re.compile(r"[一-鿿]")
RE_TAG_PREFIX = re.compile(r"^<[a-z]+>")
RE_TAG_ANY = re.compile(r"<[a-z]+>")


def _build_combined_suffix_patterns():
    """Biên dịch sẵn regex gộp theo từng (ngôn ngữ, nhóm) để quét nhanh."""
    compiled = {}
    for lang, tag_map in SUFFIX_MAP.items():
        compiled[lang] = {}
        for tag, suffix_dict in tag_map.items():
            sorted_suffixes = sorted(suffix_dict.keys(), key=len, reverse=True)
            alt = "|".join(re.escape(s) for s in sorted_suffixes)
            if lang == "zh":
                pat = re.compile(rf"([一-龥]{{2,4}})({alt})")
            elif lang == "ja":
                pat = re.compile(rf"([一-龥ァ-ヴー・]{{2,8}})({alt})")
            else:
                pat = re.compile(rf"([가-힣]{{2,5}})\s?({alt})")
            compiled[lang][tag] = pat
    return compiled


COMPILED_SUFFIX_PATTERNS = _build_combined_suffix_patterns()

TAG_COLORS = {
    "<ne>": ("#1D4ED8", "#EFF6FF"),
    "<location>": ("#047857", "#ECFDF5"),
    "<skill>": ("#6D28D9", "#F5F3FF"),
    "<item>": ("#B45309", "#FFFBEB"),
    "<sect>": ("#BE123C", "#FFF1F2"),
}

TAG_COLORS_DARK = {
    "<ne>": ("#93C5FD", "#1E3A8A"),
    "<location>": ("#6EE7B7", "#064E3B"),
    "<skill>": ("#C4B5FD", "#4C1D95"),
    "<item>": ("#FCD34D", "#78350F"),
    "<sect>": ("#F9A8D4", "#831843"),
}


def split_matched_example(lhs: str, ex: str):
    """Tách cụm ví dụ thành (tiền_tố_cố_định, cụm_đáp_ứng_{0}, hậu_tố_cố_định)."""
    m = RE_TAG_ANY.search(lhs)
    if not m:
        return ("", ex, "")
    pre_rule = lhs[:m.start()]
    suf_rule = lhs[m.end():]

    start_idx = len(pre_rule) if pre_rule and ex.startswith(pre_rule) else 0
    end_idx = len(ex) - len(suf_rule) if suf_rule and ex.endswith(suf_rule) else len(ex)
    if end_idx < start_idx:
        return ("", ex, "")
    return (ex[:start_idx], ex[start_idx:end_idx], ex[end_idx:])


class _EpubHTMLTextExtractor(HTMLParser):
    """Trích xuất văn bản thuần từ XHTML/HTML trong EPUB, tự loại bỏ ruby (<rt>/<rp>), script và style."""

    BLOCK_TAGS = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "blockquote", "section"}
    SKIP_TAGS = {"script", "style", "head", "rt", "rp"}

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self._parts = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and tag in self.BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
        elif self._skip_depth == 0 and tag in self.BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def handle_entityref(self, name):
        if self._skip_depth == 0:
            self._parts.append(html.unescape(f"&{name};"))

    def handle_charref(self, name):
        if self._skip_depth == 0:
            self._parts.append(html.unescape(f"&#{name};"))

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [line.strip() for line in raw.splitlines()]
        cleaned = "\n".join(line for line in lines if line)
        return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def extract_epub_chapters(filepath: str):
    """Đọc file .epub bằng thư viện chuẩn, trả về danh sách (tên_chương, nội_dung_text)."""
    chapters = []
    with zipfile.ZipFile(filepath, "r") as zf:
        names = set(zf.namelist())
        opf_path = None

        if "META-INF/container.xml" in names:
            try:
                c_xml = ET.fromstring(zf.read("META-INF/container.xml"))
                for elem in c_xml.iter():
                    if elem.tag.endswith("rootfile") and elem.attrib.get("full-path"):
                        opf_path = elem.attrib["full-path"]
                        break
            except Exception:
                opf_path = None

        if not opf_path or opf_path not in names:
            opf_candidates = sorted(n for n in names if n.lower().endswith(".opf"))
            opf_path = opf_candidates[0] if opf_candidates else None

        ordered_files = []
        if opf_path and opf_path in names:
            try:
                opf_dir = posixpath.dirname(opf_path)
                opf_root = ET.fromstring(zf.read(opf_path))
                manifest = {}
                for elem in opf_root.iter():
                    if elem.tag.endswith("item"):
                        iid = elem.attrib.get("id")
                        href = elem.attrib.get("href")
                        mtype = elem.attrib.get("media-type", "")
                        if iid and href:
                            manifest[iid] = (href, mtype)
                for elem in opf_root.iter():
                    if elem.tag.endswith("itemref"):
                        idref = elem.attrib.get("idref")
                        if idref in manifest:
                            href, mtype = manifest[idref]
                            if "html" in mtype or href.lower().endswith((".xhtml", ".html", ".htm")):
                                full_href = posixpath.normpath(posixpath.join(opf_dir, urllib.parse.unquote(href)))
                                if full_href in names:
                                    ordered_files.append(full_href)
            except Exception:
                ordered_files = []

        if not ordered_files:
            ordered_files = sorted(
                n for n in names
                if n.lower().endswith((".xhtml", ".html", ".htm"))
                and not posixpath.basename(n).startswith(".")
            )

        for ch_path in ordered_files:
            raw_bytes = zf.read(ch_path)
            text_html = None
            for enc in ("utf-8", "utf-8-sig", "gb18030", "shift_jis", "euc-kr"):
                try:
                    text_html = raw_bytes.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text_html is None:
                text_html = raw_bytes.decode("utf-8", errors="ignore")

            parser = _EpubHTMLTextExtractor()
            parser.feed(text_html)
            parser.close()
            plain = parser.get_text()
            if plain:
                first_line = plain.splitlines()[0][:50]
                chapters.append((first_line or posixpath.basename(ch_path), plain))

    return chapters


def _set_windows_titlebar_dark(window, dark: bool):
    if sys.platform != "win32":
        return
    try:
        from ctypes import wintypes
        window.update_idletasks()
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi

        wid = window.winfo_id()
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        hwnd = user32.GetAncestor(wid, 2) or user32.GetParent(wid) or wid  # GA_ROOT = 2

        dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

        val = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))

        # Windows 11 fallback: đặt trực tiếp màu thanh tiêu đề & chữ tiêu đề (BGR)
        cap_color = ctypes.c_uint32(0x0027211E if dark else 0xFFFFFFFF)  # #1E2127 or default
        txt_color = ctypes.c_uint32(0x00F0E8E2 if dark else 0xFFFFFFFF)  # #E2E8F0 or default
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_color), ctypes.sizeof(cap_color))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(txt_color), ctypes.sizeof(txt_color))

        # Ép Windows vẽ lại khung non-client ngay lập tức
        SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FLAGS)
    except Exception:
        pass


def _read_win32_clipboard_text():
    """Fallback đọc Unicode text trực tiếp từ Win32 Clipboard khi Tkinter clipboard_get bị lỗi."""
    if sys.platform != "win32":
        return None
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


class SortableRuleTable(ttk.Frame):
    """Bảng quy tắc hỗ trợ bôi đậm từng phần, kéo giãn cột, cuộn 2 chiều và bấm tiêu đề để sắp xếp."""

    ROW_HEIGHT = 28
    HEADER_HEIGHT = 30
    DIVIDER_WIDTH = 5

    def __init__(self, parent, on_select=None, on_toggle=None, on_double_click=None, on_sort=None, on_change_tag=None):
        super().__init__(parent)
        self.on_select = on_select
        self.on_toggle = on_toggle
        self.on_double_click = on_double_click
        self.on_sort = on_sort
        self.on_change_tag = on_change_tag

        self.items = []
        self.selected_rows = set()
        self.anchor_row = None
        self.hover_row = None
        self.sort_col = "freq"
        self.sort_reverse = True
        self._manual_resized = False
        self._drag_col_idx = None
        self._drag_start_x = 0
        self._drag_start_w = 0

        self.columns = [
            {"key": "select", "label": "Chọn", "width": 48, "min_width": 44, "ratio": 0.05},
            {"key": "tag", "label": "Nhóm", "width": 90, "min_width": 76, "ratio": 0.10},
            {"key": "rule", "label": "Quy tắc đề xuất (Rule)", "width": 220, "min_width": 140, "ratio": 0.24},
            {"key": "freq", "label": "Lặp", "width": 48, "min_width": 40, "ratio": 0.05},
            {"key": "sample", "label": "Ví dụ & Phiên âm Hán-Việt", "width": 320, "min_width": 180, "ratio": 0.36},
            {"key": "trans", "label": "Dịch nghĩa", "width": 180, "min_width": 120, "ratio": 0.20},
        ]

        self.font_normal = tkfont.Font(family="Microsoft YaHei", size=12)
        self.font_bold = tkfont.Font(family="Microsoft YaHei", size=12, weight="bold")
        self.font_ui = tkfont.Font(family="Segoe UI", size=12)
        self.font_badge = tkfont.Font(family="Segoe UI", size=11)
        self.font_header = tkfont.Font(family="Segoe UI", size=10, weight="bold")

        self._theme = "light"
        self._palette = self._get_palette("light")

        self._build_widgets()
        self._update_header_labels()

    @staticmethod
    def _get_palette(theme: str) -> dict:
        if theme == "dark":
            return {
                "header_frame_bg": "#181B20",
                "header_bg": "#232832",
                "header_fg": "#E2E8F0",
                "header_active_bg": "#2D3442",
                "header_active_fg": "#FFFFFF",
                "divider_bg": "#334155",
                "canvas_bg": "#14171C",
                "canvas_border": "#2D333F",
                "row_even": "#14171C",
                "row_odd": "#1B1F26",
                "row_hover": "#252C38",
                "row_selected": "#1E3A8A",
                "grid_line": "#2D333F",
                "checkbox_bg": "#1E2127",
                "checkbox_border": "#64748B",
                "text_rule": "#E2E8F0",
                "text_freq": "#CBD5E1",
                "text_sample": "#CBD5E1",
                "text_bold": "#60A5FA",
                "text_trans": "#34D399",
                "empty_fg": "#94A3B8",
                "tag_colors": TAG_COLORS_DARK,
            }
        return {
            "header_frame_bg": "#E2E8F0",
            "header_bg": "#F1F5F9",
            "header_fg": "#1E293B",
            "header_active_bg": "#E2E8F0",
            "header_active_fg": "#0F172A",
            "divider_bg": "#CBD5E1",
            "canvas_bg": "#FFFFFF",
            "canvas_border": "#CBD5E1",
            "row_even": "#FFFFFF",
            "row_odd": "#F8FAFC",
            "row_hover": "#EFF6FF",
            "row_selected": "#DBEAFE",
            "grid_line": "#E2E8F0",
            "checkbox_bg": "#FFFFFF",
            "checkbox_border": "#94A3B8",
            "text_rule": "#111827",
            "text_freq": "#334155",
            "text_sample": "#1F2937",
            "text_bold": "#0B5394",
            "text_trans": "#0F766E",
            "empty_fg": "#64748B",
            "tag_colors": TAG_COLORS,
        }

    def set_theme(self, theme: str):
        self._theme = "dark" if theme == "dark" else "light"
        p = self._get_palette(self._theme)
        self._palette = p
        self.header_frame.configure(bg=p["header_frame_bg"])
        for btn in self.header_buttons.values():
            btn.configure(
                bg=p["header_bg"],
                fg=p["header_fg"],
                activebackground=p["header_active_bg"],
                activeforeground=p["header_active_fg"],
            )
        for div in self.header_dividers:
            div.configure(bg=p["divider_bg"])
        self.canvas.configure(bg=p["canvas_bg"], highlightbackground=p["canvas_border"])
        self.redraw()

    def _build_widgets(self):
        self.header_frame = tk.Frame(self, height=self.HEADER_HEIGHT, bg="#E2E8F0")
        self.header_frame.pack(fill=tk.X, side=tk.TOP)
        self.header_frame.pack_propagate(False)

        self.header_buttons = {}
        self.header_dividers = []
        for idx, col in enumerate(self.columns):
            btn = tk.Button(
                self.header_frame,
                text=col["label"],
                font=self.font_header,
                bg="#F1F5F9",
                fg="#1E293B",
                activebackground="#E2E8F0",
                activeforeground="#0F172A",
                relief=tk.FLAT,
                bd=0,
                cursor="hand2",
                command=lambda k=col["key"]: self._handle_header_click(k),
            )
            self.header_buttons[col["key"]] = btn

            div = tk.Frame(self.header_frame, bg="#CBD5E1", cursor="sb_h_double_arrow")
            div.bind("<ButtonPress-1>", lambda e, i=idx: self._start_col_resize(e, i))
            div.bind("<B1-Motion>", self._do_col_resize)
            div.bind("<ButtonRelease-1>", self._end_col_resize)
            self.header_dividers.append(div)

        body_frame = ttk.Frame(self)
        body_frame.pack(fill=tk.BOTH, expand=True)

        self.v_scroll = ttk.Scrollbar(body_frame, orient=tk.VERTICAL)
        self.v_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.h_scroll = ttk.Scrollbar(self, orient=tk.HORIZONTAL)
        self.h_scroll.pack(side=tk.BOTTOM, fill=tk.X)

        self.canvas = tk.Canvas(
            body_frame,
            bg="#FFFFFF",
            highlightthickness=1,
            highlightbackground="#CBD5E1",
            yscrollcommand=self._on_yscroll,
            xscrollcommand=self._on_xscroll,
            takefocus=True,
        )
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.v_scroll.config(command=self._yview_command)
        self.h_scroll.config(command=self._xview_command)

        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Double-1>", self._on_double_click)
        self.canvas.bind("<Button-3>", self._on_right_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind("<Button-4>", lambda e: self._scroll_units(-3))
        self.canvas.bind("<Button-5>", lambda e: self._scroll_units(3))
        self.canvas.bind("<Up>", lambda e: self._move_selection(-1))
        self.canvas.bind("<Down>", lambda e: self._move_selection(1))
        self.canvas.bind("<space>", self._toggle_selected_checkboxes)
        self.canvas.bind("<Control-a>", self._select_all_rows)

    def _start_col_resize(self, event, col_idx: int):
        self._drag_col_idx = col_idx
        self._drag_start_x = event.x_root
        self._drag_start_w = self.columns[col_idx]["width"]
        self._manual_resized = True

    def _do_col_resize(self, event):
        if self._drag_col_idx is None:
            return
        col = self.columns[self._drag_col_idx]
        delta = event.x_root - self._drag_start_x
        new_w = max(col["min_width"], self._drag_start_w + delta)
        col["width"] = new_w
        self._layout_headers(self.canvas.winfo_width())
        self._update_scrollregion()
        self.redraw()

    def _end_col_resize(self, event):
        self._drag_col_idx = None

    def _layout_headers(self, total_width: int):
        if not self._manual_resized and total_width > 200:
            used_w = 0
            for idx, c in enumerate(self.columns):
                if idx < len(self.columns) - 1:
                    w = max(c["min_width"], int(total_width * c["ratio"]))
                    c["width"] = w
                    used_w += w
                else:
                    c["width"] = max(c["min_width"], total_width - used_w)

        x_offset = int(self.canvas.canvasx(0)) if self.canvas.winfo_width() > 1 else 0
        x = 0
        for idx, col in enumerate(self.columns):
            w = col["width"]
            col["_x"] = x
            col["_w"] = w
            draw_x = x - x_offset
            btn = self.header_buttons[col["key"]]
            btn.place(x=draw_x, y=0, width=max(1, w - 2), height=self.HEADER_HEIGHT - 1)
            div = self.header_dividers[idx]
            div.place(x=draw_x + w - 3, y=2, width=self.DIVIDER_WIDTH, height=self.HEADER_HEIGHT - 5)
            div.lift()
            x += w
        self._content_width = x

    def set_font_size(self, size: int):
        size = max(8, min(22, int(size)))
        self.font_normal.configure(size=size)
        self.font_bold.configure(size=size)
        self.font_ui.configure(size=size)
        self.font_badge.configure(size=max(8, size - 1))
        self.ROW_HEIGHT = max(24, int(size * 2.4) + 4)
        self._update_scrollregion()
        self.redraw()

    def _update_header_labels(self):
        for col in self.columns:
            key = col["key"]
            arrow = ""
            if key == self.sort_col:
                arrow = " ▼" if self.sort_reverse else " ▲"
            self.header_buttons[key].config(text=f"{col['label']}{arrow}")

    def _handle_header_click(self, col_key: str):
        if self.sort_col == col_key:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_col = col_key
            self.sort_reverse = col_key in ("freq", "select")
        self._update_header_labels()
        if self.on_sort:
            self.on_sort(self.sort_col, self.sort_reverse)

    def set_items(self, items, preserve_selected_objs=None):
        self.items = items
        if preserve_selected_objs:
            self.selected_rows = {i for i, it in enumerate(items) if it in preserve_selected_objs}
        else:
            self.selected_rows.clear()
            self.anchor_row = None
        self.hover_row = None
        self._update_scrollregion()
        self.redraw()

    def get_selected_items(self):
        return [self.items[i] for i in sorted(self.selected_rows) if 0 <= i < len(self.items)]

    def _update_scrollregion(self):
        w = max(self.canvas.winfo_width(), getattr(self, "_content_width", 880))
        h = max(self.canvas.winfo_height(), len(self.items) * self.ROW_HEIGHT)
        self.canvas.configure(scrollregion=(0, 0, w, h))

    def _on_yscroll(self, first, last):
        self.v_scroll.set(first, last)
        self.redraw()

    def _on_xscroll(self, first, last):
        self.h_scroll.set(first, last)
        self._layout_headers(self.canvas.winfo_width())
        self.redraw()

    def _yview_command(self, *args):
        self.canvas.yview(*args)
        self.redraw()

    def _xview_command(self, *args):
        self.canvas.xview(*args)
        self._layout_headers(self.canvas.winfo_width())
        self.redraw()

    def _scroll_units(self, units: int):
        self.canvas.yview_scroll(units, "units")
        self.redraw()

    def _on_mousewheel(self, event):
        step = -3 if event.delta > 0 else 3
        self._scroll_units(step)

    def _on_canvas_configure(self, event):
        self._layout_headers(event.width)
        self._update_scrollregion()
        self.redraw()

    def _truncate_text(self, text: str, font_obj: tkfont.Font, max_width: int) -> str:
        if max_width <= 8:
            return ""
        if font_obj.measure(text) <= max_width:
            return text
        ellipsis = "..."
        ew = font_obj.measure(ellipsis)
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font_obj.measure(text[:mid]) + ew <= max_width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + ellipsis if lo > 0 else ""

    def redraw(self):
        self.canvas.delete("all")
        p = self._palette
        if not self.items:
            w = max(self.canvas.winfo_width(), 300)
            self.canvas.create_text(
                w // 2, 60,
                text="Chưa có quy tắc nào. Dán văn bản, mở file hoặc quét cả thư mục rồi bấm 'Phân tích & Đề xuất'.",
                font=self.font_ui, fill=p["empty_fg"], anchor="center"
            )
            return

        canvas_w = max(self.canvas.winfo_width(), getattr(self, "_content_width", 880))
        canvas_h = max(self.canvas.winfo_height(), 200)
        y_top = self.canvas.canvasy(0)
        first_idx = max(0, int(y_top // self.ROW_HEIGHT))
        last_idx = min(len(self.items) - 1, int((y_top + canvas_h) // self.ROW_HEIGHT) + 1)

        col0, col1, col2, col3, col4, col5 = self.columns

        for idx in range(first_idx, last_idx + 1):
            item = self.items[idx]
            y0 = idx * self.ROW_HEIGHT
            y1 = y0 + self.ROW_HEIGHT
            ym = (y0 + y1) // 2

            if idx in self.selected_rows:
                bg = p["row_selected"]
            elif idx == self.hover_row:
                bg = p["row_hover"]
            else:
                bg = p["row_even"] if idx % 2 == 0 else p["row_odd"]

            self.canvas.create_rectangle(0, y0, canvas_w, y1, fill=bg, outline="")
            self.canvas.create_line(0, y1 - 1, canvas_w, y1 - 1, fill=p["grid_line"])

            # Cột 0: Checkbox chọn
            cx = col0["_x"] + col0["_w"] // 2
            box_r = 7
            if item["selected"]:
                self.canvas.create_rectangle(
                    cx - box_r, ym - box_r, cx + box_r, ym + box_r,
                    fill="#2563EB", outline="#1D4ED8", width=1
                )
                self.canvas.create_line(
                    cx - 4, ym, cx - 1, ym + 3, cx + 5, ym - 4,
                    fill="#FFFFFF", width=2
                )
            else:
                self.canvas.create_rectangle(
                    cx - box_r, ym - box_r, cx + box_r, ym + box_r,
                    fill=p["checkbox_bg"], outline=p["checkbox_border"], width=1
                )

            # Cột 1: Nhóm (<ne>, <location>, ...) dạng badge nhẹ
            tag = item["tag"]
            fg_tag, bg_tag = p["tag_colors"].get(tag, (p["text_freq"], p["header_bg"]))
            tx = col1["_x"] + col1["_w"] // 2
            tw = min(col1["_w"] - 10, self.font_badge.measure(tag) + 12)
            if tw > 12:
                self.canvas.create_rectangle(
                    tx - tw // 2, ym - 10, tx + tw // 2, ym + 10,
                    fill=bg_tag, outline=""
                )
                self.canvas.create_text(tx, ym, text=tag, font=self.font_badge, fill=fg_tag, anchor="center")

            # Cột 2: Quy tắc đề xuất
            rule_x = col2["_x"] + 8
            rule_txt = self._truncate_text(item["rule"], self.font_normal, col2["_w"] - 14)
            self.canvas.create_text(rule_x, ym, text=rule_txt, font=self.font_normal, fill=p["text_rule"], anchor="w")

            # Cột 3: Tần suất lặp
            fx = col3["_x"] + col3["_w"] // 2
            self.canvas.create_text(fx, ym, text=str(item["freq"]), font=self.font_ui, fill=p["text_freq"], anchor="center")

            # Cột 4: Ví dụ & Phiên âm Hán-Việt
            sx = col4["_x"] + 8
            max_sx = col4["_x"] + col4["_w"] - 8
            segments = item.get("sample_segments") or [(item["sample"], False)]
            for seg_text, is_bold in segments:
                if not seg_text:
                    continue
                avail = max_sx - sx
                if avail <= 10:
                    break
                fnt = self.font_bold if is_bold else self.font_normal
                color = p["text_bold"] if is_bold else p["text_sample"]
                draw_txt = self._truncate_text(seg_text, fnt, avail)
                if not draw_txt:
                    break
                self.canvas.create_text(sx, ym, text=draw_txt, font=fnt, fill=color, anchor="w")
                sx += fnt.measure(draw_txt)
                if draw_txt != seg_text:
                    break

            # Cột 5: Dịch nghĩa
            trans_txt = item.get("trans", "")
            if trans_txt:
                trx = col5["_x"] + 8
                draw_trans = self._truncate_text(trans_txt, self.font_ui, col5["_w"] - 14)
                self.canvas.create_text(trx, ym, text=draw_trans, font=self.font_ui, fill=p["text_trans"], anchor="w")

    def _row_at_y(self, y: int):
        if not self.items:
            return None
        idx = int(self.canvas.canvasy(y) // self.ROW_HEIGHT)
        return idx if 0 <= idx < len(self.items) else None

    def _on_motion(self, event):
        idx = self._row_at_y(event.y)
        if idx != self.hover_row:
            self.hover_row = idx
            self.redraw()

    def _on_leave(self, event):
        if self.hover_row is not None:
            self.hover_row = None
            self.redraw()

    def _on_click(self, event):
        self.canvas.focus_set()
        idx = self._row_at_y(event.y)
        if idx is None:
            return

        cx = self.canvas.canvasx(event.x)
        col0 = self.columns[0]
        if col0["_x"] <= cx < col0["_x"] + col0["_w"]:
            self.items[idx]["selected"] = not self.items[idx]["selected"]
            self.redraw()
            if self.on_toggle:
                self.on_toggle()
            return

        ctrl = (event.state & 0x0004) != 0
        shift = (event.state & 0x0001) != 0

        if shift and self.anchor_row is not None:
            lo, hi = min(self.anchor_row, idx), max(self.anchor_row, idx)
            self.selected_rows = set(range(lo, hi + 1))
        elif ctrl:
            if idx in self.selected_rows:
                self.selected_rows.remove(idx)
            else:
                self.selected_rows.add(idx)
            self.anchor_row = idx
        else:
            self.selected_rows = {idx}
            self.anchor_row = idx

        self.redraw()
        if self.on_select:
            self.on_select(self.items[idx])

    def _on_double_click(self, event):
        idx = self._row_at_y(event.y)
        if idx is None:
            return
        cx = self.canvas.canvasx(event.x)
        col0 = self.columns[0]
        if col0["_x"] <= cx < col0["_x"] + col0["_w"]:
            return
        if self.on_double_click:
            self.on_double_click(self.items[idx])

    def _on_right_click(self, event):
        self.canvas.focus_set()
        idx = self._row_at_y(event.y)
        if idx is None:
            return
        if idx not in self.selected_rows:
            self.selected_rows = {idx}
            self.anchor_row = idx
            self.redraw()
            if self.on_select:
                self.on_select(self.items[idx])

        menu = tk.Menu(self, tearoff=0)
        menu.add_command(
            label="Tick chọn các dòng đang chọn",
            command=lambda: self.set_selected_checkboxes(True),
        )
        menu.add_command(
            label="Bỏ chọn các dòng đang chọn",
            command=lambda: self.set_selected_checkboxes(False),
        )
        menu.add_separator()
        tag_labels = [
            ("<ne>", "Người <ne>"),
            ("<location>", "Địa danh <location>"),
            ("<skill>", "Kỹ năng <skill>"),
            ("<item>", "Vật phẩm <item>"),
            ("<sect>", "Môn phái <sect>"),
        ]
        for tag_val, tag_text in tag_labels:
            menu.add_command(
                label=f"Đổi nhóm → {tag_text}",
                command=lambda t=tag_val: self.on_change_tag and self.on_change_tag(self.get_selected_items(), t),
            )
        menu.add_separator()
        menu.add_command(
            label="Chỉnh sửa quy tắc...",
            command=lambda: self.on_double_click and self.on_double_click(self.items[idx]),
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _move_selection(self, delta: int):
        if not self.items:
            return "break"
        cur = self.anchor_row if self.anchor_row is not None else 0
        nxt = max(0, min(len(self.items) - 1, cur + delta))
        self.selected_rows = {nxt}
        self.anchor_row = nxt
        self._ensure_visible(nxt)
        self.redraw()
        if self.on_select:
            self.on_select(self.items[nxt])
        return "break"

    def _ensure_visible(self, idx: int):
        total_h = max(1, len(self.items) * self.ROW_HEIGHT)
        y0 = idx * self.ROW_HEIGHT
        y1 = y0 + self.ROW_HEIGHT
        top_frac, bot_frac = self.canvas.yview()
        vis_top = top_frac * total_h
        vis_bot = bot_frac * total_h
        if y0 < vis_top:
            self.canvas.yview_moveto(y0 / total_h)
        elif y1 > vis_bot:
            self.canvas.yview_moveto(max(0.0, (y1 - (vis_bot - vis_top)) / total_h))

    def set_selected_checkboxes(self, state: bool):
        for i in self.selected_rows:
            if 0 <= i < len(self.items):
                self.items[i]["selected"] = state
        self.redraw()
        if self.on_toggle:
            self.on_toggle()

    def _toggle_selected_checkboxes(self, event=None):
        if not self.selected_rows:
            return "break"
        target_state = not all(self.items[i]["selected"] for i in self.selected_rows)
        for i in self.selected_rows:
            self.items[i]["selected"] = target_state
        self.redraw()
        if self.on_toggle:
            self.on_toggle()
        return "break"

    def _select_all_rows(self, event=None):
        self.selected_rows = set(range(len(self.items)))
        self.redraw()
        return "break"


class RuleSuggesterApp:
    PREVIEW_CHAR_LIMIT = 150000

    def __init__(self, root):
        self.root = root
        self.root.title("CJK Rule Suggester - Đề xuất Quy tắc & Phiên âm Hán-Việt")
        self.root.geometry("1280x760")
        self.root.minsize(980, 600)

        self.existing_rules = {"zh": set(), "ja": set(), "ko": set()}
        self.existing_suffixes = {"zh": set(), "ja": set(), "ko": set()}
        self.phien_am_dict = {}
        self.custom_stopwords = {
            "suffix": set(),
            "contains": set(),
            "prefix": set(),
            "start_char": set(),
            "end_char": set(),
            "rule": set(),
        }
        self._stopword_total = 0
        self.suggested_items = []
        self.last_lang = "zh"
        self._sash_initialized = False
        self._font_size = 12  # Tăng mặc định thêm 2 cỡ
        self._theme = "light"
        self._full_source_text = None
        self._last_source_label = ""
        self._folder_files = []
        self._folder_root = ""

        self.path_settings = self._get_default_paths()
        self._load_path_settings()

        self._setup_styles()
        self._build_ui()
        self._apply_font_size(self._font_size, save=False)
        self._apply_theme(self._theme, save=False)
        self._save_path_settings()
        self._load_phien_am()
        self._load_stopwords()
        self._load_existing_rules()

        self.root.update_idletasks()
        self.root.deiconify()
        self.root.lift()
        _set_windows_titlebar_dark(self.root, self._theme == "dark")
        self.root.after(60, lambda: _set_windows_titlebar_dark(self.root, self._theme == "dark"))

    def _setup_styles(self):
        style = ttk.Style()
        try:
            style.theme_use("vista" if sys.platform == "win32" else "default")
        except Exception:
            pass
        style.configure("TButton", font=("Segoe UI", 9), padding=(14, 5))
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"), padding=(16, 6))

    def _build_ui(self):
        top_frame = ttk.Frame(self.root, padding=(10, 8))
        top_frame.pack(fill=tk.X)

        ttk.Button(top_frame, text="Mở file (.TXT / .EPUB)", command=self.open_source_file).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(top_frame, text="Quét thư mục...", command=self.scan_folder_dialog).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(top_frame, text="Dán Clipboard", command=self.paste_clipboard).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(top_frame, text="Xóa", command=self.clear_text).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(top_frame, text="Ngôn ngữ:").pack(side=tk.LEFT)
        self.lang_var = tk.StringVar(value="auto (Tự động)")
        lang_cb = ttk.Combobox(
            top_frame, textvariable=self.lang_var, width=15, state="readonly",
            values=["auto (Tự động)", "zh (Tiếng Trung)", "ja (Tiếng Nhật)", "ko (Tiếng Hàn)"]
        )
        lang_cb.pack(side=tk.LEFT, padx=(4, 10))

        ttk.Label(top_frame, text="Lặp ≥").pack(side=tk.LEFT)
        self.min_freq_var = tk.IntVar(value=1)
        ttk.Spinbox(top_frame, from_=1, to=50, textvariable=self.min_freq_var, width=4).pack(side=tk.LEFT, padx=(4, 10))

        self.filter_existing_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            top_frame, text="Ẩn quy tắc đã có",
            variable=self.filter_existing_var
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.filter_stopwords_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            top_frame, text="Lọc stopword",
            variable=self.filter_stopwords_var
        ).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Button(
            top_frame, text="Cài đặt đường dẫn...",
            command=self.open_path_settings_dialog
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Button(top_frame, text="A-", width=3, command=lambda: self._change_font_size(-1)).pack(side=tk.LEFT, padx=(0, 2))
        self.font_size_lbl = ttk.Label(top_frame, text="12pt", width=4, anchor="center")
        self.font_size_lbl.pack(side=tk.LEFT)
        ttk.Button(top_frame, text="A+", width=3, command=lambda: self._change_font_size(1)).pack(side=tk.LEFT, padx=(2, 8))

        self.theme_btn = ttk.Button(top_frame, text="🌙 Tối", command=self._toggle_theme)
        self.theme_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.root.bind("<Control-plus>", lambda e: self._change_font_size(1))
        self.root.bind("<Control-equal>", lambda e: self._change_font_size(1))
        self.root.bind("<Control-minus>", lambda e: self._change_font_size(-1))

        ttk.Button(
            top_frame, text="Phân tích & Đề xuất",
            style="Accent.TButton", command=self.analyze_text
        ).pack(side=tk.RIGHT)

        self.paned = tk.PanedWindow(
            self.root, orient=tk.HORIZONTAL, sashwidth=6,
            sashrelief=tk.RAISED, bg="#CBD5E1", bd=0
        )
        self.paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 6))

        left_frame = ttk.Labelframe(self.paned, text="Văn bản nguồn (Bôi đậm & nhảy tới cụm đề xuất khi chọn dòng)", padding=6)
        self.paned.add(left_frame, minsize=260, stretch="always")

        text_scroll = ttk.Scrollbar(left_frame)
        text_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.input_text = tk.Text(
            left_frame, wrap=tk.WORD, font=("Microsoft YaHei", 11),
            yscrollcommand=text_scroll.set, undo=True
        )
        self.input_text.pack(fill=tk.BOTH, expand=True)
        text_scroll.config(command=self.input_text.yview)
        self.input_text.bind("<KeyRelease>", self._on_input_modified)

        self.input_text.tag_configure(
            "bold_entity",
            font=("Microsoft YaHei", 11, "bold"),
            background="#FFF3CD",
            foreground="#856404"
        )

        right_frame = ttk.Labelframe(
            self.paned,
            text="Danh sách quy tắc đề xuất (Bấm tiêu đề để sắp xếp • Kéo mép cột để chỉnh rộng • Nhấp đúp để sửa)",
            padding=6
        )
        self.paned.add(right_frame, minsize=480, stretch="always")
        self.paned.bind("<Configure>", self._on_paned_configure)

        filter_bar = ttk.Frame(right_frame)
        filter_bar.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(filter_bar, text="Lọc:").pack(side=tk.LEFT)
        self.tag_filter_var = tk.StringVar(value="ALL")
        for label, val in [
            ("Tất cả", "ALL"), ("Người <ne>", "<ne>"), ("Địa danh <location>", "<location>"),
            ("Kỹ năng <skill>", "<skill>"), ("Vật phẩm <item>", "<item>"), ("Môn phái <sect>", "<sect>")
        ]:
            ttk.Radiobutton(
                filter_bar, text=label, value=val, variable=self.tag_filter_var,
                command=self._refresh_table
            ).pack(side=tk.LEFT, padx=2)

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._refresh_table())
        search_entry = ttk.Entry(filter_bar, textvariable=self.search_var, width=15)
        search_entry.pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Label(filter_bar, text="Tìm:").pack(side=tk.RIGHT)

        self.table = SortableRuleTable(
            right_frame,
            on_select=self._on_row_select,
            on_toggle=self._update_selection_status,
            on_double_click=self._on_row_double_click,
            on_sort=self._on_table_sort,
            on_change_tag=self._change_items_tag,
        )
        self.table.pack(fill=tk.BOTH, expand=True)

        trans_frame = ttk.Labelframe(right_frame, text="Kết quả dịch đối chiếu (Google / Bing)", padding=5)
        trans_frame.pack(fill=tk.X, pady=(6, 0))

        self.trans_result_var = tk.StringVar(
            value="Chọn dòng quy tắc rồi bấm 'Dịch Google' hoặc 'Dịch Bing' để dịch cụm quy tắc và ví dụ."
        )
        self.trans_label = ttk.Label(trans_frame, textvariable=self.trans_result_var, foreground="#1B4F72", wraplength=660)
        self.trans_label.pack(fill=tk.X, anchor=tk.W)
        trans_frame.bind("<Configure>", lambda e: self.trans_label.config(wraplength=max(240, e.width - 20)))

        select_bar = ttk.Frame(right_frame)
        select_bar.pack(fill=tk.X, pady=(6, 0))

        ttk.Button(select_bar, text="Chọn tất cả", command=lambda: self._toggle_all(True)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(select_bar, text="Bỏ chọn tất cả", command=lambda: self._toggle_all(False)).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(select_bar, text="Tick dòng chọn", command=lambda: self._set_highlighted_rows(True)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(select_bar, text="Bỏ chọn", command=lambda: self._set_highlighted_rows(False)).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(select_bar, text="Đổi nhóm:").pack(side=tk.LEFT, padx=(0, 4))
        self.change_tag_var = tk.StringVar(value="<ne>")
        ttk.Combobox(
            select_bar,
            textvariable=self.change_tag_var,
            values=["<ne>", "<location>", "<skill>", "<item>", "<sect>"],
            state="readonly",
            width=11,
        ).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(select_bar, text="Áp dụng", command=self._apply_tag_change).pack(side=tk.LEFT)

        action_bar = ttk.Frame(right_frame)
        action_bar.pack(fill=tk.X, pady=(5, 0))

        ttk.Button(action_bar, text="Dịch Google", command=lambda: self.translate_selected("google")).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(action_bar, text="Dịch Bing", command=lambda: self.translate_selected("bing")).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(action_bar, text="Copy đã chọn", command=self.copy_selected_rules).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(action_bar, text="Xuất .MD review", command=self.export_markdown_review).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(action_bar, text="Lưu vào file Rule", command=self.append_to_rule_file).pack(side=tk.RIGHT)

        self.status_var = tk.StringVar(value="Sẵn sàng.")
        status_bar = ttk.Label(self.root, textvariable=self.status_var, relief=tk.SUNKEN, anchor=tk.W, padding=(8, 3))
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)

    def _change_font_size(self, delta: int):
        self._apply_font_size(self._font_size + delta, save=True)

    def _apply_font_size(self, size: int, save: bool = True):
        self._font_size = max(8, min(22, int(size)))
        txt_sz = self._font_size + 1
        self.input_text.config(font=("Microsoft YaHei", txt_sz))
        self.input_text.tag_configure("bold_entity", font=("Microsoft YaHei", txt_sz, "bold"))
        self.table.set_font_size(self._font_size)
        self.font_size_lbl.config(text=f"{self._font_size}pt")
        if save:
            self._save_path_settings()

    def _toggle_theme(self):
        next_theme = "dark" if self._theme == "light" else "light"
        self._apply_theme(next_theme, save=True)

    def _apply_theme(self, theme: str, save: bool = True):
        self._theme = "dark" if theme == "dark" else "light"
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        if self._theme == "dark":
            bg = "#1E2127"
            panel_bg = "#181B20"
            fg = "#E2E8F0"
            entry_bg = "#14171C"
            btn_bg = "#2A2F3A"
            btn_active = "#353C4A"
            accent_bg = "#2563EB"
            accent_active = "#1D4ED8"
            border_c = "#334155"
            self.root.configure(bg=bg)
            self.paned.configure(bg="#2D333F")
            self.input_text.configure(
                bg=entry_bg, fg=fg, insertbackground="#FFFFFF",
                selectbackground="#2563EB", selectforeground="#FFFFFF"
            )
            self.input_text.tag_configure("bold_entity", background="#78350F", foreground="#FDE68A")
            self.trans_label.configure(foreground="#60A5FA")
            self.theme_btn.configure(text="☀️ Sáng")
        else:
            bg = "#F3F4F6"
            panel_bg = "#F3F4F6"
            fg = "#1E293B"
            entry_bg = "#FFFFFF"
            btn_bg = "#E2E8F0"
            btn_active = "#CBD5E1"
            accent_bg = "#2563EB"
            accent_active = "#1D4ED8"
            border_c = "#CBD5E1"
            self.root.configure(bg=bg)
            self.paned.configure(bg="#CBD5E1")
            self.input_text.configure(
                bg=entry_bg, fg=fg, insertbackground="#000000",
                selectbackground="#2563EB", selectforeground="#FFFFFF"
            )
            self.input_text.tag_configure("bold_entity", background="#FFF3CD", foreground="#856404")
            self.trans_label.configure(foreground="#1B4F72")
            self.theme_btn.configure(text="🌙 Tối")

        style.configure(".", background=bg, foreground=fg, bordercolor=border_c)
        style.configure("TFrame", background=bg)
        style.configure("TLabel", background=bg, foreground=fg)
        style.configure("TLabelframe", background=panel_bg, foreground=fg, bordercolor=border_c)
        style.configure("TLabelframe.Label", background=panel_bg, foreground=fg, font=("Segoe UI", 9, "bold"))
        style.configure("TButton", background=btn_bg, foreground=fg, font=("Segoe UI", 9), padding=(12, 5))
        style.map("TButton", background=[("active", btn_active), ("pressed", border_c)])
        style.configure("Accent.TButton", background=accent_bg, foreground="#FFFFFF", font=("Segoe UI", 10, "bold"), padding=(14, 6))
        style.map("Accent.TButton", background=[("active", accent_active)])
        style.configure("TEntry", fieldbackground=entry_bg, foreground=fg, insertcolor=fg)
        style.configure("TSpinbox", fieldbackground=entry_bg, foreground=fg, arrowcolor=fg)
        style.configure("TCombobox", fieldbackground=entry_bg, foreground=fg, background=btn_bg)
        style.map("TCombobox", fieldbackground=[("readonly", entry_bg)], foreground=[("readonly", fg)])
        style.configure("TCheckbutton", background=bg, foreground=fg)
        style.map("TCheckbutton", background=[("active", bg)])
        style.configure("TRadiobutton", background=bg, foreground=fg)
        style.map("TRadiobutton", background=[("active", bg)])

        _set_windows_titlebar_dark(self.root, self._theme == "dark")
        self.table.set_theme(self._theme)
        if save:
            self._save_path_settings()

    def _on_paned_configure(self, event):
        if not self._sash_initialized and event.width > 400:
            self._sash_initialized = True
            self.paned.sash_place(0, int(event.width * 0.34), 0)

    def _on_input_modified(self, event=None):
        self._full_source_text = None
        self._folder_files = []
        self._folder_root = ""

    def _get_default_phien_am_path(self) -> str:
        for fname in ("ChinesePhienAmWords.txt", "ChinesePhienAmWords.md"):
            cand = os.path.join(WORD_DATA_DIR, fname)
            if os.path.exists(cand):
                return cand
        return os.path.join(WORD_DATA_DIR, "ChinesePhienAmWords.txt")

    def _get_default_stopword_path(self) -> str:
        for fname in ("rule_stopwords.txt", "rule_stopwords.md", "stopwords_zh.txt"):
            cand = os.path.join(WORD_DATA_DIR, fname)
            if os.path.exists(cand):
                return cand
        return os.path.join(WORD_DATA_DIR, "rule_stopwords.txt")

    def _get_default_paths(self) -> dict:
        return {
            "phien_am": self._get_default_phien_am_path(),
            "stopwords": self._get_default_stopword_path(),
            "rule_zh": os.path.join(WORD_DATA_DIR, "rule_name_zh.txt"),
            "rule_ja": os.path.join(WORD_DATA_DIR, "rule_name_ja.txt"),
            "rule_ko": os.path.join(WORD_DATA_DIR, "rule_name_ko.txt"),
        }

    def _load_path_settings(self):
        defaults = self._get_default_paths()
        self.path_settings = dict(defaults)
        if os.path.isfile(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for k in defaults:
                        val = str(data.get(k, "")).strip()
                        if val:
                            if not os.path.isabs(val):
                                val = os.path.abspath(os.path.join(BASE_DIR, val))
                            self.path_settings[k] = val
                    if data.get("theme") in ("light", "dark"):
                        self._theme = data["theme"]
                    if isinstance(data.get("font_size"), int):
                        self._font_size = max(8, min(22, data["font_size"]))
            except Exception:
                pass

    def _save_path_settings(self):
        try:
            payload = dict(self.path_settings)
            payload["theme"] = self._theme
            payload["font_size"] = self._font_size
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception as e:
            messagebox.showerror("Lỗi lưu cài đặt", f"Không thể lưu file cài đặt:\n{e}")

    def _get_rule_file_path(self, lang: str) -> str:
        key = f"rule_{lang}"
        p = self.path_settings.get(key, "").strip()
        if p:
            return p
        return os.path.join(WORD_DATA_DIR, f"rule_name_{lang}.txt")

    def open_path_settings_dialog(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("Cài đặt đường dẫn File Rule, Stopword & Phiên âm")
        dlg.geometry("760x340")
        dlg.resizable(True, False)
        dlg.transient(self.root)
        dlg.grab_set()
        if sys.platform == "win32":
            _set_windows_titlebar_dark(dlg, self._theme == "dark")

        frm = ttk.Frame(dlg, padding=14)
        frm.pack(fill=tk.BOTH, expand=True)
        frm.columnconfigure(1, weight=1)

        fields = [
            ("phien_am", "File Phiên âm Hán-Việt:", False),
            ("stopwords", "File Stopword lọc quy tắc:", True),
            ("rule_zh", "File Rule Tiếng Trung (zh):", True),
            ("rule_ja", "File Rule Tiếng Nhật (ja):", True),
            ("rule_ko", "File Rule Tiếng Hàn (ko):", True),
        ]
        vars_map = {}

        def browse_file(key: str, allow_new: bool):
            cur = vars_map[key].get().strip()
            init_dir = os.path.dirname(cur) if cur and os.path.isdir(os.path.dirname(cur)) else WORD_DATA_DIR
            init_file = os.path.basename(cur) if cur else ""
            title_txt = "Chọn file (.txt / .md)"
            if key == "stopwords":
                title_txt = "Chọn file Stopword (.txt / .md)"
            elif allow_new:
                title_txt = "Chọn file Rule (.txt / .md)"
            else:
                title_txt = "Chọn file Phiên âm Hán-Việt (.txt / .md)"
            picked = filedialog.askopenfilename(
                parent=dlg,
                initialdir=init_dir,
                initialfile=init_file,
                title=title_txt,
                filetypes=[("Text & Markdown (*.txt *.md)", "*.txt *.md"), ("Tất cả file", "*.*")],
            )
            if picked:
                vars_map[key].set(os.path.normpath(picked))

        def check_stopwords_path():
            sw_path = vars_map["stopwords"].get().strip()
            if not sw_path:
                messagebox.showwarning("Kiểm tra Stopword", "Chưa nhập đường dẫn file Stopword.", parent=dlg)
                return
            if not os.path.isfile(sw_path):
                messagebox.showwarning(
                    "Không tìm thấy file Stopword",
                    f"File không tồn tại:\n{sw_path}\n\nHãy chép file rule_stopwords.txt vào thư mục WordData hoặc chọn đúng đường dẫn.",
                    parent=dlg,
                )
                return
            parsed, total = self._parse_stopword_file(sw_path)
            detail = (
                f"Đã đọc thành công {total:,} mục stopword từ:\n{sw_path}\n\n"
                f"• [suffix] (hậu tố): {len(parsed['suffix']):,}\n"
                f"• [contains] (chứa chuỗi): {len(parsed['contains']):,}\n"
                f"• [prefix] (tiền tố): {len(parsed['prefix']):,}\n"
                f"• [start_char] (ký tự đầu): {len(parsed['start_char']):,}\n"
                f"• [end_char] (ký tự cuối): {len(parsed['end_char']):,}\n"
                f"• [rule] (chặn vế trái): {len(parsed['rule']):,}"
            )
            messagebox.showinfo("Kiểm tra Stopword hợp lệ", detail, parent=dlg)

        for row_idx, (key, label_txt, allow_new) in enumerate(fields):
            ttk.Label(frm, text=label_txt).grid(row=row_idx, column=0, sticky=tk.W, padx=(0, 8), pady=5)
            v = tk.StringVar(value=self.path_settings.get(key, ""))
            vars_map[key] = v
            ttk.Entry(frm, textvariable=v).grid(row=row_idx, column=1, sticky=tk.EW, padx=(0, 6), pady=5)
            btn_box = ttk.Frame(frm)
            btn_box.grid(row=row_idx, column=2, pady=5, sticky=tk.E)
            ttk.Button(btn_box, text="Chọn...", command=lambda k=key, an=allow_new: browse_file(k, an)).pack(side=tk.LEFT)
            if key == "stopwords":
                ttk.Button(btn_box, text="Kiểm tra", command=check_stopwords_path).pack(side=tk.LEFT, padx=(4, 0))

        ttk.Label(
            frm,
            text=f"Mặc định sử dụng thư mục chung: {WORD_DATA_DIR}",
            foreground="#475569",
        ).grid(row=len(fields), column=0, columnspan=3, sticky=tk.W, pady=(8, 12))

        btn_row = ttk.Frame(frm)
        btn_row.grid(row=len(fields) + 1, column=0, columnspan=3, sticky=tk.EW)

        def reset_defaults():
            defaults = self._get_default_paths()
            for k, val in defaults.items():
                vars_map[k].set(val)

        def save_and_reload():
            defaults = self._get_default_paths()
            for k in defaults:
                val = vars_map[k].get().strip()
                self.path_settings[k] = val if val else defaults[k]
            self._save_path_settings()
            self._load_phien_am()
            self._load_stopwords()
            self._load_existing_rules()
            dlg.destroy()

        ttk.Button(btn_row, text="Khôi phục mặc định", command=reset_defaults).pack(side=tk.LEFT)
        ttk.Button(btn_row, text="Lưu & Nạp lại", style="Accent.TButton", command=save_and_reload).pack(side=tk.RIGHT)
        ttk.Button(btn_row, text="Hủy", command=dlg.destroy).pack(side=tk.RIGHT, padx=(0, 6))

        dlg.bind("<Return>", lambda e: save_and_reload())
        dlg.bind("<Escape>", lambda e: dlg.destroy())

    def _load_phien_am(self):
        self.phien_am_dict.clear()
        custom_pa = self.path_settings.get("phien_am", "").strip()
        candidates = []
        if custom_pa:
            candidates.append(custom_pa)
        for fname in ("ChinesePhienAmWords.txt", "ChinesePhienAmWords.md"):
            cand = os.path.join(WORD_DATA_DIR, fname)
            if cand not in candidates:
                candidates.append(cand)

        target_path = next((p for p in candidates if os.path.isfile(p)), "")
        if target_path:
            try:
                with open(target_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        zh, vi = line.split("=", 1)
                        zh = zh.strip()
                        vi = re.split(r"[/;|]", vi)[0].strip().lower()
                        if zh and vi:
                            self.phien_am_dict[zh] = vi
            except Exception:
                pass

    def _to_han_viet(self, zh_text: str) -> str:
        if not zh_text or not self.phien_am_dict:
            return zh_text or ""

        n = len(zh_text)
        res = []
        i = 0
        while i < n:
            matched = False
            for length in range(min(4, n - i), 1, -1):
                sub = zh_text[i:i + length]
                if sub in self.phien_am_dict:
                    res.append(self.phien_am_dict[sub])
                    i += length
                    matched = True
                    break
            if not matched:
                ch = zh_text[i]
                res.append(self.phien_am_dict.get(ch, ch))
                i += 1
        return " ".join(res)

    @staticmethod
    def _parse_stopword_file(filepath: str):
        parsed = {
            "suffix": set(),
            "contains": set(),
            "prefix": set(),
            "start_char": set(),
            "end_char": set(),
            "rule": set(),
        }
        if not filepath or not os.path.isfile(filepath):
            return parsed, 0
        section = "suffix"
        try:
            with open(filepath, "r", encoding="utf-8-sig") as f:
                for raw in f:
                    line = raw.strip()
                    if not line or line.startswith("#") or line.startswith(";"):
                        continue
                    if line.startswith("[") and line.endswith("]"):
                        sec_name = line[1:-1].strip().lower()
                        if sec_name in parsed:
                            section = sec_name
                        continue
                    if "#" in line:
                        line = line.split("#", 1)[0].strip()
                    if not line:
                        continue
                    parsed[section].add(line)
        except Exception:
            pass
        total = sum(len(v) for v in parsed.values())
        return parsed, total

    def _load_stopwords(self):
        sw_path = self.path_settings.get("stopwords", "").strip()
        if not sw_path:
            sw_path = self._get_default_stopword_path()
        parsed, total = self._parse_stopword_file(sw_path)
        self.custom_stopwords = parsed
        self._stopword_total = total

    def _load_existing_rules(self):
        loaded_count = 0
        for lang in ("zh", "ja", "ko"):
            self.existing_rules[lang].clear()
            self.existing_suffixes[lang].clear()
            fname = self._get_rule_file_path(lang)
            if os.path.exists(fname):
                try:
                    with open(fname, "r", encoding="utf-8") as f:
                        for line in f:
                            line = line.strip()
                            if not line or line.startswith("#") or "=" not in line:
                                continue
                            lhs = line.split("=", 1)[0].strip()
                            self.existing_rules[lang].add(lhs)
                            suf = RE_TAG_ANY.sub("", lhs).strip()
                            if suf:
                                self.existing_suffixes[lang].add(suf)
                            loaded_count += 1
                except Exception:
                    pass
        pa_info = (
            f"Đã nạp {len(self.phien_am_dict):,} mục Phiên âm Hán-Việt"
            if self.phien_am_dict else "Chưa thấy ChinesePhienAmWords.txt/.md"
        )
        self.status_var.set(f"{pa_info} | Đã nạp {loaded_count:,} quy tắc lọc trùng | Stopword: {self._stopword_total:,}.")

    @staticmethod
    def _read_txt_content(filepath: str) -> Optional[str]:
        for enc in ("utf-8", "utf-8-sig", "gb18030", "shift_jis", "euc-kr", "utf-16"):
            try:
                with open(filepath, "r", encoding=enc) as f:
                    return f.read()
            except UnicodeDecodeError:
                continue
        return None

    def scan_folder_dialog(self):
        folder = filedialog.askdirectory(
            initialdir=WORD_DATA_DIR,
            title="Chọn thư mục chứa các file .TXT / .EPUB",
        )
        if not folder:
            return

        files_found = []
        for root_dir, _dirs, filenames in os.walk(folder):
            for fn in sorted(filenames):
                if fn.lower().endswith((".txt", ".epub")):
                    files_found.append(os.path.join(root_dir, fn))

        if not files_found:
            messagebox.showinfo("Không thấy file", "Thư mục đã chọn không chứa file .txt hoặc .epub nào.")
            return

        self._full_source_text = None
        self._folder_root = folder
        self._folder_files = files_found
        self._last_source_label = f"Thư mục: {folder} ({len(files_found)} file)"

        lines = [
            f"[DANH MỤC FILE TRONG THƯ MỤC] ({len(files_found)} file .txt / .epub)",
            f"Thư mục: {folder}",
            "Bấm nút 'Phân tích & Đề xuất' ở góc phải trên để bắt đầu phân tích.",
            "",
        ]
        for idx, fp in enumerate(files_found, 1):
            rel = os.path.relpath(fp, folder)
            lines.append(f"{idx}. {rel}")

        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", "\n".join(lines))
        self.input_text.see("1.0")
        self.status_var.set(
            f"Đã nạp danh mục {len(files_found)} file từ thư mục. Bấm 'Phân tích & Đề xuất' để chạy."
        )

    def _run_folder_analysis_with_progress(self):
        files_found = list(self._folder_files)
        folder = self._folder_root
        total_files = len(files_found)
        if total_files == 0:
            return

        min_freq = self.min_freq_var.get()
        filter_dup = self.filter_existing_var.get()
        sel_lang = self.lang_var.get().split()[0]

        dlg = tk.Toplevel(self.root)
        dlg.title("Tiến độ phân tích thư mục")
        dlg.geometry("560x210")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()
        if self._theme == "dark":
            dlg.configure(bg="#1E2127")
        _set_windows_titlebar_dark(dlg, self._theme == "dark")

        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill=tk.BOTH, expand=True)

        lbl_current = ttk.Label(frm, text="Đang kiểm tra phân tích file: (đang chuẩn bị...)", font=("Segoe UI", 10, "bold"))
        lbl_current.pack(anchor=tk.W, pady=(0, 6))

        lbl_files = ttk.Label(frm, text=f"Đã phân tích và đề xuất xong: 0 / {total_files} file")
        lbl_files.pack(anchor=tk.W, pady=(0, 4))

        lbl_rules = ttk.Label(frm, text="Đã phát hiện và đề xuất: 0 quy tắc")
        lbl_rules.pack(anchor=tk.W, pady=(0, 10))

        pbar = ttk.Progressbar(frm, orient=tk.HORIZONTAL, mode="determinate", maximum=total_files, value=0)
        pbar.pack(fill=tk.X, pady=(0, 12))

        cancel_flag = {"stop": False}
        btn_row = ttk.Frame(frm)
        btn_row.pack(fill=tk.X)
        btn_action = ttk.Button(btn_row, text="Hủy", command=lambda: cancel_flag.update({"stop": True}))
        btn_action.pack(side=tk.RIGHT)

        dlg.protocol("WM_DELETE_WINDOW", lambda: cancel_flag.update({"stop": True}))

        def worker():
            rule_counts = Counter()
            rule_examples = defaultdict(list)
            rule_is_curated = {}
            lang_votes = Counter()
            done_files = 0

            for idx, fp in enumerate(files_found, 1):
                if cancel_flag["stop"]:
                    break
                rel_name = os.path.relpath(fp, folder)
                cur_rules_cnt = len(rule_counts)
                self.root.after(
                    0,
                    lambda rn=rel_name, d=done_files, t=total_files, rc=cur_rules_cnt: (
                        lbl_current.config(text=f"Đang kiểm tra phân tích file: {rn}"),
                        lbl_files.config(text=f"Đã phân tích và đề xuất xong: {d} / {t} file"),
                        lbl_rules.config(text=f"Đã phát hiện và đề xuất: {rc:,} quy tắc"),
                    ),
                )
                try:
                    if fp.lower().endswith(".epub"):
                        chapters = extract_epub_chapters(fp)
                        text = "\n\n".join(t for _, t in chapters)
                    else:
                        text = self._read_txt_content(fp) or ""
                    if text.strip():
                        lang = sel_lang if sel_lang in ("zh", "ja", "ko") else self._detect_language(text)
                        lang_votes[lang] += len(text)
                        existing_set = self.existing_rules.get(lang, set())
                        existing_suf_set = self.existing_suffixes.get(lang, set())

                        lang_rules = SUFFIX_MAP.get(lang, {})
                        compiled_map = COMPILED_SUFFIX_PATTERNS.get(lang, {})
                        for tag, suffix_dict in lang_rules.items():
                            pat = compiled_map.get(tag)
                            if not pat:
                                continue
                            for m in pat.finditer(text):
                                prefix, suffix = m.group(1), m.group(2)
                                lhs_rule = f"{tag}{suffix}"
                                if filter_dup and (lhs_rule in existing_set or suffix in existing_suf_set):
                                    continue
                                if lang == "zh" and not self._is_valid_zh_prefix(prefix):
                                    continue
                                if self._is_stopword_rule(tag, prefix, suffix, lang):
                                    continue
                                vi_template = suffix_dict[suffix]
                                full_rule = f"{lhs_rule}={vi_template}"
                                rule_counts[full_rule] += 1
                                rule_is_curated[full_rule] = True
                                ex = f"{prefix}{suffix}"
                                if ex not in rule_examples[full_rule] and len(rule_examples[full_rule]) < 3:
                                    rule_examples[full_rule].append(ex)

                        if lang == "zh":
                            self._discover_new_patterns_zh(
                                text, rule_counts, rule_examples, existing_set, filter_dup, existing_suf_set
                            )
                except Exception:
                    pass

                done_files = idx
                cur_rules_cnt = len(rule_counts)
                self.root.after(
                    0,
                    lambda d=done_files, t=total_files, rc=cur_rules_cnt: (
                        pbar.config(value=d),
                        lbl_files.config(text=f"Đã phân tích và đề xuất xong: {d} / {t} file"),
                        lbl_rules.config(text=f"Đã phát hiện và đề xuất: {rc:,} quy tắc"),
                    ),
                )

            main_lang = lang_votes.most_common(1)[0][0] if lang_votes else "zh"

            grouped_by_suffix = defaultdict(list)
            for full_rule, count in rule_counts.items():
                lhs = full_rule.split("=", 1)[0].strip()
                suffix_key = RE_TAG_ANY.sub("", lhs).strip()
                if not suffix_key:
                    continue
                grouped_by_suffix[suffix_key].append((
                    count,
                    1 if rule_is_curated.get(full_rule, False) else 0,
                    full_rule,
                ))

            merged_rules = []
            for _sk, candidates in grouped_by_suffix.items():
                candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
                _best_cnt, _cur, best_rule = candidates[0]
                total_count = sum(c[0] for c in candidates)
                merged_examples = []
                for _cnt, _c, cand_rule in candidates:
                    for ex in rule_examples.get(cand_rule, []):
                        if ex not in merged_examples:
                            merged_examples.append(ex)
                            if len(merged_examples) >= 3:
                                break
                    if len(merged_examples) >= 3:
                        break
                merged_rules.append((total_count, best_rule, merged_examples))

            merged_rules.sort(key=lambda x: (x[0], x[1]), reverse=True)

            new_items = []
            for count, full_rule, raw_examples in merged_rules:
                if count < min_freq:
                    continue
                lhs = full_rule.split("=", 1)[0].strip()
                tag_match = RE_TAG_PREFIX.match(lhs)
                tag = tag_match.group(0) if tag_match else "<ne>"
                sample_str, sample_segments = self._build_sample_data(lhs, raw_examples, main_lang)
                new_items.append({
                    "selected": False,
                    "tag": tag,
                    "rule": full_rule,
                    "freq": count,
                    "raw_examples": raw_examples,
                    "sample": sample_str,
                    "sample_segments": sample_segments,
                    "trans": "",
                    "lang": main_lang,
                })

            def on_done():
                self.last_lang = main_lang
                self.suggested_items = new_items
                self._sort_items(self.table.sort_col, self.table.sort_reverse)
                self._refresh_table()
                lang_name = {"zh": "Tiếng Trung", "ja": "Tiếng Nhật", "ko": "Tiếng Hàn"}[main_lang]
                status_prefix = "Đã hủy giữa chừng" if cancel_flag["stop"] else "Hoàn tất"
                self.status_var.set(
                    f"{status_prefix} ({done_files}/{total_files} file, {lang_name}) | Tìm thấy {len(new_items):,} quy tắc."
                )
                if dlg.winfo_exists():
                    lbl_current.config(text=f"{status_prefix} kiểm tra & phân tích thư mục.")
                    lbl_files.config(text=f"Đã phân tích và đề xuất xong: {done_files} / {total_files} file")
                    lbl_rules.config(text=f"Đã phát hiện và đề xuất: {len(new_items):,} quy tắc")
                    btn_action.config(text="Đóng", command=dlg.destroy)
                    dlg.protocol("WM_DELETE_WINDOW", dlg.destroy)

            self.root.after(0, on_done)

        threading.Thread(target=worker, daemon=True).start()

    def export_markdown_review(self):
        if not self.suggested_items:
            messagebox.showinfo("Chưa có kết quả", "Chưa có quy tắc nào để xuất ra file .md.")
            return

        default_name = f"rule_review_{self.last_lang}.md"
        filepath = filedialog.asksaveasfilename(
            initialdir=WORD_DATA_DIR,
            initialfile=default_name,
            defaultextension=".md",
            title="Xuất toàn bộ kết quả ra file Markdown (.md) để review",
            filetypes=[("Markdown files (*.md)", "*.md"), ("All files (*.*)", "*.*")],
        )
        if not filepath:
            return

        def esc_md(val: str) -> str:
            return str(val or "").replace("|", "\\|").replace("\n", " ").strip()

        lang_name = {"zh": "Tiếng Trung", "ja": "Tiếng Nhật", "ko": "Tiếng Hàn"}.get(self.last_lang, self.last_lang)
        lines = [
            f"# Báo cáo Review Quy tắc Đề xuất ({lang_name})",
            "",
            f"- **Tổng số quy tắc:** {len(self.suggested_items):,}",
        ]
        if self._last_source_label:
            lines.append(f"- **Nguồn:** {self._last_source_label}")
        lines.extend([
            "",
            "| STT | Nhóm | Quy tắc (Rule) | Lặp | Ví dụ & Phiên âm Hán-Việt | Dịch nghĩa |",
            "|---:|:---:|---|---:|---|---|",
        ])

        for idx, it in enumerate(self.suggested_items, 1):
            lines.append(
                f"| {idx} | `{esc_md(it.get('tag', ''))}` | `{esc_md(it.get('rule', ''))}` | "
                f"{it.get('freq', 0)} | {esc_md(it.get('sample', ''))} | {esc_md(it.get('trans', ''))} |"
            )

        try:
            with open(filepath, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(lines) + "\n")
            self.status_var.set(f"Đã xuất {len(self.suggested_items):,} quy tắc ra {os.path.basename(filepath)}.")
            messagebox.showinfo(
                "Xuất .MD thành công",
                f"Đã xuất {len(self.suggested_items):,} quy tắc kèm ví dụ ra file:\n{filepath}",
            )
        except Exception as e:
            messagebox.showerror("Lỗi xuất file .MD", f"Không thể ghi file:\n{e}")

    def open_source_file(self):
        filepath = filedialog.askopenfilename(
            initialdir=WORD_DATA_DIR,
            title="Chọn file văn bản (.txt hoặc .epub)",
            filetypes=[
                ("File hỗ trợ (*.txt, *.epub)", "*.txt *.epub"),
                ("Text files", "*.txt"),
                ("EPUB files", "*.epub"),
                ("All files", "*.*"),
            ]
        )
        if not filepath:
            return

        if filepath.lower().endswith(".epub"):
            self._open_epub_file(filepath)
        else:
            self._open_txt_file(filepath)

    def _open_txt_file(self, filepath: str):
        content = None
        for enc in ("utf-8", "utf-8-sig", "gb18030", "shift_jis", "euc-kr", "utf-16"):
            try:
                with open(filepath, "r", encoding=enc) as f:
                    content = f.read()
                break
            except UnicodeDecodeError:
                continue

        if content is None:
            messagebox.showerror("Lỗi đọc file", "Không thể nhận diện bảng mã của file văn bản này.")
            return

        self._load_source_content(content, os.path.basename(filepath))

    def _open_epub_file(self, filepath: str):
        try:
            chapters = extract_epub_chapters(filepath)
        except Exception as e:
            messagebox.showerror("Lỗi đọc EPUB", f"Không thể giải nén hoặc đọc file EPUB:\n{e}")
            return

        if not chapters:
            messagebox.showwarning("EPUB trống", "Không tìm thấy nội dung văn bản trong file EPUB này.")
            return

        total_ch = len(chapters)
        if total_ch > 1:
            choice = self._ask_epub_range(os.path.basename(filepath), chapters)
            if choice is None:
                return
            start_ch, end_ch, limit_preview = choice
            selected_chapters = chapters[start_ch - 1:end_ch]
        else:
            start_ch, end_ch, limit_preview = 1, 1, True
            selected_chapters = chapters

        full_content = "\n\n".join(text for _, text in selected_chapters)
        label = f"{os.path.basename(filepath)} (Ch.{start_ch}-{end_ch}/{total_ch})"
        self._load_source_content(full_content, label, limit_preview=limit_preview)

    def _ask_epub_range(self, filename: str, chapters: list):
        total = len(chapters)
        dlg = tk.Toplevel(self.root)
        dlg.title("Chọn phạm vi chương EPUB")
        dlg.geometry("460x210")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()

        ttk.Label(
            dlg,
            text=f"File: {filename} — Tìm thấy {total} chương có nội dung.",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor=tk.W, padx=14, pady=(12, 8))

        range_frame = ttk.Frame(dlg)
        range_frame.pack(fill=tk.X, padx=14, pady=4)

        start_var = tk.IntVar(value=1)
        end_var = tk.IntVar(value=total)
        limit_var = tk.BooleanVar(value=True)

        ttk.Label(range_frame, text="Từ chương:").pack(side=tk.LEFT)
        ttk.Spinbox(range_frame, from_=1, to=total, textvariable=start_var, width=6).pack(side=tk.LEFT, padx=(6, 16))
        ttk.Label(range_frame, text="Đến chương:").pack(side=tk.LEFT)
        ttk.Spinbox(range_frame, from_=1, to=total, textvariable=end_var, width=6).pack(side=tk.LEFT, padx=(6, 0))

        ttk.Checkbutton(
            dlg,
            text=f"Giới hạn xem trước tối đa {self.PREVIEW_CHAR_LIMIT:,} ký tự ở khung trái\n(vẫn phân tích toàn bộ phạm vi chương đã chọn)",
            variable=limit_var,
        ).pack(anchor=tk.W, padx=14, pady=(10, 10))

        result = {"val": None}

        def confirm():
            s = max(1, min(total, start_var.get()))
            e = max(s, min(total, end_var.get()))
            result["val"] = (s, e, limit_var.get())
            dlg.destroy()

        btn_frame = ttk.Frame(dlg)
        btn_frame.pack(fill=tk.X, padx=14, pady=(4, 10))
        ttk.Button(btn_frame, text="Mở & Phân tích", style="Accent.TButton", command=confirm).pack(side=tk.RIGHT)
        ttk.Button(btn_frame, text="Hủy", command=dlg.destroy).pack(side=tk.RIGHT, padx=(0, 6))
        dlg.bind("<Return>", lambda e: confirm())
        dlg.bind("<Escape>", lambda e: dlg.destroy())

        self.root.wait_window(dlg)
        return result["val"]

    def _load_source_content(self, content: str, source_label: str, limit_preview: bool = True):
        self._folder_files = []
        self._folder_root = ""
        if limit_preview and len(content) > self.PREVIEW_CHAR_LIMIT:
            self._full_source_text = content
            preview = content[:self.PREVIEW_CHAR_LIMIT] + f"\n\n... [Đang xem trước {self.PREVIEW_CHAR_LIMIT:,}/{len(content):,} ký tự để giữ giao diện mượt; vẫn phân tích toàn bộ]"
        else:
            self._full_source_text = None
            preview = content

        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", preview)
        self.input_text.see("1.0")
        self.status_var.set(f"Đã mở: {source_label} ({len(content):,} ký tự)")
        self.analyze_text()

    def paste_clipboard(self):
        text = None
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = _read_win32_clipboard_text()

        if not text:
            messagebox.showwarning("Clipboard trống", "Không có nội dung văn bản trong Clipboard.")
            return

        self._full_source_text = None
        self._folder_files = []
        self._folder_root = ""
        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", text)
        self.input_text.see("1.0")
        self.status_var.set(f"Đã dán {len(text):,} ký tự từ Clipboard.")
        self.analyze_text()

    def clear_text(self):
        self._full_source_text = None
        self._folder_files = []
        self._folder_root = ""
        self.input_text.delete("1.0", tk.END)
        self.suggested_items.clear()
        self._refresh_table()
        self.status_var.set("Đã xóa nội dung.")

    def _detect_language(self, text: str) -> str:
        sel = self.lang_var.get().split()[0]
        if sel in ("zh", "ja", "ko"):
            return sel

        sample = text[:5000]
        ko_chars = len(RE_KO_DETECT.findall(sample))
        ja_kana = len(RE_JA_DETECT.findall(sample))
        zh_hanzi = len(RE_ZH_DETECT.findall(sample))

        if ko_chars > 20 and ko_chars > zh_hanzi * 0.2:
            return "ko"
        if ja_kana > 15:
            return "ja"
        return "zh"

    def _is_valid_zh_prefix(self, prefix: str) -> bool:
        if not prefix or prefix in STOP_PREFIXES_ZH:
            return False
        if prefix[0] in STOP_CHARS_ZH or prefix[-1] in STOP_CHARS_ZH:
            return False
        if hasattr(self, "filter_stopwords_var") and self.filter_stopwords_var.get():
            if prefix in self.custom_stopwords["prefix"]:
                return False
            if prefix[0] in self.custom_stopwords["start_char"]:
                return False
        return True

    def _is_stopword_rule(self, tag: str, prefix: str, suffix: str, lang: str = "zh") -> bool:
        if not hasattr(self, "filter_stopwords_var") or not self.filter_stopwords_var.get():
            return False
        sw = self.custom_stopwords
        lhs = f"{tag}{suffix}"
        if lhs in sw["rule"] or suffix in sw["suffix"]:
            return True
        if suffix and (suffix[0] in sw["start_char"] or suffix[-1] in sw["end_char"]):
            return True
        if any(sub in suffix for sub in sw["contains"]):
            return True
        if lang == "zh" and prefix:
            if prefix in sw["prefix"] or prefix[0] in sw["start_char"]:
                return True
        return False

    def _build_sample_data(self, lhs: str, raw_examples: list, lang: str):
        """Tạo chuỗi hiển thị và danh sách segment để bôi đậm cả cụm đáp ứng {0} lẫn phần Hán-Việt của nó."""
        segments = []
        plain_parts = []
        tag_m = RE_TAG_PREFIX.match(lhs)
        tag = tag_m.group(0) if tag_m else "<ne>"
        is_proper = tag in ("<ne>", "<location>")

        for i, ex in enumerate(raw_examples):
            if i > 0:
                segments.append((" | ", False))
                plain_parts.append(" | ")

            pre_part, match_part, suf_part = split_matched_example(lhs, ex)
            if pre_part:
                segments.append((pre_part, False))
            if match_part:
                segments.append((match_part, True))
            if suf_part:
                segments.append((suf_part, False))
            plain_parts.append(ex)

            if lang == "zh":
                hv_pre = self._to_han_viet(pre_part) if pre_part else ""
                hv_match = self._to_han_viet(match_part) if match_part else ""
                hv_suf = self._to_han_viet(suf_part) if suf_part else ""

                if is_proper:
                    hv_pre = " ".join(w.capitalize() for w in hv_pre.split())
                    hv_match = " ".join(w.capitalize() for w in hv_match.split())
                    hv_suf = " ".join(w.capitalize() for w in hv_suf.split())
                    open_br, close_br = " [【", "】]"
                else:
                    open_br, close_br = " [", "]"

                segments.append((open_br, False))
                plain_parts.append(open_br)

                hv_parts = [
                    (hv_pre, False),
                    (hv_match, True),
                    (hv_suf, False),
                ]
                hv_non_empty = [(txt, b) for txt, b in hv_parts if txt]
                for j, (txt, b) in enumerate(hv_non_empty):
                    if j > 0:
                        segments.append((" ", False))
                        plain_parts.append(" ")
                    segments.append((txt, b))
                    plain_parts.append(txt)

                segments.append((close_br, False))
                plain_parts.append(close_br)

        return "".join(plain_parts), segments

    def analyze_text(self):
        if self._folder_files:
            self._run_folder_analysis_with_progress()
            return
        text = self._full_source_text if self._full_source_text is not None else self.input_text.get("1.0", "end-1c").strip()
        if not text:
            messagebox.showinfo("Thiếu văn bản", "Vui lòng dán đoạn văn bản hoặc mở file .txt/.epub trước khi phân tích.")
            return

        lang = self._detect_language(text)
        self.last_lang = lang
        min_freq = self.min_freq_var.get()
        filter_dup = self.filter_existing_var.get()
        existing_set = self.existing_rules.get(lang, set())
        existing_suf_set = self.existing_suffixes.get(lang, set())

        rule_counts = Counter()
        rule_examples = defaultdict(list)
        rule_is_curated = {}

        lang_rules = SUFFIX_MAP.get(lang, {})
        compiled_map = COMPILED_SUFFIX_PATTERNS.get(lang, {})

        for tag, suffix_dict in lang_rules.items():
            pat = compiled_map.get(tag)
            if not pat:
                continue
            for m in pat.finditer(text):
                prefix, suffix = m.group(1), m.group(2)
                lhs_rule = f"{tag}{suffix}"
                if filter_dup and (lhs_rule in existing_set or suffix in existing_suf_set):
                    continue
                if lang == "zh" and not self._is_valid_zh_prefix(prefix):
                    continue
                if self._is_stopword_rule(tag, prefix, suffix, lang):
                    continue
                vi_template = suffix_dict[suffix]
                full_rule = f"{lhs_rule}={vi_template}"
                rule_counts[full_rule] += 1
                rule_is_curated[full_rule] = True
                ex = f"{prefix}{suffix}"
                if ex not in rule_examples[full_rule] and len(rule_examples[full_rule]) < 3:
                    rule_examples[full_rule].append(ex)

        if lang == "zh":
            self._discover_new_patterns_zh(text, rule_counts, rule_examples, existing_set, filter_dup, existing_suf_set)

        # Gộp các quy tắc trùng hậu tố (khác nhóm tag hoặc trùng mẫu) về 1 quy tắc chủ xuất hiện nhiều nhất
        grouped_by_suffix = defaultdict(list)
        for full_rule, count in rule_counts.items():
            lhs = full_rule.split("=", 1)[0].strip()
            suffix_key = RE_TAG_ANY.sub("", lhs).strip()
            if not suffix_key:
                continue
            grouped_by_suffix[suffix_key].append((
                count,
                1 if rule_is_curated.get(full_rule, False) else 0,
                full_rule,
            ))

        merged_rules = []
        for suffix_key, candidates in grouped_by_suffix.items():
            candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
            _best_count, _curated, best_rule = candidates[0]
            total_count = sum(c[0] for c in candidates)
            merged_examples = []
            for _cnt, _cur, cand_rule in candidates:
                for ex in rule_examples.get(cand_rule, []):
                    if ex not in merged_examples:
                        merged_examples.append(ex)
                        if len(merged_examples) >= 3:
                            break
                if len(merged_examples) >= 3:
                    break
            merged_rules.append((total_count, best_rule, merged_examples))

        merged_rules.sort(key=lambda x: (x[0], x[1]), reverse=True)

        self.suggested_items.clear()
        for count, full_rule, raw_examples in merged_rules:
            if count < min_freq:
                continue
            lhs = full_rule.split("=", 1)[0].strip()
            tag_match = RE_TAG_PREFIX.match(lhs)
            tag = tag_match.group(0) if tag_match else "<ne>" 
            sample_str, sample_segments = self._build_sample_data(lhs, raw_examples, lang)

            self.suggested_items.append({
                "selected": False,
                "tag": tag,
                "rule": full_rule,
                "freq": count,
                "raw_examples": raw_examples,
                "sample": sample_str,
                "sample_segments": sample_segments,
                "trans": "",
                "lang": lang,
            })

        self._sort_items(self.table.sort_col, self.table.sort_reverse)
        self._refresh_table()
        self._highlight_entities_in_text()

        lang_name = {"zh": "Tiếng Trung", "ja": "Tiếng Nhật", "ko": "Tiếng Hàn"}[lang]
        self.status_var.set(
            f"Ngôn ngữ: {lang_name} | Tìm thấy {len(self.suggested_items)} quy tắc | Đã chọn: 0."
        )

    def _discover_new_patterns_zh(self, text, rule_counts, rule_examples, existing_set, filter_dup, existing_suf_set=None):
        for pat, tag in CONTEXT_TRIGGERS.get("zh", []):
            for m in pat.finditer(text):
                phrase = m.group(1)
                if len(phrase) >= 3 and self._is_valid_zh_prefix(phrase[:-2]):
                    suffix = phrase[-2:] if len(phrase) >= 4 else phrase[-1:]
                    if suffix[0] in STOP_CHARS_ZH or suffix[-1] in STOP_CHARS_ZH:
                        continue
                    if self._is_stopword_rule(tag, phrase[:-len(suffix)], suffix, "zh"):
                        continue
                    lhs_rule = f"{tag}{suffix}"
                    if filter_dup and (lhs_rule in existing_set or (existing_suf_set and suffix in existing_suf_set)):
                        continue
                    hv_suffix = self._to_han_viet(suffix)
                    full_rule = f"{lhs_rule}={{0}} {hv_suffix}"
                    rule_counts[full_rule] += 1
                    if phrase not in rule_examples[full_rule] and len(rule_examples[full_rule]) < 3:
                        rule_examples[full_rule].append(phrase)

    def _highlight_entities_in_text(self, target_examples=None):
        """Bôi đậm nhanh các cụm từ đề xuất trong khung văn bản nguồn bằng regex + bisect."""
        self.input_text.tag_remove("bold_entity", "1.0", tk.END)
        words_to_bold = set()

        if target_examples:
            words_to_bold.update(w for w in target_examples if w)
        else:
            for item in self.suggested_items:
                words_to_bold.update(w for w in item["raw_examples"] if w)

        if not words_to_bold:
            return

        text = self.input_text.get("1.0", "end-1c")
        if not text:
            return

        line_starts = [0]
        for m in re.finditer("\n", text):
            line_starts.append(m.end())

        sorted_words = sorted(words_to_bold, key=len, reverse=True)
        pat = re.compile("|".join(re.escape(w) for w in sorted_words))

        for m in pat.finditer(text):
            s_pos, e_pos = m.start(), m.end()
            s_line = bisect_right(line_starts, s_pos)
            s_col = s_pos - line_starts[s_line - 1]
            e_line = bisect_right(line_starts, e_pos)
            e_col = e_pos - line_starts[e_line - 1]
            self.input_text.tag_add("bold_entity", f"{s_line}.{s_col}", f"{e_line}.{e_col}")

    def _sort_items(self, col_key: str, reverse: bool):
        def sort_key(item):
            if col_key == "select":
                return (1 if item["selected"] else 0, item["freq"], item["rule"].lower())
            if col_key == "tag":
                return (item["tag"], -item["freq"], item["rule"].lower())
            if col_key == "rule":
                return (item["rule"].lower(),)
            if col_key == "freq":
                return (item["freq"], item["rule"].lower())
            if col_key == "sample":
                return (item["sample"].lower(),)
            if col_key == "trans":
                return (item.get("trans", "").lower(),)
            return (item["freq"],)

        self.suggested_items.sort(key=sort_key, reverse=reverse)

    def _on_table_sort(self, col_key: str, reverse: bool):
        selected_objs = set(id(it) for it in self.table.get_selected_items())
        self._sort_items(col_key, reverse)
        preserve = [it for it in self.suggested_items if id(it) in selected_objs]
        self._refresh_table(preserve_objs=preserve)

    def _get_filtered_items(self):
        tag_filter = self.tag_filter_var.get()
        q = self.search_var.get().strip().lower()
        res = []
        for item in self.suggested_items:
            if tag_filter != "ALL" and item["tag"] != tag_filter:
                continue
            if q and q not in item["rule"].lower() and q not in item["sample"].lower() and q not in item.get("trans", "").lower():
                continue
            res.append(item)
        return res

    def _refresh_table(self, preserve_objs=None):
        filtered = self._get_filtered_items()
        self.table.set_items(filtered, preserve_selected_objs=preserve_objs)
        self._update_selection_status()

    def _update_selection_status(self):
        if not self.suggested_items:
            return
        selected_cnt = sum(1 for it in self.suggested_items if it["selected"])
        shown_cnt = len(self.table.items)
        total_cnt = len(self.suggested_items)
        lang_name = {"zh": "Tiếng Trung", "ja": "Tiếng Nhật", "ko": "Tiếng Hàn"}.get(self.last_lang, "")
        self.status_var.set(
            f"Ngôn ngữ: {lang_name} | Hiển thị {shown_cnt}/{total_cnt} quy tắc | Đã chọn: {selected_cnt}."
        )

    def _on_row_select(self, item):
        self._highlight_entities_in_text(item["raw_examples"])
        first_word = item["raw_examples"][0] if item["raw_examples"] else ""
        if first_word:
            pos = self.input_text.search(first_word, "1.0", stopindex=tk.END)
            if pos:
                self.input_text.see(pos)

    def _change_items_tag(self, items, new_tag: str):
        if not items:
            return
        for it in items:
            if "=" in it["rule"]:
                lhs, rhs = it["rule"].split("=", 1)
            else:
                lhs, rhs = it["rule"], "{0}"
            lhs_s = lhs.strip()
            if RE_TAG_PREFIX.match(lhs_s):
                new_lhs = RE_TAG_PREFIX.sub(new_tag, lhs_s, count=1)
            else:
                new_lhs = f"{new_tag}{lhs_s}"
            it["tag"] = new_tag
            it["rule"] = f"{new_lhs}={rhs}"
            sample_str, sample_segments = self._build_sample_data(
                new_lhs, it["raw_examples"], it.get("lang", self.last_lang)
            )
            it["sample"] = sample_str
            it["sample_segments"] = sample_segments
        self._refresh_table(preserve_objs=items)
        self.status_var.set(f"Đã đổi nhóm {len(items)} quy tắc sang {new_tag}.")

    def _apply_tag_change(self):
        items = self.table.get_selected_items()
        if not items:
            messagebox.showinfo("Chưa chọn dòng", "Vui lòng bôi đen/chọn ít nhất 1 dòng trong bảng để đổi nhóm.")
            return
        self._change_items_tag(items, self.change_tag_var.get())

    def _on_row_double_click(self, item):
        edit_win = tk.Toplevel(self.root)
        edit_win.title("Chỉnh sửa quy tắc")
        edit_win.geometry("520x190")
        edit_win.resizable(False, False)
        edit_win.transient(self.root)
        edit_win.grab_set()

        tag_row = ttk.Frame(edit_win)
        tag_row.pack(fill=tk.X, padx=14, pady=(12, 6))
        ttk.Label(tag_row, text="Nhóm (Tag):").pack(side=tk.LEFT, padx=(0, 6))
        tag_var = tk.StringVar(value=item.get("tag", "<ne>"))
        tag_cb = ttk.Combobox(
            tag_row,
            textvariable=tag_var,
            values=["<ne>", "<location>", "<skill>", "<item>", "<sect>"],
            state="readonly",
            width=14,
        )
        tag_cb.pack(side=tk.LEFT)

        ttk.Label(edit_win, text="Quy tắc (<tag>Hậu_tố=Nghĩa_Việt {0}):").pack(anchor=tk.W, padx=14, pady=(4, 4))
        rule_var = tk.StringVar(value=item["rule"])
        entry = ttk.Entry(edit_win, textvariable=rule_var, font=("Consolas", 11))
        entry.pack(fill=tk.X, padx=14, pady=(0, 12))
        entry.focus_set()
        entry.icursor(tk.END)

        def on_tag_pick(_event=None):
            new_t = tag_var.get()
            cur = rule_var.get().strip()
            if RE_TAG_PREFIX.match(cur):
                rule_var.set(RE_TAG_PREFIX.sub(new_t, cur, count=1))
            else:
                rule_var.set(f"{new_t}{cur}")

        tag_cb.bind("<<ComboboxSelected>>", on_tag_pick)

        def save_edit():
            new_val = rule_var.get().strip()
            if "=" in new_val:
                item["rule"] = new_val
                lhs = new_val.split("=", 1)[0].strip()
                m = RE_TAG_PREFIX.match(lhs)
                if m:
                    item["tag"] = m.group(0)
                sample_str, sample_segments = self._build_sample_data(
                    lhs, item["raw_examples"], item.get("lang", self.last_lang)
                )
                item["sample"] = sample_str
                item["sample_segments"] = sample_segments
                self._refresh_table(preserve_objs=[item])
            edit_win.destroy()

        btn_frame = ttk.Frame(edit_win)
        btn_frame.pack(fill=tk.X, padx=14, pady=(0, 10))
        ttk.Button(btn_frame, text="Lưu thay đổi", style="Accent.TButton", command=save_edit).pack(side=tk.RIGHT)
        ttk.Button(btn_frame, text="Hủy", command=edit_win.destroy).pack(side=tk.RIGHT, padx=(0, 6))
        edit_win.bind("<Return>", lambda e: save_edit())
        edit_win.bind("<Escape>", lambda e: edit_win.destroy())

    def _call_translator(self, text: str, engine: str) -> str:
        if not text.strip():
            return ""
        try:
            if engine == "google":
                q = urllib.parse.quote(text)
                url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=vi&dt=t&q={q}"
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    return "".join(part[0] for part in data[0] if part[0])
            else:
                url = "https://www.bing.com/ttranslatev3?isVertical=1&IG=1&IID=translator.5023.1"
                payload = urllib.parse.urlencode({
                    "fromLang": "auto-detect",
                    "to": "vi",
                    "text": text
                }).encode("utf-8")
                req = urllib.request.Request(
                    url, data=payload,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                        "Content-Type": "application/x-www-form-urlencoded"
                    }
                )
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    return data[0]["translations"][0]["text"]
        except Exception as e:
            return f"[Lỗi dịch {engine}: {e}]"

    def translate_selected(self, engine: str):
        selected_items = self.table.get_selected_items()
        if not selected_items:
            messagebox.showinfo("Chưa chọn dòng", "Vui lòng chọn ít nhất 1 quy tắc trong bảng để dịch.")
            return

        engine_label = "Google Translate" if engine == "google" else "Bing Translator"
        self.status_var.set(f"Đang dịch {len(selected_items)} quy tắc bằng {engine_label}...")

        def worker():
            last_preview = ""
            for item in selected_items:
                lhs, rhs = item["rule"].split("=", 1)
                suffix_raw = RE_TAG_ANY.sub("", lhs).strip()
                vi_suffix = self._call_translator(suffix_raw, engine).strip().lower()

                if "{0}" in rhs:
                    if rhs.strip().startswith("{0}"):
                        new_rhs = f"{{0}} {vi_suffix}"
                    else:
                        new_rhs = f"{vi_suffix} {{0}}"
                else:
                    new_rhs = f"{{0}} {vi_suffix}"

                item["rule"] = f"{lhs}={new_rhs}"

                examples_to_trans = item["raw_examples"] if item["raw_examples"] else [suffix_raw]
                joined_ex = "\n".join(examples_to_trans)
                vi_joined = self._call_translator(joined_ex, engine).strip()
                vi_parts = [p.strip() for p in vi_joined.splitlines() if p.strip()]
                item["trans"] = " | ".join(vi_parts) if vi_parts else vi_joined

                last_preview = f"[{engine_label}] Quy tắc: {item['rule']}  |  Ví dụ: {examples_to_trans[0]} → {item['trans']}"

            def on_done():
                self._refresh_table(preserve_objs=selected_items)
                if last_preview:
                    self.trans_result_var.set(last_preview)
                self.status_var.set(f"Đã dịch xong {len(selected_items)} quy tắc qua {engine_label}.")

            self.root.after(0, on_done)

        threading.Thread(target=worker, daemon=True).start()

    def _set_highlighted_rows(self, state: bool):
        highlighted = self.table.get_selected_items()
        if not highlighted:
            messagebox.showinfo(
                "Chưa chọn dòng",
                "Vui lòng bôi đen/chọn ít nhất 1 dòng trong bảng (Click, Ctrl+Click hoặc Shift+Click)."
            )
            return
        for it in highlighted:
            it["selected"] = state
        self.table.redraw()
        self._update_selection_status()

    def _toggle_all(self, state: bool):
        for item in self._get_filtered_items():
            item["selected"] = state
        self._refresh_table()

    def _get_selected_rules(self):
        return [item["rule"] for item in self.suggested_items if item["selected"]]

    def copy_selected_rules(self):
        rules = self._get_selected_rules()
        if not rules:
            messagebox.showwarning("Chưa chọn quy tắc", "Vui lòng chọn ít nhất 1 quy tắc để sao chép.")
            return
        output = "\n".join(rules)
        self.root.clipboard_clear()
        self.root.clipboard_append(output)
        self.status_var.set(f"Đã sao chép {len(rules)} quy tắc vào Clipboard.")

    def append_to_rule_file(self):
        rules = self._get_selected_rules()
        if not rules:
            messagebox.showwarning("Chưa chọn quy tắc", "Vui lòng chọn ít nhất 1 quy tắc để lưu.")
            return

        source_for_lang = self._full_source_text if self._full_source_text is not None else self.input_text.get("1.0", tk.END)
        lang = self._detect_language(source_for_lang) if source_for_lang.strip() else self.last_lang
        filepath = self._get_rule_file_path(lang)
        parent_dir = os.path.dirname(filepath)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)

        try:
            file_lhs = set()
            file_suffixes = set()
            if os.path.exists(filepath):
                with open(filepath, "r", encoding="utf-8") as f:
                    for line in f:
                        s = line.strip()
                        if s and not s.startswith("#") and "=" in s:
                            lhs_f = s.split("=", 1)[0].strip()
                            file_lhs.add(lhs_f)
                            suf_f = RE_TAG_ANY.sub("", lhs_f).strip()
                            if suf_f:
                                file_suffixes.add(suf_f)

            unique_rules = []
            seen_lhs = set()
            seen_suffixes = set()
            for r in rules:
                lhs = r.split("=", 1)[0].strip()
                suf = RE_TAG_ANY.sub("", lhs).strip()
                if (
                    lhs not in file_lhs
                    and lhs not in seen_lhs
                    and (not suf or (suf not in file_suffixes and suf not in seen_suffixes))
                ):
                    unique_rules.append(r)
                    seen_lhs.add(lhs)
                    if suf:
                        seen_suffixes.add(suf)

            if not unique_rules:
                messagebox.showinfo("Không có quy tắc mới", "Tất cả quy tắc đã chọn đều đã tồn tại trong file đích.")
                return

            need_newline = False
            if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
                with open(filepath, "rb") as f:
                    f.seek(-1, os.SEEK_END)
                    if f.read(1) != b"\n":
                        need_newline = True

            with open(filepath, "a", encoding="utf-8") as f:
                if need_newline:
                    f.write("\n")
                f.write("\n".join(unique_rules) + "\n")

            self.existing_rules[lang].update(seen_lhs)
            self.existing_suffixes[lang].update(seen_suffixes)
            skipped = len(rules) - len(unique_rules)
            msg = f"Đã thêm {len(unique_rules)} quy tắc mới vào:\n{filepath}"
            if skipped > 0:
                msg += f"\n(Đã bỏ qua {skipped} quy tắc trùng lặp.)"

            self.status_var.set(f"Đã lưu nối tiếp {len(unique_rules)} quy tắc vào {os.path.basename(filepath)}.")
            messagebox.showinfo("Thành công", msg)
        except Exception as e:
            messagebox.showerror("Lỗi ghi file", f"Không thể ghi vào file:\n{e}")


def _hide_windows_console():
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


if __name__ == "__main__":
    _hide_windows_console()
    root = tk.Tk()
    app = RuleSuggesterApp(root)
    root.mainloop()