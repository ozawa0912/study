/**
 * 雙語學習手札 — 專輯閃卡雲端同步＋自訂卡片後端（Google Apps Script v2.0）
 *
 * 功能：
 * 1. flashcard_progress 工作表：以 (user_id, deck_id) 跨裝置同步記憶進度。
 * 2. custom_cards 工作表：儲存使用者在教材頁反白加入的自訂單字／片語與雙語例句。
 * 3. 內建 Google LanguageApp.translate 免費自動翻譯（英→繁中、英→日，免 API Key）。
 *
 * 更新部署步驟（若之前已部署過，務必「建立新版本」才會套用新版程式碼！）：
 * 1. 打開你的 Google 試算表 →「擴充功能」→「Apps Script」。
 * 2. 將本檔案全部程式碼貼入 Code.gs（完全覆蓋舊內容）並儲存。
 * 3. 點右上角「部署」→「管理部署作業」→ 點右上角鉛筆圖示「編輯」：
 *    - 版本選擇「建立新版本」
 *    - 按「部署」（網址會維持完全不變，不需要改前端設定！）
 */

const SHEET_PROGRESS = "flashcard_progress";
const HEADERS_PROGRESS = [
  "user_id",
  "deck_id",
  "known_count",
  "unknown_count",
  "device_info",
  "updated_at",
  "progress_json"
];

const SHEET_CUSTOM = "custom_cards";
const HEADERS_CUSTOM = [
  "id",
  "user_id",
  "deck_id",
  "en",
  "zh",
  "jp",
  "ex_en",
  "ex_jp",
  "ex_zh",
  "source_title",
  "source_url",
  "created_at"
];

function getOrCreateSheet(name, headers) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sheet = ss.getSheetByName(name);
  if (!sheet) {
    sheet = ss.insertSheet(name);
    sheet.appendRow(headers);
    sheet.setFrozenRows(1);
  }
  return sheet;
}

function jsonOut(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function formatNowTaipei() {
  return Utilities.formatDate(new Date(), "Asia/Taipei", "yyyy-MM-dd HH:mm:ss");
}

function safeTranslate(text, src, tgt) {
  const s = String(text || "").trim();
  if (!s) return "";
  try {
    return LanguageApp.translate(s, src, tgt) || "";
  } catch (_) {
    return "";
  }
}

function findProgressRow(sheet, userId, deckId) {
  const lastRow = sheet.getLastRow();
  if (lastRow < 2) return -1;
  const keys = sheet.getRange(2, 1, lastRow - 1, 2).getValues();
  for (let i = 0; i < keys.length; i++) {
    if (String(keys[i][0]) === userId && String(keys[i][1]) === deckId) {
      return i + 2;
    }
  }
  return -1;
}

function getCustomCards(userId, deckId) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName(SHEET_CUSTOM);
  if (!sheet || sheet.getLastRow() < 2) return [];
  const rows = sheet.getRange(2, 1, sheet.getLastRow() - 1, HEADERS_CUSTOM.length).getValues();
  const out = [];
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    if (String(r[1]) === userId && String(r[2]) === deckId) {
      const en = String(r[3] || "").trim();
      if (!en) continue;
      const exEn = String(r[6] || "").trim();
      const exJp = String(r[7] || "").trim();
      const exZh = String(r[8] || "").trim();
      out.push({
        id: String(r[0]),
        t: en.indexOf(" ") >= 0 ? "p" : "v",
        en: en,
        pos: "",
        lv: "自訂",
        zh: String(r[4] || ""),
        jp: String(r[5] || ""),
        ex: exEn ? [exEn, exJp, exZh] : null,
        src_title: String(r[9] || "教材自訂"),
        src_url: String(r[10] || ""),
        created_at: String(r[11] || ""),
        custom: true
      });
    }
  }
  return out;
}

function doGet(e) {
  try {
    const p = (e && e.parameter) || {};
    const userId = String(p.user_id || "").trim();
    const deckId = String(p.deck_id || "").trim();
    if (!userId || !deckId) {
      return jsonOut({ ok: false, error: "missing user_id or deck_id" });
    }
    const sheet = getOrCreateSheet(SHEET_PROGRESS, HEADERS_PROGRESS);
    const rowIdx = findProgressRow(sheet, userId, deckId);
    let progress = {};
    let updatedAt = "";
    let found = false;
    if (rowIdx !== -1) {
      found = true;
      const rawJson = sheet.getRange(rowIdx, 7).getValue();
      updatedAt = String(sheet.getRange(rowIdx, 6).getValue() || "");
      try {
        progress = rawJson ? JSON.parse(String(rawJson)) : {};
      } catch (_) {
        progress = {};
      }
    }
    const customCards = getCustomCards(userId, deckId);
    return jsonOut({
      ok: true,
      found: found,
      updated_at: updatedAt,
      progress: progress,
      custom_cards: customCards
    });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err) });
  }
}

function doPost(e) {
  const body = e && e.postData && e.postData.contents ? JSON.parse(e.postData.contents) : {};
  const action = String(body.action || "save").trim();

  // 1. 預覽自動翻譯（不寫入試算表，免上鎖，回應最快）
  if (action === "preview_card") {
    try {
      const en = String(body.en || "").trim();
      const exEn = String(body.ex_en || "").trim();
      const existingExZh = String(body.ex_zh || "").trim();
      if (!en) return jsonOut({ ok: false, error: "missing en" });
      return jsonOut({
        ok: true,
        zh: safeTranslate(en, "en", "zh-TW"),
        jp: safeTranslate(en, "en", "ja"),
        ex_zh: existingExZh || (exEn ? safeTranslate(exEn, "en", "zh-TW") : ""),
        ex_jp: exEn ? safeTranslate(exEn, "en", "ja") : ""
      });
    } catch (err) {
      return jsonOut({ ok: false, error: String(err) });
    }
  }

  const lock = LockService.getScriptLock();
  try {
    lock.waitLock(10000);
    const userId = String(body.user_id || "").trim();
    const deckId = String(body.deck_id || "").trim();
    if (!userId || !deckId) {
      return jsonOut({ ok: false, error: "missing user_id or deck_id" });
    }

    // 2. 新增自訂閃卡
    if (action === "add_card") {
      const en = String(body.en || "").trim();
      if (!en) return jsonOut({ ok: false, error: "missing en" });
      const zh = String(body.zh || "").trim() || safeTranslate(en, "en", "zh-TW");
      const jp = String(body.jp || "").trim() || safeTranslate(en, "en", "ja");
      const exEn = String(body.ex_en || "").trim();
      const exZh = String(body.ex_zh || "").trim() || (exEn ? safeTranslate(exEn, "en", "zh-TW") : "");
      const exJp = String(body.ex_jp || "").trim() || (exEn ? safeTranslate(exEn, "en", "ja") : "");
      const srcTitle = String(body.source_title || "").trim();
      const srcUrl = String(body.source_url || "").trim();
      const now = formatNowTaipei();
      const cardId = "custom_" + Date.now().toString(36) + "_" + Math.floor(Math.random() * 1000);

      const sheet = getOrCreateSheet(SHEET_CUSTOM, HEADERS_CUSTOM);
      sheet.appendRow([cardId, userId, deckId, en, zh, jp, exEn, exJp, exZh, srcTitle, srcUrl, now]);

      return jsonOut({
        ok: true,
        card: {
          id: cardId,
          t: en.indexOf(" ") >= 0 ? "p" : "v",
          en: en,
          pos: "",
          lv: "自訂",
          zh: zh,
          jp: jp,
          ex: exEn ? [exEn, exJp, exZh] : null,
          src_title: srcTitle || "教材自訂",
          src_url: srcUrl,
          created_at: now,
          custom: true
        }
      });
    }

    // 3. 刪除自訂閃卡
    if (action === "delete_card") {
      const cardId = String(body.card_id || "").trim();
      if (!cardId) return jsonOut({ ok: false, error: "missing card_id" });
      const sheet = getOrCreateSheet(SHEET_CUSTOM, HEADERS_CUSTOM);
      const lastRow = sheet.getLastRow();
      if (lastRow >= 2) {
        const rows = sheet.getRange(2, 1, lastRow - 1, 3).getValues();
        for (let i = rows.length - 1; i >= 0; i--) {
          if (String(rows[i][0]) === cardId && String(rows[i][1]) === userId && String(rows[i][2]) === deckId) {
            sheet.deleteRow(i + 2);
            return jsonOut({ ok: true, deleted: true });
          }
        }
      }
      return jsonOut({ ok: true, deleted: false });
    }

    // 4. 儲存記憶進度（預設 save）
    const deviceInfo = String(body.device_info || "").trim();
    const progress = (body.progress && typeof body.progress === "object") ? body.progress : {};
    let known = 0;
    let unknown = 0;
    Object.keys(progress).forEach(function (k) {
      if (progress[k] === "ok") known++;
      else if (progress[k] === "no") unknown++;
    });

    const sheet = getOrCreateSheet(SHEET_PROGRESS, HEADERS_PROGRESS);
    const rowIdx = findProgressRow(sheet, userId, deckId);
    const now = formatNowTaipei();
    const rowData = [userId, deckId, known, unknown, deviceInfo, now, JSON.stringify(progress)];

    if (rowIdx === -1) {
      sheet.appendRow(rowData);
    } else {
      sheet.getRange(rowIdx, 1, 1, HEADERS_PROGRESS.length).setValues([rowData]);
    }
    return jsonOut({ ok: true, known: known, unknown: unknown, updated_at: now });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err) });
  } finally {
    try { lock.releaseLock(); } catch (_) {}
  }
}
