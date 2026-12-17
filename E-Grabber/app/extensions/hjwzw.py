"""
Extension for Hjwzw / Hoàng Kim Ốc Trung Văn (tw.hjwzw.com / 黃金屋中文) - Traditional Chinese novels.

Structure (verified 2026-12-05):
  Book page:    https://tw.hjwzw.com/Book/{book_id}
  Chapter list: https://tw.hjwzw.com/Book/Chapter/{book_id}  (div#tbchapterlist a)
  Read page:    https://tw.hjwzw.com/Book/Read/{book_id},{chapter_id}
  Metadata:     Title in h1 / <title> ("書名/作者/..."), Author, Category, Status,
                Cover image, Synopsis on /Book/{book_id}
  Content:      #AllySite / div[style*='font-size'] / highest-density <p> or <br> block
"""
import html as html_lib
import re
import time
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup, Comment
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent


PLACEHOLDER_AUTHORS = {"", "未知", "佚名", "無名", "无名", "黃金屋", "黄金屋", "hjwzw"}

JUNK_SELECTORS = (
    "script, style, noscript, iframe, ins, input, button, form, select, option, svg, "
    "nav, header, footer, .ads, .ad, .advertisement, .toplink, .bottomlink, "
    ".read_nav, .page_nav, .chapter_nav, .prenext, #banner, .banner"
)

NAV_TEXT_RE = re.compile(
    r"^(?:上一頁|下一頁|上一章|下一章|上一篇|下一篇|返回目錄|目錄|書頁|返回書頁|加入書籤|投推薦票|章節報錯|報錯|首頁)$"
)

WATERMARK_PATTERNS = (
    r"(?im)^.*?(?:tw\.|www\.)?hjwzw\.com.*$",
    r"(?im)^.*?黃金屋(?:中文)?(?:網)?.*$",
    r"(?im)^.*?黄金屋(?:中文)?(?:网)?.*$",
    r"(?im)^.*?請記住本站域名.*$",
    r"(?im)^.*?请记住本站域名.*$",
    r"(?im)^.*?(?:上一章|下一章|目錄|章節報錯)\s*(?:上一章|下一章|目錄|章節報錯).*$",
)


class HjwzwExtension(BaseExtension):

    REQUEST_TIMEOUT = 30
    PAGE_DELAY = 0.15

    @property
    def name(self) -> str:
        return "Hjwzw (黃金屋中文)"

    @property
    def site_url(self) -> str:
        return "https://tw.hjwzw.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["tw.hjwzw.com", "hjwzw.com", "hjwzw"]

    @property
    def icon(self) -> str:
        return "🏠"

    # ───────────────────────── URL helpers ─────────────────────────

    @staticmethod
    def _extract_book_id(url: str) -> str:
        clean = (url or "").strip().split("#")[0].split("?")[0]
        # Matches /Book/Chapter/41178, /Book/Read/23735,2875966, /Book/24632
        m = re.search(r"/Book/(?:Chapter|Read/)?(\d+)", clean, flags=re.IGNORECASE)
        if m:
            return m.group(1)
        m2 = re.search(r"/(\d+)(?:,\d+)?(?:\.html?)?$", clean)
        return m2.group(1) if m2 else ""

    @classmethod
    def _origin(cls, url: str) -> str:
        parsed = urlparse(url or "")
        return f"{parsed.scheme or 'https'}://{parsed.netloc or 'tw.hjwzw.com'}"

    @classmethod
    def _book_url(cls, url: str) -> str:
        origin = cls._origin(url)
        bid = cls._extract_book_id(url)
        if bid:
            return f"{origin}/Book/{bid}"
        return (url or "").strip().split("#")[0].split("?")[0]

    @classmethod
    def _chapter_list_url(cls, url: str) -> str:
        origin = cls._origin(url)
        bid = cls._extract_book_id(url)
        if bid:
            return f"{origin}/Book/Chapter/{bid}"
        return cls._book_url(url)

    # ───────────────────────── HTTP & encoding helpers ─────────────────────────

    def _session(self, session=None) -> requests.Session:
        s = session or requests.Session()
        if "User-Agent" not in s.headers or "python-requests" in str(s.headers.get("User-Agent", "")).lower():
            s.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8,vi;q=0.7",
            })
        return s

    @staticmethod
    def _decode_response(resp: requests.Response) -> str:
        raw = resp.content or b""
        head = raw[:4096].decode("ascii", errors="ignore")
        m = re.search(r"charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", head, flags=re.IGNORECASE)
        if m:
            enc = m.group(1).strip().lower()
            if enc in ("big5", "big5-hkscs", "cp950"):
                return raw.decode("big5", errors="replace")
            if enc in ("gb2312", "gbk", "gb18030"):
                return raw.decode("gb18030", errors="replace")
            try:
                return raw.decode(enc, errors="replace")
            except LookupError:
                pass
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("big5", errors="replace")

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
    def _text_to_html(text: str) -> str:
        parts = []
        for ln in (text or "").replace("\r\n", "\n").splitlines():
            t = ln.replace("\xa0", " ").strip()
            if t:
                parts.append(f"<p>{html_lib.escape(t)}</p>")
        return "\n".join(parts)

    @staticmethod
    def _clean_text(raw: str) -> str:
        cleaned = (raw or "").replace("\xa0", " ")
        for pat in WATERMARK_PATTERNS:
            cleaned = re.sub(pat, "", cleaned)
        return re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book_url = self._book_url(url)
        soup = self._soup(book_url, session)
        bid = self._extract_book_id(book_url)

        # Title
        title = ""
        h1 = soup.select_one("h1")
        if h1 and h1.get_text(" ", strip=True):
            title = h1.get_text(" ", strip=True)
        if not title and soup.title and soup.title.string:
            t = soup.title.string.strip()
            # Format: "書名/作者/書名txt下載-黃金屋中文"
            title = re.split(r"[/_\-|]", t)[0].strip()
        title = title or "Không rõ"

        page_text = soup.get_text("\n", strip=True).replace("\xa0", " ")

        # Author
        author = ""
        for sel in ('a[href*="/Book/Author"]', 'a[href*="/Author/"]', ".author"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                author = el.get_text(" ", strip=True)
                break
        if not author:
            m_auth = re.search(r"作\s*者\s*[：:]\s*([^\n\r/]+)", page_text)
            if m_auth:
                author = re.split(r"\s+(?:類\s*別|狀\s*態|更\s*新|字\s*數)", m_auth.group(1).strip())[0].strip()
        if not author and soup.title and soup.title.string and "/" in soup.title.string:
            parts = [p.strip() for p in soup.title.string.split("/")]
            if len(parts) >= 2 and parts[1]:
                author = parts[1]
        if author.lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        # Cover URL
        cover_url = ""
        for img in soup.find_all("img"):
            src = (img.get("src") or "").strip()
            if not src or src.startswith("data:") or src.lower().endswith(".svg"):
                continue
            low = src.lower()
            if any(k in low for k in ("cover", "book", "upload", "pic", "img")) or (bid and bid in low):
                if "logo" not in low and "icon" not in low:
                    cover_url = urljoin(book_url, src)
                    break
        if not cover_url:
            og_img = soup.select_one('meta[property="og:image"]')
            if og_img and og_img.get("content"):
                cover_url = urljoin(book_url, og_img["content"].strip())

        # Genres
        genres = []
        for a in soup.select('a[href*="/Channel/"], a[href*="/Category/"]'):
            g = a.get_text(" ", strip=True)
            if g and g not in ("首頁", "黃金屋中文", title) and g not in genres and len(g) < 25:
                genres.append(g)
        if not genres:
            m_cat = re.search(r"(?:類\s*別|分\s*類)\s*[：:]\s*([^\n\r|｜]+)", page_text)
            if m_cat:
                c = m_cat.group(1).strip()
                if c and len(c) < 25:
                    genres.append(c)

        # Status
        status = ""
        m_st = re.search(r"(?:狀\s*態|進\s*度)\s*[：:]\s*([^\n\r]+)", page_text)
        st_str = m_st.group(1).strip() if m_st else page_text
        if any(k in st_str for k in ("已完結", "完結", "完本", "全本")):
            status = "Hoàn thành"
        elif any(k in st_str for k in ("連載中", "連載", "更新中")):
            status = "Đang ra"

        # Description
        description = ""
        for sel in ("#bookintro", ".bookintro", ".intro", "#intro", ".description"):
            el = soup.select_one(sel)
            if el and len(el.get_text(strip=True)) >= 15:
                description = self._text_to_html(el.get_text("\n", strip=True))
                break
        if not description:
            m_desc = re.search(
                r"(?:內容簡介|作品簡介|簡介)\s*[：:]\s*(.*?)(?:\n\s*(?:最新章節|開始閱讀|章節目錄|立即閱讀)|$)",
                page_text,
                flags=re.DOTALL,
            )
            if m_desc and len(m_desc.group(1).strip()) >= 15:
                description = self._text_to_html(m_desc.group(1).strip()[:2000])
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

    # ───────────────────────── chapter list ─────────────────────────

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        chap_list_url = self._chapter_list_url(url)
        book_url = self._book_url(url)
        soup = self._soup(chap_list_url, session, referer=book_url)

        container = soup.select_one("#tbchapterlist") or soup.select_one(".chapterlist, #list") or soup
        links = container.find_all("a", href=True)

        seen = set()
        items: list[tuple[str, str]] = []
        for a in links:
            raw_href = (a.get("href") or "").strip()
            if not raw_href or raw_href.startswith(("javascript:", "#")):
                continue
            if "/Book/Read/" not in raw_href and not re.search(r"/\d+,\d+$", raw_href):
                continue
            href = urljoin(chap_list_url, raw_href).split("#")[0].split("?")[0]
            if href in seen:
                continue
            seen.add(href)
            title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            items.append((href, title))

        return [
            ChapterInfo(index=i + 1, title=title or f"Chương {i + 1}", url=href)
            for i, (href, title) in enumerate(items)
        ]

    # ───────────────────────── chapter content ─────────────────────────

    def _extract_paras_from_node(self, node) -> list[str]:
        if node is None:
            return []
        work = BeautifulSoup(str(node), "lxml")
        root = work.body or work

        for comment in root.find_all(string=lambda t: isinstance(t, Comment)):
            comment.extract()
        for junk in root.select(JUNK_SELECTORS):
            junk.decompose()
        for h1 in root.find_all("h1"):
            h1.decompose()
        for a in list(root.find_all("a")):
            if NAV_TEXT_RE.match(a.get_text(" ", strip=True)) or "hjwzw" in (a.get("href") or "").lower():
                a.decompose()
        for br in root.find_all("br"):
            br.replace_with("\n")

        paras = []
        p_tags = root.find_all("p")
        if len(p_tags) >= 2:
            for p in p_tags:
                txt = self._clean_text(p.get_text(" ", strip=True))
                if txt and not NAV_TEXT_RE.match(txt):
                    paras.append(f"<p>{html_lib.escape(txt)}</p>")
            if paras:
                return paras

        raw_txt = self._clean_text(root.get_text("\n"))
        for ln in raw_txt.splitlines():
            t = ln.replace("\xa0", " ").strip()
            if t and not NAV_TEXT_RE.match(t):
                paras.append(f"<p>{html_lib.escape(t)}</p>")
        return paras

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        chap_list_url = self._chapter_list_url(chapter_url)
        soup = self._soup(chapter_url, session, referer=chap_list_url)

        # Title
        title = ""
        for sel in ("h1", "#title", ".chapter-title"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                title = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                break
        if not title and soup.title and soup.title.string:
            title = re.split(r"[-_|]", soup.title.string.strip())[0].strip()

        # Candidate containers in priority order (Note: #AllySite on tw.hjwzw.com can be a header/partner bar)
        candidates = []
        for sel in (
            "div[style*='font-size: 20px']",
            "div[style*='font-size:20px']",
            "div[style*='font-size: 18px']",
            "div[style*='font-size:18px']",
            "#content",
            "#BookText",
            ".read_content",
            ".chapter-content",
        ):
            for el in soup.select(sel):
                candidates.append(el)

        # Also score all non-nav divs by paragraph/br density
        scored_divs = []
        for div in soup.find_all("div"):
            if div.find_parent(["nav", "header", "footer"]) or div.get("id") == "AllySite":
                continue
            if len(div.find_all("a")) > 12:
                continue
            p_cnt = len(div.find_all("p", recursive=False))
            br_cnt = len(div.find_all("br"))
            txt_len = len(div.get_text(strip=True))
            score = (p_cnt * 150) + (br_cnt * 60) + txt_len
            if (p_cnt >= 2 or br_cnt >= 3 or txt_len >= 120) and txt_len >= 60:
                scored_divs.append((score, div))
        scored_divs.sort(key=lambda x: x[0], reverse=True)
        for _, div in scored_divs[:5]:
            if div not in candidates:
                candidates.append(div)

        best_paras = []
        best_char_count = 0
        for cand in candidates:
            paras = self._extract_paras_from_node(cand)
            char_count = sum(len(p) for p in paras)
            if char_count > best_char_count:
                best_char_count = char_count
                best_paras = paras
            if len(paras) >= 3 and char_count >= 120:
                break

        # Final fallback: body-level extraction
        if not best_paras and soup.body:
            best_paras = self._extract_paras_from_node(soup.body)

        return ChapterContent(title=title, content_html="\n".join(best_paras))

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        return self._chapter_list_url(base_url)