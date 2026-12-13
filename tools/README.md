# 雙語學習手札｜工具與日常作業速查手冊

> AI 每次開啟新對話會自動讀取根目錄 `AGENTS.md` 與 `study/GEMINI.md`；本檔供使用者快速查閱各項工具的操作方式。

---

## 1. 本機影片自動產出字幕與翻譯（可拖曳單檔／多檔／整個資料夾）

- **`MP4轉SRT字幕工具.bat`**（呼叫 `mp4_to_srt.py`）
  1. 把單支 `.mp4`、多支 `.mp4` 或整個影片資料夾**拖曳**到 `.bat` 圖示上放開（或雙擊挑檔）。
  2. 依提示選擇語種（自動／日文／英文）、辨識模型（`small`／`base.en`／`medium`）、是否順便自動翻譯 `*tw.srt`。
  3. 預設會自動略過已經有 `.srt` / `*tw.srt` 的檔案，可安心重複拖曳接續未完成項目。

- **`翻譯SRT字幕工具.bat`**（呼叫 `translate_srt.py`）
  1. 把單個或多個 `.srt`（或資料夾）**拖曳**到 `.bat` 圖示上放開。
  2. 選擇來源語種與輸出格式（純繁體中文 `*tw.srt` 或雙語對照）。

---

## 2. 專輯雙語教材與專屬閃卡製作流程

1. **取得字幕**：
   - YouTube：`study\tools\.venv\Scripts\python.exe study\tools\fetch_subs.py "<網址>"`（無 CC 字幕時用 `transcribe_fallback.py`）。
2. **撰寫教材規格與雙語例句**：
   - 將每課規格存於 `study/<專輯資料夾>/specs/*.json`（指定 `"out_dir": "<專輯資料夾>"`）。
   - 將所有單字／片語的雙語例句存於 `study/<專輯資料夾>/examples.json`。
3. **組裝雙語 HTML 教材**：
   ```powershell
   study\tools\.venv\Scripts\python.exe study\tools\build_yt_lesson.py <spec.json> --timed <timed.json> --auto-zh
   ```
4. **產生／更新專輯專屬閃卡**（不影響舊版 `cards.json`）：
   ```powershell
   study\tools\.venv\Scripts\python.exe study\tools\build_album_cards.py <專輯代碼> "<專輯標題>" study\<專輯>\specs study\<專輯>
   ```
5. **收錄至 `study/index.html` 並推送 GitHub**：
   - 獨立專輯閃卡連結放在該專輯下拉選單正上方（`.album-card-link`，`target="_blank" rel="noopener"`）。
   - 更新篇數、分類計數與頁首 `最後更新` 時間後 `git add -A && git commit && git push`。

---

## 3. 櫻桃小丸子英文版接續進度
- 已完成集數與待做清單記錄於：`study/chibi_maruko_en/done_list.md` 與 `study/chibi_maruko_en/playlist_tracker.json`。
- 下次開新對話只要說「**接著做小丸子下一批 5 集**」，AI 就會直接讀取進度檔往下接續。

---

## 4. Google 試算表雲端同步與反白加卡
- 前端模組：`study/cloud-sync.js`、`study/add-to-flashcard.js`
- 後端腳本：`study/tools/google_sheets_sync.gs`
- 閃卡以「`使用者 ID` ＋ `閃卡 ID`」同步進度與自訂卡片；在任何教材頁反白英文單字／片語按右鍵即可「🃏 加入專輯閃卡」。
