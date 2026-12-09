#!/usr/bin/env python3
"""
將 AI 產出的精簡 JSON 教材資料 ＋ fetch_subs.py / transcribe_fallback.py 產出的 .timed.json，
自動套用「完整標準版 YouTube 雙語教材模板」組裝成 HTML（0 AI 額度）。

功能完整比照既有高規教材：
1. 16:9 全滿版固定比例播放器（position: absolute; inset: 0）＋ 預設超寬半螢幕（pane-half）＋ 5 種寬度切換。
2. 可拖曳大字體雙語畫面字幕 ＋ 高度滑桿 ＋ A-/A+ ＋ 畫面語言切換（外語+中 / 僅外語 / 僅中 / 關閉）＋ 全螢幕保留字幕。
3. 語速控制（0.75× / 0.85× / 1.0× / 1.25×）即時生效且播放時自動套用。
4. 全片互動同步字幕（自動合併碎裂短句、支援 --auto-zh 免費補齊繁中翻譯、分段頁籤、語言切換鍵、跟隨捲動、單句循環、盲聽模糊、雙語搜尋）。
5. 單字、片語、實戰例句 100% 配置獨立「🔊 英語 / 🔊 日語」發音鍵（採 data-* 事件委派，永不因引號失效）。
6. 頁首與播放器上方自動標示「🗓️ 製作：YYYY-MM-DD HH:mm」（台北時間）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import pathlib
import re
import subprocess
import sys
import time

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
TZ_TAIPEI = dt.timezone(dt.timedelta(hours=8))


def merge_short_cues(raw_cues: list[list], max_chars: int = 85, max_dur: float = 8.0) -> list[list]:
    """將 YouTube 自動字幕常見的 1–2 秒碎裂片段合併為自然完整句子，提升閱讀與翻譯品質。"""
    if not raw_cues:
        return []
    # 若本來就已是人工長句（平均長度 > 28 字元或 <= 320 句且平均 > 18 字元），直接保留
    avg_len = sum(len(str(c[2])) for c in raw_cues) / max(1, len(raw_cues))
    if len(raw_cues) <= 320 and avg_len >= 18:
        return raw_cues

    merged: list[list] = []
    cur_s, cur_e, cur_txt = float(raw_cues[0][0]), float(raw_cues[0][1]), str(raw_cues[0][2]).strip()
    is_cjk = bool(re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", cur_txt))
    sep = "" if is_cjk else " "

    for cue in raw_cues[1:]:
        s, e, t = float(cue[0]), float(cue[1]), str(cue[2]).strip()
        if not t:
            continue
        ends_sent = bool(re.search(r"[.?!。？！]$", cur_txt))
        too_long = (len(cur_txt) + len(t) > max_chars) or ((e - cur_s) > max_dur)
        gap_big = (s - cur_e) > 1.8

        if ends_sent or too_long or gap_big:
            merged.append([round(cur_s, 2), round(cur_e, 2), cur_txt])
            cur_s, cur_e, cur_txt = s, e, t
        else:
            cur_e = max(cur_e, e)
            cur_txt = f"{cur_txt}{sep}{t}".strip()

    if cur_txt:
        merged.append([round(cur_s, 2), round(cur_e, 2), cur_txt])
    return merged


def translate_cues_to_zh_tw(cues: list[list], src_lang: str) -> list[str]:
    """使用本機免費 Google Translate 公開端點併發批次翻譯為繁體中文（0 AI 額度，約 3–6 秒完成整支影片）。"""
    import concurrent.futures
    import urllib.parse
    import urllib.request

    src = "ja" if src_lang.startswith("ja") else "en"
    results: list[str] = [""] * len(cues)

    def translate_text(text: str) -> str:
        qs = urllib.parse.urlencode({"client": "gtx", "sl": src, "tl": "zh-TW", "dt": "t", "q": text})
        url = f"https://translate.googleapis.com/translate_a/single?{qs}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0]).strip()

    # 以編號標記合併成每批 15 句（<= 1400 字元），再併發 5 執行緒翻譯，速度極快且不易錯行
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
        out: list[tuple[int, str]] = []
        try:
            zh_all = translate_text(joined)
            parsed: dict[int, str] = {}
            for line in zh_all.splitlines():
                m = re.match(r"^\s*[\[【](\d+)[\]】]\s*(.+)$", line.strip())
                if m:
                    parsed[int(m.group(1))] = m.group(2).strip()
            if len(parsed) == len(batch):
                return [(orig_idx, parsed[i]) for i, (orig_idx, _) in enumerate(batch)]
        except Exception:
            pass
        # 少量未對齊時改逐句快速翻譯該批
        for orig_idx, txt in batch:
            try:
                out.append((orig_idx, translate_text(txt)))
            except Exception:
                out.append((orig_idx, ""))
        return out

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        for batch_res in ex.map(process_batch, batches):
            for orig_idx, zh in batch_res:
                results[orig_idx] = zh

    return results


def render_html(spec: dict, timed_data: dict | None, auto_zh: bool = False) -> str:
    video_id = spec.get("video_id") or (timed_data or {}).get("video_id") or ""
    lang = (spec.get("lang") or (timed_data or {}).get("lang") or "en").lower()
    is_jp = lang.startswith("ja")

    title = spec.get("title") or (timed_data or {}).get("title") or "雙語影音教材"
    heading = spec.get("heading") or (timed_data or {}).get("title") or title
    channel = spec.get("channel") or (timed_data or {}).get("channel") or ""
    desc = spec.get("desc") or ""
    created_at = spec.get("created_at") or dt.datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d %H:%M")
    yt_url = f"https://www.youtube.com/watch?v={video_id}" if video_id else ((timed_data or {}).get("url") or "")

    chapters = spec.get("chapters") or []
    vocab = spec.get("vocab") or []
    phrases = spec.get("phrases") or []
    sents = spec.get("sents") or []

    # 整理全片同步字幕（合併碎裂短句 + 補齊繁中翻譯）
    sub_zh_map = spec.get("sub_zh") or {}
    raw_cues = spec.get("subs") or (timed_data or {}).get("cues") or []
    if raw_cues and len(raw_cues[0]) < 5:
        raw_cues = merge_short_cues(raw_cues)

    auto_zh_list: list[str] = []
    if auto_zh and raw_cues and not sub_zh_map:
        print(f"🌐 正在自動翻譯 {len(raw_cues)} 句繁體中文字幕（{lang} -> zh-TW，0 AI 額度）…")
        auto_zh_list = translate_cues_to_zh_tw(raw_cues, lang)

    subs: list[list] = []
    half_idx = max(1, len(raw_cues) // 2)
    for idx, cue in enumerate(raw_cues):
        if len(cue) >= 5:
            subs.append(cue)
        elif len(cue) >= 3:
            part = "P1" if idx < half_idx else "P2"
            zh_line = sub_zh_map.get(str(idx), "") or (auto_zh_list[idx] if idx < len(auto_zh_list) else "")
            subs.append([cue[0], cue[1], cue[2], part, zh_line])

    lang_short = "日" if is_jp else "英"
    lang_full = "日文" if is_jp else "英文"
    primary_color = "#c2410c" if is_jp else "#2563eb"
    primary_soft = "#fff7ed" if is_jp else "#eff6ff"
    level_badge = "JP N5–N4 × EN A1–A2" if is_jp else "EN A1–B1 × JP N5–N3"

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html.escape(title)}</title>
<style>
  :root {{
    --bg: #f8fafc; --surface: #ffffff; --text: #0f172a; --muted: #64748b;
    --border: #e2e8f0; --navy: #0f172a; --primary: {primary_color}; --primary-soft: {primary_soft};
    --pane-w: 460px; --sub-fs: 20px; --sub-bottom: 18%;
  }}
  * {{ box-sizing: border-box; }}
  html {{ scroll-behavior: smooth; }}
  body {{
    margin: 0; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft JhengHei", "Noto Sans TC", "Hiragino Kaku Gothic ProN", sans-serif;
    line-height: 1.62; font-size: 15px; scrollbar-gutter: stable;
  }}
  ruby {{ ruby-align: center; }}
  ruby rt {{ font-size: 0.62em; color: #9a3412; font-weight: 500; }}
  body.hide-rt rt {{ display: none; }}
  body.hide-jp .jp-row, body.hide-jp .v-jp {{ display: none; }}
  body.hide-zh .zh-text, body.hide-zh .live-sub-zh {{ display: none; }}

  /* === 頂部工具列 === */
  .toolbar {{
    position: sticky; top: 0; z-index: 150; background: #ffffff;
    border-bottom: 1px solid var(--border); padding: 8px 16px;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
    box-shadow: 0 1px 6px rgba(15, 23, 42, 0.05);
  }}
  .toolbar-title {{
    font-weight: 800; color: var(--navy); font-size: 0.94rem;
    display: flex; align-items: center; flex-wrap: wrap; gap: 6px;
  }}
  .level-pill {{
    background: var(--primary-soft); color: var(--primary);
    font-size: 0.72rem; font-weight: 700; padding: 2px 8px; border-radius: 10px;
  }}
  .created-pill {{
    background: #f1f5f9; color: #475569;
    font-size: 0.72rem; font-weight: 700; padding: 2px 8px; border-radius: 10px;
    font-variant-numeric: tabular-nums;
  }}
  .toolbar-controls {{ display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }}
  .ctrl-btn {{
    background: #fff; border: 1px solid #cbd5e1; color: var(--text);
    padding: 4px 9px; border-radius: 5px; font-size: 0.77rem; cursor: pointer; font-weight: 700;
    text-decoration: none;
  }}
  .ctrl-btn:hover {{ background: var(--primary-soft); border-color: var(--primary); color: var(--primary); }}
  .ctrl-btn.active {{ background: var(--primary); color: #fff; border-color: var(--primary); }}

  /* === 左右雙欄（預設超寬半螢幕） === */
  .split-layout {{
    max-width: 1580px; margin: 0 auto; padding: 14px 18px 64px;
    display: grid; grid-template-columns: var(--pane-w) minmax(0, 1fr); gap: 20px; align-items: start;
  }}
  .split-layout.pane-half {{
    max-width: none !important;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) !important;
  }}
  .split-layout.video-hidden {{ grid-template-columns: 1fr !important; }}

  .video-pane {{
    position: sticky; top: 54px; background: #0f172a; color: #f8fafc;
    border-radius: 12px; padding: 12px; box-shadow: 0 8px 24px rgba(15, 23, 42, 0.16);
    max-height: calc(100vh - 66px); overflow-y: auto; scrollbar-gutter: stable;
    display: flex; flex-direction: column; gap: 9px;
  }}
  .split-layout.video-hidden .video-pane {{ display: none; }}

  /* === 16:9 精準滿版播放器 === */
  .video-frame-wrap {{
    position: relative; width: 100%; aspect-ratio: 16 / 9;
    background: #000000; border-radius: 8px; overflow: hidden;
    border: 1px solid rgba(255, 255, 255, 0.14); flex-shrink: 0;
    contain: layout style;
  }}
  .video-frame-wrap iframe,
  .video-frame-wrap #ytPlayer {{
    position: absolute; inset: 0; width: 100% !important; height: 100% !important;
    border: 0; display: block;
  }}
  .video-frame-wrap:fullscreen,
  .video-frame-wrap:-webkit-full-screen,
  .video-frame-wrap.web-fs {{
    position: fixed !important; inset: 0 !important; z-index: 9999 !important;
    width: 100vw !important; height: 100vh !important; aspect-ratio: auto !important;
    border-radius: 0 !important; border: 0 !important;
  }}
  .fs-exit-btn {{
    display: none; position: absolute; top: 12px; right: 14px; z-index: 25;
    background: rgba(15, 23, 42, 0.88); color: #fff;
    border: 1px solid rgba(255, 255, 255, 0.35); border-radius: 6px;
    padding: 5px 11px; font-size: 0.8rem; font-weight: 700; cursor: pointer;
  }}
  .video-frame-wrap:fullscreen .fs-exit-btn,
  .video-frame-wrap:-webkit-full-screen .fs-exit-btn,
  .video-frame-wrap.web-fs .fs-exit-btn {{ display: inline-flex; }}

  /* === 可拖曳大字體雙語畫面字幕 === */
  .video-sub-overlay {{
    position: absolute; left: 3%; right: 3%; bottom: var(--sub-bottom, 18%); margin: 0 auto;
    max-width: 94%; width: fit-content; padding: 7px 14px; border-radius: 8px;
    background: rgba(15, 23, 42, 0.88); text-align: center; z-index: 15;
    cursor: ns-resize; user-select: none; touch-action: none;
  }}
  .video-sub-overlay.is-empty, .video-sub-overlay.mode-off {{ opacity: 0; pointer-events: none; }}
  .video-sub-overlay.mode-orig .vsub-zh {{ display: none; }}
  .video-sub-overlay.mode-zh .vsub-orig {{ display: none; }}
  .vsub-orig {{ color: #ffffff; font-size: var(--sub-fs, 20px); font-weight: 700; line-height: 1.45; }}
  .vsub-zh {{ color: #fde68a; font-size: calc(var(--sub-fs, 20px) * 0.9); font-weight: 600; line-height: 1.4; margin-top: 3px; }}
  .video-pane.blind-mode .vsub-orig,
  .video-pane.blind-mode .vsub-zh,
  .video-pane.blind-mode .live-sub-text {{ filter: blur(7px); }}
  .video-pane.blind-mode .video-sub-overlay:hover .vsub-orig,
  .video-pane.blind-mode .video-sub-overlay:hover .vsub-zh,
  .video-pane.blind-mode .live-sub-text:hover {{ filter: none; }}

  .sub-pos-bar {{
    background: rgba(255, 255, 255, 0.07); border: 1px solid rgba(148, 163, 184, 0.28);
    border-radius: 8px; padding: 6px 10px; display: flex; flex-wrap: wrap;
    align-items: center; gap: 6px; font-size: 0.74rem; color: #e2e8f0;
  }}
  .sub-pos-slider {{ width: 92px; accent-color: #fb923c; cursor: pointer; }}
  .sub-pos-val {{ font-variant-numeric: tabular-nums; color: #fde68a; font-weight: 800; min-width: 32px; }}

  .live-sub-stage {{
    background: rgba(30, 41, 59, 0.92); border: 1px solid rgba(253, 186, 116, 0.35);
    border-radius: 9px; padding: 10px 13px; height: 112px; flex-shrink: 0;
    overflow-y: auto; display: flex; flex-direction: column; justify-content: center; gap: 4px;
  }}
  .live-sub-meta {{ display: flex; align-items: center; justify-content: space-between; font-size: 0.72rem; color: #fde68a; font-weight: 700; }}
  .live-sub-text {{ text-align: center; cursor: pointer; }}
  .live-sub-orig {{ font-size: 1.08rem; font-weight: 700; color: #ffffff; line-height: 1.45; }}
  .live-sub-zh {{ font-size: 0.95rem; font-weight: 600; color: #fde68a; line-height: 1.4; margin-top: 3px; }}
  .live-sub-empty {{ color: #94a3b8; font-size: 0.84rem; }}

  .transport-row, .pane-controls {{ display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }}
  .dock-btn {{
    background: rgba(255, 255, 255, 0.11); color: #e2e8f0; border: 1px solid rgba(255, 255, 255, 0.22);
    border-radius: 5px; padding: 4px 8px; font-size: 0.73rem; font-weight: 700; cursor: pointer; text-decoration: none;
  }}
  .dock-btn:hover {{ background: rgba(255, 255, 255, 0.22); color: #fff; }}
  .dock-btn.active {{ background: #2563eb; border-color: #60a5fa; color: #fff; }}
  .dock-btn.loop-on {{ background: #d97706 !important; border-color: #fde047 !important; color: #fff !important; }}
  .dock-btn.yt-ext {{ background: rgba(220, 38, 38, 0.9); border-color: #ef4444; color: #fff; }}

  .video-heading {{ margin: 0; font-size: 0.96rem; font-weight: 800; color: #ffffff; }}
  .video-channel {{ font-size: 0.76rem; color: #cbd5e1; }}
  .video-desc {{ font-size: 0.79rem; color: #cbd5e1; background: rgba(255, 255, 255, 0.06); padding: 8px 10px; border-radius: 6px; line-height: 1.5; }}

  /* === 右側教材區 === */
  .show-video-btn {{
    display: none; margin-bottom: 10px; background: var(--navy); color: #fff;
    border: none; border-radius: 7px; padding: 6px 12px; font-size: 0.82rem; font-weight: 700; cursor: pointer;
  }}
  .split-layout.video-hidden .show-video-btn {{ display: inline-flex; }}

  .sec-block {{
    background: #ffffff; border: 1px solid var(--border); border-radius: 12px;
    padding: 16px 18px; margin-bottom: 18px;
  }}
  .sec-header {{ display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 6px; margin-bottom: 12px; }}
  .sec-header h2 {{ margin: 0; font-size: 1.06rem; color: var(--navy); }}
  .sec-sub {{ font-size: 0.78rem; color: var(--muted); }}

  /* 同步字幕清單 */
  .sub-panel {{ border: 1.5px solid var(--border); border-radius: 10px; overflow: hidden; }}
  .sub-toolbar {{
    background: var(--primary-soft); border-bottom: 1px solid var(--border); padding: 8px 10px;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
  }}
  .sub-tabs {{ display: flex; flex-wrap: wrap; gap: 4px; }}
  .sub-tab {{
    border: 1px solid var(--border); background: #fff; color: var(--primary);
    padding: 3px 9px; border-radius: 14px; font-size: 0.74rem; font-weight: 700; cursor: pointer;
  }}
  .sub-tab.active {{ background: var(--primary); color: #fff; border-color: var(--primary); }}
  .sub-tools-right {{ display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }}
  .sub-search {{ padding: 4px 9px; border: 1px solid #cbd5e1; border-radius: 5px; font-size: 0.79rem; width: 160px; outline: none; }}
  .sub-list {{ max-height: 440px; overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 4px; }}
  .sub-list.expanded {{ max-height: none; }}
  .sub-list.collapsed {{ display: none; }}
  .sub-list.lang-orig .sub-zh {{ display: none; }}
  .sub-list.lang-zh .sub-orig {{ display: none; }}
  .sub-item {{
    display: grid; grid-template-columns: 56px 1fr auto; align-items: center; gap: 9px;
    padding: 8px 10px; border-radius: 7px; border: 1px solid transparent; cursor: pointer;
  }}
  .sub-item:hover {{ background: var(--primary-soft); border-color: var(--border); }}
  .sub-item.active {{ background: var(--primary-soft); border-color: var(--primary); box-shadow: inset 3px 0 0 var(--primary); }}
  .sub-time {{
    font-size: 0.75rem; font-weight: 800; color: var(--primary); font-variant-numeric: tabular-nums;
    background: var(--primary-soft); border: 1px solid var(--border); border-radius: 5px; padding: 2px 5px; text-align: center;
  }}
  .sub-item.active .sub-time {{ background: var(--primary); color: #fff; }}
  .sub-orig {{ font-size: 0.98rem; color: #0f172a; font-weight: 700; line-height: 1.5; }}
  .sub-zh {{ font-size: 0.89rem; color: #475569; line-height: 1.45; margin-top: 2px; }}
  .mini-btn {{
    border: 1px solid #e2e8f0; background: #fff; color: #475569; border-radius: 5px;
    padding: 3px 7px; font-size: 0.73rem; font-weight: 700; cursor: pointer;
  }}
  .mini-btn:hover {{ border-color: var(--primary); color: var(--primary); }}

  /* 單字、片語、例句卡片與發音按鈕 */
  .vocab-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }}
  .vocab-card, .phrase-card, .sent-card {{
    border: 1px solid var(--border); border-radius: 10px; padding: 12px; background: #fff; margin-bottom: 10px;
  }}
  .v-top {{ display: flex; align-items: baseline; justify-content: space-between; gap: 6px; }}
  .v-en {{ font-size: 1rem; color: #0f172a; }}
  .v-pos {{ font-size: 0.76rem; color: var(--muted); }}
  .v-lv {{ font-size: 0.7rem; font-weight: 800; background: var(--primary-soft); color: var(--primary); padding: 2px 6px; border-radius: 6px; }}
  .v-jp {{ margin: 5px 0 3px; font-size: 0.96rem; color: #7c2d12; font-weight: 600; }}
  .v-zh {{ font-size: 0.86rem; color: #475569; margin-bottom: 8px; }}
  .v-btns {{ display: flex; flex-wrap: wrap; gap: 6px; }}

  .lang-row {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: 6px 0; flex-wrap: wrap; }}
  .lang-row-left {{ display: flex; align-items: baseline; gap: 7px; flex: 1; min-width: 200px; }}
  .lang-tag {{ font-size: 0.7rem; font-weight: 800; padding: 2px 6px; border-radius: 4px; flex-shrink: 0; }}
  .tag-en {{ background: #e2e8f0; color: #0f172a; }}
  .tag-jp {{ background: #ffedd5; color: #9a3412; }}
  .tag-zh {{ background: #f1f5f9; color: #475569; }}

  .speak-btn {{
    border: 1px solid #cbd5e1; border-radius: 999px; padding: 3px 10px;
    font-size: 0.76rem; font-weight: 700; cursor: pointer; flex-shrink: 0;
    transition: background 0.14s, color 0.14s;
  }}
  .speak-en {{ background: #e2e8f0; color: #0f172a; border-color: #cbd5e1; }}
  .speak-en:hover, .speak-en.speaking {{ background: #0f172a; color: #fff; border-color: #0f172a; }}
  .speak-jp {{ background: #ffedd5; color: #9a3412; border-color: #fdba74; }}
  .speak-jp:hover, .speak-jp.speaking {{ background: #c2410c; color: #fff; border-color: #c2410c; }}

  .tip-box {{
    margin-top: 6px; background: #fefce8; border: 1px solid #fde047; color: #854d0e;
    border-radius: 7px; padding: 6px 10px; font-size: 0.82rem;
  }}

  @media (max-width: 1020px) {{
    .split-layout, .split-layout.pane-half {{ grid-template-columns: 1fr !important; padding: 10px 14px 56px; }}
    .video-pane {{ position: static; max-height: none; }}
  }}
</style>
</head>
<body>
<header class="toolbar">
  <div class="toolbar-title">
    <span>{html.escape(title)}</span>
    <span class="level-pill">{level_badge}</span>
    <span class="created-pill">🗓️ 製作：{html.escape(created_at)}</span>
  </div>
  <div class="toolbar-controls">
    <a class="ctrl-btn" href="../index.html">📚 回目錄</a>
    <button class="ctrl-btn" type="button" onclick="toggleBodyClass('hide-rt', this, '隱藏假名', '顯示假名')">隱藏假名</button>
    <button class="ctrl-btn" type="button" onclick="toggleBodyClass('hide-jp', this, '隱藏日文', '顯示日文')">隱藏日文</button>
    <button class="ctrl-btn" type="button" onclick="toggleBodyClass('hide-zh', this, '隱藏中文', '顯示中文')">隱藏中文</button>
    <span id="voiceStatus" style="font-size:0.74rem;color:#64748b;">🔊 偵測語音中...</span>
  </div>
</header>

<div class="split-layout pane-half" id="splitLayout">
  <aside class="video-pane" id="videoPane">
    <div class="video-frame-wrap" id="videoFrameWrap">
      <div id="ytPlayer"></div>
      <button class="fs-exit-btn" type="button" onclick="toggleCustomFullscreen()">✕ 退出全螢幕</button>
      <div class="video-sub-overlay is-empty" id="videoSubOverlay" title="上下拖曳可調整畫面字幕高度">
        <div class="vsub-orig" id="vsubOrig"></div>
        <div class="vsub-zh" id="vsubZh"></div>
      </div>
    </div>

    <div class="sub-pos-bar">
      <span>↕ 字幕高度</span>
      <input id="subPosSlider" class="sub-pos-slider" type="range" min="4" max="75" value="18">
      <span id="subPosVal" class="sub-pos-val">18%</span>
      <button class="dock-btn" type="button" onclick="adjustSubFont(-2)" title="縮小字幕">A-</button>
      <button class="dock-btn" type="button" onclick="adjustSubFont(2)" title="放大字幕">A+</button>
      <button class="dock-btn active" type="button" id="overlayModeBtn" onclick="cycleOverlayMode()">畫面：{lang_short}+中</button>
      <button class="dock-btn" type="button" onclick="toggleCustomFullscreen()">⛶ 全螢幕</button>
    </div>

    <div class="live-sub-stage">
      <div class="live-sub-meta">
        <span id="liveSubIndex">即時同步字幕 · 準備播放</span>
        <button class="dock-btn" type="button" id="blindToggleBtn" onclick="toggleBlindMode()">👁 盲聽模糊</button>
      </div>
      <div class="live-sub-text" id="liveSubText" onclick="replayCurrentCue()">
        <span class="live-sub-empty">按下播放或點擊任一句字幕即可同步顯示雙語字幕</span>
      </div>
    </div>

    <div class="transport-row">
      <button class="dock-btn" type="button" onclick="stepVideo(-3)">⏪ -3s</button>
      <button class="dock-btn" type="button" onclick="replayCurrentCue()">🔁 重播這句</button>
      <button class="dock-btn" type="button" onclick="stepVideo(3)">⏩ +3s</button>
      <button class="dock-btn" type="button" id="loopCueBtn" onclick="toggleCueLoop()">🔒 單句循環</button>
    </div>

    <div class="transport-row">
      <span style="font-size:.72rem;color:#fde68a;font-weight:700;">語速</span>
      <button class="dock-btn speed-btn" type="button" data-rate="0.75" onclick="setSpeed(0.75, this)">0.75×</button>
      <button class="dock-btn speed-btn" type="button" data-rate="0.85" onclick="setSpeed(0.85, this)">0.85×</button>
      <button class="dock-btn speed-btn active" type="button" data-rate="1" onclick="setSpeed(1, this)">1.0×</button>
      <button class="dock-btn speed-btn" type="button" data-rate="1.25" onclick="setSpeed(1.25, this)">1.25×</button>
      <a class="dock-btn yt-ext" href="{html.escape(yt_url)}" target="_blank" rel="noopener">▶ 原片</a>
    </div>

    <div>
      <h1 class="video-heading">{html.escape(heading)}</h1>
      <div class="video-channel">頻道：{html.escape(channel)} · 製作時間：{html.escape(created_at)}</div>
    </div>
    <div class="video-desc">{html.escape(desc)}</div>

    <div class="pane-controls" id="chapterBar"></div>

    <div class="pane-controls">
      <button class="dock-btn pane-btn" type="button" onclick="setPaneWidth(360, this)">精簡</button>
      <button class="dock-btn pane-btn" type="button" onclick="setPaneWidth(460, this)">標準</button>
      <button class="dock-btn pane-btn" type="button" onclick="setPaneWidth(580, this)">寬版</button>
      <button class="dock-btn pane-btn active" type="button" onclick="setPaneWidth('half', this)">超寬 (半螢幕)</button>
      <button class="dock-btn" type="button" onclick="toggleVideoPane(true)">收合</button>
    </div>
  </aside>

  <main>
    <button class="show-video-btn" type="button" onclick="toggleVideoPane(false)">📺 展開左上固定影片</button>

    <section class="sec-block" id="sec-subtitles">
      <div class="sec-header">
        <h2>🎬 全片互動同步字幕（共 {len(subs)} 句｜{lang_full}＋繁體中文對照）</h2>
        <span class="sec-sub">點任一句跳播・自動反白追蹤・支援語種切換與單句循環</span>
      </div>
      <div class="sub-panel">
        <div class="sub-toolbar">
          <div class="sub-tabs">
            <button class="sub-tab active" type="button" onclick="setSubPart('ALL', this)">全部 ({len(subs)})</button>
            <button class="sub-tab" type="button" onclick="setSubPart('P1', this)">前半</button>
            <button class="sub-tab" type="button" onclick="setSubPart('P2', this)">後半</button>
          </div>
          <div class="sub-tools-right">
            <input id="subSearchInput" class="sub-search" type="search" placeholder="搜尋原文或中文..." oninput="renderSubList()">
            <button class="ctrl-btn active" type="button" id="subLangBtn" onclick="cycleSubListLang(this)">{lang_short}＋中</button>
            <button class="ctrl-btn active" type="button" id="autoFollowBtn" onclick="toggleAutoFollow(this)">📍 跟隨捲動</button>
            <button class="ctrl-btn" type="button" id="expandSubBtn" onclick="toggleExpandSubs(this)">展開全部</button>
            <button class="ctrl-btn" type="button" id="collapseSubBtn" onclick="toggleCollapseSubs(this)">收合清單</button>
          </div>
        </div>
        <div class="sub-list" id="subList"></div>
      </div>
    </section>

    <section class="sec-block" id="sec-vocab">
      <div class="sec-header"><h2>1️⃣ 核心生字辭典</h2><span class="sec-sub">雙語自然發音（點擊 🔊 立即朗讀）</span></div>
      <div id="vocabMount"></div>
    </section>

    <section class="sec-block" id="sec-phrases">
      <div class="sec-header"><h2>2️⃣ 必背片語與表達</h2><span class="sec-sub">道地口語語塊＋雙語朗讀</span></div>
      <div id="phrasesMount"></div>
    </section>

    <section class="sec-block" id="sec-sents">
      <div class="sec-header"><h2>3️⃣ 實戰雙語例句</h2><span class="sec-sub">英日對照＋中文翻譯＋學習小撇步</span></div>
      <div id="sentsMount"></div>
    </section>
  </main>
</div>

<script src="../tts-engine.js?v=1.5" charset="utf-8"></script>
<script>
const VIDEO_ID = {json.dumps(video_id, ensure_ascii=False)};
const IS_JP_VIDEO = {json.dumps(is_jp)};
const LANG_SHORT = {json.dumps(lang_short, ensure_ascii=False)};
const LANG_FULL = {json.dumps(lang_full, ensure_ascii=False)};
const CHAPTERS = {json.dumps(chapters, ensure_ascii=False)};
const VOCAB = {json.dumps(vocab, ensure_ascii=False)};
const PHRASES = {json.dumps(phrases, ensure_ascii=False)};
const SENTS = {json.dumps(sents, ensure_ascii=False)};
const SUBS = {json.dumps(subs, ensure_ascii=False)};

function escAttr(s) {{
  return String(s || "").replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}}
function rubyHtml(s) {{
  return String(s || "").replace(/\\{{([^|{{}}]+)\\|([^|{{}}]+)\\}}/g, "<ruby>$1<rt>$2</rt></ruby>");
}}
function plainRuby(s) {{
  return String(s || "").replace(/\\{{([^|{{}}]+)\\|[^|{{}}]+\\}}/g, "$1");
}}
function kanaRuby(s) {{
  return String(s || "").replace(/\\{{[^|{{}}]+\\|([^|{{}}]+)\\}}/g, "$1");
}}
function fmtTime(sec) {{
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return `${{m}}:${{String(s).padStart(2, "0")}}`;
}}

function toggleBodyClass(cls, btn, offLabel, onLabel) {{
  const isOn = document.body.classList.toggle(cls);
  btn.textContent = isOn ? onLabel : offLabel;
  btn.classList.toggle("active", isOn);
}}

// === 統一事件委派發音（永不因引號語法壞掉，單字／片語／例句 100% 有效） ===
document.addEventListener("click", (e) => {{
  const btn = e.target.closest(".speak-btn[data-say]");
  if (!btn) return;
  const say = btn.getAttribute("data-say") || "";
  const lang = btn.getAttribute("data-lang") || "en-US";
  const kana = btn.getAttribute("data-kana") || null;
  if (typeof window.speakText === "function") {{
    window.speakText(say, lang, lang === "ja-JP" ? (kana || say) : null, btn);
  }} else if ("speechSynthesis" in window) {{
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(say);
    u.lang = lang;
    window.speechSynthesis.speak(u);
  }}
}});

function makeSpeakBtn(rawText, isJp, label) {{
  const say = plainRuby(rawText);
  const kana = kanaRuby(rawText);
  const lang = isJp ? "ja-JP" : "en-US";
  const cls = isJp ? "speak-btn speak-jp" : "speak-btn speak-en";
  return `<button type="button" class="${{cls}}" data-say="${{escAttr(say)}}" data-lang="${{lang}}" data-kana="${{escAttr(kana)}}">${{label}}</button>`;
}}

// === 渲染章節快跳 ===
document.getElementById("chapterBar").innerHTML = CHAPTERS.map(
  (c) => `<button class="dock-btn" type="button" onclick="seekTo(${{c[0]}})">⏱ ${{c[1]}}</button>`
).join("");

// === 渲染單字 / 片語 / 例句（100% 附獨立雙語發音鍵） ===
document.getElementById("vocabMount").innerHTML = VOCAB.map((g) =>
  `<h3 style="margin:10px 0 8px;font-size:0.94rem;">${{g.group}}</h3><div class="vocab-grid">` +
  g.items.map((it) => {{
    const enRaw = IS_JP_VIDEO ? it[3] : it[0];
    const jpRaw = IS_JP_VIDEO ? it[0] : it[3];
    return `
      <div class="vocab-card" data-lv="${{it[2]}}">
        <div class="v-top"><div><strong class="v-en">${{rubyHtml(enRaw)}}</strong> <span class="v-pos">${{it[1]}}</span></div><span class="v-lv">${{it[2]}}</span></div>
        <div class="v-jp jp-text">${{rubyHtml(jpRaw)}}</div>
        <div class="v-zh zh-text">${{it[4]}}</div>
        <div class="v-btns">
          ${{makeSpeakBtn(enRaw, false, "🔊 英語")}}
          ${{makeSpeakBtn(jpRaw, true, "🔊 日語")}}
        </div>
      </div>`;
  }}).join("") + `</div>`
).join("");

document.getElementById("phrasesMount").innerHTML = PHRASES.map((p) => {{
  const enRaw = IS_JP_VIDEO ? p[2] : p[0];
  const jpRaw = IS_JP_VIDEO ? p[0] : p[2];
  return `
    <div class="phrase-card" data-lv="${{p[1]}}">
      <div class="lang-row">
        <div class="lang-row-left"><span class="lang-tag tag-en">EN · ${{p[1]}}</span><span class="en-text"><strong>${{rubyHtml(enRaw)}}</strong></span></div>
        ${{makeSpeakBtn(enRaw, false, "🔊 英語")}}
      </div>
      <div class="lang-row jp-row">
        <div class="lang-row-left"><span class="lang-tag tag-jp">JP</span><span class="jp-text">${{rubyHtml(jpRaw)}}</span></div>
        ${{makeSpeakBtn(jpRaw, true, "🔊 日語")}}
      </div>
      <div class="lang-row"><div class="lang-row-left"><span class="lang-tag tag-zh">中文</span><span class="zh-text">${{p[3]}}</span></div></div>
      ${{p[4] ? `<div class="tip-box">💡 ${{p[4]}}</div>` : ""}}
    </div>`;
}}).join("");

document.getElementById("sentsMount").innerHTML = SENTS.map((s) => {{
  const enRaw = IS_JP_VIDEO ? s[3] : s[2];
  const jpRaw = IS_JP_VIDEO ? s[2] : s[3];
  return `
    <div class="sent-card" data-lv="${{s[1]}}">
      <div style="font-size:0.8rem;font-weight:800;color:var(--primary);margin-bottom:4px;">📌 ${{s[0]}} · ${{s[1]}}</div>
      <div class="lang-row">
        <div class="lang-row-left"><span class="lang-tag tag-en">EN</span><span class="en-text"><strong>${{rubyHtml(enRaw)}}</strong></span></div>
        ${{makeSpeakBtn(enRaw, false, "🔊 英語")}}
      </div>
      <div class="lang-row jp-row">
        <div class="lang-row-left"><span class="lang-tag tag-jp">JP</span><span class="jp-text">${{rubyHtml(jpRaw)}}</span></div>
        ${{makeSpeakBtn(jpRaw, true, "🔊 日語")}}
      </div>
      <div class="lang-row"><div class="lang-row-left"><span class="lang-tag tag-zh">中文</span><span class="zh-text">${{s[4]}}</span></div></div>
      ${{s[5] ? `<div class="tip-box">💡 ${{s[5]}}</div>` : ""}}
    </div>`;
}}).join("");

// === 全片互動同步字幕與播放器控制 ===
let player = null, activeIdx = -1, loopCue = false, autoFollow = true, desiredRate = 1;
let activeSubPart = "ALL", subFs = 20, overlayModeIdx = 0, subListLangIdx = 0;

const OVERLAY_MODES = [
  {{ cls: "", label: "畫面：" + LANG_SHORT + "+中" }},
  {{ cls: "mode-orig", label: "畫面：僅" + LANG_SHORT }},
  {{ cls: "mode-zh", label: "畫面：僅中" }},
  {{ cls: "mode-off", label: "畫面：關閉" }}
];
const SUBLIST_LANGS = [
  {{ cls: "", label: LANG_SHORT + "＋中" }},
  {{ cls: "lang-orig", label: "僅" + LANG_FULL }},
  {{ cls: "lang-zh", label: "僅中文" }}
];

function renderSubList() {{
  const q = (document.getElementById("subSearchInput").value || "").trim().toLowerCase();
  const listEl = document.getElementById("subList");
  const rows = [];
  SUBS.forEach((c, i) => {{
    if (activeSubPart !== "ALL" && c[3] !== activeSubPart) return;
    const orig = c[2] || "", zh = c[4] || "";
    if (q && !orig.toLowerCase().includes(q) && !zh.toLowerCase().includes(q)) return;
    const act = i === activeIdx ? " active" : "";
    rows.push(`
      <div class="sub-item${{act}}" id="sub-${{i}}" onclick="jumpToCue(${{i}})">
        <span class="sub-time">${{fmtTime(c[0])}}</span>
        <div>
          <div class="sub-orig">${{escAttr(orig)}}</div>
          ${{zh ? `<div class="sub-zh">${{escAttr(zh)}}</div>` : ""}}
        </div>
        <button class="mini-btn" type="button" onclick="event.stopPropagation(); loopSpecificCue(${{i}})">🔁</button>
      </div>`);
  }});
  listEl.innerHTML = rows.join("") || `<div style="padding:14px;color:#64748b;text-align:center;">找不到符合的字幕</div>`;
}}
renderSubList();

function setSubPart(part, btn) {{
  activeSubPart = part;
  document.querySelectorAll(".sub-tab").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  renderSubList();
}}
function cycleSubListLang(btn) {{
  subListLangIdx = (subListLangIdx + 1) % SUBLIST_LANGS.length;
  const listEl = document.getElementById("subList");
  listEl.classList.remove("lang-orig", "lang-zh");
  if (SUBLIST_LANGS[subListLangIdx].cls) listEl.classList.add(SUBLIST_LANGS[subListLangIdx].cls);
  btn.textContent = SUBLIST_LANGS[subListLangIdx].label;
}}
function cycleOverlayMode() {{
  overlayModeIdx = (overlayModeIdx + 1) % OVERLAY_MODES.length;
  const ov = document.getElementById("videoSubOverlay");
  ov.classList.remove("mode-orig", "mode-zh", "mode-off");
  if (OVERLAY_MODES[overlayModeIdx].cls) ov.classList.add(OVERLAY_MODES[overlayModeIdx].cls);
  document.getElementById("overlayModeBtn").textContent = OVERLAY_MODES[overlayModeIdx].label;
}}
function toggleAutoFollow(btn) {{ autoFollow = !autoFollow; btn.classList.toggle("active", autoFollow); }}
function toggleExpandSubs(btn) {{
  const el = document.getElementById("subList");
  el.classList.remove("collapsed");
  const on = el.classList.toggle("expanded");
  btn.classList.toggle("active", on);
}}
function toggleCollapseSubs(btn) {{
  const el = document.getElementById("subList");
  const on = el.classList.toggle("collapsed");
  btn.classList.toggle("active", on);
}}
function toggleBlindMode() {{
  const on = document.getElementById("videoPane").classList.toggle("blind-mode");
  document.getElementById("blindToggleBtn").classList.toggle("active", on);
}}

function applySubPos(pct) {{
  const clamped = Math.max(4, Math.min(75, Math.round(pct)));
  document.getElementById("videoFrameWrap").style.setProperty("--sub-bottom", clamped + "%");
  document.getElementById("subPosSlider").value = String(clamped);
  document.getElementById("subPosVal").textContent = clamped + "%";
}}
document.getElementById("subPosSlider").addEventListener("input", (e) => applySubPos(Number(e.target.value)));

// 支援滑鼠／觸控上下拖曳調整畫面字幕高度
(() => {{
  const ov = document.getElementById("videoSubOverlay");
  const wrap = document.getElementById("videoFrameWrap");
  let dragging = false, startY = 0, startPct = 18;
  ov.addEventListener("pointerdown", (e) => {{
    dragging = true; startY = e.clientY;
    startPct = Number(document.getElementById("subPosSlider").value) || 18;
    ov.setPointerCapture(e.pointerId);
  }});
  ov.addEventListener("pointermove", (e) => {{
    if (!dragging) return;
    const h = wrap.clientHeight || 300;
    const deltaPct = ((startY - e.clientY) / h) * 100;
    applySubPos(startPct + deltaPct);
  }});
  ov.addEventListener("pointerup", () => {{ dragging = false; }});
}})();

function adjustSubFont(delta) {{
  subFs = Math.max(12, Math.min(32, subFs + delta));
  document.getElementById("videoFrameWrap").style.setProperty("--sub-fs", subFs + "px");
}}
function toggleCustomFullscreen() {{
  const wrap = document.getElementById("videoFrameWrap");
  if (document.fullscreenElement) {{
    document.exitFullscreen();
  }} else if (wrap.requestFullscreen) {{
    wrap.requestFullscreen().catch(() => wrap.classList.toggle("web-fs"));
  }} else {{
    wrap.classList.toggle("web-fs");
  }}
}}
function setPaneWidth(w, btn) {{
  const el = document.getElementById("splitLayout");
  el.classList.remove("video-hidden", "pane-half");
  if (w === "half") el.classList.add("pane-half");
  else document.documentElement.style.setProperty("--pane-w", w + "px");
  document.querySelectorAll(".pane-btn").forEach((b) => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
}}
function toggleVideoPane(hide) {{
  document.getElementById("splitLayout").classList.toggle("video-hidden", hide);
}}

function seekTo(sec) {{
  if (player && typeof player.seekTo === "function") {{
    player.seekTo(sec, true);
    player.playVideo();
    try {{ player.setPlaybackRate(desiredRate); }} catch {{}}
  }}
}}
function jumpToCue(i) {{
  if (i < 0 || i >= SUBS.length) return;
  updateActiveCue(i, false);
  seekTo(SUBS[i][0]);
}}
function loopSpecificCue(i) {{
  loopCue = true;
  document.getElementById("loopCueBtn").classList.add("loop-on");
  jumpToCue(i);
}}
function stepVideo(d) {{
  if (player && typeof player.getCurrentTime === "function") seekTo(Math.max(0, player.getCurrentTime() + d));
}}
function replayCurrentCue() {{
  if (activeIdx >= 0) seekTo(SUBS[activeIdx][0]);
}}
function toggleCueLoop() {{
  loopCue = !loopCue;
  document.getElementById("loopCueBtn").classList.toggle("loop-on", loopCue);
}}
function setSpeed(rate, btn) {{
  desiredRate = rate;
  document.querySelectorAll(".speed-btn").forEach((b) => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
  if (player && typeof player.setPlaybackRate === "function") {{
    try {{ player.setPlaybackRate(rate); }} catch {{}}
  }}
}}

function updateActiveCue(idx, shouldScroll = true) {{
  if (idx < 0 || idx >= SUBS.length) return;
  activeIdx = idx;
  const c = SUBS[idx];
  const orig = c[2] || "", zh = c[4] || "";
  document.getElementById("liveSubIndex").textContent = `第 ${{idx + 1}} / ${{SUBS.length}} 句 · ${{fmtTime(c[0])}}`;
  document.getElementById("liveSubText").innerHTML =
    `<div class="live-sub-orig">${{escAttr(orig)}}</div>` +
    (zh ? `<div class="live-sub-zh">${{escAttr(zh)}}</div>` : "");
  const ov = document.getElementById("videoSubOverlay");
  ov.classList.remove("is-empty");
  document.getElementById("vsubOrig").textContent = orig;
  document.getElementById("vsubZh").textContent = zh;

  document.querySelectorAll(".sub-item.active").forEach((n) => n.classList.remove("active"));
  const row = document.getElementById("sub-" + idx);
  if (row) {{
    row.classList.add("active");
    if (shouldScroll && autoFollow) row.scrollIntoView({{ block: "nearest", behavior: "smooth" }});
  }}
}}

window.onYouTubeIframeAPIReady = function() {{
  if (!VIDEO_ID) return;
  player = new YT.Player("ytPlayer", {{
    width: "100%",
    height: "100%",
    videoId: VIDEO_ID,
    playerVars: {{ rel: 0, modestbranding: 1, playsinline: 1, enablejsapi: 1 }},
    events: {{
      onReady: () => {{
        try {{ player.setPlaybackRate(desiredRate); }} catch {{}}
        setInterval(() => {{
          if (!player || typeof player.getCurrentTime !== "function") return;
          const t = player.getCurrentTime();
          if (loopCue && activeIdx >= 0 && t >= SUBS[activeIdx][1]) {{
            player.seekTo(SUBS[activeIdx][0], true);
            return;
          }}
          const idx = SUBS.findIndex((c) => t >= c[0] && t <= c[1] + 0.35);
          if (idx !== -1 && idx !== activeIdx) updateActiveCue(idx, true);
        }}, 220);
      }},
      onStateChange: (ev) => {{
        if (ev.data === YT.PlayerState.PLAYING) {{
          try {{ player.setPlaybackRate(desiredRate); }} catch {{}}
        }}
      }}
    }}
  }});
}};
const ytScript = document.createElement("script");
ytScript.src = "https://www.youtube.com/iframe_api";
document.head.appendChild(ytScript);
</script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="將精簡 JSON＋時間軸自動組裝為完整高規雙語 HTML 教材")
    parser.add_argument("spec_json", help="AI 產出的精簡 JSON 檔路徑")
    parser.add_argument("--timed", help="fetch_subs.py / transcribe_fallback.py 產出的 .timed.json 路徑")
    parser.add_argument("--auto-zh", action="store_true", help="使用免費 deep-translator 自動補齊全片繁體中文字幕（0 AI 額度）")
    parser.add_argument("--auto-sync", action="store_true", help="組裝完成後自動更新 rss.xml 與 cards.json")
    args = parser.parse_args()

    spec = json.loads(pathlib.Path(args.spec_json).read_text(encoding="utf-8"))
    timed = json.loads(pathlib.Path(args.timed).read_text(encoding="utf-8")) if args.timed else None

    lang = (spec.get("lang") or (timed or {}).get("lang") or "en").lower()
    out_dir = REPO_ROOT / ("youtube_JP" if lang.startswith("ja") else "youtube_EN")
    out_dir.mkdir(parents=True, exist_ok=True)

    filename = spec.get("filename") or f"{spec.get('video_id', 'lesson')}.html"
    if not filename.endswith(".html"):
        filename += ".html"
    out_path = out_dir / filename
    out_path.write_text(render_html(spec, timed, auto_zh=args.auto_zh), encoding="utf-8")
    print(f"✅ 已組裝完整標準雙語教材：{out_path}")

    if args.auto_sync:
        subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "generate_rss.py")], check=True)
        subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "build_cards.py")], check=True)
        print("🔄 已同步更新 rss.xml 與 cards.json！")


if __name__ == "__main__":
    main()
