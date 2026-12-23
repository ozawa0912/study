#!/usr/bin/env python3
"""
批次抓取 YouTube 單支影片或整個播放清單的「目標外語（英文 en / 日文 ja）」字幕（0 AI 額度）。

功能特色：
1. 只抓目標外語（en、ja），嚴格避開所有中文翻譯字幕（zh-TW / zh-Hant / zh-Hans / zh）。
2. 優先抓人工上傳的 CC 字幕（writesubtitles），抓不到時才退而求其次抓 YouTube 自動產生字幕（writeautomaticsub）。
3. 自動跳過機制：若某支影片完全抓不到 en/ja 字幕（或受限／下架），絕不報錯中斷，
   直接跳過繼續抓下一支，並將標題與網址紀錄至 study/raw_subs/skipped_videos.txt。
4. 同步輸出乾淨純文字 [影片標題]_[lang].txt 與帶時間軸 [影片標題]_[lang].timed.json，
   可直接銜接 build_yt_lesson.py 自動組裝標準雙語 HTML 教材。

安裝依賴：pip install yt-dlp
使用範例：
  python study/tools/fetch_subs.py "https://www.youtube.com/playlist?list=..."
  python study/tools/fetch_subs.py "https://www.youtube.com/watch?v=..." --lang ja
"""

from __future__ import annotations

import argparse
import html
import json
import pathlib
import re
import sys
import tempfile

try:
    import yt_dlp
except ImportError:
    print("❌ 尚未安裝 yt-dlp，請先執行：pip install yt-dlp")
    sys.exit(1)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW_SUBS_DIR = REPO_ROOT / "raw_subs"
SKIPPED_FILE = RAW_SUBS_DIR / "skipped_videos.txt"

# 目標外語偏好順序（嚴格排除任何 zh* 中文字幕）
TARGET_LANG_CANDIDATES = {
    "ja": ["ja", "ja-JP", "ja-orig"],
    "en": ["en", "en-US", "en-GB", "en-CA", "en-AU", "en-orig"],
}


def sanitize_filename(title: str, max_len: int = 80) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", title).strip(" .")
    cleaned = re.sub(r"_+", "_", cleaned)
    return (cleaned[:max_len].rstrip(" ._")) or "untitled_video"


def is_chinese_lang(code: str) -> bool:
    c = code.lower()
    return c == "zh" or c.startswith("zh-") or c.startswith("zh_")


def pick_best_lang_code(available: dict, wanted_langs: list[str]) -> tuple[str, str] | None:
    """
    從可用字幕字典中選出最符合目標語言的代碼。
    回傳 (normalized_lang 'ja'|'en', actual_yt_lang_code)，絕不回傳中文代碼。
    """
    if not isinstance(available, dict):
        return None
    avail_keys = [k for k in available.keys() if not is_chinese_lang(k)]
    avail_lower = {k.lower(): k for k in avail_keys}

    for norm_lang in wanted_langs:
        for cand in TARGET_LANG_CANDIDATES.get(norm_lang, [norm_lang]):
            if cand.lower() in avail_lower:
                return norm_lang, avail_lower[cand.lower()]
        # 退一步比對前綴（如 en-xxx、ja-xxx）
        for k in avail_keys:
            if k.lower().startswith(f"{norm_lang}-"):
                return norm_lang, k
    return None


def parse_timestamp_to_sec(ts: str) -> float:
    ts = ts.strip().replace(",", ".")
    parts = ts.split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return float(parts[0])
    except ValueError:
        return 0.0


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
    t = re.sub(r"\s+", " ", t).strip()
    if re.fullmatch(r"[\s\-–—_.,!?;:。、！？・「」『』]+", t):
        return ""
    return t


def strip_repeated_phrase(text: str) -> str:
    """消除單句內部因 VTT 雙行滾動造成的『A A』完全重複片段。"""
    t = re.sub(r"\s+", " ", text).strip()
    # 檢查完全重複的後半段（支援英文帶空白與日文無空白）
    m = re.match(r"^(.{6,}?)\s*\1$", t)
    if m:
        return m.group(1).strip()
    # 檢查句尾長片段重複（例如 "...パーティーがあって、そう、もう沖縄に来パーティーがあって、そう、もう沖縄に来"）
    m2 = re.search(r"(.{8,}?)\s*\1$", t)
    if m2:
        return t[: m2.start(1) + len(m2.group(1))].strip()
    return t


def trim_overlap(prev_text: str, cur_text: str) -> str:
    """移除 cur_text 開頭與 prev_text 結尾重疊的滾動字幕片段。"""
    if not prev_text or not cur_text:
        return cur_text
    if cur_text == prev_text or cur_text in prev_text:
        return ""
    if cur_text.startswith(prev_text):
        return cur_text[len(prev_text) :].strip()
    max_ov = min(len(prev_text), len(cur_text))
    min_ov = 4 if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", cur_text) else 8
    for k in range(max_ov, min_ov - 1, -1):
        if prev_text.endswith(cur_text[:k]):
            return cur_text[k:].strip()
    return cur_text


def parse_vtt_or_srt(path: pathlib.Path) -> list[list]:
    """解析 VTT/SRT 字幕並徹底去除 YouTube 自動字幕的 10ms 過場塊與雙行滾動重複。"""
    raw = path.read_text(encoding="utf-8", errors="ignore")
    blocks = re.split(r"\r?\n\r?\n+", raw)
    cues: list[list] = []
    recent_lines: list[str] = []

    time_re = re.compile(
        r"(\d{1,2}:\d{2}:\d{2}[.,]\d{3}|\d{1,2}:\d{2}[.,]\d{3})\s*-->\s*"
        r"(\d{1,2}:\d{2}:\d{2}[.,]\d{3}|\d{1,2}:\d{2}[.,]\d{3})"
    )

    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        t_idx = -1
        m = None
        for idx, ln in enumerate(lines):
            m = time_re.search(ln)
            if m:
                t_idx = idx
                break
        if t_idx == -1 or m is None:
            continue

        start = round(parse_timestamp_to_sec(m.group(1)), 2)
        end = round(parse_timestamp_to_sec(m.group(2)), 2)
        # 過濾 YouTube 自動字幕常見的 0.01s 滾動殘影字幕塊
        if (end - start) < 0.08:
            continue

        cleaned_lines: list[str] = []
        for raw_ln in lines[t_idx + 1 :]:
            ln = re.sub(r"<[^>]+>", "", raw_ln)
            ln = html.unescape(ln)
            ln = strip_sound_tags(ln)
            ln = re.sub(r"\s+", " ", ln).strip()
            if not ln:
                continue
            # 跳過與剛才已輸出行完全重複或被包含的滾動舊行
            if any(ln == prev or (len(ln) >= 6 and ln in prev) for prev in recent_lines[-3:]):
                continue
            cleaned_lines.append(ln)

        if not cleaned_lines:
            continue

        is_cjk = bool(re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", cleaned_lines[0]))
        text = ("" if is_cjk else " ").join(cleaned_lines)
        text = strip_repeated_phrase(text)
        if cues:
            text = trim_overlap(cues[-1][2], text)
        text = strip_repeated_phrase(text)
        if not text:
            continue

        cues.append([start, end, text])
        recent_lines.extend(cleaned_lines)
        if len(recent_lines) > 10:
            recent_lines = recent_lines[-10:]

    return cues


def record_skipped(title: str, url: str, reason: str) -> None:
    RAW_SUBS_DIR.mkdir(parents=True, exist_ok=True)
    existing_urls: set[str] = set()
    if SKIPPED_FILE.is_file():
        for line in SKIPPED_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                existing_urls.add(parts[1].strip())
    if url in existing_urls:
        return
    with SKIPPED_FILE.open("a", encoding="utf-8") as f:
        f.write(f"{title}\t{url}\t{reason}\n")


def expand_playlist_or_video(url: str) -> list[dict]:
    """展開播放清單或單支影片，回傳 [{id, title, url}, ...]。"""
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "ignoreerrors": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        return []

    if "entries" in info and info["entries"] is not None:
        items = []
        for entry in info["entries"]:
            if not entry:
                continue
            vid = entry.get("id")
            vurl = entry.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
            if vurl and not vurl.startswith("http"):
                vurl = f"https://www.youtube.com/watch?v={vurl}"
            items.append(
                {
                    "id": vid or "",
                    "title": entry.get("title") or vid or "未知標題",
                    "url": vurl,
                }
            )
        return items

    vid = info.get("id") or ""
    vurl = info.get("webpage_url") or url
    return [{"id": vid, "title": info.get("title") or vid or "未知標題", "url": vurl}]


def fetch_single_video(entry: dict, wanted_langs: list[str]) -> bool:
    """抓取單支影片字幕（優先人工 CC，次選自動字幕，失敗則自動跳過並寫入 skipped_videos.txt）。"""
    url = entry["url"]
    fallback_title = entry["title"]

    # 第一步：僅查詢影片 metadata 與可用字幕清單（不下載）
    probe_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": False,
    }
    try:
        with yt_dlp.YoutubeDL(probe_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        print(f"⏭️  [跳過] {fallback_title}（無法存取影片：{exc}）")
        record_skipped(fallback_title, url, f"無法存取影片: {exc}")
        return False

    if not info:
        print(f"⏭️  [跳過] {fallback_title}（無法取得影片資訊）")
        record_skipped(fallback_title, url, "無法取得影片資訊")
        return False

    title = info.get("title") or fallback_title
    channel = info.get("uploader") or info.get("channel") or ""
    video_id = info.get("id") or entry.get("id") or ""
    webpage_url = info.get("webpage_url") or url

    # 第二步：優先檢查「人工上傳 CC 字幕 (subtitles)」，找不到才退而求其次找「自動字幕 (automatic_captions)」
    manual_match = pick_best_lang_code(info.get("subtitles") or {}, wanted_langs)
    use_auto = False
    if manual_match:
        norm_lang, actual_code = manual_match
        sub_source = "manual_cc"
    else:
        auto_match = pick_best_lang_code(info.get("automatic_captions") or {}, wanted_langs)
        if not auto_match:
            print(f"⏭️  [跳過] {title}（完全無 {'/'.join(wanted_langs)} 字幕，已紀錄至 skipped_videos.txt）")
            record_skipped(title, webpage_url, f"無 {'/'.join(wanted_langs)} 字幕")
            return False
        norm_lang, actual_code = auto_match
        use_auto = True
        sub_source = "auto_cc"

    # 第三步：僅下載該選定語言的字幕到暫存資料夾
    RAW_SUBS_DIR.mkdir(parents=True, exist_ok=True)
    safe_title = sanitize_filename(title)

    with tempfile.TemporaryDirectory(prefix="yt_sub_") as tmpdir:
        tmp_path = pathlib.Path(tmpdir)
        dl_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "writesubtitles": not use_auto,
            "writeautomaticsub": use_auto,
            "subtitleslangs": [actual_code],
            "subtitlesformat": "vtt/srt/best",
            "outtmpl": str(tmp_path / "sub.%(ext)s"),
        }
        try:
            with yt_dlp.YoutubeDL(dl_opts) as ydl:
                ydl.download([webpage_url])
        except Exception as exc:
            print(f"⏭️  [跳過] {title}（字幕下載失敗：{exc}）")
            record_skipped(title, webpage_url, f"字幕下載失敗: {exc}")
            return False

        sub_files = list(tmp_path.glob("*.vtt")) + list(tmp_path.glob("*.srt"))
        if not sub_files:
            print(f"⏭️  [跳過] {title}（未產出字幕檔，已紀錄至 skipped_videos.txt）")
            record_skipped(title, webpage_url, "未產出字幕檔")
            return False

        cues = parse_vtt_or_srt(sub_files[0])
        if not cues:
            print(f"⏭️  [跳過] {title}（字幕內容為空，已紀錄至 skipped_videos.txt）")
            record_skipped(title, webpage_url, "字幕內容為空")
            return False

    # 第四步：輸出純文字 .txt 與帶時間軸 .timed.json 至 raw_subs/
    txt_path = RAW_SUBS_DIR / f"{safe_title}_{norm_lang}.txt"
    timed_path = RAW_SUBS_DIR / f"{safe_title}_{norm_lang}.timed.json"

    plain_lines = [c[2] for c in cues]
    txt_path.write_text("\n".join(plain_lines) + "\n", encoding="utf-8")

    timed_payload = {
        "video_id": video_id,
        "title": title,
        "channel": channel,
        "url": webpage_url,
        "lang": norm_lang,
        "yt_lang_code": actual_code,
        "source": sub_source,
        "cue_count": len(cues),
        "cues": cues,
    }
    timed_path.write_text(
        json.dumps(timed_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    tag = "人工 CC" if sub_source == "manual_cc" else "自動字幕"
    print(f"✅  [{tag} · {norm_lang}] {title} -> {txt_path.name} ({len(cues)} 句)")
    return True


def run_fetch(url: str, lang_mode: str = "both") -> tuple[int, int]:
    wanted = ["en", "ja"] if lang_mode == "both" else [lang_mode]
    print(f"🔎 正在解析網址：{url}（目標語言：{', '.join(wanted)}，排除中文）")
    entries = expand_playlist_or_video(url)
    if not entries:
        print("⚠️ 找不到任何影片，請確認網址是否正確。")
        return 0, 0

    print(f"📋 共偵測到 {len(entries)} 支影片，開始批次抓取字幕…\n")
    ok_count = 0
    skip_count = 0
    for idx, entry in enumerate(entries, start=1):
        print(f"[{idx}/{len(entries)}] 處理中：{entry['title']}")
        if fetch_single_video(entry, wanted):
            ok_count += 1
        else:
            skip_count += 1

    print(f"\n🏁 抓取完成！成功：{ok_count} 支 ｜ 跳過：{skip_count} 支")
    print(f"📁 字幕存檔資料夾：{RAW_SUBS_DIR}")
    if skip_count > 0:
        print(f"📝 已跳過清單：{SKIPPED_FILE}（可用 transcribe_fallback.py 本機離線轉錄）")
    return ok_count, skip_count


def main() -> None:
    parser = argparse.ArgumentParser(description="批次抓取 YouTube 目標外語（en/ja）字幕（0 AI 額度）")
    parser.add_argument("url", nargs="?", help="YouTube 影片或播放清單網址")
    parser.add_argument(
        "--lang",
        choices=["both", "en", "ja"],
        default="both",
        help="目標外語（預設 both：優先抓取 en 或 ja，嚴格排除中文）",
    )
    args = parser.parse_args()

    url = args.url
    if not url:
        url = input("請貼上 YouTube 影片或播放清單網址：").strip()
    if not url:
        print("未輸入網址，已結束。")
        sys.exit(0)

    run_fetch(url, args.lang)


if __name__ == "__main__":
    main()
