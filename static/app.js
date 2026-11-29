/* CS2 Workshop Map Manager - front-end */
(() => {
  "use strict";

  const CSRF = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const S = {
    data: null,
    items: [],
    localMaps: [],
    accounts: [],
    filter: "all",
    query: "",
    sort: "size-desc",
    selected: new Set(),
    localSelected: new Set(),
    localFilter: "all",
    tab: "workshop",
    detailId: null,
    deleteContext: null,
    forcePending: false,
    busy: false,
    emptyMode: "no-items",
  };

  const FILTERS = new Set(["all", "cleanup", "ghost", "orphan", "subscribed", "missing"]);
  const LOCAL_FILTERS = new Set([
    "all",
    "protected",
    "background",
    "one_v_one",
    "training",
    "awp",
    "play",
    "community",
    "classic",
    "unknown",
  ]);

  // ------------------------------------------------------------------ utils
  const HTML_ESCAPE = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => HTML_ESCAPE[ch]);
  }

  function fmtBytes(bytes) {
    const n = Number(bytes) || 0;
    if (n < 1024) return `${n} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let value = n;
    let index = -1;
    do {
      value /= 1024;
      index += 1;
    } while (value >= 1024 && index < units.length - 1);
    const digits = value >= 100 ? 0 : value >= 10 ? 1 : 2;
    return `${value.toFixed(digits)} ${units[index]}`;
  }

  function fmtNum(value) {
    return Number(value || 0).toLocaleString("zh-CN");
  }

  function fmtDate(epoch) {
    const n = Number(epoch) || 0;
    if (!n) return "—";
    try {
      return new Date(n * 1000).toLocaleDateString("zh-CN", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      });
    } catch {
      return "—";
    }
  }

  function fmtDateTime(epoch) {
    const n = Number(epoch) || 0;
    if (!n) return "—";
    try {
      return new Date(n * 1000).toLocaleString("zh-CN", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return "—";
    }
  }

  function initials(name) {
    const text = String(name || "").trim();
    if (!text) return "?";
    const parts = text.split(/\s+/).filter(Boolean);
    if (parts.length > 1) return (parts[0][0] + parts[1][0]).toUpperCase();
    return Array.from(text).slice(0, 2).join("").toUpperCase();
  }

  function hueFor(value) {
    const n = Number(value) || 0;
    return (n * 47) % 360;
  }

  function icon(name, cls = "icon") {
    return `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
  }

  function errorText(error) {
    return error?.data?.error || error?.message || String(error || "未知错误");
  }

  // ------------------------------------------------------------------ theme
  const THEME_KEY = "cs2mm-theme";

  function currentTheme() {
    return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
  }

  function syncThemeButton() {
    const btn = $("#btn-theme");
    if (!btn) return;
    const label = currentTheme() === "light" ? "切换到深色主题" : "切换到浅色主题";
    btn.setAttribute("aria-label", label);
    btn.title = label;
  }

  function applyTheme(theme, persist = true) {
    const next = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", next === "light" ? "#f4f5f7" : "#0a0c10");
    if (persist) {
      try {
        localStorage.setItem(THEME_KEY, next);
      } catch {
        /* storage may be unavailable; the theme still applies for this session */
      }
    }
    syncThemeButton();
  }

  function toggleTheme() {
    const root = document.documentElement;
    root.classList.add("theme-transition");
    applyTheme(currentTheme() === "light" ? "dark" : "light");
    window.setTimeout(() => root.classList.remove("theme-transition"), 260);
  }

  function initTheme() {
    applyTheme(currentTheme(), false);
    $("#btn-theme")?.addEventListener("click", toggleTheme);
    window.matchMedia?.("(prefers-color-scheme: light)")?.addEventListener?.("change", (event) => {
      let saved = null;
      try {
        saved = localStorage.getItem(THEME_KEY);
      } catch {
        saved = null;
      }
      if (!saved) applyTheme(event.matches ? "light" : "dark", false);
    });
  }

  async function api(url, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set("X-CSRF-Token", CSRF);
    headers.set("Accept", "application/json");
    let body = options.body;
    if (body && typeof body !== "string") {
      headers.set("Content-Type", "application/json");
      body = JSON.stringify(body);
    }
    const response = await fetch(url, { ...options, headers, body });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      const error = new Error(data?.error || `HTTP ${response.status}`);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  // --------------------------------------------------------------- loading
  function showLoading(title, subtitle) {
    $("#loading-text").textContent = title || "正在处理…";
    $("#loading-sub").textContent = subtitle || "请稍候";
    $("#loading").hidden = false;
  }

  function hideLoading() {
    $("#loading").hidden = true;
  }

  // ----------------------------------------------------------------- toast
  function toast(kind, title, message = "", timeout = 4200) {
    const host = $("#toasts");
    const el = document.createElement("div");
    el.className = `toast is-${kind || "info"}`;
    const iconName = kind === "success" ? "check" : kind === "error" ? "warning" : "info";
    el.innerHTML = `${icon(iconName)}<div class="toast-body"><strong></strong><span></span></div>`;
    el.querySelector("strong").textContent = title;
    const sub = el.querySelector("span");
    if (message) sub.textContent = message;
    else sub.remove();
    host.appendChild(el);
    window.setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateX(12px)";
      el.style.transition = "0.2s ease";
      window.setTimeout(() => el.remove(), 220);
    }, timeout);
  }

  // ----------------------------------------------------------------- modal
  function anyModalOpen() {
    return $$(".modal-backdrop").some((el) => !el.hidden);
  }

  function openModal(id) {
    const el = document.getElementById(`modal-${id}`);
    if (!el) return;
    el.hidden = false;
    document.body.style.overflow = "hidden";
    const focusable = el.querySelector("button, input, select, textarea");
    if (focusable) window.setTimeout(() => focusable.focus(), 30);
  }

  function closeModal(id) {
    const el = document.getElementById(`modal-${id}`);
    if (!el) return;
    el.hidden = true;
    if (id === "delete") {
      S.deleteContext = null;
      S.forcePending = false;
    }
    if (id === "detail") S.detailId = null;
    if (!anyModalOpen()) document.body.style.overflow = "";
  }

  function closeAllModals() {
    ["detail", "delete", "settings"].forEach((id) => closeModal(id));
  }

  // --------------------------------------------------------------- rendering
  function badgeList(item) {
    const badges = [];
    if (item.ghost) badges.push(["danger", "他人账号", "订阅账号在本机 userdata 中不存在，Steam 界面通常无法取消"]);
    if (item.orphan) badges.push(["warn", "无本地订阅", "本机账号都没有订阅此地图"]);
    if (item.unmanaged) badges.push(["muted", "未登记", "Steam ACF 中没有该地图的安装记录"]);
    if (item.missing_content) badges.push(["info", "记录残留", "地图文件已不存在，只剩 Steam 记录"]);
    if ((item.subscribed_locally || item.local_subscribers?.length) && !item.ghost) {
      badges.push(["ok", "已订阅", "本机账号正在订阅"]);
    }
    if (item.status?.includes("duplicate")) badges.push(["muted", "重复", "多个 Steam 库中存在同一地图"]);
    return badges
      .slice(0, 2)
      .map(([kind, label, tip]) => `<span class="badge badge-${kind}" title="${esc(tip)}">${esc(label)}</span>`)
      .join("");
  }

  function subscriberList(item) {
    const list = Array.isArray(item.subscribers) ? item.subscribers.slice() : [];
    const seen = new Set(list.map((s) => s.account_id));
    for (const rec of item.local_subscription_accounts || []) {
      if (!seen.has(rec.account_id)) {
        list.push({
          account_id: rec.account_id,
          name: rec.persona,
          local: true,
          ghost: false,
          current: false,
        });
      }
    }
    return list;
  }

  function subscriberChips(item, limit = 2) {
    const list = subscriberList(item);
    if (!list.length) return `<span class="sub-chip is-empty">无订阅账号记录</span>`;
    const chips = list.slice(0, limit).map((sub) => {
      const ghost = !sub.local;
      const tip = ghost
        ? `账号 ${sub.account_id} 不在本机 userdata 中，Steam 无法取消其订阅`
        : `账号 ${sub.account_id}${sub.current ? "（当前账号）" : ""}`;
      return `<span class="sub-chip ${ghost ? "is-ghost" : ""}" title="${esc(tip)}">
        <span class="avatar" style="--h:${hueFor(sub.account_id)}">${esc(initials(sub.name))}</span>
        <span class="sub-name">${esc(sub.name || `账号 ${sub.account_id}`)}</span>
        <em>${ghost ? "缺失" : sub.current ? "当前" : "本机"}</em>
      </span>`;
    });
    if (list.length > limit) chips.push(`<span class="sub-chip is-empty">+${list.length - limit}</span>`);
    return chips.join("");
  }

  function cardHtml(item) {
    const selected = S.selected.has(item.id);
    const subs = subscriberChips(item, 2);
    const hasFolder = Boolean(item.path);
    return `<article class="map-card ${selected ? "is-selected" : ""}" data-id="${esc(item.id)}" tabindex="0" aria-label="${esc(item.title)}">
      <div class="card-media">
        <img class="card-img" src="/api/thumb/${encodeURIComponent(item.id)}?v=1" alt="" loading="lazy" decoding="async">
        <div class="card-shade"></div>
        <div class="card-badges">${badgeList(item)}</div>
        <label class="card-check" title="选择">
          <input type="checkbox" ${selected ? "checked" : ""} aria-label="选择 ${esc(item.title)}">
          <span class="checkmark">${icon("check")}</span>
        </label>
        ${hasFolder ? `<button class="card-open" data-action="open-folder" type="button" title="打开文件夹">${icon("folder")}</button>` : ""}
      </div>
      <div class="card-body">
        <h3 class="card-title" title="${esc(item.title)}">${esc(item.title)}</h3>
        <div class="card-meta">
          <span class="mono">#${esc(item.id)}</span>
          <span class="dot-sep"></span>
          <span>${fmtBytes(item.size)}</span>
          <span class="dot-sep"></span>
          <span>${item.missing_content ? "仅记录" : fmtDate(item.updated)}</span>
        </div>
        <div class="card-subs">${subs}</div>
        <div class="card-footer">
          <button class="btn-link" data-action="detail" type="button">${icon("eye")} 详情</button>
          ${hasFolder
            ? `<button class="btn-link folder-link" data-action="open-folder" type="button">${icon("folder")} 文件夹</button>`
            : `<span class="folder-link" style="color:var(--muted-2);font-size:11px">无本地文件</span>`}
        </div>
      </div>
    </article>`;
  }

  function matchesQuery(item, query) {
    if (!query) return true;
    const haystack = [
      item.title,
      item.local_title,
      item.id,
      item.source_folder,
      item.path,
      ...(item.subscribers || []).map((s) => `${s.name} ${s.account_id}`),
      ...(item.local_subscription_accounts || []).map((a) => `${a.persona} ${a.account_id}`),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  }

  function matchesFilter(item) {
    switch (S.filter) {
      case "cleanup":
        return Boolean(item.needs_cleanup);
      case "ghost":
        return Boolean(item.ghost);
      case "orphan":
        return Boolean(item.orphan);
      case "subscribed":
        return Boolean(item.subscribed_locally || item.local_subscribers?.length);
      case "missing":
        return Boolean(item.missing_content);
      default:
        return true;
    }
  }

  function visibleItems() {
    const query = S.query.trim().toLowerCase();
    const items = S.items.filter((item) => matchesFilter(item) && matchesQuery(item, query));
    const collator = new Intl.Collator("zh-CN", { numeric: true, sensitivity: "base" });
    items.sort((a, b) => {
      switch (S.sort) {
        case "size-asc":
          return a.size - b.size || collator.compare(a.title, b.title);
        case "updated-desc":
          return (b.updated || 0) - (a.updated || 0) || b.size - a.size;
        case "title-asc":
          return collator.compare(a.title, b.title);
        case "id-desc":
          return Number(b.id) - Number(a.id);
        default:
          return b.size - a.size || collator.compare(a.title, b.title);
      }
    });
    return items;
  }

  function activateImages(root) {
    $$("img.card-img, #detail-preview", root).forEach((img) => {
      const done = () => img.classList.add("is-loaded");
      if (img.complete && img.naturalWidth) done();
      else img.addEventListener("load", done, { once: true });
      img.addEventListener(
        "error",
        () => {
          img.style.display = "none";
        },
        { once: true },
      );
    });
  }

  function renderGrid() {
    const grid = $("#grid");
    const empty = $("#empty-state");
    const items = visibleItems();
    grid.innerHTML = items.map(cardHtml).join("");
    grid.hidden = items.length === 0;
    activateImages(grid);

    if (items.length === 0) {
      empty.hidden = false;
      const noItems = S.items.length === 0;
      S.emptyMode = noItems ? "no-items" : "no-match";
      $("#empty-title").textContent = noItems ? "没有找到工坊地图" : "没有符合条件的地图";
      if (noItems) {
        const root = S.data?.config?.steam_root;
        $("#empty-desc").textContent = root
          ? `在 Steam 库中没有找到 CS2（730）工坊内容。请确认 CS2 已安装，或在设置中补充库路径。`
          : "未检测到 Steam 安装目录。请在设置中填写 Steam 根目录，或确认 Steam 已安装。";
        $("#empty-action").textContent = "重新扫描";
      } else {
        $("#empty-desc").textContent = "试试清除搜索内容，或切换到其它筛选条件。";
        $("#empty-action").textContent = "清除筛选";
      }
    } else {
      empty.hidden = true;
    }

    updateSelectAllLabel();
    syncSelectionUI();
  }

  function renderStats() {
    const stats = S.data?.stats || {};
    const accounts = S.accounts || [];
    $("#stat-count").textContent = fmtNum(stats.count);
    $("#stat-size").textContent = fmtBytes(stats.total_size);
    $("#stat-cleanup").textContent = fmtNum(stats.cleanup_count);
    $("#stat-accounts").textContent = fmtNum(stats.local_account_count);

    $("#stat-count-sub").textContent = stats.record_only_count
      ? `${fmtNum(stats.record_only_count)} 条残留记录 · ${fmtNum(stats.content_library_count)} 个内容库`
      : `${fmtNum(stats.content_library_count)} 个内容库 · ${fmtNum(stats.library_count)} 个 Steam 库`;
    $("#stat-size-sub").textContent = `${fmtNum(stats.count)} 个地图文件夹 · 实际占用`;
    $("#stat-cleanup-sub").textContent = stats.cleanup_count
      ? `${fmtBytes(stats.cleanup_size)} · ${fmtNum(stats.ghost_count)} 张他人账号`
      : "没有发现需要清理的项目";
    const names = accounts.map((a) => a.persona).filter(Boolean);
    $("#stat-accounts-sub").textContent = names.length
      ? names.slice(0, 2).join(" / ") + (names.length > 2 ? ` +${names.length - 2}` : "")
      : "未读取到 userdata 账号";

    const counts = {
      all: S.items.length,
      cleanup: stats.cleanup_count || 0,
      ghost: stats.ghost_count || 0,
      orphan: stats.orphan_count || 0,
      subscribed: stats.subscribed_count || 0,
      missing: stats.missing_count || 0,
    };
    $$("[data-count]").forEach((el) => {
      el.textContent = fmtNum(counts[el.dataset.count] || 0);
    });

    const localStats = S.data?.local_maps?.stats || {};
    $("#local-count").textContent = fmtNum(localStats.count);
    $("#local-size").textContent = fmtBytes(localStats.total_size);
    $("#local-protected").textContent = fmtNum(localStats.protected_count);
    $("#local-protected-sub").textContent = localStats.protected_count
      ? `${fmtBytes(localStats.protected_size)} · 官方 / 主页背景 / 系统`
      : "未发现受保护地图";
    $("#local-candidate").textContent = fmtNum(localStats.candidate_count);
    $("#local-candidate-sub").textContent = localStats.candidate_count
      ? `${fmtBytes(localStats.candidate_size)} · 确认不用后再删`
      : "没有 1v1 候选";

    const localCounts = localFilterCounts();
    $$("[data-local-count]").forEach((el) => {
      el.textContent = fmtNum(localCounts[el.dataset.localCount] || 0);
    });

    const cleanupBtn = $("#btn-cleanup-records");
    cleanupBtn.disabled = !stats.missing_count;
    cleanupBtn.title = stats.missing_count
      ? `清理 ${stats.missing_count} 条文件已不存在的 Steam 记录`
      : "没有需要清理的残留记录";
  }

  function renderAlerts() {
    const host = $("#alert-area");
    const data = S.data || {};
    const stats = data.stats || {};
    const config = data.config || {};
    const alerts = [];

    if (data.fatal_error) {
      alerts.push(`<div class="alert alert-danger">${icon("warning")}<div><strong>扫描出错</strong><small>${esc(data.fatal_error)}</small></div></div>`);
    }

    if (stats.ghost_count > 0) {
      alerts.push(`<div class="alert alert-danger">
        ${icon("warning")}
        <div><strong>${fmtNum(stats.ghost_count)} 张地图被本机已不存在的账号订阅</strong>
        <small>这些订阅记录指向的账号在本机 userdata 中不存在，Steam 界面通常无法取消，因此地图删不掉。可以在这里直接清理。</small></div>
        <div class="alert-actions"><button class="btn btn-danger-ghost btn-xs" data-action="filter" data-filter="ghost" type="button">查看这些地图</button></div>
      </div>`);
    }

    if (data.steam_running?.running) {
      const names = (data.steam_running.processes || []).map((p) => (p === "cs2.exe" ? "CS2" : "Steam")).join(" / ") || "Steam";
      alerts.push(`<div class="alert alert-warn">
        ${icon("warning")}
        <div><strong>${esc(names)} 正在运行</strong><small>删除前建议先退出 Steam / CS2，否则订阅记录可能被覆盖。程序会要求再次确认后才强制继续。</small></div>
      </div>`);
    }

    if (stats.orphan_count > 0) {
      alerts.push(`<div class="alert alert-warn">
        ${icon("info")}
        <div><strong>${fmtNum(stats.orphan_count)} 张地图没有本地订阅记录</strong><small>可能是其他账号下载、手动放入，或订阅记录已损坏。删除不会影响当前账号的订阅。</small></div>
        <div class="alert-actions"><button class="btn btn-ghost btn-xs" data-action="filter" data-filter="orphan" type="button">筛选</button></div>
      </div>`);
    }

    if (config.steam_root && !config.userdata_exists) {
      alerts.push(`<div class="alert alert-warn">
        ${icon("warning")}
        <div><strong>没有找到 Steam userdata</strong><small>无法读取账号订阅信息。请在设置中填写正确的 userdata 路径。</small></div>
        <div class="alert-actions"><button class="btn btn-ghost btn-xs" data-action="settings" type="button">设置</button></div>
      </div>`);
    }

    if (!config.steam_root || !(config.libraries || []).some((lib) => lib.workshop_content_exists)) {
      alerts.push(`<div class="alert alert-info">
        ${icon("info")}
        <div><strong>未找到 CS2 工坊内容目录</strong><small>请确认 CS2 已安装，并在设置中补充所有 Steam 库路径。</small></div>
        <div class="alert-actions"><button class="btn btn-ghost btn-xs" data-action="settings" type="button">打开设置</button></div>
      </div>`);
    }

    if (data.metadata_summary?.error) {
      alerts.push(`<div class="alert alert-info">
        ${icon("info")}
        <div><strong>Steam 详情获取失败</strong><small>已使用本地 publish_data.txt 的标题和占位封面；联网后可点击刷新重试。</small></div>
      </div>`);
    }

    if (Array.isArray(data.errors) && data.errors.length) {
      const shown = data.errors.slice(0, 2).map((err) => esc(err)).join("<br>");
      const more = data.errors.length > 2 ? `<br>还有 ${data.errors.length - 2} 条…` : "";
      alerts.push(`<div class="alert alert-info">${icon("info")}<div><strong>扫描提示</strong><small>${shown}${more}</small></div></div>`);
    }

    host.innerHTML = alerts.slice(0, 5).join("");
  }

  function updateSteamStatus() {
    const pill = $("#steam-status");
    const text = $(".status-text", pill);
    pill.classList.remove("is-running", "is-offline");
    const config = S.data?.config || {};
    const running = S.data?.steam_running || {};
    if (!config.steam_root) {
      text.textContent = "未检测到 Steam";
      pill.classList.add("is-offline");
      pill.title = "请在设置中填写 Steam 根目录";
      return;
    }
    if (running.running) {
      const names = (running.processes || []).map((p) => (p === "cs2.exe" ? "CS2" : "Steam"));
      text.textContent = `${names.join(" / ")} 运行中`;
      pill.classList.add("is-running");
      pill.title = "删除前建议退出 Steam / CS2";
    } else {
      text.textContent = "Steam 未运行";
      pill.title = "可以安全清理订阅记录";
    }
  }

  function syncFilterChips() {
    $$("#filters .chip").forEach((chip) => {
      chip.classList.toggle("is-active", chip.dataset.filter === S.filter);
    });
  }

  function syncLocalFilterChips() {
    $$("#local-filters .chip").forEach((chip) => {
      chip.classList.toggle("is-active", chip.dataset.localFilter === S.localFilter);
    });
  }

  function localFilterCounts() {
    const stats = S.data?.local_maps?.stats || {};
    const categories = stats.categories || {};
    const count = (key) => Number(categories[key]?.count || 0);
    return {
      all: Number(stats.count ?? S.localMaps.length),
      protected: Number(stats.protected_count ?? count("background") + count("official") + count("system")),
      background: count("background"),
      one_v_one: count("one_v_one"),
      training: count("training"),
      awp: count("awp"),
      play: count("movement") + count("fun"),
      community: count("community"),
      classic: count("classic"),
      unknown: count("unknown"),
    };
  }

  function matchesLocalFilter(map, filter) {
    if (filter === "all") return true;
    if (filter === "protected") return Boolean(map.protected);
    if (filter === "play") return map.category === "movement" || map.category === "fun";
    return map.category === filter;
  }

  function setLocalFilter(filter) {
    S.localFilter = LOCAL_FILTERS.has(filter) ? filter : "all";
    syncLocalFilterChips();
    renderLocal();
  }

  function syncSelectionUI() {
    $$("#grid .map-card").forEach((card) => {
      const id = card.dataset.id;
      const selected = S.selected.has(id);
      card.classList.toggle("is-selected", selected);
      const check = $('input[type="checkbox"]', card);
      if (check) check.checked = selected;
    });
    updateSelectionBar();
    updateSelectAllLabel();
  }

  function updateSelectAllLabel() {
    const btn = $("#btn-select-all");
    const visible = visibleItems();
    const allSelected = visible.length > 0 && visible.every((item) => S.selected.has(item.id));
    btn.textContent = allSelected ? "取消全选" : "全选";
  }

  function updateSelectionBar() {
    const bar = $("#selection-bar");
    if (S.tab !== "workshop" || S.selected.size === 0) {
      bar.hidden = true;
      return;
    }
    bar.hidden = false;
    $("#sel-count").textContent = fmtNum(S.selected.size);
    const size = S.items.filter((item) => S.selected.has(item.id)).reduce((sum, item) => sum + (item.size || 0), 0);
    $("#sel-size").textContent = fmtBytes(size);
  }

  function renderLocal() {
    const tbody = $("#local-table-body");
    const empty = $("#local-empty");
    const query = ($("#local-search").value || "").trim().toLowerCase();
    const maps = S.localMaps.filter((map) => {
      if (!matchesLocalFilter(map, S.localFilter)) return false;
      if (!query) return true;
      return `${map.name} ${map.stem} ${map.path} ${map.category_label}`.toLowerCase().includes(query);
    });

    tbody.innerHTML = maps
      .map((map) => {
        const selected = S.localSelected.has(map.path);
        const protectedRow = Boolean(map.protected);
        const platform = map.platform
          ? `<span class="platform-tag" title="平台标识">${esc(map.platform)}</span>`
          : "";
        const lock = protectedRow ? icon("lock") : "";
        const protectedReason = map.protected_reason || `${map.category_label}受保护，不能删除`;
        return `<tr class="${selected ? "is-selected" : ""}${protectedRow ? " is-protected" : ""}" data-path="${esc(map.path)}" data-protected="${protectedRow ? "1" : "0"}">
          <td class="col-check">
            <label class="row-check" title="${protectedRow ? esc(protectedReason) : "选择"}">
              <input type="checkbox" data-local-check ${selected ? "checked" : ""} ${protectedRow ? "disabled" : ""} aria-label="选择 ${esc(map.name)}">
              <span class="checkmark">${icon("check")}</span>
            </label>
          </td>
          <td><div class="file-name"><span class="file-icon">${icon("map")}</span><div><strong title="${esc(map.path)}">${esc(map.name)}</strong><small>${esc(map.stem)}</small></div></div></td>
          <td><div class="category-cell"><span class="category-badge cat-${esc(map.category)}" title="${esc(map.category_desc)}">${lock}${esc(map.category_label)}</span>${platform}</div></td>
          <td class="mono">${fmtBytes(map.size)}</td>
          <td class="muted">${fmtDateTime(map.modified)}</td>
          <td class="col-actions">
            <button class="btn btn-ghost btn-xs" data-action="local-open" type="button">${icon("folder")} 文件夹</button>
            ${
              protectedRow
                ? `<button class="btn btn-ghost btn-xs" type="button" disabled title="${esc(protectedReason)}">${icon("lock")} 受保护</button>`
                : `<button class="btn btn-danger-ghost btn-xs" data-action="local-delete-one" type="button">${icon("trash")} 删除</button>`
            }
          </td>
        </tr>`;
      })
      .join("");

    empty.hidden = maps.length > 0;
    if (maps.length === 0) {
      const hasAny = S.localMaps.length > 0;
      empty.querySelector("h2").textContent = hasAny ? "当前分类没有地图" : "没有找到本地地图";
      empty.querySelector("p").textContent = hasAny
        ? query
          ? "试试清除搜索内容，或切换到其它分类。"
          : "切换分类看看其它地图，或选择“全部”。"
        : "如果 CS2 安装在其它 Steam 库，请在设置中补充库路径。";
    }
    syncLocalSelectionUI();
  }

  function syncLocalSelectionUI() {
    const rows = $$("#local-table-body tr");
    rows.forEach((row) => {
      const selected = S.localSelected.has(row.dataset.path);
      row.classList.toggle("is-selected", selected);
      const check = $('input[data-local-check]', row);
      if (check) check.checked = selected;
    });
    const selectable = rows.filter((row) => row.dataset.protected !== "1");
    const visiblePaths = selectable.map((row) => row.dataset.path);
    const selectedVisible = visiblePaths.filter((path) => S.localSelected.has(path));
    const all = $("#local-check-all");
    all.disabled = visiblePaths.length === 0;
    all.checked = visiblePaths.length > 0 && selectedVisible.length === visiblePaths.length;
    all.indeterminate = selectedVisible.length > 0 && selectedVisible.length < visiblePaths.length;

    const btn = $("#local-delete");
    btn.disabled = S.localSelected.size === 0;
    btn.innerHTML = `${icon("trash")} 删除选中${S.localSelected.size ? ` (${S.localSelected.size})` : ""}`;
    const selectAllBtn = $("#local-select-all");
    selectAllBtn.disabled = visiblePaths.length === 0;
    selectAllBtn.title = visiblePaths.length === 0 ? "当前没有可删除的地图" : "";
    selectAllBtn.textContent =
      visiblePaths.length > 0 && selectedVisible.length === visiblePaths.length ? "取消全选" : "全选";
  }

  function renderAll() {
    renderStats();
    renderAlerts();
    renderGrid();
    renderLocal();
    updateSteamStatus();
    syncFilterChips();
    syncLocalFilterChips();
    if (!$("#modal-settings").hidden) renderSettingsLibraries();
  }

  // ----------------------------------------------------------------- detail
  function openDetail(id) {
    const item = S.items.find((entry) => entry.id === String(id));
    if (!item) return;
    S.detailId = item.id;
    const preview = $("#detail-preview");
    preview.style.display = "";
    preview.classList.remove("is-loaded");
    preview.src = `/api/thumb/${encodeURIComponent(item.id)}?v=1`;
    activateImages($("#modal-detail"));

    $("#detail-title").textContent = item.title;
    $("#detail-id").textContent = `#${item.id}`;
    $("#detail-size").textContent = fmtBytes(item.size);
    $("#detail-updated").textContent = item.missing_content ? "仅剩 Steam 记录" : `更新于 ${fmtDateTime(item.updated)}`;
    $("#detail-badges").innerHTML = badgeList(item);

    const subs = subscriberList(item);
    const subHost = $("#detail-subscribers");
    if (!subs.length) {
      subHost.innerHTML = `<div class="subscriber-empty">没有订阅账号记录。该地图可能是手动放入，或订阅记录已损坏。</div>`;
    } else {
      subHost.innerHTML = subs
        .map((sub) => {
          const ghost = !sub.local;
          return `<div class="subscriber ${ghost ? "is-ghost" : ""}" title="账号 ${sub.account_id}">
            <span class="avatar" style="--h:${hueFor(sub.account_id)}">${esc(initials(sub.name))}</span>
            <span class="sub-meta"><span>${esc(sub.name || `账号 ${sub.account_id}`)}</span><small>${esc(String(sub.account_id))}</small></span>
            <span class="tag">${ghost ? "缺失账号" : sub.current ? "当前账号" : "本机"}</span>
          </div>`;
        })
        .join("");
    }

    const description = item.description || "暂无简介。启用“从 Steam 获取封面与详情”并联网刷新后，可以在这里看到工坊简介。";
    $("#detail-description").textContent = description;
    $("#detail-path").textContent = item.path || "—";
    $("#detail-path").title = item.path || "";
    $("#detail-files").textContent = item.file_count
      ? `${fmtNum(item.file_count)} 个文件`
      : "无文件";
    $("#detail-source").textContent = item.source_folder || "—";
    $("#detail-workshop-stats").textContent = item.metadata
      ? `${fmtNum(item.subscriptions)} 订阅 · ${fmtNum(item.views)} 浏览`
      : "未获取（可联网刷新）";

    const folderBtn = $("#detail-open-folder");
    folderBtn.disabled = !item.path;
    const deleteBtn = $("#detail-delete");
    deleteBtn.innerHTML = `${icon("trash")} ${item.has_content ? "删除此地图" : "清理此记录"}`;

    openModal("detail");
  }

  // ----------------------------------------------------------------- delete
  function openDelete(type, ids) {
    const list = type === "workshop"
      ? S.items.filter((item) => ids.includes(item.id))
      : S.localMaps.filter((map) => ids.includes(map.path) && !map.protected);
    if (!list.length) {
      toast("warn", "没有可删除的地图", "官方、主页背景或系统地图受保护，或文件已经不存在。");
      return;
    }

    S.deleteContext = { type, ids: list.map((entry) => (type === "workshop" ? entry.id : entry.path)) };
    S.forcePending = false;

    const total = list.reduce((sum, entry) => sum + (entry.size || 0), 0);
    const skipped = type === "local" ? Math.max(0, ids.length - list.length) : 0;
    $("#delete-title").textContent = type === "workshop" ? "删除工坊地图" : "删除本地地图";
    $("#delete-summary").textContent = type === "workshop"
      ? `将处理 ${list.length} 张地图，共 ${fmtBytes(total)}。文件与 ACF 安装记录会清理，订阅记录默认一并移除。`
      : `将删除 ${list.length} 个地图文件，共 ${fmtBytes(total)}。${skipped ? `已自动排除 ${skipped} 个受保护文件。` : ""}`;

    $("#delete-list").innerHTML = list
      .map((entry) => `<div class="delete-item">
        <span class="id">${type === "workshop" ? `#${esc(entry.id)}` : esc(entry.stem || entry.name)}</span>
        <span class="name" title="${esc(entry.name || entry.title)}">${esc(entry.title || entry.name)}</span>
        <span class="size">${entry.size ? fmtBytes(entry.size) : "仅记录"}</span>
      </div>`)
      .join("");

    const cleanLine = $("#delete-clean-subs").closest(".check-line");
    cleanLine.hidden = type !== "workshop";
    $("#delete-clean-subs").checked = true;
    const recycle = $('input[name="delete-mode"][value="recycle"]');
    if (recycle) recycle.checked = true;

    $("#delete-warning").hidden = !S.data?.steam_running?.running;
    const confirmBtn = $("#btn-confirm-delete");
    confirmBtn.disabled = false;
    confirmBtn.textContent = `删除 ${list.length} 项`;
    openModal("delete");
  }

  async function confirmDelete() {
    if (S.busy || !S.deleteContext) return;
    const ctx = S.deleteContext;
    const mode = $('input[name="delete-mode"]:checked')?.value || "recycle";
    const cleanSubs = $("#delete-clean-subs").checked;
    const force = S.forcePending;
    S.busy = true;
    $("#btn-confirm-delete").disabled = true;
    showLoading(mode === "recycle" ? "正在移入回收站…" : "正在永久删除…", "正在删除文件并清理 Steam 记录");
    try {
      const result = ctx.type === "workshop"
        ? await api("/api/delete", {
            method: "POST",
            body: { ids: ctx.ids, mode, clean_subscriptions: cleanSubs, force },
          })
        : await api("/api/local/delete", {
            method: "POST",
            body: { paths: ctx.ids, mode, force },
          });

      const deleted = Array.isArray(result.deleted) ? result.deleted : [];
      const errors = Array.isArray(result.errors) ? result.errors : [];
      if (deleted.length) {
        const verb = mode === "recycle" ? "已移入回收站" : "已永久删除";
        toast("success", verb, `共 ${deleted.length} 项 · ${fmtBytes(result.total_size || 0)}`);
      }
      if (errors.length) {
        toast("error", "部分项目未完成", errors[0], 7000);
      }
      if (deleted.length) {
        closeModal("delete");
        if (ctx.type === "workshop") S.selected.clear();
        else S.localSelected.clear();
        await reloadState(false);
      } else if (!errors.length) {
        toast("info", "没有删除任何项目", "请确认选择的地图仍然存在。");
      }
    } catch (error) {
      if (error.status === 409 && error.data?.need_force) {
        S.forcePending = true;
        $("#delete-warning").hidden = false;
        $("#btn-confirm-delete").textContent = "仍要强制删除";
        toast("warn", "Steam 正在运行", "建议先退出 Steam / CS2；再次点击“仍要强制删除”可继续。", 6500);
      } else {
        toast("error", "删除失败", errorText(error), 7000);
      }
    } finally {
      S.busy = false;
      $("#btn-confirm-delete").disabled = false;
      hideLoading();
    }
  }

  async function cleanupRecords(force = false) {
    if (S.busy) return;
    if (!force) {
      const ok = window.confirm("将清理文件已经不存在、但 Steam ACF 中仍有记录的条目。\n\n会先自动备份 ACF 文件。是否继续？");
      if (!ok) return;
    }
    S.busy = true;
    showLoading("正在清理残留记录…", "移除文件已不存在的 ACF 条目");
    let retry = false;
    try {
      const result = await api("/api/cleanup", { method: "POST", body: { force } });
      if (result.removed?.length) {
        toast("success", "已清理残留记录", `移除了 ${result.removed.length} 条无效记录`);
        await reloadState(false);
      } else {
        toast("info", "没有需要清理的记录", "ACF 中的条目都与本地文件对应。");
      }
    } catch (error) {
      if (error.status === 409 && error.data?.need_force) {
        if (window.confirm("Steam / CS2 正在运行，强制清理可能被 Steam 覆盖。仍要继续？")) retry = true;
      } else {
        toast("error", "清理失败", errorText(error));
      }
    } finally {
      S.busy = false;
      hideLoading();
      if (retry) cleanupRecords(true);
    }
  }

  // ----------------------------------------------------------------- settings
  function renderSettingsLibraries() {
    const host = $("#settings-libraries");
    const libraries = S.data?.config?.libraries || [];
    if (!libraries.length) {
      host.innerHTML = `<div class="library-row"><span class="lib-path">未检测到 Steam 库</span></div>`;
      return;
    }
    host.innerHTML = libraries
      .map((lib) => {
        const tags = [];
        if (lib.workshop_content_exists) tags.push(`<span class="lib-tag ok">工坊内容</span>`);
        if (lib.cs2_installed) tags.push(`<span class="lib-tag ok">CS2</span>`);
        if (lib.appworkshop_exists) tags.push(`<span class="lib-tag ok">ACF</span>`);
        if (!lib.exists) tags.push(`<span class="lib-tag off">路径不存在</span>`);
        else if (!lib.workshop_content_exists) tags.push(`<span class="lib-tag warn">无工坊</span>`);
        return `<div class="library-row" title="${esc(lib.path)}">
          ${icon("hdd")}
          <span class="lib-path">${esc(lib.path)}</span>
          ${tags.join("")}
        </div>`;
      })
      .join("");
  }

  function openSettings() {
    const config = S.data?.config || {};
    const options = config.options || {};
    $("#setting-root").value = config.steam_root || "";
    $("#setting-userdata").value = config.steam_userdata_path || "";
    $("#setting-extra").value = (config.extra_libraries || []).join("\n");
    $("#setting-metadata").checked = options.fetch_metadata !== false;
    $("#setting-browser").checked = options.open_browser !== false;
    $("#settings-config-path").textContent = S.data?.config_path || "—";
    renderSettingsLibraries();
    openModal("settings");
  }

  async function saveSettings() {
    if (S.busy) return;
    const payload = {
      steam_root: $("#setting-root").value.trim(),
      steam_userdata_path: $("#setting-userdata").value.trim(),
      extra_libraries: $("#setting-extra").value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean),
      options: {
        fetch_metadata: $("#setting-metadata").checked,
        open_browser: $("#setting-browser").checked,
      },
    };
    S.busy = true;
    showLoading("正在保存设置…", "重新扫描 Steam 库与工坊地图");
    try {
      const data = await api("/api/settings", { method: "POST", body: payload });
      applyState(data);
      closeModal("settings");
      const libCount = data?.config?.libraries?.length || 0;
      toast("success", "设置已保存", `检测到 ${libCount} 个 Steam 库，共 ${data?.stats?.count || 0} 张工坊地图`);
    } catch (error) {
      toast("error", "保存失败", errorText(error), 7000);
    } finally {
      S.busy = false;
      hideLoading();
    }
  }

  // ------------------------------------------------------------------- state
  function applyState(data) {
    S.data = data || {};
    S.items = Array.isArray(data?.items) ? data.items : [];
    S.accounts = Array.isArray(data?.accounts) ? data.accounts : [];
    S.localMaps = Array.isArray(data?.local_maps?.maps) ? data.local_maps.maps : [];

    const itemIds = new Set(S.items.map((item) => item.id));
    S.selected = new Set([...S.selected].filter((id) => itemIds.has(id)));
    const localPaths = new Set(S.localMaps.filter((map) => !map.protected).map((map) => map.path));
    S.localSelected = new Set([...S.localSelected].filter((path) => localPaths.has(path)));
    if (!FILTERS.has(S.filter)) S.filter = "all";
    if (!LOCAL_FILTERS.has(S.localFilter)) S.localFilter = "all";

    if (S.detailId && !itemIds.has(S.detailId)) closeModal("detail");
    renderAll();
  }

  async function reloadState(show = true) {
    if (show) showLoading("正在刷新…", "重新读取 Steam 库与地图文件");
    try {
      const data = await api("/api/state");
      applyState(data);
    } catch (error) {
      toast("error", "刷新失败", errorText(error));
    } finally {
      if (show) hideLoading();
    }
  }

  async function initialLoad() {
    if (S.busy) return;
    S.busy = true;
    showLoading("正在扫描 Steam 库…", "读取工坊地图、账号订阅与本地文件");
    try {
      const data = await api("/api/state");
      applyState(data);
      if (data?.metadata_summary?.error) {
        toast("info", "封面获取失败", "已使用本地标题和占位封面，联网后可刷新重试。");
      }
    } catch (error) {
      toast("error", "加载失败", errorText(error), 7000);
      $("#empty-state").hidden = false;
      $("#empty-title").textContent = "加载失败";
      $("#empty-desc").textContent = errorText(error);
      $("#empty-action").textContent = "重新扫描";
      S.emptyMode = "no-items";
    } finally {
      S.busy = false;
      hideLoading();
    }
  }

  async function refresh(forceMetadata = false) {
    if (S.busy) return;
    S.busy = true;
    showLoading(forceMetadata ? "正在刷新封面与详情…" : "正在重新扫描…", "读取 Steam 库、ACF 与订阅记录");
    try {
      const data = await api("/api/scan", { method: "POST", body: { force_metadata: forceMetadata } });
      applyState(data);
      toast("success", "扫描完成", `共 ${data?.stats?.count || 0} 张地图 · 用时 ${data?.scan_duration || 0}s`);
    } catch (error) {
      toast("error", "扫描失败", errorText(error), 7000);
    } finally {
      S.busy = false;
      hideLoading();
    }
  }

  async function openPath(path) {
    if (!path) return;
    try {
      await api("/api/open", { method: "POST", body: { path } });
    } catch (error) {
      toast("error", "无法打开文件夹", errorText(error));
    }
  }

  // ------------------------------------------------------------------ events
  function switchTab(tab) {
    S.tab = tab;
    $$(".tab-btn").forEach((btn) => btn.classList.toggle("is-active", btn.dataset.tab === tab));
    $("#view-workshop").hidden = tab !== "workshop";
    $("#view-local").hidden = tab !== "local";
    window.scrollTo({ top: 0, left: 0, behavior: "instant" });
    updateSelectionBar();
    if (tab === "local") renderLocal();
  }

  function bindEvents() {
    $("#btn-refresh").addEventListener("click", (event) => refresh(event.shiftKey));
    $("#btn-settings").addEventListener("click", openSettings);
    $("#empty-settings").addEventListener("click", openSettings);
    $("#btn-cleanup-records").addEventListener("click", () => cleanupRecords(false));

    $$(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    $("#search").addEventListener("input", (event) => {
      window.clearTimeout(bindEvents._searchTimer);
      bindEvents._searchTimer = window.setTimeout(() => {
        S.query = event.target.value;
        renderGrid();
      }, 110);
    });

    $("#filters").addEventListener("click", (event) => {
      const chip = event.target.closest(".chip");
      if (!chip) return;
      S.filter = chip.dataset.filter;
      syncFilterChips();
      renderGrid();
    });

    $("#sort").addEventListener("change", (event) => {
      S.sort = event.target.value;
      renderGrid();
    });

    $("#btn-select-all").addEventListener("click", () => {
      const visible = visibleItems();
      const all = visible.length > 0 && visible.every((item) => S.selected.has(item.id));
      if (all) visible.forEach((item) => S.selected.delete(item.id));
      else visible.forEach((item) => S.selected.add(item.id));
      syncSelectionUI();
    });

    $("#btn-clear-selection").addEventListener("click", () => {
      S.selected.clear();
      syncSelectionUI();
    });

    $("#btn-delete-selected").addEventListener("click", () => {
      if (S.selected.size) openDelete("workshop", [...S.selected]);
    });

    $("#stat-cleanup-card").addEventListener("click", () => {
      S.filter = "cleanup";
      syncFilterChips();
      renderGrid();
      $(".toolbar").scrollIntoView({ behavior: "smooth", block: "start" });
    });
    $("#stat-cleanup-card").addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        $("#stat-cleanup-card").click();
      }
    });

    $("#empty-action").addEventListener("click", () => {
      if (S.emptyMode === "no-match") {
        S.query = "";
        S.filter = "all";
        $("#search").value = "";
        syncFilterChips();
        renderGrid();
      } else {
        refresh(false);
      }
    });

    $("#alert-area").addEventListener("click", (event) => {
      const btn = event.target.closest("[data-action]");
      if (!btn) return;
      const action = btn.dataset.action;
      if (action === "filter") {
        S.filter = btn.dataset.filter;
        syncFilterChips();
        renderGrid();
        $(".toolbar").scrollIntoView({ behavior: "smooth", block: "start" });
      } else if (action === "settings") {
        openSettings();
      } else if (action === "refresh") {
        refresh(false);
      }
    });

    $("#grid").addEventListener("click", (event) => {
      const card = event.target.closest(".map-card");
      if (!card) return;
      const action = event.target.closest("[data-action]")?.dataset.action;
      if (event.target.closest(".card-check")) return;
      if (action === "open-folder") {
        const item = S.items.find((entry) => entry.id === card.dataset.id);
        if (item?.path) openPath(item.path);
        return;
      }
      openDetail(card.dataset.id);
    });

    $("#grid").addEventListener("change", (event) => {
      if (!event.target.matches('.card-check input[type="checkbox"]')) return;
      const card = event.target.closest(".map-card");
      if (!card) return;
      if (event.target.checked) S.selected.add(card.dataset.id);
      else S.selected.delete(card.dataset.id);
      syncSelectionUI();
    });

    $("#grid").addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      if (event.target.closest("button, input, label")) return;
      const card = event.target.closest(".map-card");
      if (!card) return;
      event.preventDefault();
      openDetail(card.dataset.id);
    });

    $("#detail-open-folder").addEventListener("click", () => {
      const item = S.items.find((entry) => entry.id === S.detailId);
      if (item?.path) openPath(item.path);
    });
    $("#detail-open-workshop").addEventListener("click", () => {
      const item = S.items.find((entry) => entry.id === S.detailId);
      if (item?.workshop_url) window.open(item.workshop_url, "_blank", "noopener,noreferrer");
    });
    $("#detail-delete").addEventListener("click", () => {
      const id = S.detailId;
      closeModal("detail");
      if (id) openDelete("workshop", [id]);
    });

    $("#btn-confirm-delete").addEventListener("click", confirmDelete);

    $$(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (event) => {
        if (event.target !== backdrop || S.busy) return;
        const id = backdrop.id.replace("modal-", "");
        closeModal(id);
      });
    });
    $$("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (S.busy) return;
        closeModal(btn.dataset.close);
      });
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        const open = ["delete", "settings", "detail"].find((id) => !$(`#modal-${id}`).hidden);
        if (open) {
          if (!S.busy) closeModal(open);
          return;
        }
      }
      if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
        event.preventDefault();
        if (S.tab === "local") $("#local-search").focus();
        else $("#search").focus();
      }
    });

    $("#local-filters").addEventListener("click", (event) => {
      const chip = event.target.closest("[data-local-filter]");
      if (!chip) return;
      setLocalFilter(chip.dataset.localFilter);
    });

    $("#local-candidate-card").addEventListener("click", () => setLocalFilter("one_v_one"));
    $("#local-candidate-card").addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        setLocalFilter("one_v_one");
      }
    });

    $("#local-search").addEventListener("input", () => renderLocal());
    $("#local-select-all").addEventListener("click", () => {
      const rows = $$("#local-table-body tr").filter((row) => row.dataset.protected !== "1");
      const paths = rows.map((row) => row.dataset.path);
      const all = paths.length > 0 && paths.every((path) => S.localSelected.has(path));
      if (all) paths.forEach((path) => S.localSelected.delete(path));
      else paths.forEach((path) => S.localSelected.add(path));
      syncLocalSelectionUI();
    });
    $("#local-check-all").addEventListener("change", (event) => {
      const rows = $$("#local-table-body tr").filter((row) => row.dataset.protected !== "1");
      rows.forEach((row) => {
        if (event.target.checked) S.localSelected.add(row.dataset.path);
        else S.localSelected.delete(row.dataset.path);
      });
      syncLocalSelectionUI();
    });
    $("#local-delete").addEventListener("click", () => {
      if (S.localSelected.size) openDelete("local", [...S.localSelected]);
    });
    $("#local-table-body").addEventListener("change", (event) => {
      if (!event.target.matches("input[data-local-check]")) return;
      const row = event.target.closest("tr");
      if (!row || row.dataset.protected === "1") return;
      if (event.target.checked) S.localSelected.add(row.dataset.path);
      else S.localSelected.delete(row.dataset.path);
      syncLocalSelectionUI();
    });
    $("#local-table-body").addEventListener("click", (event) => {
      const btn = event.target.closest("[data-action]");
      if (!btn) return;
      const row = event.target.closest("tr");
      if (!row) return;
      const path = row.dataset.path;
      if (btn.dataset.action === "local-open") openPath(path);
      else if (btn.dataset.action === "local-delete-one") openDelete("local", [path]);
    });

    $("#btn-save-settings").addEventListener("click", saveSettings);
    $("#btn-detect").addEventListener("click", () => {
      const config = S.data?.config || {};
      $("#setting-root").value = config.steam_root || "";
      $("#setting-userdata").value = config.steam_userdata_path || "";
      const root = (config.steam_root || "").toLowerCase();
      $("#setting-extra").value = (config.libraries || [])
        .map((lib) => lib.path)
        .filter((path) => path.toLowerCase() !== root)
        .join("\n");
      toast("info", "已填入检测结果", "点击“保存并重新扫描”生效。");
    });
  }

  // -------------------------------------------------------------------- init
  initTheme();
  bindEvents();
  initialLoad();
})();
