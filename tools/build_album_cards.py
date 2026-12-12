#!/usr/bin/env python3
"""專輯專屬閃卡產生器（只讀該專輯的 specs，不影響綜合閃卡 cards.json）。

用法：python study/tools/build_album_cards.py <專輯代碼> "<專輯標題>" <specs 資料夾> <教材所在資料夾>
例如：python study/tools/build_album_cards.py comprehensible_input "Comprehensible Input English" study/comprehensible_input/specs youtube_EN

輸出：study/album_cards/<專輯代碼>.html（單檔、資料內嵌；正面僅單字／片語，不含句子）
"""
import sys, json, pathlib, datetime as dt, html

ROOT = pathlib.Path(__file__).resolve().parent.parent
code, title, specs_dir, lesson_dir = sys.argv[1:5]
specs = sorted(pathlib.Path(specs_dir).glob("*.json"))
cards = []
videos = []
for sp in specs:
    s = json.loads(sp.read_text(encoding="utf-8"))
    fn = s["filename"]
    short = s.get("heading") or s.get("title")
    vi = len(videos)
    videos.append({"name": short, "file": f"../{lesson_dir}/{fn}"})
    for g in s.get("vocab", []):
        for it in g["items"]:
            cards.append({"t": "v", "en": it[0], "pos": it[1], "lv": it[2], "jp": it[3], "zh": it[4], "g": g["group"], "v": vi})
    for it in s.get("phrases", []):
        cards.append({"t": "p", "en": it[0], "lv": it[1], "jp": it[2], "zh": it[3], "note": it[4] if len(it) > 4 else "", "v": vi})
seen = set(); uniq = []
for c in cards:  # 同一詞不重複
    k = (c["t"], c["en"].lower().strip())
    if k in seen: continue
    seen.add(k); c["id"] = f"{code}-{len(uniq)}"; uniq.append(c)
now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
tpl = (ROOT / "tools" / "album_cards_template.html").read_text(encoding="utf-8")
out = (tpl.replace("{{TITLE}}", html.escape(title)).replace("{{CODE}}", code).replace("{{NOW}}", now)
          .replace("{{CARDS}}", json.dumps(uniq, ensure_ascii=False, separators=(",", ":")))
          .replace("{{VIDEOS}}", json.dumps(videos, ensure_ascii=False, separators=(",", ":"))))
dest = ROOT / "album_cards"; dest.mkdir(exist_ok=True)
(dest / f"{code}.html").write_text(out, encoding="utf-8")
nv = sum(1 for c in uniq if c["t"] == "v"); npz = len(uniq) - nv
print(f"OK {dest / (code + '.html')} cards={len(uniq)} vocab={nv} phrase={npz} videos={len(videos)}")
