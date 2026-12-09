#!/usr/bin/env python3
"""
自動掃描 study/ 內所有雙語 HTML 課程網頁（排除 index.html 與 flashcards.html），
提取 7 大清晰類型：
  - vocab    單字（核心基礎詞彙）
  - phrase   片語（日常高頻語塊與搭配詞）
  - pattern  句型（含 [括號] 替換詞的萬用造句模板）
  - sentence 例句（完整生活與旅遊敘述句）
  - qa       問答（店員／海關提問與自然回應配對）
  - place    地名景點（如車站、地標與觀光城市專有名詞）
  - brand    品牌術語（百貨公司名稱、商圈、時尚穿搭材質、版型、選物）

同時將「地名景點」與「品牌術語」納入主題（topics / decks），
並確保所有「單字、片語、品牌術語、地名景點」卡片 100% 附帶對應的雙語短例句（ex_en / ex_jp_html / ex_jp_speech / ex_zh）。

每張卡片使用「英文＋日文」內容的 SHA-256 前 10 碼作為永久固定 ID，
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
EXCLUDED_FILES = {"index.html", "flashcards.html"}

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
    "qa-card",
    "q-block",
    "a-block",
    "chat-card",
    "sentence-card",
    "sent-card",
    "phrase-card",
    "desc-block",
    "pattern-card",
    "pattern-ex",
    "unit-card",
}

PLACE_RE = re.compile(
    r"\b(dotonbori|shinsaibashi|namba|umeda|kuromon|shinsekai|tsutenkaku|hozenji|uji|kyoto|osaka|"
    r"kiyomizu|arashiyama|fushimi|inari|gion|byodoin|kinkaku|kansai|kix|station|airport|shrine|temple|"
    r"castle|bridge|canal|tower|market|alley|district|street|park|museum|exit|platform|line|subway|jr)\b|"
    r"(道頓堀|心齋橋|難波|梅田|黑門市場|新世界|通天閣|法善寺|宇治|京都|大阪|平等院|祇園|嵐山|伏見|清水寺|車站|地標|神社|寺廟|美術館|運河|市場|橫丁|機場|月台|出口)",
    re.I,
)

BRAND_RE = re.compile(
    r"\b(issey\s*miyake|pleats\s*please|homme\s*pliss|bao\s*bao|me\s*issey|a-poc|mds|daimaru|takashimaya|"
    r"parco|hankyu|hanshin|isetan|mitsukoshi|lucua|amerikamura|horie|orange\s*street|select\s*shop|"
    r"department\s*store|flagship|pleats|pleated|fabric|textile|silhouette|drape|oversized|tailored|"
    r"cropped|cotton|linen|wool|polyester|knit|stitch|garment|fitting\s*room|try\s*on|alteration|"
    r"tax[- ]free|duty[- ]free|receipt|boutique|collection|capsule|minimalist|avant-garde)\b|"
    r"(三宅一生|大丸|高島屋|阪急|阪神|伊勢丹|三越|美國村|堀江|心齋橋筋|百貨|商圈|專櫃|選物店|旗艦店|"
    r"褶皺|壓褶|材質|面料|布料|版型|剪裁|輪廓|垂墜|寬鬆|合身|試穿|更衣室|修改長度|退稅|免稅|穿搭|時尚|設計理念)",
    re.I,
)

PATTERN_RE = re.compile(r"\[[^\]]+\]|_{2,}|～|〜|\.\.\.|…|\+\s*(?:V|N|Adj|動詞|名詞|原形)", re.I)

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


def is_english_sentence(text: str, min_letters: int = 2) -> bool:
    if re.search(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]", text):
        return False
    ascii_letters = sum(1 for c in text if "a" <= c.lower() <= "z")
    return ascii_letters >= min_letters


def is_chinese_sentence(text: str) -> bool:
    if is_japanese_sentence(text):
        return False
    return len(re.findall(r"[\u4e00-\u9fff]", text)) >= 1


def classify_type_and_topics(
    raw_type: str, en: str, jp_speech: str, zh: str, pos: str, deck: str, source_title: str
) -> tuple[str, list[str]]:
    """將卡片歸類到 7 大類型之一，並加上『地名景點』與『品牌術語』額外主題標籤。"""
    combined = f"{en} {zh} {jp_speech}"
    is_brand = bool(BRAND_RE.search(combined)) or ("三宅一生" in source_title)
    is_place = bool(PLACE_RE.search(combined)) or ("地名與地標" in source_title)

    topics: list[str] = [deck]
    if is_place and "地名景點" not in topics:
        topics.append("地名景點")
    if is_brand and "品牌術語" not in topics:
        topics.append("品牌術語")

    # 1. 明確問答（Q/A 配對）
    if raw_type == "qa" or ("—" in en and "?" in en) or ("Q:" in en and "A:" in en):
        return "qa", topics

    # 2. 明確句型（含 [括號] / ___ / 〜 替換模板）
    if raw_type == "pattern" or PATTERN_RE.search(en):
        return "pattern", topics

    # 3. 品牌術語 / 地名景點（優先針對詞彙、地標卡或專有名詞歸類）
    word_count = len(en.split())
    if raw_type in ("vocab", "phrase", "place", "brand"):
        if is_brand and (raw_type == "brand" or word_count <= 7 or "三宅一生" in source_title or "購物" in source_title):
            return "brand", topics
        if is_place and (raw_type == "place" or word_count <= 6 or "地名與地標" in source_title):
            return "place", topics
        if raw_type == "phrase" or "phr" in pos.lower() or (word_count >= 2 and not en.endswith((".", "?", "!"))):
            # 區分單字（1–2 字名詞/動詞/形容詞）與片語（語塊、搭配詞）
            if raw_type == "phrase" or "phr" in pos.lower() or word_count >= 3:
                return "phrase", topics
        return "vocab", topics

    # 4. 敘述句（若為地標介紹頁，標記為 place；若為品牌設計頁的短介紹，仍標 sentence 但保留 topics）
    if raw_type == "desc_place":
        return "place", topics
    if is_brand and word_count <= 6:
        return "brand", topics
    return "sentence", topics


class CardHTMLParser(HTMLParser):
    """從雙語教材 HTML 提取單字、片語、句型、例句、問答（Q+A）、地標與 MP3。"""

    def __init__(self, page_level: str = "A2", is_landmark_page: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.page_level = page_level
        self.is_landmark_page = is_landmark_page
        self.title = ""
        self.h1 = ""
        self.cards: list[dict[str, str]] = []
        self.mp3_srcs: list[str] = []

        self._depth = 0
        self._skip_depth = 0
        self._capture_stack: list[tuple[str, int, list[str], bool]] = []
        self._card_stack: list[tuple[int, str, dict[str, str]]] = []
        self._vocab_stack: list[tuple[int, dict[str, str]]] = []
        self._qa_stack: list[tuple[int, dict[str, str]]] = []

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

        # 問答配對容器（qa-card 包含 q-block + a-block）
        if "qa-card" in cls:
            self._qa_stack.append(
                (
                    self._depth,
                    {"q_en": "", "q_jp": "", "q_zh": "", "a_en": "", "a_jp": "", "a_zh": "", "lv": data_lv},
                )
            )

        # 例句 / 片語 / 句型 / 地標容器
        container_kind = ""
        if "pattern-card" in cls or "pattern-ex" in cls:
            container_kind = "pattern"
        elif "phrase-card" in cls:
            container_kind = "phrase"
        elif "desc-block" in cls:
            container_kind = "desc_place" if self.is_landmark_page else "sentence"
        elif cls & {"q-block", "a-block", "chat-card", "sentence-card", "sent-card", "unit-card"}:
            container_kind = "sentence"

        if container_kind:
            self._card_stack.append(
                (
                    self._depth,
                    container_kind,
                    {"zh": "", "en": "", "a1": "", "jp": "", "n5": "", "lv": data_lv, "block": "a" if "a-block" in cls else "q"},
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
            if "pattern-title" in cls or "pattern-formula" in cls:
                kind = "en"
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
                elif kind.startswith("v_") and self._vocab_stack:
                    field = kind[2:]
                    if not self._vocab_stack[-1][1][field]:
                        self._vocab_stack[-1][1][field] = val
                elif kind in ("en", "a1", "jp", "n5", "zh") and self._card_stack:
                    card = self._card_stack[-1][2]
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
                        "raw_type": "vocab",
                        "level": normalize_level(v["lv"], self.page_level),
                        "pos": clean_text(v["pos"]),
                        "zh": zh,
                        "en": en,
                        "jp_html": jp_html,
                    }
                )

        # 關閉卡片容器
        if self._card_stack and self._card_stack[-1][0] == self._depth:
            _, c_kind, c = self._card_stack.pop()
            en = c["en"] or c["a1"]
            jp_html = c["n5"] or c["jp"]
            zh = re.sub(r"^(?:中文翻譯|中譯|中文)\s*[：:]\s*", "", c["zh"]).strip()

            # 若位於 qa-card 內，記錄問句與答句以便組成配對問答卡
            if self._qa_stack and en and jp_html:
                qa = self._qa_stack[-1][1]
                if c["block"] == "q" and not qa["q_en"]:
                    qa["q_en"], qa["q_jp"], qa["q_zh"] = en, jp_html, zh
                elif c["block"] == "a" and not qa["a_en"]:
                    qa["a_en"], qa["a_jp"], qa["a_zh"] = en, jp_html, zh

            if len(en) >= 6 and len(strip_ruby_for_speech(jp_html)) >= 3:
                lv = "A1" if (c["a1"] and not c["en"]) else normalize_level(c["lv"], self.page_level)
                self.cards.append(
                    {
                        "raw_type": c_kind,
                        "level": lv,
                        "pos": "",
                        "zh": zh,
                        "en": en,
                        "jp_html": jp_html,
                    }
                )
            if c["a1"] and c["en"] and c["a1"].lower() != c["en"].lower() and len(strip_ruby_for_speech(jp_html)) >= 3:
                self.cards.append(
                    {
                        "raw_type": "sentence",
                        "level": "A1",
                        "pos": "",
                        "zh": zh,
                        "en": c["a1"],
                        "jp_html": c["n5"] or jp_html,
                    }
                )

        # 關閉 qa-card：輸出完整的「問＋答」配對問答卡（type = qa）
        if self._qa_stack and self._qa_stack[-1][0] == self._depth:
            _, qa = self._qa_stack.pop()
            if qa["q_en"] and qa["a_en"] and qa["q_jp"] and qa["a_jp"]:
                self.cards.append(
                    {
                        "raw_type": "qa",
                        "level": normalize_level(qa["lv"], self.page_level),
                        "pos": "",
                        "zh": f"問：{qa['q_zh']} ｜ 答：{qa['a_zh']}" if (qa["q_zh"] and qa["a_zh"]) else (qa["q_zh"] or qa["a_zh"]),
                        "en": f"Q: {qa['q_en']} — A: {qa['a_en']}",
                        "jp_html": f"Q: {qa['q_jp']}<br>A: {qa['a_jp']}",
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
                            "raw_type": "vocab",
                            "level": lv,
                            "pos": pos,
                            "zh": zh,
                            "en": en,
                            "jp_html": curly_ruby_to_html(jp_raw),
                        }
                    )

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
            if len(en) >= 6 and jp_raw:
                cards.append(
                    {
                        "raw_type": "sentence",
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
                        "raw_type": "sentence",
                        "level": "A1",
                        "pos": "",
                        "zh": zh,
                        "en": a1,
                        "jp_html": curly_ruby_to_html(jp_raw),
                    }
                )

    for var_name, rtype in (("PHRASES", "phrase"), ("SENTS", "sentence")):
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
                if is_english_sentence(plain, 5):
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
                        "raw_type": rtype,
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
    """以「英文＋日文」內容的 SHA-256 前 10 碼作為永久固定 ID（不受檔名或順序變動影響）。"""
    digest = hashlib.sha256(f"{en.strip().lower()}||{jp_speech.strip()}".encode("utf-8")).hexdigest()
    return digest[:10]


def extract_headword(en: str) -> list[str]:
    """從單字／片語中抽出乾淨的檢索詞（去除括號註解，拆分斜線選項）。"""
    no_paren = re.sub(r"\([^)]*\)", "", en).strip()
    parts = [p.strip() for p in re.split(r"[/|・]", no_paren) if len(p.strip()) >= 2]
    return parts or ([no_paren] if no_paren else [en])


def build_fallback_example(card: dict) -> tuple[str, str, str, str]:
    """當全站例句池找不到直接對應時，依詞類產出自然實用的雙語短例句（含振假名）。"""
    en_core = extract_headword(card["en"])[0]
    jp_html_core = re.split(r"[・／/]", card["jp_html"])[0].strip()
    jp_speech_core = strip_ruby_for_speech(jp_html_core)
    zh_core = re.split(r"[／/（(]", card.get("zh") or "")[0].strip() or en_core
    ctype = card["type"]
    pos = (card.get("pos") or "").lower()

    if ctype == "place":
        ex_en = f"Excuse me, where is {en_core}?"
        ex_jp = f"すみません、{jp_html_core}はどこですか？"
        ex_zh = f"不好意思，請問{zh_core}在哪裡？"
    elif ctype == "brand":
        ex_en = f"Excuse me, do you have {en_core} here?"
        ex_jp = f"すみません、こちらに{jp_html_core}はありますか？"
        ex_zh = f"不好意思，請問這裡有{zh_core}嗎？"
    elif ctype == "phrase":
        if en_core.endswith((".", "?", "!")):
            ex_en = f'You can naturally say: "{en_core}"'
            ex_jp = f"「{jp_html_core}」と<ruby>自然<rp>（</rp><rt>しぜん</rt><rp>）</rp></ruby>に<ruby>言<rp>（</rp><rt>い</rt><rp>）</rp></ruby>えます。"
            ex_zh = f"你可以自然地說：「{zh_core}」"
        else:
            ex_en = f"Excuse me, {en_core}, please."
            ex_jp = f"すみません、{jp_html_core}をお<ruby>願<rp>（</rp><rt>ねが</rt><rp>）</rp></ruby>いします。"
            ex_zh = f"不好意思，請幫我（或給我）{zh_core}。"
    elif "v." in pos and not "adv" in pos:
        ex_en = f"I would like to {en_core} today."
        ex_jp = f"<ruby>今日<rp>（</rp><rt>きょう</rt><rp>）</rp></ruby>、{jp_html_core}したいです。"
        ex_zh = f"我今天想要{zh_core}。"
    elif "adj" in pos:
        ex_en = f"This one looks very {en_core}."
        ex_jp = f"これはとても{jp_html_core}ですね。"
        ex_zh = f"這個看起來非常{zh_core}。"
    else:
        ex_en = f"I am looking for {en_core}."
        ex_jp = f"{jp_html_core}を<ruby>探<rp>（</rp><rt>さが</rt><rp>）</rp></ruby>しています。"
        ex_zh = f"我正在找{zh_core}。"

    return ex_en, ex_jp, strip_ruby_for_speech(ex_jp), ex_zh


def attach_examples_to_cards(all_cards: list[dict]) -> int:
    """為所有 vocab / phrase / brand / place 卡片 100% 配對或生成雙語短例句。"""
    sent_pool_by_src: dict[str, list[dict]] = {}
    global_sent_pool: list[dict] = []

    for c in all_cards:
        if c["type"] in ("sentence", "qa") and len(c["en"]) <= 130 and not c["en"].startswith("Q:"):
            sent_pool_by_src.setdefault(c["source_url"], []).append(c)
            global_sent_pool.append(c)

    # 依英文句長由短到長排序，優先挑出簡潔好讀的短例句
    for lst in sent_pool_by_src.values():
        lst.sort(key=lambda x: len(x["en"]))
    global_sent_pool.sort(key=lambda x: len(x["en"]))

    matched_count = 0
    for c in all_cards:
        if c["type"] not in ("vocab", "phrase", "brand", "place"):
            continue
        # 若片語／地標本身已是完整長句（> 38 字元且含句尾標點），仍可附例句或配對
        headwords = extract_headword(c["en"])
        patterns = [re.compile(rf"\b{re.escape(hw)}\b", re.I) for hw in headwords if len(hw) >= 2]

        found = None
        for pool in (sent_pool_by_src.get(c["source_url"], []), global_sent_pool):
            for cand in pool:
                if cand["id"] == c["id"] or cand["en"].lower() == c["en"].lower():
                    continue
                if any(p.search(cand["en"]) for p in patterns):
                    found = cand
                    break
            if found:
                break

        if found:
            c["ex_en"] = found["en"]
            c["ex_jp_html"] = found["jp_html"]
            c["ex_jp_speech"] = found["jp_speech"]
            c["ex_zh"] = found["zh"]
        else:
            ex_en, ex_jp, ex_jp_sp, ex_zh = build_fallback_example(c)
            c["ex_en"] = ex_en
            c["ex_jp_html"] = ex_jp
            c["ex_jp_speech"] = ex_jp_sp
            c["ex_zh"] = ex_zh
        matched_count += 1

    return matched_count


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


def build_cards(repo_root: pathlib.Path) -> tuple[pathlib.Path, dict]:
    html_files = collect_html_files(repo_root)
    all_cards: list[dict] = []
    topics_count: dict[str, int] = {}
    types_count: dict[str, int] = {
        "vocab": 0,
        "phrase": 0,
        "pattern": 0,
        "sentence": 0,
        "qa": 0,
        "place": 0,
        "brand": 0,
    }
    levels_count: dict[str, int] = {"A1": 0, "A2": 0, "B1+": 0}
    seen_global: set[str] = set()
    mp3_card_count = 0

    for fpath in html_files:
        raw = fpath.read_text(encoding="utf-8", errors="ignore")
        quick_title_m = re.search(r"<title>(.*?)</title>", raw, re.S | re.I)
        quick_title = clean_text(quick_title_m.group(1)) if quick_title_m else ""
        page_level = infer_page_level(fpath.name, quick_title)
        is_landmark_page = "地名與地標" in fpath.name

        parser = CardHTMLParser(page_level=page_level, is_landmark_page=is_landmark_page)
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

            card_type, card_topics = classify_type_and_topics(
                raw_type=item.get("raw_type", "sentence"),
                en=en,
                jp_speech=jp_speech,
                zh=item["zh"],
                pos=item.get("pos", ""),
                deck=deck,
                source_title=source_title,
            )
            card_lv = item.get("level", "A2")

            card_obj: dict = {
                "id": make_card_id(en, jp_speech),
                "type": card_type,
                "level": card_lv,
                "deck": deck,
                "topics": card_topics,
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
            types_count[card_type] = types_count.get(card_type, 0) + 1
            levels_count[card_lv] = levels_count.get(card_lv, 0) + 1
            for t in card_topics:
                topics_count[t] = topics_count.get(t, 0) + 1

    # 為所有單字、片語、品牌術語、地名景點卡片 100% 附加上雙語短例句
    ex_attached = attach_examples_to_cards(all_cards)

    # 將「地名景點」與「品牌術語」排在主題清單最前面方便快速選取
    ordered_topics: list[dict] = []
    for pinned in ("地名景點", "品牌術語"):
        if pinned in topics_count:
            ordered_topics.append({"name": pinned, "count": topics_count[pinned]})
    for k, v in sorted(topics_count.items()):
        if k not in ("地名景點", "品牌術語"):
            ordered_topics.append({"name": k, "count": v})

    payload = {
        "version": 3,
        "generated_at": dt.datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S +0800"),
        "total": len(all_cards),
        "types": types_count,
        "levels": levels_count,
        "decks": ordered_topics,
        "example_attached_count": ex_attached,
        "mp3_count": mp3_card_count,
        "cards": all_cards,
    }

    output_path = repo_root / "cards.json"
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return output_path, payload


def main() -> None:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    output_path, payload = build_cards(repo_root)
    print(
        f"Generated {output_path} with {payload['total']} cards | "
        f"types={payload['types']} | examples_attached={payload['example_attached_count']}"
    )


if __name__ == "__main__":
    main()
