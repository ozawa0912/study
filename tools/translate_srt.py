#!/usr/bin/env python3
r"""
SRT 字幕自動翻譯工具（繁體中文 zh-TW，0 AI 額度）

功能特色：
1. 完整保留 SRT 編號與時間軸（支援多行字幕、UTF-8 / BOM / CP950 / Shift-JIS 自動解碼）。
2. 預設輸出為同資料夾 `<原檔名>tw.srt`（例如 `GS-2125 人妻溫泉戀愛之旅 34歲雅婷tw.srt`）。
3. 採批次併發翻譯＋單句重試備援（約 15–30 秒可翻完 2,000 句），即時顯示進度。
4. 支援單一 `.srt` 檔或整個資料夾批次翻譯，並可選擇「純繁體中文」或「雙語對照」。

使用範例：
  study\tools\.venv\Scripts\python.exe study\tools\translate_srt.py "C:\download\GS-2125 人妻溫泉戀愛之旅 34歲雅婷.srt"
  study\tools\.venv\Scripts\python.exe study\tools\translate_srt.py "C:\download\GS-2125 人妻溫泉戀愛之旅 34歲雅婷.srt" --src ja --mode bilingual
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

# 確保 Windows 終端機中文輸入／輸出正常顯示
for _stream in (sys.stdout, sys.stdin):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

TS_PATTERN = re.compile(
    r"^\s*\d{1,2}:\d{2}:\d{2}[,\.]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,\.]\d{3}"
)


def read_text_auto(path: pathlib.Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp950", "shift_jis", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_srt(text: str) -> list[tuple[str, str, str]]:
    """解析 SRT 為 [(編號, 時間軸, 原文內容), ...]。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    blocks = re.split(r"\n\s*\n+", text)
    cues: list[tuple[str, str, str]] = []
    for block in blocks:
        lines = [ln.strip("\ufeff") for ln in block.split("\n") if ln.strip() != ""]
        if not lines:
            continue
        ts_idx = -1
        for i, ln in enumerate(lines[:3]):
            if TS_PATTERN.match(ln):
                ts_idx = i
                break
        if ts_idx == -1:
            continue
        seq = lines[0].strip() if ts_idx > 0 else str(len(cues) + 1)
        ts_line = lines[ts_idx].strip()
        body = " ".join(ln.strip() for ln in lines[ts_idx + 1 :] if ln.strip())
        cues.append((seq, ts_line, body))
    return cues


def detect_src_lang(cues: list[tuple[str, str, str]]) -> str:
    sample = " ".join(c[2] for c in cues[:40])
    if re.search(r"[\u3040-\u30ff]", sample):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", sample):
        return "ko"
    if re.search(r"[A-Za-z]{2,}", sample):
        return "en"
    return "auto"


def translate_raw(text: str, src: str, tgt: str) -> str:
    qs = urllib.parse.urlencode(
        {"client": "gtx", "sl": src, "tl": tgt, "dt": "t", "q": text}
    )
    url = f"https://translate.googleapis.com/translate_a/single?{qs}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0]).strip()


def translate_with_retry(text: str, src: str, tgt: str, retries: int = 3) -> str:
    for attempt in range(retries):
        try:
            res = translate_raw(text, src, tgt)
            if res:
                return res
        except Exception:
            time.sleep(0.5 * (attempt + 1))
    # 備援：嘗試 deep_translator（若本機有安裝）
    try:
        from deep_translator import GoogleTranslator

        return GoogleTranslator(source=src, target=tgt).translate(text) or ""
    except Exception:
        return ""


def translate_cues(
    cues: list[tuple[str, str, str]], src: str, tgt: str = "zh-TW", workers: int = 4
) -> list[str]:
    results = [""] * len(cues)
    batches: list[list[tuple[int, str]]] = []
    cur: list[tuple[int, str]] = []
    char_sum = 0

    for idx, (_, _, txt) in enumerate(cues):
        clean = re.sub(r"\s+", " ", txt).strip()
        if not clean:
            continue
        if len(cur) >= 15 or (char_sum + len(clean) > 1300):
            batches.append(cur)
            cur = []
            char_sum = 0
        cur.append((idx, clean))
        char_sum += len(clean) + 6
    if cur:
        batches.append(cur)

    def run_batch(batch: list[tuple[int, str]]) -> list[tuple[int, str]]:
        joined = "\n".join(f"[{i}] {t}" for i, (_, t) in enumerate(batch))
        for attempt in range(2):
            try:
                zh_all = translate_raw(joined, src, tgt)
                parsed: dict[int, str] = {}
                for line in zh_all.splitlines():
                    m = re.match(r"^\s*[\[【](\d+)[\]】]\s*(.+)$", line.strip())
                    if m:
                        parsed[int(m.group(1))] = m.group(2).strip()
                if len(parsed) == len(batch):
                    return [(orig_idx, parsed[i]) for i, (orig_idx, _) in enumerate(batch)]
            except Exception:
                time.sleep(0.6 * (attempt + 1))

        # 批次對齊失敗時自動退回單句逐條翻譯，確保不漏句、不錯行
        out: list[tuple[int, str]] = []
        for orig_idx, txt in batch:
            out.append((orig_idx, translate_with_retry(txt, src, tgt)))
            time.sleep(0.05)
        return out

    total = len(cues)
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for batch_res in pool.map(run_batch, batches):
            for orig_idx, zh in batch_res:
                results[orig_idx] = zh
                done += 1
            pct = int(done * 100 / max(1, total))
            print(f"\r   翻譯進度：{done} / {total} 句（{pct}%）", end="", flush=True)
    print("", flush=True)
    return results


def default_output_path(src_path: pathlib.Path, suffix: str) -> pathlib.Path:
    return src_path.with_name(f"{src_path.stem}{suffix}{src_path.suffix}")


def translate_file(
    srt_path: pathlib.Path,
    out_path: pathlib.Path,
    src_lang: str,
    tgt_lang: str,
    mode: str,
    workers: int,
) -> tuple[int, int]:
    t0 = time.time()
    cues = parse_srt(read_text_auto(srt_path))
    if not cues:
        print(f"⚠️ 找不到有效字幕段落：{srt_path}")
        return 0, 0

    src = detect_src_lang(cues) if src_lang == "auto" else src_lang
    print(f"📄 來源字幕：{srt_path.name}（共 {len(cues)} 句｜來源語種：{src} → {tgt_lang}）", flush=True)

    zh_list = translate_cues(cues, src=src, tgt=tgt_lang, workers=workers)

    out_blocks: list[str] = []
    missing = 0
    for (seq, ts_line, orig), zh in zip(cues, zh_list):
        zh_clean = zh.strip()
        if not zh_clean and orig.strip():
            missing += 1
            zh_clean = orig
        if mode == "bilingual":
            body = f"{zh_clean}\n{orig}" if zh_clean != orig else orig
        else:
            body = zh_clean
        out_blocks.append(f"{seq}\n{ts_line}\n{body}\n")

    out_path.write_text("\n".join(out_blocks), encoding="utf-8")
    elapsed = time.time() - t0
    print(f"✅ 已輸出：{out_path}（耗時 {elapsed:.1f} 秒｜失敗補原字：{missing} 句）", flush=True)
    return len(cues), missing


def pick_srt_via_dialog() -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            title="請選擇要翻譯的 SRT 字幕檔",
            filetypes=[("SRT 字幕檔", "*.srt"), ("所有檔案", "*.*")],
        )
        root.destroy()
        return path or ""
    except Exception:
        return ""


def interactive_flow(preset_targets: list[str] | None = None) -> tuple[list[str], str, str, bool]:
    print("========================================================")
    print("  雙語學習手札｜SRT 字幕自動翻譯工具（輸出 *tw.srt）")
    print("========================================================")
    print()
    raw_list = [t.strip().strip('"') for t in (preset_targets or []) if t.strip().strip('"')]
    if not raw_list:
        print("使用方式：")
        print("  1. 直接把 1 個或多個 .srt 檔案（或資料夾）拖曳到這個 .bat 圖示上")
        print("  2. 貼上檔案路徑後按 Enter")
        print("  3. 不輸入任何字直接按 Enter → 開啟檔案選擇視窗")
        print()
        raw = input("請貼上 .srt 路徑（或直接按 Enter 挑檔）：").strip().strip('"')
        if not raw:
            raw = pick_srt_via_dialog().strip().strip('"')
        if raw:
            raw_list = [raw]

    if not raw_list:
        return [], "auto", "zh", False

    if len(raw_list) == 1:
        print(f"\n已選擇：{raw_list[0]}\n")
    else:
        print(f"\n已選擇 {len(raw_list)} 個項目（批次處理）：")
        for idx, item in enumerate(raw_list, 1):
            print(f"  {idx}. {pathlib.Path(item).name}")
        print()

    print("請選擇來源語種：")
    print("  1. 自動偵測（預設）")
    print("  2. 日文 (ja)")
    print("  3. 英文 (en)")
    src_choice = input("請輸入 1 / 2 / 3（直接按 Enter 選 1）：").strip()
    src_lang = {"2": "ja", "3": "en"}.get(src_choice, "auto")

    print("\n請選擇輸出格式：")
    print("  1. 純繁體中文 *tw.srt（預設）")
    print("  2. 雙語對照（中文在上＋原文在下）")
    mode_choice = input("請輸入 1 / 2（直接按 Enter 選 1）：").strip()
    out_mode = "bilingual" if mode_choice == "2" else "zh"
    print()
    return raw_list, src_lang, out_mode, True


def main() -> None:
    parser = argparse.ArgumentParser(description="將 SRT 字幕自動翻譯為繁體中文 SRT（預設輸出 <原檔名>tw.srt）")
    parser.add_argument("targets", nargs="*", help="單一或多個 SRT 檔案路徑，或包含多個 .srt 的資料夾路徑")
    parser.add_argument("--interactive", action="store_true", help="啟動互動式選單")
    parser.add_argument("--out", default="", help="指定輸出檔案路徑（僅單檔模式有效；預設為同目錄 <原檔名>tw.srt）")
    parser.add_argument("--suffix", default="tw", help="自動輸出檔名後綴（預設 tw）")
    parser.add_argument("--src", default="auto", help="來源語言：auto / ja / en / ko（預設 auto）")
    parser.add_argument("--tgt", default="zh-TW", help="目標語言（預設 zh-TW）")
    parser.add_argument("--mode", choices=["zh", "bilingual"], default="zh", help="zh=純繁中（預設）；bilingual=中上原下雙語")
    parser.add_argument("--workers", type=int, default=4, help="併發執行緒數（預設 4）")
    parser.add_argument("--overwrite", action="store_true", help="目標檔已存在時也強制覆寫")
    args = parser.parse_args()

    raw_targets = args.targets
    src_lang = args.src
    out_mode = args.mode
    overwrite = args.overwrite

    if args.interactive or not raw_targets:
        raw_targets, src_lang, out_mode, overwrite = interactive_flow(raw_targets)
        if not raw_targets:
            print("未選擇檔案，已結束。")
            return

    files: list[pathlib.Path] = []
    seen: set[pathlib.Path] = set()
    for rt in raw_targets:
        target = pathlib.Path(rt.strip().strip('"'))
        if not target.exists():
            print(f"❌ 找不到路徑：{target}")
            continue
        if target.is_file():
            if target.suffix.lower() not in {".srt", ".vtt", ".txt"}:
                print(f"⚠️ 略過非字幕檔：{target.name}（若是 MP4／影片檔，請改拖曳至「MP4轉SRT字幕工具.bat」）")
                continue
            if target not in seen:
                seen.add(target)
                files.append(target)
        else:
            for p in sorted(target.iterdir()):
                if p.is_file() and p.suffix.lower() == ".srt" and not p.stem.endswith(args.suffix) and p not in seen:
                    seen.add(p)
                    files.append(p)

    if not files:
        print("⚠️ 找不到待翻譯的 .srt 檔案。")
        return

    for f in files:
        out_path = pathlib.Path(args.out) if (args.out and len(files) == 1) else default_output_path(f, args.suffix)
        if out_path.exists() and not overwrite:
            print(f"⏭️ 已有翻譯檔，略過：{out_path.name}")
            continue
        translate_file(f, out_path, src_lang, args.tgt, out_mode, args.workers)


if __name__ == "__main__":
    main()
