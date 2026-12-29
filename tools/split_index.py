#!/usr/bin/env python3
"""
將龐大的 study/index.html 拆分為 3 個輕量高效能分頁首頁：
  - study/index.html  → 🇺🇸 英文教材 (data-lang="en")
  - study/ja.html     → 🇯🇵 日文教材 (data-lang="ja")
  - study/mix.html    → 🌐 綜合・閃卡 (data-lang="mix" 及其他語言)

同時輸出按需載入用的 JSON 目錄：
  - study/catalog/manifest.json      （各區塊摘要＋預設前 3 集，秒開）
  - study/catalog/lists/<id>.json    （單一清單完整集數，展開時才載入）
  - study/catalog/search-index.json  （全站搜尋索引，輸入關鍵字時才載入）
"""
from __future__ import annotations

import datetime as dt
import html as html_lib
import json
import pathlib
import re
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC_HTML = ROOT / "index.html"
BACKUP_HTML = ROOT / "tools" / "index_legacy_backup.html"
CAT_DIR = ROOT / "catalog"
LISTS_DIR = CAT_DIR / "lists"

TZ_TAIPEI = dt.timezone(dt.timedelta(hours=8))
NOW_STR = dt.datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d %H:%M")
VER = dt.datetime.now(TZ_TAIPEI).strftime("%Y%m%d%H%M")


def unesc(s: str) -> str:
    return html_lib.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def parse_li_item(li_html: str) -> dict:
    # data-lv
    m_lv = re.search(r'data-lv="([^"]*)"', li_html)
    data_lv = m_lv.group(1) if m_lv else "lv2"

    # link href & target
    m_a = re.search(r'<a\b[^>]*href="([^"]*)"[^>]*>', li_html)
    href = html_lib.unescape(m_a.group(1)) if m_a else ""
    is_ext = bool(re.search(r'target="_blank"', li_html))

    # thumbnail (inline-feature)
    m_img = re.search(r'<img\b[^>]*src="([^"]*)"[^>]*>', li_html)
    thumb = html_lib.unescape(m_img.group(1)) if m_img else ""

    # title
    m_title = re.search(r'<span class="h-title">(.*?)</span>', li_html, flags=re.S)
    title = unesc(m_title.group(1)) if m_title else unesc(li_html)

    # badge text
    m_hlv = re.search(r'<span class="h-lv">(.*?)</span>', li_html, flags=re.S)
    lv_label = unesc(m_hlv.group(1)) if m_hlv else ""

    # dot class
    m_dot = re.search(r'class="dot (dot-\d+)"', li_html)
    dot = m_dot.group(1) if m_dot else "dot-2"

    # is inline-feature card
    is_feature = 'class="inline-feature"' in li_html

    return {
        "h": href,
        "t": title,
        "lv": lv_label,
        "dlv": data_lv,
        "d": dot,
        "img": thumb,
        "f": 1 if is_feature else 0,
        "ext": 1 if is_ext else 0,
    }


def parse_section(sec_html: str, auto_idx: list[int]) -> dict:
    m_open = re.match(r'<section\b([^>]*)>', sec_html)
    attrs = m_open.group(1) if m_open else ""
    m_cls = re.search(r'class="([^"]*)"', attrs)
    m_topic = re.search(r'data-topic="([^"]*)"', attrs)
    m_lang = re.search(r'data-lang="([^"]*)"', attrs)
    cls = m_cls.group(1) if m_cls else "sec-block"
    topic = m_topic.group(1) if m_topic else f"sec_{auto_idx[0]}"
    raw_lang = (m_lang.group(1) if m_lang else "mix").lower()
    lang = raw_lang if raw_lang in ("en", "ja") else "mix"

    m_h2 = re.search(r'<h2>(.*?)</h2>', sec_html, flags=re.S)
    title = unesc(m_h2.group(1)) if m_h2 else topic
    m_cnt = re.search(r'<span class="sec-count">(.*?)</span>', sec_html, flags=re.S)
    sec_count = unesc(m_cnt.group(1)) if m_cnt else ""

    # Split unit-groups
    groups = []
    # Find positions of <div class="unit-group" ...>
    ug_starts = [m.start() for m in re.finditer(r'<div class="unit-group"[^>]*>', sec_html)]
    for i, st in enumerate(ug_starts):
        en = ug_starts[i + 1] if i + 1 < len(ug_starts) else len(sec_html)
        ug_html = sec_html[st:en]

        m_ulbl = re.search(r'<div class="unit-label">(.*?)</div>', ug_html, flags=re.S)
        unit_label = unesc(m_ulbl.group(1)) if m_ulbl else ""

        # flashcard links (can be 0, 1, or more)
        card_links = []
        for cm in re.finditer(r'<a class="album-card-link"[^>]*href="([^"]*)"[^>]*>(.*?)</a>', ug_html, flags=re.S):
            chref = html_lib.unescape(cm.group(1))
            clbl = re.sub(r"\s*↗\s*$", "", unesc(cm.group(2))).strip()
            card_links.append({"h": chref, "t": clbl})

        # mini-select (quick jump)
        select_data = None
        m_sel = re.search(r'<select class="album-mini-select"[^>]*>(.*?)</select>', ug_html, flags=re.S)
        if m_sel:
            opts = []
            for om in re.finditer(r'<option value="([^"]*)">(.*?)</option>', m_sel.group(1), flags=re.S):
                opts.append([html_lib.unescape(om.group(1)), unesc(om.group(2))])
            select_data = opts

        # mini-note (optional)
        m_note = re.search(r'<div class="album-mini-note">(.*?)</div>', ug_html, flags=re.S)
        mini_note = unesc(m_note.group(1)) if m_note else ""

        # headline-list
        m_ul = re.search(r'<ul\b([^>]*)>(.*?)</ul>', ug_html, flags=re.S)
        list_id = ""
        fold_limit = 3
        items = []
        if m_ul:
            ul_attrs, ul_body = m_ul.group(1), m_ul.group(2)
            m_id = re.search(r'id="([^"]*)"', ul_attrs)
            list_id = m_id.group(1) if m_id else f"{topic}_u{i}"
            m_fl = re.search(r'data-fold-limit="(\d+)"', ul_attrs)
            if m_fl:
                fold_limit = int(m_fl.group(1))
            for lm in re.finditer(r'<li\b[^>]*>.*?</li>', ul_body, flags=re.S):
                items.append(parse_li_item(lm.group(0)))

        if not list_id:
            auto_idx[0] += 1
            list_id = f"{topic}_list_{auto_idx[0]}"

        groups.append({
            "label": unit_label,
            "cards": card_links,
            "note": mini_note,
            "select": select_data,
            "listId": list_id,
            "foldLimit": fold_limit,
            "total": len(items),
            "preview": items[:fold_limit],
            "items": items,
        })

    total_items = sum(g["total"] for g in groups)
    return {
        "cls": cls,
        "topic": topic,
        "lang": lang,
        "title": title,
        "secCount": sec_count,
        "total": total_items,
        "groups": groups,
    }


def extract_all():
    if not BACKUP_HTML.exists():
        shutil.copy2(SRC_HTML, BACKUP_HTML)
        print(f"Backed up original index.html -> {BACKUP_HTML}")
    raw = BACKUP_HTML.read_text(encoding="utf-8")

    # Check if there's an existing style block
    m_style = re.search(r"<style>(.*?)</style>", raw, flags=re.S)
    base_css = m_style.group(1) if m_style else ""

    # Parse all sections
    sec_matches = list(re.finditer(r'<section class="sec-block\b.*?</section>', raw, flags=re.S))
    sections = []
    auto_idx = [0]
    for m in sec_matches:
        block = m.group(0)
        if 'id="favSection"' in block or 'data-topic="favorites"' in block:
            continue
        sections.append(parse_section(block, auto_idx))

    CAT_DIR.mkdir(parents=True, exist_ok=True)
    LISTS_DIR.mkdir(parents=True, exist_ok=True)

    search_index = []
    manifest_sections = {"en": [], "ja": [], "mix": []}
    counts = {"en": 0, "ja": 0, "mix": 0}

    for sec in sections:
        lang = sec["lang"]
        counts[lang] += sec["total"]
        mgroups = []
        for g in sec["groups"]:
            items = g.pop("items")
            # Write full list JSON
            (LISTS_DIR / f"{g['listId']}.json").write_text(
                json.dumps(items, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            # Append to flat search index: [lang, secTitle, title, href, lv, ext]
            for it in items:
                search_index.append([lang, sec["title"], it["t"], it["h"], it["lv"], it["ext"]])
            mgroups.append(g)
        sec_meta = {
            "cls": sec["cls"],
            "topic": sec["topic"],
            "lang": lang,
            "title": sec["title"],
            "secCount": sec["secCount"],
            "total": sec["total"],
            "groups": mgroups,
        }
        manifest_sections[lang].append(sec_meta)

    total_all = counts["en"] + counts["ja"] + counts["mix"]
    manifest = {
        "updatedAt": NOW_STR,
        "ver": VER,
        "counts": counts,
        "total": total_all,
        "sections": manifest_sections,
    }
    (CAT_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    (CAT_DIR / "search-index.json").write_text(
        json.dumps(search_index, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    print(
        f"OK extracted {len(sections)} sections | total={total_all} "
        f"(en={counts['en']}, ja={counts['ja']}, mix={counts['mix']}) | search-index={len(search_index)}"
    )
    return base_css, manifest


def write_portal_assets(base_css: str):
    extra_css = """
/* === 3+1 分頁導覽列（輕量多頁首頁） === */
.tab-bar {
  background: #ffffff;
  border-bottom: 2px solid var(--rule);
  position: sticky;
  top: 0;
  z-index: 40;
}
.tab-bar-inner {
  max-width: 1460px;
  margin: 0 auto;
  padding: 0 20px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.tab-links {
  display: flex;
  align-items: center;
  gap: 4px;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}
.tab-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 11px 16px;
  text-decoration: none;
  color: #475569;
  font-size: 0.92rem;
  font-weight: 800;
  border-bottom: 3px solid transparent;
  white-space: nowrap;
  cursor: pointer;
  background: transparent;
  border-top: none;
  border-left: none;
  border-right: none;
  font-family: inherit;
  transition: color 0.14s, background 0.14s, border-color 0.14s;
}
.tab-link:hover { color: var(--navy); background: #f8fafc; }
.tab-link.active {
  color: var(--navy);
  border-bottom-color: #f59e0b;
  background: #f8fafc;
}
.tab-badge {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 800;
  background: #e2e8f0;
  color: #334155;
}
.tab-link.active .tab-badge {
  background: var(--navy);
  color: #ffffff;
}
.search-results-wrap {
  display: none;
  margin: 12px 0 18px;
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid var(--rule);
  border-radius: 8px;
}
.search-results-wrap.is-open { display: block; }
.sr-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  font-size: 0.88rem;
  font-weight: 800;
  color: var(--navy);
}
.sr-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 6px 14px;
}
.sr-item a {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 5px;
  background: #ffffff;
  border: 1px solid var(--rule-soft);
  text-decoration: none;
  color: var(--text);
  font-size: 0.85rem;
}
.sr-item a:hover { border-color: #93c5fd; color: var(--navy); }
.sr-lang {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 0.68rem;
  font-weight: 800;
  flex-shrink: 0;
}
.sr-lang-en { background: #dbeafe; color: #1d4ed8; }
.sr-lang-ja { background: #fce7f3; color: #be185d; }
.sr-lang-mix { background: #fef3c7; color: #b45309; }
.sr-sec { color: #64748b; font-size: 0.72rem; margin-left: 4px; }
.lazy-loading { color: #64748b; font-size: 0.84rem; padding: 8px 4px; }
.fav-drawer { display: none; margin-bottom: 14px; }
.fav-drawer.is-open { display: block; }
@media (max-width: 680px) {
  .tab-link { padding: 10px 11px; font-size: 0.84rem; }
  .sr-list { grid-template-columns: 1fr; }
}
"""
    (CAT_DIR / "portal.css").write_text(base_css + "\n" + extra_css, encoding="utf-8")

    portal_js = r"""(function () {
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
      let h = '<div class="unit-group">';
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

  window.applyTopicFilter = function () {
    const sel = document.getElementById("topicSelect");
    const val = sel ? sel.value : "all";
    document.querySelectorAll("#portalMain > .sec-block").forEach(function (sb) {
      sb.style.display = (val === "all" || sb.dataset.topic === val) ? "" : "none";
    });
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

  function renderFavorites() {
    const list = loadFavs();
    const badge = document.getElementById("favTabBadge");
    if (badge) badge.textContent = String(list.length);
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
    const drawer = document.getElementById("favDrawer");
    const btn = document.getElementById("favTabBtn");
    if (!drawer) return;
    const open = drawer.classList.toggle("is-open");
    if (btn) btn.classList.toggle("active", open);
    renderFavorites();
  };

  window.toggleAllAccordions = function () {
    const blocks = document.querySelectorAll("#portalMain > .sec-block");
    const anyCol = document.querySelectorAll("#portalMain > .sec-block.collapsed").length > 0;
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
    document.querySelectorAll("#portalMain > .sec-block").forEach(function (sb) {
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
      main.innerHTML = secs.map(renderSection).join("");
      populateTopicSelect(secs);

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
"""
    (CAT_DIR / "portal.js").write_text(portal_js, encoding="utf-8")
    print("OK wrote catalog/portal.css and catalog/portal.js")


def write_tab_page(filename: str, tab_key: str, page_title: str, manifest: dict):
    c = manifest["counts"]
    total = manifest["total"]
    html_out = f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>{page_title}｜雙語學習手札</title>
<link rel="stylesheet" href="catalog/portal.css?v={VER}">
</head>
<body data-tab="{tab_key}" data-ver="{VER}">

<header class="masthead">
  <div class="masthead-inner">
    <div class="brand">
      <h1>雙語學習手札</h1>
      <span class="brand-meta"><span id="brandMetaCount">{total:,} 篇有聲教材</span> · <span id="lastUpdated">最後更新：{manifest["updatedAt"]}</span></span>
    </div>
    <div class="masthead-tools">
      <button type="button" class="uid-pill" id="uidPillBtn" onclick="switchPortalUid()" title="點擊切換使用者 ID（跨分頁共用我的最愛）">👤 ID: <span id="uidLabel">...</span></button>
      <input id="searchInput" class="search-box" type="search" placeholder="搜尋全站 {total:,} 篇教材..." oninput="onPortalSearch()">
    </div>
  </div>
</header>

<nav class="tab-bar" aria-label="語言分類分頁">
  <div class="tab-bar-inner">
    <div class="tab-links">
      <a class="tab-link{' active' if tab_key == 'en' else ''}" href="index.html">🇺🇸 英文教材 <span class="tab-badge" id="badge_en">{c['en']:,}</span></a>
      <a class="tab-link{' active' if tab_key == 'ja' else ''}" href="ja.html">🇯🇵 日文教材 <span class="tab-badge" id="badge_ja">{c['ja']:,}</span></a>
      <a class="tab-link{' active' if tab_key == 'mix' else ''}" href="mix.html">🌐 綜合・閃卡 <span class="tab-badge" id="badge_mix">{c['mix']:,}</span></a>
      <button type="button" class="tab-link" id="favTabBtn" onclick="toggleFavDrawer()">⭐ 我的最愛 <span class="tab-badge" id="favTabBadge">0</span></button>
    </div>
    <div class="filter-right" style="padding:6px 0;">
      <select id="topicSelect" class="topic-select" onchange="applyTopicFilter()" aria-label="依專輯篩選">
        <option value="all">📑 本頁全部專輯</option>
      </select>
      <div class="view-switch" role="group" aria-label="目錄檢視方式">
        <button id="viewExpandedBtn" class="view-btn active" type="button" onclick="setViewMode('expanded')">📋 全部展開</button>
        <button id="viewAccordionBtn" class="view-btn" type="button" onclick="setViewMode('accordion')">📂 下拉折疊</button>
      </div>
      <button id="accToggleAllBtn" class="acc-all-btn" type="button" onclick="toggleAllAccordions()">全部展開</button>
    </div>
  </div>
</nav>

<main class="wrap">
  <div id="searchResultsWrap" class="search-results-wrap">
    <div class="sr-head">
      <span id="searchResultsCount">搜尋中…</span>
      <button type="button" class="view-btn" onclick="clearPortalSearch()">✕ 清除搜尋</button>
    </div>
    <ul id="searchResultsList" class="sr-list"></ul>
  </div>

  <section id="favDrawer" class="sec-block theme-fav fav-drawer" data-topic="favorites">
    <div class="sec-head">
      <h2>⭐ 我的最愛（跨分頁共用）</h2>
      <button type="button" class="view-btn" onclick="toggleFavDrawer()">收合</button>
    </div>
    <ul id="favDrawerList" class="sr-list" style="padding-top:6px;"></ul>
  </section>

  <div id="portalMain">
    <div class="lazy-loading">⏳ 正在載入教材目錄…</div>
  </div>
</main>

<button id="backTopBtn" class="back-top" type="button" onclick="window.scrollTo({{ top: 0, behavior: 'smooth' }})" title="回到頁面頂端">⬆ 頂端</button>

<script src="cloud-sync.js?v=1.3" charset="utf-8"></script>
<script src="catalog/portal.js?v={VER}" charset="utf-8"></script>
</body>
</html>
"""
    (ROOT / filename).write_text(html_out, encoding="utf-8")
    print(f"OK wrote {filename} ({len(html_out):,} bytes)")


def main():
    base_css, manifest = extract_all()
    write_portal_assets(base_css)
    write_tab_page("index.html", "en", "英文教材", manifest)
    write_tab_page("ja.html", "ja", "日文教材", manifest)
    write_tab_page("mix.html", "mix", "綜合・閃卡", manifest)


if __name__ == "__main__":
    main()
