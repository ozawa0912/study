/*!
 * 雙語學習手札 — 全站共用外掛式高音質語音引擎 (tts-engine.js v1.2)
 * 三層智慧備援：
 *   1. Google 雲端語音（標準英／日／韓語，支援長句自動分段與失敗自動熔斷）
 *   2. Chrome / Edge Natural 神經網路語音（Web Speech API 高品質排序＋防吞音機制）
 *   3. 離線純假名本機備援（無網路亦可穩定發音，避免漢字誤讀）
 *
 * 內建功能：自動注入「🏠 回首頁」連結、語音引擎切換、語速（0.8x / 1.0x）與停止鍵。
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
  let activeBtn = null;
  let playSessionId = 0;
  let googleBlockedInAuto = false;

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
      return 10;
    }

    let score = 50;
    if (langPrefix === "en" && (vLang === "en-us" || vLang === "en-gb")) score += 20;
    if (langPrefix === "ja" && vLang === "ja-jp") score += 20;
    if (langPrefix === "ko" && vLang === "ko-kr") score += 20;

    if (preferLocalOnly) {
      if (voice.localService) score += 100;
      if (vName.includes("kyoko") || vName.includes("haruka") || vName.includes("ayumi")) score += 15;
      if (vName.includes("samantha") || vName.includes("zira") || vName.includes("david")) score += 15;
      if (vName.includes("yuna") || vName.includes("heami") || vName.includes("sora")) score += 15;
      return score;
    }

    if (vName.includes("natural") && vName.includes("online")) score += 150;
    else if (vName.includes("natural")) score += 130;
    else if (vName.includes("neural")) score += 125;
    else if (vName.startsWith("google ")) score += 115;
    else if (vName.includes("siri") || vName.includes("enhanced") || vName.includes("premium")) score += 100;
    else if (vName.includes("nanami") || vName.includes("keita") || vName.includes("aria") || vName.includes("jenny") || vName.includes("guy") || vName.includes("sunhi") || vName.includes("injoon")) score += 90;
    else if (vName.includes("kyoko") || vName.includes("o-ren") || vName.includes("samantha") || vName.includes("yuna")) score += 60;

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
    if (raw.startsWith("ko") || raw.startsWith("kr")) return "ko";
    if (raw.startsWith("zh")) return "zh";
    return "en";
  }

  function normalizeFullLang(lang) {
    const prefix = normalizeLangPrefix(lang);
    if (prefix === "ja") return "ja-JP";
    if (prefix === "ko") return "ko-KR";
    if (prefix === "zh") return "zh-TW";
    return (lang && String(lang).toLowerCase().startsWith("en-gb")) ? "en-GB" : "en-US";
  }

  function splitSlashSegments(text) {
    return String(text || "")
      .split(/\s*[\/／]\s*/)
      .map(function (s) { return s.trim(); })
      .filter(Boolean);
  }

  function waitMs(ms) {
    return new Promise(function (resolve) {
      global.setTimeout(resolve, ms);
    });
  }

  function cleanSpokenText(text, langPrefix) {
    let s = String(text || "").trim();
    if (!s) return "";
    // 備援清理：避免任何殘留半形／全形斜線被念成 slash / スラッシュ
    s = s.replace(/\s*[\/／]\s*/g, langPrefix === "ja" ? "、" : ", ");
    return s;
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
   * 3. 播放控制與按鈕高亮（修正 Chromium cancel() 防吞音）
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
    let cancelledSpeech = false;

    if (activeAudio) {
      try {
        activeAudio.onended = null;
        activeAudio.onerror = null;
        activeAudio.onplaying = null;
        activeAudio.onloadedmetadata = null;
        activeAudio.pause();
        activeAudio.removeAttribute("src");
        activeAudio.load();
      } catch (_) {}
      activeAudio = null;
    }

    if ("speechSynthesis" in global) {
      try {
        if (global.speechSynthesis.speaking || global.speechSynthesis.pending) {
          global.speechSynthesis.cancel();
          cancelledSpeech = true;
        }
      } catch (_) {}
    }

    global.__ttsKeepAliveUtterance = null;
    clearHighlight();
    updateStatusBadge("ready");
    return cancelledSpeech;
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
        audio.src = url;
        audio.playbackRate = speechRate;
        activeAudio = audio;

        let settled = false;
        const timer = global.setTimeout(function () {
          if (!settled) {
            settled = true;
            try { audio.pause(); } catch (_) {}
            activeAudio = null;
            reject(new Error("google-timeout"));
          }
        }, 2200);

        audio.onloadedmetadata = function () {
          try { audio.playbackRate = speechRate; } catch (_) {}
        };

        audio.onplaying = function () {
          global.clearTimeout(timer);
          try { audio.playbackRate = speechRate; } catch (_) {}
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
   * 5. Tier 2 & 3：Web Speech API（防吞音延遲＋看門狗自動重試）
   * --------------------------------------------------------- */
  function playWebSpeech(text, lang, kanaFallback, preferLocalOnly, sessionId, waitAfterCancel) {
    return new Promise(function (resolve, reject) {
      if (!("speechSynthesis" in global)) {
        reject(new Error("no-speech-synthesis"));
        return;
      }
      if (sessionId !== playSessionId) {
        resolve("cancelled");
        return;
      }

      const prefix = normalizeLangPrefix(lang);
      const fullLang = normalizeFullLang(lang);

      function attemptSpeak(useExplicitVoice) {
        if (sessionId !== playSessionId) {
          resolve("cancelled");
          return;
        }

        try {
          if (global.speechSynthesis.paused) {
            global.speechSynthesis.resume();
          }
        } catch (_) {}

        const voice = useExplicitVoice ? pickBestVoice(fullLang, preferLocalOnly) : null;
        // 僅在離線本機模式或系統無日語語音時改用純假名備援；神經網路日語語音直接朗讀自然漢字＋片假名，語調最道地
        const useKana = (prefix === "ja" && kanaFallback && (preferLocalOnly || !voice));
        const spokenText = cleanSpokenText(useKana ? kanaFallback : text, prefix);
        const utter = new SpeechSynthesisUtterance();
        utter.lang = fullLang;
        utter.rate = speechRate;
        utter.volume = 1.0;
        utter.text = spokenText;
        if (voice) utter.voice = voice;

        let started = false;
        let finished = false;

        // 看門狗：若 Chromium/Edge 超過 1.4 秒仍未觸發 onstart，自動 resume 或改用預設語音重試
        const watchdog = global.setTimeout(function () {
          if (started || finished || sessionId !== playSessionId) return;
          if (!global.speechSynthesis.speaking) {
            if (useExplicitVoice) {
              try { global.speechSynthesis.cancel(); } catch (_) {}
              global.setTimeout(function () {
                attemptSpeak(false);
              }, 60);
            } else {
              finished = true;
              reject(new Error("speech-watchdog-timeout"));
            }
          }
        }, 1400);

        utter.onstart = function () {
          started = true;
          global.clearTimeout(watchdog);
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
          finished = true;
          global.clearTimeout(watchdog);
          global.__ttsKeepAliveUtterance = null;
          resolve("done");
        };

        utter.onerror = function (ev) {
          finished = true;
          global.clearTimeout(watchdog);
          global.__ttsKeepAliveUtterance = null;
          const errCode = ev && ev.error;
          if (errCode === "canceled" || errCode === "interrupted") {
            resolve("cancelled");
          } else if (useExplicitVoice) {
            // 若指定雲端/特定語音失敗，自動改由系統預設語音重試一次
            attemptSpeak(false);
          } else {
            reject(new Error(errCode || "speech-error"));
          }
        };

        // 防止 Chromium 提前 GC 回收 SpeechSynthesisUtterance
        global.__ttsKeepAliveUtterance = utter;
        global.speechSynthesis.speak(utter);
      }

      if (waitAfterCancel) {
        global.setTimeout(function () {
          attemptSpeak(true);
        }, 55);
      } else {
        attemptSpeak(true);
      }
    });
  }

  /* ---------------------------------------------------------
   * 6. 統一三層調度邏輯（含自動熔斷，兼顧即時手勢與高音質）
   * --------------------------------------------------------- */
  function speakSingleItem(text, lang, kanaFallback, sessionId, cancelledPrevSpeech) {
    const prefix = normalizeLangPrefix(lang);
    const tl = prefix === "ja" ? "ja" : (prefix === "ko" ? "ko" : (prefix === "zh" ? "zh-TW" : "en"));
    // Google 雲端語音原生支援自然日語（漢字＋片假名），直接傳入 text 可獲得最準確的東京腔抑揚頓挫與助詞「は/へ」讀音
    const cloudText = cleanSpokenText(text, prefix);

    if (engineMode === "local") {
      return playWebSpeech(text, lang, kanaFallback, true, sessionId, cancelledPrevSpeech);
    }

    if (engineMode === "neural") {
      return playWebSpeech(text, lang, kanaFallback, false, sessionId, cancelledPrevSpeech).catch(function () {
        if (sessionId !== playSessionId) return "cancelled";
        return playWebSpeech(text, lang, kanaFallback, true, sessionId, false);
      });
    }

    // auto 模式若本頁已偵測 Google 雲端受阻（離線／瀏覽器 ORB 阻擋），直接同步走神經網路語音，零延遲！
    if (engineMode === "auto" && googleBlockedInAuto) {
      return playWebSpeech(text, lang, kanaFallback, false, sessionId, cancelledPrevSpeech).catch(function () {
        if (sessionId !== playSessionId) return "cancelled";
        return playWebSpeech(text, lang, kanaFallback, true, sessionId, false);
      });
    }

    const chunks = splitTextForGoogle(cloudText, 160);
    if (chunks.length === 0) return Promise.resolve("empty");

    return playGoogleCloudChunks(chunks, tl, sessionId).catch(function () {
      if (sessionId !== playSessionId) return "cancelled";
      if (engineMode === "auto") {
        googleBlockedInAuto = true;
      }
      return playWebSpeech(text, lang, kanaFallback, false, sessionId, false).catch(function () {
        if (sessionId !== playSessionId) return "cancelled";
        return playWebSpeech(text, lang, kanaFallback, true, sessionId, false);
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

  function speakTextWithSlashPauses(text, lang, kanaFallback, sessionId, cancelledPrev) {
    const parts = splitSlashSegments(text);
    if (parts.length <= 1) {
      return speakSingleItem(text, lang, kanaFallback, sessionId, cancelledPrev);
    }
    const kanaParts = kanaFallback ? splitSlashSegments(kanaFallback) : [];
    const useMatchedKana = kanaParts.length === parts.length;
    let chain = Promise.resolve("ok");
    parts.forEach(function (part, idx) {
      chain = chain.then(function (status) {
        if (sessionId !== playSessionId || status === "cancelled") return "cancelled";
        const waitPromise = idx === 0 ? Promise.resolve() : waitMs(420);
        return waitPromise.then(function () {
          if (sessionId !== playSessionId) return "cancelled";
          const partKana = useMatchedKana ? kanaParts[idx] : null;
          return speakSingleItem(part, lang, partKana, sessionId, idx === 0 ? cancelledPrev : false);
        });
      });
    });
    return chain;
  }

  /* ---------------------------------------------------------
   * 7. 公開 API（自動覆寫各教材原本的 speakText / speakBoth / stopSpeech）
   * --------------------------------------------------------- */
  function enhancedSpeakText(text, lang, kanaFallback, btnEl) {
    const cleanText = String(text || "").trim();
    if (!cleanText) return;

    // 容錯處理：若呼叫端傳入 3 參數 speakText(text, lang, this)，第 3 參數其實是按鈕元素而非假名字串
    if (kanaFallback && typeof kanaFallback !== "string") {
      if (!btnEl && kanaFallback.nodeType === 1) {
        btnEl = kanaFallback;
      }
      kanaFallback = null;
    }
    const cleanKana = (typeof kanaFallback === "string" && kanaFallback.trim()) ? kanaFallback.trim() : null;

    const targetBtn = resolveButtonEl(btnEl);
    const cancelledPrev = stopAllPlayback();
    const mySession = playSessionId;
    setHighlight(targetBtn);

    speakTextWithSlashPauses(cleanText, lang || "en-US", cleanKana, mySession, cancelledPrev)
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
    const cancelledPrev = stopAllPlayback();
    const mySession = playSessionId;
    setHighlight(targetBtn);

    speakSingleItem(String(enText || "").trim(), "en-US", null, mySession, cancelledPrev)
      .then(function (status) {
        if (mySession !== playSessionId || status === "cancelled") return "cancelled";
        return speakSingleItem(String(jpKana || "").trim(), "ja-JP", String(jpKana || "").trim(), mySession, false);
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
      ".tts-top-btn{position:fixed;right:22px;bottom:24px;z-index:9998;display:inline-flex;align-items:center;gap:4px;padding:10px 14px;border-radius:999px;border:1px solid rgba(15,23,42,0.18);background:rgba(15,23,42,0.82);color:#ffffff;font-size:0.84rem;font-weight:700;cursor:pointer;box-shadow:0 6px 18px rgba(15,23,42,0.22);opacity:0.78;transition:opacity .2s,transform .2s,background .15s;}" +
      ".tts-top-btn.scrolled{opacity:1;background:rgba(15,23,42,0.94);}" +
      ".tts-top-btn:hover{opacity:1;background:#0f172a;transform:translateY(-2px);}" +
      ".a1-row,.n5-row{display:flex;align-items:baseline;flex-wrap:wrap;gap:8px;margin:4px 0 8px 14px;padding:5px 10px;border-radius:7px;border-left:3px solid #22c55e;background:#f0fdf4;}" +
      ".tag-a1{display:inline-block;padding:1px 7px;border-radius:4px;font-size:0.72rem;font-weight:700;background:#dcfce7;color:#166534;flex-shrink:0;}" +
      ".tag-n5{display:inline-block;padding:1px 7px;border-radius:4px;font-size:0.72rem;font-weight:700;background:#d1fae5;color:#065f46;flex-shrink:0;}" +
      ".a1-text{color:#14532d;font-size:0.93rem;font-weight:600;flex:1;}" +
      ".n5-text{color:#065f46;font-size:0.96rem;flex:1;}" +
      ".speak-a1,.speak-n5{background:#ffffff;border:1px solid #86efac;color:#166534;border-radius:16px;padding:2px 9px;font-size:0.74rem;cursor:pointer;font-weight:600;transition:all .15s;flex-shrink:0;}" +
      ".speak-a1:hover,.speak-n5:hover,.speak-a1.speaking,.speak-n5.speaking{background:#15803d;color:#ffffff;border-color:#15803d;}" +
      "body.hide-jp .n5-row{display:none!important;}" +
      "body.hide-easy .a1-row,body.hide-easy .n5-row{display:none!important;}" +
      "@media print{.tts-home-link,.tts-ctrl-group,.tts-floating-bar,.tts-top-btn,.speak-a1,.speak-n5{display:none!important;}}";
    document.head.appendChild(style);
  }

  function injectBackToTopButton() {
    if (document.getElementById("ttsBackToTop")) return;
    const btn = document.createElement("button");
    btn.id = "ttsBackToTop";
    btn.type = "button";
    btn.className = "tts-top-btn";
    btn.textContent = "⬆ 頂端";
    btn.title = "回到頁面頂端";
    btn.setAttribute("aria-label", "回到頁面頂端");

    btn.addEventListener("click", function () {
      try {
        global.scrollTo({ top: 0, behavior: "smooth" });
      } catch (_) {
        global.scrollTo(0, 0);
        if (document.documentElement) document.documentElement.scrollTop = 0;
        if (document.body) document.body.scrollTop = 0;
      }
    });

    function toggleVisibility() {
      const y = global.pageYOffset || global.scrollY || (document.documentElement && document.documentElement.scrollTop) || (document.body && document.body.scrollTop) || 0;
      btn.classList.toggle("scrolled", y > 120);
    }

    global.addEventListener("scroll", toggleVisibility, { passive: true });
    document.addEventListener("scroll", toggleVisibility, { passive: true });
    document.body.appendChild(btn);
    toggleVisibility();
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
        : (googleBlockedInAuto
            ? (hasNeuralVoice() ? "🧠 神經網路語音就緒" : "🔊 瀏覽器語音就緒")
            : (hasNeuralVoice() ? "☁️ 雲端＋神經網路就緒" : "☁️ Google 雲端優先")),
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

    const oldRate = document.getElementById("speechRate");
    if (oldRate) oldRate.style.display = "none";

    const group = document.createElement("span");
    group.className = "tts-ctrl-group";
    group.id = "ttsEngineGroup";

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
      googleBlockedInAuto = false;
      saveStorage(STORAGE_ENGINE_KEY, engineMode);
      stopAllPlayback();
      updateStatusBadge("ready");
    });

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

    if (document.querySelector(".a1-row, .n5-row")) {
      const easyBtn = document.createElement("button");
      easyBtn.type = "button";
      easyBtn.id = "ttsToggleEasy";
      easyBtn.className = "tts-select";
      easyBtn.textContent = "隱藏 A1/N5 例句";
      easyBtn.title = "顯示或隱藏入門 A1／N5 例句";
      easyBtn.addEventListener("click", function () {
        const hidden = document.body.classList.toggle("hide-easy");
        easyBtn.textContent = hidden ? "顯示 A1/N5 例句" : "隱藏 A1/N5 例句";
      });
      group.appendChild(easyBtn);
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
    injectBackToTopButton();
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
      version: "1.1.0",
      speak: enhancedSpeakText,
      speakBoth: enhancedSpeakBoth,
      stop: stopAllPlayback,
      getMode: function () { return engineMode; },
      setMode: function (m) {
        engineMode = m;
        googleBlockedInAuto = false;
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

  global.addEventListener("online", function () {
    googleBlockedInAuto = false;
    updateStatusBadge("ready");
  });
  global.addEventListener("offline", function () { updateStatusBadge("ready"); });
  global.addEventListener("beforeunload", stopAllPlayback);

  function injectAddToFlashcardOnLessons() {
    const p = String(global.location && global.location.pathname || "");
    if (/\/album_cards\/|flashcards\.html$|\/index\.html$/i.test(p)) return;
    if (document.getElementById("atfLoaderScript")) return;
    const baseHref = resolveHomeHref().replace(/index\.html$/i, "");
    function loadScript(id, src, onload) {
      const s = document.createElement("script");
      s.id = id;
      s.src = src;
      s.charset = "utf-8";
      if (onload) s.onload = onload;
      document.body.appendChild(s);
    }
    if (!global.FlashcardCloudSync) {
      loadScript("atfCloudSyncScript", baseHref + "cloud-sync.js?v=1.2", function () {
        loadScript("atfLoaderScript", baseHref + "add-to-flashcard.js?v=1.0");
      });
    } else {
      loadScript("atfLoaderScript", baseHref + "add-to-flashcard.js?v=1.0");
    }
  }

  function injectFavoriteOnLessons() {
    const p = String((global.location && global.location.pathname) || "");
    if (/\/album_cards\/|flashcards\.html$|\/index\.html$/i.test(p)) return;
    if (document.getElementById("favLessonBtn")) return;

    const UID_KEY = "bilingual_flashcard_user_id_v1";
    const IS_FILE = (global.location && global.location.protocol) === "file:";
    function readWinBag() {
      if (!IS_FILE) return {};
      try {
        if (global.name && global.name.indexOf("__BF_SYNC__:") === 0) {
          return JSON.parse(global.name.slice(12)) || {};
        }
      } catch (_) {}
      return {};
    }
    function writeWinBag(patch) {
      if (!IS_FILE) return;
      try {
        const bag = Object.assign(readWinBag(), patch || {});
        global.name = "__BF_SYNC__:" + JSON.stringify(bag);
      } catch (_) {}
    }
    function getUid() {
      const bag = readWinBag();
      let u = "";
      try { u = (global.localStorage.getItem(UID_KEY) || "").trim().replace(/\s+/g, "_").slice(0, 40); } catch (_) {}
      if (!u && bag.uid) u = String(bag.uid).trim().replace(/\s+/g, "_").slice(0, 40);
      if (!u) u = "user_" + Math.random().toString(36).slice(2, 8);
      try { global.localStorage.setItem(UID_KEY, u); } catch (_) {}
      writeWinBag({ uid: u });
      return u;
    }
    function favKey(uid) { return "bilingual_favorites_v1::" + (uid || getUid()); }
    function favTsKey(uid) { return "bilingual_favorites_ts_v1::" + (uid || getUid()); }
    function getHref() {
      let raw = p;
      try { raw = decodeURIComponent(raw); } catch (_) {}
      const parts = raw.replace(/\\/g, "/").split("/").filter(Boolean);
      return parts.length >= 2 ? parts.slice(-2).join("/") : (parts[0] || "");
    }
    function loadFavs() {
      const uid = getUid();
      const key = favKey(uid);
      const tKey = favTsKey(uid);
      let list = [];
      let localTs = 0;
      try {
        const parsed = JSON.parse(global.localStorage.getItem(key) || "[]");
        if (Array.isArray(parsed)) list = parsed;
        localTs = Number(global.localStorage.getItem(tKey) || "0") || 0;
      } catch (_) {}
      if (IS_FILE) {
        const bag = readWinBag();
        const entry = bag.favMeta && bag.favMeta[uid];
        if (entry && Array.isArray(entry.items) && Number(entry.ts || 0) > localTs) {
          list = entry.items;
          localTs = Number(entry.ts);
          try {
            global.localStorage.setItem(key, JSON.stringify(list));
            global.localStorage.setItem(tKey, String(localTs));
          } catch (_) {}
        } else if (localTs > 0) {
          const meta = Object.assign({}, bag.favMeta || {});
          meta[uid] = { items: list, ts: localTs };
          writeWinBag({ uid: uid, favMeta: meta, favsByUid: undefined });
        }
      }
      return list;
    }
    function saveFavs(list) {
      const uid = getUid();
      const now = Date.now();
      try {
        global.localStorage.setItem(favKey(uid), JSON.stringify(list));
        global.localStorage.setItem(favTsKey(uid), String(now));
      } catch (_) {}
      if (IS_FILE) {
        const bag = readWinBag();
        const meta = Object.assign({}, bag.favMeta || {});
        meta[uid] = { items: list, ts: now };
        writeWinBag({ uid: uid, favMeta: meta, favsByUid: undefined });
      }
    }

    const container = document.querySelector(".toolbar-controls") || document.getElementById("ttsEngineGroup") || document.querySelector(".toolbar");
    if (!container) return;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "favLessonBtn";
    btn.className = document.querySelector(".ctrl-btn") ? "ctrl-btn" : "tts-stop-btn";
    function syncBtn() {
      const exists = loadFavs().some(function (x) { return x && x.href === getHref(); });
      btn.classList.toggle("active", exists);
      btn.textContent = exists ? "★ 已加最愛" : "☆ 加入最愛";
      if (!document.querySelector(".ctrl-btn")) {
        btn.style.background = exists ? "#fef3c7" : "#ffffff";
        btn.style.borderColor = exists ? "#f59e0b" : "#cbd5e1";
        btn.style.color = exists ? "#b45309" : "#334155";
      }
    }
    btn.addEventListener("click", function () {
      const href = getHref();
      if (!href) return;
      const list = loadFavs();
      const idx = list.findIndex(function (x) { return x && x.href === href; });
      if (idx >= 0) list.splice(idx, 1);
      else {
        const h1 = document.querySelector(".video-heading") || document.querySelector("h1");
        const title = (h1 ? h1.textContent : document.title || href).trim();
        list.unshift({ href: href, title: title });
      }
      saveFavs(list);
      syncBtn();
    });
    const homeBtn = container.querySelector('a[href*="index.html"]');
    if (homeBtn && homeBtn.nextSibling) container.insertBefore(btn, homeBtn.nextSibling);
    else container.insertBefore(btn, container.firstChild);
    syncBtn();
    global.addEventListener("pageshow", syncBtn);
    global.addEventListener("storage", syncBtn);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      installOverrides();
      injectToolbarControls();
      injectFavoriteOnLessons();
      injectAddToFlashcardOnLessons();
    });
  } else {
    injectToolbarControls();
    injectFavoriteOnLessons();
    injectAddToFlashcardOnLessons();
  }
})(window);
