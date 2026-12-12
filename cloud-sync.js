/*!
 * 雙語學習手札 — 專輯閃卡雲端同步與自訂卡片模組 (cloud-sync.js v1.2)
 * 以「使用者 ID (user_id) ＋ 閃卡 ID (deck_id)」作為主鍵，串接 Google Apps Script + Google 試算表。
 * 一次 GET 同步載入記憶進度與自訂卡片，並於本機快取以達成 0 延遲開啟。
 */
(function (global) {
  "use strict";

  const CLOUD_SYNC_URL = "https://script.google.com/macros/s/AKfycbwlptd1J4oAEbV_p9U1w_t_QaKV1qrGohM-_8xawizyVtJgxqhnDd2f_MrQJMMufExf/exec";
  const USER_ID_KEY = "bilingual_flashcard_user_id_v1";

  // 專輯閃卡清單（供教材頁反白加入時選擇目標專輯）
  const KNOWN_DECKS = [
    { id: "chibi_maruko_en", name: "櫻桃小丸子 英文版" },
    { id: "comprehensible_input", name: "Comprehensible Input English" }
  ];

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

  function isEnabled() {
    return Boolean(CLOUD_SYNC_URL && CLOUD_SYNC_URL.trim().startsWith("https://"));
  }

  function localProgKey(deckId, userId) {
    return "album-cards-" + deckId + "::" + userId;
  }

  function localCustomKey(deckId, userId) {
    return "album-custom-cards-" + deckId + "::" + userId;
  }

  function loadLocalProgress(deckId, userId) {
    try {
      const raw = global.localStorage.getItem(localProgKey(deckId, userId));
      if (raw) return JSON.parse(raw);
      const legacy = global.localStorage.getItem("album-cards-" + deckId);
      if (legacy) return JSON.parse(legacy);
    } catch (_) {}
    return {};
  }

  function saveLocalProgress(deckId, userId, prog) {
    try {
      global.localStorage.setItem(localProgKey(deckId, userId), JSON.stringify(prog || {}));
    } catch (_) {}
  }

  function loadLocalCustomCards(deckId, userId) {
    try {
      const raw = global.localStorage.getItem(localCustomKey(deckId, userId));
      if (raw) {
        const arr = JSON.parse(raw);
        if (Array.isArray(arr)) return arr;
      }
    } catch (_) {}
    return [];
  }

  function saveLocalCustomCards(deckId, userId, cards) {
    try {
      global.localStorage.setItem(localCustomKey(deckId, userId), JSON.stringify(Array.isArray(cards) ? cards : []));
    } catch (_) {}
  }

  function postJson(payloadObj) {
    if (!isEnabled()) return Promise.reject(new Error("cloud-disabled"));
    return fetch(CLOUD_SYNC_URL.trim(), {
      method: "POST",
      headers: { "Content-Type": "text/plain;charset=utf-8" },
      body: JSON.stringify(payloadObj)
    }).then(function (r) { return r.json(); });
  }

  function previewCard(params) {
    return postJson({
      action: "preview_card",
      en: params.en || "",
      ex_en: params.ex_en || "",
      ex_zh: params.ex_zh || ""
    });
  }

  function addCustomCard(params) {
    const uid = setUserId(params.user_id || getUserId());
    const deckId = params.deck_id;
    return postJson({
      action: "add_card",
      user_id: uid,
      deck_id: deckId,
      en: params.en || "",
      zh: params.zh || "",
      jp: params.jp || "",
      ex_en: params.ex_en || "",
      ex_jp: params.ex_jp || "",
      ex_zh: params.ex_zh || "",
      source_title: params.source_title || "",
      source_url: params.source_url || ""
    }).then(function (data) {
      if (data && data.ok && data.card) {
        const cached = loadLocalCustomCards(deckId, uid);
        cached.push(data.card);
        saveLocalCustomCards(deckId, uid, cached);
      }
      return data;
    });
  }

  function deleteCustomCard(deckId, cardId, userId) {
    const uid = sanitizeUserId(userId || getUserId());
    const cached = loadLocalCustomCards(deckId, uid).filter(function (c) { return c.id !== cardId; });
    saveLocalCustomCards(deckId, uid, cached);
    return postJson({
      action: "delete_card",
      user_id: uid,
      deck_id: deckId,
      card_id: cardId
    });
  }

  function createSyncController(options) {
    const deckId = options.deckId;
    const onProgressLoaded = options.onProgressLoaded;
    const onCustomCardsLoaded = options.onCustomCardsLoaded || function () {};
    const onStatusChange = options.onStatusChange || function () {};
    let currentUserId = getUserId();
    let saveTimer = null;

    function notify(state, text) {
      onStatusChange(state, text, currentUserId);
    }

    function pullFromCloud() {
      const localProg = loadLocalProgress(deckId, currentUserId);
      const localCustom = loadLocalCustomCards(deckId, currentUserId);
      // 先立即用本機快取渲染（0 延遲）
      onCustomCardsLoaded(localCustom, currentUserId);
      onProgressLoaded(localProg, currentUserId);

      if (!isEnabled()) {
        notify("local", "本機儲存（雲端待設定）");
        return Promise.resolve({ progress: localProg, custom_cards: localCustom });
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
          if (data && data.ok) {
            const merged = Object.assign({}, localProg, (data.progress && typeof data.progress === "object") ? data.progress : {});
            saveLocalProgress(deckId, currentUserId, merged);
            const cloudCustom = Array.isArray(data.custom_cards) ? data.custom_cards : localCustom;
            saveLocalCustomCards(deckId, currentUserId, cloudCustom);
            onCustomCardsLoaded(cloudCustom, currentUserId);
            onProgressLoaded(merged, currentUserId);
            const extra = cloudCustom.length ? ("・" + cloudCustom.length + " 自訂") : "";
            notify("ok", "☁️ 已同步（" + currentUserId + extra + "）");
            return { progress: merged, custom_cards: cloudCustom };
          }
          notify("ok", "☁️ 雲端無舊紀錄（" + currentUserId + "）");
          return { progress: localProg, custom_cards: localCustom };
        })
        .catch(function () {
          notify("error", "⚠️ 雲端連線失敗，暫用本機進度");
          return { progress: localProg, custom_cards: localCustom };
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
        postJson({
          action: "save",
          user_id: currentUserId,
          deck_id: deckId,
          device_info: getDeviceInfo(),
          progress: prog || {}
        })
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

    function removeCustomCard(cardId) {
      return deleteCustomCard(deckId, cardId, currentUserId);
    }

    return {
      getUserId: function () { return currentUserId; },
      isEnabled: isEnabled,
      pullFromCloud: pullFromCloud,
      pushToCloud: pushToCloud,
      switchUser: switchUser,
      removeCustomCard: removeCustomCard
    };
  }

  global.FlashcardCloudSync = {
    create: createSyncController,
    getUserId: getUserId,
    setUserId: setUserId,
    isEnabled: isEnabled,
    getKnownDecks: function () { return KNOWN_DECKS.slice(); },
    previewCard: previewCard,
    addCustomCard: addCustomCard,
    deleteCustomCard: deleteCustomCard
  };
})(window);
