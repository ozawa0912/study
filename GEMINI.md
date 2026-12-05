# 雙語學習手札（study）專案規則（Antigravity 自動載入）

## 1. 每次完成 HTML 新增或修改後的必做自動化流程
每當完成本專案（`study/`）內任何 HTML 檔案的**新增或修改**後，必須自動依序執行以下步驟：

1. **自動更新 `study/index.html` 目錄**：
   - 將新增或更名的 HTML 依所屬主題收錄至 `study/index.html`（維持 4 欄 CNBC 無框緊湊版面，相同單元整合）。
   - 同步更新總篇數、篩選計數與分類計數，並檢查無斷鏈、無漏檔。
2. **自動執行 Git 同步到 GitHub**：
   - 於 `study/` 目錄執行：
     ```bash
     git add -A && git commit -m "update" && git push
     ```
   - 若環境 PATH 尚未載入全域 `git`，可直接使用 `"C:\Program Files\Git\cmd\git.exe"`（已透過 Git Credential Manager 完成授權）。
   - 確認推送成功後於回覆中告知使用者。

---

## 2. 目錄結構與命名規則
- 專案根目錄為 `study/`（含 `index.html`、`tts-engine.js`、`pic/` 與各主題子資料夾）。
- YouTube 影音教材依影片發音語種自動分流：
  - 英文發音 YouTube → 放 `study/youtube_EN/`，首頁放「**影音區（英）**」。
  - 日文發音 YouTube → 放 `study/youtube_JP/`，首頁放「**影音區（日）**」。
- HTML 檔案名稱保持簡短直覺，不加冗長字樣（例如不寫「影片英日雙語教學」）。
- 教材圖片壓縮最佳化後存於 `study/pic/<主題>/`，HTML 使用相對路徑 `../pic/<主題>/...`。

---

## 3. 英日雙語教學與版面標準
- **日本道地用語**：日文單字與例句皆採用真正日本道地用詞，避免生硬英文音譯。
- **自動補充入門例句**：
  - 英文例句達 **B1 以上** → 下方附綠色入門 **A1** 例句與發音（`.a1-row`）。
  - 日文例句達 **N3 以上** → 下方附綠色入門 **N5** 例句與發音（`.n5-row`）。
- **振假名與外掛語音**：
  - 日文漢字 100% 附 `<ruby>漢字<rt>かな</rt></ruby>` 振假名。
  - 所有子目錄 HTML 底部統一引用 `<script src="../tts-engine.js?v=1.5" charset="utf-8"></script>`，日語按鈕採 `speakText(自然日語主音軌, "ja-JP", 純假名備援, this)` 雙軌參數，且確保 `onclick` 零語法錯誤。
- **YouTube 教材版面**：
  - 影片固定於**左上方**（`position: sticky`），內文位於右側寬幅區；向下捲動內文時影片保持固定不動，並提供寬度調整與時間戳記快跳。

---

## 4. index 更新時間
- 每次更新 `study/index.html` 時，必須同步修改頁首 `<span id="lastUpdated">` 內的「最後更新：YYYY-MM-DD HH:mm」為當下日期與時間（台北時間）。

## 5. 字幕與章節跳轉
- 新增 YouTube 教材前，先執行 `python study\tools\get_transcript.py <網址> <檔名>` 取得字幕（存於 `study/transcripts/`，含帶時間的 `.timed.txt`）。
- 教材必須保留「影片章節快跳」按鈕與例句 ▶ 時間按鈕（可參考 `youtube_EN/日本旅遊5大昂貴錯誤_KenshoQuest.html`）。
