#!/usr/bin/env python3
"""
將 AI 產出的精簡 JSON 教材資料 ＋ fetch_subs.py / transcribe_fallback.py 產出的 .timed.json，
自動套用「超寬半螢幕＋可拖曳雙語字幕＋雙軌 TTS＋閃卡／RSS 相容」標準模板，組裝成完整 HTML 教材（0 AI 額度）。

JSON 精簡格式範例（AI 只需輸出這個 JSON，省下 60%–80% 額度）：
{
  "video_id": "dQw4w9WgXcQ",
  "lang": "en",                // "en" -> 輸出至 youtube_EN/；"ja" -> 輸出至 youtube_JP/
  "filename": "主題簡稱_頻道名.html",
  "title": "點餐實用英語｜頻道名（EN A1–B1 × JP N5–N3）",
  "heading": "English Video Title",
  "channel": "Channel Name",
  "desc": "一句話介紹本片核心學習重點。",
  "chapters": [[0, "1 開場（0:00）"], [120, "2 點餐實戰（2:00）"]],
  "vocab": [
    {
      "group": "📌 核心生字",
      "items": [["order", "v.", "A1-N5", "{注文|ちゅうもん}する", "點餐"]]
    }
  ],
  "phrases": [
    ["I'd like to order...", "A1-N5", "{注文|ちゅうもん}したいのですが。", "我想點餐…", "最禮貌的點餐開場句。"]
  ],
  "sents": [
    ["櫃檯點餐", "A2-N4", "Can I get a coffee to go?", "コーヒーを{持|も}ち{帰|かえ}りでお願いします。", "我可以外帶一杯咖啡嗎？", "to go 表示外帶。"]
  ],
  "sub_zh": { "0": "第一句中譯（選填）" }
}

使用範例：
  python study/tools/build_yt_lesson.py lesson.json --timed study/raw_subs/xxx_en.timed.json --auto-sync
"""

from __future__ import annotations

import argparse
import html
import json
import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def render_html(spec: dict, timed_data: dict | None) -> str:
    video_id = spec.get("video_id") or (timed_data or {}).get("video_id") or ""
    lang = (spec.get("lang") or (timed_data or {}).get("lang") or "en").lower()
    is_jp = lang.startswith("ja")

    title = spec.get("title") or (timed_data or {}).get("title") or "雙語影音教材"
    heading = spec.get("heading") or (timed_data or {}).get("title") or title
    channel = spec.get("channel") or (timed_data or {}).get("channel") or ""
    desc = spec.get("desc") or ""
    yt_url = f"https://www.youtube.com/watch?v={video_id}" if video_id else ((timed_data or {}).get("url") or "")

    chapters = spec.get("chapters") or []
    vocab = spec.get("vocab") or []
    phrases = spec.get("phrases") or []
    sents = spec.get("sents") or []

    # 組合全片同步字幕（若提供 .timed.json，將時間軸與選填中譯合併）
    sub_zh_map = spec.get("sub_zh") or {}
    raw_cues = spec.get("subs") or (timed_data or {}).get("cues") or []
    subs: list[list] = []
    half_idx = max(1, len(raw_cues) // 2)
    for idx, cue in enumerate(raw_cues):
        if len(cue) >= 5:
            subs.append(cue)
        elif len(cue) >= 3:
            part = "P1" if idx < half_idx else "P2"
            zh_line = sub_zh_map.get(str(idx), "")
            subs.append([cue[0], cue[1], cue[2], part, zh_line])

    lang_short = "日" if is_jp else "英"
    lang_full = "日文" if is_jp else "英文"
    primary_color = "#c2410c" if is_jp else "#2563eb"

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html.escape(title)}</title>
<style>
  :root {{
    --bg: #f8fafc; --surface: #ffffff; --text: #0f172a; --muted: #64748b;
    --border: #e2e8f0; --primary: {primary_color}; --primary-soft: #eff6ff;
    --pane-w: 50vw; --sub-fs: 20px; --sub-bottom: 18%;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft JhengHei", "Noto Sans TC", sans-serif;
    line-height: 1.62; font-size: 15px; scrollbar-gutter: stable;
  }}
  ruby rt {{ font-size: 0.62em; color: #9a3412; font-weight: 500; }}
  body.hide-rt rt {{ display: none; }}
  .toolbar {{
    position: sticky; top: 0; z-index: 150; background: #fff;
    border-bottom: 1px solid var(--border); padding: 8px 16px;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
  }}
  .toolbar-title {{ font-weight: 800; font-size: 0.95rem; color: #0f172a; }}
  .toolbar-controls {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }}
  .ctrl-btn {{
    background: #fff; border: 1px solid #cbd5e1; color: var(--text);
    padding: 4px 9px; border-radius: 6px; font-size: 0.78rem; font-weight: 700; cursor: pointer;
  }}
  .ctrl-btn.active {{ background: var(--primary); color: #fff; border-color: var(--primary); }}
  .split-layout {{
    max-width: 1640px; margin: 0 auto; padding: 14px 18px 64px;
    display: grid; grid-template-columns: var(--pane-w) minmax(0, 1fr); gap: 20px; align-items: start;
  }}
  .split-layout.pane-half {{ grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }}
  .split-layout.video-hidden {{ grid-template-columns: 1fr; }}
  .video-pane {{
    position: sticky; top: 54px; background: #0f172a; color: #f8fafc;
    border-radius: 12px; padding: 12px; max-height: calc(100vh - 66px); overflow-y: auto;
    display: flex; flex-direction: column; gap: 10px;
  }}
  .split-layout.video-hidden .video-pane {{ display: none; }}
  .video-stage {{ position: relative; width: 100%; aspect-ratio: 16 / 9; background: #000; border-radius: 8px; overflow: hidden; }}
  .video-stage iframe {{ width: 100%; height: 100%; border: 0; }}
  .sub-overlay {{
    position: absolute; left: 4%; right: 4%; bottom: var(--sub-bottom);
    text-align: center; pointer-events: auto; cursor: ns-resize; user-select: none;
    background: rgba(15, 23, 42, 0.82); color: #fff; padding: 6px 10px; border-radius: 8px;
    font-size: var(--sub-fs); line-height: 1.4; font-weight: 700;
  }}
  .sub-overlay .ov-zh {{ display: block; font-size: 0.82em; color: #fde68a; margin-top: 2px; }}
  .dock-row {{ display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }}
  .dock-btn {{
    background: rgba(255,255,255,0.12); color: #e2e8f0; border: 1px solid rgba(255,255,255,0.2);
    border-radius: 5px; padding: 4px 8px; font-size: 0.74rem; font-weight: 700; cursor: pointer; text-decoration: none;
  }}
  .dock-btn.active {{ background: var(--primary); border-color: var(--primary); color: #fff; }}
  .dock-btn.yt-ext {{ background: #dc2626; border-color: #ef4444; color: #fff; }}
  .live-sub-stage {{
    background: rgba(255,255,255,0.06); border-radius: 8px; padding: 10px;
    min-height: 82px; display: flex; flex-direction: column; justify-content: center;
  }}
  .live-sub-stage.blind .live-sub-text {{ filter: blur(6px); }}
  .live-sub-stage.blind:hover .live-sub-text {{ filter: none; }}
  .video-heading {{ margin: 0; font-size: 0.96rem; color: #fff; }}
  .video-desc {{ font-size: 0.8rem; color: #cbd5e1; background: rgba(255,255,255,0.06); padding: 8px; border-radius: 6px; }}
  .sec-block {{ background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin-bottom: 18px; }}
  .sec-block h2 {{ margin: 0 0 12px; font-size: 1.06rem; color: #0f172a; }}
  .sub-list {{ max-height: 360px; overflow-y: auto; border: 1px solid var(--border); border-radius: 8px; }}
  .sub-item {{
    padding: 8px 12px; border-bottom: 1px solid #f1f5f9; cursor: pointer;
    display: flex; gap: 10px; align-items: baseline;
  }}
  .sub-item:hover, .sub-item.active {{ background: #eff6ff; }}
  .sub-time {{ font-size: 0.75rem; color: var(--primary); font-weight: 800; flex-shrink: 0; }}
  .vocab-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 10px; }}
  .vocab-card, .phrase-card, .sent-card {{
    border: 1px solid var(--border); border-radius: 10px; padding: 12px; background: #fff; margin-bottom: 10px;
  }}
  .lang-row {{ display: flex; align-items: baseline; gap: 8px; margin: 5px 0; flex-wrap: wrap; }}
  .tag {{ font-size: 0.7rem; font-weight: 800; padding: 2px 6px; border-radius: 4px; background: #e2e8f0; }}
  .speak-btn {{
    border: 1px solid #cbd5e1; background: #f8fafc; border-radius: 999px;
    padding: 2px 9px; font-size: 0.75rem; font-weight: 700; cursor: pointer;
  }}
  @media (max-width: 960px) {{
    .split-layout, .split-layout.pane-half {{ grid-template-columns: 1fr; }}
    .video-pane {{ position: static; max-height: none; }}
  }}
</style>
</head>
<body>
<div class="toolbar">
  <div class="toolbar-title">{html.escape(title)}</div>
  <div class="toolbar-controls">
    <a class="ctrl-btn" href="../index.html" style="text-decoration:none;">📚 回目錄</a>
    <button class="ctrl-btn" type="button" onclick="document.body.classList.toggle('hide-rt')">切換假名</button>
    <span id="voiceStatus" style="font-size:0.76rem;color:#64748b;">🔊 語音就緒</span>
  </div>
</div>

<div class="split-layout pane-half" id="splitLayout">
  <aside class="video-pane">
    <div class="video-stage" id="videoStage">
      <div id="ytPlayer"></div>
      <div class="sub-overlay" id="subOverlay" title="上下拖曳調整字幕高度">按下播放開始同步雙語字幕</div>
    </div>
    <div class="dock-row">
      <label style="font-size:0.72rem;">↕ 高度 <input id="subPosSlider" type="range" min="4" max="75" value="18" style="width:76px;vertical-align:middle;"></label>
      <button class="dock-btn" type="button" onclick="adjSubFs(-2)">A-</button>
      <button class="dock-btn" type="button" onclick="adjSubFs(2)">A+</button>
      <button class="dock-btn" type="button" onclick="toggleFull()">⛶ 全螢幕</button>
      <a class="dock-btn yt-ext" href="{html.escape(yt_url)}" target="_blank" rel="noopener">▶ 原片</a>
    </div>
    <div class="live-sub-stage" id="liveSubStage">
      <div class="dock-row" style="justify-content:space-between;margin-bottom:4px;">
        <span style="font-size:0.72rem;color:#94a3b8;" id="liveIdx">即時同步字幕</span>
        <button class="dock-btn" type="button" onclick="document.getElementById('liveSubStage').classList.toggle('blind')">👁 盲聽模糊</button>
      </div>
      <div class="live-sub-text" id="liveSubText">點擊下方任一句字幕即可跳播</div>
    </div>
    <div class="dock-row">
      <button class="dock-btn" type="button" onclick="stepSec(-3)">⏪ -3s</button>
      <button class="dock-btn" type="button" onclick="replayCue()">🔁 重播這句</button>
      <button class="dock-btn" type="button" onclick="stepSec(3)">⏩ +3s</button>
      <button class="dock-btn" type="button" id="loopBtn" onclick="toggleLoop()">🔒 單句循環</button>
      <button class="dock-btn" type="button" onclick="setRate(0.75)">0.75×</button>
      <button class="dock-btn active" type="button" onclick="setRate(1)">1.0×</button>
    </div>
    <h1 class="video-heading">{html.escape(heading)}</h1>
    <div style="font-size:0.76rem;color:#94a3b8;">頻道：{html.escape(channel)}</div>
    <div class="video-desc">{html.escape(desc)}</div>
    <div class="dock-row" id="chapterBar"></div>
    <div class="dock-row">
      <button class="dock-btn" type="button" onclick="setPane(360)">精簡</button>
      <button class="dock-btn" type="button" onclick="setPane(460)">標準</button>
      <button class="dock-btn" type="button" onclick="setPane(580)">寬版</button>
      <button class="dock-btn active" type="button" onclick="setPane('half')">超寬 (半螢幕)</button>
      <button class="dock-btn" type="button" onclick="document.getElementById('splitLayout').classList.toggle('video-hidden')">收合</button>
    </div>
  </aside>

  <main>
    <section class="sec-block" id="sec-subtitles">
      <h2>🎬 全片互動同步字幕（共 {len(subs)} 句｜{lang_full}＋繁體中文）</h2>
      <input id="subSearch" type="search" placeholder="搜尋字幕關鍵字…" oninput="renderSubs()" style="width:100%;padding:7px 10px;border:1px solid #cbd5e1;border-radius:6px;margin-bottom:8px;">
      <div class="sub-list" id="subList"></div>
    </section>
    <section class="sec-block" id="sec-vocab"><h2>1️⃣ 核心生字</h2><div id="vocabMount"></div></section>
    <section class="sec-block" id="sec-phrases"><h2>2️⃣ 必背片語</h2><div id="phrasesMount"></div></section>
    <section class="sec-block" id="sec-sents"><h2>3️⃣ 實戰例句</h2><div id="sentsMount"></div></section>
  </main>
</div>

<script src="../tts-engine.js?v=1.5" charset="utf-8"></script>
<script>
const VIDEO_ID = {json.dumps(video_id, ensure_ascii=False)};
const LANG_SHORT = {json.dumps(lang_short, ensure_ascii=False)};
const LANG_FULL = {json.dumps(lang_full, ensure_ascii=False)};
const CHAPTERS = {json.dumps(chapters, ensure_ascii=False)};
const VOCAB = {json.dumps(vocab, ensure_ascii=False)};
const PHRASES = {json.dumps(phrases, ensure_ascii=False)};
const SENTS = {json.dumps(sents, ensure_ascii=False)};
const SUBS = {json.dumps(subs, ensure_ascii=False)};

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

// 渲染章節快跳
document.getElementById("chapterBar").innerHTML = CHAPTERS.map(
  (c) => `<button class="dock-btn" type="button" onclick="seekTo(${{c[0]}})">⏱ ${{c[1]}}</button>`
).join("");

// 渲染單字 / 片語 / 例句
document.getElementById("vocabMount").innerHTML = VOCAB.map((g) =>
  `<h3 style="margin:10px 0 8px;font-size:0.94rem;">${{g.group}}</h3><div class="vocab-grid">` +
  g.items.map((it) => `
    <div class="vocab-card" data-lv="${{it[2]}}">
      <div><strong class="v-en">${{rubyHtml(it[0])}}</strong> <span class="v-pos">${{it[1]}}</span> <span class="tag">${{it[2]}}</span></div>
      <div class="v-jp jp-text" style="margin:4px 0;">${{rubyHtml(it[3])}}</div>
      <div class="v-zh zh-text" style="color:#475569;font-size:0.86rem;">${{it[4]}}</div>
    </div>`).join("") + `</div>`
).join("");

document.getElementById("phrasesMount").innerHTML = PHRASES.map((p) => `
  <div class="phrase-card" data-lv="${{p[1]}}">
    <div class="lang-row"><span class="tag">${{p[1]}}</span><span class="en-text"><strong>${{rubyHtml(p[0])}}</strong></span></div>
    <div class="lang-row"><span class="jp-text">${{rubyHtml(p[2])}}</span></div>
    <div class="lang-row"><span class="zh-text" style="color:#475569;">${{p[3]}}</span></div>
    ${{p[4] ? `<div style="font-size:0.82rem;color:#64748b;margin-top:4px;">💡 ${{p[4]}}</div>` : ""}}
  </div>`).join("");

document.getElementById("sentsMount").innerHTML = SENTS.map((s) => `
  <div class="sent-card" data-lv="${{s[1]}}">
    <div style="font-size:0.8rem;font-weight:800;color:var(--primary);margin-bottom:4px;">${{s[0]}} · ${{s[1]}}</div>
    <div class="lang-row"><span class="en-text"><strong>${{rubyHtml(s[2])}}</strong></span>
      <button class="speak-btn" onclick="speakText(${{JSON.stringify(plainRuby(s[2]))}}, {json.dumps('ja-JP' if is_jp else 'en-US')}, ${{JSON.stringify(kanaRuby(s[2]))}}, this)">🔊 發音</button></div>
    <div class="lang-row"><span class="jp-text">${{rubyHtml(s[3])}}</span>
      <button class="speak-btn" onclick="speakText(${{JSON.stringify(plainRuby(s[3]))}}, {json.dumps('en-US' if is_jp else 'ja-JP')}, ${{JSON.stringify(kanaRuby(s[3]))}}, this)">🔊 對照</button></div>
    <div class="lang-row"><span class="zh-text" style="color:#475569;">${{s[4]}}</span></div>
    ${{s[5] ? `<div style="font-size:0.82rem;color:#64748b;margin-top:4px;">💡 ${{s[5]}}</div>` : ""}}
  </div>`).join("");

// 互動同步字幕
let player = null, activeIdx = -1, loopCue = false, subFs = 20;
function renderSubs() {{
  const q = (document.getElementById("subSearch").value || "").trim().toLowerCase();
  document.getElementById("subList").innerHTML = SUBS.map((c, i) => {{
    if (q && !c[2].toLowerCase().includes(q) && !(c[4] || "").toLowerCase().includes(q)) return "";
    return `<div class="sub-item" id="sub-${{i}}" onclick="seekTo(${{c[0]}})">
      <span class="sub-time">${{fmtTime(c[0])}}</span>
      <div><div>${{c[2]}}</div>${{c[4] ? `<div style="font-size:0.85em;color:#64748b;">${{c[4]}}</div>` : ""}}</div>
    </div>`;
  }}).join("");
}}
renderSubs();

function seekTo(sec) {{ if (player && player.seekTo) {{ player.seekTo(sec, true); player.playVideo(); }} }}
function stepSec(d) {{ if (player && player.getCurrentTime) seekTo(Math.max(0, player.getCurrentTime() + d)); }}
function replayCue() {{ if (activeIdx >= 0) seekTo(SUBS[activeIdx][0]); }}
function toggleLoop() {{ loopCue = !loopCue; document.getElementById("loopBtn").classList.toggle("active", loopCue); }}
function setRate(r) {{ if (player && player.setPlaybackRate) player.setPlaybackRate(r); }}
function setPane(w) {{
  const el = document.getElementById("splitLayout");
  el.classList.remove("video-hidden", "pane-half");
  if (w === "half") el.classList.add("pane-half");
  else document.documentElement.style.setProperty("--pane-w", w + "px");
}}
function adjSubFs(d) {{ subFs = Math.max(12, Math.min(32, subFs + d)); document.documentElement.style.setProperty("--sub-fs", subFs + "px"); }}
function toggleFull() {{
  const st = document.getElementById("videoStage");
  if (document.fullscreenElement) document.exitFullscreen(); else st.requestFullscreen && st.requestFullscreen();
}}
document.getElementById("subPosSlider").addEventListener("input", (e) => {{
  document.documentElement.style.setProperty("--sub-bottom", e.target.value + "%");
}});

window.onYouTubeIframeAPIReady = function() {{
  if (!VIDEO_ID) return;
  player = new YT.Player("ytPlayer", {{
    videoId: VIDEO_ID,
    playerVars: {{ rel: 0, modestbranding: 1, playsinline: 1 }},
    events: {{
      onReady: () => setInterval(() => {{
        if (!player || !player.getCurrentTime) return;
        const t = player.getCurrentTime();
        if (loopCue && activeIdx >= 0 && t >= SUBS[activeIdx][1]) {{ player.seekTo(SUBS[activeIdx][0], true); return; }}
        const idx = SUBS.findIndex((c) => t >= c[0] && t <= c[1] + 0.35);
        if (idx !== -1 && idx !== activeIdx) {{
          activeIdx = idx;
          const c = SUBS[idx];
          document.getElementById("liveIdx").textContent = `第 ${{idx + 1}} / ${{SUBS.length}} 句 · ${{fmtTime(c[0])}}`;
          document.getElementById("liveSubText").innerHTML = `<div>${{c[2]}}</div><div style="color:#fde68a;font-size:0.88em;">${{c[4] || ""}}</div>`;
          document.getElementById("subOverlay").innerHTML = `${{c[2]}}${{c[4] ? `<span class="ov-zh">${{c[4]}}</span>` : ""}}`;
          document.querySelectorAll(".sub-item.active").forEach((n) => n.classList.remove("active"));
          const row = document.getElementById("sub-" + idx);
          if (row) row.classList.add("active");
        }}
      }}, 250)
    }}
  }});
}};
const tag = document.createElement("script");
tag.src = "https://www.youtube.com/iframe_api";
document.head.appendChild(tag);
</script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="將精簡 JSON＋時間軸自動組裝為標準雙語 HTML 教材")
    parser.add_argument("spec_json", help="AI 產出的精簡 JSON 檔路徑")
    parser.add_argument("--timed", help="fetch_subs.py / transcribe_fallback.py 產出的 .timed.json 路徑")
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
    out_path.write_text(render_html(spec, timed), encoding="utf-8")
    print(f"✅ 已組裝標準雙語教材：{out_path}")

    if args.auto_sync:
        subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "generate_rss.py")], check=True)
        subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "build_cards.py")], check=True)
        print("🔄 已同步更新 rss.xml 與 cards.json！")


if __name__ == "__main__":
    main()
