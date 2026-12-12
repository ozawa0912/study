/*!
 * 雙語學習手札 — 專輯閃卡雲端同步模組 (cloud-sync.js v1.0)
 * 以「使用者 ID (user_id) ＋ 閃卡 ID (deck_id)」作為主鍵，串接 Google Apps Script + Google 試算表。
 * 只要將部署完成的 Web App URL 填入下方 CLOUD_SYNC_URL，全站所有專輯閃卡即自動啟用跨裝置同步。
 */
(function (global) {
  "use strict";

  // ★ 請將 Google Apps Script 部署後的「網頁應用程式網址」貼在引號內（留空則僅使用本機記錄）
  const CLOUD_SYNC_URL = "https://script.google.com/macros/s/AKfycbwlptd1J4oAEbV_p9U1w_t_QaKV1qrGohM-_8xawizyVtJgxqhnDd2f_MrQJMMufExf/exec";

  const USER_ID_KEY = "bilingual_flashcard_user_id_v1";

  function generateGuestId() {
    const rand = Math.random().toString(36).slice(2, 8);
    return "user_" + rand;
  }

  function sanitizeUserId(raw) {
    return String(raw || "").trim().replace(/\s+/g, "_").slice(0, 40);
  }

  function getDeviceInfo() {
    const ua = (global.navigator && global.navigator.userAgent) || "";
    const isMobile = /Android|iPhone|iPad|iPod|Mobile/i.test(ua);
    return isMobile ? "Mobile" : "Desktop";
  }

  function getUserId() {
    let uid = "";
    try {
      uid = sanitizeUserId(global.localStorage.getItem(USER_ID_KEY));
    } catch (_) {}
    if (!uid) {
      uid = generateGuestId();
      try { global.localStorage.setItem(USER_ID_KEY, uid); } catch (_) {}
    }
    return uid;
  }

  function setUserId(raw) {
    const uid = sanitizeUserId(raw);
    if (!uid) return getUserId();
    try { global.localStorage.setItem(USER_ID_KEY, uid); } catch (_) {}
    return uid;
  }

  function localKey(deckId, userId) {
    return "album-cards-" + deckId + "::" + userId;
  }

  function loadLocalProgress(deckId, userId) {
    try {
      const raw = global.localStorage.getItem(localKey(deckId, userId));
      if (raw) return JSON.parse(raw);
      // 向下相容舊版無 user_id 的本機進度
      const legacy = global.localStorage.getItem("album-cards-" + deckId);
      if (legacy) return JSON.parse(legacy);
    } catch (_) {}
    return {};
  }

  function saveLocalProgress(deckId, userId, prog) {
    try {
      global.localStorage.setItem(localKey(deckId, userId), JSON.stringify(prog || {}));
    } catch (_) {}
  }

  function createSyncController(options) {
    const deckId = options.deckId;
    const onProgressLoaded = options.onProgressLoaded;
    const onStatusChange = options.onStatusChange || function () {};
    let currentUserId = getUserId();
    let saveTimer = null;

    function notify(state, text) {
      onStatusChange(state, text, currentUserId);
    }

    function isEnabled() {
      return Boolean(CLOUD_SYNC_URL && CLOUD_SYNC_URL.trim().startsWith("https://"));
    }

    function pullFromCloud() {
      const localProg = loadLocalProgress(deckId, currentUserId);
      if (!isEnabled()) {
        notify("local", "本機儲存（雲端待設定）");
        onProgressLoaded(localProg, currentUserId);
        return Promise.resolve(localProg);
      }

      notify("syncing", "☁️ 載入雲端進度中...");
      const url =
        CLOUD_SYNC_URL.trim() +
        "?action=load&user_id=" + encodeURIComponent(currentUserId) +
        "&deck_id=" + encodeURIComponent(deckId) +
        "&t=" + Date.now();

      return fetch(url, { method: "GET", cache: "no-store" })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (data && data.ok && data.progress && typeof data.progress === "object") {
            const merged = Object.assign({}, localProg, data.progress);
            saveLocalProgress(deckId, currentUserId, merged);
            notify("ok", "☁️ 已同步（" + currentUserId + "）");
            onProgressLoaded(merged, currentUserId);
            return merged;
          }
          notify("ok", "☁️ 雲端無舊紀錄（" + currentUserId + "）");
          onProgressLoaded(localProg, currentUserId);
          return localProg;
        })
        .catch(function () {
          notify("error", "⚠️ 雲端連線失敗，暫用本機進度");
          onProgressLoaded(localProg, currentUserId);
          return localProg;
        });
    }

    function pushToCloud(prog, immediate) {
      saveLocalProgress(deckId, currentUserId, prog);
      if (!isEnabled()) {
        notify("local", "本機已儲存（雲端待設定）");
        return;
      }
      if (saveTimer) {
        global.clearTimeout(saveTimer);
        saveTimer = null;
      }
      const doSend = function () {
        notify("syncing", "☁️ 上傳中...");
        const payload = JSON.stringify({
          action: "save",
          user_id: currentUserId,
          deck_id: deckId,
          device_info: getDeviceInfo(),
          progress: prog || {}
        });
        fetch(CLOUD_SYNC_URL.trim(), {
          method: "POST",
          headers: { "Content-Type": "text/plain;charset=utf-8" },
          body: payload
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (data && data.ok) {
              notify("ok", "☁️ 已同步（" + currentUserId + "）");
            } else {
              notify("error", "⚠️ 雲端寫入異常，已存本機");
            }
          })
          .catch(function () {
            notify("error", "⚠️ 離線中，已先存本機");
          });
      };

      if (immediate) {
        doSend();
      } else {
        saveTimer = global.setTimeout(doSend, 800);
      }
    }

    function switchUser(newRawId) {
      const nextId = setUserId(newRawId);
      currentUserId = nextId;
      return pullFromCloud();
    }

    return {
      getUserId: function () { return currentUserId; },
      isEnabled: isEnabled,
      pullFromCloud: pullFromCloud,
      pushToCloud: pushToCloud,
      switchUser: switchUser
    };
  }

  global.FlashcardCloudSync = {
    create: createSyncController,
    getUserId: getUserId,
    setUserId: setUserId
  };
})(window);
