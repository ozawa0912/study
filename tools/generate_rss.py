#!/usr/bin/env python3
"""
自動掃描 study/ 內的雙語學習 HTML 檔案，提取標題、中文情境、A2 英文例句、
N5–N4 日文例句（含平假名振假名）與 MP3／YouTube／互動語音連結，
產出支援 CDATA 卡片排版與 Podcast <enclosure> 的標準 RSS 2.0（rss.xml）。

僅使用 Python 3 標準函式庫，無需額外安裝套件，可直接於本機或 GitHub Actions 執行。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import html
import json
import pathlib
import re
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import format_datetime
from html.parser import HTMLParser
from xml.sax.saxutils import escape as xml_escape

# === 站點設定 ===
SITE_BASE_URL = "https://ozawa0912.github.io/study"
FEED_TITLE = "雙語學習手札｜英日雙語有聲教材"
FEED_DESCRIPTION = (
    "自動更新的英日雙語學習教材 RSS：收錄旅遊、飲食、設計、書籍與 YouTube 影音教材的"
    "中文情境、A2 英文精選句、N5–N4 日文精選句（含平假名）與語音／Podcast 連結。"
)
FEED_LANGUAGE = "zh-Hant"
FEED_FILENAME = "rss.xml"

EXCLUDED_DIRS = {".git", ".github", "tools", "transcripts", "pic", "__pycache__"}
EXCLUDED_FILES = {"index.html", "flashcards.html", "flashcards_a1.html"}

CATEGORY_MAP = {
    "osaka": "關西與大阪旅遊",
    "travel": "旅遊與生活會話",
    "diet": "飲食與咖啡文化",
    "design": "設計美學與文學",
    "book": "書籍精讀",
    "shorts": "短影音",
    "youtube_EN": "影音區（英）",
    "youtube_JP": "影音區（日）",
    "youtube_KR": "影音區（韓）",
}

DEFAULT_LEVEL_CATEGORIES = ("A2英文", "N5-N4日文")

CARD_CONTAINER_CLASSES = {
    "q-block",
    "a-block",
    "chat-card",
    "sentence-card",
    "sent-card",
    "phrase-card",
    "desc-block",
    "pattern-ex",
    "unit-card",
}

TZ_TAIPEI = dt.timezone(dt.timedelta(hours=8))
MAX_SAMPLE_CARDS = 3


@dataclasses.dataclass
class BilingualCard:
    zh: str = ""
    en: str = ""
    jp_html: str = ""
    is_basic: bool = False


def clean_text(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def curly_ruby_to_html(text: str) -> str:
    """將 JS 資料中的 {漢字|かな} 轉換為支援 RSS 閱讀器的標準 HTML5 <ruby> 振假名。"""
    parts: list[str] = []
    last = 0
    for m in re.finditer(r"\{([^|{}]+)\|([^|{}]+)\}", text):
        if m.start() > last:
            parts.append(html.escape(text[last : m.start()]))
        kanji = html.escape(m.group(1).strip())
        kana = html.escape(m.group(2).strip())
        parts.append(f"<ruby>{kanji}<rp>（</rp><rt>{kana}</rt><rp>）</rp></ruby>")
        last = m.end()
    if last < len(text):
        parts.append(html.escape(text[last:]))
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def strip_tags(raw_html: str) -> str:
    return clean_text(re.sub(r"<[^>]+>", "", raw_html))


TRAD_ZH_MARKERS = re.compile(r"[這們說為點買讓講嗎呢喔囉個會時裡從進到給對把被還就都很常與及或並]")


def is_japanese_sentence(text: str, raw_text: str = "") -> bool:
    kana = len(re.findall(r"[\u3040-\u30ff]", text))
    if kana < 2:
        return False
    # 若含大量繁體中文常用字且不含 {漢字|かな} 振假名，代表是中文學習提示（內含引用日文）
    if "{|" not in raw_text and not re.search(r"\{[^|{}]+\|[^|{}]+\}", raw_text):
        if len(TRAD_ZH_MARKERS.findall(text)) >= 2:
            return False
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return (kana / max(1, kana + cjk)) >= 0.22


def is_english_sentence(text: str) -> bool:
    if re.search(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]", text):
        return False
    ascii_letters = sum(1 for c in text if "a" <= c.lower() <= "z")
    return ascii_letters >= 8


def is_chinese_sentence(text: str) -> bool:
    if is_japanese_sentence(text):
        return False
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return cjk >= 3


class BilingualHTMLParser(HTMLParser):
    """輕量級 HTML 解析器，提取標題、簡介、成組雙語例句卡片（保留平假名）與音訊／影片連結。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.h1 = ""
        self.summaries: list[str] = []
        self.cards: list[BilingualCard] = []
        self.fallback_en: list[str] = []
        self.fallback_jp: list[str] = []
        self.fallback_zh: list[str] = []
        self.mp3_srcs: list[str] = []
        self.youtube_urls: list[str] = []
        self.has_tts = False

        self._depth = 0
        self._skip_depth = 0  # script / style / button / noscript
        # 擷取堆疊：(kind, depth, chunks, keep_ruby)
        self._capture_stack: list[tuple[str, int, list[str], bool]] = []
        # 卡片容器堆疊：(depth, dict)
        self._card_stack: list[tuple[int, dict[str, str | bool]]] = []

    def _add_mp3(self, src: str) -> None:
        src = src.strip()
        if src and src.lower().split("?")[0].endswith(".mp3"):
            if src not in self.mp3_srcs:
                self.mp3_srcs.append(src)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._depth += 1
        attr_dict = {k.lower(): (v or "") for k, v in attrs}
        cls = set(attr_dict.get("class", "").split())

        # 偵測 MP3 音檔、YouTube 原片與互動語音
        if tag in ("audio", "source") and attr_dict.get("src"):
            self._add_mp3(attr_dict["src"])
        elif tag == "a" and attr_dict.get("href"):
            href = attr_dict["href"].strip()
            self._add_mp3(href)
            if "youtube.com/watch" in href or "youtu.be/" in href:
                if href not in self.youtube_urls:
                    self.youtube_urls.append(href)
        elif tag == "button":
            if "speakText(" in attr_dict.get("onclick", ""):
                self.has_tts = True

        if tag in ("script", "style", "button", "noscript"):
            self._skip_depth += 1
            return

        if self._skip_depth > 0:
            return

        # 保留日文振假名 <ruby> 與 <rt>，並自動補上 <rp>（</rp>...<rp>）</rp> 相容純文字閱讀器
        if self._capture_stack and self._capture_stack[-1][3]:
            if tag == "ruby":
                self._capture_stack[-1][2].append("<ruby>")
                return
            if tag == "rt":
                self._capture_stack[-1][2].append("<rp>（</rp><rt>")
                return
            if tag == "rp":
                # 避免重複插入括號
                self._skip_depth += 1
                return

        # 進入卡片容器
        if cls & CARD_CONTAINER_CLASSES:
            self._card_stack.append(
                (
                    self._depth,
                    {
                        "zh": "",
                        "en": "",
                        "a1": "",
                        "jp": "",
                        "n5": "",
                        "is_basic": False,
                    },
                )
            )

        # 決定是否開始擷取目標欄位
        kind = None
        keep_ruby = False
        if tag == "title":
            kind = "title"
        elif tag == "h1":
            kind = "h1"
        elif cls & {"hero-meta", "video-desc", "section-intro"}:
            kind = "summary"
        elif "a1-text" in cls:
            kind = "a1"
        elif cls & {"phrase-text", "en-text", "en-desc", "reply-en-text"}:
            kind = "en"
        elif "n5-text" in cls:
            kind = "n5"
            keep_ruby = True
        elif cls & {"jp-text", "jp-desc", "jp-sub-text"}:
            kind = "jp"
            keep_ruby = True
        elif cls & {"zh-text", "zh-sub-text"}:
            kind = "zh"

        if kind:
            self._capture_stack.append((kind, self._depth, [], keep_ruby))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "button", "noscript"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            self._depth -= 1
            return

        if tag == "rp" and self._skip_depth > 0:
            self._skip_depth -= 1
            self._depth -= 1
            return

        if self._skip_depth == 0 and self._capture_stack and self._capture_stack[-1][3]:
            if tag == "ruby":
                self._capture_stack[-1][2].append("</ruby>")
                self._depth -= 1
                return
            if tag == "rt":
                self._capture_stack[-1][2].append("</rt><rp>）</rp>")
                self._depth -= 1
                return

        # 結束欄位擷取
        if self._capture_stack and self._capture_stack[-1][1] == self._depth:
            kind, _, buf, keep_ruby = self._capture_stack.pop()
            if keep_ruby:
                val = re.sub(r"\s+", " ", "".join(buf)).strip()
                plain = strip_tags(val)
            else:
                val = clean_text("".join(buf))
                plain = val

            if plain:
                if kind == "title" and not self.title:
                    self.title = plain
                elif kind == "h1" and not self.h1:
                    self.h1 = plain
                elif kind == "summary" and len(plain) >= 8:
                    self.summaries.append(plain)
                elif kind in ("en", "a1", "jp", "n5", "zh"):
                    if self._card_stack:
                        card = self._card_stack[-1][1]
                        if not card[kind]:
                            card[kind] = val
                        if kind in ("a1", "n5"):
                            card["is_basic"] = True
                    if kind in ("en", "a1") and len(plain) >= 12:
                        self.fallback_en.append(plain)
                    elif kind in ("jp", "n5") and len(plain) >= 6:
                        self.fallback_jp.append(val)
                    elif kind == "zh" and len(plain) >= 4:
                        self.fallback_zh.append(plain)

        # 結束卡片容器
        if self._card_stack and self._card_stack[-1][0] == self._depth:
            _, card_data = self._card_stack.pop()
            en = str(card_data["en"] or card_data["a1"])
            jp = str(card_data["n5"] or card_data["jp"])
            zh = str(card_data["zh"])
            if len(en) >= 12 or len(strip_tags(jp)) >= 6:
                self.cards.append(
                    BilingualCard(
                        zh=zh,
                        en=en,
                        jp_html=jp,
                        is_basic=bool(card_data["is_basic"]),
                    )
                )

        self._depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not self._capture_stack:
            return
        _, _, buf, keep_ruby = self._capture_stack[-1]
        buf.append(html.escape(data) if keep_ruby else data)


def extract_js_array_json(raw_html: str, var_name: str) -> list | None:
    """從 <script> 中安全擷取 const VAR = [...]; 的 JSON 陣列。"""
    m = re.search(rf"(?:const|let|var)\s+{re.escape(var_name)}\s*=\s*\[", raw_html)
    if not m:
        return None
    start = m.end() - 1
    depth = 0
    in_str: str | None = None
    escaped = False
    end = -1
    for i in range(start, len(raw_html)):
        ch = raw_html[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ('"', "'"):
            in_str = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end == -1:
        return None
    try:
        data = json.loads(raw_html[start:end])
        return data if isinstance(data, list) else None
    except Exception:
        return None


def extract_cards_from_js(raw_html: str) -> list[BilingualCard]:
    """支援以 JS 陣列（UNITS / SENTS / PHRASES）動態渲染的雙語教材頁面。"""
    cards: list[BilingualCard] = []

    units = extract_js_array_json(raw_html, "UNITS")
    if units:
        for item in units:
            if not isinstance(item, dict):
                continue
            en = clean_text(str(item.get("en") or item.get("a1") or ""))
            jp_raw = str(item.get("n5") or item.get("jp") or "").strip()
            zh = clean_text(str(item.get("zh") or ""))
            if en or jp_raw:
                cards.append(
                    BilingualCard(
                        zh=zh,
                        en=en,
                        jp_html=curly_ruby_to_html(jp_raw) if jp_raw else "",
                        is_basic=True,
                    )
                )

    for var_name in ("SENTS", "PHRASES"):
        arr = extract_js_array_json(raw_html, var_name)
        if not arr:
            continue
        for row in arr:
            if not isinstance(row, list):
                continue
            lv = ""
            en_candidates: list[str] = []
            jp_candidates: list[str] = []
            zh_candidates: list[str] = []

            for cell in row:
                if not isinstance(cell, str):
                    continue
                stripped = cell.strip()
                if re.fullmatch(
                    r"(?:A1|A2|B1|B2|N5|N4|N3|N2)[-·/](?:A1|A2|B1|B2|N5|N4|N3|N2)",
                    stripped,
                ):
                    lv = stripped
                    continue
                plain = clean_text(re.sub(r"\{([^|{}]+)\|[^|{}]+\}", r"\1", stripped))
                if len(plain) < 4:
                    continue
                if is_english_sentence(plain):
                    en_candidates.append(plain)
                elif is_japanese_sentence(plain, stripped):
                    jp_candidates.append(curly_ruby_to_html(stripped))
                elif is_chinese_sentence(plain):
                    zh_candidates.append(plain)

            is_basic = any(tag in lv for tag in ("A1", "A2", "N5", "N4"))
            if en_candidates or jp_candidates:
                # 若 SENTS 第一欄為情境標題，第二段中文為翻譯，優先組合或取翻譯
                zh_text = zh_candidates[1] if len(zh_candidates) >= 2 else (zh_candidates[0] if zh_candidates else "")
                cards.append(
                    BilingualCard(
                        zh=zh_text,
                        en=en_candidates[0] if en_candidates else "",
                        jp_html=jp_candidates[-1] if is_basic and len(jp_candidates) > 1 else (jp_candidates[0] if jp_candidates else ""),
                        is_basic=is_basic,
                    )
                )

    return cards


def select_best_cards(
    dom_cards: list[BilingualCard],
    js_cards: list[BilingualCard],
    fallback_en: list[str],
    fallback_jp: list[str],
    fallback_zh: list[str],
    limit: int = MAX_SAMPLE_CARDS,
) -> list[BilingualCard]:
    """挑選最多 3 張最完整（同時有英文與日文、優先 A2/N5-N4）且不重複的雙語例句卡片。"""
    pool = dom_cards + js_cards
    # 排序優先權：同時具英＋日 > 含中文情境 > 基礎程度
    ranked = sorted(
        pool,
        key=lambda c: (
            bool(c.en and c.jp_html),
            bool(c.zh),
            c.is_basic,
        ),
        reverse=True,
    )

    selected: list[BilingualCard] = []
    seen_keys: set[str] = set()
    for card in ranked:
        key = (card.en.lower(), strip_tags(card.jp_html))
        if not key[0] and not key[1]:
            continue
        sig = f"{key[0]}||{key[1]}"
        if sig in seen_keys:
            continue
        seen_keys.add(sig)
        selected.append(card)
        if len(selected) >= limit:
            return selected

    # 若容器擷取不足，退回使用獨立清單補齊
    if not selected and (fallback_en or fallback_jp):
        count = min(limit, max(len(fallback_en), len(fallback_jp)))
        for idx in range(count):
            selected.append(
                BilingualCard(
                    zh=fallback_zh[idx] if idx < len(fallback_zh) else "",
                    en=fallback_en[idx] if idx < len(fallback_en) else "",
                    jp_html=fallback_jp[idx] if idx < len(fallback_jp) else "",
                )
            )
    return selected


def detect_mp3_enclosure(
    repo_root: pathlib.Path, fpath: pathlib.Path, raw_html: str, parsed_mp3s: list[str]
) -> tuple[list[str], tuple[str, int, str] | None]:
    """
    自動偵測 MP3 語音檔（Podcast 模式）：
    1. HTML 內 <audio> / <source> / <a> 或字串中出現的 .mp3 連結
    2. 同資料夾內同名 .mp3（例如 foo.html -> foo.mp3）
    3. 專案根目錄 audio/<同名>.mp3
    """
    candidates: list[str] = list(parsed_mp3s)

    # 補充掃描 HTML / JS 中引用的 .mp3 路徑
    for m in re.finditer(r"""['"]([^'"\s<>]+\.mp3(?:\?[^'"\s<>]*)?)['"]""", raw_html, re.I):
        src = m.group(1).strip()
        if src not in candidates:
            candidates.append(src)

    # 檢查同資料夾同名 .mp3 與根目錄 audio/ 同名 .mp3
    same_dir_mp3 = fpath.with_suffix(".mp3")
    if same_dir_mp3.is_file():
        if same_dir_mp3.name not in candidates:
            candidates.append(same_dir_mp3.name)

    audio_dir_mp3 = repo_root / "audio" / f"{fpath.stem}.mp3"
    if audio_dir_mp3.is_file():
        rel_audio = audio_dir_mp3.relative_to(repo_root).as_posix()
        if f"/{rel_audio}" not in candidates and rel_audio not in candidates:
            candidates.append(f"/{rel_audio}")

    audio_urls: list[str] = []
    enclosure: tuple[str, int, str] | None = None
    resolved_root = repo_root.resolve()

    for src in candidates:
        clean_src = src.split("?")[0]
        if clean_src.startswith(("http://", "https://")):
            if clean_src not in audio_urls:
                audio_urls.append(clean_src)
            if enclosure is None:
                enclosure = (clean_src, 0, "audio/mpeg")
            continue

        if clean_src.startswith("/"):
            audio_path = (repo_root / clean_src.lstrip("/")).resolve()
        else:
            audio_path = (fpath.parent / clean_src).resolve()

        try:
            audio_rel = audio_path.relative_to(resolved_root).as_posix()
        except ValueError:
            continue

        if not audio_path.is_file():
            continue

        audio_url = build_page_url(audio_rel)
        if audio_url not in audio_urls:
            audio_urls.append(audio_url)
        if enclosure is None:
            enclosure = (audio_url, audio_path.stat().st_size, "audio/mpeg")

    return audio_urls, enclosure


def get_git_commit_datetime(repo_root: pathlib.Path, file_path: pathlib.Path) -> dt.datetime:
    """取得檔案在 git 歷史中的最後提交時間；若無 git 紀錄則退回檔案 mtime。"""
    rel = file_path.relative_to(repo_root).as_posix()
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo_root), "log", "-1", "--format=%cI", "--", rel],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        if out:
            return dt.datetime.fromisoformat(out).astimezone(TZ_TAIPEI)
    except Exception:
        pass
    return dt.datetime.fromtimestamp(file_path.stat().st_mtime, tz=TZ_TAIPEI)


def build_page_url(rel_posix: str) -> str:
    return f"{SITE_BASE_URL}/{urllib.parse.quote(rel_posix, safe='/')}"


def build_description_html(
    summary: str,
    cards: list[BilingualCard],
    page_url: str,
    audio_urls: list[str],
    youtube_urls: list[str],
    has_tts: bool,
) -> str:
    """組裝放入 CDATA 的美觀雙語學習卡片 HTML。"""
    blocks: list[str] = []

    if summary:
        blocks.append(
            f'<p style="margin:0 0 12px;color:#334155;line-height:1.6;">'
            f"📌 {html.escape(summary)}</p>"
        )

    if cards:
        card_htmls: list[str] = []
        for idx, card in enumerate(cards, start=1):
            inner: list[str] = []
            if card.zh:
                zh_clean = re.sub(r"^(?:中文翻譯|中譯|中文)\s*[：:]\s*", "", card.zh).strip()
                inner.append(
                    f'<p style="margin:0 0 6px;font-size:0.92em;color:#475569;">'
                    f"💬 <strong>中文情境 #{idx}：</strong>{html.escape(zh_clean)}</p>"
                )
            if card.en:
                inner.append(
                    f'<p style="margin:0 0 8px;font-size:1.02em;color:#0f172a;line-height:1.55;">'
                    f"🇬🇧 <strong>{html.escape(card.en)}</strong></p>"
                )
            if card.jp_html:
                inner.append(
                    '<blockquote style="margin:0;padding:8px 12px;'
                    "border-left:4px solid #2563eb;background:#eff6ff;"
                    'color:#1e3a8a;border-radius:4px;line-height:1.7;">'
                    f"🇯🇵 {card.jp_html}</blockquote>"
                )
            card_htmls.append(
                '<div style="margin:10px 0;padding:12px 14px;'
                'border:1px solid #e2e8f0;border-radius:8px;background:#ffffff;">'
                + "\n".join(inner)
                + "</div>"
            )
        blocks.append(
            '\n<hr style="border:none;border-top:1px dashed #cbd5e1;margin:12px 0;" />\n'.join(
                card_htmls
            )
        )

    # 語音與影音連結區
    links: list[str] = []
    if has_tts:
        links.append(
            f'<li>🔊 <a href="{html.escape(page_url)}">開啟互動雙語有聲教材（支援點擊朗讀）</a></li>'
        )
    for aurl in audio_urls:
        links.append(f'<li>🎧 <a href="{html.escape(aurl)}">直接收聽 / 下載 MP3 語音檔</a></li>')
    for yurl in youtube_urls[:2]:
        links.append(f'<li>▶️ <a href="{html.escape(yurl)}">觀看 YouTube 原片</a></li>')

    if links:
        blocks.append(
            '<hr style="border:none;border-top:1px solid #e2e8f0;margin:14px 0 10px;" />'
            '<p style="margin:0 0 6px;color:#0f172a;"><strong>🎙️ 語音與影音連結</strong></p>'
            f'<ul style="margin:0;padding-left:20px;line-height:1.7;">{"".join(links)}</ul>'
        )

    return "\n".join(blocks)


def wrap_cdata(content: str) -> str:
    safe = content.replace("]]>", "]]]]><![CDATA[>")
    return f"<![CDATA[\n{safe}\n]]>"


def collect_html_files(repo_root: pathlib.Path) -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for path in repo_root.rglob("*.html"):
        rel_parts = path.relative_to(repo_root).parts
        if any(part in EXCLUDED_DIRS or part.startswith(".") for part in rel_parts[:-1]):
            continue
        if path.name in EXCLUDED_FILES:
            continue
        files.append(path)
    return sorted(files)


def generate_rss(repo_root: pathlib.Path) -> tuple[pathlib.Path, int, int]:
    html_files = collect_html_files(repo_root)
    records = []

    for fpath in html_files:
        raw = fpath.read_text(encoding="utf-8", errors="ignore")
        parser = BilingualHTMLParser()
        parser.feed(raw)

        rel_posix = fpath.relative_to(repo_root).as_posix()
        page_url = build_page_url(rel_posix)
        folder = fpath.parent.relative_to(repo_root).as_posix()
        topic_category = CATEGORY_MAP.get(folder, folder if folder != "." else "精選教材")

        title = parser.title or parser.h1 or fpath.stem
        summary = parser.summaries[0] if parser.summaries else ""

        js_cards = extract_cards_from_js(raw)
        cards = select_best_cards(
            dom_cards=parser.cards,
            js_cards=js_cards,
            fallback_en=parser.fallback_en,
            fallback_jp=parser.fallback_jp,
            fallback_zh=parser.fallback_zh,
        )

        audio_urls, enclosure = detect_mp3_enclosure(
            repo_root=repo_root,
            fpath=fpath,
            raw_html=raw,
            parsed_mp3s=parser.mp3_srcs,
        )

        has_tts = parser.has_tts or ("speakText(" in raw) or ("tts-engine.js" in raw)

        yt_urls = list(parser.youtube_urls)
        if not yt_urls:
            m = re.search(r"videoId\s*[:=]\s*['\"]([A-Za-z0-9_-]{11})['\"]", raw)
            if m:
                yt_urls.append(f"https://www.youtube.com/watch?v={m.group(1)}")

        pub_dt = get_git_commit_datetime(repo_root, fpath)
        description_html = build_description_html(
            summary=summary,
            cards=cards,
            page_url=page_url,
            audio_urls=audio_urls,
            youtube_urls=yt_urls,
            has_tts=has_tts,
        )

        categories = list(DEFAULT_LEVEL_CATEGORIES)
        if topic_category not in categories:
            categories.append(topic_category)

        records.append(
            {
                "title": title,
                "link": page_url,
                "categories": categories,
                "pub_dt": pub_dt,
                "description": description_html,
                "enclosure": enclosure,
                "sort_key": rel_posix,
            }
        )

    records.sort(key=lambda r: (r["pub_dt"], r["sort_key"]), reverse=True)
    latest_dt = records[0]["pub_dt"] if records else dt.datetime.now(TZ_TAIPEI)

    # 組合標準 RSS 2.0 XML（含真正的 CDATA 與 Podcast <enclosure>）
    xml_lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        f"    <title>{xml_escape(FEED_TITLE)}</title>",
        f"    <link>{xml_escape(SITE_BASE_URL + '/')}</link>",
        f"    <description>{xml_escape(FEED_DESCRIPTION)}</description>",
        f"    <language>{xml_escape(FEED_LANGUAGE)}</language>",
        f'    <atom:link href="{xml_escape(SITE_BASE_URL + "/" + FEED_FILENAME)}" rel="self" type="application/rss+xml" />',
        f"    <lastBuildDate>{xml_escape(format_datetime(latest_dt))}</lastBuildDate>",
        "    <generator>study/tools/generate_rss.py</generator>",
    ]

    enclosure_count = 0
    for rec in records:
        xml_lines.append("    <item>")
        xml_lines.append(f"      <title>{xml_escape(rec['title'])}</title>")
        xml_lines.append(f"      <link>{xml_escape(rec['link'])}</link>")
        xml_lines.append(f'      <guid isPermaLink="true">{xml_escape(rec["link"])}</guid>')
        for cat in rec["categories"]:
            xml_lines.append(f"      <category>{xml_escape(cat)}</category>")
        xml_lines.append(f"      <pubDate>{xml_escape(format_datetime(rec['pub_dt']))}</pubDate>")
        xml_lines.append(f"      <description>{wrap_cdata(rec['description'])}</description>")
        if rec["enclosure"]:
            enc_url, enc_len, enc_type = rec["enclosure"]
            xml_lines.append(
                f'      <enclosure url="{xml_escape(enc_url)}" length="{enc_len}" type="{xml_escape(enc_type)}" />'
            )
            enclosure_count += 1
        xml_lines.append("    </item>")

    xml_lines.extend(["  </channel>", "</rss>", ""])
    output_path = repo_root / FEED_FILENAME
    output_path.write_text("\n".join(xml_lines), encoding="utf-8")

    # 自我驗證：確認輸出的 XML 完全符合規範
    ET.parse(output_path)
    return output_path, len(records), enclosure_count


def main() -> None:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    output_path, count, enc_count = generate_rss(repo_root)
    print(f"Generated {output_path} with {count} items ({enclosure_count_msg(enc_count)}).")


def enclosure_count_msg(enc_count: int) -> str:
    return f"{enc_count} MP3 podcast enclosure(s)"


if __name__ == "__main__":
    main()
