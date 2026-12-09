#!/usr/bin/env python3
"""
自動掃描 study/ 內所有雙語 HTML 課程網頁（排除 index.html、flashcards.html、flashcards_a1.html），
提取所有雙語「單字（vocab）」與「例句（sentence）」，標註程度（A1 / A2 / B1+）、主題分類與對應 .mp3 音檔，
輸出為 cards.json。

每張卡片使用「英文句子＋日文句子」內容的 SHA-256 前 10 碼作為永久固定 ID，
確保未來新增或刪除 HTML 網頁時，既有卡片的 id 與 iPhone localStorage 複習進度完全不受影響。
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
    """移除 <rt>/<rp> 與括號內平假名注音，保留自然日文供語音朗讀，避免重複唸兩次。"""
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


def normalize_level(raw_lv: str, fallback: str = "A2") -> str:
    lv = raw_lv.upper()
    if "B1" in lv or "B2" in lv or "N3" in lv or "N2" in lv:
        return "B1+"
    if "A1" in lv and "A2" not in lv:
        return "A1"
    if "A2" in lv or "N4" in lv:
        return "A2"
    if "N5" in lv:
        return "A1"
    return fallback


def infer_page_level(filename: str, title: str) -> str:
    text = f"{filename} {title}".upper()
    if "(N5_A1)" in text or "A1)" in text:
        return "A1"
    if "B1" in text or "N3" in text:
        return "B1+"
    if "A2" in text or "N4" in text:
        return "A2"
    if "A1" in text or "N5" in text:
        return "A1"
    return "A2"


def is_japanese_sentence(text: str, raw_text: str = "") -> bool:
    kana = len(re.findall(r"[\u3040-\u30ff]", text))
    if kana < 1:
        return False
    if not re.search(r"\{[^|{}]+\|[^|{}]+\}", raw_text):
        if len(TRAD_ZH_MARKERS.findall(text)) >= 2:
            return False
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return (kana / max(1, kana + cjk)) >= 0.2


def is_english_sentence(text: str, min_letters: int = 8) -> bool:
    if re.search(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]", text):
        return False
    ascii_letters = sum(1 for c in text if "a" <= c.lower() <= "z")
    return ascii_letters >= min_letters


def is_chinese_sentence(text: str) -> bool:
    if is_japanese_sentence(text):
        return False
    return len(re.findall(r"[\u4e00-\u9fff]", text)) >= 1


class CardHTMLParser(HTMLParser):
    """從雙語教材 HTML 提取所有成組例句與單字卡片（保留平假名）與 MP3 連結。"""

    def __init__(self, page_level: str = "A2") -> None:
        super().__init__(convert_charrefs=True)
        self.page_level = page_level
        self.title = ""
        self.h1 = ""
        self.cards: list[dict[str, str]] = []
        self.mp3_srcs: list[str] = []

        self._depth = 0
        self._skip_depth = 0
        self._capture_stack: list[tuple[str, int, list[str], bool]] = []
        self._card_stack: list[tuple[int, dict[str, str]]] = []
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

        data_lv = attr_dict.get("data-lv", "")

        # 單字卡容器
        if cls & {"vocab-card", "vocab-chip"}:
            self._vocab_stack.append(
                (self._depth, {"en": "", "pos": "", "zh": "", "jp": "", "lv": data_lv})
            )

        # 例句卡容器
        if cls & CARD_CONTAINER_CLASSES:
            self._card_stack.append(
                (
                    self._depth,
                    {"zh": "", "en": "", "a1": "", "jp": "", "n5": "", "lv": data_lv},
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

        if kind is None and self._card_stack:
            if "a1-text" in cls:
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
                elif kind.startswith("v_") and self._vocab_stack:
                    field = kind[2:]
                    if not self._vocab_stack[-1][1][field]:
                        self._vocab_stack[-1][1][field] = val
                elif kind in ("en", "a1", "jp", "n5", "zh") and self._card_stack:
                    card = self._card_stack[-1][1]
                    if not card[kind]:
                        card[kind] = val

        # 關閉單字卡
        if self._vocab_stack and self._vocab_stack[-1][0] == self._depth:
            _, v = self._vocab_stack.pop()
            en = clean_text(v["en"])
            jp_html = v["jp"].strip()
            zh = clean_text(v["zh"])
            if is_english_sentence(en, 2) and len(strip_ruby_for_speech(jp_html)) >= 1:
                self.cards.append(
                    {
                        "type": "vocab",
                        "level": normalize_level(v["lv"], self.page_level),
                        "pos": clean_text(v["pos"]),
                        "zh": zh,
                        "en": en,
                        "jp_html": jp_html,
                    }
                )

        # 關閉例句卡
        if self._card_stack and self._card_stack[-1][0] == self._depth:
            _, c = self._card_stack.pop()
            en = c["en"] or c["a1"]
            jp_html = c["n5"] or c["jp"]
            zh = re.sub(r"^(?:中文翻譯|中譯|中文)\s*[：:]\s*", "", c["zh"]).strip()
            if len(en) >= 8 and len(strip_ruby_for_speech(jp_html)) >= 4:
                lv = "A1" if (c["a1"] and not c["en"]) else normalize_level(c["lv"], self.page_level)
                self.cards.append(
                    {
                        "type": "sentence",
                        "level": lv,
                        "pos": "",
                        "zh": zh,
                        "en": en,
                        "jp_html": jp_html,
                    }
                )
            # 若同時有獨立的 A1 簡化入門句且與主句不同，也收錄為 A1 例句卡
            if c["a1"] and c["en"] and c["a1"].lower() != c["en"].lower() and len(strip_ruby_for_speech(jp_html)) >= 4:
                self.cards.append(
                    {
                        "type": "sentence",
                        "level": "A1",
                        "pos": "",
                        "zh": zh,
                        "en": c["a1"],
                        "jp_html": c["n5"] or jp_html,
                    }
                )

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


def extract_cards_from_js(raw_html: str, page_level: str) -> list[dict[str, str]]:
    cards: list[dict[str, str]] = []

    # 1. VOCAB 單字陣列
    vocab_groups = extract_js_array_json(raw_html, "VOCAB")
    if vocab_groups:
        for grp in vocab_groups:
            if not isinstance(grp, dict):
                continue
            for row in grp.get("items", []):
                if not isinstance(row, list) or len(row) < 5:
                    continue
                pos = clean_text(str(row[1]))
                lv = normalize_level(str(row[2]), page_level)
                zh = clean_text(str(row[4]))
                c0 = str(row[0]).strip()
                c3 = str(row[3]).strip()
                c0_plain = clean_text(re.sub(r"\{([^|{}]+)\|[^|{}]+\}", r"\1", c0))
                c3_plain = clean_text(re.sub(r"\{([^|{}]+)\|[^|{}]+\}", r"\1", c3))
                if is_english_sentence(c0_plain, 2):
                    en, jp_raw = c0_plain, c3
                elif is_english_sentence(c3_plain, 2):
                    en, jp_raw = c3_plain, c0
                else:
                    continue
                if en and jp_raw:
                    cards.append(
                        {
                            "type": "vocab",
                            "level": lv,
                            "pos": pos,
                            "zh": zh,
                            "en": en,
                            "jp_html": curly_ruby_to_html(jp_raw),
                        }
                    )

    # 2. UNITS 書籍精讀
    units = extract_js_array_json(raw_html, "UNITS")
    if units:
        for item in units:
            if not isinstance(item, dict):
                continue
            en = clean_text(str(item.get("en") or item.get("a1") or ""))
            a1 = clean_text(str(item.get("a1") or ""))
            jp_raw = str(item.get("n5") or item.get("jp") or "").strip()
            zh = clean_text(str(item.get("zh") or ""))
            lv = normalize_level(str(item.get("lv") or ""), page_level)
            if len(en) >= 8 and jp_raw:
                cards.append(
                    {
                        "type": "sentence",
                        "level": lv,
                        "pos": "",
                        "zh": zh,
                        "en": en,
                        "jp_html": curly_ruby_to_html(jp_raw),
                    }
                )
            if len(a1) >= 6 and a1.lower() != en.lower() and jp_raw:
                cards.append(
                    {
                        "type": "sentence",
                        "level": "A1",
                        "pos": "",
                        "zh": zh,
                        "en": a1,
                        "jp_html": curly_ruby_to_html(jp_raw),
                    }
                )

    # 3. SENTS / PHRASES
    for var_name in ("SENTS", "PHRASES"):
        arr = extract_js_array_json(raw_html, var_name)
        if not arr:
            continue
        for row in arr:
            if not isinstance(row, list):
                continue
            lv_raw = ""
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
                    lv_raw = stripped
                    continue
                plain = clean_text(re.sub(r"\{([^|{}]+)\|[^|{}]+\}", r"\1", stripped))
                if len(plain) < 4:
                    continue
                if is_english_sentence(plain, 6):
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
                        "type": "sentence",
                        "level": normalize_level(lv_raw, page_level),
                        "pos": "",
                        "zh": zh_text,
                        "en": en_cands[0],
                        "jp_html": jp_cands[0],
                    }
                )
    return cards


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


def build_cards(repo_root: pathlib.Path) -> tuple[pathlib.Path, int, int, int, int]:
    html_files = collect_html_files(repo_root)
    all_cards: list[dict[str, str]] = []
    decks_count: dict[str, int] = {}
    levels_count: dict[str, int] = {"A1": 0, "A2": 0, "B1+": 0}
    seen_global: set[str] = set()
    mp3_card_count = 0
    vocab_cnt = 0
    sent_cnt = 0

    for fpath in html_files:
        raw = fpath.read_text(encoding="utf-8", errors="ignore")
        quick_title_m = re.search(r"<title>(.*?)</title>", raw, re.S | re.I)
        quick_title = clean_text(quick_title_m.group(1)) if quick_title_m else ""
        page_level = infer_page_level(fpath.name, quick_title)

        parser = CardHTMLParser(page_level=page_level)
        parser.feed(raw)

        rel_posix = fpath.relative_to(repo_root).as_posix()
        folder = fpath.parent.relative_to(repo_root).as_posix()
        deck = CATEGORY_MAP.get(folder, folder if folder != "." else "精選教材")
        source_title = parser.title or parser.h1 or fpath.stem
        source_url = urllib.parse.quote(rel_posix, safe="/")
        mp3_url = detect_page_mp3(repo_root, fpath, raw, parser.mp3_srcs)

        extracted = parser.cards + extract_cards_from_js(raw, page_level)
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

            card_type = item.get("type", "sentence")
            card_lv = item.get("level", "A2")
            card_obj = {
                "id": make_card_id(en, jp_speech),
                "type": card_type,
                "level": card_lv,
                "deck": deck,
                "source": source_title,
                "source_url": source_url,
                "zh": item["zh"],
                "en": en,
                "pos": item.get("pos", ""),
                "jp_html": jp_html,
                "jp_speech": jp_speech,
            }
            if mp3_url:
                card_obj["mp3"] = mp3_url
                mp3_card_count += 1

            all_cards.append(card_obj)
            decks_count[deck] = decks_count.get(deck, 0) + 1
            levels_count[card_lv] = levels_count.get(card_lv, 0) + 1
            if card_type == "vocab":
                vocab_cnt += 1
            else:
                sent_cnt += 1

    payload = {
        "version": 2,
        "generated_at": dt.datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S +0800"),
        "total": len(all_cards),
        "vocab_count": vocab_cnt,
        "sentence_count": sent_cnt,
        "levels": levels_count,
        "decks": [{"name": k, "count": v} for k, v in sorted(decks_count.items())],
        "cards": all_cards,
    }

    output_path = repo_root / "cards.json"
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return output_path, len(all_cards), vocab_cnt, sent_cnt, mp3_card_count


def main() -> None:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    output_path, total, vocab_cnt, sent_cnt, mp3_cnt = build_cards(repo_root)
    print(
        f"Generated {output_path} with {total} cards "
        f"({vocab_cnt} vocab + {sent_cnt} sentences, {mp3_cnt} with MP3 audio)."
    )


if __name__ == "__main__":
    main()
