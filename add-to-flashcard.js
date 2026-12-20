/*!
 * 雙語學習手札 — 教材頁反白＋右鍵選單「🃏 加入專輯閃卡」(add-to-flashcard.js v1.0)
 * 支援：
 *  - 電腦版：反白任何英文單字／片語 → 按滑鼠右鍵（或點浮動膠囊）→「🃏 加入專輯閃卡」
 *  - 手機版：長按反白文字 → 點旁邊浮動「🃏 加入閃卡」按鈕
 *  - 自動抓取所在字幕／例句原句與中文翻譯，並透過 Google Apps Script 免費自動補齊中／日翻譯
 */
(function (global) {
  "use strict";

  if (global.__addToFlashcardLoaded) return;
  global.__addToFlashcardLoaded = true;

  // 不在閃卡頁或首頁啟用
  const pathStr = String(global.location && global.location.pathname || "");
  if (/\/album_cards\/|flashcards\.html$|\/index\.html$/i.test(pathStr)) return;

  function detectDefaultDeck() {
    const p = decodeURIComponent(pathStr).toLowerCase();
    if (p.includes("japanesesuperimmersion") || p.includes("jsi_")) return "japanese_super_immersion";
    if (p.includes("walk_and_talk_jp")) return "walk_and_talk_jp";
    if (p.includes("interview")) return "interview";
    if (p.includes("cooking")) return "cooking";
    if (p.includes("chibi_maruko_en") || p.includes("櫻桃小丸子")) return "chibi_maruko_en";
    if (p.includes("comprehensible_input")) return "comprehensible_input";
    return "chibi_maruko_en";
  }

  function injectStyles() {
    if (document.getElementById("atf-style")) return;
    const st = document.createElement("style");
    st.id = "atf-style";
    st.textContent =
      ".atf-pill{position:fixed;z-index:2147483000;display:none;background:#002f6c;color:#fff;border:1px solid #f59e0b;border-radius:99px;padding:5px 12px;font:600 13px/1.2 -apple-system,'Segoe UI','Microsoft JhengHei',sans-serif;box-shadow:0 6px 18px rgba(0,0,0,.22);cursor:pointer;white-space:nowrap}" +
      ".atf-pill:hover{background:#004499}" +
      ".atf-menu{position:fixed;z-index:2147483001;display:none;min-width:190px;background:#fff;border:1px solid #cbd5e1;border-radius:10px;box-shadow:0 10px 28px rgba(15,23,42,.22);padding:5px;font:14px/1.3 -apple-system,'Segoe UI','Microsoft JhengHei',sans-serif}" +
      ".atf-menu button{display:flex;align-items:center;gap:8px;width:100%;text-align:left;background:none;border:none;border-radius:7px;padding:8px 10px;cursor:pointer;color:#0f172a;font:inherit}" +
      ".atf-menu button:hover{background:#eff6ff;color:#002f6c}" +
      ".atf-menu .atf-primary{font-weight:700;color:#002f6c}" +
      ".atf-backdrop{position:fixed;inset:0;z-index:2147483002;background:rgba(15,23,42,.5);display:none;align-items:center;justify-content:center;padding:14px}" +
      ".atf-backdrop.open{display:flex}" +
      ".atf-modal{width:100%;max-width:480px;background:#fff;border-radius:14px;box-shadow:0 18px 42px rgba(0,0,0,.28);overflow:hidden;font:14px/1.45 -apple-system,'Segoe UI','Microsoft JhengHei',sans-serif;color:#0f172a}" +
      ".atf-head{background:#002f6c;color:#fff;padding:11px 16px;display:flex;align-items:center;justify-content:space-between;border-bottom:3px solid #f59e0b}" +
      ".atf-head h3{margin:0;font-size:16px}" +
      ".atf-head button{background:none;border:none;color:#fff;font-size:20px;cursor:pointer;line-height:1}" +
      ".atf-body{padding:14px 16px;display:flex;flex-direction:column;gap:9px;max-height:76vh;overflow-y:auto}" +
      ".atf-row2{display:grid;grid-template-columns:1fr 1fr;gap:8px}" +
      ".atf-field label{display:block;font-size:12px;font-weight:600;color:#475569;margin-bottom:3px}" +
      ".atf-field input,.atf-field select,.atf-field textarea{width:100%;box-sizing:border-box;font:inherit;padding:6px 9px;border:1px solid #cbd5e1;border-radius:7px;background:#fff;color:#0f172a}" +
      ".atf-field textarea{resize:vertical;min-height:46px}" +
      ".atf-status{font-size:12px;color:#2563eb;min-height:18px}" +
      ".atf-status.err{color:#dc2626}.atf-status.ok{color:#16a34a}" +
      ".atf-foot{padding:10px 16px;border-top:1px solid #e2e8f0;display:flex;justify-content:flex-end;gap:8px;background:#f8fafc}" +
      ".atf-btn{font:inherit;padding:7px 14px;border-radius:8px;border:1px solid #cbd5e1;background:#fff;cursor:pointer}" +
      ".atf-btn.save{background:#002f6c;color:#fff;border-color:#002f6c;font-weight:600}" +
      ".atf-btn:disabled{opacity:.55;cursor:not-allowed}" +
      ".atf-toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:2147483003;background:#0f172a;color:#fff;padding:9px 16px;border-radius:99px;font:600 13px/1.2 -apple-system,'Segoe UI','Microsoft JhengHei',sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.28);display:none}";
    document.head.appendChild(st);
  }

  function extractContext(sel) {
    const text = (sel.toString() || "").replace(/\s+/g, " ").trim();
    let exEn = "";
    let exZh = "";
    try {
      let node = sel.anchorNode;
      if (node && node.nodeType === 3) node = node.parentElement;
      if (node && node.closest) {
        // 1. 互動同步字幕列 (.sub-item / .sub-line)
        const subRow = node.closest(".sub-item, .sub-row, .live-sub-stage");
        if (subRow) {
          const enEl = subRow.querySelector(".sub-en, .sub-orig, .live-en");
          const zhEl = subRow.querySelector(".sub-zh, .live-zh");
          if (enEl) exEn = enEl.textContent.replace(/\s+/g, " ").trim();
          if (zhEl) exZh = zhEl.textContent.replace(/\s+/g, " ").trim();
        }
        // 2. 例句卡 (.sent-card)
        if (!exEn) {
          const sentCard = node.closest(".sent-card");
          if (sentCard) {
            const enEl = sentCard.querySelector(".en-text");
            const zhEl = sentCard.querySelector(".zh-row");
            if (enEl) exEn = enEl.textContent.replace(/\s+/g, " ").trim();
            if (zhEl) exZh = zhEl.textContent.replace(/^中文翻譯[：:]\s*/, "").replace(/\s+/g, " ").trim();
          }
        }
        // 3. 其他區塊：取所在句子的文字（若長度合理且不等於選取詞本身）
        if (!exEn) {
          const blk = node.closest("p, li, div");
          if (blk) {
            const raw = blk.textContent.replace(/\s+/g, " ").trim();
            if (raw.length > text.length + 4 && raw.length <= 240) {
              exEn = raw;
            }
          }
        }
      }
    } catch (_) {}
    return { en: text, ex_en: exEn, ex_zh: exZh };
  }

  function showToast(msg) {
    let el = document.getElementById("atfToast");
    if (!el) {
      el = document.createElement("div");
      el.id = "atfToast";
      el.className = "atf-toast";
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.style.display = "block";
    global.clearTimeout(el._t);
    el._t = global.setTimeout(function () { el.style.display = "none"; }, 2800);
  }

  let pill, menu, backdrop;
  let lastSelectionData = null;

  function buildUI() {
    injectStyles();

    pill = document.createElement("button");
    pill.type = "button";
    pill.className = "atf-pill";
    pill.textContent = "🃏 加入閃卡";
    document.body.appendChild(pill);

    menu = document.createElement("div");
    menu.className = "atf-menu";
    menu.innerHTML =
      '<button type="button" class="atf-primary" data-act="add">🃏 加入專輯閃卡</button>' +
      '<button type="button" data-act="speak">🔊 朗讀選取文字</button>' +
      '<button type="button" data-act="copy">📋 複製文字</button>';
    document.body.appendChild(menu);

    backdrop = document.createElement("div");
    backdrop.className = "atf-backdrop";
    backdrop.innerHTML =
      '<div class="atf-modal" role="dialog" aria-modal="true">' +
        '<div class="atf-head"><h3>🃏 加入專輯閃卡</h3><button type="button" id="atfClose">&times;</button></div>' +
        '<div class="atf-body">' +
          '<div class="atf-row2">' +
            '<div class="atf-field"><label>目標專輯閃卡</label><select id="atfDeck"></select></div>' +
            '<div class="atf-field"><label>👤 使用者 ID</label><input id="atfUser" type="text" maxlength="40"></div>' +
          '</div>' +
          '<div class="atf-field"><label>英文單字／片語（正面）</label><input id="atfEn" type="text"></div>' +
          '<div class="atf-row2">' +
            '<div class="atf-field"><label>繁體中文（背面）</label><input id="atfZh" type="text" placeholder="自動翻譯中..."></div>' +
            '<div class="atf-field"><label>日文（正面／背面）</label><input id="atfJp" type="text" placeholder="自動翻譯中..."></div>' +
          '</div>' +
          '<div class="atf-field"><label>雙語例句 — 英文</label><textarea id="atfExEn" placeholder="可選填例句"></textarea></div>' +
          '<div class="atf-field"><label>雙語例句 — 日文</label><textarea id="atfExJp" placeholder="自動翻譯中..."></textarea></div>' +
          '<div class="atf-field"><label>雙語例句 — 中文</label><textarea id="atfExZh" placeholder="自動翻譯中..."></textarea></div>' +
          '<div class="atf-status" id="atfStatus"></div>' +
        '</div>' +
        '<div class="atf-foot">' +
          '<button type="button" class="atf-btn" id="atfCancel">取消</button>' +
          '<button type="button" class="atf-btn save" id="atfSave">✅ 存入閃卡</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(backdrop);

    const closeModal = function () { backdrop.classList.remove("open"); };
    backdrop.querySelector("#atfClose").onclick = closeModal;
    backdrop.querySelector("#atfCancel").onclick = closeModal;
    backdrop.onclick = function (e) { if (e.target === backdrop) closeModal(); };

    pill.onmousedown = function (e) { e.preventDefault(); };
    pill.onclick = function () {
      hidePopups();
      if (lastSelectionData) openModal(lastSelectionData);
    };

    menu.onmousedown = function (e) { e.preventDefault(); };
    menu.onclick = function (e) {
      const btn = e.target.closest("button[data-act]");
      if (!btn) return;
      const act = btn.dataset.act;
      const data = lastSelectionData;
      hidePopups();
      if (!data) return;
      if (act === "add") {
        openModal(data);
      } else if (act === "speak") {
        if (typeof global.speakText === "function") global.speakText(data.en, "en-US");
      } else if (act === "copy") {
        try { global.navigator.clipboard.writeText(data.en); showToast("📋 已複製：" + data.en); } catch (_) {}
      }
    };

    backdrop.querySelector("#atfSave").onclick = saveCardFromModal;
  }

  function hidePopups() {
    if (pill) pill.style.display = "none";
    if (menu) menu.style.display = "none";
  }

  function openModal(data) {
    const sync = global.FlashcardCloudSync;
    const decks = (sync && sync.getKnownDecks) ? sync.getKnownDecks() : [
      { id: "chibi_maruko_en", name: "櫻桃小丸子 英文版" },
      { id: "comprehensible_input", name: "Comprehensible Input English" }
    ];
    const deckSel = backdrop.querySelector("#atfDeck");
    deckSel.innerHTML = decks.map(function (d) {
      return '<option value="' + d.id + '">' + d.name + "</option>";
    }).join("");
    deckSel.value = detectDefaultDeck();

    backdrop.querySelector("#atfUser").value = (sync && sync.getUserId) ? sync.getUserId() : "";
    backdrop.querySelector("#atfEn").value = data.en || "";
    backdrop.querySelector("#atfZh").value = "";
    backdrop.querySelector("#atfJp").value = "";
    backdrop.querySelector("#atfExEn").value = data.ex_en || "";
    backdrop.querySelector("#atfExJp").value = "";
    backdrop.querySelector("#atfExZh").value = data.ex_zh || "";

    const st = backdrop.querySelector("#atfStatus");
    st.className = "atf-status";
    st.textContent = "⏳ 正在透過 Google 試算表免費自動翻譯中／日文...";
    backdrop.querySelector("#atfSave").disabled = false;
    backdrop.classList.add("open");

    if (sync && sync.previewCard) {
      sync.previewCard({ en: data.en, ex_en: data.ex_en, ex_zh: data.ex_zh })
        .then(function (res) {
          if (res && res.ok) {
            if (!backdrop.querySelector("#atfZh").value) backdrop.querySelector("#atfZh").value = res.zh || "";
            if (!backdrop.querySelector("#atfJp").value) backdrop.querySelector("#atfJp").value = res.jp || "";
            if (!backdrop.querySelector("#atfExJp").value) backdrop.querySelector("#atfExJp").value = res.ex_jp || "";
            if (!backdrop.querySelector("#atfExZh").value) backdrop.querySelector("#atfExZh").value = res.ex_zh || "";
            st.className = "atf-status ok";
            st.textContent = "✅ 自動翻譯完成，可直接存入或微調內容";
          } else {
            st.className = "atf-status err";
            st.textContent = "⚠️ 自動翻譯暫不可用（請確認 Apps Script 已更新部署為新版本），仍可手動填寫存入";
          }
        })
        .catch(function () {
          st.className = "atf-status err";
          st.textContent = "⚠️ 無法連線至自動翻譯端點，仍可手動填寫";
        });
    }
  }

  function saveCardFromModal() {
    const sync = global.FlashcardCloudSync;
    const en = backdrop.querySelector("#atfEn").value.trim();
    if (!en) {
      showToast("⚠️ 請輸入英文單字或片語");
      return;
    }
    const deckSel = backdrop.querySelector("#atfDeck");
    const deckId = deckSel.value;
    const deckName = deckSel.options[deckSel.selectedIndex] ? deckSel.options[deckSel.selectedIndex].text : deckId;
    const userId = backdrop.querySelector("#atfUser").value.trim();
    const saveBtn = backdrop.querySelector("#atfSave");
    const st = backdrop.querySelector("#atfStatus");

    saveBtn.disabled = true;
    st.className = "atf-status";
    st.textContent = "☁️ 正在寫入 Google 試算表...";

    const relUrl = global.location.href;
    const pageTitle = (document.querySelector("h1") && document.querySelector("h1").textContent.trim()) || document.title || "教材自訂";

    sync.addCustomCard({
      user_id: userId,
      deck_id: deckId,
      en: en,
      zh: backdrop.querySelector("#atfZh").value.trim(),
      jp: backdrop.querySelector("#atfJp").value.trim(),
      ex_en: backdrop.querySelector("#atfExEn").value.trim(),
      ex_jp: backdrop.querySelector("#atfExJp").value.trim(),
      ex_zh: backdrop.querySelector("#atfExZh").value.trim(),
      source_title: pageTitle,
      source_url: relUrl
    })
      .then(function (res) {
        saveBtn.disabled = false;
        if (res && res.ok) {
          backdrop.classList.remove("open");
          showToast("✅ 已加入「" + deckName + "」閃卡：" + en);
        } else {
          st.className = "atf-status err";
          st.textContent = "❌ 存入失敗：" + (res && res.error ? res.error : "請確認 Apps Script 已更新部署");
        }
      })
      .catch(function () {
        saveBtn.disabled = false;
        st.className = "atf-status err";
        st.textContent = "❌ 網路連線失敗，請稍後再試";
      });
  }

  function handleSelectionPopup() {
    if (backdrop && backdrop.classList.contains("open")) return;
    const sel = global.getSelection && global.getSelection();
    if (!sel || sel.isCollapsed) {
      pill.style.display = "none";
      return;
    }
    const text = (sel.toString() || "").replace(/\s+/g, " ").trim();
    // 僅針對 1~80 字元的單字／片語顯示（避免整頁全選時干擾）
    if (!text || text.length > 80 || !/[A-Za-z]/.test(text)) {
      pill.style.display = "none";
      return;
    }
    lastSelectionData = extractContext(sel);
    try {
      const rect = sel.getRangeAt(0).getBoundingClientRect();
      if (!rect || (rect.width === 0 && rect.height === 0)) return;
      const top = Math.max(8, rect.top - 36);
      const left = Math.min(global.innerWidth - 130, Math.max(8, rect.left + rect.width / 2 - 55));
      pill.style.top = top + "px";
      pill.style.left = left + "px";
      pill.style.display = "block";
    } catch (_) {}
  }

  function init() {
    buildUI();

    document.addEventListener("mouseup", function () {
      global.setTimeout(handleSelectionPopup, 20);
    });
    document.addEventListener("touchend", function () {
      global.setTimeout(handleSelectionPopup, 120);
    });

    // 右鍵選單：有反白英文單字／片語時顯示「🃏 加入專輯閃卡」
    document.addEventListener("contextmenu", function (e) {
      if (backdrop && backdrop.classList.contains("open")) return;
      const sel = global.getSelection && global.getSelection();
      const text = sel ? (sel.toString() || "").replace(/\s+/g, " ").trim() : "";
      if (!text || text.length > 80 || !/[A-Za-z]/.test(text)) {
        menu.style.display = "none";
        return;
      }
      e.preventDefault();
      lastSelectionData = extractContext(sel);
      pill.style.display = "none";
      const x = Math.min(global.innerWidth - 205, Math.max(8, e.clientX));
      const y = Math.min(global.innerHeight - 130, Math.max(8, e.clientY));
      menu.style.left = x + "px";
      menu.style.top = y + "px";
      menu.style.display = "block";
    });

    document.addEventListener("mousedown", function (e) {
      if (menu && menu.style.display === "block" && !menu.contains(e.target)) {
        menu.style.display = "none";
      }
      if (pill && pill.style.display === "block" && e.target !== pill) {
        pill.style.display = "none";
      }
    });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        hidePopups();
        if (backdrop) backdrop.classList.remove("open");
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})(window);
