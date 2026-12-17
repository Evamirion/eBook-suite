"""
Extension for BGNovel (m.bgnovel.com / www.bgnovel.com) - Chinese web novel site.

Structure (verified 2026-12-05):
  Novel URL:    https://m.bgnovel.com/{category}/{book_id}.html
                or https://m.bgnovel.com/{category}/{book_id}_0.html
  Pages/Parts:  No separate ToC page; the entire novel is split into sequential
                0-indexed pages: /{category}/{book_id}_0.html .. {book_id}_{N-1}.html
  Metadata:     Title, Author (作者：...), Status (状态：完结/连载),
                Genre (breadcrumb), Synopsis (作品简介) on page 0.
  Content:      Paragraphs inside #nr1 / #content / .content / largest text block,
                stripping promo/donation notices (墨香书阁, 自愿捐助网站) & pagination.
"""
import html as html_lib
import re
import time
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup, Comment
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent


PLACEHOLDER_AUTHORS = {"", "未知", "佚名", "无名", "bgnovel"}

JUNK_SELECTORS = (
    "script, style, noscript, iframe, ins, input, button, form, select, option, svg, "
    "nav, header, footer, .ads, .ad, .advertisement, .page, .pages, .pager, .pagination, "
    ".read_nav, .page_nav, .bottom_nav, .nr_page, .tuijian, .donate"
)

NOISE_LINE_PATTERNS = (
    r"^墨香书阁",
    r"^欢迎点击体验",
    r"^自愿捐助网站",
    r"^网站无广告收入",
    r"^怕迷路[，,]?可前往捐助",
    r"^点击前往捐助页面",
    r"^(?:反馈|收藏|来顶一下|返回首页|上一页|下一页|首页|尾页)$",
    r"^(?:www\.|m\.)?bgnovel\.com",
    r"^\d+/\d+$",
)


class BGNovelExtension(BaseExtension):

    REQUEST_TIMEOUT = 30
    PAGE_DELAY = 0.15

    @property
    def name(self) -> str:
        return "BGNovel"

    @property
    def site_url(self) -> str:
        return "https://m.bgnovel.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["m.bgnovel.com", "bgnovel.com", "bgnovel"]

    @property
    def icon(self) -> str:
        return "📑"

    # ───────────────────────── URL helpers ─────────────────────────

    @staticmethod
    def _extract_parts(url: str) -> tuple[str, str, str]:
        """Return (origin, category, book_id) from any bgnovel URL."""
        clean = (url or "").strip().split("#")[0].split("?")[0]
        parsed = urlparse(clean)
        origin = f"{parsed.scheme or 'https'}://{parsed.netloc or 'm.bgnovel.com'}"
        path = parsed.path.strip("/")

        # Matches: /{category}/{book_id}.html or /{category}/{book_id}_{page}.html
        m = re.match(r"^([^/]+)/(\d+)(?:_(\d+))?(?:\.html?)?$", path, flags=re.IGNORECASE)
        if m:
            return origin, m.group(1), m.group(2)

        return origin, "", ""

    @classmethod
    def _first_page_url(cls, url: str) -> str:
        origin, cat, book_id = cls._extract_parts(url)
        if cat and book_id:
            return f"{origin}/{cat}/{book_id}_0.html"
        return (url or "").strip().split("#")[0].split("?")[0]

    @classmethod
    def _canonical_book_url(cls, url: str) -> str:
        origin, cat, book_id = cls._extract_parts(url)
        if cat and book_id:
            return f"{origin}/{cat}/{book_id}.html"
        return (url or "").strip().split("#")[0].split("?")[0]

    # ───────────────────────── HTTP & encoding helpers ─────────────────────────

    def _session(self, session=None) -> requests.Session:
        s = session or requests.Session()
        if "User-Agent" not in s.headers or "python-requests" in str(s.headers.get("User-Agent", "")).lower():
            s.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,vi;q=0.7",
            })
        return s

    @staticmethod
    def _decode_response(resp: requests.Response) -> str:
        raw = resp.content or b""
        head = raw[:4096].decode("ascii", errors="ignore")
        m = re.search(r"charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", head, flags=re.IGNORECASE)
        if m:
            enc = m.group(1).strip().lower()
            if enc in ("gb2312", "gbk", "gb18030"):
                return raw.decode("gb18030", errors="replace")
            try:
                return raw.decode(enc, errors="replace")
            except LookupError:
                pass

        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("gb18030", errors="replace")

    def _get_html(self, url: str, session=None, referer: str = None, retries: int = 2) -> str:
        s = self._session(session)
        headers = {"Referer": referer} if referer else None
        last_exc = None
        for attempt in range(retries + 1):
            try:
                resp = s.get(url, headers=headers, timeout=self.REQUEST_TIMEOUT)
                resp.raise_for_status()
                return self._decode_response(resp)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
        raise last_exc

    def _soup(self, url: str, session=None, referer: str = None) -> BeautifulSoup:
        return BeautifulSoup(self._get_html(url, session=session, referer=referer), "lxml")

    # ───────────────────────── text helpers ─────────────────────────

    @staticmethod
    def _is_noise_line(txt: str) -> bool:
        t = (txt or "").replace("\xa0", " ").strip()
        if not t:
            return True
        return any(re.search(pat, t, flags=re.IGNORECASE) for pat in NOISE_LINE_PATTERNS)

    @classmethod
    def _text_to_html(cls, text: str) -> str:
        parts = []
        for line in (text or "").replace("\r\n", "\n").split("\n"):
            line = line.replace("\xa0", " ").strip()
            if line and not cls._is_noise_line(line):
                parts.append(f"<p>{html_lib.escape(line)}</p>")
        return "\n".join(parts)

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        first_url = self._first_page_url(url)
        book_url = self._canonical_book_url(url)
        soup = self._soup(first_url, session)
        origin, cat, book_id = self._extract_parts(first_url)

        # Title
        title = ""
        for sel in ("h1", ".nr_title", ".title", ".book_title"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                t = el.get_text(" ", strip=True)
                t = re.sub(r"\(\d+\)$", "", t).strip()
                if t:
                    title = t
                    break
        if not title and soup.title and soup.title.string:
            t = soup.title.string.strip()
            t = re.split(r"[_\-|]", t)[0].strip()
            title = re.sub(r"\(\d+\)$", "", t).strip()
        title = title or "Không rõ"

        page_text = soup.get_text("\n", strip=True).replace("\xa0", " ")

        # Author (作者：...)
        author = ""
        m_auth = re.search(r"作\s*者\s*[：:]\s*([^\n\r]+)", page_text)
        if m_auth:
            cand = m_auth.group(1).strip()
            cand = re.split(r"\s+(?:状态|时间|类别|字数)[：:]", cand)[0].strip()
            author = cand
        if author.lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        # Status (状态：完结 / 连载)
        status = ""
        m_stat = re.search(r"状\s*态\s*[：:]\s*([^\n\r]+)", page_text)
        if m_stat:
            raw_st = re.split(r"\s+(?:时间|作者|类别)[：:]", m_stat.group(1).strip())[0].strip()
            if any(k in raw_st for k in ("完", "全本")):
                status = "Hoàn thành"
            elif "连载" in raw_st:
                status = "Đang ra"
            else:
                status = raw_st

        # Genres (from breadcrumb: 首页 > 穿越重生)
        genres = []
        for a in soup.select(".crumbs a, .breadcrumb a, .nav a, .path a"):
            g = a.get_text(" ", strip=True)
            if g and g not in ("首页", "返回首页", title) and g not in genres and len(g) < 30:
                genres.append(g)
        if not genres:
            m_bc = re.search(r"首页\s*[>›»]\s*([^\n\r>›»]+)", page_text)
            if m_bc:
                g = m_bc.group(1).strip()
                if g and len(g) < 30:
                    genres.append(g)
        if not genres and cat:
            genres.append(cat)

        # Cover URL (site usually has no cover image)
        cover_url = ""
        for sel in (".book_img img", ".cover img", ".img img", 'meta[property="og:image"]'):
            el = soup.select_one(sel)
            if not el:
                continue
            cand = (el.get("content") or el.get("src") or "").strip()
            if cand and not cand.startswith("data:") and not cand.lower().endswith((".svg", ".ico")):
                if "logo" not in cand.lower():
                    cover_url = urljoin(first_url, cand)
                    break

        # Description (作品简介 section before 第1章)
        description = ""
        m_syn = re.search(
            r"作品简介\s*[:：]?\s*\n(.*?)(?:\n\s*第\s*[0-9一二三四五六七八九十百千万]+\s*[章节回节]|$)",
            page_text,
            flags=re.DOTALL,
        )
        if m_syn:
            syn_txt = m_syn.group(1).strip()
            if len(syn_txt) >= 10:
                description = self._text_to_html(syn_txt[:2000])
        if not description:
            meta_desc = soup.select_one('meta[name="description"], meta[property="og:description"]')
            if meta_desc and meta_desc.get("content"):
                description = self._text_to_html(meta_desc["content"].strip())

        return NovelInfo(
            title=title,
            author=author,
            cover_url=cover_url,
            description=description,
            genres=genres,
            status=status,
            url=book_url,
        )

    # ───────────────────────── chapter / page list ─────────────────────────

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        first_url = self._first_page_url(url)
        soup = self._soup(first_url, session)
        origin, cat, book_id = self._extract_parts(first_url)

        if not (cat and book_id):
            return [ChapterInfo(index=1, title="Phần 1", url=first_url)]

        page_re = re.compile(rf"/{re.escape(cat)}/{re.escape(book_id)}_(\d+)\.html", flags=re.IGNORECASE)
        max_idx = 0
        option_titles: dict[int, str] = {}

        # 1. Inspect <select><option> page jumper
        for opt in soup.find_all("option"):
            val = (opt.get("value") or "").strip()
            txt = re.sub(r"\s+", " ", opt.get_text(" ", strip=True)).strip()
            m_val = page_re.search(urljoin(first_url, val)) if val else None
            if m_val:
                idx = int(m_val.group(1))
                max_idx = max(max_idx, idx)
                if txt:
                    option_titles[idx] = txt
            else:
                # Some templates use 1-based page numbers in option text like "Title(101)"
                m_par = re.search(r"\((\d+)\)\s*$", txt)
                if m_par:
                    max_idx = max(max_idx, int(m_par.group(1)) - 1)

        # 2. Inspect pagination <a> links (including 尾页)
        for a in soup.find_all("a", href=True):
            href = urljoin(first_url, a["href"].strip())
            m = page_re.search(href)
            if m:
                max_idx = max(max_idx, int(m.group(1)))

        # 3. Inspect standalone total-page indicators if links were incomplete
        if max_idx == 0:
            for el in soup.select(".page, .pages, .pager, .pagination"):
                txt = el.get_text(" ", strip=True)
                for num_str in re.findall(r"\b(\d+)\b", txt):
                    n = int(num_str)
                    if 1 < n < 5000:
                        max_idx = max(max_idx, n - 1)

        chapters = []
        for idx in range(0, max_idx + 1):
            page_url = f"{origin}/{cat}/{book_id}_{idx}.html"
            ch_title = option_titles.get(idx) or f"Phần {idx + 1}"
            chapters.append(ChapterInfo(index=idx + 1, title=ch_title, url=page_url))

        return chapters

    # ───────────────────────── chapter content ─────────────────────────

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        book_url = self._first_page_url(chapter_url)
        soup = self._soup(chapter_url, session, referer=book_url)

        # Title
        title = ""
        for sel in ("h1", ".nr_title", ".title"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                title = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                break
        if not title and soup.title and soup.title.string:
            title = re.split(r"[_\-|]", soup.title.string.strip())[0].strip()

        # Select primary reading container
        content_el = None
        for sel in ("#nr1", "#nr", "#content", ".nr_nr", ".read_content", ".content", "article"):
            cand = soup.select_one(sel)
            if cand and len(cand.get_text(strip=True)) >= 40:
                content_el = cand
                break

        if content_el is None:
            # Pick the div with the largest number of <p> paragraphs or text
            best_div, best_score = None, 0
            for div in soup.find_all("div"):
                if div.find_parent(["nav", "header", "footer"]):
                    continue
                p_cnt = len(div.find_all("p", recursive=False))
                t_len = len(div.get_text(strip=True))
                score = p_cnt * 150 + t_len
                if t_len >= 80 and score > best_score:
                    best_score = score
                    best_div = div
            content_el = best_div or soup.body or soup

        work = BeautifulSoup(str(content_el), "lxml")
        root = work.body or work

        for comment in root.find_all(string=lambda t: isinstance(t, Comment)):
            comment.extract()
        for junk in root.select(JUNK_SELECTORS):
            junk.decompose()
        for h1 in root.find_all("h1"):
            h1.decompose()
        for a in list(root.find_all("a")):
            txt = a.get_text(" ", strip=True)
            href = (a.get("href") or "").lower()
            if self._is_noise_line(txt) or "墨香书阁" in txt or "捐助" in txt or "moxiang" in href:
                a.decompose()

        for br in root.find_all("br"):
            br.replace_with("\n")

        paras = []
        p_tags = root.find_all("p")
        if len(p_tags) >= 2:
            for p in p_tags:
                txt = p.get_text(" ", strip=True).replace("\xa0", " ").strip()
                if not txt or self._is_noise_line(txt):
                    continue
                # Skip duplicated metadata header lines inside content container
                if re.match(r"^(?:作者|状态|时间)\s*[：:]", txt):
                    continue
                paras.append(f"<p>{html_lib.escape(txt)}</p>")
        else:
            raw_txt = root.get_text("\n").replace("\xa0", " ")
            for ln in raw_txt.splitlines():
                txt = ln.strip()
                if not txt or self._is_noise_line(txt):
                    continue
                if re.match(r"^(?:作者|状态|时间)\s*[：:]", txt):
                    continue
                paras.append(f"<p>{html_lib.escape(txt)}</p>")

        return ChapterContent(title=title, content_html="\n".join(paras))

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        origin, cat, book_id = self._extract_parts(base_url)
        if cat and book_id:
            idx = max(0, chapter_num - 1)
            return f"{origin}/{cat}/{book_id}_{idx}.html"
        return self._first_page_url(base_url)