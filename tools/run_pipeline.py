#!/usr/bin/env python3
"""
一鍵全自動化本機字幕抓取＋無字幕自動 Whisper 離線備援串接工具（0 AI 額度）。

工作流程：
1. 執行 fetch_subs.py 抓取單支影片或整份播放清單的目標外語（en / ja）字幕
   （優先人工 CC，次選自動字幕，避開中文，無字幕自動跳過並寫入 skipped_videos.txt）。
2. 若開啟 --auto-whisper 且有影片被跳過，自動呼叫 transcribe_fallback.py，
   使用本機 faster-whisper (small) 離線轉錄純音訊並自動刪除暫存音檔。
3. 最後列出 study/raw_subs/ 內所有就緒的純文字 .txt 與時間軸 .timed.json，
   隨時可交給 AI 提煉重點 JSON 並用 build_yt_lesson.py 自動組裝 HTML。

使用範例：
  # 全自動抓整個日文播放清單，沒 CC 字幕的自動用本機 Whisper small 轉錄
  python study/tools/run_pipeline.py "https://www.youtube.com/playlist?list=..." --lang ja --auto-whisper
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

TOOLS_DIR = pathlib.Path(__file__).resolve().parent
RAW_SUBS_DIR = TOOLS_DIR.parent / "raw_subs"
SKIPPED_FILE = RAW_SUBS_DIR / "skipped_videos.txt"


def main() -> None:
    parser = argparse.ArgumentParser(description="全自動 YouTube 播放清單字幕抓取＋本機 Whisper 備援串接")
    parser.add_argument("url", nargs="?", help="YouTube 影片或播放清單網址")
    parser.add_argument("--lang", choices=["both", "en", "ja"], default="both", help="目標外語（both / en / ja）")
    parser.add_argument(
        "--auto-whisper",
        action="store_true",
        help="若有影片抓不到 CC 字幕，自動呼叫本機 faster-whisper (small) 離線轉錄",
    )
    parser.add_argument(
        "--whisper-lang",
        choices=["en", "ja"],
        help="當 --lang both 時，指定 Whisper 備援轉錄使用的語言（en 或 ja）",
    )
    args = parser.parse_args()

    url = args.url or input("請貼上 YouTube 影片或播放清單網址：").strip()
    if not url:
        print("未輸入網址，已結束。")
        sys.exit(0)

    # 步驟 1：批次抓取人工 CC / 自動字幕（0 AI 額度）
    cmd_fetch = [sys.executable, str(TOOLS_DIR / "fetch_subs.py"), url, "--lang", args.lang]
    subprocess.run(cmd_fetch, check=False)

    # 步驟 2：若啟用 --auto-whisper 且有跳過清單，自動執行本機離線語音轉錄
    if args.auto_whisper and SKIPPED_FILE.is_file() and SKIPPED_FILE.read_text(encoding="utf-8").strip():
        w_lang = args.whisper_lang or (args.lang if args.lang in ("en", "ja") else "")
        if not w_lang:
            while w_lang not in ("ja", "en"):
                w_lang = input("偵測到無 CC 字幕影片，請輸入 Whisper 轉錄語言（ja 或 en）：").strip().lower()
        print(f"\n🚀 偵測到 skipped_videos.txt，自動啟動本機 faster-whisper (small · {w_lang}) 備援轉錄…")
        cmd_whisper = [
            sys.executable,
            str(TOOLS_DIR / "transcribe_fallback.py"),
            "--from-skipped",
            "--lang",
            w_lang,
        ]
        subprocess.run(cmd_whisper, check=False)

    # 步驟 3：列出所有就緒字幕檔
    txts = sorted(RAW_SUBS_DIR.glob("*.txt")) if RAW_SUBS_DIR.is_dir() else []
    ready = [p for p in txts if p.name != "skipped_videos.txt"]
    print(f"\n📦 目前 {RAW_SUBS_DIR} 共有 {len(ready)} 份可用純文字字幕檔：")
    for p in ready[-10:]:
        print(f"   - {p.name}")
    if len(ready) > 10:
        print(f"   …（其餘 {len(ready) - 10} 份略）")


if __name__ == "__main__":
    main()
