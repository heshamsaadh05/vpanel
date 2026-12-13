"use strict";

/* 1. Files Pro: Git, Images, WebDisk */
function files_pro(content) {
  const account = accountRequired(content);
  if (!account) return;
  let activeTab = ["git", "images", "webdisk"].includes(currentControlTab) ? currentControlTab : "git";
  const panel = card("أدوات الملفات المتقدمة", "إدارة مستودعات Git ومعاينة صور الحساب وإعدادات Web Disk");
  const body = el("div", undefined, "card-body");
  const tabsHost = el("div");
  const viewHost = el("div");

  async function load() {
    const data = await api("/api/accounts/" + currentAccount + "/files-pro");
    function renderTab() {
      tabsHost.replaceChildren(
        subtabsBar([["git", "إدارة Git"], ["images", "الصور"], ["webdisk", "Web Disk"]], activeTab, (t) => {
          activeTab = t; currentControlTab = t; renderTab();
        })
      );
      if (activeTab === "git") {
        const btn = button("+ إضافة مستودع Git", () => {
          const br = field("branch", "الفرع"); br.querySelector("input").value = "main";
          const dp = field("deploy_path", "مسار النشر"); dp.querySelector("input").value = "public_html";
          modal("ربط مستودع Git", [field("name", "اسم المستودع"), field("repo_url", "رابط المستودع (https://...)") , br, dp],
            (form) => api("/api/accounts/" + currentAccount + "/git-repos", form),
            { submitLabel: "ربط المستودع", successMessage: "تمت إضافة مستودع Git وتهيئة مسار النشر." }
          );
        }, "primary");
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.git_repos.length
            ? table(["الاسم", "الرابط", "الفرع", "المسار", "إجراء"], data.git_repos.map((r) => [
                r.name, el("span", r.repo_url, "mono"), r.branch, el("span", r.deploy_path, "mono"),
                button("حذف", () => action(async () => { await api("/api/accounts/" + currentAccount + "/git-repos/" + r.id, undefined, "DELETE"); await load(); })),
              ]))
            : empty("لا توجد مستودعات Git", "أضف مستودعًا لربط النشر مع مساحة الموقع.")
        );
      } else if (activeTab === "images") {
        viewHost.replaceChildren(
          data.images.length
            ? table(["مسار الصورة", "الامتداد", "الحجم"], data.images.map((im) => [el("span", im.path, "mono"), im.ext.toUpperCase(), formatBytes(im.bytes)]))
            : empty("لا توجد صور داخل مساحة الحساب", "ارفع ملفات صور إلى public_html لعرض تفاصيلها هنا.")
        );
      } else {
        viewHost.replaceChildren(
          table(["بند Web Disk", "القيمة"], [
            ["بروتوكول الاتصال", data.webdisk.protocol],
            ["عنوان الربط", el("span", data.webdisk.endpoint, "mono")],
            ["المجلد الجذري", el("span", data.webdisk.local_root, "mono")],
          ])
        );
      }
    }
    renderTab();
  }
  body.append(accountToolbar(), tabsHost, viewHost);
  panel.append(body);
  content.append(panel);
  action(load);
}

/* 2. Domains Pro: Dynamic DNS, WordPress Manager, Site Builder */
function domains_pro(content) {
  const account = accountRequired(content);
  if (!account) return;
  let activeTab = ["ddns", "wordpress", "sitebuilder"].includes(currentControlTab) ? currentControlTab : "wordpress";
  const panel = card("أدوات النطاقات والمواقع المتقدمة", "إدارة WordPress ومنشئ المواقع السريع وDNS الديناميكي");
  const body = el("div", undefined, "card-body");
  const tabsHost = el("div");
  const viewHost = el("div");

  async function load() {
    const data = await api("/api/accounts/" + currentAccount + "/domains-pro");
    function renderTab() {
      tabsHost.replaceChildren(
        subtabsBar([["wordpress", "إدارة WordPress"], ["sitebuilder", "منشئ المواقع"], ["ddns", "DNS الديناميكي"]], activeTab, (t) => {
          activeTab = t; currentControlTab = t; renderTab();
        })
      );
      if (activeTab === "wordpress") {
        const btn = button("+ تثبيت / تهيئة WordPress", () => {
          const dom = field("domain", "النطاق"); dom.querySelector("input").value = account.domain;
          const rp = field("rel_path", "مجلد التثبيت"); rp.querySelector("input").value = "public_html";
          const em = field("admin_email", "بريد المدير", "email"); em.querySelector("input").value = model.user.email;
          modal("تهيئة موقع WordPress", [dom, rp, field("site_title", "عنوان الموقع"), em],
            (form) => api("/api/accounts/" + currentAccount + "/wordpress", form),
            { submitLabel: "تهيئة الموقع", successMessage: "تمت تهيئة إعدادات WordPress وحفظها في الحساب." }
          );
        }, "primary");
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.wordpress.length
            ? table(["النطاق", "المسار", "الإصدار", "WP_DEBUG", "وضع الصيانة", "تبديل"], data.wordpress.map((w) => [
                el("span", w.domain, "mono"), el("span", w.rel_path, "mono"), w.version,
                pill(w.wp_debug ? "active" : "planned"), pill(w.maintenance_mode ? "suspended" : "active"),
                button(w.maintenance_mode ? "إنهاء الصيانة" : "تفعيل الصيانة", () => action(async () => {
                  await api("/api/accounts/" + currentAccount + "/wordpress/" + w.id, { wp_debug: Boolean(w.wp_debug), maintenance_mode: !w.maintenance_mode }, "PUT");
                  await load();
                })),
              ]))
            : empty("لا توجد مواقع WordPress مسجلة", "أنشئ تهيئة WordPress الأولى لحسابك.")
        );
      } else if (activeTab === "sitebuilder") {
        const form = el("form");
        const titleIn = field("site_title", "عنوان الموقع"); titleIn.querySelector("input").value = account.name;
        const tagIn = field("tagline", "الوصف المختصر"); tagIn.querySelector("input").value = "مرحبًا بكم في موقعنا الرسمي";
        const ctaIn = field("cta_label", "نص الزر الرئيسي"); ctaIn.querySelector("input").value = "ابدأ الآن";
        const colorSel = field("accent_color", "اللون الرئيسي", "select", [["#256b79", "أزرق فيروزي"], ["#142c3b", "كحلي احترافي"], ["#2f6f4e", "أخضر داكن"], ["#8a5a36", "ذهبي برونزي"]]);
        const btn = el("button", "بناء ونشر الصفحة الرئيسية (public_html/index.html)", "primary");
        btn.type = "submit";
        form.append(titleIn, tagIn, ctaIn, colorSel, btn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/site-builder", Object.fromEntries(new FormData(form)));
            notify("تم بناء الصفحة الرئيسية ونشرها في public_html/index.html عبر نظام الإصدارات.");
          });
        });
        viewHost.replaceChildren(form);
      } else {
        const btn = button("+ إضافة مضيف DDNS", () => {
          const h = field("hostname", "اسم المضيف (مثل home." + account.domain + ")");
          h.querySelector("input").value = "ddns." + account.domain;
          modal("إنشاء رمز DNS الديناميكي", [h], async (form) => {
            const res = await api("/api/accounts/" + currentAccount + "/ddns", form);
            notify("رابط التحديث الخاص بك: " + res.update_url);
            return res;
          }, { submitLabel: "إنشاء المضيف", successMessage: "تم إنشاء سجل DDNS." });
        }, "primary");
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.ddns.length
            ? table(["المضيف", "آخر IP", "آخر تحديث"], data.ddns.map((d) => [el("span", d.hostname, "mono"), el("span", d.last_ip || "-", "mono"), d.last_updated ? date(d.last_updated) : "-"]))
            : empty("لا توجد سجلات DDNS", "أنشئ مضيفًا للحصول على رابط تحديث IP ديناميكي.")
        );
      }
    }
    renderTab();
  }
  body.append(accountToolbar(), tabsHost, viewHost);
  panel.append(body);
  content.append(panel);
  action(load);
}

/* 3. phpMyAdmin (pmahomme 5.2.3 parity with Isolated SQL Sandbox) */
function db_studio(content) {
  const account = accountRequired(content);
  if (!account) return;
  const hostWrap = el("div");
  const toolbarWrap = el("div");
  toolbarWrap.append(accountToolbar());

  const pmaPrefs = {
    collation: localStorage.getItem("pma.collation") || "utf8mb4_unicode_ci",
    language: localStorage.getItem("pma.language") || "English",
    theme: localStorage.getItem("pma.theme") || "pmahomme",
    recent: JSON.parse(localStorage.getItem("pma.recent") || "[]"),
    favorites: JSON.parse(localStorage.getItem("pma.favorites") || "[]"),
  };
  function savePmaPrefs() {
    localStorage.setItem("pma.collation", pmaPrefs.collation);
    localStorage.setItem("pma.language", pmaPrefs.language);
    localStorage.setItem("pma.theme", pmaPrefs.theme);
    localStorage.setItem("pma.recent", JSON.stringify(pmaPrefs.recent.slice(0, 12)));
    localStorage.setItem("pma.favorites", JSON.stringify(pmaPrefs.favorites.slice(0, 20)));
  }

  let studioData = null;
  let navCollapsed = false;
  let navTab = "recent"; // recent | favorites | tree
  let expandedDbs = new Set();
  let selectedDbId = null; // null = server level, "__info_schema__" = information_schema
  let selectedTable = null;
  let activeTab = "home"; // server: home|databases|sql|status|export|import|settings|variables|charsets|engines|plugins
  let currentDbTables = null;
  let statusBanner = null;
  let consoleOpen = false;
  let sqlHistory = [];
  let lastSqlText = "";
  let lastSqlResult = null;

  const INFO_SCHEMA_TABLES = ["SCHEMATA", "TABLES", "COLUMNS", "CHARACTER_SETS", "COLLATIONS", "ENGINES", "STATISTICS"];
  const COLLATIONS = [
    "utf8mb4_unicode_ci", "utf8mb4_general_ci", "utf8mb4_bin", "utf8mb4_0900_ai_ci",
    "utf8mb3_unicode_ci", "utf8mb3_general_ci", "latin1_swedish_ci", "latin1_general_ci", "ascii_general_ci",
  ];
  const THEMES = ["pmahomme", "metro", "bootstrap", "original"];

  function fmtBytes(n) {
    const num = Number(n || 0);
    if (num < 1024) return num + " B";
    if (num < 1048576) return (num / 1024).toFixed(1) + " KiB";
    return (num / 1048576).toFixed(2) + " MiB";
  }
  function pmaBox(title, bodyNodes) {
    const box = el("div", undefined, "pma-box");
    box.append(el("div", title, "pma-box-head"));
    const b = el("div", undefined, "pma-box-body");
    bodyNodes.forEach((n) => b.append(n));
    box.append(b);
    return box;
  }
  function helpDot(tip) {
    const d = el("span", "?", "pma-help-dot");
    d.title = tip;
    return d;
  }
  function pmaTable(headers, rows) {
    const wrap = el("div", undefined, "pma-table-wrap");
    const tbl = el("table", undefined, "pma-table");
    const thead = el("thead");
    const trH = el("tr");
    headers.forEach((h) => trH.append(el("th", h)));
    thead.append(trH);
    const tbody = el("tbody");
    if (!rows.length) {
      const trE = el("tr");
      const tdE = el("td", "No rows or tables found.");
      tdE.colSpan = headers.length;
      tdE.style.textAlign = "center";
      tdE.style.color = "#666";
      tdE.style.padding = "14px";
      trE.append(tdE);
      tbody.append(trE);
    } else {
      rows.forEach((r) => {
        const tr = el("tr");
        r.forEach((cell) => {
          const td = el("td");
          if (cell instanceof Node) td.append(cell);
          else td.textContent = cell === null || cell === undefined ? "NULL" : String(cell);
          tr.append(td);
        });
        tbody.append(tr);
      });
    }
    tbl.append(thead, tbody);
    wrap.append(tbl);
    return wrap;
  }
  function recordRecent(dbName, tableName) {
    const key = dbName + "." + tableName;
    pmaPrefs.recent = [key, ...pmaPrefs.recent.filter((x) => x !== key)].slice(0, 12);
    savePmaPrefs();
  }
  function getSelectedDbObj() {
    if (!studioData || !selectedDbId || selectedDbId === "__info_schema__") return null;
    return studioData.databases.find((d) => d.id === selectedDbId) || null;
  }
  function downloadText(filename, text) {
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function refreshStudio(keepSelection = true) {
    studioData = await api("/api/accounts/" + currentAccount + "/db-studio");
    if (keepSelection && selectedDbId && selectedDbId !== "__info_schema__") {
      if (!studioData.databases.some((d) => d.id === selectedDbId)) {
        selectedDbId = null;
        selectedTable = null;
        activeTab = "home";
      } else {
        currentDbTables = await api("/api/accounts/" + currentAccount + "/db-studio/" + selectedDbId + "/tables");
      }
    }
    render();
  }

  async function selectDatabase(dbId, targetTab = "structure") {
    statusBanner = null;
    selectedDbId = dbId;
    selectedTable = null;
    activeTab = targetTab;
    expandedDbs.add(dbId);
    if (dbId && dbId !== "__info_schema__") {
      currentDbTables = await api("/api/accounts/" + currentAccount + "/db-studio/" + dbId + "/tables");
    } else {
      currentDbTables = null;
    }
    render();
  }

  async function selectTable(dbId, tableName, targetTab = "browse") {
    statusBanner = null;
    selectedDbId = dbId;
    selectedTable = tableName;
    activeTab = targetTab;
    expandedDbs.add(dbId);
    if (dbId !== "__info_schema__") {
      currentDbTables = await api("/api/accounts/" + currentAccount + "/db-studio/" + dbId + "/tables");
      const dbObj = getSelectedDbObj();
      if (dbObj) recordRecent(dbObj.db_name, tableName);
      if (targetTab === "browse") {
        lastSqlText = 'SELECT * FROM "' + tableName + '" LIMIT 50;';
        try {
          lastSqlResult = await api("/api/accounts/" + currentAccount + "/db-studio/" + dbId + "/query", { sql: lastSqlText });
          sqlHistory.unshift({ sql: lastSqlText, db: dbObj ? dbObj.db_name : dbId, rows: lastSqlResult.rowcount, at: new Date().toLocaleTimeString() });
        } catch (err) {
          lastSqlResult = null;
          statusBanner = { err: true, text: err.message || String(err) };
        }
      }
    }
    render();
  }

  function renderNavSidebar() {
    const nav = el("aside", undefined, "pma-nav");
    const head = el("div", undefined, "pma-nav-header");
    if (!navCollapsed) {
      const logo = el("div", undefined, "pma-logo");
      logo.append(el("span", "php", "pma-logo-php"), el("span", "MyAdmin", "pma-logo-my"));
      logo.addEventListener("click", () => { selectedDbId = null; selectedTable = null; activeTab = "home"; statusBanner = null; render(); });
      head.append(logo);
    }
    const colBtn = el("button", navCollapsed ? "→" : "←", "pma-collapse-btn");
    colBtn.type = "button";
    colBtn.title = navCollapsed ? "Expand navigation panel" : "Collapse navigation panel";
    colBtn.addEventListener("click", () => { navCollapsed = !navCollapsed; render(); });
    head.append(colBtn);
    nav.append(head);

    const navBody = el("div", undefined, "pma-nav-body");
    // Quick icons row matching screenshot: Home, Docs, Settings, Reload
    const iconRow = el("div", undefined, "pma-nav-icons");
    [
      ["⌂", "Home", () => { selectedDbId = null; selectedTable = null; activeTab = "home"; statusBanner = null; render(); }],
      ["?", "phpMyAdmin Documentation", () => { selectedDbId = null; selectedTable = null; activeTab = "home"; statusBanner = { err: false, text: "phpMyAdmin 5.2.3 — Isolated Account SQLite/MariaDB Studio" }; render(); }],
      ["⚙", "Navigation panel settings", () => { selectedDbId = null; selectedTable = null; activeTab = "settings"; render(); }],
      ["↻", "Reload navigation panel", () => action(() => refreshStudio(true))],
    ].forEach(([sym, tip, fn]) => {
      const b = el("button", sym, "pma-icon-btn");
      b.type = "button";
      b.title = tip;
      b.addEventListener("click", fn);
      iconRow.append(b);
    });
    navBody.append(iconRow);

    // Recent / Favorites tabs
    const ntBar = el("div", undefined, "pma-nav-tabs");
    [["recent", "Recent"], ["favorites", "Favorites"]].forEach(([key, label]) => {
      const b = el("button", label, "pma-nav-tab" + (navTab === key ? " active" : ""));
      b.type = "button";
      b.addEventListener("click", () => {
        navTab = navTab === key ? "tree" : key;
        render();
      });
      ntBar.append(b);
    });
    navBody.append(ntBar);

    const toolsRow = el("div", undefined, "pma-nav-tools");
    const colAll = el("button", "−", "pma-collapse-btn");
    colAll.type = "button";
    colAll.title = "Collapse all";
    colAll.addEventListener("click", () => { expandedDbs.clear(); render(); });
    const expAll = el("button", "+", "pma-collapse-btn");
    expAll.type = "button";
    expAll.title = "Expand all";
    expAll.addEventListener("click", () => {
      (studioData.databases || []).forEach((d) => expandedDbs.add(d.id));
      expandedDbs.add("__info_schema__");
      render();
    });
    toolsRow.append(colAll, expAll);
    navBody.append(toolsRow);

    const list = el("div", undefined, "pma-nav-list");
    if (navTab === "recent" && pmaPrefs.recent.length) {
      const recWrap = el("div");
      recWrap.style.marginBottom = "8px";
      recWrap.style.paddingBottom = "6px";
      recWrap.style.borderBottom = "1px solid #ddd";
      pmaPrefs.recent.slice(0, 5).forEach((entry) => {
        const [dName, tName] = entry.split(".");
        const dbObj = studioData.databases.find((d) => d.db_name === dName);
        if (!dbObj) return;
        const item = el("div", "◷ " + entry, "pma-tree-table");
        item.addEventListener("click", () => action(() => selectTable(dbObj.id, tName, "browse")));
        recWrap.append(item);
      });
      if (recWrap.childNodes.length) list.append(recWrap);
    } else if (navTab === "favorites") {
      const favWrap = el("div");
      favWrap.style.marginBottom = "8px";
      favWrap.style.paddingBottom = "6px";
      favWrap.style.borderBottom = "1px solid #ddd";
      if (!pmaPrefs.favorites.length) {
        const em = el("div", "No favorite tables yet.");
        em.style.fontSize = "11px";
        em.style.color = "#777";
        em.style.padding = "4px 6px";
        favWrap.append(em);
      } else {
        pmaPrefs.favorites.forEach((entry) => {
          const [dName, tName] = entry.split(".");
          const dbObj = studioData.databases.find((d) => d.db_name === dName);
          if (!dbObj) return;
          const item = el("div", "★ " + entry, "pma-tree-table");
          item.addEventListener("click", () => action(() => selectTable(dbObj.id, tName, "browse")));
          favWrap.append(item);
        });
      }
      list.append(favWrap);
    }

    // Account Databases Tree
    (studioData.databases || []).forEach((dbObj) => {
      const node = el("div", undefined, "pma-tree-db");
      const isExp = expandedDbs.has(dbObj.id);
      const row = el("div", undefined, "pma-tree-row" + (selectedDbId === dbObj.id && !selectedTable ? " active" : ""));
      const tog = el("span", isExp ? "−" : "+", "pma-tree-toggle");
      tog.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (expandedDbs.has(dbObj.id)) expandedDbs.delete(dbObj.id);
        else expandedDbs.add(dbObj.id);
        render();
      });
      const lbl = el("span", "🗄 " + dbObj.db_name);
      lbl.style.overflow = "hidden";
      lbl.style.textOverflow = "ellipsis";
      lbl.style.whiteSpace = "nowrap";
      row.append(tog, lbl);
      row.addEventListener("click", () => action(() => selectDatabase(dbObj.id, "structure")));
      node.append(row);

      if (isExp) {
        const ch = el("div", undefined, "pma-tree-children");
        const newT = el("div", "+ New", "pma-tree-table pma-tree-new");
        newT.addEventListener("click", () => action(() => selectDatabase(dbObj.id, "structure")));
        ch.append(newT);
        (dbObj.tables || []).forEach((tName) => {
          const tr = el("div", "▦ " + tName, "pma-tree-table" + (selectedDbId === dbObj.id && selectedTable === tName ? " active" : ""));
          tr.addEventListener("click", () => action(() => selectTable(dbObj.id, tName, "browse")));
          ch.append(tr);
        });
        node.append(ch);
      }
      list.append(node);
    });

    // Virtual information_schema tree item (matches screenshot)
    const isNode = el("div", undefined, "pma-tree-db");
    const isExp = expandedDbs.has("__info_schema__");
    const isRow = el("div", undefined, "pma-tree-row" + (selectedDbId === "__info_schema__" && !selectedTable ? " active" : ""));
    const isTog = el("span", isExp ? "−" : "+", "pma-tree-toggle");
    isTog.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (expandedDbs.has("__info_schema__")) expandedDbs.delete("__info_schema__");
      else expandedDbs.add("__info_schema__");
      render();
    });
    isRow.append(isTog, el("span", "🗄 information_schema"));
    isRow.addEventListener("click", () => action(() => selectDatabase("__info_schema__", "structure")));
    isNode.append(isRow);
    if (isExp) {
      const ch = el("div", undefined, "pma-tree-children");
      INFO_SCHEMA_TABLES.forEach((tName) => {
        const tr = el("div", "▦ " + tName, "pma-tree-table" + (selectedDbId === "__info_schema__" && selectedTable === tName ? " active" : ""));
        tr.addEventListener("click", () => action(() => selectTable("__info_schema__", tName, "browse")));
        ch.append(tr);
      });
      isNode.append(ch);
    }
    list.append(isNode);

    navBody.append(list);
    nav.append(navBody);
    return nav;
  }

  function renderServerBar() {
    const bar = el("div", undefined, "pma-server-bar");
    const srv = studioData.server_info || {};
    const srvBtn = el("button", "🖥 Server: " + (srv.server_addr || "localhost:3306"), "pma-crumb-btn");
    srvBtn.type = "button";
    srvBtn.addEventListener("click", () => { selectedDbId = null; selectedTable = null; activeTab = "home"; statusBanner = null; render(); });
    bar.append(srvBtn);

    if (selectedDbId) {
      const dbName = selectedDbId === "__info_schema__" ? "information_schema" : (getSelectedDbObj()?.db_name || selectedDbId);
      bar.append(el("span", "»", "pma-crumb-sep"));
      const dbBtn = el("button", "🗄 Database: " + dbName, "pma-crumb-btn");
      dbBtn.type = "button";
      dbBtn.addEventListener("click", () => action(() => selectDatabase(selectedDbId, "structure")));
      bar.append(dbBtn);
    }
    if (selectedTable) {
      bar.append(el("span", "»", "pma-crumb-sep"));
      const tBtn = el("button", "▦ Table: " + selectedTable, "pma-crumb-btn");
      tBtn.type = "button";
      tBtn.addEventListener("click", () => action(() => selectTable(selectedDbId, selectedTable, "browse")));
      bar.append(tBtn);
    }
    return bar;
  }

  function renderTopTabs() {
    const bar = el("div", undefined, "pma-tabs");
    let defs;
    if (selectedTable) {
      defs = [
        ["browse", "▦ Browse"],
        ["structure", "☷ Structure"],
        ["sql", "⌨ SQL"],
        ["search", "⌕ Search"],
        ["insert", "+ Insert"],
        ["export", "⇪ Export"],
        ["operations", "⚙ Operations"],
      ];
    } else if (selectedDbId) {
      defs = [
        ["structure", "☷ Structure"],
        ["sql", "⌨ SQL"],
        ["search", "⌕ Search"],
        ["export", "⇪ Export"],
        ["import", "⇩ Import"],
        ["operations", "⚙ Operations"],
      ];
    } else {
      defs = [
        ["databases", "🗄 Databases"],
        ["sql", "⌨ SQL"],
        ["status", "◔ Status"],
        ["export", "⇪ Export"],
        ["import", "⇩ Import"],
        ["settings", "⚙ Settings"],
        ["variables", "≡ Variables"],
        ["charsets", "Aa Charsets"],
        ["engines", "⛁ Engines"],
        ["plugins", "❖ Plugins"],
      ];
    }
    defs.forEach(([key, label]) => {
      const btn = el("button", label, "pma-tab" + (activeTab === key ? " active" : ""));
      btn.type = "button";
      btn.addEventListener("click", () => {
        statusBanner = null;
        if (selectedTable && key === "browse") {
          action(() => selectTable(selectedDbId, selectedTable, "browse"));
          return;
        }
        activeTab = key;
        render();
      });
      bar.append(btn);
    });
    return bar;
  }

  function renderHomeView() {
    const srv = studioData.server_info || {};
    const grid = el("div", undefined, "pma-home-grid");
    const leftCol = el("div", undefined, "pma-col");
    const rightCol = el("div", undefined, "pma-col");

    // Left Box 1: General settings
    const colRow = el("div", undefined, "pma-form-row");
    const colLbl = el("label");
    colLbl.append(el("span", "Server connection collation:"), helpDot("Default character set and collation for the session connection."));
    const colSel = el("select", undefined, "pma-select");
    COLLATIONS.forEach((c) => {
      const opt = el("option", c);
      opt.value = c;
      if (c === pmaPrefs.collation) opt.selected = true;
      colSel.append(opt);
    });
    colSel.addEventListener("change", () => {
      pmaPrefs.collation = colSel.value;
      savePmaPrefs();
      statusBanner = { err: false, text: "Server connection collation updated to " + colSel.value };
      render();
    });
    colRow.append(colLbl, colSel);

    const moreLink = el("button", "⚙ More settings", "pma-link");
    moreLink.type = "button";
    moreLink.addEventListener("click", () => { activeTab = "settings"; render(); });
    leftCol.append(pmaBox("General settings", [colRow, moreLink]));

    // Left Box 2: Appearance settings
    const langRow = el("div", undefined, "pma-form-row");
    const langLbl = el("label");
    langLbl.append(el("span", "Language"), helpDot("Interface display language preference."));
    const langSel = el("select", undefined, "pma-select");
    ["English", "العربية - Arabic"].forEach((l) => {
      const opt = el("option", l);
      opt.value = l;
      if (l === pmaPrefs.language) opt.selected = true;
      langSel.append(opt);
    });
    langSel.addEventListener("change", () => {
      pmaPrefs.language = langSel.value;
      savePmaPrefs();
      statusBanner = { err: false, text: "Language preference saved: " + langSel.value };
      render();
    });
    langRow.append(langLbl, langSel);

    const themeRow = el("div", undefined, "pma-form-row");
    const themeLbl = el("label", "Theme");
    const themeSel = el("select", undefined, "pma-select");
    THEMES.forEach((t) => {
      const opt = el("option", t);
      opt.value = t;
      if (t === pmaPrefs.theme) opt.selected = true;
      themeSel.append(opt);
    });
    themeSel.addEventListener("change", () => {
      pmaPrefs.theme = themeSel.value;
      savePmaPrefs();
      render();
    });
    const viewAllBtn = el("button", "View all", "pma-btn");
    viewAllBtn.type = "button";
    viewAllBtn.addEventListener("click", () => { activeTab = "settings"; render(); });
    themeRow.append(themeLbl, themeSel, viewAllBtn);
    leftCol.append(pmaBox("Appearance settings", [langRow, themeRow]));

    // Right Box 1: Database server
    const dbList = el("ul", undefined, "pma-info-list");
    [
      "Server: " + (srv.host || "Localhost via UNIX socket"),
      "Server type: " + (srv.server_type || "MariaDB"),
      "Server connection: " + (srv.ssl_status || "SSL is not being used"),
      "Server version: " + (srv.server_version || "10.11.16-MariaDB - MariaDB Server"),
      "Protocol version: " + (srv.protocol_version || 10),
      "User: " + (srv.user || "cpses_account@localhost"),
      "Server charset: " + (srv.server_charset || "cp1252 West European (latin1)"),
    ].forEach((txt) => dbList.append(el("li", txt)));
    rightCol.append(pmaBox("Database server", [dbList]));

    // Right Box 2: Web server
    const webList = el("ul", undefined, "pma-info-list");
    webList.append(
      el("li", srv.web_server || "cpsrvd 11.134.0.77"),
      el("li", "Database client version: " + (srv.db_client_version || "libmysql - mysqlnd 8.4.28")),
      el("li", "PHP extension: " + (srv.php_extensions || ["mysqli", "curl", "mbstring"]).join("  ")),
      el("li", "PHP version: " + (srv.php_version || "8.4.28"))
    );
    rightCol.append(pmaBox("Web server", [webList]));

    // Right Box 3: phpMyAdmin
    const pmaList = el("ul", undefined, "pma-info-list");
    pmaList.append(el("li", "Version information: " + (srv.pma_version || "5.2.3")));
    [
      ["Documentation", () => { activeTab = "variables"; render(); }],
      ["Official Homepage", () => { activeTab = "status"; render(); }],
      ["Contribute", () => { activeTab = "plugins"; render(); }],
      ["Get support", () => { activeTab = "settings"; render(); }],
      ["List of changes", () => { activeTab = "engines"; render(); }],
    ].forEach(([lbl, fn]) => {
      const li = el("li");
      const a = el("button", lbl, "pma-link");
      a.type = "button";
      a.addEventListener("click", fn);
      li.append(a);
      pmaList.append(li);
    });
    rightCol.append(pmaBox("phpMyAdmin", [pmaList]));

    grid.append(leftCol, rightCol);
    return grid;
  }

  function renderDatabasesTab() {
    const wrap = el("div");
    // Create database quick form
    const createBar = el("div", undefined, "pma-toolbar");
    const dbInput = el("input", undefined, "pma-input");
    dbInput.placeholder = "Database name (e.g. app_db)";
    const colSel = el("select", undefined, "pma-select");
    COLLATIONS.forEach((c) => {
      const opt = el("option", c);
      opt.value = c;
      if (c === pmaPrefs.collation) opt.selected = true;
      colSel.append(opt);
    });
    const createBtn = el("button", "Create", "pma-btn pma-btn-primary");
    createBtn.type = "button";
    createBtn.addEventListener("click", () => action(async () => {
      const name = dbInput.value.trim();
      if (!name) return;
      await api("/api/accounts/" + currentAccount + "/databases", { db_name: name, engine: "mariadb" });
      statusBanner = { err: false, text: "Database `" + name + "` has been created." };
      await refreshStudio(false);
      activeTab = "databases";
      render();
    }));
    createBar.append(el("strong", "Create database:"), dbInput, colSel, createBtn);

    const rows = (studioData.databases || []).map((d) => {
      const link = el("button", d.db_name, "pma-link");
      link.type = "button";
      link.addEventListener("click", () => action(() => selectDatabase(d.id, "structure")));
      const act = el("div", undefined, "pma-toolbar");
      act.style.margin = "0";
      const openBtn = el("button", "Open", "pma-btn");
      openBtn.type = "button";
      openBtn.addEventListener("click", () => action(() => selectDatabase(d.id, "structure")));
      const expBtn = el("button", "Export", "pma-btn");
      expBtn.type = "button";
      expBtn.addEventListener("click", () => action(() => selectDatabase(d.id, "export")));
      act.append(openBtn, expBtn);
      return [link, pmaPrefs.collation, String(d.table_count || 0), String(d.row_count || 0), fmtBytes(d.size_bytes), act];
    });
    wrap.append(
      pmaBox("Databases", [
        createBar,
        pmaTable(["Database", "Collation", "Tables", "Rows", "Size", "Action"], rows),
      ])
    );
    return wrap;
  }

  function renderSqlTab() {
    const wrap = el("div");
    const dbs = studioData.databases || [];
    if (!dbs.length) {
      wrap.append(pmaBox("Run SQL query", [
        el("p", "No databases exist for this account yet. Create one in the Databases tab first."),
      ]));
      return wrap;
    }
    let targetDbId = (selectedDbId && selectedDbId !== "__info_schema__") ? selectedDbId : dbs[0].id;
    const dbRow = el("div", undefined, "pma-form-row");
    const sel = el("select", undefined, "pma-select");
    dbs.forEach((d) => {
      const opt = el("option", d.db_name);
      opt.value = d.id;
      if (d.id === targetDbId) opt.selected = true;
      sel.append(opt);
    });
    sel.addEventListener("change", () => { targetDbId = sel.value; });
    dbRow.append(el("label", "Target database:"), sel);

    const ta = el("textarea", undefined, "pma-sql-area");
    ta.value = lastSqlText || (selectedTable
      ? 'SELECT * FROM "' + selectedTable + '" WHERE 1 LIMIT 50;'
      : "CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);");

    const resHost = el("div");
    function renderSqlResult() {
      if (!lastSqlResult) { resHost.replaceChildren(); return; }
      if (lastSqlResult.columns && lastSqlResult.columns.length) {
        resHost.replaceChildren(
          el("div", "Showing " + lastSqlResult.rowcount + " row(s).", "pma-notice"),
          pmaTable(lastSqlResult.columns, lastSqlResult.rows)
        );
      } else {
        resHost.replaceChildren(el("div", "Query executed successfully (affected rows: " + lastSqlResult.rowcount + ").", "pma-notice"));
      }
    }
    renderSqlResult();

    const bar = el("div", undefined, "pma-toolbar");
    const presets = [
      ["SELECT *", () => { ta.value = selectedTable ? 'SELECT * FROM "' + selectedTable + '" LIMIT 50;' : "SELECT name FROM sqlite_master WHERE type='table';"; }],
      ["CREATE TABLE", () => { ta.value = "CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL);"; }],
      ["INSERT", () => { ta.value = selectedTable ? 'INSERT INTO "' + selectedTable + '" DEFAULT VALUES;' : "INSERT INTO items(title) VALUES('Sample Item');"; }],
      ["Clear", () => { ta.value = ""; }],
    ];
    presets.forEach(([lbl, fn]) => {
      const b = el("button", lbl, "pma-btn");
      b.type = "button";
      b.addEventListener("click", fn);
      bar.append(b);
    });
    const goBtn = el("button", "Go", "pma-btn pma-btn-primary");
    goBtn.type = "button";
    goBtn.addEventListener("click", () => action(async () => {
      lastSqlText = ta.value;
      const dbObj = dbs.find((d) => d.id === targetDbId);
      const res = await api("/api/accounts/" + currentAccount + "/db-studio/" + targetDbId + "/query", { sql: ta.value });
      lastSqlResult = res;
      sqlHistory.unshift({ sql: ta.value.trim(), db: dbObj ? dbObj.db_name : targetDbId, rows: res.rowcount, at: new Date().toLocaleTimeString() });
      statusBanner = null;
      await refreshStudio(true);
    }));
    bar.append(goBtn);

    wrap.append(pmaBox("Run SQL query/queries on server", [dbRow, ta, bar, resHost]));
    return wrap;
  }

  function renderExportTab() {
    const wrap = el("div");
    const dbs = studioData.databases || [];
    if (!dbs.length) {
      wrap.append(pmaBox("Export", [el("p", "No databases available to export.")]));
      return wrap;
    }
    let targetDbId = (selectedDbId && selectedDbId !== "__info_schema__") ? selectedDbId : dbs[0].id;
    let fmt = "sql";

    const dbRow = el("div", undefined, "pma-form-row");
    const dbSel = el("select", undefined, "pma-select");
    dbs.forEach((d) => {
      const opt = el("option", d.db_name);
      opt.value = d.id;
      if (d.id === targetDbId) opt.selected = true;
      dbSel.append(opt);
    });
    dbSel.addEventListener("change", () => { targetDbId = dbSel.value; });
    dbRow.append(el("label", "Database:"), dbSel);

    const fmtRow = el("div", undefined, "pma-form-row");
    const fmtSel = el("select", undefined, "pma-select");
    [["sql", "SQL"], ["json", "JSON"], ["csv", "CSV"]].forEach(([v, l]) => {
      const opt = el("option", l);
      opt.value = v;
      fmtSel.append(opt);
    });
    fmtSel.addEventListener("change", () => { fmt = fmtSel.value; });
    fmtRow.append(el("label", "Format:"), fmtSel);

    const preview = el("textarea", undefined, "pma-sql-area");
    preview.readOnly = true;
    preview.placeholder = "Click Export to generate and download the dump...";

    const bar = el("div", undefined, "pma-toolbar");
    const expBtn = el("button", "Export & Download", "pma-btn pma-btn-primary");
    expBtn.type = "button";
    expBtn.addEventListener("click", () => action(async () => {
      const qs = "?fmt=" + encodeURIComponent(fmt) + (selectedTable ? "&table=" + encodeURIComponent(selectedTable) : "");
      const res = await api("/api/accounts/" + currentAccount + "/db-studio/" + targetDbId + "/export" + qs);
      preview.value = res.content;
      downloadText(res.filename, res.content);
      statusBanner = { err: false, text: "Exported " + res.filename + " (" + fmtBytes(res.content.length) + ")." };
      render();
    }));
    bar.append(expBtn);

    wrap.append(pmaBox(selectedTable ? "Exporting rows from table \"" + selectedTable + "\"" : "Exporting databases from the current server", [dbRow, fmtRow, bar, preview]));
    return wrap;
  }

  function renderImportTab() {
    const wrap = el("div");
    const dbs = studioData.databases || [];
    if (!dbs.length) {
      wrap.append(pmaBox("Import", [el("p", "Create a database first before importing SQL.")]));
      return wrap;
    }
    let targetDbId = (selectedDbId && selectedDbId !== "__info_schema__") ? selectedDbId : dbs[0].id;
    const dbRow = el("div", undefined, "pma-form-row");
    const dbSel = el("select", undefined, "pma-select");
    dbs.forEach((d) => {
      const opt = el("option", d.db_name);
      opt.value = d.id;
      if (d.id === targetDbId) opt.selected = true;
      dbSel.append(opt);
    });
    dbSel.addEventListener("change", () => { targetDbId = dbSel.value; });
    dbRow.append(el("label", "Target database:"), dbSel);

    const fileRow = el("div", undefined, "pma-form-row");
    const fileInput = el("input");
    fileInput.type = "file";
    fileInput.accept = ".sql,.txt";
    const ta = el("textarea", undefined, "pma-sql-area");
    ta.placeholder = "Paste SQL statements here or choose a .sql file above...";
    fileInput.addEventListener("change", () => {
      const f = fileInput.files && fileInput.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = () => { ta.value = String(reader.result || ""); };
      reader.readAsText(f);
    });
    fileRow.append(el("label", "Browse your computer (.sql):"), fileInput);

    const impBtn = el("button", "Import", "pma-btn pma-btn-primary");
    impBtn.type = "button";
    impBtn.addEventListener("click", () => action(async () => {
      const res = await api("/api/accounts/" + currentAccount + "/db-studio/" + targetDbId + "/import", { sql: ta.value });
      statusBanner = { err: false, text: "Import has been successfully finished, " + res.executed + " queries executed." };
      await refreshStudio(true);
    }));
    const bar = el("div", undefined, "pma-toolbar");
    bar.append(impBtn);
    wrap.append(pmaBox("Importing into the current server", [dbRow, fileRow, ta, bar]));
    return wrap;
  }

  function renderDbStructureTab() {
    const wrap = el("div");
    if (selectedDbId === "__info_schema__") {
      const rows = INFO_SCHEMA_TABLES.map((tName) => {
        const b = el("button", "Browse", "pma-link");
        b.type = "button";
        b.addEventListener("click", () => action(() => selectTable("__info_schema__", tName, "browse")));
        return [tName, b, "SYSTEM VIEW", "MEMORY", "utf8mb3_general_ci"];
      });
      wrap.append(pmaBox("information_schema — Structure", [
        pmaTable(["Table", "Action", "Type", "Engine", "Collation"], rows),
      ]));
      return wrap;
    }
    const dbObj = getSelectedDbObj();
    const tables = (currentDbTables && currentDbTables.tables) || [];
    const rows = tables.map((t) => {
      const nameBtn = el("button", t.name, "pma-link");
      nameBtn.type = "button";
      nameBtn.addEventListener("click", () => action(() => selectTable(selectedDbId, t.name, "browse")));

      const favKey = (dbObj ? dbObj.db_name : "") + "." + t.name;
      const isFav = pmaPrefs.favorites.includes(favKey);
      const favBtn = el("button", isFav ? "★" : "☆", "pma-link");
      favBtn.type = "button";
      favBtn.title = "Toggle favorite";
      favBtn.addEventListener("click", () => {
        if (isFav) pmaPrefs.favorites = pmaPrefs.favorites.filter((x) => x !== favKey);
        else pmaPrefs.favorites.unshift(favKey);
        savePmaPrefs();
        render();
      });

      const act = el("div", undefined, "pma-toolbar");
      act.style.margin = "0";
      [
        ["Browse", () => action(() => selectTable(selectedDbId, t.name, "browse"))],
        ["Structure", () => action(() => selectTable(selectedDbId, t.name, "structure"))],
        ["Search", () => action(() => selectTable(selectedDbId, t.name, "search"))],
        ["Insert", () => action(() => selectTable(selectedDbId, t.name, "insert"))],
        ["Empty", () => {
          if (!confirm('Empty (truncate) table "' + t.name + '"?')) return;
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/db-studio/" + selectedDbId + "/tables/" + encodeURIComponent(t.name) + "/action", { action: "truncate" });
            statusBanner = { err: false, text: 'Table "' + t.name + '" has been emptied.' };
            await refreshStudio(true);
          });
        }],
        ["Drop", () => {
          if (!confirm('Drop table "' + t.name + '" permanently?')) return;
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/db-studio/" + selectedDbId + "/tables/" + encodeURIComponent(t.name) + "/action", { action: "drop" });
            statusBanner = { err: false, text: 'Table "' + t.name + '" has been dropped.' };
            await refreshStudio(true);
          });
        }],
      ].forEach(([lbl, fn]) => {
        const btn = el("button", lbl, "pma-link" + (lbl === "Drop" ? " pma-btn-danger" : ""));
        btn.type = "button";
        btn.addEventListener("click", fn);
        act.append(btn);
      });
      return [favBtn, nameBtn, act, String(t.rows), "InnoDB / SQLite", pmaPrefs.collation, String(t.columns.length)];
    });

    // Inline Create New Table builder
    const ctName = el("input", undefined, "pma-input");
    ctName.placeholder = "New table name (e.g. posts)";
    const colRowsHost = el("div");
    const colDrafts = [
      { name: "id", col_type: "INTEGER", primary_key: true, auto_increment: true, nullable: false },
      { name: "title", col_type: "TEXT", primary_key: false, auto_increment: false, nullable: false },
      { name: "created_at", col_type: "DATETIME", primary_key: false, auto_increment: false, nullable: true },
    ];
    function renderColDrafts() {
      const rowsUi = colDrafts.map((c, idx) => {
        const nIn = el("input", undefined, "pma-input");
        nIn.value = c.name;
        nIn.addEventListener("input", () => { c.name = nIn.value; });
        const tSel = el("select", undefined, "pma-select");
        tSel.style.minWidth = "110px";
        ["INTEGER", "TEXT", "VARCHAR", "REAL", "NUMERIC", "BOOLEAN", "DATE", "DATETIME", "BLOB"].forEach((tp) => {
          const o = el("option", tp);
          o.value = tp;
          if (tp === c.col_type) o.selected = true;
          tSel.append(o);
        });
        tSel.addEventListener("change", () => { c.col_type = tSel.value; });
        const pkChk = el("input");
        pkChk.type = "checkbox";
        pkChk.checked = c.primary_key;
        pkChk.addEventListener("change", () => { c.primary_key = pkChk.checked; });
        const aiChk = el("input");
        aiChk.type = "checkbox";
        aiChk.checked = c.auto_increment;
        aiChk.addEventListener("change", () => { c.auto_increment = aiChk.checked; });
        const nullChk = el("input");
        nullChk.type = "checkbox";
        nullChk.checked = c.nullable;
        nullChk.addEventListener("change", () => { c.nullable = nullChk.checked; });
        const rmBtn = el("button", "×", "pma-btn pma-btn-danger");
        rmBtn.type = "button";
        rmBtn.addEventListener("click", () => { if (colDrafts.length > 1) { colDrafts.splice(idx, 1); renderColDrafts(); } });
        return [nIn, tSel, pkChk, aiChk, nullChk, rmBtn];
      });
      colRowsHost.replaceChildren(pmaTable(["Name", "Type", "PK", "A_I", "Null", ""], rowsUi));
    }
    renderColDrafts();
    const ctBar = el("div", undefined, "pma-toolbar");
    const addColBtn = el("button", "+ Add column", "pma-btn");
    addColBtn.type = "button";
    addColBtn.addEventListener("click", () => {
      colDrafts.push({ name: "col_" + (colDrafts.length + 1), col_type: "TEXT", primary_key: false, auto_increment: false, nullable: true });
      renderColDrafts();
    });
    const saveTblBtn = el("button", "Create Table", "pma-btn pma-btn-primary");
    saveTblBtn.type = "button";
    saveTblBtn.addEventListener("click", () => action(async () => {
      const name = ctName.value.trim();
      if (!name) return;
      await api("/api/accounts/" + currentAccount + "/db-studio/" + selectedDbId + "/tables/create", {
        table_name: name,
        columns: colDrafts.filter((c) => c.name.trim()),
      });
      statusBanner = { err: false, text: 'Table "' + name + '" has been created.' };
      await refreshStudio(true);
    }));
    ctBar.append(el("strong", "Table name:"), ctName, addColBtn, saveTblBtn);

    wrap.append(
      pmaBox("Database: " + (dbObj ? dbObj.db_name : "") + " — Tables (" + tables.length + ")", [
        pmaTable(["★", "Table", "Action", "Rows", "Type", "Collation", "Columns"], rows),
      ]),
      el("div", undefined, "pma-toolbar"),
      pmaBox("Create new table", [ctBar, colRowsHost])
    );
    return wrap;
  }

  function renderTableView() {
    const wrap = el("div");
    if (selectedDbId === "__info_schema__") {
      const srv = studioData.server_info || {};
      let headers = ["KEY", "VALUE"];
      let rows = [];
      if (selectedTable === "SCHEMATA") {
        headers = ["CATALOG_NAME", "SCHEMA_NAME", "DEFAULT_CHARACTER_SET_NAME", "DEFAULT_COLLATION_NAME"];
        rows = (studioData.databases || []).map((d) => ["def", d.db_name, "utf8mb4", pmaPrefs.collation]);
      } else if (selectedTable === "TABLES") {
        headers = ["TABLE_SCHEMA", "TABLE_NAME", "TABLE_TYPE", "ENGINE"];
        (studioData.databases || []).forEach((d) => {
          (d.tables || []).forEach((t) => rows.push([d.db_name, t, "BASE TABLE", "InnoDB"]));
        });
      } else if (selectedTable === "ENGINES") {
        headers = ["ENGINE", "SUPPORT", "COMMENT"];
        rows = [
          ["InnoDB", "DEFAULT", "Supports transactions, row-level locking, and foreign keys"],
          ["Aria", "YES", "Crash-safe tables with MyISAM heritage"],
          ["MyISAM", "YES", "Non-transactional engine with good performance"],
          ["MEMORY", "YES", "Hash based, stored in memory, useful for temporary tables"],
          ["SQLite Sandbox", "YES", "Isolated per-account database engine (" + (srv.sqlite_version || "3") + ")"],
        ];
      } else {
        rows = [["SCHEMA", "information_schema"], ["TABLE", selectedTable], ["SERVER_VERSION", srv.server_version || "10.11.16-MariaDB"]];
      }
      wrap.append(pmaBox("information_schema." + selectedTable, [pmaTable(headers, rows)]));
      return wrap;
    }

    const tMeta = ((currentDbTables && currentDbTables.tables) || []).find((t) => t.name === selectedTable);
    if (!tMeta) {
      wrap.append(pmaBox("Table not found", [el("p", "The selected table no longer exists.")]));
      return wrap;
    }

    if (activeTab === "browse") {
      const bar = el("div", undefined, "pma-toolbar");
      const refreshBtn = el("button", "↻ Refresh", "pma-btn");
      refreshBtn.type = "button";
      refreshBtn.addEventListener("click", () => action(() => selectTable(selectedDbId, selectedTable, "browse")));
      const insBtn = el("button", "+ Insert row", "pma-btn pma-btn-primary");
      insBtn.type = "button";
      insBtn.addEventListener("click", () => { activeTab = "insert"; render(); });
      bar.append(refreshBtn, insBtn);
      const grid = (lastSqlResult && lastSqlResult.columns && lastSqlResult.columns.length)
        ? pmaTable(lastSqlResult.columns, lastSqlResult.rows)
        : pmaTable(tMeta.columns, []);
      wrap.append(pmaBox('Browse: "' + selectedTable + '" (' + tMeta.rows + " rows)", [bar, grid]));
    } else if (activeTab === "structure") {
      const rows = (tMeta.column_details || []).map((c) => [
        String(c.cid + 1),
        c.name + (c.pk ? " 🔑" : ""),
        c.type,
        c.notnull ? "No" : "Yes",
        c.default_value === null || c.default_value === undefined ? "None" : String(c.default_value),
        c.pk ? "PRIMARY" : "",
      ]);
      const ddl = el("pre", tMeta.create_sql || "", "code-preview");
      wrap.append(pmaBox('Structure: "' + selectedTable + '"', [
        pmaTable(["#", "Name", "Type", "Null", "Default", "Key"], rows),
        el("h4", "CREATE TABLE Statement"),
        ddl,
      ]));
    } else if (activeTab === "insert") {
      const form = el("form");
      const inputs = {};
      (tMeta.column_details || []).forEach((c) => {
        const row = el("div", undefined, "pma-form-row");
        const lbl = el("label", c.name + " (" + c.type + (c.pk ? ", PK" : "") + ")");
        const inp = el("input", undefined, "pma-input");
        inp.style.flex = "1";
        inp.placeholder = c.pk ? "Leave empty for AUTO_INCREMENT" : (c.default_value ?? "");
        inputs[c.name] = inp;
        row.append(lbl, inp);
        form.append(row);
      });
      const sub = el("button", "Go (Insert Row)", "pma-btn pma-btn-primary");
      sub.type = "submit";
      form.append(sub);
      form.addEventListener("submit", (ev) => {
        ev.preventDefault();
        action(async () => {
          const values = {};
          Object.entries(inputs).forEach(([k, inp]) => { values[k] = inp.value; });
          const res = await api("/api/accounts/" + currentAccount + "/db-studio/" + selectedDbId + "/tables/" + encodeURIComponent(selectedTable) + "/insert", { values });
          statusBanner = { err: false, text: "1 row inserted (rowid: " + res.lastrowid + ")." };
          await selectTable(selectedDbId, selectedTable, "browse");
        });
      });
      wrap.append(pmaBox('Insert into "' + selectedTable + '"', [form]));
    } else if (activeTab === "search") {
      const colSel = el("select", undefined, "pma-select");
      tMeta.columns.forEach((c) => {
        const o = el("option", c);
        o.value = c;
        colSel.append(o);
      });
      const valIn = el("input", undefined, "pma-input");
      valIn.placeholder = "Search text (LIKE %value%)";
      const resBox = el("div");
      const goBtn = el("button", "Go", "pma-btn pma-btn-primary");
      goBtn.type = "button";
      goBtn.addEventListener("click", () => action(async () => {
        const escaped = valIn.value.replace(/'/g, "''");
        const q = 'SELECT * FROM "' + selectedTable + '" WHERE CAST("' + colSel.value + '" AS TEXT) LIKE \'%' + escaped + '%\' LIMIT 100;';
        const res = await api("/api/accounts/" + currentAccount + "/db-studio/" + selectedDbId + "/query", { sql: q });
        resBox.replaceChildren(
          el("div", "Found " + res.rowcount + " matching row(s).", "pma-notice"),
          pmaTable(res.columns.length ? res.columns : tMeta.columns, res.rows)
        );
      }));
      const bar = el("div", undefined, "pma-toolbar");
      bar.append(el("label", "Column:"), colSel, valIn, goBtn);
      wrap.append(pmaBox('Search in "' + selectedTable + '"', [bar, resBox]));
    } else if (activeTab === "operations") {
      const bar = el("div", undefined, "pma-toolbar");
      const truncBtn = el("button", "Empty the table (TRUNCATE)", "pma-btn");
      truncBtn.type = "button";
      truncBtn.addEventListener("click", () => {
        if (!confirm('Empty all rows from "' + selectedTable + '"?')) return;
        action(async () => {
          await api("/api/accounts/" + currentAccount + "/db-studio/" + selectedDbId + "/tables/" + encodeURIComponent(selectedTable) + "/action", { action: "truncate" });
          statusBanner = { err: false, text: 'Table "' + selectedTable + '" emptied.' };
          await selectTable(selectedDbId, selectedTable, "browse");
        });
      });
      const dropBtn = el("button", "Delete the table (DROP)", "pma-btn pma-btn-danger");
      dropBtn.type = "button";
      dropBtn.addEventListener("click", () => {
        if (!confirm('DROP table "' + selectedTable + '" permanently?')) return;
        action(async () => {
          await api("/api/accounts/" + currentAccount + "/db-studio/" + selectedDbId + "/tables/" + encodeURIComponent(selectedTable) + "/action", { action: "drop" });
          statusBanner = { err: false, text: 'Table "' + selectedTable + '" dropped.' };
          selectedTable = null;
          activeTab = "structure";
          await refreshStudio(true);
        });
      });
      bar.append(truncBtn, dropBtn);
      wrap.append(pmaBox('Table maintenance & operations: "' + selectedTable + '"', [bar]));
    }
    return wrap;
  }

  function renderServerReferenceTab() {
    const srv = studioData.server_info || {};
    if (activeTab === "status") {
      return pmaBox("Server Status", [
        pmaTable(["Metric", "Value"], [
          ["Server version", srv.server_version || "10.11.16-MariaDB"],
          ["Sandbox engine", studioData.engine + " (SQLite " + (srv.sqlite_version || "3") + ")"],
          ["Databases (Account)", String(srv.total_databases || 0)],
          ["Total Tables", String(srv.total_tables || 0)],
          ["Total Rows", String(srv.total_rows || 0)],
          ["Total Storage Size", fmtBytes(srv.total_size_bytes)],
          ["Session Queries Run", String(sqlHistory.length)],
          ["Connection User", srv.user || "cpses_account@localhost"],
        ]),
      ]);
    }
    if (activeTab === "variables") {
      const filterIn = el("input", undefined, "pma-input");
      filterIn.placeholder = "Filter variables...";
      const vars = [
        ["character_set_client", "utf8mb4"],
        ["character_set_connection", "utf8mb4"],
        ["character_set_database", "utf8mb4"],
        ["character_set_server", "latin1"],
        ["collation_connection", pmaPrefs.collation],
        ["collation_server", "latin1_swedish_ci"],
        ["innodb_buffer_pool_size", "134217728"],
        ["max_allowed_packet", "67108864"],
        ["max_connections", "151"],
        ["protocol_version", "10"],
        ["sql_mode", "STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,NO_AUTO_CREATE_USER,NO_ENGINE_SUBSTITUTION"],
        ["version", "10.11.16-MariaDB"],
        ["version_comment", "MariaDB Server"],
      ];
      const host = el("div");
      function draw() {
        const q = filterIn.value.trim().toLowerCase();
        host.replaceChildren(pmaTable(["Variable", "Value"], vars.filter(([k, v]) => !q || k.includes(q) || v.toLowerCase().includes(q))));
      }
      filterIn.addEventListener("input", draw);
      draw();
      const bar = el("div", undefined, "pma-toolbar");
      bar.append(el("label", "Filter:"), filterIn);
      return pmaBox("Server Variables and Settings", [bar, host]);
    }
    if (activeTab === "charsets") {
      return pmaBox("Character Sets and Collations", [
        pmaTable(["Charset", "Default Collation", "Description", "Maxlen"], [
          ["utf8mb4", "utf8mb4_unicode_ci", "UTF-8 Unicode (4-byte full emoji support)", "4"],
          ["utf8mb3", "utf8mb3_general_ci", "UTF-8 Unicode (3-byte)", "3"],
          ["latin1", "latin1_swedish_ci", "cp1252 West European", "1"],
          ["ascii", "ascii_general_ci", "US ASCII", "1"],
          ["binary", "binary", "Binary pseudo charset", "1"],
        ]),
      ]);
    }
    if (activeTab === "engines") {
      return pmaBox("Storage Engines", [
        pmaTable(["Storage Engine", "Description"], [
          ["InnoDB", "Supports transactions, row-level locking, foreign keys and encryption for tables (Default)"],
          ["Aria", "Crash-safe tables with MyISAM heritage"],
          ["MyISAM", "Non-transactional engine with good performance and small data footprint"],
          ["MEMORY", "Hash based, stored in memory, useful for temporary tables"],
          ["CSV", "Stores tables as CSV files"],
          ["SQLite Sandbox", "Active local isolated per-account SQL engine (v" + (srv.sqlite_version || "3") + ")"],
        ]),
      ]);
    }
    if (activeTab === "plugins") {
      return pmaBox("Installed Plugins", [
        pmaTable(["Plugin", "Type", "Status", "Description"], [
          ["InnoDB", "STORAGE ENGINE", "ACTIVE", "Transactional storage engine"],
          ["mysql_native_password", "AUTHENTICATION", "ACTIVE", "Native password authentication"],
          ["unix_socket", "AUTHENTICATION", "ACTIVE", "Unix socket authentication"],
          ["SQLite Sandbox Adapter", "STORAGE ENGINE", "ACTIVE", "Per-account isolated SQLite adapter"],
        ]),
      ]);
    }
    if (activeTab === "settings") {
      return renderHomeView();
    }
    return renderHomeView();
  }

  function renderConsoleBar() {
    const con = el("div", undefined, "pma-console");
    const bar = el("div", undefined, "pma-console-bar");
    bar.append(
      el("span", "■ Console" + (sqlHistory.length ? " (" + sqlHistory.length + ")" : "")),
      el("span", consoleOpen ? "▼ Hide" : "▲ Open")
    );
    bar.addEventListener("click", () => { consoleOpen = !consoleOpen; render(); });
    con.append(bar);
    if (consoleOpen) {
      const body = el("div", undefined, "pma-console-body");
      if (!sqlHistory.length) {
        body.append(el("div", "No SQL queries executed in this session yet."));
      } else {
        sqlHistory.slice(0, 15).forEach((item) => {
          const row = el("div", undefined, "pma-console-item");
          row.append(el("span", "[" + item.at + "] (" + item.db + ") " + item.sql));
          const rerun = el("button", "Edit", "pma-link");
          rerun.type = "button";
          rerun.addEventListener("click", () => {
            lastSqlText = item.sql;
            activeTab = "sql";
            render();
          });
          row.append(rerun);
          body.append(row);
        });
      }
      con.append(body);
    }
    return con;
  }

  function render() {
    if (!studioData) return;
    const shell = el("div", undefined, "pma-shell" + (navCollapsed ? " nav-collapsed" : ""));
    shell.dir = "ltr";
    shell.dataset.pmaTheme = pmaPrefs.theme;

    const main = el("div", undefined, "pma-main");
    main.append(renderServerBar(), renderTopTabs());

    const ws = el("div", undefined, "pma-workspace");
    if (statusBanner) {
      ws.append(el("div", statusBanner.text, "pma-notice" + (statusBanner.err ? " err" : "")));
    }

    if (selectedTable && activeTab !== "sql" && activeTab !== "export") {
      ws.append(renderTableView());
    } else if (activeTab === "home") {
      ws.append(renderHomeView());
    } else if (activeTab === "databases") {
      ws.append(renderDatabasesTab());
    } else if (activeTab === "sql") {
      ws.append(renderSqlTab());
    } else if (activeTab === "export") {
      ws.append(renderExportTab());
    } else if (activeTab === "import") {
      ws.append(renderImportTab());
    } else if (selectedDbId && activeTab === "structure") {
      ws.append(renderDbStructureTab());
    } else if (selectedDbId && activeTab === "operations") {
      const dbObj = getSelectedDbObj();
      const opsBar = el("div", undefined, "pma-toolbar");
      const mngBtn = el("button", "Manage Database & Users in vPanel ↗", "pma-btn");
      mngBtn.type = "button";
      mngBtn.addEventListener("click", () => go("databases"));
      opsBar.append(mngBtn);
      ws.append(pmaBox("Database Operations: " + (dbObj ? dbObj.db_name : "information_schema"), [opsBar]));
    } else if (selectedDbId && activeTab === "search") {
      ws.append(pmaBox("Search in database", [el("p", "Select a table from the Structure tab or navigation tree to search its rows.")]));
    } else {
      ws.append(renderServerReferenceTab());
    }

    main.append(ws, renderConsoleBar());
    shell.append(renderNavSidebar(), main);
    hostWrap.replaceChildren(toolbarWrap, shell);
  }

  content.append(hostWrap);
  action(() => refreshStudio(false));
}

/* 4. Email Pro: Delivery Track, Lists, Filters, CSV Importer, PGP, BoxTrapper, Calendar, Disk */
function email_pro(content) {
  const account = accountRequired(content);
  if (!account) return;
  const validTabs = ["delivery", "lists", "filters", "import", "pgp", "boxtrapper", "calendar", "disk"];
  let activeTab = validTabs.includes(currentControlTab) ? currentControlTab : "delivery";
  const panel = card("أدوات البريد المتقدمة", "تتبع التسليم والقوائم البريدية والمرشحات والاستيراد وتشفير PGP وBoxTrapper");
  const body = el("div", undefined, "card-body");
  const tabsHost = el("div");
  const viewHost = el("div");

  async function load() {
    const data = await api("/api/accounts/" + currentAccount + "/mail-pro");
    function renderTab() {
      tabsHost.replaceChildren(
        subtabsBar([
          ["delivery", "تتبع التسليم"], ["lists", "القوائم البريدية"], ["filters", "مرشحات البريد"],
          ["import", "استيراد العناوين"], ["pgp", "تشفير PGP"], ["boxtrapper", "BoxTrapper"],
          ["calendar", "التقويم وجهات الاتصال"], ["disk", "قرص البريد"],
        ], activeTab, (t) => { activeTab = t; currentControlTab = t; renderTab(); })
      );
      if (activeTab === "delivery") {
        const btn = button("إرسال سجل اختبار تسليم", () => action(async () => {
          await api("/api/accounts/" + currentAccount + "/mail/delivery-test", {});
          notify("تم تسجيل محاكاة تسليم الرسالة في السجل.");
          await load();
        }), "primary");
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.delivery_logs.length
            ? table(["المرسل", "المستلم", "الحالة", "التفاصيل", "التاريخ"], data.delivery_logs.map((l) => [el("span", l.sender, "mono"), el("span", l.recipient, "mono"), pill(l.status), l.detail, date(l.created)]))
            : empty("لا توجد أحداث تسليم مسجلة", "اضغط زر الاختبار لتسجيل حدث تتبع.")
        );
      } else if (activeTab === "lists") {
        const btn = button("+ قائمة بريدية", () => {
          const dom = field("domain", "الدومين"); dom.querySelector("input").value = data.domain;
          const mem = field("members_csv", "الأعضاء (مفصولين بفاصلة)"); mem.querySelector("input").required = false;
          modal("إنشاء قائمة بريدية", [field("list_name", "اسم القائمة"), dom, mem],
            (form) => api("/api/accounts/" + currentAccount + "/mail/lists", {
              list_name: form.list_name, domain: form.domain,
              members: (form.members_csv || "").split(",").map((s) => s.trim()).filter(Boolean),
            }),
            { submitLabel: "إنشاء القائمة", successMessage: "تم إنشاء القائمة البريدية." }
          );
        }, "primary");
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.lists.length
            ? table(["القائمة", "الأعضاء"], data.lists.map((l) => [el("span", l.list_name + "@" + l.domain, "mono"), String(l.members.length)]))
            : empty("لا توجد قوائم بريدية", "أنشئ قائمة بريدية للمراسلات الجماعية.")
        );
      } else if (activeTab === "filters") {
        const btn = button("+ مرشح بريد", () =>
          modal("إضافة مرشح بريد", [
            field("rule_name", "اسم القاعدة"),
            field("scope", "النطاق", "select", [["account", "على مستوى الحساب"], ["mailbox", "على صندوق محدد"]]),
            field("match_field", "الحقل", "select", [["subject", "الموضوع"], ["from", "المرسل"], ["to", "المستلم"], ["body", "المحتوى"]]),
            field("match_value", "النص المطابق"),
            field("action", "الإجراء", "select", [["discard", "تجاهل"], ["deliver_junk", "نقل للرسائل المزعجة"], ["tag", "وسم الرسالة"]]),
          ], (form) => api("/api/accounts/" + currentAccount + "/mail/filters", { ...form, match_op: "contains", target_email: "" }),
          { submitLabel: "حفظ المرشح", successMessage: "تمت إضافة مرشح البريد." }), "primary"
        );
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.filters.length
            ? table(["القاعدة", "النطاق", "الشرط", "الإجراء"], data.filters.map((f) => [f.rule_name, f.scope, f.match_field + ": " + f.match_value, pill(f.action)]))
            : empty("لا توجد مرشحات بريد", "أنشئ قاعدة لتصفية الرسائل الواردة.")
        );
      } else if (activeTab === "import") {
        const form = el("form");
        const kind = field("kind", "نوع الاستيراد", "select", [["accounts", "حسابات بريد (email,password,quota_mb)"], ["forwarders", "تحويلات (source,destination)"]]);
        const csvArea = el("label", "بيانات CSV (سطر لكل سجل)");
        const ta = el("textarea"); ta.name = "csv_text"; ta.rows = 5; ta.required = true;
        ta.placeholder = "sales@" + data.domain + ",StrongPass123,500";
        csvArea.append(ta);
        const sub = el("button", "بدء الاستيراد", "primary"); sub.type = "submit";
        form.append(kind, csvArea, sub);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            const raw = Object.fromEntries(new FormData(form));
            const res = await api("/api/accounts/" + currentAccount + "/mail/import", raw);
            notify("تم استيراد " + res.imported + " سجل بنجاح.");
            await load();
          });
        });
        viewHost.replaceChildren(form);
      } else if (activeTab === "pgp") {
        const btn = button("+ إضافة مفتاح PGP", () =>
          modal("حفظ مفتاح PGP العام", [field("email", "البريد"), field("public_key_armored", "كتلة -----BEGIN PGP PUBLIC KEY BLOCK-----")],
            (form) => api("/api/accounts/" + currentAccount + "/mail/pgp", form),
            { submitLabel: "حفظ المفتاح", successMessage: "تم حفظ مفتاح PGP." }
          ), "primary"
        );
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.pgp_keys.length
            ? table(["البريد", "معرّف المفتاح", "التاريخ"], data.pgp_keys.map((k) => [el("span", k.email, "mono"), el("span", k.key_id, "mono"), date(k.created)]))
            : empty("لا توجد مفاتيح PGP", "أضف مفتاح PGP لتشفير الرسائل.")
        );
      } else if (activeTab === "boxtrapper") {
        const form = el("form");
        const en = field("enabled", "حالة BoxTrapper", "select", [["true", "مفعّل"], ["false", "معطّل"]]);
        en.querySelector("select").value = data.boxtrapper.enabled ? "true" : "false";
        const wl = field("whitelist_csv", "القائمة البيضاء (عناوين مفصولة بفاصلة)");
        wl.querySelector("input").required = false;
        wl.querySelector("input").value = data.boxtrapper.whitelist.join(", ");
        const sub = el("button", "حفظ BoxTrapper", "primary"); sub.type = "submit";
        form.append(en, wl, sub);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            const raw = Object.fromEntries(new FormData(form));
            await api("/api/accounts/" + currentAccount + "/mail/boxtrapper", {
              enabled: raw.enabled === "true",
              whitelist: (raw.whitelist_csv || "").split(",").map((s) => s.trim()).filter(Boolean),
            }, "PUT");
            notify("تم حفظ إعدادات BoxTrapper.");
            await load();
          });
        });
        viewHost.replaceChildren(form);
      } else if (activeTab === "calendar") {
        viewHost.replaceChildren(
          table(["بروتوكول المزامنة", "رابط الوصول"], [
            ["CalDAV (التقويم)", el("span", "https://" + data.domain + ":2080/calendars/", "mono")],
            ["CardDAV (جهات الاتصال)", el("span", "https://" + data.domain + ":2080/addressbooks/", "mono")],
          ])
        );
      } else {
        viewHost.replaceChildren(
          data.disk_usage.length
            ? table(["صندوق البريد", "المستخدم", "السعة المحددة", "الحالة"], data.disk_usage.map((m) => [el("span", m.email, "mono"), m.used_mb + " MB", m.quota_mb + " MB", pill(m.status)]))
            : empty("لا توجد صناديق بريد", "أنشئ صناديق بريد أولًا لعرض استهلاكها.")
        );
      }
    }
    renderTab();
  }
  body.append(accountToolbar(), tabsHost, viewHost);
  panel.append(body);
  content.append(panel);
  action(load);
}

/* 5. Security Pro: Hotlink Protection & ModSecurity WAF */
function security_pro(content) {
  const account = accountRequired(content);
  if (!account) return;
  let activeTab = ["hotlink", "waf"].includes(currentControlTab) ? currentControlTab : "waf";
  const panel = card("سياسات جدار التطبيقات وحماية الروابط", "إدارة ModSecurity WAF وحماية الروابط المباشرة (Hotlink Protection)");
  const body = el("div", undefined, "card-body");
  const tabsHost = el("div");
  const viewHost = el("div");

  async function load() {
    const data = await api("/api/accounts/" + currentAccount + "/security-pro");
    function renderTab() {
      tabsHost.replaceChildren(subtabsBar([["waf", "ModSecurity WAF"], ["hotlink", "حماية الروابط المباشرة"]], activeTab, (t) => {
        activeTab = t; currentControlTab = t; renderTab();
      }));
      if (activeTab === "waf") {
        const form = el("form");
        const modeSel = field("mode", "وضع ModSecurity", "select", [["on", "حماية فعّالة (Blocking)"], ["detection", "رصد فقط (DetectionOnly)"], ["off", "معطّل"]]);
        modeSel.querySelector("select").value = data.waf.mode;
        const pSel = field("paranoia_level", "مستوى الحساسية", "select", [["1", "المستوى 1 (قياسي)"], ["2", "المستوى 2"], ["3", "المستوى 3"], ["4", "المستوى 4 (صارم)"]]);
        pSel.querySelector("select").value = String(data.waf.paranoia_level);
        const dis = field("disabled_csv", "استثناء معرّفات القواعد (أرقام مفصولة بفاصلة)");
        dis.querySelector("input").required = false;
        dis.querySelector("input").value = data.waf.disabled_rules.join(", ");
        const sub = el("button", "حفظ سياسة ModSecurity", "primary"); sub.type = "submit";
        form.append(modeSel, pSel, dis, sub);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            const raw = Object.fromEntries(new FormData(form));
            await api("/api/accounts/" + currentAccount + "/waf", {
              mode: raw.mode, paranoia_level: Number(raw.paranoia_level),
              disabled_rules: (raw.disabled_csv || "").split(",").map((s) => s.trim()).filter(Boolean),
            }, "PUT");
            notify("تم تحديث سياسة ModSecurity WAF.");
            await load();
          });
        });
        viewHost.replaceChildren(form);
      } else {
        const form = el("form");
        const en = field("enabled", "تفعيل حماية الروابط", "select", [["true", "مفعّلة"], ["false", "معطّلة"]]);
        en.querySelector("select").value = data.hotlink.enabled ? "true" : "false";
        const doms = field("allowed_csv", "النطاقات المسموح لها (مفصولة بفاصلة)");
        doms.querySelector("input").required = false;
        doms.querySelector("input").value = data.hotlink.allowed_domains.join(", ") || account.domain;
        const exts = field("extensions", "الامتدادات المحمية");
        exts.querySelector("input").value = data.hotlink.extensions;
        const sub = el("button", "حفظ حماية الروابط", "primary"); sub.type = "submit";
        form.append(en, doms, exts, sub);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            const raw = Object.fromEntries(new FormData(form));
            await api("/api/accounts/" + currentAccount + "/hotlink", {
              enabled: raw.enabled === "true",
              allowed_domains: (raw.allowed_csv || "").split(",").map((s) => s.trim()).filter(Boolean),
              extensions: raw.extensions, allow_direct: true,
            }, "PUT");
            notify("تم حفظ قواعد حماية الروابط المباشرة.");
            await load();
          });
        });
        viewHost.replaceChildren(form);
      }
    }
    renderTab();
  }
  body.append(accountToolbar(), tabsHost, viewHost);
  panel.append(body);
  content.append(panel);
  action(load);
}

/* 6. Software & Advanced Pro: Apps, Packages, Indexes, Handlers, MIME */
function software_pro(content) {
  const account = accountRequired(content);
  if (!account) return;
  const validTabs = ["apps", "packages", "indexes", "handlers", "mime"];
  let activeTab = validTabs.includes(currentControlTab) ? currentControlTab : "apps";
  const panel = card("مدير التطبيقات وإعدادات الويب المتقدمة", "تطبيقات Node.js وPython وRuby وحزم PEAR/Perl/RubyGems والفهارس ومعالجات Apache وMIME");
  const body = el("div", undefined, "card-body");
  const tabsHost = el("div");
  const viewHost = el("div");

  async function load() {
    const data = await api("/api/accounts/" + currentAccount + "/software-pro");
    function renderTab() {
      tabsHost.replaceChildren(subtabsBar([
        ["apps", "تطبيقات Node / Python / Ruby"], ["packages", "حزم PEAR / Perl / Gems"],
        ["indexes", "فهارس المجلدات"], ["handlers", "معالجات Apache"], ["mime", "أنواع MIME"],
      ], activeTab, (t) => { activeTab = t; currentControlTab = t; renderTab(); }));
      if (activeTab === "apps") {
        const btn = button("+ تسجيل تطبيق", () => {
          const dom = field("domain", "الدومين"); dom.querySelector("input").value = account.domain;
          const rootIn = field("app_root", "مجلد التطبيق"); rootIn.querySelector("input").value = "app";
          const startIn = field("startup_file", "ملف التشغيل"); startIn.querySelector("input").value = "server.js";
          modal("تهيئة تطبيق ويب", [
            field("name", "اسم التطبيق"),
            field("runtime", "البيئة", "select", [["nodejs", "Node.js"], ["python", "Python"], ["ruby", "Ruby"]]),
            rootIn, startIn, dom,
          ], (form) => api("/api/accounts/" + currentAccount + "/apps", form),
          { submitLabel: "تسجيل التطبيق", successMessage: "تم تسجيل التطبيق وتهيئة مجلده." });
        }, "primary");
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.apps.length
            ? table(["التطبيق", "البيئة", "المسار", "ملف التشغيل", "النطاق", "الحالة"], data.apps.map((a) => [a.name, pill(a.runtime), el("span", a.app_root, "mono"), el("span", a.startup_file, "mono"), el("span", a.domain, "mono"), pill(a.status)]))
            : empty("لا توجد تطبيقات مسجلة", "أضف تطبيق Node.js أو Python أو Ruby.")
        );
      } else if (activeTab === "packages") {
        const btn = button("+ إضافة حزمة", () => {
          const ver = field("version", "الإصدار"); ver.querySelector("input").value = "latest";
          modal("إضافة حزمة بيئة تشغيل", [
            field("ecosystem", "البيئة", "select", [["php_pear", "PHP PEAR"], ["perl", "Perl Module"], ["rubygems", "RubyGems"]]),
            field("package_name", "اسم الحزمة"), ver,
          ], (form) => api("/api/accounts/" + currentAccount + "/runtime-packages", form),
          { submitLabel: "إضافة الحزمة", successMessage: "تمت إضافة الحزمة لقائمة الحساب." });
        }, "primary");
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.packages.length
            ? table(["البيئة", "الحزمة", "الإصدار"], data.packages.map((p) => [p.ecosystem, el("span", p.package_name, "mono"), p.version]))
            : empty("لا توجد حزم مضافة", "أضف مكتبات PHP PEAR أو Perl أو RubyGems.")
        );
      } else if (activeTab === "indexes") {
        const btn = button("+ قاعدة فهرسة", () => {
          const rp = field("rel_path", "المجلد"); rp.querySelector("input").value = "public_html";
          modal("تحديد فهرسة المجلدات", [
            rp, field("index_type", "الوضع", "select", [["none", "إخفاء الفهرسة (No Indexing)"], ["standard", "فهرسة قياسية"], ["fancy", "فهرسة مفصلة"], ["inherit", "توريث الافتراضي"]]),
          ], (form) => api("/api/accounts/" + currentAccount + "/indexes", form, "PUT"),
          { submitLabel: "حفظ الوضع", successMessage: "تم حفظ وضع الفهرسة." });
        }, "primary");
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.indexes.length
            ? table(["المجلد", "وضع الفهرسة"], data.indexes.map((x) => [el("span", x.rel_path, "mono"), pill(x.index_type)]))
            : empty("لا توجد قواعد فهرسة مخصصة", "تحكم في إظهار أو إخفاء قائمة ملفات المجلدات.")
        );
      } else if (activeTab === "handlers") {
        const btn = button("+ معالج Apache", () =>
          modal("إضافة معالج امتداد", [field("extension", "الامتداد (مثل .cgi)"), field("handler", "المعالج (مثل cgi-script)")],
            (form) => api("/api/accounts/" + currentAccount + "/handlers", form),
            { submitLabel: "حفظ المعالج", successMessage: "تم حفظ معالج Apache." }
          ), "primary"
        );
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.handlers.length
            ? table(["الامتداد", "المعالج"], data.handlers.map((h) => [el("span", h.extension, "mono"), el("span", h.handler, "mono")]))
            : empty("لا توجد معالجات مخصصة", "اربط الامتدادات بمعالجات الخادم.")
        );
      } else {
        const btn = button("+ نوع MIME", () =>
          modal("إضافة نوع MIME", [field("extension", "الامتداد (مثل .webp)"), field("mime_type", "نوع MIME (مثل image/webp)")],
            (form) => api("/api/accounts/" + currentAccount + "/mime-types", form),
            { submitLabel: "حفظ النوع", successMessage: "تم حفظ نوع MIME." }
          ), "primary"
        );
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.mime_types.length
            ? table(["الامتداد", "نوع MIME"], data.mime_types.map((m) => [el("span", m.extension, "mono"), el("span", m.mime_type, "mono")]))
            : empty("لا توجد أنواع MIME مخصصة", "عرّف أنواع المحتوى الإضافية للملفات.")
        );
      }
    }
    renderTab();
  }
  body.append(accountToolbar(), tabsHost, viewHost);
  panel.append(body);
  content.append(panel);
  action(load);
}

/* 7. Metrics Pro: Bandwidth, Visitors, Site Quality, Awstats/Webalizer/Analog */
function metrics_pro(content) {
  const account = accountRequired(content);
  if (!account) return;
  const panel = card("تقارير الزيارات والنطاق الترددي ومحرر المقاييس", "اختيار محركات التحليل (Awstats / Webalizer / Analog) ومراقبة جودة الموقع");
  const body = el("div", undefined, "card-body");
  const out = el("div");

  async function load() {
    const [cfg, m] = await Promise.all([
      api("/api/accounts/" + currentAccount + "/metrics-config"),
      api("/api/accounts/" + currentAccount + "/metrics"),
    ]);
    const form = el("form", undefined, "inline-form");
    const aw = field("awstats_enabled", "Awstats", "select", [["true", "مفعّل"], ["false", "معطّل"]]); aw.querySelector("select").value = cfg.awstats_enabled ? "true" : "false";
    const wb = field("webalizer_enabled", "Webalizer", "select", [["true", "مفعّل"], ["false", "معطّل"]]); wb.querySelector("select").value = cfg.webalizer_enabled ? "true" : "false";
    const an = field("analog_enabled", "Analog Stats", "select", [["true", "مفعّل"], ["false", "معطّل"]]); an.querySelector("select").value = cfg.analog_enabled ? "true" : "false";
    const ret = field("retention_days", "الاحتفاظ بالسجلات (يوم)", "number"); ret.querySelector("input").value = String(cfg.retention_days || 30);
    const sub = el("button", "حفظ إعدادات المقاييس", "primary"); sub.type = "submit";
    form.append(aw, wb, an, ret, sub);
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      action(async () => {
        const raw = Object.fromEntries(new FormData(form));
        await api("/api/accounts/" + currentAccount + "/metrics-config", {
          awstats_enabled: raw.awstats_enabled === "true",
          webalizer_enabled: raw.webalizer_enabled === "true",
          analog_enabled: raw.analog_enabled === "true",
          retention_days: Number(raw.retention_days || 30),
        }, "PUT");
        notify("تم حفظ إعدادات محركات المقاييس.");
      });
    });
    out.replaceChildren(
      table(["المؤشر", "القيمة"], [
        ["نطاق الموقع", el("span", m.domain, "mono")],
        ["حصة الترافيك المخصصة", m.quota ? m.quota.bandwidth_mb_limit + " MB" : "غير محددة بباقة"],
        ["أحداث النشاط المسجلة", String(m.audit.length)],
        ["جودة وحالة الحساب", pill(account.status)],
      ]),
      el("h3", "محرر برامج التحليل"),
      form,
      button("عرض تفاصيل القرص والمهام ←", () => go("metrics"), "secondary")
    );
  }
  body.append(accountToolbar(), out);
  panel.append(body);
  content.append(panel);
  action(load);
}

/* 8. Account Sub-Users / Team Management */
function subusers(content) {
  const account = accountRequired(content);
  if (!account) return;
  const panel = card(
    "مدير المستخدمين الفرعيين وإدارة الفريق",
    "إنشاء حسابات فرعية لإدارة الملفات أو FTP أو البريد أو النسخ الاحتياطي",
    button("+ عضو فريق / مستخدم فرعي", () => {
      const roleIn = field("role_label", "الدور"); roleIn.querySelector("input").value = "developer";
      modal("إضافة مستخدم فرعي للحساب", [
        field("username", "اسم المستخدم (إنجليزي)"),
        field("email", "البريد الإلكتروني", "email"),
        roleIn,
        field("service", "الصلاحية الأساسية", "select", [["files", "الملفات والنسخ"], ["ftp", "FTP فقط"], ["email", "البريد فقط"], ["databases", "قواعد البيانات"]]),
        field("password", "كلمة المرور (10 أحرف فأكثر)", "password"),
      ], (form) => api("/api/accounts/" + currentAccount + "/subusers", {
        username: form.username, email: form.email, role_label: form.role_label,
        services: [form.service, "files"], password: form.password,
      }), { submitLabel: "إضافة المستخدم", successMessage: "تمت إضافة المستخدم الفرعي." });
    }, "primary")
  );
  const body = el("div", undefined, "card-body");
  const listWrap = el("div");

  async function load() {
    const res = await api("/api/accounts/" + currentAccount + "/subusers");
    listWrap.replaceChildren(
      res.items.length
        ? table(["المستخدم", "البريد", "الدور", "الخدمات", "إجراء"], res.items.map((u) => [
            el("span", u.username, "mono"), u.email, u.role_label, el("span", u.services.join(", "), "mono"),
            button("حذف", () => action(async () => { await api("/api/accounts/" + currentAccount + "/subusers/" + u.id, undefined, "DELETE"); await load(); })),
          ]))
        : empty("لا يوجد مستخدمون فرعيون", "أضف أعضاء فريق بصلاحيات محددة.")
    );
  }
  body.append(accountToolbar(), listWrap);
  panel.append(body);
  content.append(panel);
  action(load);
}

/* 9. WHM Server Configuration (Contact, Nameservers, IPs, DNS Cluster, Tweak Settings) */
function whm_config(content) {
  if (model.user.role !== "admin") {
    content.append(empty("صلاحية المسؤول مطلوبة", "إعدادات الخادم متاحة لمسؤول WHM فقط."));
    return;
  }
  let activeTab = ["settings", "ips", "cluster"].includes(currentControlTab) ? currentControlTab : "settings";
  const panel = card("إعدادات الخادم والشبكة ومجموعة DNS (WHM)", "ضبط معلومات الاتصال وخوادم الأسماء وعناوين IP وعنقود DNS وTweak Settings");
  const body = el("div", undefined, "card-body");
  const tabsHost = el("div");
  const viewHost = el("div");

  async function load() {
    const data = await api("/api/whm/server");
    const s = data.settings;
    function renderTab() {
      tabsHost.replaceChildren(subtabsBar([
        ["settings", "الإعدادات العامة وTweak Settings"], ["ips", "واجهات الشبكة وعناوين IP"], ["cluster", "مجموعة DNS (Cluster)"],
      ], activeTab, (t) => { activeTab = t; currentControlTab = t; renderTab(); }));
      if (activeTab === "settings") {
        const form = el("form");
        const fields = [
          ["contact_email", "بريد التنبيهات (Contact Email)", "email", s.contact_email],
          ["hostname", "اسم الخادم (Hostname)", "text", s.hostname],
          ["ns1", "خادم الأسماء الأول (NS1)", "text", s.ns1],
          ["ns2", "خادم الأسماء الثاني (NS2)", "text", s.ns2],
          ["max_upload_mb", "حد الرفع الافتراضي (MB)", "number", String(s.max_upload_mb)],
          ["session_ttl_hours", "مدة الجلسة (ساعة)", "number", String(s.session_ttl_hours)],
          ["backup_retention_days", "الاحتفاظ الافتراضي بالنسخ (أيام)", "number", String(s.backup_retention_days)],
        ];
        fields.forEach(([k, labelText, type, val]) => {
          const f = field(k, labelText, type);
          f.querySelector("input").value = val || "";
          form.append(f);
        });
        const phpSel = field("default_php", "إصدار PHP الافتراضي", "select", [["8.0", "8.0"], ["8.1", "8.1"], ["8.2", "8.2"], ["8.3", "8.3"], ["8.4", "8.4"]]);
        phpSel.querySelector("select").value = s.default_php || "8.2";
        const sub = el("button", "حفظ إعدادات الخادم", "primary"); sub.type = "submit";
        form.append(phpSel, sub);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            const raw = Object.fromEntries(new FormData(form));
            await api("/api/whm/settings", {
              ...raw, max_upload_mb: Number(raw.max_upload_mb),
              session_ttl_hours: Number(raw.session_ttl_hours), backup_retention_days: Number(raw.backup_retention_days),
            }, "PUT");
            notify("تم حفظ إعدادات WHM الأساسية.");
          });
        });
        viewHost.replaceChildren(form);
      } else if (activeTab === "ips") {
        const btn = button("+ إضافة عنوان IP", () => {
          const nm = field("netmask", "قناع الشبكة"); nm.querySelector("input").value = "255.255.255.0";
          const iface = field("interface_name", "الواجهة"); iface.querySelector("input").value = "eth0";
          const notes = field("notes", "ملاحظات"); notes.querySelector("input").required = false;
          modal("إضافة عنوان IP للخادم", [
            field("ip_address", "عنوان IP"), nm, iface,
            field("kind", "النوع", "select", [["shared", "مشترك (Shared)"], ["dedicated", "مخصص (Dedicated)"]]), notes,
          ], (form) => api("/api/whm/ips", form), { submitLabel: "إضافة العنوان", successMessage: "تمت إضافة عنوان IP." });
        }, "primary");
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.ips.length
            ? table(["العنوان", "القناع", "الواجهة", "النوع", "إجراء"], data.ips.map((ip) => [
                el("span", ip.ip_address, "mono"), ip.netmask, ip.interface_name, pill(ip.kind),
                button("حذف", () => action(async () => { await api("/api/whm/ips/" + ip.id, undefined, "DELETE"); await load(); })),
              ]))
            : empty("لا توجد عناوين IP مسجلة", "أضف عناوين IP المشتركة والمخصصة للخادم.")
        );
      } else {
        const btn = button("+ إضافة عقدة DNS", () =>
          modal("ربط خادم DNS في المجموعة", [
            field("hostname", "اسم المضيف (مثل ns2.example.com)"),
            field("ip_address", "عنوان IP"),
            field("role", "الدور", "select", [["synchronize", "مزامنة ثنائية (Synchronize)"], ["write-only", "كتابة فقط"], ["standalone", "مستقل"]]),
          ], (form) => api("/api/whm/dns-cluster", form), { submitLabel: "إضافة العقدة", successMessage: "تمت إضافة عقدة DNS." }), "primary"
        );
        const bar = el("div", undefined, "toolbar"); bar.append(btn);
        viewHost.replaceChildren(
          bar,
          data.cluster.length
            ? table(["المضيف", "IP", "الدور", "الحالة"], data.cluster.map((n) => [el("span", n.hostname, "mono"), el("span", n.ip_address, "mono"), n.role, pill("active")]))
            : empty("مجموعة DNS فارغة", "أضف خوادم أسماء إضافية للمزامنة.")
        );
      }
    }
    renderTab();
  }
  body.append(tabsHost, viewHost);
  panel.append(body);
  content.append(panel);
  action(load);
}

/* 10. WHM Service Status & Worker Runner */
function whm_services(content) {
  if (model.user.role !== "admin") {
    content.append(empty("صلاحية المسؤول مطلوبة", "حالة خدمات الخادم متاحة لمسؤول WHM فقط."));
    return;
  }
  const panel = card(
    "حالة خدمات WHM وتشغيل الطابور",
    "مراقبة المكونات الحية وتشغيل دورة المهام الدائمة والنسخ الاحتياطي المجدول",
    button("تشغيل دورة العامل والجدولة الآن", () => action(async () => {
      const res = await api("/api/whm/run-worker", {});
      notify("تم تنفيذ دورة العامل: مهام منجزة=" + res.jobs_processed.length + " · نسخ مجدولة=" + res.schedules.created.length);
      await load();
    }), "primary")
  );
  const body = el("div", undefined, "card-body");
  const out = el("div");

  async function load() {
    const data = await api("/api/whm/server");
    out.replaceChildren(
      table(["الخدمة / المكوّن", "الحالة", "التفاصيل"], data.services.map((s) => [s.name, pill(s.status), s.detail]))
    );
  }
  body.append(out);
  panel.append(body);
  content.append(panel);
  action(load);
}
