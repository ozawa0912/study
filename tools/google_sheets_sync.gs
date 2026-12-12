/**
 * 雙語學習手札 — 專輯閃卡雲端同步後端（Google Apps Script）
 *
 * 部署步驟（3 分鐘完成）：
 * 1. 開啟一份新的 Google 試算表。
 * 2. 點選上方選單「擴充功能」→「Apps Script」。
 * 3. 將本檔案全部程式碼貼入 Code.gs（覆蓋原有內容）並儲存。
 * 4. 點選右上角「部署」→「新增部署作業」：
 *    - 類型選擇「網頁應用程式」
 *    - 執行身分：「我」
 *    - 誰可以存取：「所有人」
 * 5. 按「部署」並完成授權後，複製產生的「網頁應用程式網址」（https://script.google.com/macros/s/.../exec），
 *    貼到 study/cloud-sync.js 的 CLOUD_SYNC_URL 即可全站生效！
 */

const SHEET_NAME = "flashcard_progress";
const HEADERS = [
  "user_id",
  "deck_id",
  "known_count",
  "unknown_count",
  "device_info",
  "updated_at",
  "progress_json"
];

function getOrCreateSheet() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sheet = ss.getSheetByName(SHEET_NAME);
  if (!sheet) {
    sheet = ss.insertSheet(SHEET_NAME);
    sheet.appendRow(HEADERS);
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

function findRowIndex(sheet, userId, deckId) {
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

function doGet(e) {
  try {
    const p = (e && e.parameter) || {};
    const userId = String(p.user_id || "").trim();
    const deckId = String(p.deck_id || "").trim();
    if (!userId || !deckId) {
      return jsonOut({ ok: false, error: "missing user_id or deck_id" });
    }
    const sheet = getOrCreateSheet();
    const rowIdx = findRowIndex(sheet, userId, deckId);
    if (rowIdx === -1) {
      return jsonOut({ ok: true, found: false, progress: {} });
    }
    const rawJson = sheet.getRange(rowIdx, 7).getValue();
    const updatedAt = sheet.getRange(rowIdx, 6).getValue();
    let progress = {};
    try {
      progress = rawJson ? JSON.parse(String(rawJson)) : {};
    } catch (_) {
      progress = {};
    }
    return jsonOut({ ok: true, found: true, updated_at: String(updatedAt || ""), progress: progress });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err) });
  }
}

function doPost(e) {
  const lock = LockService.getScriptLock();
  try {
    lock.waitLock(10000);
    const body = e && e.postData && e.postData.contents ? JSON.parse(e.postData.contents) : {};
    const userId = String(body.user_id || "").trim();
    const deckId = String(body.deck_id || "").trim();
    const deviceInfo = String(body.device_info || "").trim();
    const progress = (body.progress && typeof body.progress === "object") ? body.progress : {};

    if (!userId || !deckId) {
      return jsonOut({ ok: false, error: "missing user_id or deck_id" });
    }

    let known = 0;
    let unknown = 0;
    Object.keys(progress).forEach(function (k) {
      if (progress[k] === "ok") known++;
      else if (progress[k] === "no") unknown++;
    });

    const sheet = getOrCreateSheet();
    const rowIdx = findRowIndex(sheet, userId, deckId);
    const now = formatNowTaipei();
    const rowData = [userId, deckId, known, unknown, deviceInfo, now, JSON.stringify(progress)];

    if (rowIdx === -1) {
      sheet.appendRow(rowData);
    } else {
      sheet.getRange(rowIdx, 1, 1, HEADERS.length).setValues([rowData]);
    }
    return jsonOut({ ok: true, known: known, unknown: unknown, updated_at: now });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err) });
  } finally {
    try { lock.releaseLock(); } catch (_) {}
  }
}
