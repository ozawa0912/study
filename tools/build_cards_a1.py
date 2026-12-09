#!/usr/bin/env python3
"""
自動掃描 study/ 內所有雙語 HTML 課程網頁，嚴格只提取「CEFR A1 程度」的：
  1. A1 單字（vocab）：英文單字、詞性、中文釋義、附加 N5 日文（含振假名）
  2. A1 例句（sentence）：中文情境、A1 英文例句、附加 N5 日文例句（含振假名）

輸出為供 iPhone PWA「A1 英文優先閃卡（flashcards_a1.html）」使用的 cards_a1.json。
每張卡片使用內容（type + en + jp）的 SHA-256 前 10 碼作為永久固定 ID。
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
    no_rt = re.sub(r"<rt>.*?</rt>", "", jp_html, flags=re.S | re.I)
    no_rp = re.sub(r"<rp>.*?</rp>", "", no_rt, flags=re.S | re.I)
    plain = strip_tags(no_rp)
    plain = re.sub(r"[\(（][^\)）]*[\)）]", "", plain)
    return re.sub(r"\s+", " ", plain).strip()


def curly_ruby_to_html(text: str) -> str:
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


def is_japanese_text(text: str, raw_text: str = "") -> bool:
    kana = len(re.findall(r"[\u3040-\u30ff]", text))
    if kana < 1:
        return False
    if not re.search(r"\{[^|{}]+\|[^|{}]+\}", raw_text):
        if len(TRAD_ZH_MARKERS.findall(text)) >= 2:
            return False
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return (kana / max(1, kana + cjk)) >= 0.2


def is_english_text(text: str, min_letters: int = 2) -> bool:
    if re.search(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]", text):
        return False
    ascii_letters = sum(1 for c in text if "a" <= c.lower() <= "z")
    return ascii_letters >= min_letters


def is_chinese_text(text: str) -> bool:
    if is_japanese_text(text):
        return False
    return len(re.findall(r"[\u4e00-\u9fff]", text)) >= 1


def is_a1_level(lv: str) -> bool:
    lv_up = lv.strip().upper()
    return lv_up in ("A1", "A1-N5", "A1·N5", "A1/N5", "N5-A1", "N5·A1") or lv_up.startswith("A1-") or lv_up.startswith("A1·")


class A1HTMLParser(HTMLParser):
    """專門從 HTML DOM 提取 A1 單字（vocab）與 A1 例句（sentence）。"""

    def __init__(self, whole_page_is_a1: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.whole_page_is_a1 = whole_page_is_a1
        self.title = ""
        self.h1 = ""
        self.vocab_cards: list[dict[str, str]] = []
        self.sentence_cards: list[dict[str, str]] = []
        self.mp3_srcs: list[str] = []

        self._depth = 0
        self._skip_depth = 0
        self._capture_stack: list[tuple[str, int, list[str], bool]] = []
        self._sent_stack: list[tuple[int, dict[str, str]]] = []
        self._vocab_stack: list[tuple[int, dict[str, str]]] = []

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

        # 保留日文 <ruby> 振假名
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

        # 進入 A1 單字卡容器（data-lv="A1..." 或整頁為 A1 的 vocab-chip）
        data_lv = attr_dict.get("data-lv", "")
        if ("vocab-card" in cls and is_a1_level(data_lv)) or (
            "vocab-chip" in cls and self.whole_page_is_a1
        ):
            self._vocab_stack.append(
                (self._depth, {"en": "", "pos": "", "zh": "", "jp": ""})
            )

        # 進入例句容器
        if cls & CARD_CONTAINER_CLASSES:
            self._sent_stack.append(
                (
                    self._depth,
                    {
                        "a1": "",
                        "en": "",
                        "n5": "",
                        "jp": "",
                        "zh": "",
                        "lv": data_lv,
                    },
                )
            )

        kind = None
        keep_ruby = False
        if tag == "title":
            kind = "title"
        elif tag == "h1":
            kind = "h1"
        elif self._vocab_stack:
            if "v-en" in cls:
                kind = "v_en"
            elif "v-pos" in cls:
                kind = "v_pos"
            elif "v-zh" in cls:
                kind = "v_zh"
            elif "v-jp" in cls:
                kind = "v_jp"
                keep_ruby = True
        if kind is None and self._sent_stack:
            if "a1-text" in cls:
                kind = "s_a1"
            elif cls & {"phrase-text", "en-text", "en-desc"}:
                kind = "s_en"
            elif "n5-text" in cls:
                kind = "s_n5"
                keep_ruby = True
            elif cls & {"jp-text", "jp-desc"}:
                kind = "s_jp"
                keep_ruby = True
            elif cls & {"zh-text", "zh-sub-text"}:
                kind = "s_zh"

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
                elif kind.startswith("v_") and self._vocab_stack:
                    field = kind[2:]
                    if not self._vocab_stack[-1][1][field]:
                        self._vocab_stack[-1][1][field] = val
                elif kind.startswith("s_") and self._sent_stack:
                    field = kind[2:]
                    if not self._sent_stack[-1][1][field]:
                        self._sent_stack[-1][1][field] = val

        # 關閉單字卡
        if self._vocab_stack and self._vocab_stack[-1][0] == self._depth:
            _, v = self._vocab_stack.pop()
            en = clean_text(v["en"])
            zh = clean_text(v["zh"])
            jp = v["jp"].strip()
            if is_english_text(en, min_letters=2) and zh:
                self.vocab_cards.append(
                    {"en": en, "pos": clean_text(v["pos"]), "zh": zh, "jp_html": jp}
                )

        # 關閉例句卡（嚴格只收錄 A1 例句：含 a1-text、data-lv=A1 或整頁為 N5_A1）
        if self._sent_stack and self._sent_stack[-1][0] == self._depth:
            _, s = self._sent_stack.pop()
            en = s["a1"] or (
                s["en"] if (is_a1_level(s["lv"]) or self.whole_page_is_a1) else ""
            )
            jp_html = s["n5"] or s["jp"]
            zh = re.sub(r"^(?:中文翻譯|中譯|中文)\s*[：:]\s*", "", s["zh"]).strip()
            if is_english_text(en, min_letters=6) and (zh or jp_html):
                self.sentence_cards.append({"zh": zh, "en": en, "jp_html": jp_html})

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


def extract_a1_from_js(raw_html: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """從 JS 陣列（VOCAB / UNITS / SENTS / PHRASES）嚴格提取 A1 單字與 A1 例句。"""
    vocabs: list[dict[str, str]] = []
    sents: list[dict[str, str]] = []

    # 1. VOCAB：[{group: ..., items: [[en/jp, pos, lv, jp/en, zh], ...]}]
    vocab_groups = extract_js_array_json(raw_html, "VOCAB")
    if vocab_groups:
        for grp in vocab_groups:
            if not isinstance(grp, dict):
                continue
            for row in grp.get("items", []):
                if not isinstance(row, list) or len(row) < 5:
                    continue
                lv = str(row[2]).strip()
                if not is_a1_level(lv):
                    continue
                pos = clean_text(str(row[1]))
                zh = clean_text(str(row[4]))
                c0 = str(row[0]).strip()
                c3 = str(row[3]).strip()
                c0_plain = clean_text(re.sub(r"\{([^|{}]+)\|[^|{}]+\}", r"\1", c0))
                c3_plain = clean_text(re.sub(r"\{([^|{}]+)\|[^|{}]+\}", r"\1", c3))
                if is_english_text(c0_plain, 2):
                    en = c0_plain
                    jp_html = curly_ruby_to_html(c3) if c3 else ""
                elif is_english_text(c3_plain, 2):
                    en = c3_plain
                    jp_html = curly_ruby_to_html(c0) if c0 else ""
                else:
                    continue
                if en and zh:
                    vocabs.append({"en": en, "pos": pos, "zh": zh, "jp_html": jp_html})

    # 2. UNITS（書籍精讀）：明確有 "a1" 欄位即為 A1 入門例句
    units = extract_js_array_json(raw_html, "UNITS")
    if units:
        for item in units:
            if not isinstance(item, dict):
                continue
            a1 = clean_text(str(item.get("a1") or ""))
            if not is_english_text(a1, 6):
                continue
            zh = clean_text(str(item.get("zh") or ""))
            jp_raw = str(item.get("n5") or item.get("jp") or "").strip()
            sents.append(
                {
                    "zh": zh,
                    "en": a1,
                    "jp_html": curly_ruby_to_html(jp_raw) if jp_raw else "",
                }
            )

    # 3. SENTS / PHRASES：只收錄標記 A1 / A1-N5 的例句
    for var_name in ("SENTS", "PHRASES"):
        arr = extract_js_array_json(raw_html, var_name)
        if not arr:
            continue
        for row in arr:
            if not isinstance(row, list):
                continue
            lv = ""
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
                    lv = stripped
                    continue
                plain = clean_text(re.sub(r"\{([^|{}]+)\|[^|{}]+\}", r"\1", stripped))
                if len(plain) < 4:
                    continue
                if is_english_text(plain, 6):
                    en_cands.append(plain)
                elif is_japanese_text(plain, stripped):
                    jp_cands.append(curly_ruby_to_html(stripped))
                elif is_chinese_text(plain):
                    zh_cands.append(plain)

            if not is_a1_level(lv) or not en_cands:
                continue
            zh_text = zh_cands[1] if len(zh_cands) >= 2 else (zh_cands[0] if zh_cands else "")
            zh_text = re.sub(r"^(?:中文翻譯|中譯|中文)\s*[：:]\s*", "", zh_text).strip()
            sents.append(
                {
                    "zh": zh_text,
                    "en": en_cands[0],
                    "jp_html": jp_cands[0] if jp_cands else "",
                }
            )

    return vocabs, sents


def detect_page_mp3(
    repo_root: pathlib.Path, fpath: pathlib.Path, raw_html: str, parsed_mp3s: list[str]
) -> str:
    candidates = list(parsed_mp3s)
    for m in re.finditer(r"""['"]([^'"\s<>]+\.mp3(?:\?[^'"\s<>]*)?)['"]""", raw_html, re.I):
        src = m.group(1).strip()
        if src not in candidates:
            candidates.append(src)
    same_dir = fpath.with_suffix(".mp3")
    if same_dir.is_file() and same_dir.name not in candidates:
        candidates.append(same_dir.name)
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


def make_a1_card_id(card_type: str, en: str, jp_speech: str) -> str:
    """以內容（類型＋英文＋日文）的 SHA-256 前 10 碼作為永久固定 ID。"""
    digest = hashlib.sha256(
        f"a1|{card_type}|{en.strip().lower()}||{jp_speech.strip()}".encode("utf-8")
    ).hexdigest()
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


def build_a1_cards(repo_root: pathlib.Path) -> tuple[pathlib.Path, int, int]:
    html_files = collect_html_files(repo_root)
    all_cards: list[dict[str, str]] = []
    decks_count: dict[str, int] = {}
    seen_keys: set[str] = set()
    vocab_cnt = 0
    sent_cnt = 0

    for fpath in html_files:
        raw = fpath.read_text(encoding="utf-8", errors="ignore")
        whole_a1 = bool(re.search(r"\(N5_A1(?:-A2)?\)", fpath.name))
        parser = A1HTMLParser(whole_page_is_a1=whole_a1)
        parser.feed(raw)

        rel_posix = fpath.relative_to(repo_root).as_posix()
        folder = fpath.parent.relative_to(repo_root).as_posix()
        deck = CATEGORY_MAP.get(folder, folder if folder != "." else "精選教材")
        source_title = parser.title or parser.h1 or fpath.stem
        source_url = urllib.parse.quote(rel_posix, safe="/")
        mp3_url = detect_page_mp3(repo_root, fpath, raw, parser.mp3_srcs)

        js_vocabs, js_sents = extract_a1_from_js(raw)

        # 1. A1 單字卡
        for v in parser.vocab_cards + js_vocabs:
            en = v["en"].strip()
            jp_html = v["jp_html"].strip()
            jp_speech = strip_ruby_for_speech(jp_html) if jp_html else ""
            dedup = f"vocab||{en.lower()}"
            if not en or dedup in seen_keys:
                continue
            seen_keys.add(dedup)
            card = {
                "id": make_a1_card_id("vocab", en, jp_speech),
                "type": "vocab",
                "level": "A1",
                "deck": deck,
                "source": source_title,
                "source_url": source_url,
                "zh": v["zh"],
                "en": en,
                "pos": v.get("pos", ""),
                "jp_html": jp_html,
                "jp_speech": jp_speech,
            }
            if mp3_url:
                card["mp3"] = mp3_url
            all_cards.append(card)
            decks_count[deck] = decks_count.get(deck, 0) + 1
            vocab_cnt += 1

        # 2. A1 例句卡
        for s in parser.sentence_cards + js_sents:
            en = s["en"].strip()
            jp_html = s["jp_html"].strip()
            jp_speech = strip_ruby_for_speech(jp_html) if jp_html else ""
            dedup = f"sentence||{en.lower()}"
            if not en or dedup in seen_keys:
                continue
            seen_keys.add(dedup)
            card = {
                "id": make_a1_card_id("sentence", en, jp_speech),
                "type": "sentence",
                "level": "A1",
                "deck": deck,
                "source": source_title,
                "source_url": source_url,
                "zh": s["zh"],
                "en": en,
                "pos": "",
                "jp_html": jp_html,
                "jp_speech": jp_speech,
            }
            if mp3_url:
                card["mp3"] = mp3_url
            all_cards.append(card)
            decks_count[deck] = decks_count.get(deck, 0) + 1
            sent_cnt += 1

    payload = {
        "version": 1,
        "level": "A1",
        "generated_at": dt.datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S +0800"),
        "total": len(all_cards),
        "vocab_count": vocab_cnt,
        "sentence_count": sent_cnt,
        "decks": [{"name": k, "count": v} for k, v in sorted(decks_count.items())],
        "cards": all_cards,
    }

    output_path = repo_root / "cards_a1.json"
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return output_path, vocab_cnt, sent_cnt


def main() -> None:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    output_path, vocab_cnt, sent_cnt = build_a1_cards(repo_root)
    print(
        f"Generated {output_path} with {vocab_cnt + sent_cnt} A1 cards "
        f"({vocab_cnt} vocab + {sent_cnt} sentences)."
    )


if __name__ == "__main__":
    main()
