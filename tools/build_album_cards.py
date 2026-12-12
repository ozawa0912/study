#!/usr/bin/env python3
"""專輯專屬閃卡產生器（只讀該專輯的 specs 與 examples.json，不影響綜合閃卡 cards.json）。

用法：python study/tools/build_album_cards.py <專輯代碼> "<專輯標題>" <specs 資料夾> <教材所在資料夾> [examples.json 路徑]
例如：python study/tools/build_album_cards.py comprehensible_input "Comprehensible Input English" study/comprehensible_input/specs comprehensible_input

輸出：study/album_cards/<專輯代碼>.html（單檔、資料內嵌；正面僅單字／片語，反面含雙語例句）
"""
import sys, json, pathlib, datetime as dt, html

ROOT = pathlib.Path(__file__).resolve().parent.parent
code, title, specs_dir, lesson_dir = sys.argv[1:5]
specs_path = pathlib.Path(specs_dir)
ex_path = pathlib.Path(sys.argv[5]) if len(sys.argv) > 5 else (specs_path.parent / "examples.json")
examples = {}
if ex_path.is_file():
    raw_ex = json.loads(ex_path.read_text(encoding="utf-8"))
    examples = {k.lower().strip(): v for k, v in raw_ex.items() if isinstance(v, list) and len(v) >= 3}

specs = sorted(specs_path.glob("*.json"))
cards = []
videos = []
for sp in specs:
    s = json.loads(sp.read_text(encoding="utf-8"))
    fn = s["filename"]
    short = s.get("heading") or s.get("title")
    vi = len(videos)
    videos.append({"name": short, "file": s.get("file_href") or f"../{lesson_dir}/{fn}"})
    for g in s.get("vocab", []):
        for it in g["items"]:
            cards.append({"t": "v", "en": it[0], "pos": it[1], "lv": it[2], "jp": it[3], "zh": it[4], "g": g["group"], "v": vi})
    for it in s.get("phrases", []):
        cards.append({"t": "p", "en": it[0], "lv": it[1], "jp": it[2], "zh": it[3], "note": it[4] if len(it) > 4 else "", "v": vi})

seen = set(); uniq = []; ex_hits = 0
for c in cards:
    k = (c["t"], c["en"].lower().strip())
    if k in seen: continue
    seen.add(k)
    c["id"] = f"{code}-{len(uniq)}"
    ex = examples.get(c["en"].lower().strip())
    if ex:
        c["ex"] = ex[:3]
        ex_hits += 1
    uniq.append(c)

now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
tpl = (ROOT / "tools" / "album_cards_template.html").read_text(encoding="utf-8")
out = (tpl.replace("{{TITLE}}", html.escape(title)).replace("{{CODE}}", code).replace("{{NOW}}", now)
          .replace("{{CARDS}}", json.dumps(uniq, ensure_ascii=False, separators=(",", ":")))
          .replace("{{VIDEOS}}", json.dumps(videos, ensure_ascii=False, separators=(",", ":"))))
dest = ROOT / "album_cards"; dest.mkdir(exist_ok=True)
(dest / f"{code}.html").write_text(out, encoding="utf-8")
nv = sum(1 for c in uniq if c["t"] == "v"); npz = len(uniq) - nv
print(f"OK {dest / (code + '.html')} cards={len(uniq)} vocab={nv} phrase={npz} examples={ex_hits}/{len(uniq)} videos={len(videos)}")
