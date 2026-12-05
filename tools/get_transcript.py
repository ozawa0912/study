"""用法: python tools/get_transcript.py <YouTube網址或ID> <輸出檔名(不含副檔名)> [語言代碼]
未指定語言時：優先「影片原始語言」字幕(人工字幕優先於自動產生)；存到 transcripts/<檔名>.txt"""
import re, sys, pathlib
from youtube_transcript_api import YouTubeTranscriptApi

def vid(s):
    m = re.search(r'(?:v=|youtu\.be/|embed/)([\w-]{11})', s)
    return m.group(1) if m else s

url, name = sys.argv[1], sys.argv[2]
lang = sys.argv[3] if len(sys.argv) > 3 else None
api = YouTubeTranscriptApi()
tl = api.list(vid(url))
tracks = list(tl)
print('可用字幕:', ', '.join(f'{t.language_code}{"(自動)" if t.is_generated else "(人工)"}' for t in tracks))
if lang:
    pick = tl.find_transcript([lang])
else:
    # 原始語言：優先人工字幕，其次自動產生字幕；同級依 en > ja > zh 排序
    order = {'en': 0, 'ja': 1, 'zh-TW': 2, 'zh-Hant': 2}
    pick = sorted(tracks, key=lambda t: (t.is_generated, order.get(t.language_code, 9)))[0]
fetched = pick.fetch()
text = ' '.join(s.text.replace('\n', ' ').strip() for s in fetched)
text = re.sub(r'\[(?:music|Music|音樂)\]', '', text)
text = re.sub(r'\s+', ' ', text).strip()
out = pathlib.Path(__file__).resolve().parent.parent / 'transcripts'
out.mkdir(exist_ok=True)
(out / f'{name}.txt').write_text(text, encoding='utf-8')
# 同時輸出帶時間版（供章節跳轉與例句時間按鈕使用），每約 15 秒合併為一行
lines, buf, start = [], [], 0
for s in fetched:
    if not buf:
        start = int(s.start)
    buf.append(s.text.replace('\n', ' ').strip())
    if s.start + s.duration - start >= 15:
        lines.append(f'[{start // 60}:{start % 60:02d}] ' + ' '.join(buf)); buf = []
if buf:
    lines.append(f'[{start // 60}:{start % 60:02d}] ' + ' '.join(buf))
(out / f'{name}.timed.txt').write_text('\n'.join(lines), encoding='utf-8')
print(f'採用={pick.language_code} 字數={len(text)} -> transcripts/{name}.txt 與 {name}.timed.txt')
