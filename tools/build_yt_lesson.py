#!/usr/bin/env python3
"""
以鎖定的標準母版 study/tools/template.html（提取自已驗證正常運作的舊版高規教材）
將精簡 JSON ＋ .timed.json 自動組裝成完整雙語 YouTube HTML 教材（0 AI 額度）。

功能 100% 繼承母版並鎖定：
- 16:9 滿版原生 <iframe> 播放器 ＋ 預設超寬半螢幕（pane-half）
- 可拖曳雙語畫面字幕 ＋ 高度滑桿 ＋ A-/A+ ＋ 畫面語種切換 ＋ 全螢幕保留字幕
- 語速控制（0.75× / 0.85× / 1.0× / 1.25×）＋ 鍵盤快捷鍵（←/→/R/Esc）
- 全片互動同步字幕：每句皆附「🔁 單句鎖定循環（loopCueIdx 不亂跳）」＋「🔊 TTS 朗讀發音」＋語種切換鍵
- 單字／片語／例句 100% 附獨立英日雙語發音鍵（tts-engine.js）
- 頂部自動標示「🗓️ 製作：YYYY-MM-DD HH:mm」（台北時間）
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import html
import json
import pathlib
import re
import subprocess
import sys
import urllib.parse
import urllib.request

TOOLS_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
TEMPLATE_PATH = TOOLS_DIR / "template.html"
TZ_TAIPEI = dt.timezone(dt.timedelta(hours=8))


SOUND_TAG_RE = re.compile(
    r"(?:\[\s*(?:"
    r"music(?:\s+playing)?|bg\s*music|background\s+music|singing|song|instr(?:umental)?|"
    r"applause(?:\s+and\s+cheering)?|cheering|laughter|laughing|chuckles?|giggles?|snickers?|"
    r"sighs?|groans?|gasp(?:s|ing)?|coughs?|sneez(?:es|ing)|clears?\s+throat|yawn(?:s|ing)|"
    r"scream(?:s|ing)|crying|sobbing|silence|inaudible|unintelligible|crosstalk|"
    r"sound\s+effects?|sfx|beep(?:ing)?|bell|chime|ding|buzz|static|tape\s+sounds?|camera\s+click|"
    r"音楽|拍手|笑|笑い|笑い声|歓声|BGM|効果音|無音|咳|ため息|せき|音楽が流れる|音樂|掌聲|音效"
    r")\s*\]"
    r"|\(\s*(?:"
    r"music(?:\s+playing)?|bg\s*music|background\s+music|singing|song|instr(?:umental)?|"
    r"applause(?:\s+and\s+cheering)?|cheering|laughter|laughing|chuckles?|giggles?|snickers?|"
    r"sighs?|groans?|gasp(?:s|ing)?|coughs?|sneez(?:es|ing)|clears?\s+throat|yawn(?:s|ing)|"
    r"scream(?:s|ing)|crying|sobbing|silence|inaudible|unintelligible|crosstalk|"
    r"sound\s+effects?|sfx|beep(?:ing)?|bell|chime|ding|buzz|static|tape\s+sounds?|camera\s+click|"
    r"音楽|拍手|笑|笑い|笑い声|歓声|BGM|効果音|無音|咳|ため息|せき|音楽が流れる|音樂|掌聲|音效"
    r")\s*\)"
    r"|♪+)",
    re.IGNORECASE,
)


def strip_sound_tags(text: str) -> str:
    """移除字幕中的 (music)、[Music]、(laughter)、[音楽]、[拍手]、♪ 等非語音標示。"""
    t = SOUND_TAG_RE.sub("", text)
    t = re.sub(r"\[\s*[^\]]*?(?:music|song|singing|applause|cheering|laughter|laugh|giggle|chuckle|sigh|bell|chime|sfx|sound|audio|inaudible|beep|buzz|click|piano|guitar|beat|ambient|background)[^\]]*?\]", " ", t, flags=re.I)
    t = re.sub(r"\(\s*[^)]*?(?:music|song|singing|applause|cheering|laughter|laugh|giggle|chuckle|sigh|bell|chime|sfx|sound|audio|inaudible|beep|buzz|click|piano|guitar|beat|ambient|background)[^)]*?\)", " ", t, flags=re.I)
    t = re.sub(r"(?:>>+|<<+)", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t or not re.search(r"[A-Za-z0-9\u3040-\u30ff\u4e00-\u9fff]", t):
        return ""
    return t


def dedup_auto_cues(raw_cues: list[list]) -> list[list]:
    """二次淨化 YouTube 自動字幕的 0.01s 殘影、音效標示與雙行滾動重複（即使讀入舊 .timed.json 也能徹底去重）。"""
    cleaned: list[list] = []
    for cue in raw_cues:
        s, e = float(cue[0]), float(cue[1])
        txt = strip_sound_tags(re.sub(r"\s+", " ", str(cue[2])).strip())
        if not txt or (e - s) < 0.08:
            continue

        # 1. 消除單句內 "A A" 或句尾重複片段
        m_full = re.match(r"^(.{6,}?)\s*\1$", txt)
        if m_full:
            txt = m_full.group(1).strip()
        m_tail = re.search(r"(.{8,}?)\s*\1$", txt)
        if m_tail:
            txt = txt[: m_tail.start(1) + len(m_tail.group(1))].strip()

        # 2. 與上一句比對移除完全包含或頭尾重疊
        if cleaned:
            prev = cleaned[-1][2]
            if txt == prev or (len(txt) >= 6 and txt in prev):
                continue
            if txt.startswith(prev):
                txt = txt[len(prev) :].strip()
            else:
                max_ov = min(len(prev), len(txt))
                min_ov = 4 if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", txt) else 8
                for k in range(max_ov, min_ov - 1, -1):
                    if prev.endswith(txt[:k]):
                        txt = txt[k:].strip()
                        break

        if not txt:
            continue
        cleaned.append([round(s, 2), round(e, 2), txt])
    return cleaned


_ABBREV_RE = re.compile(r"^(?:Mr|Mrs|Ms|Dr|Prof|St|Jr|Sr|vs|etc|e\.g|i\.e|U\.S|U\.K|No|Fig|Jan|Feb|Mar|Apr|Aug|Sep|Sept|Oct|Nov|Dec)\.$", re.I)
_CLAUSE_CONJ_RE = re.compile(
    r"^(?:and|but|so|or|because|although|though|while|when|where|which|that|however|therefore|meanwhile|instead|unless|until|since|before|after|if)$",
    re.I,
)


def _split_long_sentence_en(words: list[tuple[float, float, str]], max_chars: int = 115, min_chars: int = 32) -> list[list[tuple[float, float, str]]]:
    """若單句過長，優先在句中逗號／分號／破折號處切分，次之在連接詞前切分，絕不隨意切斷詞組。"""
    text = " ".join(w[2] for w in words).strip()
    if len(text) <= max_chars or len(words) < 6:
        return [words]

    # 計算每個詞尾累積字元數，尋找最靠近中點的天然斷句點
    total = len(text)
    mid = total / 2.0
    cum = 0
    best_idx = None
    best_score = float("inf")

    for i in range(len(words) - 1):
        w = words[i][2]
        next_w = words[i + 1][2]
        cum += len(w) + (1 if i > 0 else 0)
        if cum < min_chars or (total - cum) < min_chars:
            continue
        dist = abs(cum - mid)
        # 優先級：標點（, ; : —） > 連接詞前
        if re.search(r"[,;:—–]$", w):
            score = dist * 0.45
        elif _CLAUSE_CONJ_RE.match(re.sub(r"[^\w']", "", next_w)):
            score = dist * 0.85
        else:
            continue
        if score < best_score:
            best_score = score
            best_idx = i + 1

    if best_idx is None:
        # 備援：若完全沒有逗號或連接詞，於最接近中點的詞界切分
        cum = 0
        for i in range(len(words) - 1):
            cum += len(words[i][2]) + (1 if i > 0 else 0)
            if cum >= min_chars and (total - cum) >= min_chars:
                dist = abs(cum - mid)
                if dist < best_score:
                    best_score = dist
                    best_idx = i + 1

    if best_idx is None or best_idx <= 0 or best_idx >= len(words):
        return [words]

    return (
        _split_long_sentence_en(words[:best_idx], max_chars=max_chars, min_chars=min_chars)
        + _split_long_sentence_en(words[best_idx:], max_chars=max_chars, min_chars=min_chars)
    )


def _split_long_sentence_ja(text: str, s: float, e: float, max_chars: int = 48) -> list[list]:
    """若日文單句過長，優先在讀點（、）處切分並按字數比例內插時間戳。"""
    if len(text) <= max_chars:
        return [[round(s, 2), round(e, 2), text]]
    parts = [p.strip() for p in re.split(r"(?<=、)", text) if p.strip()]
    if len(parts) <= 1:
        return [[round(s, 2), round(e, 2), text]]
    chunks: list[str] = []
    cur = ""
    for p in parts:
        if cur and len(cur) + len(p) > max_chars:
            chunks.append(cur)
            cur = p
        else:
            cur += p
    if cur:
        chunks.append(cur)
    total_len = max(1, sum(len(c) for c in chunks))
    dur = max(0.4, e - s)
    out: list[list] = []
    t = s
    for c in chunks:
        d = dur * (len(c) / total_len)
        out.append([round(t, 2), round(t + d, 2), c])
        t += d
    return out


def merge_short_cues(raw_cues: list[list], max_chars: int = 115, max_dur: float = 12.0) -> list[list]:
    """將 YouTube 自動字幕依「完整句子」重新斷句並保留精準時間軸；過長句子才於逗號／連接詞處切分。"""
    if not raw_cues:
        return []
    raw_cues = dedup_auto_cues(raw_cues)
    if not raw_cues:
        return []

    sample_text = " ".join(str(c[2]) for c in raw_cues[:20])
    is_cjk = bool(re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", sample_text))

    if is_cjk:
        # 日文／中文：依句號（。？！）合併為完整句，避免切在半句
        merged: list[list] = []
        cur_s, cur_e, cur_txt = float(raw_cues[0][0]), float(raw_cues[0][1]), str(raw_cues[0][2]).strip()
        for cue in raw_cues[1:]:
            s, e, t = float(cue[0]), float(cue[1]), str(cue[2]).strip()
            if not t:
                continue
            ends_sent = bool(re.search(r"[。？！?!]$", cur_txt))
            gap_big = (s - cur_e) > 2.0
            too_long = (len(cur_txt) + len(t) > 58) or ((e - cur_s) > max_dur)
            if ends_sent or gap_big or too_long:
                merged.extend(_split_long_sentence_ja(cur_txt, cur_s, cur_e, max_chars=48))
                cur_s, cur_e, cur_txt = s, e, t
            else:
                cur_e = max(cur_e, e)
                cur_txt = f"{cur_txt}{t}".strip()
        if cur_txt:
            merged.extend(_split_long_sentence_ja(cur_txt, cur_s, cur_e, max_chars=48))
        return merged

    # 英文：建立「單詞 → 比例時間戳」串流，先切出完整句子，再僅針對過長句於逗號／連接詞處切分
    word_stream: list[tuple[float, float, str]] = []
    for cue in raw_cues:
        cs, ce = float(cue[0]), float(cue[1])
        words = str(cue[2]).split()
        if not words:
            continue
        dur = max(0.25, ce - cs)
        total_w = max(1, sum(len(w) for w in words))
        t = cs
        for w in words:
            wd = dur * (len(w) / total_w)
            word_stream.append((t, t + wd, w))
            t += wd

    sentences: list[list[tuple[float, float, str]]] = []
    buf: list[tuple[float, float, str]] = []
    for idx, tok in enumerate(word_stream):
        ts, te, w = tok
        if buf and (ts - buf[-1][1]) > 2.2:
            sentences.append(buf)
            buf = []
        buf.append(tok)
        is_end = bool(re.search(r"[.?!][\"')\]]*$", w))
        if is_end and not _ABBREV_RE.search(w):
            # 若下一個字是小寫開頭且很短，通常是縮寫或數字誤判，不硬切
            nxt = word_stream[idx + 1][2] if idx + 1 < len(word_stream) else ""
            if not (nxt and nxt[0].islower() and len(w) <= 3):
                sentences.append(buf)
                buf = []
    if buf:
        sentences.append(buf)

    final_groups: list[list[tuple[float, float, str]]] = []
    for sent in sentences:
        # 過短的獨立感嘆／單詞若與上一句間隔很近且合併不超長，併回上一句避免碎片
        sent_txt = " ".join(x[2] for x in sent).strip()
        if (
            final_groups
            and len(sent_txt) < 16
            and (sent[0][0] - final_groups[-1][-1][1]) < 0.8
            and (len(" ".join(x[2] for x in final_groups[-1])) + len(sent_txt) + 1) <= max_chars
        ):
            final_groups[-1].extend(sent)
        else:
            final_groups.extend(_split_long_sentence_en(sent, max_chars=max_chars, min_chars=30))

    out: list[list] = []
    for grp in final_groups:
        txt = re.sub(r"\s+", " ", " ".join(x[2] for x in grp)).strip()
        if not txt:
            continue
        st = round(max(0.0, grp[0][0]), 2)
        en = round(max(st + 0.5, grp[-1][1]), 2)
        if out and st < out[-1][1]:
            st = out[-1][1]
            en = max(en, round(st + 0.4, 2))
        out.append([st, en, txt])
    return out


def translate_cues_to_zh_tw(cues: list[list], src_lang: str) -> list[str]:
    """使用免費公開端點併發批次翻譯為繁體中文（優先 dict-chrome-ex，fallback gtx，含重試退避）。"""
    import time
    src = "ja" if src_lang.startswith("ja") else "en"
    results: list[str] = [""] * len(cues)

    def _dict_chrome(text: str) -> str:
        qs = urllib.parse.urlencode({"client": "dict-chrome-ex", "sl": src, "tl": "zh-TW", "q": text})
        url = f"https://clients5.google.com/translate_a/t?{qs}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, str):
                return first.strip()
            if isinstance(first, list) and first:
                return str(first[0]).strip()
        return ""

    def _gtx(text: str) -> str:
        qs = urllib.parse.urlencode({"client": "gtx", "sl": src, "tl": "zh-TW", "dt": "t", "q": text})
        url = f"https://translate.googleapis.com/translate_a/single?{qs}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0]).strip()

    def translate_text(text: str) -> str:
        last_err: Exception | None = None
        for attempt in range(4):
            try:
                res = _dict_chrome(text)
                if res:
                    return res
            except Exception as e:
                last_err = e
                time.sleep((2.0 if "429" in str(e) else 0.5) * (attempt + 1))
            try:
                res = _gtx(text)
                if res:
                    return res
            except Exception as e:
                last_err = e
        if last_err:
            raise last_err
        return ""

    batches: list[list[tuple[int, str]]] = []
    cur_batch: list[tuple[int, str]] = []
    char_sum = 0
    for idx, cue in enumerate(cues):
        txt = str(cue[2]).replace("\n", " ").strip()
        if not txt:
            continue
        if len(cur_batch) >= 15 or (char_sum + len(txt) > 1400):
            batches.append(cur_batch)
            cur_batch = []
            char_sum = 0
        cur_batch.append((idx, txt))
        char_sum += len(txt) + 6
    if cur_batch:
        batches.append(cur_batch)

    def process_batch(batch: list[tuple[int, str]]) -> list[tuple[int, str]]:
        joined = "\n".join(f"[{i}] {t}" for i, (_, t) in enumerate(batch))
        try:
            zh_all = translate_text(joined)
            parsed: dict[int, str] = {}
            for line in zh_all.splitlines():
                m = re.match(r"^\s*[\[【（(](\d+)[\]】）)]\s*(.+)$", line.strip())
                if m:
                    parsed[int(m.group(1))] = m.group(2).strip()
            if len(parsed) == len(batch):
                return [(orig_idx, parsed[i]) for i, (orig_idx, _) in enumerate(batch)]
        except Exception:
            pass
        out: list[tuple[int, str]] = []
        for orig_idx, txt in batch:
            try:
                out.append((orig_idx, translate_text(txt)))
            except Exception:
                out.append((orig_idx, ""))
        return out

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        for batch_res in ex.map(process_batch, batches):
            for orig_idx, zh in batch_res:
                results[orig_idx] = zh

    return results


def render_from_template(spec: dict, timed_data: dict | None, auto_zh: bool = False, reuse_subs: list | None = None) -> str:
    if not TEMPLATE_PATH.is_file():
        raise FileNotFoundError(f"找不到標準母版：{TEMPLATE_PATH}")
    tpl = TEMPLATE_PATH.read_text(encoding="utf-8")

    video_id = spec.get("video_id") or (timed_data or {}).get("video_id") or ""
    lang = (spec.get("lang") or (timed_data or {}).get("lang") or "en").lower()
    is_jp = lang.startswith("ja")
    en_only = bool(spec.get("en_only"))

    title = spec.get("title") or (timed_data or {}).get("title") or "雙語影音教材"
    toolbar_title = re.sub(r"（[^）]*）$", "", title).strip()
    heading = spec.get("heading") or (timed_data or {}).get("title") or title
    channel = spec.get("channel") or (timed_data or {}).get("channel") or ""
    desc = spec.get("desc") or ""
    created_at = spec.get("created_at") or dt.datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d %H:%M")
    cache_ver = dt.datetime.now(TZ_TAIPEI).strftime("%Y%m%d%H%M")

    chapters = spec.get("chapters") or []
    vocab = spec.get("vocab") or []
    phrases = spec.get("phrases") or []
    sents = spec.get("sents") or []
    tips = spec.get("tips") or []

    # 組合或沿用已翻譯的全片同步字幕
    if reuse_subs:
        subs = reuse_subs
    else:
        sub_zh_map = spec.get("sub_zh") or {}
        raw_cues = spec.get("subs") or (timed_data or {}).get("cues") or []
        if raw_cues and len(raw_cues[0]) < 5:
            raw_cues = merge_short_cues(raw_cues)
        auto_zh_list: list[str] = []
        if auto_zh and raw_cues and not sub_zh_map:
            print(f"🌐 正在自動翻譯 {len(raw_cues)} 句繁體中文字幕（{lang} -> zh-TW，0 AI 額度）…")
            auto_zh_list = translate_cues_to_zh_tw(raw_cues, lang)
        subs = []
        half_idx = max(1, len(raw_cues) // 2)
        for idx, cue in enumerate(raw_cues):
            if len(cue) >= 5:
                subs.append(cue)
            elif len(cue) >= 3:
                part = "P1" if idx < half_idx else "P2"
                zh_line = sub_zh_map.get(str(idx), "") or (auto_zh_list[idx] if idx < len(auto_zh_list) else "")
                subs.append([cue[0], cue[1], cue[2], part, zh_line])

    # 自動補齊 sents[i][4]（中文翻譯）：若 spec 留空則從對應 SUBS 帶入，並清掉重複樣板提示
    if sents and subs:
        def _clean_m(t: str) -> str:
            return re.sub(r"\s+", " ", re.sub(r">>\s*", "", str(t or ""))).strip()
        for s in sents:
            if not isinstance(s, list) or len(s) < 5:
                continue
            if not str(s[4]).strip():
                orig_raw = str(s[2] or "").strip()
                orig_c = _clean_m(orig_raw).lower()
                ts = s[8] if len(s) > 8 and s[8] is not None else None
                zh_found = ""
                for c in subs:
                    if len(c) >= 5 and str(c[2]).strip() == orig_raw and str(c[4]).strip():
                        zh_found = _clean_m(c[4]); break
                if not zh_found:
                    for c in subs:
                        if len(c) >= 5 and str(c[4]).strip():
                            cc = _clean_m(c[2]).lower()
                            if cc == orig_c or (len(orig_c) >= 15 and (orig_c in cc or cc in orig_c)):
                                zh_found = _clean_m(c[4]); break
                if not zh_found and ts is not None:
                    best = min((c for c in subs if len(c) >= 5 and str(c[4]).strip()), key=lambda c: abs(float(c[0]) - float(ts)), default=None)
                    if best and abs(float(best[0]) - float(ts)) <= 8.0:
                        zh_found = _clean_m(best[4])
                if zh_found:
                    s[4] = zh_found
            if ">>" in str(s[2]):
                s[2] = _clean_m(s[2])
            if len(s) >= 6:
                note = str(s[5]).strip()
                if note == "點擊時間戳即可跳轉至影片原聲跟讀。" or note.startswith(("純假名讀音", "純假名：", "純假名:")):
                    s[5] = ""

    lang_short = "日" if is_jp else "英"
    lang_full = "日文" if is_jp else "英文"
    tts_code = "ja-JP" if is_jp else "en-US"
    level_badge = "EN A1–C1" if en_only else ("JP N5–N4 × EN A1–A2" if is_jp else "EN A1–B1 × JP N5–N3")

    replacements = {
        "{{TITLE}}": html.escape(title),
        "{{TOOLBAR_TITLE}}": html.escape(toolbar_title),
        "{{LEVEL_BADGE}}": html.escape(level_badge),
        "{{CREATED_AT}}": html.escape(created_at),
        "{{CACHE_VER}}": cache_ver,
        "{{VIDEO_ID}}": html.escape(video_id),
        "{{HEADING}}": html.escape(heading),
        "{{CHANNEL}}": html.escape(channel),
        "{{DESC}}": html.escape(desc),
        "{{LANG_SHORT}}": lang_short,
        "{{LANG_FULL}}": lang_full,
        "{{TTS_CODE}}": tts_code,
        "{{SUB_COUNT}}": str(len(subs)),
        "{{IS_JP_VIDEO}}": "true" if is_jp else "false",
        "{{EN_ONLY}}": "true" if en_only else "false",
        "{{CHAPTERS_JSON}}": json.dumps(chapters, ensure_ascii=False),
        "{{VOCAB_JSON}}": json.dumps(vocab, ensure_ascii=False),
        "{{PHRASES_JSON}}": json.dumps(phrases, ensure_ascii=False),
        "{{SENTS_JSON}}": json.dumps(sents, ensure_ascii=False),
        "{{TIPS_JSON}}": json.dumps(tips, ensure_ascii=False),
        "{{SUBS_JSON}}": json.dumps(subs, ensure_ascii=False, separators=(",", ":")),
    }
    for k, v in replacements.items():
        tpl = tpl.replace(k, v)
    return tpl


def main() -> None:
    parser = argparse.ArgumentParser(description="套用鎖定標準母版 template.html 自動組裝雙語 YouTube HTML 教材")
    parser.add_argument("spec_json", help="AI 產出的精簡 JSON 檔路徑")
    parser.add_argument("--timed", help="fetch_subs.py / transcribe_fallback.py 產出的 .timed.json 路徑")
    parser.add_argument("--auto-zh", action="store_true", help="免費自動翻譯全片繁體中文字幕（0 AI 額度）")
    parser.add_argument("--reuse-existing-subs", action="store_true", help="若目標 HTML 已存在已翻譯 SUBS，直接沿用以秒速重建")
    parser.add_argument("--auto-sync", action="store_true", help="組裝完成後自動更新 rss.xml 與 cards.json")
    args = parser.parse_args()

    spec = json.loads(pathlib.Path(args.spec_json).read_text(encoding="utf-8"))
    timed = json.loads(pathlib.Path(args.timed).read_text(encoding="utf-8")) if args.timed else None

    lang = (spec.get("lang") or (timed or {}).get("lang") or "en").lower()
    out_dir = REPO_ROOT / (spec.get("out_dir") or ("youtube_JP" if lang.startswith("ja") else "youtube_EN"))
    out_dir.mkdir(parents=True, exist_ok=True)

    filename = spec.get("filename") or f"{spec.get('video_id', 'lesson')}.html"
    if not filename.endswith(".html"):
        filename += ".html"
    out_path = out_dir / filename

    reuse_subs = None
    if args.reuse_existing_subs and out_path.is_file():
        old_html = out_path.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"const SUBS = (\[.*?\]);", old_html)
        if m:
            try:
                parsed = json.loads(m.group(1))
                if parsed and len(parsed[0]) >= 5 and any(c[4] for c in parsed[:10]):
                    reuse_subs = parsed
            except Exception:
                pass

    out_path.write_text(
        render_from_template(spec, timed, auto_zh=args.auto_zh, reuse_subs=reuse_subs),
        encoding="utf-8",
    )
    print(f"✅ 已套用標準母版 template.html 重建：{out_path}")

    if args.auto_sync:
        subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "generate_rss.py")], check=True)
        print("🔄 已同步更新 rss.xml！（不再自動同步舊綜合閃卡 cards.json）")


if __name__ == "__main__":
    main()
