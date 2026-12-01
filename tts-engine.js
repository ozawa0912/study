/*!
 * 雙語學習手札 — 全站共用外掛式高音質語音引擎 (tts-engine.js)
 * 三層智慧備援：
 *   1. Google 雲端語音（標準英／日語，支援長句自動分段與無延遲中斷）
 *   2. Chrome / Edge Natural 神經網路語音（Web Speech API 高品質排序）
 *   3. 離線純假名本機備援（無網路亦可穩定發音，避免漢字誤讀）
 *
 * 使用方式：於 HTML 檔案 </body> 前引入：
 *   根目錄 HTML：<script src="./tts-engine.js"></script>
 *   子資料夾 HTML：<script src="../tts-engine.js"></script>
 */
(function (global) {
  "use strict";

  const STORAGE_ENGINE_KEY = "bilingual_tts_engine_mode";
  const STORAGE_RATE_KEY = "bilingual_tts_speech_rate";

  let engineMode = loadStorage(STORAGE_ENGINE_KEY, "auto");
  let speechRate = parseFloat(loadStorage(STORAGE_RATE_KEY, "1.0"));
  if (isNaN(speechRate) || speechRate < 0.5 || speechRate > 1.5) speechRate = 1.0;

  let cachedVoices = [];
  let activeAudio = null;
  let activeUtterance = null;
  let activeBtn = null;
  let playSessionId = 0;

  function loadStorage(key, fallback) {
    try {
      const val = global.localStorage && global.localStorage.getItem(key);
      return val !== null ? val : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function saveStorage(key, value) {
    try {
      if (global.localStorage) global.localStorage.setItem(key, String(value));
    } catch (_) {}
  }

  /* ---------------------------------------------------------
   * 1. 語音偵測與排序（優先 Microsoft Natural / Google / Apple Enhanced）
   * --------------------------------------------------------- */
  function refreshVoices() {
    if (!("speechSynthesis" in global)) return [];
    cachedVoices = global.speechSynthesis.getVoices() || [];
    updateStatusBadge("ready");
    return cachedVoices;
  }

  function scoreVoice(voice, langPrefix, preferLocalOnly) {
    const vLang = (voice.lang || "").toLowerCase().replace("_", "-");
    const vName = (voice.name || "").toLowerCase();
    if (!vLang.startsWith(langPrefix)) return -1;

    if (preferLocalOnly && voice.localService === false) {
      // 離線模式仍保留低分，但遠低於本機語音
      return 10;
    }

    let score = 50;

    // 精確地區加分
    if (langPrefix === "en" && (vLang === "en-us" || vLang === "en-gb")) score += 20;
    if (langPrefix === "ja" && vLang === "ja-jp") score += 20;

    if (preferLocalOnly) {
      if (voice.localService) score += 100;
      if (vName.includes("kyoko") || vName.includes("haruka") || vName.includes("ayumi")) score += 15;
      if (vName.includes("samantha") || vName.includes("zira") || vName.includes("david")) score += 15;
      return score;
    }

    // 神經網路 / 雲端高品質語音優先排序
    if (vName.includes("natural") && vName.includes("online")) score += 150;
    else if (vName.includes("natural")) score += 130;
    else if (vName.includes("neural")) score += 125;
    else if (vName.startsWith("google ")) score += 115;
    else if (vName.includes("siri") || vName.includes("enhanced") || vName.includes("premium")) score += 100;
    else if (vName.includes("nanami") || vName.includes("keita") || vName.includes("aria") || vName.includes("jenny") || vName.includes("guy")) score += 90;
    else if (vName.includes("kyoko") || vName.includes("o-ren") || vName.includes("samantha")) score += 60;

    if (voice.default) score += 5;
    return score;
  }

  function pickBestVoice(lang, preferLocalOnly) {
    if (cachedVoices.length === 0) refreshVoices();
    const prefix = normalizeLangPrefix(lang);
    let best = null;
    let bestScore = -1;

    for (let i = 0; i < cachedVoices.length; i++) {
      const s = scoreVoice(cachedVoices[i], prefix, preferLocalOnly);
      if (s > bestScore) {
        bestScore = s;
        best = cachedVoices[i];
      }
    }
    return best;
  }

  function hasNeuralVoice() {
    if (cachedVoices.length === 0 && "speechSynthesis" in global) {
      cachedVoices = global.speechSynthesis.getVoices() || [];
    }
    return cachedVoices.some(function (v) {
      const n = (v.name || "").toLowerCase();
      return n.includes("natural") || n.includes("neural") || n.startsWith("google ");
    });
  }

  function normalizeLangPrefix(lang) {
    const raw = String(lang || "en-US").toLowerCase().trim();
    if (raw.startsWith("ja") || raw.startsWith("jp")) return "ja";
    if (raw.startsWith("zh")) return "zh";
    return "en";
  }

  function normalizeFullLang(lang) {
    const prefix = normalizeLangPrefix(lang);
    if (prefix === "ja") return "ja-JP";
    if (prefix === "zh") return "zh-TW";
    return (lang && String(lang).toLowerCase().startsWith("en-gb")) ? "en-GB" : "en-US";
  }

  /* ---------------------------------------------------------
   * 2. 長句分段工具（Google 雲端 TTS 單段上限約 200 字元）
   * --------------------------------------------------------- */
  function splitTextForGoogle(text, maxLen) {
    const limit = maxLen || 160;
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean) return [];
    if (clean.length <= limit) return [clean];

    const parts = clean.match(/[^.!?。！？、,;；]+[.!?。！？、,;；]*/g) || [clean];
    const chunks = [];
    let buf = "";

    for (let i = 0; i < parts.length; i++) {
      const p = parts[i].trim();
      if (!p) continue;
      if ((buf + (buf ? " " : "") + p).length <= limit) {
        buf = buf ? (buf + " " + p) : p;
      } else {
        if (buf) chunks.push(buf);
        if (p.length <= limit) {
          buf = p;
        } else {
          // 單句過長時依空白或固定長度切分
          let remain = p;
          while (remain.length > limit) {
            let cut = remain.lastIndexOf(" ", limit);
            if (cut < Math.floor(limit * 0.5)) cut = limit;
            chunks.push(remain.slice(0, cut).trim());
            remain = remain.slice(cut).trim();
          }
          buf = remain;
        }
      }
    }
    if (buf) chunks.push(buf);
    return chunks;
  }

  /* ---------------------------------------------------------
   * 3. 播放控制與按鈕高亮
   * --------------------------------------------------------- */
  function clearHighlight() {
    if (activeBtn) {
      activeBtn.classList.remove("speaking", "tts-speaking");
      activeBtn = null;
    }
  }

  function setHighlight(btnEl) {
    clearHighlight();
    if (btnEl && btnEl.classList) {
      activeBtn = btnEl;
      btnEl.classList.add("speaking", "tts-speaking");
    }
  }

  function stopAllPlayback() {
    playSessionId++;
    if (activeAudio) {
      try {
        activeAudio.onended = null;
        activeAudio.onerror = null;
        activeAudio.oncanplaythrough = null;
        activeAudio.pause();
        activeAudio.removeAttribute("src");
        activeAudio.load();
      } catch (_) {}
      activeAudio = null;
    }
    if ("speechSynthesis" in global) {
      try {
        global.speechSynthesis.cancel();
      } catch (_) {}
    }
    activeUtterance = null;
    clearHighlight();
    updateStatusBadge("ready");
  }

  /* ---------------------------------------------------------
   * 4. Tier 1：Google 雲端語音（HTMLAudioElement）
   * --------------------------------------------------------- */
  function playGoogleCloudChunks(chunks, tl, sessionId) {
    return new Promise(function (resolve, reject) {
      if (global.navigator && global.navigator.onLine === false) {
        reject(new Error("offline"));
        return;
      }

      let idx = 0;

      function nextChunk() {
        if (sessionId !== playSessionId) {
          resolve("cancelled");
          return;
        }
        if (idx >= chunks.length) {
          resolve("done");
          return;
        }

        const chunk = chunks[idx++];
        const url =
          "https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob&tl=" +
          encodeURIComponent(tl) +
          "&q=" +
          encodeURIComponent(chunk);

        const audio = new Audio();
        audio.referrerPolicy = "no-referrer";
        audio.preload = "auto";
        audio.playbackRate = speechRate;
        audio.src = url;
        activeAudio = audio;

        let settled = false;
        const timer = global.setTimeout(function () {
          if (!settled) {
            settled = true;
            try { audio.pause(); } catch (_) {}
            reject(new Error("google-timeout"));
          }
        }, 3000);

        audio.onplaying = function () {
          global.clearTimeout(timer);
          if (sessionId === playSessionId) {
            updateStatusBadge("playing", "☁️ Google 雲端朗讀中");
          }
        };

        audio.onended = function () {
          global.clearTimeout(timer);
          if (settled) return;
          settled = true;
          activeAudio = null;
          nextChunk();
        };

        audio.onerror = function () {
          global.clearTimeout(timer);
          if (settled) return;
          settled = true;
          activeAudio = null;
          reject(new Error("google-error"));
        };

        try {
          const p = audio.play();
          if (p && typeof p.then === "function") {
            p.catch(function (err) {
              global.clearTimeout(timer);
              if (!settled) {
                settled = true;
                activeAudio = null;
                reject(err || new Error("google-play-rejected"));
              }
            });
          }
        } catch (err) {
          global.clearTimeout(timer);
          if (!settled) {
            settled = true;
            activeAudio = null;
            reject(err);
          }
        }
      }

      nextChunk();
    });
  }

  /* ---------------------------------------------------------
   * 5. Tier 2 & 3：Web Speech API（神經網路 / 離線純假名備援）
   * --------------------------------------------------------- */
  function playWebSpeech(text, lang, kanaFallback, preferLocalOnly, sessionId) {
    return new Promise(function (resolve, reject) {
      if (!("speechSynthesis" in global)) {
        reject(new Error("no-speech-synthesis"));
        return;
      }
      if (sessionId !== playSessionId) {
        resolve("cancelled");
        return;
      }

      try {
        global.speechSynthesis.cancel();
        if (global.speechSynthesis.paused) {
          global.speechSynthesis.resume();
        }
      } catch (_) {}

      const prefix = normalizeLangPrefix(lang);
      const fullLang = normalizeFullLang(lang);
      const voice = pickBestVoice(fullLang, preferLocalOnly);

      const utter = new SpeechSynthesisUtterance();
      utter.lang = fullLang;
      utter.rate = speechRate;
      utter.volume = 1.0;

      // 日語優先採用純假名發音字串，徹底避免漢字誤讀
      const spokenText = (prefix === "ja" && kanaFallback) ? kanaFallback : text;
      utter.text = spokenText;
      if (voice) utter.voice = voice;

      utter.onstart = function () {
        if (sessionId !== playSessionId) return;
        const vName = voice ? voice.name : "";
        const isHigh = /natural|neural|^google /i.test(vName);
        if (preferLocalOnly) {
          updateStatusBadge("playing", "💻 離線本機朗讀中");
        } else if (isHigh) {
          updateStatusBadge("playing", "🧠 神經網路朗讀中");
        } else {
          updateStatusBadge("playing", "🔊 系統語音朗讀中");
        }
      };

      utter.onend = function () {
        activeUtterance = null;
        resolve("done");
      };

      utter.onerror = function (ev) {
        activeUtterance = null;
        if (ev && (ev.error === "canceled" || ev.error === "interrupted")) {
          resolve("cancelled");
        } else {
          reject(new Error((ev && ev.error) || "speech-error"));
        }
      };

      activeUtterance = utter;
      global.speechSynthesis.speak(utter);
    });
  }

  /* ---------------------------------------------------------
   * 6. 統一三層調度邏輯
   * --------------------------------------------------------- */
  function speakSingleItem(text, lang, kanaFallback, sessionId) {
    const prefix = normalizeLangPrefix(lang);
    const tl = prefix === "ja" ? "ja" : (prefix === "zh" ? "zh-TW" : "en");
    const cloudText = (prefix === "ja" && kanaFallback) ? kanaFallback : text;

    if (engineMode === "local") {
      return playWebSpeech(text, lang, kanaFallback, true, sessionId);
    }

    if (engineMode === "neural") {
      return playWebSpeech(text, lang, kanaFallback, false, sessionId).catch(function () {
        if (sessionId !== playSessionId) return "cancelled";
        return playWebSpeech(text, lang, kanaFallback, true, sessionId);
      });
    }

    // "auto" 或 "google"：優先嘗試 Google 雲端語音 → 失敗自動切換神經網路 → 再失敗切換本機離線
    const chunks = splitTextForGoogle(cloudText, 160);
    if (chunks.length === 0) return Promise.resolve("empty");

    return playGoogleCloudChunks(chunks, tl, sessionId).catch(function () {
      if (sessionId !== playSessionId) return "cancelled";
      return playWebSpeech(text, lang, kanaFallback, false, sessionId).catch(function () {
        if (sessionId !== playSessionId) return "cancelled";
        return playWebSpeech(text, lang, kanaFallback, true, sessionId);
      });
    });
  }

  function resolveButtonEl(btnEl) {
    if (btnEl && btnEl.nodeType === 1) return btnEl;
    try {
      if (global.event && global.event.currentTarget && global.event.currentTarget.nodeType === 1) {
        return global.event.currentTarget;
      }
      if (global.event && global.event.target && global.event.target.closest) {
        return global.event.target.closest("button");
      }
    } catch (_) {}
    return null;
  }

  /* ---------------------------------------------------------
   * 7. 公開 API（自動覆寫各教材原本的 speakText / speakBoth / stopSpeech）
   * --------------------------------------------------------- */
  function enhancedSpeakText(text, lang, kanaFallback, btnEl) {
    const cleanText = String(text || "").trim();
    if (!cleanText) return;

    const targetBtn = resolveButtonEl(btnEl);
    stopAllPlayback();
    const mySession = playSessionId;
    setHighlight(targetBtn);

    speakSingleItem(cleanText, lang || "en-US", kanaFallback, mySession)
      .then(function () {
        if (mySession === playSessionId) {
          clearHighlight();
          updateStatusBadge("ready");
        }
      })
      .catch(function () {
        if (mySession === playSessionId) {
          clearHighlight();
          updateStatusBadge("error");
        }
      });
  }

  function enhancedSpeakBoth(enText, jpKana, btnEl) {
    const targetBtn = resolveButtonEl(btnEl);
    stopAllPlayback();
    const mySession = playSessionId;
    setHighlight(targetBtn);

    speakSingleItem(String(enText || "").trim(), "en-US", null, mySession)
      .then(function (status) {
        if (mySession !== playSessionId || status === "cancelled") return "cancelled";
        return speakSingleItem(String(jpKana || "").trim(), "ja-JP", String(jpKana || "").trim(), mySession);
      })
      .then(function () {
        if (mySession === playSessionId) {
          clearHighlight();
          updateStatusBadge("ready");
        }
      })
      .catch(function () {
        if (mySession === playSessionId) {
          clearHighlight();
          updateStatusBadge("error");
        }
      });
  }

  /* ---------------------------------------------------------
   * 8. 自動注入「🏠 回首頁」連結與工具列控制項（語音引擎切換＋語速 0.8x / 1.0x＋停止鍵）
   * --------------------------------------------------------- */
  function resolveHomeHref() {
    const scripts = document.querySelectorAll('script[src*="tts-engine.js"]');
    for (let i = scripts.length - 1; i >= 0; i--) {
      const rawSrc = scripts[i].getAttribute("src") || "";
      const idx = rawSrc.indexOf("tts-engine.js");
      if (idx >= 0) {
        const prefix = rawSrc.slice(0, idx);
        return (prefix || "./") + "index.html";
      }
    }
    return "../index.html";
  }

  function injectStyles() {
    if (document.getElementById("tts-engine-style")) return;
    const style = document.createElement("style");
    style.id = "tts-engine-style";
    style.textContent =
      ".tts-home-link{display:inline-flex;align-items:center;gap:4px;padding:4px 10px;margin-right:8px;border-radius:6px;border:1px solid #cbd5e1;background:#f8fafc;color:#334155;text-decoration:none;font-size:0.82rem;font-weight:700;line-height:1.3;transition:all .15s;flex-shrink:0;}" +
      ".tts-home-link:hover{background:#0f172a;border-color:#0f172a;color:#ffffff;}" +
      ".tts-ctrl-group{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;}" +
      ".tts-select{padding:5px 8px;border:1px solid #cbd5e1;border-radius:6px;font-size:0.82rem;background:#ffffff;color:#1e293b;font-weight:600;cursor:pointer;outline:none;}" +
      ".tts-select:focus{border-color:#0f4c81;}" +
      ".tts-stop-btn{background:#ffffff;border:1px solid #fca5a5;color:#b91c1c;padding:5px 9px;border-radius:6px;font-size:0.82rem;font-weight:600;cursor:pointer;transition:all .15s;}" +
      ".tts-stop-btn:hover{background:#fef2f2;border-color:#dc2626;}" +
      ".tts-speaking{box-shadow:0 0 0 2px rgba(21,128,61,0.35);}" +
      ".tts-floating-bar{position:fixed;right:16px;bottom:16px;z-index:9999;background:rgba(255,255,255,0.96);border:1px solid #cbd5e1;border-radius:10px;padding:8px 10px;box-shadow:0 6px 20px rgba(15,23,42,0.14);display:flex;align-items:center;gap:6px;flex-wrap:wrap;}" +
      "@media print{.tts-home-link,.tts-ctrl-group,.tts-floating-bar{display:none!important;}}";
    document.head.appendChild(style);
  }

  function injectHomeLink() {
    if (document.getElementById("ttsHomeLink")) return;
    const homeHref = resolveHomeHref();
    const link = document.createElement("a");
    link.id = "ttsHomeLink";
    link.className = "tts-home-link";
    link.href = homeHref;
    link.textContent = "🏠 回首頁";
    link.title = "回到雙語學習手札目錄";

    const titleEl = document.querySelector(".toolbar-title");
    if (titleEl) {
      titleEl.insertBefore(link, titleEl.firstChild);
      return;
    }
    const toolbarEl = document.querySelector(".toolbar");
    if (toolbarEl) {
      toolbarEl.insertBefore(link, toolbarEl.firstChild);
      return;
    }
    const floatBar = document.getElementById("ttsEngineGroup");
    if (floatBar) {
      floatBar.insertBefore(link, floatBar.firstChild);
    }
  }

  function updateStatusBadge(state, customMsg) {
    const statusEl = document.getElementById("voiceStatus");
    if (!statusEl) return;

    if (state === "playing" && customMsg) {
      statusEl.textContent = customMsg;
      statusEl.style.color = "#1d4ed8";
      statusEl.style.background = "#dbeafe";
      return;
    }

    if (state === "error") {
      statusEl.textContent = "⚠️ 語音暫無法播放";
      statusEl.style.color = "#b91c1c";
      statusEl.style.background = "#fee2e2";
      return;
    }

    const modeLabels = {
      auto: (global.navigator && global.navigator.onLine === false)
        ? "💻 離線純假名備援"
        : (hasNeuralVoice() ? "☁️ 雲端＋神經網路就緒" : "☁️ Google 雲端優先"),
      google: "☁️ Google 雲端模式",
      neural: hasNeuralVoice() ? "🧠 神經網路語音就緒" : "🔊 瀏覽器標準語音",
      local: "💻 離線純假名模式"
    };
    statusEl.textContent = modeLabels[engineMode] || "🔊 高音質語音就緒";
    statusEl.style.color = "#166534";
    statusEl.style.background = "#dcfce7";
  }

  function injectToolbarControls() {
    if (document.getElementById("ttsEngineSelect")) return;
    injectStyles();

    const container =
      document.querySelector(".toolbar-controls") ||
      document.querySelector(".toolbar");

    // 移除或隱藏舊檔原本的單獨語速選單與停止鍵，避免重複顯示
    const oldRate = document.getElementById("speechRate");
    if (oldRate) oldRate.style.display = "none";

    const group = document.createElement("span");
    group.className = "tts-ctrl-group";
    group.id = "ttsEngineGroup";

    // 1. 語音引擎切換選單
    const engineSel = document.createElement("select");
    engineSel.id = "ttsEngineSelect";
    engineSel.className = "tts-select";
    engineSel.title = "切換語音引擎";
    engineSel.innerHTML =
      '<option value="auto">✨ 自動高音質（雲端優先）</option>' +
      '<option value="google">☁️ Google 雲端語音</option>' +
      '<option value="neural">🧠 Chrome/Edge 神經網路</option>' +
      '<option value="local">💻 離線本機（純假名）</option>';
    engineSel.value = engineMode;
    engineSel.addEventListener("change", function () {
      engineMode = engineSel.value;
      saveStorage(STORAGE_ENGINE_KEY, engineMode);
      stopAllPlayback();
      updateStatusBadge("ready");
    });

    // 2. 語速調整選單（內建 0.8x / 1.0x 與常用微調）
    const rateSel = document.createElement("select");
    rateSel.id = "ttsRateSelect";
    rateSel.className = "tts-select";
    rateSel.title = "調整朗讀語速";
    rateSel.innerHTML =
      '<option value="0.7">🐢 0.7x 超慢</option>' +
      '<option value="0.8">🐢 0.8x 慢速</option>' +
      '<option value="0.9">▶ 0.9x 偏慢</option>' +
      '<option value="1.0">▶ 1.0x 標準</option>' +
      '<option value="1.15">⚡ 1.15x 偏快</option>';

    // 若舊頁面有預設值且使用者尚未儲存偏好，尊重預設 0.8x / 1.0x
    const rateValStr = String(speechRate);
    if (!["0.7", "0.8", "0.9", "1", "1.0", "1.15"].includes(rateValStr)) {
      speechRate = 1.0;
    }
    rateSel.value = speechRate === 1 ? "1.0" : String(speechRate);
    rateSel.addEventListener("change", function () {
      speechRate = parseFloat(rateSel.value) || 1.0;
      saveStorage(STORAGE_RATE_KEY, speechRate);
      if (activeAudio) {
        try { activeAudio.playbackRate = speechRate; } catch (_) {}
      }
    });

    group.appendChild(engineSel);
    group.appendChild(rateSel);

    // 若頁面原本沒有停止鍵，補上一顆精簡停止鍵
    const hasExistingStop = !!document.querySelector('button[onclick*="stopSpeech"]');
    if (!hasExistingStop) {
      const stopBtn = document.createElement("button");
      stopBtn.type = "button";
      stopBtn.className = "tts-stop-btn";
      stopBtn.textContent = "⏹ 停止";
      stopBtn.title = "停止朗讀";
      stopBtn.addEventListener("click", stopAllPlayback);
      group.appendChild(stopBtn);
    }

    if (container) {
      const voiceBadge = document.getElementById("voiceStatus");
      if (voiceBadge && voiceBadge.parentNode === container) {
        container.insertBefore(group, voiceBadge);
      } else {
        container.appendChild(group);
        if (!voiceBadge) {
          const badge = document.createElement("span");
          badge.id = "voiceStatus";
          badge.className = "voice-badge";
          badge.style.cssText = "font-size:0.76rem;padding:5px 9px;border-radius:6px;";
          container.appendChild(badge);
        }
      }
    } else {
      group.className = "tts-floating-bar";
      document.body.appendChild(group);
    }

    injectHomeLink();
    updateStatusBadge("ready");
  }

  /* ---------------------------------------------------------
   * 9. 掛載與初始化
   * --------------------------------------------------------- */
  function installOverrides() {
    global.speakText = enhancedSpeakText;
    global.stopSpeech = stopAllPlayback;
    global.speakBoth = enhancedSpeakBoth;
    global.BilingualTTS = {
      version: "1.0.0",
      speak: enhancedSpeakText,
      speakBoth: enhancedSpeakBoth,
      stop: stopAllPlayback,
      getMode: function () { return engineMode; },
      setMode: function (m) {
        engineMode = m;
        saveStorage(STORAGE_ENGINE_KEY, m);
        const sel = document.getElementById("ttsEngineSelect");
        if (sel) sel.value = m;
        updateStatusBadge("ready");
      },
      getRate: function () { return speechRate; },
      setRate: function (r) {
        speechRate = parseFloat(r) || 1.0;
        saveStorage(STORAGE_RATE_KEY, speechRate);
        const sel = document.getElementById("ttsRateSelect");
        if (sel) sel.value = speechRate === 1 ? "1.0" : String(speechRate);
      }
    };
  }

  installOverrides();

  if ("speechSynthesis" in global) {
    refreshVoices();
    global.speechSynthesis.onvoiceschanged = refreshVoices;
  }

  global.addEventListener("online", function () { updateStatusBadge("ready"); });
  global.addEventListener("offline", function () { updateStatusBadge("ready"); });
  global.addEventListener("beforeunload", stopAllPlayback);

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      installOverrides();
      injectToolbarControls();
    });
  } else {
    injectToolbarControls();
  }
})(window);
