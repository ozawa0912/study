#!/usr/bin/env python3
"""
檢查 YouTube 播放清單是否有尚未製作成教材的新影片（自動排除全站已做過的 video_id）。

用法：
  python study/tools/sync_playlist_album.py --config study/interview/playlist_config.json
  python study/tools/sync_playlist_album.py --playlist "https://www.youtube.com/playlist?list=PLMcAdo9gbi7U" --lang en --fetch
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOLS_DIR = pathlib.Path(__file__).resolve().parent


def collect_existing_video_ids(root: pathlib.Path) -> dict[str, str]:
    """掃描 study/ 下所有教材 HTML 與 spec JSON，回傳 {video_id: 相對路徑}。"""
    found: dict[str, str] = {}
    embed_re = re.compile(r"youtube\.com/embed/([\w-]{11})")

    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if any(part in {".git", ".venv", "__pycache__", "raw_subs", "transcripts"} for part in path.parts):
            continue
        if path.suffix == ".html":
            text = path.read_text(encoding="utf-8", errors="ignore")
            for vid in embed_re.findall(text):
                found.setdefault(vid, rel)
        elif path.suffix == ".json" and "specs" in path.parts:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                vid = data.get("video_id")
                if isinstance(vid, str) and len(vid) == 11:
                    found.setdefault(vid, rel)
            except Exception:
                pass
    return found


def fetch_playlist_entries(playlist_url: str) -> list[dict]:
    import yt_dlp

    ydl_opts = {"quiet": True, "extract_flat": True, "skip_download": True}
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(playlist_url, download=False)
    return [e for e in (info.get("entries") or []) if e and e.get("id")]


def main() -> None:
    parser = argparse.ArgumentParser(description="播放清單去重檢查與新片字幕抓取")
    parser.add_argument("--config", help="專輯 playlist_config.json 路徑")
    parser.add_argument("--playlist", help="YouTube 播放清單網址")
    parser.add_argument("--lang", default="en", help="目標語言（en 或 ja）")
    parser.add_argument("--fetch", action="store_true", help="自動為新影片呼叫 fetch_subs.py 抓取字幕")
    args = parser.parse_args()

    playlist_url = args.playlist
    lang = args.lang
    if args.config:
        cfg = json.loads(pathlib.Path(args.config).read_text(encoding="utf-8"))
        playlist_url = playlist_url or cfg.get("playlist_url")
        lang = cfg.get("lang", lang)

    if not playlist_url:
        print("❌ 請提供 --playlist 或 --config")
        sys.exit(1)

    existing = collect_existing_video_ids(REPO_ROOT)
    entries = fetch_playlist_entries(playlist_url)
    print(f"📋 播放清單共 {len(entries)} 支影片；全站已收錄 {len(existing)} 支不重複 YouTube 教材。")

    new_entries = []
    for entry in entries:
        vid = entry["id"]
        title = entry.get("title") or vid
        if vid in existing:
            print(f"⏭️  已製作過，略過：{vid} | {title}（既有：{existing[vid]}）")
        else:
            print(f"🆕 發現新影片：{vid} | {title}")
            new_entries.append(entry)

    if not new_entries:
        print("✅ 播放清單目前沒有未製作的新影片。")
        return

    if args.fetch:
        fetch_script = TOOLS_DIR / "fetch_subs.py"
        for entry in new_entries:
            url = f"https://www.youtube.com/watch?v={entry['id']}"
            print(f"\n⬇️  抓取新片字幕：{url}")
            subprocess.run([sys.executable, str(fetch_script), url, "--lang", lang], check=False)


if __name__ == "__main__":
    main()
