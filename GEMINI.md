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
- **YouTube 影音教材統一規格（固定必做）**：
  - **預設超寬半螢幕**：左右分欄預設開啟 `split-layout pane-half`（左右 50% / 50%），並提供 `精簡 / 標準 / 寬版 / 超寬 (半螢幕) / 收合` 切換與 `position: sticky` 固定播放器。
  - **大字體可拖曳雙語畫面字幕**：於影片疊加 `#videoSubOverlay`（預設 `--sub-fs: 20px`、`bottom: 18%`），支援滑鼠／觸控上下拖曳、`↕ 字幕高度` 滑桿、`A- / A+` 字體縮放（12–32px）、`畫面：外語+中 / 僅外語 / 僅中 / 關閉` 切換與「**⛶ 全螢幕**」（保留自訂字幕）；**禁止在影片或工具列使用 `backdrop-filter`**，左側 `.video-pane` 加 `scrollbar-gutter: stable`，下方即時字幕卡（`.live-sub-stage`）採固定高度防 Edge 抖動。
  - **全片互動同步雙語字幕（外語＋繁體中文）**：透過 YouTube IFrame API 驅動右側「🎬 全片互動同步字幕」（點擊即跳播、自動反白追蹤捲動、分段頁籤、雙語搜尋、單句 `🔁` 循環與 `🔊` 朗讀），播放器下方配 `⏪ -3s`、`🔁 重播這句`、`⏩ +3s`、`🔒 單句循環`、`0.75×–1.25×` 語速與 `👁 盲聽模糊`。
- **本機 MP4＋SRT 教材分流規則**：
  - 若使用者提供本機 `.mp4` 與 `.srt` 字幕檔，一律製作於工作區外層 `local/`（**不放入 `study/`、不上傳 GitHub**），收錄於 `local/index.html`（同採預設超寬半螢幕＋大字體日中雙語同步字幕，多集作品以獨立專輯收錄）。

---

## 4. index 更新時間
- 每次更新 `study/index.html` 時，必須同步修改頁首 `<span id="lastUpdated">` 內的「最後更新：YYYY-MM-DD HH:mm」為當下日期與時間（台北時間）。

## 5. 字幕與章節跳轉
- 新增 YouTube 教材前，先執行 `python study\tools\get_transcript.py <網址> <檔名>` 取得字幕（存於 `study/transcripts/`，含帶時間的 `.timed.txt`）。
- 教材必須保留「影片章節快跳」按鈕與例句 ▶ 時間按鈕（可參考 `youtube_EN/日本旅遊5大昂貴錯誤_KenshoQuest.html`）。
