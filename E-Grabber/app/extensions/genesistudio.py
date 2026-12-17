"""
Extension for Genesis Studio (genesistudio.com) - Korean/Chinese/Original web novels.

Supports both Genesis Studio's Next.js App Router SSR pages (self.__next_f.push + DOM)
and legacy SvelteKit __data.json endpoints:
  Novel page:     https://genesistudio.com/novels/{slug}
  Chapter page:   https://genesistudio.com/novels/{slug}/{chapter_slug} (e.g. chapter-1)
  Behavior:       get_novel_info reports both Free and VIP (Premium) chapter counts
                  and full synopsis; get_chapter_list returns ONLY Free chapters for download.
"""
import html as html_lib
import json
import re
import time
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup, Comment
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent, parse_chapter_sort_key


PLACEHOLDER_AUTHORS = {"", "unknown", "n/a", "none", "genesis studio", "translation", "original"}

JUNK_SELECTORS = (
    "script, style, noscript, iframe, ins, input, button, form, svg, nav, header, footer, aside, "
    '[aria-hidden="true"], .ads, .ad, .advertisement, .comments, #comments'
)

NOISE_LINE_PATTERNS = (
    r"^New chapters are free for their first week\.",
    r"^Follow with Google",
    r"^Up next\s*Chapter\b",
    r"^Discuss this chapter on Discord",
    r"^New here\?\s*Join our Discord first",
)


class GenesisStudioExtension(BaseExtension):

    REQUEST_TIMEOUT = 30
    PAGE_DELAY = 0.25

    def __init__(self):
        self._chap_id_map: dict[str, str] = {}
        self._last_stats: dict[str, tuple[int, int, int]] = {}

    @property
    def name(self) -> str:
        return "Genesis Studio"

    @property
    def site_url(self) -> str:
        return "https://genesistudio.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["genesistudio.com", "genesistudio"]

    @property
    def icon(self) -> str:
        return "🧬"

    # ───────────────────────── URL helpers ─────────────────────────

    @staticmethod
    def _book_url(url: str) -> str:
        """Normalize novel or chapter URL to https://genesistudio.com/novels/{slug}."""
        clean = (url or "").strip().split("#")[0].split("?")[0].rstrip("/")
        clean = re.sub(r"/__data\.json$", "", clean, flags=re.IGNORECASE)
        m = re.match(r"^(https?://[^/]+/novels/[^/]+)", clean, flags=re.IGNORECASE)
        if m:
            return m.group(1)
        return clean

    @staticmethod
    def _slug(book_url: str) -> str:
        path = urlparse(book_url).path.strip("/")
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2 and parts[0].lower() == "novels":
            return parts[1]
        return parts[-1] if parts else ""

    # ───────────────────────── HTTP helpers ─────────────────────────

    def _session(self, session=None) -> requests.Session:
        s = session or requests.Session()
        if "User-Agent" not in s.headers or "python-requests" in str(s.headers.get("User-Agent", "")).lower():
            s.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
            })
        return s

    def _get_json(self, url: str, session=None, referer: str = None, retries: int = 1):
        s = self._session(session)
        headers = {"Accept": "application/json, text/plain, */*"}
        if referer:
            headers["Referer"] = referer
        for attempt in range(retries + 1):
            try:
                resp = s.get(url, headers=headers, timeout=self.REQUEST_TIMEOUT)
                if resp.status_code == 200 and "application/json" in (resp.headers.get("Content-Type") or "").lower():
                    return resp.json()
                if resp.status_code in (404, 410):
                    return None
            except Exception:
                pass
            if attempt < retries:
                time.sleep(0.3 * (attempt + 1))
        return None

    def _get_html(self, url: str, session=None, referer: str = None, retries: int = 2) -> str:
        s = self._session(session)
        headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        if referer:
            headers["Referer"] = referer
        last_exc = None
        for attempt in range(retries + 1):
            try:
                resp = s.get(url, headers=headers, timeout=self.REQUEST_TIMEOUT)
                resp.raise_for_status()
                resp.encoding = "utf-8"
                return resp.text
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
        raise last_exc

    # ───────────────────────── Next.js RSC & SvelteKit helpers ─────────────────────────

    @staticmethod
    def _extract_next_f_text(raw_html: str) -> str:
        """Decode all Next.js App Router self.__next_f.push([1, "..."]) chunks into plain text."""
        chunks = []
        for m in re.finditer(
            r'self\.__next_f\.push\(\[\s*\d+\s*,\s*("(?:\\.|[^"\\])*")\s*\]\)',
            raw_html or "",
            flags=re.DOTALL,
        ):
            try:
                chunks.append(json.loads(m.group(1)))
            except Exception:
                pass
        return "".join(chunks)

    @staticmethod
    def _extract_balanced_json_array(text: str, start_bracket_idx: int):
        """Extract a balanced JSON [...] array starting at start_bracket_idx."""
        if start_bracket_idx < 0 or start_bracket_idx >= len(text) or text[start_bracket_idx] != "[":
            return None
        depth = 0
        in_str = False
        escape = False
        for i in range(start_bracket_idx, len(text)):
            ch = text[i]
            if in_str:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[start_bracket_idx : i + 1])
                        except Exception:
                            return None
        return None

    @classmethod
    def _devalue_resolve(cls, pool: list, val, depth: int = 0):
        if depth > 10:
            return val
        if isinstance(val, dict):
            return {
                k: cls._devalue_resolve(
                    pool,
                    pool[v] if isinstance(v, int) and 0 <= v < len(pool) else v,
                    depth + 1,
                )
                for k, v in val.items()
            }
        if isinstance(val, list):
            return [
                cls._devalue_resolve(
                    pool,
                    pool[item] if isinstance(item, int) and 0 <= item < len(pool) else item,
                    depth + 1,
                )
                for item in val
            ]
        return val

    @classmethod
    def _extract_svelte_nodes(cls, json_data: dict) -> list[dict]:
        out = []
        if not isinstance(json_data, dict):
            return out
        for node in json_data.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            pool = node.get("data")
            if isinstance(pool, list) and pool and isinstance(pool[0], dict):
                resolved = cls._devalue_resolve(pool, pool[0])
                if isinstance(resolved, dict):
                    out.append(resolved)
        return out

    # ───────────────────────── text helpers ─────────────────────────

    @staticmethod
    def _text_to_html(text: str) -> str:
        parts = []
        for line in (text or "").replace("\r\n", "\n").split("\n"):
            line = line.strip()
            if line:
                parts.append(f"<p>{html_lib.escape(line)}</p>")
        return "\n".join(parts)

    @staticmethod
    def _chap_sort_key(url: str, title: str, chap_num=None) -> tuple:
        tag, parts = parse_chapter_sort_key(url, title, chap_num)
        return (tag, parts, str(url))

    @staticmethod
    def _is_noise_line(txt: str) -> bool:
        t = (txt or "").strip()
        if not t:
            return True
        return any(re.search(pat, t, flags=re.IGNORECASE) for pat in NOISE_LINE_PATTERNS)

    @classmethod
    def _clean_chapter_html(cls, raw_html: str) -> str:
        if not raw_html:
            return ""
        if "<" not in raw_html:
            lines = []
            for ln in raw_html.replace("\r\n", "\n").splitlines():
                t = ln.strip()
                if cls._is_noise_line(t):
                    continue
                if t in (r"\*", r"\ *", "*", "* * *"):
                    t = "* * *"
                lines.append(f"<p>{html_lib.escape(t)}</p>")
            return "\n".join(lines)

        soup = BeautifulSoup(raw_html, "lxml")
        root = soup.body or soup
        for comment in root.find_all(string=lambda t: isinstance(t, Comment)):
            comment.extract()
        for junk in root.select(JUNK_SELECTORS):
            junk.decompose()

        paras = []
        for p in root.find_all(["p", "blockquote"]):
            txt = p.get_text(" ", strip=True)
            if cls._is_noise_line(txt):
                continue
            if txt in (r"\*", r"\ *", "*", "* * *"):
                txt = "* * *"
            paras.append(f"<p>{html_lib.escape(txt)}</p>")

        if len(paras) >= 2:
            return "\n".join(paras)

        # Fallback: leaf divs/lines if chapter didn't use <p>
        lines = []
        for ln in root.get_text("\n").splitlines():
            t = ln.strip()
            if cls._is_noise_line(t):
                continue
            if t in (r"\*", r"\ *", "*", "* * *"):
                t = "* * *"
            lines.append(f"<p>{html_lib.escape(t)}</p>")
        return "\n".join(lines)

    # ───────────────────────── Novel scanning (RSC + DOM + __data.json) ─────────────────────────

    def _parse_rsc_novel_data(self, rsc_text: str) -> tuple[dict, list[dict], list[dict]]:
        """Try extracting novel metadata and free/premium chapter lists from Next.js RSC payload."""
        novel_dict = {}
        free_list = []
        premium_list = []
        if not rsc_text:
            return novel_dict, free_list, premium_list

        # Look for "free":[...] and "premium":[...] arrays
        for key, target in (("free", "free"), ("premium", "premium")):
            for m in re.finditer(rf'"{key}"\s*:\s*\[', rsc_text):
                arr = self._extract_balanced_json_array(rsc_text, m.end() - 1)
                if isinstance(arr, list) and (not arr or isinstance(arr[0], dict)):
                    if arr and any(k in arr[0] for k in ("chapter_number", "chapter_title", "slug", "id", "title")):
                        if target == "free":
                            free_list = arr
                        else:
                            premium_list = arr
                        break

        # Extract full synopsis from RSC if available
        m_syn = re.search(r'"synopsis"\s*:\s*"((?:\\.|[^"\\]){20,})"', rsc_text)
        if m_syn:
            try:
                novel_dict["synopsis"] = json.loads(f'"{m_syn.group(1)}"')
            except Exception:
                pass
        m_auth = re.search(r'"author"\s*:\s*"([^"\\]{1,80})"', rsc_text)
        if m_auth:
            novel_dict["author"] = m_auth.group(1).strip()

        return novel_dict, free_list, premium_list

    def _scan_chapters_from_html(
        self,
        raw_html: str,
        soup: BeautifulSoup,
        book_url: str,
    ) -> tuple[list[tuple[str, str]], int, int, dict]:
        """
        Parse Free vs VIP/Premium chapter counts and Free chapter URLs from Next.js SSR HTML.
        Returns: (free_items, free_count, vip_count, rsc_novel_dict)
        """
        novel_slug = self._slug(book_url)
        rsc_text = self._extract_next_f_text(raw_html)
        rsc_novel, rsc_free, rsc_premium = self._parse_rsc_novel_data(rsc_text)

        # 1. If Next.js RSC gave explicit free and premium chapter arrays
        if rsc_free or rsc_premium:
            free_items = []
            seen = set()
            for c in rsc_free:
                chap_num = c.get("chapter_number")
                chap_slug = str(c.get("slug") or "").strip()
                chap_title = str(c.get("chapter_title") or c.get("title") or "").strip()
                if chap_slug:
                    chap_url = f"{book_url.rstrip('/')}/{chap_slug.lstrip('/')}"
                elif chap_num is not None:
                    chap_url = f"{book_url.rstrip('/')}/chapter-{chap_num}"
                else:
                    continue
                if chap_num is not None and chap_title:
                    title = f"Chapter {chap_num}: {chap_title}" if not chap_title.lower().startswith("chapter") else chap_title
                else:
                    title = chap_title or (f"Chapter {chap_num}" if chap_num is not None else "Chapter")
                if chap_url not in seen:
                    seen.add(chap_url)
                    free_items.append((self._chap_sort_key(chap_url, title, chap_num), chap_url, title))
            free_items.sort(key=lambda x: x[0])
            return [(u, t) for _, u, t in free_items], len(free_items), len(rsc_premium), rsc_novel

        # 2. Parse Free & Premium chapter counts from rendered SSR text:
        #    e.g. "free 72 Chapters" and "premium 170 Chapters"
        page_txt = soup.get_text(" ", strip=True)
        m_free_hdr = re.search(r"\bfree\s+(\d+)\s+Chapters?\b", page_txt, flags=re.IGNORECASE)
        m_prem_hdr = re.search(r"\bpremium\s+(\d+)\s+Chapters?\b", page_txt, flags=re.IGNORECASE)

        free_hdr_count = int(m_free_hdr.group(1)) if m_free_hdr else None
        prem_hdr_count = int(m_prem_hdr.group(1)) if m_prem_hdr else None

        # Collect all chapter links from DOM
        chap_re = re.compile(rf"/novels/{re.escape(novel_slug)}/(chapter[-_]?[^/?#]+)$", re.IGNORECASE)
        all_items: list[tuple[tuple, str, str]] = []
        seen_urls = set()

        for a in soup.find_all("a", href=True):
            href = urljoin(book_url, a["href"].strip()).split("#")[0].split("?")[0].rstrip("/")
            if not chap_re.search(urlparse(href).path):
                continue
            if href in seen_urls:
                continue
            seen_urls.add(href)
            raw_title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            m_dup = re.match(r"^(Chapter\s+\d+(?:\.\d+)?)\s*[:：]\s*\1$", raw_title, flags=re.IGNORECASE)
            if m_dup:
                raw_title = m_dup.group(1)
            all_items.append((self._chap_sort_key(href, raw_title), href, raw_title))

        all_items.sort(key=lambda x: x[0])

        # Separate Free vs Premium cleanly
        if free_hdr_count is not None:
            free_items = [(u, t) for _, u, t in all_items[:free_hdr_count]]
            vip_count = prem_hdr_count if prem_hdr_count is not None else max(0, len(all_items) - len(free_items))
            return free_items, free_hdr_count, vip_count, rsc_novel

        # No Free/Premium count headers found -> all listed links are free
        free_items = [(u, t) for _, u, t in all_items]
        return free_items, len(free_items), (prem_hdr_count or 0), rsc_novel

    def _fetch_novel_data(self, book_url: str, session=None):
        """Fetch novel HTML (or legacy __data.json) and return (soup, raw_html, novel_dict, free_items, free_count, vip_count)."""
        raw_html = self._get_html(book_url, session=session)
        soup = BeautifulSoup(raw_html, "lxml")
        free_items, free_count, vip_count, rsc_novel = self._scan_chapters_from_html(raw_html, soup, book_url)
        return soup, raw_html, rsc_novel, free_items, free_count, vip_count

    # ───────────────────────── DOM metadata helpers ─────────────────────────

    @staticmethod
    def _extract_dom_synopsis(soup: BeautifulSoup) -> str:
        """Extract full multi-paragraph synopsis from SSR DOM (between Rate This Novel and Show More)."""
        # Find the "Show More" button/text and inspect its container
        for sm in soup.find_all(string=re.compile(r"^\s*Show\s+More\s*$", re.IGNORECASE)):
            parent = sm.parent
            for _ in range(4):
                if parent is None:
                    break
                paras = []
                for p in parent.find_all("p"):
                    t = p.get_text(" ", strip=True)
                    if t and not re.match(r"^(?:Show\s+More|Rate\s+This\s+Novel)$", t, flags=re.IGNORECASE):
                        paras.append(t)
                if len(paras) >= 1 and sum(len(x) for x in paras) >= 60:
                    return "\n".join(paras)
                parent = parent.parent

        # Fallback: longest block of <p> tags before chapter list
        best_paras = []
        best_len = 0
        for div in soup.find_all(["div", "section"]):
            # Skip containers that hold many chapter links
            if len(div.find_all("a", href=True)) > 10:
                continue
            paras = [p.get_text(" ", strip=True) for p in div.find_all("p", recursive=False) if p.get_text(" ", strip=True)]
            total_len = sum(len(x) for x in paras)
            if total_len > best_len and total_len >= 80:
                best_len = total_len
                best_paras = paras
        if best_paras:
            return "\n".join(best_paras)

        meta_desc = soup.select_one('meta[name="description"], meta[property="og:description"]')
        if meta_desc and meta_desc.get("content"):
            return meta_desc["content"].strip()
        return ""

    @staticmethod
    def _extract_dom_author(soup: BeautifulSoup, title: str) -> str:
        for sel in ('a[href*="/author/"]', '[itemprop="author"]', ".author"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                cand = el.get_text(" ", strip=True)
                if cand.lower() not in PLACEHOLDER_AUTHORS:
                    return cand

        for badge in soup.find_all(string=re.compile(r"^\s*(?:translation|original)\s*$", re.IGNORECASE)):
            parent = badge.parent
            for _ in range(3):
                if parent is None:
                    break
                for sib in parent.find_all(["span", "p", "a", "div"]):
                    s = re.sub(r"\s+", " ", sib.get_text(" ", strip=True)).strip()
                    if (
                        s
                        and s.lower() not in PLACEHOLDER_AUTHORS
                        and s.lower() != title.lower()
                        and not s.isdigit()
                        and len(s) < 60
                    ):
                        return s
                parent = parent.parent
        return "Không rõ"

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book = self._book_url(url)
        soup, _, rsc_novel, free_items, free_count, vip_count = self._fetch_novel_data(book, session=session)

        total_count = free_count + vip_count
        self._last_stats[book] = (total_count, free_count, vip_count)

        # Title
        title = ""
        h1 = soup.select_one("h1")
        if h1 and h1.get_text(" ", strip=True):
            title = h1.get_text(" ", strip=True)
        if not title:
            og_t = soup.select_one('meta[property="og:title"]')
            if og_t and og_t.get("content"):
                title = re.sub(r"\s*[-|]\s*(?:Read Online Free|Genesis Studio).*$", "", og_t["content"], flags=re.IGNORECASE).strip()
        title = title or "Không rõ"

        # Author
        author = str(rsc_novel.get("author") or "").strip()
        if not author or author.lower() in PLACEHOLDER_AUTHORS:
            author = self._extract_dom_author(soup, title)

        # Cover URL
        cover_url = ""
        for img in soup.find_all("img"):
            src = (img.get("src") or img.get("data-src") or "").strip()
            if not src or src.startswith("data:") or src.lower().endswith(".svg"):
                continue
            low = src.lower()
            if any(k in low for k in ("supabase.co", "directus", "/storage/", "cover")):
                if "banner" not in (img.get("alt") or "").lower():
                    cover_url = urljoin(book, src)
                    break
        if not cover_url:
            og_img = soup.select_one('meta[property="og:image"], meta[name="twitter:image"]')
            if og_img and og_img.get("content"):
                cand = urljoin(book, og_img["content"].strip())
                if "og-image.png" not in cand.lower():
                    cover_url = cand

        # Genres
        genres = []
        for a in soup.select('a[href*="genre="], a[href*="/genres/"], a[href*="/tag/"]'):
            g = a.get_text(" ", strip=True)
            if g and g not in genres and len(g) < 35:
                genres.append(g)

        # Status (show Free & VIP breakdown clearly)
        page_txt = soup.get_text(" ", strip=True)
        st_label = ""
        if re.search(r"\bCompleted\b", page_txt, flags=re.IGNORECASE):
            st_label = "Hoàn thành"
        elif re.search(r"\bOngoing\b", page_txt, flags=re.IGNORECASE):
            st_label = "Đang ra"

        stats_label = f"Free: {free_count} | VIP: {vip_count}"
        status = f"{st_label} ({stats_label})" if st_label else stats_label

        # Full Synopsis + chapter summary
        synopsis = str(rsc_novel.get("synopsis") or "").strip()
        if not synopsis:
            synopsis = self._extract_dom_synopsis(soup)

        desc_parts = [
            f"<p><strong>Thống kê chương:</strong> Tổng {total_count} chương "
            f"(Free: {free_count} | VIP: {vip_count} — chỉ tải chương Free)</p>"
        ]
        if synopsis:
            desc_parts.append(self._text_to_html(synopsis))

        return NovelInfo(
            title=title,
            author=author,
            cover_url=cover_url,
            description="\n".join(desc_parts),
            genres=genres,
            status=status,
            url=book,
        )

    # ───────────────────────── chapter list ─────────────────────────

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book = self._book_url(url)
        _, _, _, free_items, free_count, vip_count = self._fetch_novel_data(book, session=session)

        total_count = free_count + vip_count
        self._last_stats[book] = (total_count, free_count, vip_count)

        print(
            f"[Genesis Studio] Tổng số chương: {total_count} | "
            f"Free: {free_count} | VIP: {vip_count} (chỉ lấy {len(free_items)} chương Free để tải)"
        )

        return [
            ChapterInfo(index=i + 1, title=title, url=chap_url)
            for i, (chap_url, title) in enumerate(free_items)
        ]

    # ───────────────────────── chapter content ─────────────────────────

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        clean_url = (chapter_url or "").strip().split("#")[0].split("?")[0].rstrip("/")
        clean_url = re.sub(r"/__data\.json$", "", clean_url, flags=re.IGNORECASE)
        book = self._book_url(clean_url)
        referer = book if "/novels/" in book else self.site_url

        raw_html = self._get_html(clean_url, session=session, referer=referer)
        soup = BeautifulSoup(raw_html, "lxml")

        # Title
        title = ""
        for sel in ("h1", "h2"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                title = el.get_text(" ", strip=True)
                break
        if not title and soup.title and soup.title.string:
            title = re.sub(r"\s*[-|]\s*Genesis Studio.*$", "", soup.title.string, flags=re.IGNORECASE).strip()

        # Check Next.js RSC payload first for chapter content
        rsc_text = self._extract_next_f_text(raw_html)
        if rsc_text:
            m_content = re.search(r'"content"\s*:\s*"((?:\\.|[^"\\]){80,})"', rsc_text)
            if m_content:
                try:
                    decoded = json.loads(f'"{m_content.group(1)}"')
                    cleaned = self._clean_chapter_html(decoded)
                    if cleaned:
                        return ChapterContent(title=title, content_html=cleaned)
                except Exception:
                    pass

        # DOM extraction: try explicit containers, then <main>, then the div with the most <p> tags
        for sel in (".prose", "article", ".chapter-content", ".reader-content", "#chapter-content", "main"):
            el = soup.select_one(sel)
            if el and len(el.find_all("p")) >= 2:
                cleaned = self._clean_chapter_html(str(el))
                if cleaned:
                    return ChapterContent(title=title, content_html=cleaned)

        # Fallback: pick the div with the highest paragraph text density
        best_div, best_score = None, 0
        for div in soup.find_all("div"):
            if div.find_parent(["nav", "header", "footer", "aside"]):
                continue
            p_tags = [p for p in div.find_all("p", recursive=False) if not self._is_noise_line(p.get_text(" ", strip=True))]
            if len(p_tags) < 2:
                continue
            score = sum(len(p.get_text(strip=True)) for p in p_tags)
            if score > best_score:
                best_score = score
                best_div = div

        if best_div is not None:
            cleaned = self._clean_chapter_html(str(best_div))
            if cleaned:
                return ChapterContent(title=title, content_html=cleaned)

        # Last fallback: all non-noise <p> tags in body
        if soup.body:
            cleaned = self._clean_chapter_html(str(soup.body))
            if cleaned:
                return ChapterContent(title=title, content_html=cleaned)

        return ChapterContent(title=title, content_html="")

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        return f"{self._book_url(base_url)}/chapter-{chapter_num}"