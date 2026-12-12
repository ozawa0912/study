#!/usr/bin/env python3
"""
完全本機離線執行的 YouTube 語音轉錄備援腳本（0 AI 額度、不呼叫任何付費 API）。

適用情境：
  當某支 YouTube 影片沒有 CC 字幕而被 fetch_subs.py 紀錄到 skipped_videos.txt 時，
  使用本腳本透過 yt-dlp 僅下載純音訊暫存檔，再以本機 faster-whisper（small 模型）
  轉錄為純文字 [影片標題]_ja.txt（或 _en.txt）與帶時間軸 .timed.json 存入 study/raw_subs/，
  轉錄完成後自動刪除暫存音訊檔。

安裝依賴：pip install yt-dlp faster-whisper
使用範例：
  # 互動模式（可貼單支網址，或輸入 skipped 自動讀取 skipped_videos.txt）
  python study/tools/transcribe_fallback.py

  # 自動批次轉錄 skipped_videos.txt 內全部影片（指定日文或英文）
  python study/tools/transcribe_fallback.py --from-skipped --lang ja
  python study/tools/transcribe_fallback.py "https://www.youtube.com/watch?v=..." --lang en
"""

from __future__ import annotations

import argparse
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

try:
    import av as _av
    _orig_av_open = _av.open
    def _compat_av_open(*args, **kwargs):
        kwargs.pop("metadata_errors", None)
        return _orig_av_open(*args, **kwargs)
    _av.open = _compat_av_open
except Exception:
    pass

try:
    from faster_whisper import WhisperModel
except ImportError:
    print("❌ 尚未安裝 faster-whisper，請先執行：pip install faster-whisper")
    sys.exit(1)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW_SUBS_DIR = REPO_ROOT / "raw_subs"
SKIPPED_FILE = RAW_SUBS_DIR / "skipped_videos.txt"


def sanitize_filename(title: str, max_len: int = 80) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", title).strip(" .")
    cleaned = re.sub(r"_+", "_", cleaned)
    return (cleaned[:max_len].rstrip(" ._")) or "untitled_video"


def load_whisper_model(model_size: str = "small") -> WhisperModel:
    """載入本機 faster-whisper small 模型（優先嘗試 GPU，無 GPU 自動安全退回 CPU int8）。"""
    print(f"🧠 正在載入本機 faster-whisper ({model_size}) 模型（首次執行會自動下載模型至本機快取）…")
    try:
        return WhisperModel(model_size, device="cuda", compute_type="float16")
    except Exception:
        return WhisperModel(model_size, device="cpu", compute_type="int8")


def read_skipped_entries() -> list[tuple[str, str, str]]:
    if not SKIPPED_FILE.is_file():
        return []
    entries: list[tuple[str, str, str]] = []
    for line in SKIPPED_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) >= 2:
            title = parts[0].strip()
            url = parts[1].strip()
            reason = parts[2].strip() if len(parts) >= 3 else ""
            entries.append((title, url, reason))
        elif line.startswith("http"):
            entries.append(("未知標題", line, ""))
    return entries


def remove_from_skipped(done_urls: set[str]) -> None:
    if not done_urls or not SKIPPED_FILE.is_file():
        return
    remaining = []
    for line in SKIPPED_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split("\t")
        url = parts[1].strip() if len(parts) >= 2 else line.strip()
        if url not in done_urls:
            remaining.append(line)
    if remaining:
        SKIPPED_FILE.write_text("\n".join(remaining) + "\n", encoding="utf-8")
    else:
        SKIPPED_FILE.unlink(missing_ok=True)


def transcribe_url(url: str, lang: str, model: WhisperModel) -> bool:
    """僅下載純音訊暫存檔 -> faster-whisper 轉錄 -> 存至 raw_subs/ -> 自動刪除暫存音訊檔。"""
    RAW_SUBS_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="yt_audio_tmp_") as tmpdir:
        tmp_path = pathlib.Path(tmpdir)
        out_tmpl = str(tmp_path / "audio.%(ext)s")
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestaudio/best",
            "outtmpl": out_tmpl,
            "noplaylist": True,
        }

        print(f"⬇️  正在下載純音訊暫存檔：{url}")
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception as exc:
            print(f"❌ 音訊下載失敗，略過：{exc}")
            return False

        if not info:
            print("❌ 無法取得影片資訊，略過。")
            return False

        title = info.get("title") or info.get("id") or "untitled_video"
        channel = info.get("uploader") or info.get("channel") or ""
        video_id = info.get("id") or ""
        webpage_url = info.get("webpage_url") or url

        audio_files = [p for p in tmp_path.iterdir() if p.is_file()]
        if not audio_files:
            print("❌ 找不到下載的暫存音訊檔，略過。")
            return False
        audio_file = audio_files[0]

        print(f"🎙️  本機轉錄中（{lang} · small 模型）：{title} …")
        try:
            segments, _ = model.transcribe(
                str(audio_file),
                language=lang,
                vad_filter=True,
                beam_size=5,
            )
            cues: list[list] = []
            for seg in segments:
                txt = re.sub(r"\s+", " ", (seg.text or "")).strip()
                if txt:
                    cues.append([round(float(seg.start), 2), round(float(seg.end), 2), txt])
        except Exception as exc:
            print(f"❌ 轉錄失敗：{exc}")
            return False
        # 離開 with 區塊時 TemporaryDirectory 會自動徹底刪除暫存音訊檔

    if not cues:
        print(f"⚠️  轉錄結果為空：{title}")
        return False

    safe_title = sanitize_filename(title)
    txt_path = RAW_SUBS_DIR / f"{safe_title}_{lang}.txt"
    timed_path = RAW_SUBS_DIR / f"{safe_title}_{lang}.timed.json"

    txt_path.write_text("\n".join(c[2] for c in cues) + "\n", encoding="utf-8")
    timed_payload = {
        "video_id": video_id,
        "title": title,
        "channel": channel,
        "url": webpage_url,
        "lang": lang,
        "source": "faster_whisper_small",
        "cue_count": len(cues),
        "cues": cues,
    }
    timed_path.write_text(
        json.dumps(timed_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"✅  完成並已自動刪除暫存音訊：{txt_path.name} ({len(cues)} 句)")
    return True


def run_fallback(urls: list[str], lang: str, model_size: str = "small", clean_skipped: bool = False) -> tuple[int, int]:
    if not urls:
        print("⚠️ 沒有可轉錄的影片網址。")
        return 0, 0

    model = load_whisper_model(model_size)
    ok_urls: set[str] = set()
    fail_cnt = 0

    for idx, url in enumerate(urls, start=1):
        print(f"\n[{idx}/{len(urls)}] 準備處理：{url}")
        if transcribe_url(url, lang, model):
            ok_urls.add(url)
        else:
            fail_cnt += 1

    if clean_skipped and ok_urls:
        remove_from_skipped(ok_urls)
        print(f"\n🧹 已將轉錄成功的 {len(ok_urls)} 支影片自 skipped_videos.txt 移除。")

    print(f"\n🏁 本機轉錄完成！成功：{len(ok_urls)} 支 ｜ 失敗：{fail_cnt} 支")
    print(f"📁 輸出資料夾：{RAW_SUBS_DIR}")
    return len(ok_urls), fail_cnt


def main() -> None:
    parser = argparse.ArgumentParser(description="本機 faster-whisper (small) 離線轉錄備援工具（0 付費 API）")
    parser.add_argument("url", nargs="?", help="YouTube 影片網址（留空或使用 --from-skipped 可讀取 skipped_videos.txt）")
    parser.add_argument("--from-skipped", action="store_true", help="自動讀取 study/raw_subs/skipped_videos.txt 內全部網址")
    parser.add_argument("--lang", choices=["ja", "en"], help="目標語言（ja 日文 或 en 英文）")
    parser.add_argument("--model", default="small", help="Whisper 模型大小（預設 small）")
    args = parser.parse_args()

    urls: list[str] = []
    from_skipped = args.from_skipped

    if args.url:
        urls = [args.url.strip()]
    elif not from_skipped:
        prompt_text = "請貼上無 CC 字幕的 YouTube 網址（直接按 Enter 或輸入 skipped 則自動讀取 skipped_videos.txt）："
        user_in = input(prompt_text).strip()
        if not user_in or user_in.lower() == "skipped":
            from_skipped = True
        else:
            urls = [user_in]

    if from_skipped:
        entries = read_skipped_entries()
        if not entries:
            print(f"ℹ️  {SKIPPED_FILE} 目前沒有待處理影片。")
            sys.exit(0)
        print(f"📋 從 skipped_videos.txt 讀到 {len(entries)} 支待轉錄影片：")
        for idx, (t, u, r) in enumerate(entries, start=1):
            print(f"  {idx}. {t} ({u}) {f'[{r}]' if r else ''}")
        urls = [u for _, u, _ in entries]

    lang = args.lang
    if not lang:
        while lang not in ("ja", "en"):
            lang = input("請選擇目標語言（輸入 ja 代表日文、en 代表英文）：").strip().lower()

    run_fallback(urls, lang, model_size=args.model, clean_skipped=from_skipped)


if __name__ == "__main__":
    main()
