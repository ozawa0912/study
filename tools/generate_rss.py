#!/usr/bin/env python3
"""
自動掃描 study/ 內的雙語學習 HTML 檔案，提取標題、簡介、A2 英文例句、
N5–N4 日文例句與語音／影音連結，產出標準 RSS 2.0（rss.xml）。

僅使用 Python 3 標準函式庫，無需額外安裝套件，可直接於本機或 GitHub Actions 執行。
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import pathlib
import re
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import format_datetime
from html.parser import HTMLParser
from xml.dom import minidom

# === 站點設定 ===
SITE_BASE_URL = "https://ozawa0912.github.io/study"
FEED_TITLE = "雙語學習手札｜英日雙語有聲教材"
FEED_DESCRIPTION = (
    "自動更新的英日雙語學習教材 RSS：收錄旅遊、飲食、設計、書籍與 YouTube 影音教材的"
    "標題、A2 英文精選句、N5–N4 日文精選句與語音／影音連結。"
)
FEED_LANGUAGE = "zh-Hant"
FEED_FILENAME = "rss.xml"

EXCLUDED_DIRS = {".git", ".github", "tools", "transcripts", "pic", "__pycache__"}
EXCLUDED_FILES = {"index.html"}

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

TZ_TAIPEI = dt.timezone(dt.timedelta(hours=8))
MAX_SAMPLE_SENTENCES = 3


def clean_text(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


class BilingualHTMLParser(HTMLParser):
    """輕量級 HTML 解析器，提取標題、簡介、英文／日文例句與音檔／影片連結。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.h1 = ""
        self.summaries: list[str] = []
        self.en_priority: list[str] = []  # A1/A2 或主要英文句
        self.en_general: list[str] = []
        self.jp_priority: list[str] = []  # N5/N4 或主要日文句
        self.jp_general: list[str] = []
        self.audio_srcs: list[str] = []
        self.youtube_urls: list[str] = []
        self.has_tts = False

        self._skip_depth = 0  # script / style / button / rt / rp
        self._capture_stack: list[tuple[str, int, list[str]]] = []
        self._depth = 0
        self._current_row_hint = ""  # 例如 tag-en / a1-row / n5-row

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._depth += 1
        attr_dict = {k.lower(): (v or "") for k, v in attrs}
        cls = set(attr_dict.get("class", "").split())

        # 偵測內嵌語音／音檔／YouTube
        if tag == "audio" and attr_dict.get("src"):
            self.audio_srcs.append(attr_dict["src"].strip())
        elif tag == "source" and attr_dict.get("src"):
            src = attr_dict["src"].strip()
            if src.lower().endswith((".mp3", ".m4a", ".wav", ".ogg")):
                self.audio_srcs.append(src)
        elif tag == "a":
            href = attr_dict.get("href", "").strip()
            if "youtube.com/watch" in href or "youtu.be/" in href:
                if href not in self.youtube_urls:
                    self.youtube_urls.append(href)
        elif tag == "button":
            onclick = attr_dict.get("onclick", "")
            if "speakText(" in onclick:
                self.has_tts = True

        # 忽略不需要納入內文的標籤（rt/rp 避免振假名夾雜在漢字中間）
        if tag in ("script", "style", "button", "rt", "rp", "noscript"):
            self._skip_depth += 1
            return

        if self._skip_depth > 0:
            return

        # 記錄目前外層 lang-row 的級別提示
        if "a1-row" in cls:
            self._current_row_hint = "a1"
        elif "n5-row" in cls:
            self._current_row_hint = "n5"
        elif "en-row" in cls:
            self._current_row_hint = "en"
        elif "jp-row" in cls:
            self._current_row_hint = "jp"

        # 決定是否開始擷取文字
        kind = None
        if tag == "title":
            kind = "title"
        elif tag == "h1":
            kind = "h1"
        elif cls & {"hero-meta", "video-desc", "section-intro"}:
            kind = "summary"
        elif "a1-text" in cls:
            kind = "en_priority"
        elif cls & {"phrase-text", "en-text", "en-desc"}:
            kind = "en_general"
        elif "n5-text" in cls:
            kind = "jp_priority"
        elif cls & {"jp-text", "jp-desc"}:
            kind = "jp_general"

        if kind:
            self._capture_stack.append((kind, self._depth, []))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "button", "rt", "rp", "noscript"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            self._depth -= 1
            return

        if self._capture_stack and self._capture_stack[-1][1] == self._depth:
            kind, _, buf = self._capture_stack.pop()
            text = clean_text("".join(buf))
            if text:
                if kind == "title" and not self.title:
                    self.title = text
                elif kind == "h1" and not self.h1:
                    self.h1 = text
                elif kind == "summary" and len(text) >= 8:
                    self.summaries.append(text)
                elif kind == "en_priority":
                    self.en_priority.append(text)
                elif kind == "en_general":
                    self.en_general.append(text)
                elif kind == "jp_priority":
                    self.jp_priority.append(text)
                elif kind == "jp_general":
                    self.jp_general.append(text)

        self._depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not self._capture_stack:
            return
        # 附加到目前最內層的擷取緩衝區
        self._capture_stack[-1][2].append(data)


def strip_curly_ruby(text: str) -> str:
    """將 JS 資料中的 {漢字|かな} 振假名語法還原為純淨漢字。"""
    return re.sub(r"\{([^|{}]+)\|[^|{}]+\}", r"\1", text)


def is_japanese_sentence(text: str) -> bool:
    return bool(re.search(r"[\u3040-\u30ff]", text))


def is_english_sentence(text: str) -> bool:
    if is_japanese_sentence(text) or re.search(r"[\u4e00-\u9fff\uac00-\ud7af]", text):
        return False
    ascii_letters = sum(1 for c in text if "a" <= c.lower() <= "z")
    return ascii_letters >= 8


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
    snippet = raw_html[start:end]
    try:
        data = json.loads(snippet)
        return data if isinstance(data, list) else None
    except Exception:
        return None


def extract_from_js_data(raw_html: str) -> tuple[list[str], list[str], list[str], list[str]]:
    """支援以 JS 陣列（UNITS / SENTS / PHRASES）動態渲染的雙語教材頁面。"""
    en_prio: list[str] = []
    en_gen: list[str] = []
    jp_prio: list[str] = []
    jp_gen: list[str] = []

    units = extract_js_array_json(raw_html, "UNITS")
    if units:
        for item in units:
            if not isinstance(item, dict):
                continue
            for key, target in (("a1", en_prio), ("en", en_gen), ("n5", jp_prio), ("jp", jp_gen)):
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    target.append(clean_text(strip_curly_ruby(val)))

    for var_name in ("SENTS", "PHRASES"):
        arr = extract_js_array_json(raw_html, var_name)
        if not arr:
            continue
        for row in arr:
            if not isinstance(row, list):
                continue
            lv = ""
            for cell in row:
                if isinstance(cell, str) and re.fullmatch(r"(?:A1|A2|B1|B2|N5|N4|N3|N2)[-·/](?:A1|A2|B1|B2|N5|N4|N3|N2)", cell.strip()):
                    lv = cell.strip()
                    break
            is_basic = any(tag in lv for tag in ("A1", "A2", "N5", "N4"))
            for cell in row:
                if not isinstance(cell, str):
                    continue
                txt = clean_text(strip_curly_ruby(cell))
                if len(txt) < 6:
                    continue
                if is_english_sentence(txt):
                    (en_prio if is_basic else en_gen).append(txt)
                elif is_japanese_sentence(txt):
                    (jp_prio if is_basic else jp_gen).append(txt)

    return en_prio, en_gen, jp_prio, jp_gen


def pick_samples(
    primary: list[str], fallback: list[str], min_len: int, limit: int = MAX_SAMPLE_SENTENCES
) -> list[str]:
    """挑選不重複、具代表性的精選例句（優先採用入門 A1/A2、N5/N4 句）。"""
    seen: set[str] = set()
    result: list[str] = []
    for pool in (primary, fallback):
        for s in pool:
            if len(s) < min_len:
                continue
            key = s.lower()
            if key in seen:
                continue
            seen.add(key)
            result.append(s)
            if len(result) >= limit:
                return result
    return result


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
            parsed = dt.datetime.fromisoformat(out)
            return parsed.astimezone(TZ_TAIPEI)
    except Exception:
        pass
    mtime = file_path.stat().st_mtime
    return dt.datetime.fromtimestamp(mtime, tz=TZ_TAIPEI)


def build_page_url(rel_posix: str) -> str:
    encoded = urllib.parse.quote(rel_posix, safe="/")
    return f"{SITE_BASE_URL}/{encoded}"


def build_description_html(
    summary: str,
    en_samples: list[str],
    jp_samples: list[str],
    page_url: str,
    audio_urls: list[str],
    youtube_urls: list[str],
    has_tts: bool,
) -> str:
    parts: list[str] = []
    if summary:
        parts.append(f"<p>{html.escape(summary)}</p>")

    if en_samples:
        items = "".join(f"<li>{html.escape(s)}</li>" for s in en_samples)
        parts.append(f"<p><strong>🇬🇧 A2 英文精選：</strong></p><ul>{items}</ul>")

    if jp_samples:
        items = "".join(f"<li>{html.escape(s)}</li>" for s in jp_samples)
        parts.append(f"<p><strong>🇯🇵 N5–N4 日文精選：</strong></p><ul>{items}</ul>")

    links: list[str] = []
    if has_tts:
        links.append(
            f'<li>🔊 <a href="{html.escape(page_url)}">互動雙語語音教材頁（支援英日點擊朗讀）</a></li>'
        )
    for aurl in audio_urls:
        links.append(f'<li>🎧 <a href="{html.escape(aurl)}">MP3 語音檔下載／播放</a></li>')
    for yurl in youtube_urls[:2]:
        links.append(f'<li>▶️ <a href="{html.escape(yurl)}">YouTube 原片連結</a></li>')

    if links:
        parts.append(f"<p><strong>🎙️ 語音與影音連結：</strong></p><ul>{''.join(links)}</ul>")

    return "\n".join(parts)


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


def generate_rss(repo_root: pathlib.Path) -> tuple[pathlib.Path, int]:
    html_files = collect_html_files(repo_root)
    records = []

    for fpath in html_files:
        raw = fpath.read_text(encoding="utf-8", errors="ignore")
        parser = BilingualHTMLParser()
        parser.feed(raw)

        rel_posix = fpath.relative_to(repo_root).as_posix()
        page_url = build_page_url(rel_posix)
        folder = fpath.parent.relative_to(repo_root).as_posix()
        category = CATEGORY_MAP.get(folder, folder if folder != "." else "精選教材")

        title = parser.title or parser.h1 or fpath.stem
        summary = parser.summaries[0] if parser.summaries else ""

        en_samples = pick_samples(parser.en_general, parser.en_priority, min_len=12)
        jp_samples = pick_samples(parser.jp_priority, parser.jp_general, min_len=6)

        if len(en_samples) < MAX_SAMPLE_SENTENCES or len(jp_samples) < MAX_SAMPLE_SENTENCES:
            js_en_prio, js_en_gen, js_jp_prio, js_jp_gen = extract_from_js_data(raw)
            if len(en_samples) < MAX_SAMPLE_SENTENCES:
                en_samples = pick_samples(
                    en_samples + js_en_prio, parser.en_priority + js_en_gen, min_len=12
                )
            if len(jp_samples) < MAX_SAMPLE_SENTENCES:
                jp_samples = pick_samples(
                    jp_samples + js_jp_prio, parser.jp_general + js_jp_gen, min_len=6
                )

        # 解析同資料夾或相對路徑音檔，並計算檔案大小供 RSS <enclosure> 使用
        audio_urls: list[str] = []
        enclosure: tuple[str, int, str] | None = None
        for src in parser.audio_srcs:
            if src.startswith(("http://", "https://")):
                audio_urls.append(src)
            else:
                audio_path = (fpath.parent / src).resolve()
                try:
                    audio_rel = audio_path.relative_to(repo_root.resolve()).as_posix()
                except ValueError:
                    continue
                audio_url = build_page_url(audio_rel)
                audio_urls.append(audio_url)
                if enclosure is None and audio_path.is_file():
                    mime = "audio/mpeg" if audio_path.suffix.lower() == ".mp3" else "audio/mp4"
                    enclosure = (audio_url, audio_path.stat().st_size, mime)

        # 若內文未偵測到 <button onclick="speakText(...)">，仍檢查全域腳本
        has_tts = parser.has_tts or ("speakText(" in raw) or ("tts-engine.js" in raw)

        # 補抓腳本中的 YouTube videoId（部分頁面用 JS 載入 IFrame API）
        yt_urls = list(parser.youtube_urls)
        if not yt_urls:
            m = re.search(r"videoId\s*[:=]\s*['\"]([A-Za-z0-9_-]{11})['\"]", raw)
            if m:
                yt_urls.append(f"https://www.youtube.com/watch?v={m.group(1)}")

        pub_dt = get_git_commit_datetime(repo_root, fpath)
        description = build_description_html(
            summary=summary,
            en_samples=en_samples,
            jp_samples=jp_samples,
            page_url=page_url,
            audio_urls=audio_urls,
            youtube_urls=yt_urls,
            has_tts=has_tts,
        )

        records.append(
            {
                "title": title,
                "link": page_url,
                "category": category,
                "pub_dt": pub_dt,
                "description": description,
                "enclosure": enclosure,
                "sort_key": rel_posix,
            }
        )

    # 依最後更新時間由新到舊排序；同時間則依檔名穩定排序
    records.sort(key=lambda r: (r["pub_dt"], r["sort_key"]), reverse=True)

    # 組合 RSS 2.0 XML
    ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = FEED_TITLE
    ET.SubElement(channel, "link").text = f"{SITE_BASE_URL}/"
    ET.SubElement(channel, "description").text = FEED_DESCRIPTION
    ET.SubElement(channel, "language").text = FEED_LANGUAGE

    atom_link = ET.SubElement(
        channel,
        "{http://www.w3.org/2005/Atom}link",
        {
            "href": f"{SITE_BASE_URL}/{FEED_FILENAME}",
            "rel": "self",
            "type": "application/rss+xml",
        },
    )
    _ = atom_link

    latest_dt = records[0]["pub_dt"] if records else dt.datetime.now(TZ_TAIPEI)
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(latest_dt)
    ET.SubElement(channel, "generator").text = "study/tools/generate_rss.py"

    for rec in records:
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = rec["title"]
        ET.SubElement(item, "link").text = rec["link"]
        guid = ET.SubElement(item, "guid", {"isPermaLink": "true"})
        guid.text = rec["link"]
        ET.SubElement(item, "category").text = rec["category"]
        ET.SubElement(item, "pubDate").text = format_datetime(rec["pub_dt"])
        ET.SubElement(item, "description").text = rec["description"]
        if rec["enclosure"]:
            enc_url, enc_len, enc_type = rec["enclosure"]
            ET.SubElement(
                item,
                "enclosure",
                {"url": enc_url, "length": str(enc_len), "type": enc_type},
            )

    raw_xml = ET.tostring(rss, encoding="utf-8", xml_declaration=True)
    pretty_xml = minidom.parseString(raw_xml).toprettyxml(indent="  ", encoding="utf-8")
    # 移除多餘空白行
    lines = [line for line in pretty_xml.decode("utf-8").splitlines() if line.strip()]
    output_path = repo_root / FEED_FILENAME
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path, len(records)


def main() -> None:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    output_path, count = generate_rss(repo_root)
    print(f"Generated {output_path} with {count} items.")


if __name__ == "__main__":
    main()
