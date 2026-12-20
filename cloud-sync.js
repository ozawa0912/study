/*!
 * 雙語學習手札 — 專輯閃卡雲端同步與自訂卡片模組 (cloud-sync.js v1.2)
 * 以「使用者 ID (user_id) ＋ 閃卡 ID (deck_id)」作為主鍵，串接 Google Apps Script + Google 試算表。
 * 一次 GET 同步載入記憶進度與自訂卡片，並於本機快取以達成 0 延遲開啟。
 */
(function (global) {
  "use strict";

  const CLOUD_SYNC_URL = "https://script.google.com/macros/s/AKfycbwlptd1J4oAEbV_p9U1w_t_QaKV1qrGohM-_8xawizyVtJgxqhnDd2f_MrQJMMufExf/exec";
  const USER_ID_KEY = "bilingual_flashcard_user_id_v1";
  const FAV_DECK_ID = "__favorites__";
  const FAV_KEY_PREFIX = "bilingual_favorites_v1::";
  const FAV_TS_PREFIX = "bilingual_favorites_ts_v1::";

  // 專輯閃卡清單（供教材頁反白加入時選擇目標專輯）
  const KNOWN_DECKS = [
    { id: "japanese_super_immersion", name: "Japanese Super Immersion" },
    { id: "walk_and_talk_jp", name: "Walk and Talk 日語散步" },
    { id: "comprehensible_input", name: "Comprehensible Input English" },
    { id: "interview", name: "名人英語訪談精選" },
    { id: "cooking", name: "名人下廚英語實境" },
    { id: "chibi_maruko_en", name: "櫻桃小丸子 英文版" }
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

  function loadLocalFavorites(userId, opts) {
    const o = opts || {};
    const keyPrefix = o.keyPrefix || FAV_KEY_PREFIX;
    const tsPrefix = o.tsPrefix || FAV_TS_PREFIX;
    const migrateDefault = o.migrateDefault !== false;
    const uid = sanitizeUserId(userId || getUserId());
    const key = keyPrefix + uid;
    const tKey = tsPrefix + uid;
    let items = [];
    let ts = 0;
    try {
      const parsed = JSON.parse(global.localStorage.getItem(key) || "[]");
      if (Array.isArray(parsed)) items = parsed;
      ts = Number(global.localStorage.getItem(tKey) || "0") || 0;
    } catch (_) {}

    if (migrateDefault && uid !== "default") {
      try {
        const legacy = JSON.parse(global.localStorage.getItem(keyPrefix + "default") || "[]");
        if (Array.isArray(legacy) && legacy.length) {
          legacy.forEach(function (it) {
            if (it && !items.some(function (x) { return JSON.stringify(x) === JSON.stringify(it); })) {
              items.unshift(it);
            }
          });
          ts = Date.now();
          global.localStorage.removeItem(keyPrefix + "default");
          global.localStorage.setItem(key, JSON.stringify(items));
          global.localStorage.setItem(tKey, String(ts));
        }
      } catch (_) {}
    }

    return { items: items, ts: ts };
  }

  function saveLocalFavorites(userId, items, ts, opts) {
    const o = opts || {};
    const keyPrefix = o.keyPrefix || FAV_KEY_PREFIX;
    const tsPrefix = o.tsPrefix || FAV_TS_PREFIX;
    const uid = sanitizeUserId(userId || getUserId());
    const cleanItems = Array.isArray(items) ? items : [];
    const stamp = Number(ts || 0) || Date.now();
    try {
      global.localStorage.setItem(keyPrefix + uid, JSON.stringify(cleanItems));
      global.localStorage.setItem(tsPrefix + uid, String(stamp));
    } catch (_) {}
    return { items: cleanItems, ts: stamp };
  }

  function pushFavorites(userId, items, ts, opts) {
    const o = opts || {};
    const deckId = o.deckId || FAV_DECK_ID;
    const uid = setUserId(userId || getUserId());
    const saved = saveLocalFavorites(uid, items, ts, o);
    if (!isEnabled()) {
      return Promise.resolve({ ok: true, localOnly: true, items: saved.items, ts: saved.ts });
    }
    return postJson({
      action: "save",
      user_id: uid,
      deck_id: deckId,
      device_info: getDeviceInfo(),
      progress: { items: saved.items, ts: saved.ts }
    });
  }

  function pullFavorites(userId, opts) {
    const o = opts || {};
    const deckId = o.deckId || FAV_DECK_ID;
    const uid = sanitizeUserId(userId || getUserId());
    const local = loadLocalFavorites(uid, o);
    if (!isEnabled()) {
      return Promise.resolve({ ok: true, items: local.items, ts: local.ts, source: "local" });
    }
    const url =
      CLOUD_SYNC_URL.trim() +
      "?action=load&user_id=" + encodeURIComponent(uid) +
      "&deck_id=" + encodeURIComponent(deckId) +
      "&t=" + Date.now();
    return fetch(url, { method: "GET", cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data && data.ok) {
          const prog = (data.progress && typeof data.progress === "object") ? data.progress : {};
          const cloudItems = Array.isArray(prog.items) ? prog.items : null;
          const cloudTs = Number(prog.ts || 0) || 0;
          if (cloudItems !== null && (cloudTs > local.ts || (local.ts === 0 && local.items.length === 0))) {
            const finalTs = cloudTs || Date.now();
            saveLocalFavorites(uid, cloudItems, finalTs, o);
            return { ok: true, items: cloudItems, ts: finalTs, source: "cloud", updated: true };
          }
          if (local.items.length > 0 && (cloudItems === null || local.ts > cloudTs)) {
            const pushTs = local.ts || Date.now();
            pushFavorites(uid, local.items, pushTs, o).catch(function () {});
            return { ok: true, items: local.items, ts: pushTs, source: "local_pushed" };
          }
          return { ok: true, items: local.items, ts: local.ts, source: "synced" };
        }
        return { ok: false, items: local.items, ts: local.ts, source: "cloud_error" };
      })
      .catch(function () {
        return { ok: false, items: local.items, ts: local.ts, source: "offline" };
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
    deleteCustomCard: deleteCustomCard,
    loadLocalFavorites: loadLocalFavorites,
    saveLocalFavorites: saveLocalFavorites,
    pushFavorites: pushFavorites,
    pullFavorites: pullFavorites
  };
})(window);
