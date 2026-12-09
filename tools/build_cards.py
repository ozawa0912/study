#!/usr/bin/env python3
"""
自動掃描 study/ 內所有雙語 HTML 課程網頁（排除 index.html 與 flashcards.html），
提取每組「中文情境、A2 英文例句、N5–N4 日文例句（含平假名振假名）」與對應的 .mp3 音檔，
輸出為供 iPhone PWA 雙語閃卡（flashcards.html）使用的 cards.json。

僅使用 Python 3 標準函式庫，可直接於本機或 GitHub Actions 執行。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import pathlib
import re
import urllib.parse
from html.parser import HTMLParser

SITE_BASE_URL = "https://ozawa0912.github.io/study"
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

TRAD_ZH_MARKERS = re.compile(r"[這們說為點買讓講嗎呢喔囉個會時裡從進到給對把被還就都很常與及或並]")
TZ_TAIPEI = dt.timezone(dt.timedelta(hours=8))


def clean_text(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def strip_tags(raw_html: str) -> str:
    return clean_text(re.sub(r"<[^>]+>", "", raw_html))


def strip_ruby_for_speech(jp_html: str) -> str:
    """移除 <rt>/<rp> 與括號內平假名注音，保留自然日文供語音朗讀，避免重複唸兩次。"""
    no_rt = re.sub(r"<rt>.*?</rt>", "", jp_html, flags=re.S | re.I)
    no_rp = re.sub(r"<rp>.*?</rp>", "", no_rt, flags=re.S | re.I)
    plain = strip_tags(no_rp)
    plain = re.sub(r"[\(（][^\)）]*[\)）]", "", plain)
    return re.sub(r"\s+", " ", plain).strip()


def curly_ruby_to_html(text: str) -> str:
    """將 JS 陣列中的 {漢字|かな} 轉成標準 HTML5 <ruby> 振假名。"""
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


def is_japanese_sentence(text: str, raw_text: str = "") -> bool:
    kana = len(re.findall(r"[\u3040-\u30ff]", text))
    if kana < 2:
        return False
    if not re.search(r"\{[^|{}]+\|[^|{}]+\}", raw_text):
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
    return len(re.findall(r"[\u4e00-\u9fff]", text)) >= 3


class CardHTMLParser(HTMLParser):
    """從雙語教材 HTML 提取所有成組卡片（中文情境、英文、日文振假名）與 MP3 連結。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.h1 = ""
        self.cards: list[dict[str, str]] = []
        self.mp3_srcs: list[str] = []

        self._depth = 0
        self._skip_depth = 0
        self._capture_stack: list[tuple[str, int, list[str], bool]] = []
        self._card_stack: list[tuple[int, dict[str, str]]] = []

    def _add_mp3(self, src: str) -> None:
        src = src.strip()
        if src and src.lower().split("?")[0].endswith(".mp3"):
            if src not in self.mp3_srcs:
                self.mp3_srcs.append(src)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._depth += 1
        attr_dict = {k.lower(): (v or "") for k, v in attrs}
        cls = set(attr_dict.get("class", "").split())

        if tag in ("audio", "source") and attr_dict.get("src"):
            self._add_mp3(attr_dict["src"])
        elif tag == "a" and attr_dict.get("href"):
            self._add_mp3(attr_dict["href"])

        if tag in ("script", "style", "button", "noscript"):
            self._skip_depth += 1
            return

        if self._skip_depth > 0:
            return

        if self._capture_stack and self._capture_stack[-1][3]:
            if tag == "ruby":
                self._capture_stack[-1][2].append("<ruby>")
                return
            if tag == "rt":
                self._capture_stack[-1][2].append("<rp>（</rp><rt>")
                return
            if tag == "rp":
                self._skip_depth += 1
                return

        if cls & CARD_CONTAINER_CLASSES:
            self._card_stack.append(
                (self._depth, {"zh": "", "en": "", "a1": "", "jp": "", "n5": ""})
            )

        kind = None
        keep_ruby = False
        if tag == "title":
            kind = "title"
        elif tag == "h1":
            kind = "h1"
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
                elif kind in ("en", "a1", "jp", "n5", "zh") and self._card_stack:
                    card = self._card_stack[-1][1]
                    if not card[kind]:
                        card[kind] = val

        if self._card_stack and self._card_stack[-1][0] == self._depth:
            _, c = self._card_stack.pop()
            en = c["en"] or c["a1"]
            jp_html = c["n5"] or c["jp"]
            zh = re.sub(r"^(?:中文翻譯|中譯|中文)\s*[：:]\s*", "", c["zh"]).strip()
            if len(en) >= 8 and len(strip_ruby_for_speech(jp_html)) >= 4:
                self.cards.append({"zh": zh, "en": en, "jp_html": jp_html})

        self._depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not self._capture_stack:
            return
        _, _, buf, keep_ruby = self._capture_stack[-1]
        buf.append(html.escape(data) if keep_ruby else data)


def extract_js_array_json(raw_html: str, var_name: str) -> list | None:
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


def extract_cards_from_js(raw_html: str) -> list[dict[str, str]]:
    cards: list[dict[str, str]] = []

    units = extract_js_array_json(raw_html, "UNITS")
    if units:
        for item in units:
            if not isinstance(item, dict):
                continue
            en = clean_text(str(item.get("en") or item.get("a1") or ""))
            jp_raw = str(item.get("n5") or item.get("jp") or "").strip()
            zh = clean_text(str(item.get("zh") or ""))
            if len(en) >= 8 and jp_raw:
                cards.append({"zh": zh, "en": en, "jp_html": curly_ruby_to_html(jp_raw)})

    for var_name in ("SENTS", "PHRASES"):
        arr = extract_js_array_json(raw_html, var_name)
        if not arr:
            continue
        for row in arr:
            if not isinstance(row, list):
                continue
            en_cands: list[str] = []
            jp_cands: list[str] = []
            zh_cands: list[str] = []
            for cell in row:
                if not isinstance(cell, str):
                    continue
                stripped = cell.strip()
                if re.fullmatch(
                    r"(?:A1|A2|B1|B2|N5|N4|N3|N2)[-·/](?:A1|A2|B1|B2|N5|N4|N3|N2)",
                    stripped,
                ):
                    continue
                plain = clean_text(re.sub(r"\{([^|{}]+)\|[^|{}]+\}", r"\1", stripped))
                if len(plain) < 4:
                    continue
                if is_english_sentence(plain):
                    en_cands.append(plain)
                elif is_japanese_sentence(plain, stripped):
                    jp_cands.append(curly_ruby_to_html(stripped))
                elif is_chinese_sentence(plain):
                    zh_cands.append(plain)

            if en_cands and jp_cands:
                zh_text = zh_cands[1] if len(zh_cands) >= 2 else (zh_cands[0] if zh_cands else "")
                zh_text = re.sub(r"^(?:中文翻譯|中譯|中文)\s*[：:]\s*", "", zh_text).strip()
                cards.append(
                    {
                        "zh": zh_text,
                        "en": en_cands[0],
                        "jp_html": jp_cands[0],
                    }
                )
    return cards


def detect_page_mp3(
    repo_root: pathlib.Path, fpath: pathlib.Path, raw_html: str, parsed_mp3s: list[str]
) -> str:
    """偵測頁面內連結或同資料夾／audio/ 同名 .mp3，回傳相對網站根目錄的網址路徑。"""
    candidates = list(parsed_mp3s)
    for m in re.finditer(r"""['"]([^'"\s<>]+\.mp3(?:\?[^'"\s<>]*)?)['"]""", raw_html, re.I):
        src = m.group(1).strip()
        if src not in candidates:
            candidates.append(src)

    same_dir = fpath.with_suffix(".mp3")
    if same_dir.is_file() and same_dir.name not in candidates:
        candidates.append(same_dir.name)

    audio_dir = repo_root / "audio" / f"{fpath.stem}.mp3"
    if audio_dir.is_file():
        rel_audio = audio_dir.relative_to(repo_root).as_posix()
        if rel_audio not in candidates:
            candidates.append(f"/{rel_audio}")

    resolved_root = repo_root.resolve()
    for src in candidates:
        clean_src = src.split("?")[0]
        if clean_src.startswith(("http://", "https://")):
            return clean_src
        audio_path = (
            (repo_root / clean_src.lstrip("/")).resolve()
            if clean_src.startswith("/")
            else (fpath.parent / clean_src).resolve()
        )
        try:
            rel = audio_path.relative_to(resolved_root).as_posix()
        except ValueError:
            continue
        if audio_path.is_file():
            return urllib.parse.quote(rel, safe="/")
    return ""


def make_card_id(en: str, jp_speech: str) -> str:
    """以「英文句子＋日文句子」內容的 SHA-256 前 10 碼作為永久固定 ID（不受檔名或順序變動影響）。"""
    digest = hashlib.sha256(f"{en.strip().lower()}||{jp_speech.strip()}".encode("utf-8")).hexdigest()
    return digest[:10]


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


def build_cards(repo_root: pathlib.Path) -> tuple[pathlib.Path, int, int]:
    html_files = collect_html_files(repo_root)
    all_cards: list[dict[str, str]] = []
    decks_count: dict[str, int] = {}
    seen_global: set[str] = set()
    mp3_card_count = 0

    for fpath in html_files:
        raw = fpath.read_text(encoding="utf-8", errors="ignore")
        parser = CardHTMLParser()
        parser.feed(raw)

        rel_posix = fpath.relative_to(repo_root).as_posix()
        folder = fpath.parent.relative_to(repo_root).as_posix()
        deck = CATEGORY_MAP.get(folder, folder if folder != "." else "精選教材")
        source_title = parser.title or parser.h1 or fpath.stem
        source_url = urllib.parse.quote(rel_posix, safe="/")
        mp3_url = detect_page_mp3(repo_root, fpath, raw, parser.mp3_srcs)

        extracted = parser.cards + extract_cards_from_js(raw)
        for item in extracted:
            en = item["en"].strip()
            jp_html = item["jp_html"].strip()
            jp_speech = strip_ruby_for_speech(jp_html)
            if not en or not jp_speech:
                continue

            dedup_key = f"{en.lower()}||{jp_speech}"
            if dedup_key in seen_global:
                continue
            seen_global.add(dedup_key)

            card_obj = {
                "id": make_card_id(en, jp_speech),
                "deck": deck,
                "source": source_title,
                "source_url": source_url,
                "zh": item["zh"],
                "en": en,
                "jp_html": jp_html,
                "jp_speech": jp_speech,
            }
            if mp3_url:
                card_obj["mp3"] = mp3_url
                mp3_card_count += 1

            all_cards.append(card_obj)
            decks_count[deck] = decks_count.get(deck, 0) + 1

    payload = {
        "version": 1,
        "generated_at": dt.datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S +0800"),
        "total": len(all_cards),
        "decks": [{"name": k, "count": v} for k, v in sorted(decks_count.items())],
        "cards": all_cards,
    }

    output_path = repo_root / "cards.json"
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return output_path, len(all_cards), mp3_card_count


def main() -> None:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    output_path, total, mp3_cnt = build_cards(repo_root)
    print(f"Generated {output_path} with {total} cards ({mp3_cnt} with MP3 audio).")


if __name__ == "__main__":
    main()
