(function () {
  const TAB = document.body.dataset.tab || "en";
  const VER = document.body.dataset.ver || "";
  const UID_KEY = "bilingual_flashcard_user_id_v1";
  const VIEW_KEY = "bilingual_index_view_mode_v1";
  const LANG_LABEL = { en: "EN", ja: "JA", mix: "綜合" };

  let manifest = null;
  let searchIndex = null;
  let searchPromise = null;
  const listCache = {};
  const expandedLists = {};
  let currentUid = getUid();

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function getUid() {
    let uid = "";
    try { uid = (localStorage.getItem(UID_KEY) || "").trim().replace(/\s+/g, "_").slice(0, 40); } catch (_) {}
    if (!uid) uid = "user_" + Math.random().toString(36).slice(2, 8);
    try { localStorage.setItem(UID_KEY, uid); } catch (_) {}
    return uid;
  }

  function favKey(u) { return "bilingual_favorites_v1::" + (u || currentUid); }
  function renderUid() {
    const el = document.getElementById("uidLabel");
    if (el) el.textContent = currentUid;
  }

  window.switchPortalUid = function () {
    const next = prompt("請輸入你的 User ID（用於同步最愛與偏好，留空取消）：", currentUid);
    if (!next) return;
    currentUid = next.trim().replace(/\s+/g, "_").slice(0, 40) || currentUid;
    try { localStorage.setItem(UID_KEY, currentUid); } catch (_) {}
    renderUid();
    renderFavorites();
  };

  function renderItemLi(it) {
    const extAttr = it.ext ? ' target="_blank" rel="noopener"' : "";
    if (it.f && it.img) {
      return (
        '<li class="headline-item dir-item" data-lv="' + esc(it.dlv) + '">' +
        '<a class="inline-feature" href="' + esc(it.h) + '"' + extAttr + '>' +
        '<div class="inline-thumb-wrap"><img src="' + esc(it.img) + '" alt="' + esc(it.t) + '" loading="lazy"><span class="inline-play">▶</span></div>' +
        '<div class="inline-feature-text">' +
        '<span class="h-main"><span class="dot ' + esc(it.d) + '"></span><span class="h-title">' + esc(it.t) + '</span></span>' +
        (it.lv ? '<span class="h-lv">' + esc(it.lv) + '</span>' : '') +
        '</div></a></li>'
      );
    }
    return (
      '<li class="headline-item dir-item" data-lv="' + esc(it.dlv) + '">' +
      '<a class="h-link" href="' + esc(it.h) + '"' + extAttr + '>' +
      '<span class="h-main"><span class="dot ' + esc(it.d) + '"></span><span class="h-title">' + esc(it.t) + '</span></span>' +
      (it.lv ? '<span class="h-lv">' + esc(it.lv) + '</span>' : '') +
      '</a></li>'
    );
  }

  function renderSection(sec) {
    const groupsHtml = sec.groups.map(function (g) {
      const gid = g.listId === "sayuriPodcastList" ? ' id="sayuriPodcastGroup" style="margin-top:14px;"'
        : (g.listId === "boSlowEnglishList" || g.listId === "paigeSlowEnglishList") ? ' style="margin-top:14px;padding-top:12px;border-top:1px dashed #64748b;"'
        : "";
      let h = '<div class="unit-group"' + gid + '>';
      if (g.label) h += '<div class="unit-label">' + esc(g.label) + '</div>';
      (g.cards || []).forEach(function (c) {
        h += '<a class="album-card-link" href="' + esc(c.h) + '" target="_blank" rel="noopener"><span>' + esc(c.t) + '</span><span>↗</span></a>';
      });
      if (g.note) h += '<div class="album-mini-note">' + esc(g.note) + '</div>';
      if (g.select && g.select.length) {
        h += '<select class="album-mini-select" aria-label="快速選集" onchange="if(this.value){window.location.href=this.value;}">';
        g.select.forEach(function (opt) {
          h += '<option value="' + esc(opt[0]) + '">' + esc(opt[1]) + '</option>';
        });
        h += '</select>';
      }
      const listHtml = (g.preview || []).map(renderItemLi).join("");
      h += '<ul class="headline-list" id="' + esc(g.listId) + '">' + listHtml + '</ul>';
      if (g.total > g.preview.length) {
        const remain = g.total - g.preview.length;
        h += '<button type="button" class="fold-toggle-btn" id="btn_' + esc(g.listId) + '" data-list-id="' + esc(g.listId) + '" data-total="' + g.total + '" onclick="window.toggleLazyList(\'' + esc(g.listId) + '\')">▼ 展開全部 ' + g.total + ' 篇（還有 ' + remain + ' 篇）</button>';
      }
      h += '</div>';
      return h;
    }).join("");

    return (
      '<section class="' + esc(sec.cls) + '" data-topic="' + esc(sec.topic) + '" data-lang="' + esc(sec.lang) + '">' +
      '<div class="sec-head"><h2>' + esc(sec.title) + '</h2>' +
      (sec.secCount ? '<span class="sec-count">' + esc(sec.secCount) + '</span>' : '') +
      '</div>' + groupsHtml + '</section>'
    );
  }

  window.toggleLazyList = async function (listId) {
    const ul = document.getElementById(listId);
    const btn = document.getElementById("btn_" + listId);
    if (!ul || !btn) return;
    const total = Number(btn.dataset.total || 0);
    const isExp = !!expandedLists[listId];

    if (isExp) {
      // Collapse back to preview
      const secList = (manifest && manifest.sections[TAB]) || [];
      let preview = [];
      secList.forEach(function (s) {
        s.groups.forEach(function (g) {
          if (g.listId === listId) preview = g.preview || [];
        });
      });
      ul.innerHTML = preview.map(renderItemLi).join("");
      expandedLists[listId] = false;
      btn.textContent = "▼ 展開全部 " + total + " 篇（還有 " + (total - preview.length) + " 篇）";
      return;
    }

    btn.textContent = "⏳ 載入中…";
    try {
      if (!listCache[listId]) {
        const res = await fetch("catalog/lists/" + encodeURIComponent(listId) + ".json?v=" + VER);
        listCache[listId] = await res.json();
      }
      ul.innerHTML = listCache[listId].map(renderItemLi).join("");
      expandedLists[listId] = true;
      btn.textContent = "▲ 收合清單（共 " + total + " 篇）";
    } catch (err) {
      btn.textContent = "⚠️ 載入失敗，點此重試";
    }
  };

  function populateTopicSelect(secs) {
    const sel = document.getElementById("topicSelect");
    if (!sel) return;
    sel.innerHTML = '<option value="all">📑 本頁全部專輯（' + secs.length + '）</option>' +
      secs.map(function (s) {
        return '<option value="' + esc(s.topic) + '">' + esc(s.title) + ' (' + s.total + ')</option>';
      }).join("");
  }

  function getColCount() {
    const w = window.innerWidth || 1400;
    if (w <= 680) return 1;
    if (w <= 1180) return 2;
    return 4;
  }

  function layoutBalancedColumns(onlyTopic) {
    const main = document.getElementById("portalMain");
    if (!main || !manifest) return;
    const secs = (manifest.sections && manifest.sections[TAB]) || [];
    const filtered = onlyTopic && onlyTopic !== "all"
      ? secs.filter(function (s) { return s.topic === onlyTopic; })
      : secs;

    const nCols = getColCount();
    main.innerHTML = "";
    const cols = [];
    for (let i = 0; i < nCols; i++) {
      const col = document.createElement("div");
      col.className = "portal-col";
      main.appendChild(col);
      cols.push(col);
    }

    // 1. Always place Favorites at Column 1, Row 1 (top-left!)
    const favTmp = document.createElement("div");
    favTmp.innerHTML = renderFavCard();
    const favEl = favTmp.firstElementChild;
    if (favEl) cols[0].appendChild(favEl);

    // 1b. Pin Slow English right below Favorites in Column 1, Row 2 (on English tab)
    const remaining = [];
    filtered.forEach(function (sec) {
      if (sec.topic === "album-slow-english") {
        const tmp = document.createElement("div");
        tmp.innerHTML = renderSection(sec);
        if (tmp.firstElementChild) cols[0].appendChild(tmp.firstElementChild);
      } else {
        remaining.push(sec);
      }
    });

    // 2. Balance every other section into the currently shortest column (zero whitespace!)
    remaining.forEach(function (sec) {
      const tmp = document.createElement("div");
      tmp.innerHTML = renderSection(sec);
      const el = tmp.firstElementChild;
      if (!el) return;
      let best = 0;
      let bestH = cols[0].offsetHeight;
      for (let i = 1; i < cols.length; i++) {
        const h = cols[i].offsetHeight;
        if (h < bestH) { bestH = h; best = i; }
      }
      cols[best].appendChild(el);
    });

    // Re-bind accordion headers
    main.querySelectorAll(".sec-block .sec-head").forEach(function (head) {
      head.addEventListener("click", function () {
        if (!document.body.classList.contains("accordion-mode")) return;
        head.closest(".sec-block").classList.toggle("collapsed");
      });
    });
  }

  window.applyTopicFilter = function () {
    const sel = document.getElementById("topicSelect");
    const val = sel ? sel.value : "all";
    layoutBalancedColumns(val);
  };

  function loadSearchIndex() {
    if (searchIndex) return Promise.resolve(searchIndex);
    if (!searchPromise) {
      searchPromise = fetch("catalog/search-index.json?v=" + VER)
        .then(function (r) { return r.json(); })
        .then(function (data) { searchIndex = data; return data; });
    }
    return searchPromise;
  }

  let searchTimer = null;
  window.onPortalSearch = function () {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(runPortalSearch, 120);
  };

  async function runPortalSearch() {
    const inp = document.getElementById("searchInput");
    const wrap = document.getElementById("searchResultsWrap");
    const ul = document.getElementById("searchResultsList");
    const cnt = document.getElementById("searchResultsCount");
    const q = ((inp && inp.value) || "").trim().toLowerCase();
    if (!q) {
      if (wrap) wrap.classList.remove("is-open");
      return;
    }
    if (wrap) wrap.classList.add("is-open");
    if (cnt) cnt.textContent = "⏳ 搜尋全站索引中…";
    const idx = await loadSearchIndex();
    const hits = [];
    for (let i = 0; i < idx.length; i++) {
      const row = idx[i]; // [lang, secTitle, title, href, lv, ext]
      if (row[2].toLowerCase().indexOf(q) !== -1 || row[1].toLowerCase().indexOf(q) !== -1 || row[3].toLowerCase().indexOf(q) !== -1) {
        hits.push(row);
        if (hits.length >= 120) break;
      }
    }
    if (cnt) cnt.textContent = "全站搜尋結果：" + hits.length + (hits.length >= 120 ? "+" : "") + " 筆";
    if (!hits.length) {
      ul.innerHTML = '<li class="lazy-loading">找不到符合「' + esc(q) + '」的教材</li>';
      return;
    }
    ul.innerHTML = hits.map(function (r) {
      const extAttr = r[5] ? ' target="_blank" rel="noopener"' : "";
      const lcls = "sr-lang-" + r[0];
      return (
        '<li class="sr-item"><a href="' + esc(r[3]) + '"' + extAttr + '>' +
        '<span><span class="sr-lang ' + lcls + '">' + (LANG_LABEL[r[0]] || r[0]) + '</span> ' + esc(r[2]) + '<span class="sr-sec">· ' + esc(r[1]) + '</span></span>' +
        (r[4] ? '<span class="h-lv">' + esc(r[4]) + '</span>' : '') +
        '</a></li>'
      );
    }).join("");
  }

  window.clearPortalSearch = function () {
    const inp = document.getElementById("searchInput");
    if (inp) inp.value = "";
    const wrap = document.getElementById("searchResultsWrap");
    if (wrap) wrap.classList.remove("is-open");
  };

  function loadFavs() {
    try {
      const arr = JSON.parse(localStorage.getItem(favKey(currentUid)) || "[]");
      return Array.isArray(arr) ? arr : [];
    } catch (_) { return []; }
  }

  window.removePortalFav = function (href) {
    const list = loadFavs().filter(function (it) { return it && it.href !== href; });
    try {
      localStorage.setItem(favKey(currentUid), JSON.stringify(list));
      localStorage.setItem("bilingual_favorites_ts_v1::" + currentUid, String(Date.now()));
    } catch (_) {}
    if (window.BilingualCloudSync && typeof window.BilingualCloudSync.pushFavorites === "function") {
      try { window.BilingualCloudSync.pushFavorites(currentUid, list); } catch (_) {}
    }
    renderFavorites();
  };

  function renderFavCard() {
    const list = loadFavs();
    const body = list.length
      ? '<ul class="headline-list">' + list.map(function (it) {
          const href = String(it.href || "");
          const safeHref = esc(href).replace(/'/g, "&#39;");
          return (
            '<li class="headline-item dir-item fav-item-row">' +
            '<a class="h-link" href="' + esc(href) + '">' +
            '<span class="h-main"><span class="dot dot-2"></span><span class="h-title">' + esc(it.title || href) + '</span></span>' +
            '</a>' +
            '<button type="button" class="fav-del-btn" title="從我的最愛移除" aria-label="移除" onclick="window.removePortalFav(\'' + safeHref + '\')">×</button>' +
            '</li>'
          );
        }).join("") + '</ul>'
      : '<div class="lazy-loading" style="padding:8px 4px;">尚未加入最愛教材。開啟教材後點「☆ 加入最愛」，就會顯示在這裡（跨分頁共用）。</div>';
    return (
      '<section class="sec-block theme-fav" data-topic="favorites" id="favSection">' +
      '<div class="sec-head"><h2>⭐ 我的最愛</h2><span class="sec-count">' + list.length + ' 篇</span></div>' +
      '<div class="unit-group">' + body + '</div></section>'
    );
  }

  function renderFavorites() {
    const list = loadFavs();
    const badge = document.getElementById("favTabBadge");
    if (badge) badge.textContent = String(list.length);
    const favSec = document.getElementById("favSection");
    if (favSec) {
      favSec.outerHTML = renderFavCard();
    }
    const body = document.getElementById("favDrawerList");
    if (!body) return;
    if (!list.length) {
      body.innerHTML = '<li class="lazy-loading">尚未加入最愛教材。打開任何教材後點擊上方「☆ 加入最愛」就會出現在這裡。</li>';
      return;
    }
    body.innerHTML = list.map(function (it) {
      return (
        '<li class="sr-item"><a href="' + esc(it.href || "") + '">' +
        '<span>⭐ ' + esc(it.title || it.href || "") + '</span>' +
        '</a></li>'
      );
    }).join("");
  }

  window.toggleFavDrawer = function () {
    const favSec = document.getElementById("favSection");
    if (favSec) {
      favSec.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    const drawer = document.getElementById("favDrawer");
    const btn = document.getElementById("favTabBtn");
    if (!drawer) return;
    const open = drawer.classList.toggle("is-open");
    if (btn) btn.classList.toggle("active", open);
    renderFavorites();
  };

  window.toggleAllAccordions = function () {
    const blocks = document.querySelectorAll("#portalMain .sec-block");
    const anyCol = document.querySelectorAll("#portalMain .sec-block.collapsed").length > 0;
    blocks.forEach(function (sb) { sb.classList.toggle("collapsed", !anyCol); });
    const btn = document.getElementById("accToggleAllBtn");
    if (btn) btn.textContent = anyCol ? "全部收合" : "全部展開";
  };

  window.setViewMode = function (mode) {
    try { localStorage.setItem(VIEW_KEY, mode); } catch (_) {}
    const isAcc = mode === "accordion";
    document.body.classList.toggle("accordion-mode", isAcc);
    document.getElementById("viewExpandedBtn").classList.toggle("active", !isAcc);
    document.getElementById("viewAccordionBtn").classList.toggle("active", isAcc);
    document.querySelectorAll("#portalMain .sec-block").forEach(function (sb) {
      sb.classList.toggle("collapsed", isAcc);
    });
  };

  const backTopBtn = document.getElementById("backTopBtn");
  if (backTopBtn) {
    window.addEventListener("scroll", function () {
      const y = window.pageYOffset || window.scrollY || document.documentElement.scrollTop || 0;
      backTopBtn.classList.toggle("scrolled", y > 120);
    }, { passive: true });
  }

  async function init() {
    renderUid();
    renderFavorites();
    const main = document.getElementById("portalMain");
    try {
      const res = await fetch("catalog/manifest.json?v=" + VER);
      manifest = await res.json();
      const secs = (manifest.sections && manifest.sections[TAB]) || [];
      layoutBalancedColumns("all");
      populateTopicSelect(secs);
      let lastCols = getColCount();
      window.addEventListener("resize", function () {
        const nextCols = getColCount();
        if (nextCols !== lastCols) {
          lastCols = nextCols;
          const sel = document.getElementById("topicSelect");
          layoutBalancedColumns(sel ? sel.value : "all");
        }
      });

      // Update header & tab badges
      const meta = document.getElementById("brandMetaCount");
      if (meta) meta.textContent = manifest.total.toLocaleString() + " 篇有聲教材";
      const lu = document.getElementById("lastUpdated");
      if (lu) lu.textContent = "最後更新：" + manifest.updatedAt;
      ["en", "ja", "mix"].forEach(function (k) {
        const b = document.getElementById("badge_" + k);
        if (b && manifest.counts) b.textContent = manifest.counts[k].toLocaleString();
      });

      // Accordion click support
      document.querySelectorAll("#portalMain > .sec-block .sec-head").forEach(function (head) {
        head.addEventListener("click", function () {
          if (!document.body.classList.contains("accordion-mode")) return;
          head.closest(".sec-block").classList.toggle("collapsed");
        });
      });

      // Restore view mode
      try {
        if (localStorage.getItem(VIEW_KEY) === "accordion") {
          window.setViewMode("accordion");
        }
      } catch (_) {}
    } catch (err) {
      main.innerHTML = '<div class="lazy-loading">⚠️ 無法載入目錄資料（catalog/manifest.json）。</div>';
    }
  }

  init();
})();
