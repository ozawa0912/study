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
      loadScript("atfCloudSyncScript", baseHref + "cloud-sync.js?v=1.3", function () {
        loadScript("atfLoaderScript", baseHref + "add-to-flashcard.js?v=1.0");
      });
    } else {
      loadScript("atfLoaderScript", baseHref + "add-to-flashcard.js?v=1.0");
    }
  }

  function injectFavoriteOnLessons() {
    const p = String((global.location && global.location.pathname) || "");
    if (/\/album_cards\/|flashcards\.html$|\/index\.html$/i.test(p)) return;
    const existingBtn = document.getElementById("favLessonBtn");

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
      const sync = global.FlashcardCloudSync;
      if (sync && sync.pushFavorites) {
        sync.pushFavorites(uid, list, now).catch(function () {});
      }
    }

    let btn = existingBtn;
    if (!btn) {
      const container = document.querySelector(".toolbar-controls") || document.getElementById("ttsEngineGroup") || document.querySelector(".toolbar");
      if (!container) return;
      btn = document.createElement("button");
      btn.type = "button";
      btn.id = "favLessonBtn";
      btn.className = document.querySelector(".ctrl-btn") ? "ctrl-btn" : "tts-stop-btn";
      const homeBtn = container.querySelector('a[href*="index.html"]');
      if (homeBtn && homeBtn.nextSibling) container.insertBefore(btn, homeBtn.nextSibling);
      else container.insertBefore(btn, container.firstChild);
    }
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
    function handleToggleFav() {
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
    }
    if (existingBtn) {
      global.toggleLessonFav = handleToggleFav;
    } else {
      btn.addEventListener("click", handleToggleFav);
    }
    syncBtn();
    global.addEventListener("pageshow", syncBtn);
    global.addEventListener("storage", syncBtn);

    function syncFavsFromCloud() {
      const sync = global.FlashcardCloudSync;
      if (!sync || !sync.pullFavorites) return;
      const uid = getUid();
      sync.pullFavorites(uid).then(function (res) {
        if (res && res.ok && IS_FILE && Array.isArray(res.items)) {
          const bag = readWinBag();
          const meta = Object.assign({}, bag.favMeta || {});
          meta[uid] = { items: res.items, ts: res.ts || Date.now() };
          writeWinBag({ uid: uid, favMeta: meta, favsByUid: undefined });
        }
        syncBtn();
      });
    }
    if (global.FlashcardCloudSync && global.FlashcardCloudSync.pullFavorites) {
      syncFavsFromCloud();
    } else {
      const syncScript = document.getElementById("atfCloudSyncScript");
      if (syncScript) {
        syncScript.addEventListener("load", syncFavsFromCloud);
      }
    }
  }

  function injectMobileSubOnlyOnLessons() {
    if (document.getElementById("subOnlyModal")) return;
    const subList = document.getElementById("subList");
    const ytIframe = document.getElementById("ytPlayer");
    if (!subList || !ytIframe) return;

    let subsData = null;
    if (Array.isArray(global.SUBS) && global.SUBS.length) {
      subsData = global.SUBS;
    } else {
      const scripts = document.querySelectorAll("script:not([src])");
      for (let i = 0; i < scripts.length; i++) {
        const txt = scripts[i].textContent || "";
        if (txt.indexOf("const SUBS") === -1) continue;
        const m = txt.match(/\bconst\s+SUBS\s*=\s*(\[\s*\[[\s\S]*?\]\s*\])\s*;/);
        if (m) {
          try { subsData = JSON.parse(m[1]); break; } catch (_) {}
        }
      }
    }
    if (!Array.isArray(subsData) || !subsData.length) return;

    const subLangBtn = document.getElementById("subLangBtn");
    const pathStr = String((global.location && global.location.pathname) || "");
    const isJp = (subLangBtn && subLangBtn.textContent.indexOf("日") !== -1) || /youtube_JP|walk_and_talk_jp/i.test(pathStr);
    const LANG_SHORT = isJp ? "日" : "英";
    const LANG_FULL = isJp ? "日文" : "英文";
    const TTS_CODE = isJp ? "ja-JP" : "en-US";
    const LANG_MODES = [
      { cls: "", label: LANG_SHORT + "＋中" },
      { cls: "lang-orig", label: "僅" + LANG_FULL },
      { cls: "lang-zh", label: "僅中文" }
    ];

    function escH(s) {
      return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }
    function fmtSec(sec) {
      const s = Math.max(0, Math.floor(Number(sec) || 0));
      return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
    }

    const styleEl = document.createElement("style");
    styleEl.id = "msubInjectedStyle";
    styleEl.textContent =
      ".msub-modal{display:none;position:fixed;inset:0;z-index:9990;background:#0b1120;color:#f8fafc;flex-direction:column;width:100vw;height:100vh;height:100dvh;--m-sub-fs:21px;}" +
      ".msub-modal.open{display:flex;}body.msub-open{overflow:hidden!important;}" +
      "body.msub-open.msub-pip .video-pane{position:static!important;overflow:visible!important;}" +
      "body.msub-open.msub-pip .video-frame-wrap{position:fixed!important;top:52px!important;right:10px!important;width:176px!important;height:99px!important;z-index:9995!important;border-radius:8px!important;border:1.5px solid rgba(253,224,71,.75)!important;box-shadow:0 8px 24px rgba(0,0,0,.65)!important;background:#000!important;}" +
      "body.msub-open.msub-pip .video-frame-wrap .video-sub-overlay{display:none!important;}" +
      ".msub-top{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px;padding:8px 12px;background:#111827;border-bottom:1px solid rgba(148,163,184,.22);flex-shrink:0;}" +
      ".msub-counter{font-size:.78rem;font-weight:800;color:#fde68a;font-variant-numeric:tabular-nums;}" +
      ".msub-top-btns{display:flex;flex-wrap:wrap;align-items:center;gap:5px;}" +
      ".msub-tbtn{border:1px solid rgba(148,163,184,.35);background:rgba(30,41,59,.9);color:#e2e8f0;border-radius:6px;padding:4px 8px;font-size:.75rem;font-weight:700;cursor:pointer;}" +
      ".msub-tbtn.active{background:#1d4ed8;border-color:#60a5fa;color:#fff;}" +
      ".msub-tbtn.close-btn{background:rgba(220,38,38,.22);border-color:rgba(248,113,113,.5);color:#fecaca;}" +
      ".msub-list{flex:1;overflow-y:auto;padding:14px 12px 38vh;display:flex;flex-direction:column;gap:10px;scroll-behavior:smooth;-webkit-overflow-scrolling:touch;}" +
      ".msub-list.lang-orig .msub-zh{display:none;}.msub-list.lang-zh .msub-orig{display:none;}" +
      ".msub-item{padding:12px 13px;border-radius:12px;border:1px solid rgba(148,163,184,.16);background:rgba(30,41,59,.45);opacity:.72;cursor:pointer;transition:opacity .15s,background .15s,border-color .15s;}" +
      ".msub-item.active{opacity:1;background:rgba(30,58,138,.55);border-color:#60a5fa;box-shadow:inset 4px 0 0 #3b82f6;}" +
      ".msub-item.looping{opacity:1;background:rgba(146,64,14,.48);border-color:#fbbf24;box-shadow:inset 4px 0 0 #f59e0b;}" +
      ".msub-item-head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:5px;}" +
      ".msub-time{font-size:.74rem;font-weight:800;color:#93c5fd;font-variant-numeric:tabular-nums;}.msub-item.looping .msub-time{color:#fde047;}" +
      ".msub-row-acts{display:flex;gap:6px;}" +
      ".msub-rbtn{border:1px solid rgba(148,163,184,.32);background:rgba(15,23,42,.7);color:#cbd5e1;border-radius:6px;padding:2px 8px;font-size:.74rem;font-weight:700;cursor:pointer;}" +
      ".msub-rbtn.active{background:#d97706;border-color:#fde047;color:#fff;}" +
      ".msub-orig{font-size:var(--m-sub-fs,21px);font-weight:800;color:#fff;line-height:1.48;word-break:break-word;}" +
      ".msub-zh{font-size:calc(var(--m-sub-fs,21px)*.88);font-weight:600;color:#fde68a;line-height:1.44;margin-top:5px;word-break:break-word;}" +
      ".msub-dock{background:#111827;border-top:1px solid rgba(148,163,184,.25);padding:9px 10px calc(10px + env(safe-area-inset-bottom,0px));display:flex;flex-direction:column;gap:7px;flex-shrink:0;}" +
      ".msub-dock-main{display:grid;grid-template-columns:1fr 1.15fr 1fr 1.45fr;gap:6px;}" +
      ".msub-dbtn{border:1px solid rgba(148,163,184,.35);background:#1e293b;color:#f8fafc;border-radius:9px;padding:10px 6px;font-size:.84rem;font-weight:800;cursor:pointer;text-align:center;touch-action:manipulation;}" +
      ".msub-dbtn.play-btn{background:#1d4ed8;border-color:#60a5fa;color:#fff;}" +
      ".msub-dbtn.loop-active{background:#d97706;border-color:#fde047;color:#fff;}" +
      ".msub-dock-sub{display:flex;align-items:center;justify-content:space-between;gap:5px;flex-wrap:wrap;}" +
      ".msub-sbtn{border:1px solid rgba(148,163,184,.28);background:rgba(30,41,59,.8);color:#cbd5e1;border-radius:6px;padding:4px 8px;font-size:.74rem;font-weight:700;cursor:pointer;}" +
      ".msub-sbtn.active{background:#0f766e;border-color:#5eead4;color:#fff;}";
    document.head.appendChild(styleEl);

    const fsBtn = document.querySelector('.sub-pos-bar button[onclick*="toggleCustomFullscreen"]');
    if (fsBtn && fsBtn.parentNode) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "dock-btn";
      b.textContent = "📱 全版字幕";
      b.title = "手機全版只顯示互動同步字幕（可單句循環與繼續播放）";
      b.onclick = function () { global.openSubOnlyMode(); };
      fsBtn.parentNode.insertBefore(b, fsBtn.nextSibling);
    }
    if (subLangBtn && subLangBtn.parentNode) {
      const b2 = document.createElement("button");
      b2.type = "button";
      b2.className = "ctrl-btn";
      b2.textContent = "📱 全版字幕";
      b2.title = "開啟手機全版純字幕互動模式";
      b2.onclick = function () { global.openSubOnlyMode(); };
      subLangBtn.parentNode.insertBefore(b2, subLangBtn.nextSibling);
    }

    const modal = document.createElement("div");
    modal.className = "msub-modal";
    modal.id = "subOnlyModal";
    modal.setAttribute("aria-hidden", "true");
    modal.innerHTML =
      '<div class="msub-top">' +
      '<span class="msub-counter" id="mSubCounter">📱 全版字幕</span>' +
      '<div class="msub-top-btns">' +
      '<button class="msub-tbtn" type="button" id="mFontDecBtn">A-</button>' +
      '<button class="msub-tbtn" type="button" id="mFontIncBtn">A+</button>' +
      '<button class="msub-tbtn active" type="button" id="mSubLangBtn">' + LANG_SHORT + '＋中</button>' +
      '<button class="msub-tbtn active" type="button" id="mFollowBtn">📍 跟隨</button>' +
      '<button class="msub-tbtn" type="button" id="mPipBtn">📺 小畫面</button>' +
      '<button class="msub-tbtn close-btn" type="button" id="mCloseBtn">✕ 返回</button>' +
      "</div></div>" +
      '<div class="msub-list" id="mSubList"></div>' +
      '<div class="msub-dock">' +
      '<div class="msub-dock-main">' +
      '<button class="msub-dbtn" type="button" id="mPrevBtn">⏮ 上一句</button>' +
      '<button class="msub-dbtn play-btn" type="button" id="mPlayBtn">⏯ 播放</button>' +
      '<button class="msub-dbtn" type="button" id="mNextBtn">⏭ 下一句</button>' +
      '<button class="msub-dbtn" type="button" id="mLoopBtn">🔁 單句循環</button>' +
      "</div>" +
      '<div class="msub-dock-sub">' +
      '<button class="msub-sbtn" type="button" id="mReplayBtn">↺ 重播本句</button>' +
      '<div style="display:flex;gap:4px;align-items:center;">' +
      '<span style="font-size:.72rem;color:#fde68a;font-weight:700;">語速</span>' +
      '<button class="msub-sbtn m-spd" data-rate="0.75" type="button">0.75×</button>' +
      '<button class="msub-sbtn m-spd" data-rate="0.85" type="button">0.85×</button>' +
      '<button class="msub-sbtn m-spd active" data-rate="1" type="button">1.0×</button>' +
      '<button class="msub-sbtn m-spd" data-rate="1.25" type="button">1.25×</button>' +
      "</div></div></div>";
    document.body.appendChild(modal);

    let mSubFontPx = 21;
    try {
      const mf = Number(global.localStorage.getItem("yt_msub_fs"));
      if (!isNaN(mf) && mf >= 15 && mf <= 36) mSubFontPx = mf;
    } catch (_) {}
    modal.style.setProperty("--m-sub-fs", mSubFontPx + "px");

    let mRendered = false;
    let mFollow = true;
    let mLangIdx = 0;
    let isPlaying = false;
    let hasEverPlayed = false;
    let autoPipOpened = false;

    function ytCmd(func, args) {
      const f = document.getElementById("ytPlayer");
      if (f && f.contentWindow) {
        f.contentWindow.postMessage(JSON.stringify({ event: "command", func: func, args: args || [] }), "*");
      }
    }

    function getActiveIdx() {
      const liveIdxEl = document.getElementById("liveSubIndex");
      if (liveIdxEl) {
        const m = (liveIdxEl.textContent || "").match(/#(\d+)\s*\//);
        if (m) return Number(m[1]) - 1;
      }
      const actEl = subList.querySelector(".sub-item.active[data-cue]");
      return actEl ? Number(actEl.getAttribute("data-cue")) : -1;
    }

    function getLoopIdx() {
      const loopBtn = document.getElementById("loopCueBtn");
      if (loopBtn && loopBtn.classList.contains("loop-on")) {
        const m = (loopBtn.textContent || "").match(/#(\d+)/);
        if (m) return Number(m[1]) - 1;
      }
      const lpEl = subList.querySelector(".sub-item.looping[data-cue]");
      return lpEl ? Number(lpEl.getAttribute("data-cue")) : -1;
    }

    function renderMList() {
      if (mRendered) return;
      const mList = document.getElementById("mSubList");
      const parts = [];
      subsData.forEach(function (c, idx) {
        const zh = c[4] || "";
        const cleanOrig = String(c[2] || "").replace(/\[[^\]]*\]/g, "").replace(/\s+/g, " ").trim();
        parts.push(
          '<div class="msub-item" data-mcue="' + idx + '">' +
          '<div class="msub-item-head">' +
          '<span class="msub-time">#' + (idx + 1) + " · " + fmtSec(c[0]) + "</span>" +
          '<div class="msub-row-acts">' +
          '<button class="msub-rbtn" type="button" data-mloop="' + idx + '">🔁 循環</button>' +
          (cleanOrig ? '<button class="msub-rbtn" type="button" data-sub-tts="' + TTS_CODE + '" data-sub-text="' + escH(cleanOrig) + '">🔊</button>' : "") +
          "</div></div>" +
          '<div class="msub-orig">' + escH(c[2]) + "</div>" +
          (zh ? '<div class="msub-zh">' + escH(zh) + "</div>" : "") +
          "</div>"
        );
      });
      mList.innerHTML = parts.join("");
      mRendered = true;
    }

    function syncMHighlights(forceCenter) {
      if (!mRendered || !document.body.classList.contains("msub-open")) return;
      const actIdx = getActiveIdx();
      const lpIdx = getLoopIdx();
      const cntEl = document.getElementById("mSubCounter");
      if (cntEl) {
        if (lpIdx >= 0) cntEl.textContent = "🔒 循環 #" + (lpIdx + 1) + " / " + subsData.length;
        else if (actIdx >= 0 && subsData[actIdx]) cntEl.textContent = "#" + (actIdx + 1) + " / " + subsData.length + " · " + fmtSec(subsData[actIdx][0]);
        else cntEl.textContent = "📱 全版字幕（共 " + subsData.length + " 句）";
      }
      const mLoopBtn = document.getElementById("mLoopBtn");
      if (mLoopBtn) {
        mLoopBtn.classList.toggle("loop-active", lpIdx >= 0);
        mLoopBtn.textContent = lpIdx >= 0 ? "▶ 解除循環・繼續播" : "🔁 單句循環";
      }
      const mList = document.getElementById("mSubList");
      mList.querySelectorAll(".msub-item.active, .msub-item.looping").forEach(function (el) { el.classList.remove("active", "looping"); });
      mList.querySelectorAll("[data-mloop].active").forEach(function (b) { b.classList.remove("active"); b.textContent = "🔁 循環"; });
      if (lpIdx >= 0) {
        const ml = mList.querySelector('.msub-item[data-mcue="' + lpIdx + '"]');
        if (ml) {
          ml.classList.add("looping");
          const lb = ml.querySelector("[data-mloop]");
          if (lb) { lb.classList.add("active"); lb.textContent = "▶ 繼續播"; }
        }
      }
      const targetIdx = actIdx >= 0 ? actIdx : lpIdx;
      if (targetIdx >= 0) {
        const mel = mList.querySelector('.msub-item[data-mcue="' + targetIdx + '"]');
        if (mel) {
          mel.classList.add("active");
          if (mFollow || forceCenter) {
            const top = mel.offsetTop - mList.offsetTop - mList.clientHeight * 0.34 + mel.clientHeight / 2;
            mList.scrollTo({ top: Math.max(0, top), behavior: forceCenter ? "auto" : "smooth" });
          }
        }
      }
    }

    global.openSubOnlyMode = function () {
      const layout = document.getElementById("splitLayout");
      if (layout) layout.classList.remove("video-hidden");
      renderMList();
      modal.classList.add("open");
      modal.setAttribute("aria-hidden", "false");
      document.body.classList.add("msub-open");
      if (!hasEverPlayed) {
        autoPipOpened = true;
        document.body.classList.add("msub-pip");
        document.getElementById("mPipBtn").classList.add("active");
      }
      syncMHighlights(true);
    };
    global.closeSubOnlyMode = function () {
      modal.classList.remove("open");
      modal.setAttribute("aria-hidden", "true");
      document.body.classList.remove("msub-open", "msub-pip");
      document.getElementById("mPipBtn").classList.remove("active");
    };

    document.getElementById("mCloseBtn").onclick = global.closeSubOnlyMode;
    document.getElementById("mFontDecBtn").onclick = function () {
      mSubFontPx = Math.max(15, mSubFontPx - 2);
      modal.style.setProperty("--m-sub-fs", mSubFontPx + "px");
      try { global.localStorage.setItem("yt_msub_fs", String(mSubFontPx)); } catch (_) {}
    };
    document.getElementById("mFontIncBtn").onclick = function () {
      mSubFontPx = Math.min(36, mSubFontPx + 2);
      modal.style.setProperty("--m-sub-fs", mSubFontPx + "px");
      try { global.localStorage.setItem("yt_msub_fs", String(mSubFontPx)); } catch (_) {}
    };
    document.getElementById("mSubLangBtn").onclick = function () {
      mLangIdx = (mLangIdx + 1) % LANG_MODES.length;
      const cur = LANG_MODES[mLangIdx];
      const mList = document.getElementById("mSubList");
      mList.classList.remove("lang-orig", "lang-zh");
      if (cur.cls) mList.classList.add(cur.cls);
      this.textContent = cur.label;
    };
    document.getElementById("mFollowBtn").onclick = function () {
      mFollow = !mFollow;
      this.classList.toggle("active", mFollow);
    };
    document.getElementById("mPipBtn").onclick = function () {
      autoPipOpened = false;
      const on = document.body.classList.toggle("msub-pip");
      this.classList.toggle("active", on);
    };
    document.getElementById("mPlayBtn").onclick = function () {
      ytCmd(isPlaying ? "pauseVideo" : "playVideo");
      isPlaying = !isPlaying;
      this.textContent = isPlaying ? "⏸ 暫停" : "▶ 播放";
    };
    document.getElementById("mLoopBtn").onclick = function () {
      const wasLoop = getLoopIdx() >= 0;
      if (typeof global.toggleCueLoop === "function") global.toggleCueLoop();
      if (wasLoop) ytCmd("playVideo");
      setTimeout(function () { syncMHighlights(false); }, 30);
    };
    document.getElementById("mReplayBtn").onclick = function () {
      if (typeof global.replayCurrentCue === "function") global.replayCurrentCue();
    };
    function stepLegacyCue(delta) {
      let base = getActiveIdx();
      if (base < 0) base = getLoopIdx();
      if (base < 0) base = 0;
      const target = Math.max(0, Math.min(subsData.length - 1, base + delta));
      if (getLoopIdx() >= 0 && typeof global.toggleCueLoop === "function") global.toggleCueLoop();
      if (typeof global.seekVideo === "function") global.seekVideo(subsData[target][0], true);
      setTimeout(function () { syncMHighlights(true); }, 50);
    }
    document.getElementById("mPrevBtn").onclick = function () { stepLegacyCue(-1); };
    document.getElementById("mNextBtn").onclick = function () { stepLegacyCue(1); };
    modal.querySelectorAll(".m-spd").forEach(function (b) {
      b.onclick = function () {
        const r = Number(b.getAttribute("data-rate")) || 1;
        if (typeof global.setSpeed === "function") global.setSpeed(r, b);
        modal.querySelectorAll(".m-spd").forEach(function (x) { x.classList.toggle("active", x === b); });
      };
    });

    document.getElementById("mSubList").addEventListener("click", function (e) {
      const loopBtn = e.target.closest("[data-mloop]");
      if (loopBtn) {
        e.stopPropagation();
        const idx = Number(loopBtn.getAttribute("data-mloop"));
        const wasSameLoop = getLoopIdx() === idx;
        if (typeof global.toggleCueLoop === "function") global.toggleCueLoop(idx);
        if (wasSameLoop) ytCmd("playVideo");
        setTimeout(function () { syncMHighlights(false); }, 30);
        return;
      }
      const ttsBtn = e.target.closest("[data-sub-tts]");
      if (ttsBtn) {
        e.stopPropagation();
        if (typeof global.speakText === "function") {
          global.speakText(ttsBtn.getAttribute("data-sub-text"), ttsBtn.getAttribute("data-sub-tts"), null, ttsBtn);
        }
        return;
      }
      const row = e.target.closest(".msub-item[data-mcue]");
      if (row) {
        const idx = Number(row.getAttribute("data-mcue"));
        const curLoop = getLoopIdx();
        if (curLoop >= 0 && curLoop !== idx && typeof global.toggleCueLoop === "function") global.toggleCueLoop();
        if (typeof global.seekVideo === "function") global.seekVideo(subsData[idx][0], true);
        setTimeout(function () { syncMHighlights(false); }, 40);
      }
    });

    const obs = new MutationObserver(function () { syncMHighlights(false); });
    const liveIdxEl = document.getElementById("liveSubIndex");
    const loopCueBtn = document.getElementById("loopCueBtn");
    if (liveIdxEl) obs.observe(liveIdxEl, { childList: true, characterData: true, subtree: true });
    if (loopCueBtn) obs.observe(loopCueBtn, { attributes: true, childList: true });
    obs.observe(subList, { attributes: true, subtree: true, attributeFilter: ["class"] });

    global.addEventListener("message", function (ev) {
      if (!ev || typeof ev.data !== "string" || ev.data.indexOf("playerState") === -1) return;
      try {
        const d = JSON.parse(ev.data);
        const st = d && d.info && typeof d.info.playerState === "number" ? d.info.playerState : null;
        if (st === null) return;
        isPlaying = st === 1;
        if (isPlaying) {
          hasEverPlayed = true;
          if (autoPipOpened) {
            autoPipOpened = false;
            document.body.classList.remove("msub-pip");
            document.getElementById("mPipBtn").classList.remove("active");
          }
        }
        const pb = document.getElementById("mPlayBtn");
        if (pb) pb.textContent = isPlaying ? "⏸ 暫停" : "▶ 播放";
      } catch (_) {}
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      installOverrides();
      injectToolbarControls();
      injectAddToFlashcardOnLessons();
      injectFavoriteOnLessons();
      setTimeout(injectMobileSubOnlyOnLessons, 50);
    });
  } else {
    injectToolbarControls();
    injectAddToFlashcardOnLessons();
    injectFavoriteOnLessons();
    setTimeout(injectMobileSubOnlyOnLessons, 50);
  }
})(window);
