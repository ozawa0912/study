#!/usr/bin/env python3
r"""
本機離線將 MP4（或整個資料夾內的影片／音訊）透過 faster-whisper 自動辨識為同步 SRT 字幕檔。
支援英文（en）、日文（ja）或自動偵測（auto），免任何付費 API。

使用範例：
  # 轉單支英文影片（輸出同路徑同名 .srt）
  study\tools\.venv\Scripts\python.exe study\tools\mp4_to_srt.py "X:\影片\ep01.mp4" --lang en

  # 轉單支日文影片（使用 small 模型）
  study\tools\.venv\Scripts\python.exe study\tools\mp4_to_srt.py "X:\影片\日劇01.mp4" --lang ja --model small

  # 批次轉整個資料夾（自動略過已經有 .srt 的影片）
  study\tools\.venv\Scripts\python.exe study\tools\mp4_to_srt.py "X:\影片資料夾" --lang ja
"""

from __future__ import annotations

import argparse
import gc
import os
import pathlib
import re
import sys
import time

import numpy as np

for _stream in (sys.stdout, sys.stdin):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# 修補 PyAV 19+ 移除 metadata_errors 參數的相容性問題
try:
    import av as _av
    _orig_av_open = _av.open

    def _compat_av_open(*args, **kwargs):
        kwargs.pop("metadata_errors", None)
        return _orig_av_open(*args, **kwargs)

    _av.open = _compat_av_open
except Exception:
    pass

from faster_whisper import WhisperModel

MEDIA_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".mp3", ".m4a", ".wav"}


def fmt_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h = ms_total // 3_600_000
    m = (ms_total % 3_600_000) // 60_000
    s = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def load_model(model_size: str) -> WhisperModel:
    print(f"🧠 載入本機 faster-whisper ({model_size}) 模型中…", flush=True)
    try:
        m = WhisperModel(model_size, device="cuda", compute_type="float16")
        print("⚡ 使用 GPU (CUDA) 加速", flush=True)
        return m
    except Exception:
        threads = os.cpu_count() or 4
        print(f"💻 使用 CPU (int8, {threads} 執行緒)", flush=True)
        return WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=threads)


def fmt_mmss(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def src_srt_path(media_path: pathlib.Path, lang_code: str) -> pathlib.Path:
    """依語種決定抽出的原文 SRT 檔名：日文 -> 原檔名_JP.srt、英文 -> 原檔名_EN.srt。"""
    code = (lang_code or "").lower()
    if code.startswith("ja"):
        return media_path.with_name(f"{media_path.stem}_JP.srt")
    if code.startswith("en"):
        return media_path.with_name(f"{media_path.stem}_EN.srt")
    if code and code != "auto":
        return media_path.with_name(f"{media_path.stem}_{code.upper()}.srt")
    return media_path.with_suffix(".srt")


def find_existing_src_srt(media_path: pathlib.Path, lang: str) -> tuple[pathlib.Path | None, str]:
    """檢查是否已存在抽出之原文 SRT 檔，回傳 (路徑或 None, 對應語種)。"""
    candidates = ["ja", "en"] if lang == "auto" else [lang]
    for c in candidates:
        p = src_srt_path(media_path, c)
        if p.exists():
            return p, c
    return None, lang


def decode_audio_pts_aligned(media_path: pathlib.Path, sr: int = 16000) -> tuple[np.ndarray, float, int]:
    """
    以 PyAV 依每幀 PTS（相對於影片視訊起點）精準對齊解碼為 16kHz mono float32 陣列：
    - 保留音軌與視訊軌的起始偏移，避免整部固定早／晚。
    - 遇到掉幀、壞幀或時間軸跳躍時自動補靜音／裁切重疊，避免後半段越跑越飄。
    回傳：(audio_float32, total_duration_sec, corrected_events)
    """
    import av

    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=sr)
    chunks: list[np.ndarray] = []
    written_samples = 0
    corrected = 0
    drift_thresh = int(0.05 * sr)  # 超過 50ms 的偏移或掉幀即自動校正

    with open(media_path, "rb") as f_in:
        with av.open(f_in, mode="r") as container:
            audio_streams = container.streams.audio
            if not audio_streams:
                raise RuntimeError("找不到音軌")
            v_streams = container.streams.video
            if v_streams and v_streams[0].start_time is not None and v_streams[0].time_base:
                origin_sec = float(v_streams[0].start_time * v_streams[0].time_base)
            elif container.start_time is not None:
                origin_sec = float(container.start_time) / float(av.time_base)
            else:
                origin_sec = 0.0

            def _push(rf, fallback_time: float | None) -> None:
                nonlocal written_samples, corrected
                arr = rf.to_ndarray().reshape(-1).astype(np.float32) / 32768.0
                if arr.size == 0:
                    return
                t_abs = rf.time if rf.time is not None else fallback_time
                if t_abs is not None:
                    target = int(round((float(t_abs) - origin_sec) * sr))
                    drift = target - written_samples
                    if drift > drift_thresh:
                        chunks.append(np.zeros(drift, dtype=np.float32))
                        written_samples += drift
                        corrected += 1
                    elif drift < -drift_thresh:
                        skip = -drift
                        corrected += 1
                        if skip >= arr.size:
                            return
                        arr = arr[skip:]
                chunks.append(arr)
                written_samples += arr.size

            demux_iter = container.decode(audio=0)
            while True:
                try:
                    frame = next(demux_iter)
                except StopIteration:
                    break
                except Exception:
                    corrected += 1
                    continue
                f_time = frame.time
                for rf in resampler.resample(frame):
                    _push(rf, f_time)

            for rf in resampler.resample(None):
                _push(rf, None)

    del resampler
    gc.collect()

    audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    return audio, float(audio.size) / float(sr), corrected


def transcribe_to_srt(
    media_path: pathlib.Path,
    model: WhisperModel,
    lang: str | None,
    beam_size: int,
    initial_prompt: str | None,
) -> tuple[int, str, pathlib.Path]:
    t0 = time.time()
    print(f"🎙️ 開始辨識：{media_path.name}", flush=True)
    audio, aligned_dur, corrected = decode_audio_pts_aligned(media_path, sr=16000)
    if corrected > 0:
        print(f"   🔧 時間軸對齊解碼完成（自動校正 {corrected} 處偏移／掉幀）", flush=True)

    kwargs = {
        "vad_filter": True,
        "vad_parameters": {
            "min_silence_duration_ms": 400,
            "speech_pad_ms": 100,
        },
        "word_timestamps": True,
        "beam_size": beam_size,
        "condition_on_previous_text": False,
        "no_speech_threshold": 0.6,
        "repetition_penalty": 1.1,
    }
    if lang and lang != "auto":
        kwargs["language"] = lang
    if initial_prompt:
        kwargs["initial_prompt"] = initial_prompt

    detected = lang if (lang and lang != "auto") else "auto"
    segments, info = model.transcribe(audio, **kwargs)
    detected = info.language or detected
    total_dur = aligned_dur if aligned_dur > 0 else float(getattr(info, "duration", 0.0) or 0.0)
    dur_str = fmt_mmss(total_dur) if total_dur > 0 else "未知"
    print(f"   偵測語種：{detected}（信心度 {info.language_probability:.2f}｜片長：{dur_str}｜逐字時間軸對齊）", flush=True)

    blocks: list[str] = []
    idx = 0
    prev_end = 0.0
    last_report = time.time()
    for seg in segments:
        txt = re.sub(r"\s+", " ", (seg.text or "")).strip()
        if not txt:
            continue
        words = getattr(seg, "words", None) or []
        if words:
            start = float(words[0].start)
            raw_end = float(words[-1].end)
        else:
            start = float(seg.start)
            raw_end = float(seg.end)
        if start < prev_end:
            start = prev_end
        # 避免 Whisper 在沉默／音樂段拉長結束時間，單句最長停留 10 秒後強制關閉字幕
        max_dur = 10.0
        end = min(raw_end, start + max_dur)
        if end <= start:
            end = start + 0.8
        prev_end = end
        idx += 1
        blocks.append(f"{idx}\n{fmt_srt_time(start)} --> {fmt_srt_time(end)}\n{txt}\n")
        now = time.time()
        if now - last_report >= 3.0 or idx == 1:
            if total_dur > 0:
                pct = min(100.0, (end / total_dur) * 100.0)
                print(f"\r   ⏳ 辨識進度：{pct:5.1f}%（{fmt_mmss(end)} / {dur_str}）｜已產出 {idx} 句", end="", flush=True)
            else:
                print(f"\r   ⏳ 辨識中：已產出 {idx} 句（時間軸 {fmt_mmss(end)}）", end="", flush=True)
            last_report = now
    if idx > 0:
        print("", flush=True)

    out_path = src_srt_path(media_path, detected)
    out_path.write_text("\n".join(blocks), encoding="utf-8")
    print(f"✅ 抽出原文字幕：{out_path.name}（共 {idx} 句，耗時 {time.time() - t0:.1f} 秒）", flush=True)
    return idx, detected, out_path


def pick_media_via_dialog() -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            title="請選擇要辨識字幕的 MP4 / 影音檔",
            filetypes=[("影音檔案", "*.mp4;*.mkv;*.mov;*.avi;*.webm;*.m4v;*.mp3;*.m4a;*.wav"), ("所有檔案", "*.*")],
        )
        root.destroy()
        return path or ""
    except Exception:
        return ""


def interactive_flow(preset_targets: list[str] | None = None) -> tuple[list[str], str, str, int, bool, str, bool]:
    print("========================================================")
    print("  雙語學習手札｜MP4 自動語音辨識轉 SRT 工具")
    print("========================================================")
    print()
    raw_list = [t.strip().strip('"') for t in (preset_targets or []) if t.strip().strip('"')]
    if not raw_list:
        print("使用方式：")
        print("  1. 直接把 1 個或多個 .mp4 檔案（或影片資料夾）拖曳到這個 .bat 圖示上")
        print("  2. 貼上檔案／資料夾路徑後按 Enter")
        print("  3. 不輸入任何字直接按 Enter → 開啟檔案選擇視窗")
        print()
        raw = input("請貼上 MP4 路徑（或直接按 Enter 挑檔）：").strip().strip('"')
        if not raw:
            raw = pick_media_via_dialog().strip().strip('"')
        if raw:
            raw_list = [raw]

    if not raw_list:
        return [], "auto", "small", 2, False, "zh", False

    if len(raw_list) == 1:
        print(f"\n已選擇：{raw_list[0]}\n")
    else:
        print(f"\n已選擇 {len(raw_list)} 個項目（批次處理）：")
        for idx, item in enumerate(raw_list, 1):
            print(f"  {idx}. {pathlib.Path(item).name}")
        print()
    print("請選擇影片語種：")
    print("  1. 自動偵測（預設）")
    print("  2. 日文 (ja)")
    print("  3. 英文 (en)")
    lang_choice = input("請輸入 1 / 2 / 3（直接按 Enter 選 1）：").strip()
    lang = {"2": "ja", "3": "en"}.get(lang_choice, "auto")

    print("\n請選擇辨識模型：")
    print("  1. small（均衡推薦，日／英皆適用，預設）")
    print("  2. base.en（純英文高速模式）")
    print("  3. medium（高準確率，速度較慢）")
    print("  4. large-v3（最高精度，速度最慢，建議有 GPU 時使用）")
    model_choice = input("請輸入 1 / 2 / 3 / 4（直接按 Enter 選 1）：").strip()
    if model_choice == "2":
        model_size, beam = "base.en", 1
        if lang == "auto":
            lang = "en"
    elif model_choice == "3":
        model_size, beam = "medium", 2
    elif model_choice == "4":
        model_size, beam = "large-v3", 3
    else:
        model_size, beam = "small", 2

    zh_choice = input("\n辨識完成後，是否順便自動翻譯成繁體中文（存為 原檔名.srt）？(Y/N，預設 Y)：").strip().lower()
    do_zh = zh_choice != "n"
    zh_mode = "zh"
    if do_zh:
        print("請選擇中文輸出格式（皆存為 原檔名.srt）：")
        print("  1. 純繁體中文（預設）")
        print("  2. 雙語對照（中文在上＋原文在下）")
        m_choice = input("請輸入 1 / 2（直接按 Enter 選 1）：").strip()
        zh_mode = "bilingual" if m_choice == "2" else "zh"

    ow_choice = input("若已有同名字幕檔（_JP.srt / _EN.srt / .srt），是否覆寫重產？(y/N，預設 N 略過已存在)：").strip().lower()
    overwrite = ow_choice == "y"
    print()
    return raw_list, lang, model_size, beam, do_zh, zh_mode, overwrite


def main() -> None:
    parser = argparse.ArgumentParser(description="從 MP4 自動語音辨識產出同步 SRT 字幕（英／日／自動），可選自動翻繁中 *tw.srt")
    parser.add_argument("targets", nargs="*", help="單一或多個 MP4 檔案路徑，或包含多個影片的資料夾路徑")
    parser.add_argument("--interactive", action="store_true", help="啟動互動式選單")
    parser.add_argument("--lang", choices=["en", "ja", "auto"], default="auto", help="影片語種（en / ja / auto，預設 auto）")
    parser.add_argument("--model", default="small", help="Whisper 模型（base.en / small / medium / large-v3，預設 small）")
    parser.add_argument("--beam", type=int, default=2, help="beam_size（1 最快，5 最準，預設 2）")
    parser.add_argument("--prompt", default="", help="可選：人名或專有名詞提示詞，提高辨識準確率")
    parser.add_argument("--zh", action="store_true", help="產出 .srt 後順便自動翻譯為 *tw.srt")
    parser.add_argument("--zh-mode", choices=["zh", "bilingual"], default="zh", help="zh=純繁中（預設）；bilingual=中上原下雙語")
    parser.add_argument("--overwrite", action="store_true", help="若同名 .srt 已存在也強制覆寫")
    args = parser.parse_args()

    raw_targets = args.targets
    lang = args.lang
    model_size = args.model
    beam = args.beam
    do_zh = args.zh
    zh_mode = args.zh_mode
    overwrite = args.overwrite

    if args.interactive or not raw_targets:
        raw_targets, lang, model_size, beam, do_zh, zh_mode, overwrite = interactive_flow(raw_targets)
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
            if target not in seen:
                seen.add(target)
                files.append(target)
        else:
            for p in sorted(target.iterdir()):
                if p.is_file() and p.suffix.lower() in MEDIA_EXTS and p not in seen:
                    seen.add(p)
                    files.append(p)

    if not files:
        print("⚠️ 找不到可辨識的影音檔。")
        return

    need_whisper = any(overwrite or find_existing_src_srt(f, lang)[0] is None for f in files)
    model = load_model(model_size) if need_whisper else None

    if do_zh:
        tools_dir = str(pathlib.Path(__file__).resolve().parent)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import translate_srt

    t_all = time.time()
    report_rows: list[str] = []
    total_files = len(files)
    print(f"📋 本次共 {total_files} 個影音檔待處理（模式：{'辨識＋翻譯' if do_zh else '僅辨識原文'}）\n", flush=True)

    for i, f in enumerate(files, 1):
        print(f"── [{i}/{total_files}] {f.name} ──", flush=True)
        try:
            existing_srt, detected_lang = find_existing_src_srt(f, lang)
            if existing_srt is not None and not overwrite:
                srt_path = existing_srt
                print(f"⏭️ 已有原文字幕，略過辨識：{srt_path.name}", flush=True)
                src_status = f"沿用 {srt_path.name}"
            else:
                assert model is not None
                cnt, detected_lang, srt_path = transcribe_to_srt(f, model, lang, beam, args.prompt or None)
                src_status = f"抽出 {srt_path.name}（{cnt} 句）"

            zh_status = "未翻譯"
            if do_zh and srt_path.exists():
                tw_path = f.with_suffix(".srt")
                if tw_path.exists() and not overwrite:
                    print(f"⏭️ 已有中文翻譯檔，略過翻譯：{tw_path.name}", flush=True)
                    zh_status = f"沿用 {tw_path.name}"
                else:
                    src_for_tr = detected_lang if detected_lang in ("ja", "en", "ko") else "auto"
                    c_cnt, miss = translate_srt.translate_file(srt_path, tw_path, src_for_tr, "zh-TW", zh_mode, 4)
                    zh_status = f"輸出 {tw_path.name}（{c_cnt} 句，補原字 {miss} 句）"

            report_rows.append(f"  ✅ {f.name} -> {src_status} ｜ {zh_status}")
        except Exception as exc:
            print(f"❌ 處理失敗：{f.name}（{exc}）", flush=True)
            report_rows.append(f"  ❌ {f.name} -> 失敗：{exc}")
        print("", flush=True)

    print("========================================================")
    print(f"  執行結果報告（總耗時 {time.time() - t_all:.1f} 秒）")
    print("========================================================")
    for row in report_rows:
        print(row)
    print()


if __name__ == "__main__":
    main()
