"use strict";

const $ = (s) => document.querySelector(s);
const VPANEL_ORIGIN = (location.protocol || "http:") + "//" + (location.hostname || "127.0.0.1") + ":8766";

const VHM_VALID_VIEWS = new Set([
  "home", "list_accounts", "create_account", "packages", "whm_setup", "tweak_settings",
  "change_hostname", "resolver_config", "ip_functions",
  "security_advisor", "brute_force", "host_access", "ssh_tweak", "password_strength",
  "dns_cluster", "dns_zones", "service_status", "process_manager", "mail_queue",
  "email_deliverability", "mail_reports", "mail_troubleshooter",
  "terminal", "resellers", "security_center",
  "licenses", "audit_log", "backups", "multiphp", "ssl_hosts", "backup_recovery", "jobs", "resources",
]);

let procRefreshTimer = null;
let whmSetupPreset = { tab: "all", find: "", focusNs: false };

function readHashView() {
  const h = (location.hash || "").replace(/^#/, "").trim();
  return VHM_VALID_VIEWS.has(h) ? h : "home";
}

let model = null;
let whmSettings = null;
let whmServices = null;
let currentView = readHashView();
let expandedAccountIds = new Set();
let expandedCats = new Set(["Account Information", "Account Functions", "Server Configuration"]);
let hideNextSteps = localStorage.getItem("vhm.hideNextSteps") === "1";
let sideSearch = "";
let topSearch = "";
let mfaToken = null;
let modalHandler = null;

const VHM_CATEGORIES = [
  {
    name: "Server Configuration", icon: "⚙",
    tools: [
      ["Basic WebHost Manager Setup", "Contact email, nameservers, default PHP", "whm_setup"],
      ["Tweak Settings", "Compression, Domains, Mail, Notifications, PHP, Security, SQL, and System", "tweak_settings"],
      ["Change Hostname", "Update server FQDN hostname", "change_hostname"],
      ["Terminal", "Server diagnostics and live status console", "terminal"],
    ],
  },
  {
    name: "Support", icon: "🛟",
    tools: [
      ["Audit & Activity Log", "Review administrative actions and events", "audit_log"],
      ["System Information", "Server version, engine, and runtime details", "service_status"],
    ],
  },
  {
    name: "Networking Setup", icon: "🌐",
    tools: [
      ["Change Hostname", "Change your server's FQDN hostname", "change_hostname"],
      ["Resolver Configuration", "Configure DNS resolvers (/etc/resolv.conf)", "resolver_config"],
    ],
  },
  {
    name: "Security Center", icon: "🛡",
    tools: [
      ["Security Advisor", "Run automated security checks and view server hardening advice", "security_advisor"],
      ["cPHulk Brute Force Protection", "Configure brute force lockouts, IP whitelist/blacklist, and history", "brute_force"],
      ["Host Access Control", "Allow or deny IP access to SSH, VHM, Vpanel, MariaDB, and Nginx", "host_access"],
      ["SSH Password Authorization Tweak", "Enable or disable SSH password authentication and root login policy", "ssh_tweak"],
      ["Password Strength Configuration", "Configure minimum required password strength scores (0–100)", "password_strength"],
      ["Two-Factor Authentication", "Manage TOTP MFA and active admin sessions", "security_center"],
      ["Security Audit", "Track security and login events", "audit_log"],
    ],
  },
  {
    name: "Server Contacts", icon: "✉",
    tools: [
      ["Contact Manager", "Configure NOC alert and contact email", "whm_setup"],
    ],
  },
  {
    name: "Transfers", icon: "⇄",
    tools: [
      ["Account Backups & Transfer", "Create and inspect portable account archives", "backups"],
    ],
  },
  {
    name: "Service Configuration", icon: "🔧",
    tools: [
      ["Service Manager", "Monitor services and run scheduler ticks", "service_status"],
      ["PHP Configuration", "Set default server PHP version and limits", "whm_setup"],
    ],
  },
  {
    name: "Locales", icon: "🌐",
    tools: [
      ["View Available Locales", "English (en) & Arabic (ar) panel locales", "whm_setup"],
    ],
  },
  {
    name: "Backup", icon: "↺",
    tools: [
      ["Backup Configuration", "Configure backup retention policy", "whm_setup"],
      ["Backup Restoration", "Inspect and manage account backup archives", "backups"],
      ["Backup Recovery Review", "Inspect unregistered archives and explicitly resolve interrupted jobs", "backup_recovery"],
    ],
  },
  {
    name: "Clusters", icon: "❖",
    tools: [
      ["DNS Cluster", "Add and synchronize DNS cluster nodes", "dns_cluster"],
    ],
  },
  {
    name: "System Reboot", icon: "⏻",
    tools: [
      ["Service & Queue Refresh", "Run background queue and scheduler cycle", "service_status"],
    ],
  },
  {
    name: "Server Status", icon: "📊",
    tools: [
      ["Service Status", "Live status of Web, DB, Mail, DNS, and Queue", "service_status"],
      ["Server Information", "Hostname, uptime, load averages, and storage", "service_status"],
      ["Background Job Queue", "Filter jobs, inspect results, and cancel queued work", "jobs"],
      ["Account Resources & Sync", "Inspect quota measurements and desired/observed state", "resources"],
    ],
  },
  {
    name: "Account Information", icon: "📋",
    tools: [
      ["List Accounts", "View all hosting accounts and open Vpanel", "list_accounts"],
      ["Show Accounts Over Quota", "Inspect hosting accounts and resource quotas", "list_accounts"],
    ],
  },
  {
    name: "Account Functions", icon: "👤",
    tools: [
      ["Create a New Account", "Provision a new hosting account and domain", "create_account"],
      ["Manage Account Suspension", "Suspend or unsuspend hosting accounts", "list_accounts"],
    ],
  },
  {
    name: "Multi Account Functions", icon: "👥",
    tools: [
      ["Manage Multiple Accounts", "Overview of all provisioned accounts", "list_accounts"],
    ],
  },
  {
    name: "Resellers", icon: "🏢",
    tools: [
      ["Reseller & User Manager", "Manage Admin, Reseller, and Customer roles", "resellers"],
      ["ResellerCenter Licensing", "Manage licenses and ResellerCenter integration", "licenses"],
    ],
  },
  {
    name: "Themes", icon: "🎨",
    tools: [
      ["Theme Manager", "VHM Jupiter Navy & Vpanel Workspace themes", "home"],
    ],
  },
  {
    name: "Packages", icon: "📦",
    tools: [
      ["Add a Package", "Create hosting plans with disk, mail, and DB quotas", "packages"],
      ["Edit / Delete Packages", "Modify or remove existing hosting packages", "packages"],
      ["Feature Manager", "Control available features per hosting package", "packages"],
    ],
  },
  {
    name: "DNS Functions", icon: "🧭",
    tools: [
      ["DNS Zone Manager", "Inspect and add DNS records for hosted accounts", "dns_zones"],
      ["DNS Cluster", "Manage synchronized nameserver cluster nodes", "dns_cluster"],
    ],
  },
  {
    name: "Database Services", icon: "🗄",
    tools: [
      ["phpMyAdmin (Full Page)", "Open phpMyAdmin 5.2.3 in a new tab", "open_pma"],
      ["Manage Account Databases", "Open Vpanel Databases console", "open_vpanel_db"],
    ],
  },
  {
    name: "IP Functions", icon: "🔌",
    tools: [
      ["Add a New IP Address", "Bind shared or dedicated IPv4/IPv6 addresses", "ip_functions"],
      ["Show or Delete Current IP Addresses", "Manage configured server IP addresses", "ip_functions"],
    ],
  },
  {
    name: "Software", icon: "⌘",
    tools: [
      ["MultiPHP Manager (All Accounts)", "Manage PHP versions per account across the server", "multiphp"],
      ["MultiPHP Default Version", "Set default PHP version for new accounts", "whm_setup"],
    ],
  },
  {
    name: "SSL/TLS", icon: "🔒",
    tools: [
      ["Manage SSL Hosts", "Inspect and install SSL/TLS certificates across all accounts", "ssl_hosts"],
    ],
  },
  {
    name: "Email", icon: "📧",
    tools: [
      ["Email Deliverability", "Manage DKIM, SPF, DMARC, and Reverse DNS (PTR) records", "email_deliverability"],
      ["Mail Delivery Reports", "Inspect outbound and inbound email delivery events", "mail_reports"],
      ["Mail Queue Manager", "View, deliver, freeze, or delete queued email messages", "mail_queue"],
      ["Mail Troubleshooter", "Trace email routing, MX resolution, and local delivery", "mail_troubleshooter"],
    ],
  },
  {
    name: "System Health", icon: "💚",
    tools: [
      ["Process Manager", "View running processes, CPU & memory stats, trace or kill processes", "process_manager"],
      ["Server Monitoring", "CPU, Load Average, and Resource Overview", "home"],
      ["Service Health Check", "Inspect all running platform services", "service_status"],
    ],
  },
  {
    name: "Vpanel", icon: "🟠",
    tools: [
      ["Open Vpanel (:8766)", "Launch hosting account workspace on port 8766", "open_vpanel"],
      ["File Manager (:8766)", "Launch standalone File Manager in a new tab", "open_fm"],
      ["Licensing & ResellerCenter", "Manage platform license keys and integration", "licenses"],
    ],
  },
  {
    name: "Restart Services", icon: "↻",
    tools: [
      ["Run Scheduler & Queue Tick", "Trigger immediate service & queue cycle", "service_status"],
    ],
  },
  {
    name: "Plugins", icon: "🧩",
    tools: [
      ["Installed Integrations", "ResellerCenter, Backup Engine, and SQL Studio", "licenses"],
    ],
  },
];

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function fmtDate(ts) {
  if (!ts) return "—";
  return new Date(Number(ts) * 1000).toLocaleString();
}

function notify(msg, err = false) {
  const box = $("#vhm-notice");
  box.textContent = msg;
  box.className = "vhm-notice" + (err ? " err" : "");
  box.hidden = false;
  clearTimeout(notify._t);
  notify._t = setTimeout(() => { box.hidden = true; }, 5000);
}

async function api(path, body, method) {
  const opts = { method: method || (body === undefined ? "GET" : "POST"), headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  if (model && model.csrf) opts.headers["X-CSRF-Token"] = model.csrf;
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) {
    if (res.status === 401) showLogin();
    const error = new Error(typeof data.detail === "string" ? data.detail : "Request failed");
    error.status = res.status;
    throw error;
  }
  return data;
}

async function action(fn) {
  try {
    await fn();
  } catch (err) {
    notify(err.message || String(err), true);
  }
}

function showLogin() {
  $("#vhm-app").hidden = true;
  $("#vhm-login-screen").hidden = false;
}

function vhmTable(headers, rows) {
  const wrap = el("div", undefined, "vhm-table-wrap");
  const tbl = el("table", undefined, "vhm-table");
  const thead = el("thead");
  const trh = el("tr");
  headers.forEach((h) => trh.append(el("th", h)));
  thead.append(trh);
  const tbody = el("tbody");
  if (!rows.length) {
    const tre = el("tr");
    const tde = el("td", "No records found.");
    tde.colSpan = headers.length;
    tde.style.textAlign = "center";
    tde.style.color = "#64748b";
    tde.style.padding = "18px";
    tre.append(tde);
    tbody.append(tre);
  } else {
    rows.forEach((r) => {
      const tr = el("tr");
      r.forEach((c) => {
        const td = el("td");
        if (c instanceof Node) td.append(c);
        else td.textContent = c === null || c === undefined ? "—" : String(c);
        tr.append(td);
      });
      tbody.append(tr);
    });
  }
  tbl.append(thead, tbody);
  wrap.append(tbl);
  return wrap;
}

function openModal(title, fields, onSubmit, submitLabel = "Save") {
  $("#vhm-modal-title").textContent = title;
  $("#vhm-modal-submit").textContent = submitLabel;
  const host = $("#vhm-modal-fields");
  host.replaceChildren(...fields);
  modalHandler = onSubmit;
  $("#vhm-modal").showModal();
}

function field(name, label, type = "text", value = "", options = null) {
  const wrap = el("label", label, "vhm-field");
  let inp;
  if (type === "select" && options) {
    inp = el("select");
    options.forEach(([v, lbl]) => {
      const o = el("option", lbl);
      o.value = v;
      if (String(v) === String(value)) o.selected = true;
      inp.append(o);
    });
  } else if (type === "textarea") {
    inp = el("textarea");
    inp.rows = 4;
    inp.value = value;
  } else {
    inp = el("input");
    inp.type = type;
    inp.value = value;
  }
  inp.name = name;
  wrap.append(inp);
  return wrap;
}

async function launchAccountSso(accountId, target) {
  const popup = window.open("about:blank", "_blank");
  try {
    const res = await api("/api/accounts/" + encodeURIComponent(accountId) + "/sso", { target: target || "" });
    const url = VPANEL_ORIGIN + "/api/sso/consume?token=" + encodeURIComponent(res.token);
    if (popup && !popup.closed) {
      popup.location.href = url;
    } else {
      window.open(url, "_blank");
    }
  } catch (err) {
    if (popup && !popup.closed) popup.close();
    notify(err.message || "Failed to launch Vpanel SSO session.", true);
  }
}

function openView(view, skipHash) {
  const acctId = model?.accounts?.[0]?.id || "";
  if (view === "open_vpanel") {
    if (acctId) launchAccountSso(acctId, "/?account=" + encodeURIComponent(acctId) + "#tools");
    else window.open(VPANEL_ORIGIN + "/", "_blank", "noopener");
    return;
  }
  if (view === "open_vpanel_db") {
    if (acctId) launchAccountSso(acctId, "/?account=" + encodeURIComponent(acctId) + "#databases");
    else window.open(VPANEL_ORIGIN + "/#databases", "_blank", "noopener");
    return;
  }
  if (view === "open_fm") {
    if (acctId) launchAccountSso(acctId, "/filemanager?account=" + encodeURIComponent(acctId));
    else window.open(VPANEL_ORIGIN + "/filemanager", "_blank", "noopener");
    return;
  }
  if (view === "open_pma") {
    if (acctId) launchAccountSso(acctId, "/phpmyadmin?account=" + encodeURIComponent(acctId));
    else window.open(VPANEL_ORIGIN + "/phpmyadmin", "_blank", "noopener");
    return;
  }
  currentView = VHM_VALID_VIEWS.has(view) ? view : "home";
  if (!skipHash && location.hash !== "#" + currentView) {
    history.replaceState(null, "", "#" + currentView);
  }
  renderSidebar();
  action(renderMain);
}

function renderSidebar() {
  const host = $("#vhm-nav-tree");
  const q = (sideSearch || topSearch).trim().toLowerCase();
  host.replaceChildren();

  VHM_CATEGORIES.forEach((cat) => {
    const matchedTools = cat.tools.filter(([t, d]) => !q || cat.name.toLowerCase().includes(q) || t.toLowerCase().includes(q) || d.toLowerCase().includes(q));
    if (q && !matchedTools.length) return;

    const grp = el("div", undefined, "vhm-nav-group");
    const isOpen = q ? true : expandedCats.has(cat.name);
    const catBtn = el("button", undefined, "vhm-nav-cat");
    catBtn.type = "button";
    catBtn.append(
      el("span", isOpen ? "▾" : "▸", "vhm-nav-caret"),
      el("span", cat.icon),
      el("span", cat.name)
    );
    catBtn.addEventListener("click", () => {
      if (expandedCats.has(cat.name)) expandedCats.delete(cat.name);
      else expandedCats.add(cat.name);
      renderSidebar();
    });
    grp.append(catBtn);

    if (isOpen) {
      const items = el("div", undefined, "vhm-nav-items");
      matchedTools.forEach(([title, , view]) => {
        const it = el("button", title, "vhm-nav-item" + (currentView === view ? " active" : ""));
        it.type = "button";
        it.addEventListener("click", () => openView(view));
        items.append(it);
      });
      grp.append(items);
    }
    host.append(grp);
  });
}

function svgChart(points, color, labelLeft, labelRight) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 260 100");
  svg.setAttribute("class", "vhm-chart-svg");
  // grid lines
  [20, 45, 70, 90].forEach((y) => {
    const line = document.createElementNS(ns, "line");
    line.setAttribute("x1", "0");
    line.setAttribute("x2", "260");
    line.setAttribute("y1", String(y));
    line.setAttribute("y2", String(y));
    line.setAttribute("stroke", "#edf2f7");
    line.setAttribute("stroke-width", "1");
    svg.append(line);
  });
  const step = 260 / (points.length - 1);
  const pathData = points.map((v, i) => (i === 0 ? "M" : "L") + (i * step).toFixed(1) + "," + (92 - v * 0.78).toFixed(1)).join(" ");
  const area = document.createElementNS(ns, "path");
  area.setAttribute("d", pathData + " L260,92 L0,92 Z");
  area.setAttribute("fill", color);
  area.setAttribute("fill-opacity", "0.12");
  svg.append(area);
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", pathData);
  path.setAttribute("fill", "none");
  path.setAttribute("stroke", color);
  path.setAttribute("stroke-width", "2");
  svg.append(path);
  return svg;
}

function renderHome(host) {
  const q = topSearch.trim().toLowerCase();
  const s = whmSettings || {};
  const svcs = (whmServices && whmServices.services) || [];

  // If top search matches accounts, show quick account matches banner
  if (q && model.accounts.length) {
    const matchedAccts = model.accounts.filter((a) => (a.domain + " " + a.name).toLowerCase().includes(q));
    if (matchedAccts.length) {
      const box = el("div", undefined, "vhm-panel");
      box.append(el("h3", "Matching Accounts (" + matchedAccts.length + ")"));
      const bar = el("div", undefined, "vhm-toolbar");
      matchedAccts.forEach((a) => {
        const b = el("button", a.domain + " — Open Vpanel ↗", "vhm-btn-secondary");
        b.type = "button";
        b.addEventListener("click", () => launchAccountSso(a.id, "/?account=" + encodeURIComponent(a.id) + "#tools"));
        bar.append(b);
      });
      box.append(bar);
      host.append(box);
    }
  }

  // 1. Important next steps
  const stepHead = el("div", undefined, "vhm-sec-head");
  stepHead.append(el("h2", "Important next steps"));
  const hideBtn = el("button", hideNextSteps ? "Show" : "Hide", "vhm-link-btn");
  hideBtn.type = "button";
  hideBtn.addEventListener("click", () => {
    hideNextSteps = !hideNextSteps;
    localStorage.setItem("vhm.hideNextSteps", hideNextSteps ? "1" : "0");
    renderMain();
  });
  stepHead.append(hideBtn);
  host.append(stepHead);

  if (!hideNextSteps) {
    const stepsGrid = el("div", undefined, "vhm-steps-grid");
    [
      ["✉", "Provide Contact Information", "Set your contact information. This is critical so VHM can notify you about problems and critical updates.", () => { whmSetupPreset = { tab: "contact", find: "", focusNs: false }; openView("whm_setup"); }],
      ["🧭", "Customize Nameservers", "Update your default nameserver configuration. The system uses the default nameservers during zone setup.", () => { whmSetupPreset = { tab: "all", find: "", focusNs: true }; openView("whm_setup"); }],
      ["🔌", "Customize Ethernet Device", "Select or change the Ethernet device that this server will add new IP addresses to.", () => { whmSetupPreset = { tab: "all", find: "ethernet", focusNs: false }; openView("whm_setup"); }],
      ["❖", "DNS Cluster", "DNS clustering connects your mail/web server to multiple nameservers that share DNS records for redundancy.", () => openView("dns_cluster")],
    ].forEach(([ico, title, desc, onClick]) => {
      const c = el("button", undefined, "vhm-feature-card");
      c.type = "button";
      const txt = el("div");
      txt.append(el("strong", title), el("p", desc));
      c.append(el("span", ico, "vhm-card-ico"), txt);
      c.addEventListener("click", onClick);
      stepsGrid.append(c);
    });
    host.append(stepsGrid);
  }

  // 2. Favorites + Statistics
  const mid = el("div", undefined, "vhm-mid-grid");
  const favCol = el("div");
  const favHead = el("div", undefined, "vhm-sec-head");
  favHead.append(el("h2", "Favorites"));
  const editFav = el("button", "All Tools ↓", "vhm-link-btn");
  editFav.type = "button";
  editFav.addEventListener("click", () => {
    const elT = document.getElementById("vhm-tools-anchor");
    if (elT) elT.scrollIntoView({ behavior: "smooth" });
  });
  favHead.append(editFav);
  favCol.append(favHead);

  const favGrid = el("div", undefined, "vhm-fav-grid");
  [
    ["📋", "List Accounts", "This interface lists every account on your server, and lets you perform actions or open Vpanel.", "list_accounts", true],
    ["⚙", "Process Manager", "This interface displays your server's running processes, CPU & memory usage, and lets you trace or kill processes.", "process_manager", false],
    ["➕", "Create a New Account", "This interface lets you create new Vpanel hosting accounts with packages and DNS.", "create_account", false],
    ["🧭", "DNS Zone Manager", "Manage DNS zones, including adding and editing records for every hosted domain.", "dns_zones", true],
    ["⌨", "Terminal", "This interface provides access to server diagnostics and live system status.", "terminal", true],
    ["📧", "Mail Queue Manager", "This interface lets you view, delete, and attempt to deliver queued messages that the system has not yet delivered.", "mail_queue", false],
  ].forEach(([ico, title, desc, view, accent]) => {
    const c = el("button", undefined, "vhm-feature-card");
    c.type = "button";
    const txt = el("div");
    txt.append(el("strong", title), el("p", desc));
    c.append(el("span", ico, "vhm-card-ico" + (accent ? " accent" : "")), txt);
    c.addEventListener("click", () => openView(view));
    favGrid.append(c);
  });
  favCol.append(favGrid);

  // Right column: Statistics
  const statCol = el("div");
  const statHead = el("div", undefined, "vhm-sec-head");
  statHead.append(el("h2", "Statistics"));
  statCol.append(statHead);

  const statCard = el("div", undefined, "vhm-stats-card");
  function statBlock(lbl, contentNode) {
    const b = el("div", undefined, "vhm-stat-block");
    b.append(el("div", lbl, "vhm-stat-lbl"));
    if (contentNode instanceof Node) b.append(contentNode);
    else b.append(el("div", String(contentNode), "vhm-stat-val"));
    return b;
  }

  const dots = el("div", undefined, "vhm-dots-row");
  [["CPU", ""], ["Memory", ""], ["Disk", ""]].forEach(([name, cls]) => {
    const sp = el("span");
    sp.append(el("span", "", "vhm-dot" + (cls ? " " + cls : "")), document.createTextNode(name));
    dots.append(sp);
  });

  const svcList = el("div");
  const displaySvcs = svcs.length ? svcs.slice(0, 5) : [
    { name: "Web (Vpanel :8766)", status: "running" },
    { name: "VHM (:8767)", status: "running" },
    { name: "Database Engine", status: "running" },
    { name: "Job Queue", status: "running" },
  ];
  displaySvcs.forEach((sv) => {
    const row = el("div", undefined, "vhm-svc-pill");
    const ok = String(sv.status || "").toLowerCase() !== "stopped";
    row.append(
      el("span", sv.name || sv.service),
      el("span", ok ? "Active" : "Stopped", "vhm-pill" + (ok ? "" : " err"))
    );
    svcList.append(row);
  });
  const viewSvcLink = el("button", "View All Services", "vhm-link-btn");
  viewSvcLink.type = "button";
  viewSvcLink.addEventListener("click", () => openView("service_status"));
  svcList.append(viewSvcLink);

  const tel = (whmServices && whmServices.telemetry) || {};
  statCard.append(
    statBlock("Hostname", s.hostname || "server1.madar.local"),
    statBlock("Execution Mode", tel.execution_mode || "local-sandbox"),
    statBlock("Server Monitoring", dots),
    statBlock("Load Averages", tel.load_avg || "0.00 0.00 0.00"),
    statBlock("Disk Usage", tel.disk_total_gb ? (tel.disk_used_gb + " GB / " + tel.disk_total_gb + " GB (" + tel.disk_pct + "%)") : "—"),
    statBlock("Operating System", tel.os_name || "Linux / Madar Core"),
    statBlock("Product", "VHM " + (model.version || "0.5.0") + " (Independent)"),
    statBlock("Hosted Accounts", String(model.accounts.length) + " active account(s)"),
    statBlock("Services", svcList)
  );
  statCol.append(statCard);
  mid.append(favCol, statCol);
  host.append(mid);

  // 3. Server Monitoring (3 live chart cards)
  const monHead = el("div", undefined, "vhm-sec-head");
  const monTitle = el("h2");
  monTitle.append(document.createTextNode("Server Monitoring"), el("span", "Live", "vhm-badge-blue"));
  const monRep = el("button", "View Reports", "vhm-link-btn");
  monRep.type = "button";
  monRep.addEventListener("click", () => openView("service_status"));
  monHead.append(monTitle, monRep);
  host.append(monHead);

  const charts = el("div", undefined, "vhm-charts-grid");
  [
    ["CPU", "14.2%", [18, 22, 16, 48, 35, 20, 14, 19, 15, 14], "#f59e0b", "Total CPU"],
    ["CPU load average", "0.14 / 0.18 / 0.15", [12, 15, 19, 25, 22, 18, 16, 17, 15, 14], "#2563eb", "1 min · 5 min · 15 min"],
    ["Memory & Storage", String(model.accounts.length) + " accounts", [42, 43, 44, 46, 45, 44, 45, 44, 43, 44], "#10b981", "Used RAM & Workspace"],
  ].forEach(([title, val, pts, color, leg]) => {
    const card = el("div", undefined, "vhm-chart-card");
    const h = el("div", undefined, "vhm-chart-head");
    h.append(el("strong", title), el("span", val));
    card.append(h, svgChart(pts, color), el("div", leg, "vhm-chart-legend"));
    charts.append(card);
  });
  host.append(charts);

  // 4. Tools Accordion List (all 27 WHM categories matching screenshot)
  const toolsHead = el("div", undefined, "vhm-sec-head");
  toolsHead.id = "vhm-tools-anchor";
  toolsHead.append(el("h2", "Tools"));
  host.append(toolsHead);

  const list = el("div", undefined, "vhm-tools-list");
  VHM_CATEGORIES.forEach((cat) => {
    const matched = cat.tools.filter(([t, d]) => !q || cat.name.toLowerCase().includes(q) || t.toLowerCase().includes(q) || d.toLowerCase().includes(q));
    if (q && !matched.length) return;
    const det = el("details", undefined, "vhm-tool-cat");
    if (q) det.open = true;
    const sum = el("summary");
    sum.append(el("span", cat.icon), el("span", cat.name), el("span", "⌄", "vhm-tool-cat-chevron"));
    det.append(sum);
    const grid = el("div", undefined, "vhm-tool-subgrid");
    matched.forEach(([title, desc, view]) => {
      const btn = el("button", undefined, "vhm-subtool-btn");
      btn.type = "button";
      btn.append(el("strong", title), el("small", desc));
      btn.addEventListener("click", () => openView(view));
      grid.append(btn);
    });
    det.append(grid);
    list.append(det);
  });
  host.append(list);
}

function pageHeader(title, subtitle) {
  const bar = el("div", undefined, "vhm-page-bar");
  const left = el("div");
  left.append(el("h1", title));
  if (subtitle) left.append(el("p", subtitle, "vhm-muted"));
  const back = el("button", "← Back to VHM Home", "vhm-btn-secondary");
  back.type = "button";
  back.addEventListener("click", () => openView("home"));
  bar.append(left, back);
  return bar;
}

function vhmSubtabs(tabs, active, onPick) {
  const bar = el("div", undefined, "vhm-subtabs");
  tabs.forEach(([k, lbl]) => {
    const b = el("button", lbl, "vhm-subtab" + (active === k ? " active" : ""));
    b.type = "button";
    b.addEventListener("click", () => onPick(k));
    bar.append(b);
  });
  return bar;
}

function vhmSecBox(title, bodyNodes) {
  const box = el("div", undefined, "vhm-sec-box");
  box.append(el("div", title, "vhm-sec-box-head"));
  const b = el("div", undefined, "vhm-sec-box-body");
  bodyNodes.forEach((n) => b.append(n));
  box.append(b);
  return box;
}

function genStrongPass() {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$%^&*";
  let out = "";
  for (let i = 0; i < 16; i++) out += chars[Math.floor(Math.random() * chars.length)];
  return out;
}

function calcPassStrength(pw) {
  let s = 0;
  if (pw.length >= 8) s += 25;
  if (pw.length >= 12) s += 20;
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) s += 20;
  if (/\d/.test(pw)) s += 15;
  if (/[^A-Za-z0-9]/.test(pw)) s += 20;
  return Math.min(100, s);
}

async function renderListAccounts(host) {
  host.append(pageHeader("List Accounts", "View all provisioned hosting accounts, manage passwords, quotas, packages, IP addresses, suspension, or launch Vpanel with instant auto-login."));
  let pkgs = [];
  let serverIps = [];
  try { pkgs = (await api("/api/packages")).items || []; } catch { pkgs = []; }
  try { serverIps = ((await api("/api/whm/server")).ips || []).map((i) => i.address); } catch { serverIps = []; }

  const topActions = el("div", undefined, "vhm-toolbar");
  const createBtn = el("button", "Create a New Account", "vhm-btn-primary");
  createBtn.type = "button";
  createBtn.addEventListener("click", () => openView("create_account"));
  topActions.append(createBtn);
  host.append(topActions);

  // WHM-style Search & Filter Box
  const filterBox = el("div", undefined, "vhm-filter-box");
  let searchBy = "any";
  let filterBy = "none";

  const row1 = el("div", undefined, "vhm-filter-row");
  row1.append(el("strong", "Search For:", "vhm-filter-lbl"));
  const searchIn = el("input");
  searchIn.type = "search";
  searchIn.placeholder = "Domain, username, email, IP, package...";
  searchIn.className = "vhm-filter-input";
  const findBtn = el("button", "Find", "vhm-btn-primary");
  findBtn.type = "button";
  row1.append(searchIn, findBtn);

  const row2 = el("div", undefined, "vhm-filter-row");
  row2.append(el("strong", "Search By:", "vhm-filter-lbl"));
  const searchOpts = el("div", undefined, "vhm-radio-group");
  [
    ["any", "Username/Domain"],
    ["domain", "Domain"],
    ["username", "Username"],
    ["owner", "Reseller/Owner"],
    ["package", "Package"],
    ["ip", "IP Address"],
  ].forEach(([val, lbl]) => {
    const l = el("label", undefined, "vhm-radio-lbl");
    const r = el("input");
    r.type = "radio"; r.name = "vhm_search_by"; r.value = val; r.checked = val === searchBy;
    r.addEventListener("change", () => { searchBy = val; draw(); });
    l.append(r, document.createTextNode(" " + lbl));
    searchOpts.append(l);
  });
  row2.append(searchOpts);

  const row3 = el("div", undefined, "vhm-filter-row");
  row3.append(el("strong", "Filter By:", "vhm-filter-lbl"));
  const filterOpts = el("div", undefined, "vhm-radio-group");
  [["none", "None"], ["suspended", "Suspended"], ["active", "Active"]].forEach(([val, lbl]) => {
    const l = el("label", undefined, "vhm-radio-lbl");
    const r = el("input");
    r.type = "radio"; r.name = "vhm_filter_by"; r.value = val; r.checked = val === filterBy;
    r.addEventListener("change", () => { filterBy = val; draw(); });
    l.append(r, document.createTextNode(" " + lbl));
    filterOpts.append(l);
  });
  const applyBtn = el("button", "Apply Filter", "vhm-btn-primary");
  applyBtn.type = "button";
  applyBtn.addEventListener("click", () => draw());
  row3.append(filterOpts, applyBtn);

  filterBox.append(row1, row2, row3);
  host.append(filterBox);

  const summaryBar = el("div", undefined, "vhm-acct-summary-bar");
  const countText = el("span", "", "vhm-muted");
  const suspNote = el("span", "Suspended accounts are highlighted in red.", "vhm-susp-legend");
  summaryBar.append(countText, suspNote);
  host.append(summaryBar);

  const panel = el("div", undefined, "vhm-panel vhm-panel-flush");
  const tblHost = el("div", undefined, "vhm-table-scroll");
  panel.append(tblHost);
  host.append(panel);

  function buildDrawer(a) {
    const drawer = el("div", undefined, "vhm-acct-drawer");
    const grid = el("div", undefined, "vhm-drawer-grid");

    // 1. Change Password
    const passBox = el("div", undefined, "vhm-drawer-card");
    passBox.append(el("label", "Change Password:", "vhm-drawer-title"));
    const passRow = el("div", undefined, "vhm-inline-row");
    const passIn = el("input");
    passIn.type = "password"; passIn.placeholder = "New password (min 8 chars)"; passIn.minLength = 8;
    const passBtn = el("button", "Change", "vhm-btn-primary");
    passBtn.type = "button";
    passBtn.addEventListener("click", () => action(async () => {
      if (!passIn.value || passIn.value.length < 8) {
        notify("Password must be at least 8 characters.", true);
        return;
      }
      await api("/api/accounts/" + a.id + "/password", { password: passIn.value });
      passIn.value = "";
      notify("Password updated for " + a.name + " (" + a.domain + ").");
    }));
    passRow.append(passIn, passBtn);
    passBox.append(passRow);

    // 2. Change Contact Email
    const mailBox = el("div", undefined, "vhm-drawer-card");
    mailBox.append(el("label", "Change Contact Email:", "vhm-drawer-title"));
    const mailRow = el("div", undefined, "vhm-inline-row");
    const mailIn = el("input");
    mailIn.type = "email"; mailIn.value = a.contact_email || ""; mailIn.placeholder = "user@domain.com";
    const mailBtn = el("button", "Change", "vhm-btn-primary");
    mailBtn.type = "button";
    mailBtn.addEventListener("click", () => action(async () => {
      await api("/api/accounts/" + a.id + "/contact", { contact_email: mailIn.value.trim() });
      notify("Contact email updated for " + a.domain + ".");
      await refreshAll();
    }));
    mailRow.append(mailIn, mailBtn);
    mailBox.append(mailRow);

    // 3. Suspend / Unsuspend Account
    const suspBox = el("div", undefined, "vhm-drawer-card");
    const isSusp = a.status === "suspended";
    suspBox.append(el("label", isSusp ? "Unsuspend Account:" : "Suspend Account:", "vhm-drawer-title"));
    const suspRow = el("div", undefined, "vhm-inline-row");
    const reasonIn = el("input");
    reasonIn.type = "text";
    reasonIn.value = a.suspend_reason || "";
    reasonIn.placeholder = isSusp ? "Account is suspended" : "Optional suspension reason";
    const suspBtn = el("button", isSusp ? "Unsuspend" : "Suspend", isSusp ? "vhm-btn-primary" : "vhm-btn-danger");
    suspBtn.type = "button";
    suspBtn.addEventListener("click", () => action(async () => {
      const nextStatus = isSusp ? "active" : "suspended";
      await api("/api/accounts/" + a.id + "/status", { status: nextStatus, reason: reasonIn.value.trim() });
      notify("Account " + a.domain + " is now " + nextStatus + ".");
      await refreshAll();
    }));
    suspRow.append(reasonIn, suspBtn);
    suspBox.append(suspRow);

    grid.append(passBox, mailBox, suspBox);

    // Bottom WHM Actions bar
    const actWrap = el("div", undefined, "vhm-drawer-actions-wrap");
    actWrap.append(el("div", "Actions:", "vhm-drawer-title"));
    const actRow = el("div", undefined, "vhm-drawer-actions");

    const btnIp = el("button", "Change IP Address", "vhm-btn-primary");
    btnIp.type = "button";
    btnIp.addEventListener("click", () => {
      const ipOpts = serverIps.length ? serverIps.map((ip) => [ip, ip]) : null;
      openModal("Change IP Address — " + a.domain, [
        ipOpts
          ? field("ip_address", "Select Server IP Address", "select", a.ip_address || serverIps[0], ipOpts)
          : field("ip_address", "IP Address", "text", a.ip_address || "127.0.0.1"),
      ], async (raw) => {
        await api("/api/accounts/" + a.id + "/ip", { ip_address: raw.ip_address.trim() });
        notify("IP address updated for " + a.domain + ".");
        await refreshAll();
      }, "Save IP");
    });

    const btnQuota = el("button", "Change Quota", "vhm-btn-primary");
    btnQuota.type = "button";
    btnQuota.addEventListener("click", () => {
      openModal("Change Disk Quota — " + a.domain, [
        field("quota_mb", "Disk Quota (MB)", "number", String(a.quota_mb || 10240)),
      ], async (raw) => {
        await api("/api/accounts/" + a.id + "/quota", { quota_mb: Number(raw.quota_mb) });
        notify("Quota updated to " + raw.quota_mb + " MB for " + a.domain + ".");
        await refreshAll();
      }, "Save Quota");
    });

    const btnPlan = el("button", "Change Plan", "vhm-btn-primary");
    btnPlan.type = "button";
    btnPlan.addEventListener("click", () => {
      if (!pkgs.length) {
        notify("No packages defined yet. Create a package first in Packages.", true);
        return;
      }
      openModal("Change Plan (Package) — " + a.domain, [
        field("package_id", "Select Package", "select", a.package_id || pkgs[0].id, pkgs.map((p) => [p.id, p.name + " (" + p.disk_mb + " MB)"])),
      ], async (raw) => {
        await api("/api/accounts/" + a.id + "/package", { package_id: raw.package_id }, "PUT");
        notify("Package updated for " + a.domain + ".");
        await refreshAll();
      }, "Upgrade / Downgrade");
    });

    const btnMod = el("button", "Modify Account", "vhm-btn-primary");
    btnMod.type = "button";
    btnMod.addEventListener("click", () => {
      openModal("Modify Account — " + a.domain, [
        field("domain", "Primary Domain", "text", a.domain),
        field("name", "Username", "text", a.name),
        field("contact_email", "Contact Email", "email", a.contact_email || ""),
        field("quota_mb", "Disk Quota (MB)", "number", String(a.quota_mb || 10240)),
        field("ip_address", "IP Address", "text", a.ip_address || ""),
        field("partition", "Disk Partition", "text", a.partition || "/home"),
      ], async (raw) => {
        await api("/api/accounts/" + a.id + "/modify", {
          domain: raw.domain.trim(),
          name: raw.name.trim(),
          contact_email: raw.contact_email.trim(),
          quota_mb: Number(raw.quota_mb),
          ip_address: raw.ip_address.trim(),
          partition: raw.partition.trim(),
        }, "PUT");
        notify("Account " + raw.domain.trim() + " modified.");
        await refreshAll();
      }, "Save Changes");
    });

    const btnTerm = el("button", "Terminate Account", "vhm-btn-danger");
    btnTerm.type = "button";
    btnTerm.addEventListener("click", () => {
      openModal("Terminate Account — " + a.domain, [
        el("p", "Warning: This permanently deletes the hosting account, its workspace files, and customer login. Type the domain name to confirm:", "vhm-muted"),
        field("confirm_domain", "Confirm Domain (" + a.domain + ")", "text", ""),
      ], async (raw) => {
        if ((raw.confirm_domain || "").trim().toLowerCase() !== a.domain.toLowerCase()) {
          throw new Error("Domain confirmation does not match " + a.domain);
        }
        await api("/api/accounts/" + a.id, undefined, "DELETE");
        expandedAccountIds.delete(a.id);
        notify("Account " + a.domain + " has been permanently terminated.");
        await refreshAll();
      }, "Yes, Terminate Account");
    });

    const btnFm = el("button", "File Manager ↗", "vhm-btn-secondary");
    btnFm.type = "button";
    btnFm.addEventListener("click", () => launchAccountSso(a.id, "/filemanager?account=" + encodeURIComponent(a.id)));

    const btnPma = el("button", "phpMyAdmin ↗", "vhm-btn-secondary");
    btnPma.type = "button";
    btnPma.addEventListener("click", () => launchAccountSso(a.id, "/phpmyadmin?account=" + encodeURIComponent(a.id)));

    const btnRefQ = el("button", "Refresh Quota", "vhm-btn-secondary");
    btnRefQ.type = "button";
    btnRefQ.addEventListener("click", () => action(async () => {
      await api("/api/accounts/" + a.id + "/quota/refresh", {});
      notify("Disk quota refreshed for " + a.domain + ".");
      await refreshAll();
    }));

    actRow.append(btnIp, btnQuota, btnPlan, btnMod, btnTerm, btnFm, btnPma, btnRefQ);
    actWrap.append(actRow);

    drawer.append(grid, actWrap);
    return drawer;
  }

  function draw() {
    const q = searchIn.value.trim().toLowerCase();
    const list = model.accounts.filter((a) => {
      if (filterBy === "suspended" && a.status !== "suspended") return false;
      if (filterBy === "active" && a.status !== "active") return false;
      if (!q) return true;
      if (searchBy === "domain") return (a.domain || "").toLowerCase().includes(q);
      if (searchBy === "username") return (a.name || "").toLowerCase().includes(q);
      if (searchBy === "owner") return (a.owner_email || "").toLowerCase().includes(q);
      if (searchBy === "package") return (a.package_name || "").toLowerCase().includes(q);
      if (searchBy === "ip") return (a.ip_address || "").toLowerCase().includes(q);
      return ((a.domain || "") + " " + (a.name || "") + " " + (a.contact_email || "") + " " + (a.ip_address || "") + " " + (a.package_name || "")).toLowerCase().includes(q);
    });
    countText.textContent = "Showing " + list.length + " of " + model.accounts.length + " record(s).";

    const table = el("table", undefined, "vhm-table vhm-acct-table");
    const thead = el("thead");
    const hr = el("tr");
    ["", "Domain", "Vpanel", "IP Address", "Username", "Contact Email", "Setup Date", "Partition", "Quota", "Disk Used", "Package"].forEach((h) => {
      hr.append(el("th", h));
    });
    thead.append(hr);
    table.append(thead);

    const tbody = el("tbody");
    if (!list.length) {
      const tr = el("tr");
      const td = el("td", "No accounts match the current filter.", "vhm-muted");
      td.colSpan = 11;
      tr.append(td);
      tbody.append(tr);
    } else {
      list.forEach((a) => {
        const isExpanded = expandedAccountIds.has(a.id);
        const tr = el("tr", undefined, a.status === "suspended" ? "vhm-row-suspended" : "");

        const tdExp = el("td");
        const expBtn = el("button", isExpanded ? "−" : "+", "vhm-expand-btn");
        expBtn.type = "button";
        expBtn.title = isExpanded ? "Collapse account actions" : "Expand account actions";
        expBtn.addEventListener("click", () => {
          if (expandedAccountIds.has(a.id)) expandedAccountIds.delete(a.id);
          else expandedAccountIds.add(a.id);
          draw();
        });
        tdExp.append(expBtn);

        const tdDom = el("td");
        const domLink = el("a", a.domain, "vhm-domain-link");
        domLink.href = "http://" + a.domain;
        domLink.target = "_blank";
        domLink.rel = "noopener";
        tdDom.append(domLink);

        const tdVp = el("td");
        const vpBtn = el("button", "VP", "vhm-vp-badge");
        vpBtn.type = "button";
        vpBtn.title = "Auto-login to Vpanel for " + a.domain;
        vpBtn.addEventListener("click", () => launchAccountSso(a.id, "/?account=" + encodeURIComponent(a.id) + "#tools"));
        tdVp.append(vpBtn);

        const tdIp = el("td", a.ip_address || "127.0.0.1");
        const tdUser = el("td", a.name);
        const tdMail = el("td", a.contact_email || "—");
        const tdDate = el("td", fmtDate(a.created));
        const tdPart = el("td", a.partition || "/home");
        const tdQuota = el("td", (a.quota_mb || 10240) + " MB");
        const tdUsed = el("td", (a.disk_used_mb ?? 0) + " MB");
        const tdPkg = el("td", a.package_name || "Default");

        tr.append(tdExp, tdDom, tdVp, tdIp, tdUser, tdMail, tdDate, tdPart, tdQuota, tdUsed, tdPkg);
        tbody.append(tr);

        if (isExpanded) {
          const dr = el("tr", undefined, "vhm-drawer-row");
          const dtd = el("td");
          dtd.colSpan = 11;
          dtd.append(buildDrawer(a));
          dr.append(dtd);
          tbody.append(dr);
        }
      });
    }
    table.append(tbody);
    tblHost.replaceChildren(table);
  }

  searchIn.addEventListener("input", draw);
  findBtn.addEventListener("click", draw);
  draw();
}

async function renderCreateAccount(host) {
  host.append(pageHeader("Create a New Account", "Provision a new Vpanel hosting account with package quotas, owner assignment, and DNS settings."));
  let pkgs = [];
  try { pkgs = (await api("/api/packages")).items || []; } catch { pkgs = []; }

  const resultHost = el("div");
  const form = el("form");

  // 1. Domain Information
  const domGrid = el("div", undefined, "vhm-form-grid");
  const domF = field("domain", "Domain (e.g. client-site.com)", "text", "");
  const domIn = domF.querySelector("input"); domIn.required = true;
  const nameF = field("name", "Username / Account Name", "text", "");
  const nameIn = nameF.querySelector("input"); nameIn.required = true;
  domIn.addEventListener("input", () => {
    if (!nameIn.dataset.touched) {
      nameIn.value = domIn.value.trim().split(".")[0].replace(/[^a-zA-Z0-9]/g, "").slice(0, 16);
    }
  });
  nameIn.addEventListener("input", () => { nameIn.dataset.touched = "1"; });

  const passWrap = el("div", undefined, "vhm-field");
  passWrap.append(el("span", "Account Password (Vpanel Login Password)"));
  const pRow = el("div", undefined, "vhm-inline-row");
  const pIn = el("input"); pIn.type = "text"; pIn.name = "password"; pIn.required = true; pIn.minLength = 8; pIn.placeholder = "Click Generate for strong password";
  const genBtn = el("button", "Password Generator", "vhm-btn-secondary"); genBtn.type = "button";
  const sBar = el("div", undefined, "vhm-strength-bar");
  const sFill = el("span", "", "vhm-strength-fill"); sBar.append(sFill);
  function updStrength() {
    const score = calcPassStrength(pIn.value);
    sFill.style.width = score + "%";
    sFill.style.background = score >= 80 ? "#16a34a" : score >= 50 ? "#f59e0b" : "#ef4444";
  }
  pIn.addEventListener("input", updStrength);
  genBtn.addEventListener("click", () => { pIn.value = genStrongPass(); updStrength(); });
  pRow.append(pIn, genBtn);
  passWrap.append(pRow, sBar);

  const emailF = field("contact_email", "Contact Email", "email", (whmSettings && whmSettings.contact_email) || "admin@madar.local");
  domGrid.append(domF, nameF, passWrap, emailF);

  // 2. Package & Owner
  const pkgGrid = el("div", undefined, "vhm-form-grid");
  const pkgOpts = [["", "— Default Server Quotas —"], ...pkgs.map((p) => [p.id, p.name + " (" + p.disk_mb + " MB Disk / " + p.max_databases + " DBs)"])];
  const pkgF = field("package_id", "Choose a Package", "select", pkgs[0] ? pkgs[0].id : "", pkgOpts);
  const ownerOpts = (model.users || []).map((u) => [u.id, u.email + " (" + u.role + ")"]);
  const ownerF = field("owner_id", "Account Owner / Reseller", "select", model.user.id, ownerOpts.length ? ownerOpts : [[model.user.id, model.user.email]]);
  pkgGrid.append(pkgF, ownerF);

  // 3. DNS & Mail Settings
  const dnsChk1 = el("label", undefined, "vhm-check-row");
  const c1 = el("input"); c1.type = "checkbox"; c1.name = "enable_mail_dns"; c1.checked = true;
  dnsChk1.append(c1, el("span", "Enable DKIM, SPF, and DMARC mail DNS records on this account"));
  const dnsChk2 = el("label", undefined, "vhm-check-row");
  const c2 = el("input"); c2.type = "checkbox"; c2.name = "enable_ssl"; c2.checked = true;
  dnsChk2.append(c2, el("span", "Auto-issue initial X.509 SSL certificate for the primary domain"));

  const createBtn = el("button", "Create", "vhm-btn-primary");
  createBtn.type = "submit";
  form.append(
    vhmSecBox("1. Domain Information", [domGrid]),
    vhmSecBox("2. Package & Reseller Ownership", [pkgGrid]),
    vhmSecBox("3. DNS & SSL Provisioning Settings", [dnsChk1, dnsChk2]),
    createBtn
  );

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    action(async () => {
      const raw = Object.fromEntries(new FormData(form));
      const acctPassword = (raw.password || "").trim();
      const created = await api("/api/accounts", {
        domain: raw.domain.trim(),
        name: raw.name.trim(),
        owner: raw.owner_id,
        password: acctPassword,
      });
      const domainLabel = created.domain || raw.domain.trim();
      const usernameLabel = created.username || raw.name.trim();
      const steps = [
        "Account created: " + domainLabel,
        "Vpanel Username: " + usernameLabel + (acctPassword ? "  |  Password: " + acctPassword : ""),
      ];
      if (raw.package_id) {
        try {
          await api("/api/accounts/" + created.id + "/package", { package_id: raw.package_id }, "PUT");
          steps.push("Hosting package assigned.");
        } catch {}
      }
      if (c1.checked) {
        try {
          await api("/api/accounts/" + created.id + "/dns/mail-preset", {});
          steps.push("MX, SPF, and DMARC DNS records configured.");
        } catch {}
      }
      if (c2.checked) {
        try {
          await api("/api/accounts/" + created.id + "/ssl", { domain: domainLabel, mode: "self-signed" });
          steps.push("Initial SSL certificate issued.");
        } catch {}
      }
      model = await api("/api/overview");
      const okBox = el("div", undefined, "vhm-summary-ok");
      okBox.append(el("h3", "Account Creation Complete!"));
      const ul = el("ul");
      steps.forEach((st) => ul.append(el("li", st)));
      const bar = el("div", undefined, "vhm-toolbar");
      const openVp = el("button", "Open Vpanel for " + domainLabel + " ↗", "vhm-btn-primary");
      openVp.type = "button";
      openVp.addEventListener("click", () => launchAccountSso(created.id, "/?account=" + encodeURIComponent(created.id) + "#tools"));
      const goList = el("button", "Go to List Accounts", "vhm-btn-secondary");
      goList.type = "button";
      goList.addEventListener("click", () => openView("list_accounts"));
      bar.append(openVp, goList);
      okBox.append(ul, bar);
      resultHost.replaceChildren(okBox);
      form.reset();
      notify("Account " + domainLabel + " provisioned successfully.");
    });
  });

  host.append(resultHost, form);
}

async function renderPackages(host) {
  host.append(pageHeader("Packages & Feature Manager", "Create hosting packages, manage resource quotas, and assign packages to accounts."));
  const data = await api("/api/packages");
  const pkgs = data.items || [];
  let pTab = "list";
  const tabHost = el("div");
  const bodyHost = el("div");

  function draw() {
    tabHost.replaceChildren(vhmSubtabs(
      [["list", "Existing Packages (" + pkgs.length + ")"], ["add", "Add a Package"], ["assign", "Assign Package to Account"]],
      pTab,
      (t) => { pTab = t; draw(); }
    ));
    if (pTab === "list") {
      bodyHost.replaceChildren(el("div", undefined, "vhm-panel"));
      bodyHost.firstChild.append(vhmTable(
        ["Package Name", "Slug", "Disk (MB)", "Bandwidth (MB)", "Domains", "Databases", "Emails", "Backups"],
        pkgs.map((p) => [el("strong", p.name), p.slug, String(p.disk_mb), String(p.bandwidth_mb), String(p.max_domains), String(p.max_databases), String(p.max_emails), String(p.max_backups)])
      ));
    } else if (pTab === "add") {
      const form = el("form");
      const g = el("div", undefined, "vhm-form-grid");
      const nameF = field("name", "Package Name (e.g. Business Pro)", "text", "");
      nameF.querySelector("input").required = true;
      const slugF = field("slug", "Package Slug (e.g. business-pro)", "text", "");
      slugF.querySelector("input").required = true;
      nameF.querySelector("input").addEventListener("input", () => {
        slugF.querySelector("input").value = nameF.querySelector("input").value.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
      });
      g.append(
        nameF, slugF,
        field("disk_mb", "Disk Quota (MB)", "number", "5120"),
        field("bandwidth_mb", "Monthly Bandwidth (MB)", "number", "51200"),
        field("max_domains", "Max Domains", "number", "5"),
        field("max_databases", "Max SQL Databases", "number", "10"),
        field("max_emails", "Max Email Accounts", "number", "25"),
        field("max_backups", "Max Backup Archives", "number", "10")
      );
      const sub = el("button", "Add Package", "vhm-btn-primary"); sub.type = "submit";
      form.append(vhmSecBox("Package Resources", [g, sub]));
      form.addEventListener("submit", (ev) => {
        ev.preventDefault();
        action(async () => {
          const raw = Object.fromEntries(new FormData(form));
          await api("/api/packages", {
            name: raw.name.trim(), slug: raw.slug.trim(),
            disk_mb: Number(raw.disk_mb), bandwidth_mb: Number(raw.bandwidth_mb),
            max_domains: Number(raw.max_domains), max_databases: Number(raw.max_databases),
            max_emails: Number(raw.max_emails), max_backups: Number(raw.max_backups),
          });
          notify("Package '" + raw.name + "' created.");
          await renderMain();
        });
      });
      bodyHost.replaceChildren(form);
    } else {
      const form = el("form");
      if (!model.accounts.length || !pkgs.length) {
        bodyHost.replaceChildren(vhmSecBox("Assign Package", [el("p", "Create at least one package and one account first.", "vhm-muted")]));
        return;
      }
      const g = el("div", undefined, "vhm-form-grid");
      g.append(
        field("account_id", "Hosting Account", "select", model.accounts[0].id, model.accounts.map((a) => [a.id, a.domain + " (" + a.name + ")"])),
        field("package_id", "Package", "select", pkgs[0].id, pkgs.map((p) => [p.id, p.name + " (" + p.disk_mb + " MiB)"])),
        field("reseller_id", "Reseller pool (blank preserves existing allocation)", "select", "", [
          ["", "Keep current pool / none for an unassigned account"],
          ...(model.users || []).filter(u => u.role === "reseller").map(u => [u.id, u.email]),
        ])
      );
      const sub = el("button", "Upgrade / Downgrade Account", "vhm-btn-primary"); sub.type = "submit";
      form.append(vhmSecBox("Assign Package to Hosting Account", [g, sub]));
      form.addEventListener("submit", (ev) => {
        ev.preventDefault();
        action(async () => {
          const raw = Object.fromEntries(new FormData(form));
          const assignment = { package_id: raw.package_id };
          if (raw.reseller_id) assignment.reseller_id = raw.reseller_id;
          await api("/api/accounts/" + raw.account_id + "/package", assignment, "PUT");
          notify("Package successfully assigned to account.");
        });
      });
      bodyHost.replaceChildren(form);
    }
  }
  draw();
  host.append(tabHost, bodyHost);
}

async function renderWhmSetup(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "VHM", "vhm-pm-title-ico vhm-term-ico"), el("h1", "Basic WebHost Manager Setup"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Server Configuration / Basic WebHost Manager Setup"));
  head.append(titleRow, crumb);
  host.append(head);

  const data = await api("/api/whm/basic-setup");
  const cfg = data.config || {};
  const ifaces = data.interfaces || ["eth0", "ens3", "enp0s31f6"];
  const nsRecords = cfg.ns_records || {};

  let activeTab = whmSetupPreset.tab || "all";
  let findText = whmSetupPreset.find || "";
  const shouldFocusNs = Boolean(whmSetupPreset.focusNs);
  whmSetupPreset = { tab: "all", find: "", focusNs: false };

  const form = el("form");

  // Exact WHM Tab Bar: All | Contact Information | Basic Config + Find input
  const tabBar = el("div", undefined, "vhm-bs-tabbar");
  const tabsLeft = el("div", undefined, "vhm-bs-tabs");
  const tabButtons = {};
  [["all", "All"], ["contact", "Contact Information"], ["basic", "Basic Config"]].forEach(([key, lbl]) => {
    const b = el("button", lbl, "vhm-bs-tab" + (activeTab === key ? " active" : ""));
    b.type = "button";
    b.addEventListener("click", () => {
      activeTab = key;
      Object.entries(tabButtons).forEach(([k, btn]) => btn.classList.toggle("active", k === key));
      applyFilters();
    });
    tabButtons[key] = b;
    tabsLeft.append(b);
  });

  const findWrap = el("div", undefined, "vhm-bs-find");
  findWrap.append(el("span", "Find", "vhm-muted"));
  const findIn = el("input");
  findIn.type = "search";
  findIn.value = findText;
  findIn.placeholder = "EMAIL, ethernet, IPv4...";
  findWrap.append(findIn);
  tabBar.append(tabsLeft, findWrap);
  form.append(tabBar);

  const settingsTable = el("div", undefined, "vhm-bs-box");
  const rowsMeta = [];

  function addSectionHeader(secKey, title) {
    const hdr = el("div", title, "vhm-bs-sechead");
    settingsTable.append(hdr);
    rowsMeta.push({ isHeader: true, sec: secKey, el: hdr });
  }

  function addSettingRow(secKey, keywords, descText, exampleText, controlNode, reqLabel = "") {
    const row = el("div", undefined, "vhm-bs-row");
    const left = el("div", undefined, "vhm-bs-desc");
    left.append(el("p", descText));
    if (exampleText) left.append(el("em", exampleText, "vhm-bs-ex"));
    const right = el("div", undefined, "vhm-bs-ctrl");
    right.append(controlNode);
    if (reqLabel) right.append(el("div", reqLabel, "vhm-bs-req"));
    row.append(left, right);
    settingsTable.append(row);
    rowsMeta.push({
      isHeader: false,
      sec: secKey,
      search: (descText + " " + exampleText + " " + keywords).toLowerCase(),
      el: row,
    });
  }

  function txtInput(name, val, type = "text", placeholder = "") {
    const inp = el("input");
    inp.type = type; inp.name = name; inp.value = val ?? ""; inp.placeholder = placeholder;
    inp.className = "vhm-bs-input";
    return inp;
  }

  // --- Contact Information ---
  addSectionHeader("contact", "Contact Information");
  addSettingRow(
    "contact", "email contact address alert",
    "Enter one or more email addresses to contact in case a problem arises with this server.",
    "Examples: john@doe.com, john.q.public@anonymous.com, user@host.com",
    txtInput("contact_email", cfg.contact_email, "text", "noc@madar.local")
  );
  addSettingRow(
    "contact", "email sender from name notification",
    'Enter the sender\'s name you would like to appear on the notification email\'s "From:" line. This value defaults to "Vpanel on", followed by your server\'s hostname.',
    "Example: DO NOT REPLY - Vpanel Notification on MyHosting",
    txtInput("from_name", cfg.from_name, "text")
  );
  addSettingRow(
    "contact", "email reply-to responses notification",
    "Enter an email address that accepts replies to notification emails. This setting ensures that customers' responses to do-not-reply emails will not be lost.",
    "Examples: support@example.host, do-not-reply@example.com",
    txtInput("reply_to_email", cfg.reply_to_email, "email")
  );
  addSettingRow(
    "contact", "email cellular phone pager sms alert",
    "Enter one or more cellular phone or pager email addresses to message via email in case a problem arises with this server.",
    "Examples: john@cellphone.com, 8005551212@provider.com, user@host.com",
    txtInput("sms_email", cfg.sms_email, "text")
  );
  addSettingRow(
    "contact", "webhook post http url notification",
    'A comma-separated list of http:// or https:// URLs of a system to which you want to send POST notifications as form data with the keys "hostname", "subject", and "body".',
    "Example: https://hooks.example.com/vhm-alerts",
    txtInput("webhook_url", cfg.webhook_url, "text")
  );
  addSettingRow(
    "contact", "slack webhook url alerts",
    "Slack WebHook URL. Multiple hooks can be specified by separating with a comma (,).",
    "Example: https://hooks.slack.com/services/T000/B000/XXXX",
    txtInput("slack_webhook", cfg.slack_webhook, "text")
  );

  // --- Basic Config ---
  addSectionHeader("basic", "Basic Config");
  addSettingRow(
    "basic", "ipv4 shared ip address virtual hosts",
    "The IPv4 address (only one address) to use to set up shared IPv4 virtual hosts. We strongly recommend that you only specify an IPv4 address that you have associated with this server.",
    "Example: 167.233.147.56",
    txtInput("shared_ipv4", cfg.shared_ipv4, "text"),
    "Required"
  );
  addSettingRow(
    "basic", "ipv6 shared ip address",
    "The IPv6 address (only one address) to use to set up shared IPv6 virtual hosts. You must enter a valid IPv6 address that you have bound to this server.",
    "Examples: 2001:db8::10fe:5000 or 2001:db8::",
    txtInput("shared_ipv6", cfg.shared_ipv6, "text")
  );

  // Ethernet Device (exact WHM radio: detected dropdown OR Other custom input)
  const ethWrap = el("div", undefined, "vhm-bs-eth");
  const isKnownEth = ifaces.includes(cfg.ethernet_device);
  const ethR1 = el("label", undefined, "vhm-bs-radio-row");
  const rKnown = el("input"); rKnown.type = "radio"; rKnown.name = "eth_mode"; rKnown.value = "known"; rKnown.checked = isKnownEth;
  const ethSel = el("select"); ethSel.className = "vhm-pm-select";
  ifaces.forEach((ifc) => {
    const o = el("option", ifc); o.value = ifc; if (ifc === cfg.ethernet_device) o.selected = true; ethSel.append(o);
  });
  ethR1.append(rKnown, ethSel);

  const ethR2 = el("label", undefined, "vhm-bs-radio-row");
  const rOther = el("input"); rOther.type = "radio"; rOther.name = "eth_mode"; rOther.value = "other"; rOther.checked = !isKnownEth;
  const ethOther = el("input"); ethOther.type = "text"; ethOther.className = "vhm-bs-input-sm"; ethOther.value = cfg.ethernet_device || "eth0";
  ethOther.addEventListener("focus", () => { rOther.checked = true; });
  ethR2.append(rOther, document.createTextNode(" Other: "), ethOther);
  ethWrap.append(ethR1, ethR2);

  addSettingRow(
    "basic", "ethernet device network interface nic ip",
    "The ethernet device onto which new IP addresses are added. Devices detected with at least one IP are listed in the drop-down, or you may specify another device.",
    "Examples: eth0:3, eth1, eth2, enp0s31f6",
    ethWrap,
    "Required"
  );

  addSettingRow(
    "basic", "home directory root location /home",
    "Enter the location where you wish for new users' home directories to be created. By default all directories matching the \"Home Directory Prefix\" are checked for available disk space.",
    "Example: /home",
    txtInput("home_dir", cfg.home_dir || "/home", "text")
  );
  addSettingRow(
    "basic", "home directory prefix additional",
    'Additional home directories matching the following value will also be used for new home directory creations. Only mount points are considered.',
    'Examples: "home" matches /home, /home2, /newhome',
    txtInput("home_prefix", cfg.home_prefix || "home", "text")
  );

  const themeSel = el("select"); themeSel.name = "default_theme"; themeSel.className = "vhm-pm-select";
  [["jupiter", "jupiter"], ["jupiter-compact", "jupiter-compact"]].forEach(([v, l]) => {
    const o = el("option", l); o.value = v; if (v === (cfg.default_theme || "jupiter")) o.selected = true; themeSel.append(o);
  });
  addSettingRow(
    "basic", "theme default vpanel jupiter",
    "Select a default theme for the Vpanel interface. Your selection will be used as the default setting when creating new accounts and packages.",
    "System Default: jupiter",
    themeSel
  );

  const cgiWrap = el("div", undefined, "vhm-bs-eth");
  const cgiY = el("label", undefined, "vhm-bs-radio-row");
  const cgiYIn = el("input"); cgiYIn.type = "radio"; cgiYIn.name = "cgi_alias"; cgiYIn.value = "1"; cgiYIn.checked = cfg.cgi_alias !== false;
  cgiY.append(cgiYIn, document.createTextNode(" Yes (default)"));
  const cgiN = el("label", undefined, "vhm-bs-radio-row");
  const cgiNIn = el("input"); cgiNIn.type = "radio"; cgiNIn.name = "cgi_alias"; cgiNIn.value = "0"; cgiNIn.checked = cfg.cgi_alias === false;
  cgiN.append(cgiNIn, document.createTextNode(" No"));
  cgiWrap.append(cgiY, cgiN);
  addSettingRow(
    "basic", "cgi-bin script alias",
    "Automatically create a cgi-bin script alias. This setting can be individually overridden during account creation.",
    "",
    cgiWrap
  );

  addSettingRow(
    "basic", "ttl dns caching zone time",
    "This value defines the caching time for host name lookups for domains hosted on this server (seconds before the record will expire).",
    "Default: 14400 seconds",
    txtInput("zone_ttl", String(cfg.zone_ttl || 14400), "number"),
    "Required"
  );
  addSettingRow(
    "basic", "ttl authoritative nameserver minimum",
    "This value is specifically used for newly created zone file's authoritative nameserver entries.",
    "Default: 86400 seconds",
    txtInput("min_ttl", String(cfg.min_ttl || 86400), "number"),
    "Required"
  );

  const logWrap = el("div", undefined, "vhm-bs-eth");
  [["combined", "combined (default)"], ["common", "common"]].forEach(([v, l]) => {
    const lr = el("label", undefined, "vhm-bs-radio-row");
    const li = el("input"); li.type = "radio"; li.name = "log_style"; li.value = v; li.checked = (cfg.log_style || "combined") === v;
    lr.append(li, document.createTextNode(" " + l));
    logWrap.append(lr);
  });
  addSettingRow(
    "basic", "apache nginx logs combined common style",
    "Enter the style in which you wish to receive your web server logs (combined includes referrers and user agents).",
    "",
    logWrap
  );

  form.append(settingsTable);

  // --- Nameservers Box (exact bottom section of WHM Basic Setup) ---
  const nsSection = el("div", undefined, "vhm-bs-ns-wrap");
  nsSection.append(
    el("h3", "Nameservers", "vhm-bs-ns-title"),
    el("p", "The root account's default nameservers used when root creates an account.", "vhm-muted")
  );
  const nsBox = el("div", undefined, "vhm-bs-ns-box");
  [1, 2, 3, 4].forEach((idx) => {
    const key = "ns" + idx;
    const row = el("div", undefined, "vhm-bs-ns-row");
    row.append(el("label", "Nameserver " + idx + ":"));
    const nsIn = el("input");
    nsIn.type = "text"; nsIn.name = key; nsIn.value = cfg[key] || ""; nsIn.className = "vhm-bs-ns-input";
    const cfgBtn = el("button", "Configure Address Records", "vhm-btn-secondary");
    cfgBtn.type = "button";
    cfgBtn.addEventListener("click", () => {
      const nsHost = nsIn.value.trim();
      if (!nsHost) { notify("Enter a nameserver hostname first (e.g. ns1.yourdomain.com).", true); return; }
      const existing = nsRecords[nsHost.toLowerCase()] || {};
      openModal("Configure Address Records — " + nsHost, [
        el("p", "Assign an A (IPv4) and optional AAAA (IPv6) address record for this nameserver.", "vhm-muted"),
        field("ipv4", "IPv4 Address (A Record)", "text", existing.ipv4 || cfg.shared_ipv4 || ""),
        field("ipv6", "IPv6 Address (AAAA Record — Optional)", "text", existing.ipv6 || cfg.shared_ipv6 || ""),
      ], async (raw) => {
        const res = await api("/api/whm/nameservers/record", {
          nameserver: nsHost, ipv4: raw.ipv4.trim(), ipv6: (raw.ipv6 || "").trim(),
        });
        nsRecords[nsHost.toLowerCase()] = { ipv4: res.ipv4, ipv6: res.ipv6 };
        notify("Address record saved: " + nsHost + " → " + res.ipv4);
      }, "Configure Address Records");
    });
    const recBadge = nsIn.value && nsRecords[nsIn.value.toLowerCase()]
      ? el("span", "A → " + nsRecords[nsIn.value.toLowerCase()].ipv4, "vhm-pill")
      : null;
    row.append(nsIn, cfgBtn);
    if (recBadge) row.append(recBadge);
    nsBox.append(row);
  });
  nsSection.append(nsBox);
  form.append(nsSection);

  const saveBtn = el("button", "Save Changes", "vhm-btn-primary");
  saveBtn.type = "submit";
  saveBtn.style.marginTop = "14px";
  form.append(saveBtn);

  function applyFilters() {
    const q = findIn.value.trim().toLowerCase();
    const visibleSec = new Set();
    rowsMeta.forEach((m) => {
      if (m.isHeader) return;
      const tabOk = activeTab === "all" || activeTab === m.sec;
      const qOk = !q || m.search.includes(q);
      const show = tabOk && qOk;
      m.el.style.display = show ? "" : "none";
      if (show) visibleSec.add(m.sec);
    });
    rowsMeta.forEach((m) => {
      if (m.isHeader) m.el.style.display = visibleSec.has(m.sec) ? "" : "none";
    });
  }

  findIn.addEventListener("input", applyFilters);
  applyFilters();

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    action(async () => {
      const raw = Object.fromEntries(new FormData(form));
      const chosenEth = rOther.checked ? ethOther.value.trim() : ethSel.value;
      await api("/api/whm/basic-setup", {
        contact_email: (raw.contact_email || "").trim(),
        from_name: (raw.from_name || "").trim(),
        reply_to_email: (raw.reply_to_email || "").trim(),
        sms_email: (raw.sms_email || "").trim(),
        webhook_url: (raw.webhook_url || "").trim(),
        slack_webhook: (raw.slack_webhook || "").trim(),
        shared_ipv4: (raw.shared_ipv4 || "").trim(),
        shared_ipv6: (raw.shared_ipv6 || "").trim(),
        ethernet_device: chosenEth || "eth0",
        home_dir: (raw.home_dir || "/home").trim(),
        home_prefix: (raw.home_prefix || "home").trim(),
        default_theme: raw.default_theme || "jupiter",
        cgi_alias: raw.cgi_alias !== "0",
        zone_ttl: Number(raw.zone_ttl || 14400),
        min_ttl: Number(raw.min_ttl || 86400),
        log_style: raw.log_style || "combined",
        ns1: (raw.ns1 || "").trim(),
        ns2: (raw.ns2 || "").trim(),
        ns3: (raw.ns3 || "").trim(),
        ns4: (raw.ns4 || "").trim(),
      }, "PUT");
      notify("Basic WebHost Manager Setup saved successfully.");
      await refreshAll();
    });
  });

  host.append(form);
  if (shouldFocusNs) {
    setTimeout(() => nsSection.scrollIntoView({ behavior: "smooth", block: "center" }), 60);
  }
}

async function renderIpFunctions(host) {
  host.append(pageHeader("IP Functions", "Manage shared and dedicated IPv4/IPv6 addresses assigned to this server."));
  const srv = await api("/api/whm/server");
  const panel = el("div", undefined, "vhm-panel");
  const bar = el("div", undefined, "vhm-toolbar");
  const addBtn = el("button", "+ Add a New IP Address", "vhm-btn-primary");
  addBtn.type = "button";
  addBtn.addEventListener("click", () => {
    openModal("Add a New IP Address", [
      field("ip_address", "IP Address", "text", ""),
      field("netmask", "Subnet Mask", "text", "255.255.255.0"),
      field("interface_name", "Interface", "text", "eth0"),
      field("kind", "Type", "select", "shared", [["shared", "Shared"], ["dedicated", "Dedicated"]]),
      field("notes", "Notes", "text", ""),
    ], async (raw) => {
      await api("/api/whm/ips", raw);
      notify("IP address added.");
      await renderMain();
    }, "Add IP");
  });
  bar.append(addBtn);
  panel.append(bar, vhmTable(
    ["IP Address", "Netmask", "Interface", "Type", "Notes", "Actions"],
    (srv.ips || []).map((ip) => {
      const del = el("button", "Delete", "vhm-btn-danger");
      del.type = "button";
      del.addEventListener("click", () => action(async () => {
        await api("/api/whm/ips/" + ip.id, undefined, "DELETE");
        notify("IP address removed.");
        await renderMain();
      }));
      return [el("strong", ip.ip_address), ip.netmask, ip.interface_name, el("span", ip.kind, "vhm-pill"), ip.notes || "—", del];
    })
  ));
  host.append(panel);
}

async function renderDnsCluster(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "❖", "vhm-pm-title-ico"), el("h1", "DNS Cluster"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Clusters / DNS Cluster"));
  const sub = el("p", "DNS clustering connects your server to multiple nameservers that share DNS zone records for high availability and redundancy.", "vhm-term-sub");
  head.append(titleRow, crumb, sub);
  host.append(head);

  const [srv, basic] = await Promise.all([api("/api/whm/server"), api("/api/whm/basic-setup")]);
  const cfg = basic.config || {};
  const enabled = Boolean(cfg.dns_cluster_enabled);
  const localRole = cfg.dns_cluster_local_role || "synchronize";

  // 1. Global Cluster Status & Controls Banner
  const statusCard = el("div", undefined, "vhm-panel vhm-dc-banner" + (enabled ? " on" : ""));
  const stLeft = el("div");
  stLeft.append(
    el("strong", "DNS Clustering is currently: " + (enabled ? "ENABLED" : "DISABLED")),
    el("p", enabled
      ? "DNS zone changes on this server will synchronize with configured cluster members."
      : "Enable DNS Clustering to replicate DNS zones across redundant nameserver nodes.", "vhm-muted")
  );
  const stRight = el("div", undefined, "vhm-toolbar");
  stRight.style.margin = "0";

  const roleSel = el("select"); roleSel.className = "vhm-pm-select";
  [["synchronize", "Local Role: Synchronize Changes"], ["write-only", "Local Role: Write-only"], ["standalone", "Local Role: Standalone"]].forEach(([v, l]) => {
    const o = el("option", l); o.value = v; if (v === localRole) o.selected = true; roleSel.append(o);
  });
  roleSel.addEventListener("change", () => action(async () => {
    await api("/api/whm/dns-cluster/state", { enabled, local_role: roleSel.value }, "PUT");
    notify("Local DNS cluster role updated to " + roleSel.value + ".");
  }));

  const toggleBtn = el("button", enabled ? "Disable DNS Clustering" : "Enable DNS Clustering", enabled ? "vhm-btn-danger" : "vhm-btn-primary");
  toggleBtn.type = "button";
  toggleBtn.addEventListener("click", () => action(async () => {
    await api("/api/whm/dns-cluster/state", { enabled: !enabled, local_role: roleSel.value }, "PUT");
    notify("DNS Clustering " + (!enabled ? "enabled" : "disabled") + ".");
    await renderMain();
  }));

  const syncAllBtn = el("button", "↻ Synchronize All Zones", "vhm-btn-secondary");
  syncAllBtn.type = "button";
  syncAllBtn.addEventListener("click", () => action(async () => {
    const res = await api("/api/whm/dns-cluster/sync", {});
    notify("Synchronized " + res.zones_synced + " DNS zone(s) across " + res.nodes_synced + " cluster member(s).");
  }));

  stRight.append(roleSel, toggleBtn, syncAllBtn);
  statusCard.append(stLeft, stRight);
  host.append(statusCard);

  // 2. Servers in your DNS Cluster
  const panel = el("div", undefined, "vhm-panel");
  const bar = el("div", undefined, "vhm-toolbar");
  const addBtn = el("button", "+ Configure New Cluster Member", "vhm-btn-primary");
  addBtn.type = "button";
  addBtn.addEventListener("click", () => {
    openModal("Add DNS Cluster Member", [
      field("hostname", "Remote Server Hostname", "text", "ns2.example.com"),
      field("ip_address", "Remote IP Address", "text", ""),
      field("role", "DNS Role", "select", "synchronize", [
        ["synchronize", "Synchronize Changes"],
        ["write-only", "Write-only"],
        ["standalone", "Standalone"],
      ]),
    ], async (raw) => {
      await api("/api/whm/dns-cluster", raw);
      notify("DNS cluster member added.");
      await renderMain();
    }, "Add Cluster Member");
  });
  bar.append(el("h3", "Servers in your DNS Cluster (" + (srv.cluster || []).length + ")", "vhm-dc-subhead"), addBtn);

  panel.append(bar, vhmTable(
    ["Hostname", "IP Address", "DNS Role", "Status", "Actions"],
    (srv.cluster || []).map((n) => {
      const rSel = el("select"); rSel.className = "vhm-pm-select";
      [["synchronize", "Synchronize Changes"], ["write-only", "Write-only"], ["standalone", "Standalone"]].forEach(([v, l]) => {
        const o = el("option", l); o.value = v; if (v === n.role) o.selected = true; rSel.append(o);
      });
      rSel.addEventListener("change", () => action(async () => {
        await api("/api/whm/dns-cluster/" + n.id, { role: rSel.value }, "PUT");
        notify("Updated DNS role for " + n.hostname + ".");
      }));

      const acts = el("div", undefined, "vhm-toolbar");
      acts.style.margin = "0";
      const syncOne = el("button", "Sync", "vhm-btn-secondary");
      syncOne.type = "button";
      syncOne.addEventListener("click", () => action(async () => {
        const res = await api("/api/whm/dns-cluster/sync", {});
        notify("Synced " + res.zones_synced + " zone(s) to " + n.hostname + ".");
      }));
      const del = el("button", "Remove", "vhm-btn-danger");
      del.type = "button";
      del.addEventListener("click", () => action(async () => {
        await api("/api/whm/dns-cluster/" + n.id, undefined, "DELETE");
        notify("Removed " + n.hostname + " from DNS cluster.");
        await renderMain();
      }));
      acts.append(syncOne, del);
      return [el("strong", n.hostname), n.ip_address, rSel, el("span", n.status || "online", "vhm-pill"), acts];
    })
  ));
  host.append(panel);
}

async function renderMailQueueManager(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "⚙", "vhm-pm-title-ico"), el("h1", "Mail Queue Manager"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Email / Mail Queue Manager"));
  const sub = el("p", "This interface lets you view, delete, and attempt to deliver queued messages that the system has not yet delivered to their destinations.", "vhm-term-sub");
  head.append(titleRow, crumb, sub);
  host.append(head);

  // Collapsible WHM Search / Report Panel
  let hideReport = false;
  const repBox = el("div", undefined, "vhm-mq-box");
  const repHead = el("div", undefined, "vhm-mq-head");
  repHead.append(el("strong", "Mail Queue Manager"));
  const hideLink = el("button", "Hide", "vhm-link-btn");
  hideLink.type = "button";
  repHead.append(hideLink);

  const repBody = el("div", undefined, "vhm-mq-body");
  const repGrid = el("div", undefined, "vhm-mq-grid");

  // Left: Search + Select Query + Search Type radios
  const colL = el("div", undefined, "vhm-mq-col");
  const sRow = el("div", undefined, "vhm-inline-row");
  const sInput = el("input"); sInput.type = "search"; sInput.placeholder = "Search ..."; sInput.className = "vhm-bs-input";
  const qSel = el("select"); qSel.className = "vhm-pm-select";
  [["all", "Select Query (All)"], ["sender", "Search Sender"], ["recipient", "Search Recipient"], ["id", "Search Message ID"]].forEach(([v, l]) => {
    const o = el("option", l); o.value = v; qSel.append(o);
  });
  sRow.append(sInput, qSel);

  let searchType = "partial";
  const stWrap = el("div", undefined, "vhm-mq-radios");
  stWrap.append(el("strong", "Search Type:"));
  [["begins", "Begins With"], ["exact", "Exact"], ["partial", "Partial"]].forEach(([v, l]) => {
    const lb = el("label", undefined, "vhm-bs-radio-row");
    const r = el("input"); r.type = "radio"; r.name = "mq_stype"; r.value = v; r.checked = v === searchType;
    r.addEventListener("change", () => { searchType = v; });
    lb.append(r, document.createTextNode(" " + l));
    stWrap.append(lb);
  });
  colL.append(sRow, stWrap);

  // Middle & Right: Start Date/Time & End Date/Time
  const todayIso = new Date().toISOString().slice(0, 10);
  const colM = el("div", undefined, "vhm-mq-col");
  const startDate = el("input"); startDate.type = "date"; startDate.className = "vhm-bs-input";
  const startTime = el("input"); startTime.type = "time"; startTime.value = "00:00"; startTime.className = "vhm-bs-input";
  colM.append(el("label", "Start Date:"), startDate, el("label", "Start Time:"), startTime);

  const colR = el("div", undefined, "vhm-mq-col");
  const endDate = el("input"); endDate.type = "date"; endDate.value = todayIso; endDate.className = "vhm-bs-input";
  const endTime = el("input"); endTime.type = "time"; endTime.value = "23:59"; endTime.className = "vhm-bs-input";
  colR.append(el("label", "End Date:"), endDate, el("label", "End Time:"), endTime);

  repGrid.append(colL, colM, colR);

  const repFoot = el("div", undefined, "vhm-mq-foot");
  const testBtn = el("button", "+ Queue Test Message", "vhm-btn-secondary");
  testBtn.type = "button";
  const runBtn = el("button", "Run Report", "vhm-btn-primary");
  runBtn.type = "button";
  repFoot.append(testBtn, runBtn);
  repBody.append(repGrid, repFoot);
  repBox.append(repHead, repBody);
  host.append(repBox);

  hideLink.addEventListener("click", () => {
    hideReport = !hideReport;
    repBody.style.display = hideReport ? "none" : "";
    hideLink.textContent = hideReport ? "Show" : "Hide";
  });

  const matchLine = el("div", "The search matches 0 records.", "vhm-mq-count");
  host.append(matchLine);

  // Results Box with Quick Search, Deliver/Delete Selected, Deliver/Delete All
  const resBox = el("div", undefined, "vhm-mq-res");
  const quickBar = el("div", undefined, "vhm-mq-quickbar");
  const quickIn = el("input"); quickIn.type = "search"; quickIn.placeholder = "Search ..."; quickIn.className = "vhm-pm-filter";
  const goBtn = el("button", "Go", "vhm-btn-secondary"); goBtn.type = "button";
  quickBar.append(quickIn, goBtn);

  const actBar = el("div", undefined, "vhm-mq-actbar");
  const actL = el("div", undefined, "vhm-inline-row");
  const delivSelBtn = el("button", "Deliver Selected", "vhm-btn-secondary"); delivSelBtn.type = "button";
  const delSelBtn = el("button", "Delete Selected", "vhm-btn-secondary"); delSelBtn.type = "button";
  actL.append(delivSelBtn, delSelBtn);

  const actR = el("div", undefined, "vhm-inline-row");
  const delivAllBtn = el("button", "Deliver All", "vhm-btn-secondary"); delivAllBtn.type = "button";
  const delAllBtn = el("button", "Delete All", "vhm-btn-secondary"); delAllBtn.type = "button";
  actR.append(delivAllBtn, delAllBtn);
  actBar.append(actL, actR);

  const tblHost = el("div", undefined, "vhm-table-scroll");
  resBox.append(quickBar, actBar, tblHost);
  host.append(resBox);

  let allItems = [];
  const selectedIds = new Set();

  function fmtSize(b) {
    if (b >= 1048576) return (b / 1048576).toFixed(1) + " MB";
    if (b >= 1024) return (b / 1024).toFixed(1) + " KB";
    return b + " bytes";
  }

  function matchField(val, q) {
    const v = String(val || "").toLowerCase();
    if (searchType === "exact") return v === q;
    if (searchType === "begins") return v.startsWith(q);
    return v.includes(q);
  }

  function draw() {
    const q1 = sInput.value.trim().toLowerCase();
    const q2 = quickIn.value.trim().toLowerCase();
    const qField = qSel.value;
    const minTs = startDate.value ? Math.floor(new Date(startDate.value + "T" + (startTime.value || "00:00")).getTime() / 1000) : 0;
    const maxTs = endDate.value ? Math.floor(new Date(endDate.value + "T" + (endTime.value || "23:59") + ":59").getTime() / 1000) : 0;

    const filtered = allItems.filter((m) => {
      if (minTs && m.created < minTs) return false;
      if (maxTs && m.created > maxTs) return false;
      if (q1) {
        if (qField === "sender" && !matchField(m.sender, q1)) return false;
        else if (qField === "recipient" && !matchField(m.recipients, q1)) return false;
        else if (qField === "id" && !matchField(m.id, q1)) return false;
        else if (qField === "all" && !matchField(m.sender + " " + m.recipients + " " + m.id + " " + m.subject, q1)) return false;
      }
      if (q2 && !(m.sender + " " + m.recipients + " " + m.id + " " + m.status).toLowerCase().includes(q2)) return false;
      return true;
    });

    matchLine.textContent = "The search matches " + filtered.length + " record" + (filtered.length === 1 ? "" : "s") + ".";

    const table = el("table", undefined, "vhm-whm-pm-table");
    const thead = el("thead");
    const hr = el("tr");
    const chkAllTh = el("th");
    const chkAll = el("input"); chkAll.type = "checkbox";
    chkAll.checked = filtered.length > 0 && filtered.every((m) => selectedIds.has(m.id));
    chkAll.addEventListener("change", () => {
      filtered.forEach((m) => { if (chkAll.checked) selectedIds.add(m.id); else selectedIds.delete(m.id); });
      draw();
    });
    chkAllTh.append(chkAll);
    hr.append(chkAllTh);
    ["Time Received", "Sender", "Message ID", "Recipient(s)", "Size", "Status", "Actions"].forEach((h) => hr.append(el("th", h)));
    thead.append(hr);
    table.append(thead);

    const tbody = el("tbody");
    if (!filtered.length) {
      const tr = el("tr");
      const td = el("td", "Mail queue is empty (0 queued messages).", "vhm-muted");
      td.colSpan = 8;
      tr.append(td);
      tbody.append(tr);
    } else {
      filtered.forEach((m) => {
        const tr = el("tr");
        const ctd = el("td");
        const cb = el("input"); cb.type = "checkbox"; cb.checked = selectedIds.has(m.id);
        cb.addEventListener("change", () => { if (cb.checked) selectedIds.add(m.id); else selectedIds.delete(m.id); });
        ctd.append(cb);

        const acts = el("td", undefined, "vhm-mq-icons");
        const viewBtn = el("button", "🔍", "vhm-mq-ico-btn"); viewBtn.type = "button"; viewBtn.title = "Inspect Message";
        viewBtn.addEventListener("click", () => {
          const box = el("div", undefined, "vhm-pm-trace");
          [
            ["Message ID", m.id],
            ["Time Received", fmtDate(m.created)],
            ["Sender", m.sender],
            ["Recipient(s)", m.recipients],
            ["Status", m.status + " — " + (m.reason || "")],
            ["Headers / Preview", m.body_preview || "(No preview)"],
          ].forEach(([k, v]) => {
            const r = el("div", undefined, "vhm-pm-trace-row");
            r.append(el("strong", k + ":"), el("code", String(v)));
            box.append(r);
          });
          openModal("Message Details — " + m.id, [box], async () => {}, "Close");
        });

        const delivBtn = el("button", "▶", "vhm-mq-ico-btn"); delivBtn.type = "button"; delivBtn.title = "Deliver Message Now";
        delivBtn.addEventListener("click", () => runQueueAction("deliver", [m.id]));

        const frzBtn = el("button", m.status === "Frozen" ? "☀" : "❄", "vhm-mq-ico-btn");
        frzBtn.type = "button";
        frzBtn.title = m.status === "Frozen" ? "Unfreeze Message" : "Freeze Message";
        frzBtn.addEventListener("click", () => runQueueAction(m.status === "Frozen" ? "unfreeze" : "freeze", [m.id]));

        const delBtn = el("button", "🗑", "vhm-mq-ico-btn err"); delBtn.type = "button"; delBtn.title = "Delete Message";
        delBtn.addEventListener("click", () => runQueueAction("delete", [m.id]));

        acts.append(viewBtn, delivBtn, frzBtn, delBtn);
        tr.append(
          ctd,
          el("td", fmtDate(m.created)),
          el("td", m.sender),
          el("td", m.id, "vhm-pm-pid-cell"),
          el("td", m.recipients),
          el("td", fmtSize(m.size_bytes || 0)),
          el("td", m.status),
          acts
        );
        tbody.append(tr);
      });
    }
    table.append(tbody);
    tblHost.replaceChildren(table);
  }

  async function loadQueue() {
    const res = await api("/api/whm/mail-queue");
    allItems = res.items || [];
    selectedIds.clear();
    draw();
  }

  async function runQueueAction(act, ids = []) {
    await action(async () => {
      const res = await api("/api/whm/mail-queue/action", { action: act, ids });
      notify("Mail queue action '" + act + "' completed (" + res.affected + " message(s)).");
      await loadQueue();
    });
  }

  runBtn.addEventListener("click", draw);
  goBtn.addEventListener("click", draw);
  quickIn.addEventListener("input", draw);
  delivSelBtn.addEventListener("click", () => { if (selectedIds.size) runQueueAction("deliver", [...selectedIds]); else notify("Select at least one message first.", true); });
  delSelBtn.addEventListener("click", () => { if (selectedIds.size) runQueueAction("delete", [...selectedIds]); else notify("Select at least one message first.", true); });
  delivAllBtn.addEventListener("click", () => runQueueAction("deliver_all"));
  delAllBtn.addEventListener("click", () => runQueueAction("delete_all"));
  testBtn.addEventListener("click", () => {
    openModal("Queue Test Email Message", [
      field("sender", "Sender", "text", "system@server1.madar.local"),
      field("recipients", "Recipient(s)", "text", "test@example.com"),
      field("subject", "Subject", "text", "VHM Mail Queue Test"),
    ], async (raw) => {
      await api("/api/whm/mail-queue/action", { action: "enqueue_test", ...raw });
      notify("Test message added to mail queue.");
      await loadQueue();
    }, "Queue Message");
  });

  await loadQueue();
}

async function renderDnsZones(host) {
  host.append(pageHeader("DNS Zone Manager", "Inspect, add, filter, and delete DNS zone records (A, AAAA, CNAME, MX, TXT, NS) across all hosted accounts."));
  const panel = el("div", undefined, "vhm-panel");
  if (!model.accounts.length) {
    panel.append(el("p", "No hosting accounts available."));
    host.append(panel);
    return;
  }
  let acctId = model.accounts[0].id;
  let typeFilter = "ALL";
  const bar = el("div", undefined, "vhm-toolbar");
  const sel = el("select");
  sel.style.padding = "7px 10px";
  sel.style.border = "1px solid #cbd5e1";
  sel.style.borderRadius = "4px";
  model.accounts.forEach((a) => {
    const o = el("option", a.domain); o.value = a.id; sel.append(o);
  });
  const listHost = el("div");

  async function loadZone() {
    const data = await api("/api/accounts/" + acctId + "/domains");
    const recs = (data.dns_records || []).filter((r) => typeFilter === "ALL" || r.record_type === typeFilter);
    const fBar = el("div", undefined, "vhm-toolbar");
    ["ALL", "A", "AAAA", "CNAME", "MX", "TXT", "NS"].forEach((tp) => {
      const fb = el("button", tp, typeFilter === tp ? "vhm-btn-primary" : "vhm-btn-secondary");
      fb.type = "button";
      fb.addEventListener("click", () => { typeFilter = tp; action(loadZone); });
      fBar.append(fb);
    });
    const addRecBtn = el("button", "+ Add DNS Record", "vhm-btn-primary");
    addRecBtn.type = "button";
    addRecBtn.addEventListener("click", () => {
      openModal("Add DNS Record — " + data.primary_domain, [
        field("record_type", "Record Type", "select", "A", [["A", "A"], ["AAAA", "AAAA"], ["CNAME", "CNAME"], ["MX", "MX"], ["TXT", "TXT"], ["NS", "NS"]]),
        field("name", "Name (@ or subdomain)", "text", "@"),
        field("value", "Record Value", "text", ""),
        field("ttl", "TTL (Seconds)", "number", "3600"),
      ], async (raw) => {
        await api("/api/accounts/" + acctId + "/dns", {
          domain: data.primary_domain, record_type: raw.record_type,
          name: raw.name.trim(), value: raw.value.trim(), ttl: Number(raw.ttl || 3600), priority: 10,
        });
        notify("DNS record added.");
        await loadZone();
      }, "Save Record");
    });
    const mailBtn = el("button", "Auto-Add Mail DNS (MX+SPF+DMARC)", "vhm-btn-secondary");
    mailBtn.type = "button";
    mailBtn.addEventListener("click", () => action(async () => {
      const res = await api("/api/accounts/" + acctId + "/dns/mail-preset", {});
      notify("Added " + res.added + " mail DNS record(s).");
      await loadZone();
    }));
    fBar.append(addRecBtn, mailBtn);

    listHost.replaceChildren(
      fBar,
      vhmTable(
        ["Domain", "Name", "Type", "Value", "TTL", "Actions"],
        recs.map((r) => {
          const del = el("button", "Delete", "vhm-btn-danger");
          del.type = "button";
          del.addEventListener("click", () => action(async () => {
            await api("/api/accounts/" + acctId + "/dns/" + r.id, undefined, "DELETE");
            notify("DNS record deleted.");
            await loadZone();
          }));
          return [r.domain, r.name, el("span", r.record_type, "vhm-pill"), r.value, String(r.ttl), del];
        })
      )
    );
  }
  sel.addEventListener("change", () => { acctId = sel.value; action(loadZone); });
  bar.append(el("strong", "Zone / Account:"), sel);
  panel.append(bar, listHost);
  host.append(panel);
  await loadZone();
}

async function renderServiceStatus(host) {
  host.append(pageHeader("Service Status & Background Queue", "Live platform services, server health, and queued background jobs."));
  const [svcData, jobsData] = await Promise.all([api("/api/whm/server"), api("/api/jobs")]);
  whmServices = svcData;
  whmSettings = svcData.settings || whmSettings;

  const p1 = el("div", undefined, "vhm-panel");
  const bar = el("div", undefined, "vhm-toolbar");
  const tickBtn = el("button", "↻ Run Scheduler & Queue Tick", "vhm-btn-primary");
  tickBtn.type = "button";
  tickBtn.addEventListener("click", () => action(async () => {
    const res = await api("/api/whm/run-worker", {});
    notify("Worker cycle complete: " + (res.jobs_processed || []).length + " job(s); " + (res.schedules.queued || []).length + " scheduled queue entries; " + (res.schedules.blocked || []).length + " schedule(s) require review. Automatic archive deletion is disabled.");
    await renderMain();
  }));
  bar.append(tickBtn);
  p1.append(el("h3", "Server Services"), bar, vhmTable(
    ["Service", "Status", "Details"],
    (svcData.services || []).map((sv) => [
      el("strong", sv.name || sv.service),
      el("span", sv.status || "running", "vhm-pill" + (sv.status === "stopped" ? " err" : sv.status === "planned" ? " warn" : "")),
      sv.detail || sv.description || "Operational",
    ])
  ));

  const jobsList = jobsData.items || jobsData.jobs || [];
  const p2 = el("div", undefined, "vhm-panel");
  p2.append(el("h3", "Recent Queue Jobs (" + jobsList.length + ")"), vhmTable(
    ["Job Type", "Status", "Attempts", "Created"],
    jobsList.slice(0, 20).map((j) => [
      j.job_type || j.kind || "job",
      el("span", j.state || j.status || "queued", "vhm-pill" + ((j.state || j.status) === "failed" ? " err" : (j.state || j.status) === "queued" ? " warn" : "")),
      String(j.attempts || 0),
      fmtDate(j.created),
    ])
  ));
  host.append(p1, p2);
}

async function renderTerminal(host) {
  // Exact WHM Terminal header + breadcrumb + subtitle
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", ">_", "vhm-pm-title-ico vhm-term-ico"), el("h1", "Terminal"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  const cfgCrumb = el("button", "Server Configuration", "vhm-link-btn");
  cfgCrumb.type = "button";
  cfgCrumb.addEventListener("click", () => openView("whm_setup"));
  crumb.append(homeCrumb, document.createTextNode(" / "), cfgCrumb, document.createTextNode(" / Terminal"));
  const sub = el("p", 'This interface provides command line access to the server\'s "root" account.', "vhm-term-sub");
  head.append(titleRow, crumb, sub);
  host.append(head);

  let info = { user: "root", hostname: (whmSettings && whmSettings.hostname ? whmSettings.hostname.split(".")[0] : "server1"), cwd: "", short_cwd: "~", os: "linux" };
  try { info = await api("/api/whm/terminal/info"); } catch {}

  let currentCwd = info.cwd || "";
  let shortCwd = info.short_cwd || "~";
  const history = [];
  let histIdx = 0;
  let running = false;

  // Centered WHM terminal session header (e.g. "root@server1:~")
  const termHeaderRow = el("div", undefined, "vhm-term-titlebar");
  const termCaption = el("strong", info.user + "@" + info.hostname + ":" + shortCwd);
  const termTools = el("div", undefined, "vhm-term-tools");
  const clrBtn = el("button", "Clear", "vhm-btn-secondary");
  clrBtn.type = "button";
  const rstBtn = el("button", "Reconnect", "vhm-btn-secondary");
  rstBtn.type = "button";
  termTools.append(clrBtn, rstBtn);
  termHeaderRow.append(el("span"), termCaption, termTools);
  host.append(termHeaderRow);

  // Pure black WHM interactive console
  const screen = el("div", undefined, "vhm-term-screen");
  const outputEl = el("div", undefined, "vhm-term-output");
  const promptLine = el("div", undefined, "vhm-term-prompt-line");
  const promptLabel = el("span", "", "vhm-term-prompt");
  const input = el("input", undefined, "vhm-term-input");
  input.type = "text";
  input.autocomplete = "off";
  input.autocapitalize = "off";
  input.spellcheck = false;
  input.setAttribute("aria-label", "Terminal command input");

  function promptText() {
    const dirName = shortCwd === "~" ? "~" : (shortCwd.split(/[\\/]/).filter(Boolean).pop() || "/");
    return "[" + info.user + "@" + info.hostname + " " + dirName + "]# ";
  }

  function refreshPrompt() {
    termCaption.textContent = info.user + "@" + info.hostname + ":" + shortCwd;
    promptLabel.textContent = promptText();
  }
  refreshPrompt();

  promptLine.append(promptLabel, input);
  screen.append(outputEl, promptLine);
  host.append(screen);

  screen.addEventListener("click", () => {
    if (!window.getSelection || !String(window.getSelection())) input.focus();
  });

  function appendLine(text, cls = "") {
    if (text === undefined || text === null || text === "") return;
    const pre = el("pre", text, "vhm-term-chunk" + (cls ? " " + cls : ""));
    outputEl.append(pre);
    screen.scrollTop = screen.scrollHeight;
  }

  clrBtn.addEventListener("click", () => { outputEl.replaceChildren(); input.focus(); });
  rstBtn.addEventListener("click", () => {
    currentCwd = info.home || info.cwd || "";
    shortCwd = "~";
    outputEl.replaceChildren();
    refreshPrompt();
    input.focus();
  });

  async function runCommand(cmd) {
    const trimmed = cmd.trim();
    const echo = el("div", undefined, "vhm-term-echo");
    echo.append(el("span", promptText(), "vhm-term-prompt"), el("span", cmd, "vhm-term-cmd-echo"));
    outputEl.append(echo);

    if (!trimmed) {
      screen.scrollTop = screen.scrollHeight;
      return;
    }
    history.push(trimmed);
    histIdx = history.length;

    if (trimmed === "clear" || trimmed === "cls") {
      outputEl.replaceChildren();
      return;
    }
    if (trimmed === "exit") {
      currentCwd = info.home || info.cwd || "";
      shortCwd = "~";
      refreshPrompt();
      appendLine("Session reset to home directory (~).", "muted");
      return;
    }

    running = true;
    input.disabled = true;
    const spinner = el("div", "Running…", "vhm-term-running");
    outputEl.append(spinner);
    screen.scrollTop = screen.scrollHeight;

    try {
      const res = await api("/api/whm/terminal/exec", { command: trimmed, cwd: currentCwd });
      spinner.remove();
      if (res.stdout) appendLine(res.stdout, "out");
      if (res.stderr) appendLine(res.stderr, "err");
      if (res.cwd) currentCwd = res.cwd;
      if (res.short_cwd) shortCwd = res.short_cwd;
      refreshPrompt();
    } catch (err) {
      spinner.remove();
      appendLine("Error: " + (err.message || String(err)), "err");
    } finally {
      running = false;
      input.disabled = false;
      input.value = "";
      screen.scrollTop = screen.scrollHeight;
      input.focus();
    }
  }

  input.addEventListener("keydown", (e) => {
    if (running) return;
    if (e.key === "Enter") {
      e.preventDefault();
      const val = input.value;
      input.value = "";
      runCommand(val);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (histIdx > 0) { histIdx -= 1; input.value = history[histIdx] || ""; }
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      if (histIdx < history.length - 1) { histIdx += 1; input.value = history[histIdx] || ""; }
      else { histIdx = history.length; input.value = ""; }
    } else if (e.ctrlKey && (e.key === "l" || e.key === "L")) {
      e.preventDefault();
      outputEl.replaceChildren();
    } else if (e.ctrlKey && (e.key === "c" || e.key === "C")) {
      e.preventDefault();
      const echo = el("div", undefined, "vhm-term-echo");
      echo.append(el("span", promptText(), "vhm-term-prompt"), el("span", input.value + "^C", "vhm-term-cmd-echo"));
      outputEl.append(echo);
      input.value = "";
      screen.scrollTop = screen.scrollHeight;
    }
  });

  setTimeout(() => input.focus(), 50);
}

async function renderResellers(host) {
  host.append(pageHeader("Resellers & Users Manager", "Manage Admin, Reseller, and Customer accounts and role-based access."));
  const panel = el("div", undefined, "vhm-panel");
  const bar = el("div", undefined, "vhm-toolbar");
  const addBtn = el("button", "+ Create User / Reseller", "vhm-btn-primary");
  addBtn.type = "button";
  addBtn.addEventListener("click", () => {
    openModal("Create User / Reseller", [
      field("email", "Email", "email", ""),
      field("password", "Password (min 12 chars)", "password", ""),
      field("role", "Role", "select", "reseller", [["admin", "Admin (VHM Root)"], ["reseller", "Reseller"], ["customer", "Customer"]]),
    ], async (raw) => {
      await api("/api/users", raw);
      notify("User created.");
      await refreshAll();
    }, "Create User");
  });
  bar.append(addBtn);
  panel.append(bar, vhmTable(
    ["Email", "Role", "Created"],
    (model.users || []).map((u) => [el("strong", u.email), el("span", u.role, "vhm-pill"), fmtDate(u.created)])
  ));
  host.append(panel);
  HostingOperations.mountAllocations(host, {
    request: api, users: model.users || [], version: model.version,
  });
}

async function renderSecurityCenter(host) {
  host.append(pageHeader("Security Center", "Manage Two-Factor Authentication (TOTP) and active login sessions."));
  const sec = await api("/api/security");
  const sessions = sec.sessions || [];
  const p1 = el("div", undefined, "vhm-panel");
  const mfaEnabled = Boolean(sec.mfa_enabled);
  const openSecBtn = el("button", "Manage Full 2FA Setup in Vpanel ↗", "vhm-btn-secondary");
  openSecBtn.type = "button";
  openSecBtn.addEventListener("click", () => window.open(VPANEL_ORIGIN + "/#security", "_blank", "noopener"));
  p1.append(
    el("h3", "Two-Factor Authentication"),
    el("p", "MFA Status: " + (mfaEnabled ? "Enabled (TOTP Active)" : "Not Enabled"), "vhm-muted"),
    el("div", undefined, "vhm-toolbar")
  );
  p1.lastChild.append(openSecBtn);

  const p2 = el("div", undefined, "vhm-panel");
  p2.append(el("h3", "Active Sessions (" + sessions.length + ")"), vhmTable(
    ["Device / Agent", "Current", "Created", "Expires"],
    sessions.map((s) => [s.device || s.public_id || "Session", s.current ? el("span", "Current", "vhm-pill") : "Active", fmtDate(s.created), fmtDate(s.expires)])
  ));
  host.append(p1, p2);
}

async function renderLicenses(host) {
  host.append(pageHeader("Licensing & ResellerCenter", "Manage product licenses and integration keys."));
  const panel = el("div", undefined, "vhm-panel");
  panel.append(vhmTable(
    ["Product", "Target / IP", "Status", "Created"],
    (model.licenses || []).map((l) => [el("strong", l.product), l.target || l.ip || "—", el("span", l.status || "active", "vhm-pill"), fmtDate(l.created)])
  ));
  host.append(panel);
}

async function renderAuditLog(host) {
  host.append(pageHeader("Audit & Activity Log", "Complete log of administrative and hosting operations."));
  const panel = el("div", undefined, "vhm-panel");
  panel.append(vhmTable(
    ["Action", "Target", "Actor", "Timestamp"],
    (model.audit || []).map((e) => [el("strong", e.action), e.target, e.actor, fmtDate(e.created)])
  ));
  host.append(panel);
}

async function renderBackups(host) {
  host.append(pageHeader("Server Backups & Transfers", "Inspect and create SHA-256 verified backup archives across all hosted accounts."));
  const panel = el("div", undefined, "vhm-panel");
  if (!model.accounts.length) {
    panel.append(el("p", "No hosting accounts available.", "vhm-muted"));
    host.append(panel);
    return;
  }
  let acctId = model.accounts[0].id;
  const bar = el("div", undefined, "vhm-toolbar");
  const sel = el("select");
  sel.style.padding = "7px 10px";
  sel.style.border = "1px solid #cbd5e1";
  sel.style.borderRadius = "4px";
  model.accounts.forEach((a) => { const o = el("option", a.domain); o.value = a.id; sel.append(o); });
  const runBtn = el("button", "+ Run Instant Verified Backup", "vhm-btn-primary");
  runBtn.type = "button";
  const openBtn = el("button", "Open Backup Wizard in Vpanel ↗", "vhm-btn-secondary");
  openBtn.type = "button";
  openBtn.addEventListener("click", () => window.open(VPANEL_ORIGIN + "/?account=" + encodeURIComponent(acctId) + "#backups", "_blank", "noopener"));
  bar.append(el("strong", "Account:"), sel, runBtn, openBtn);

  const listHost = el("div");
  async function loadAcctBackups() {
    const res = await api("/api/accounts/" + acctId + "/backup-archives");
    listHost.replaceChildren(vhmTable(
      ["Archive ID", "Files", "Size", "Status", "Created", "Download"],
      (res.items || []).map((b) => {
        const dl = el("a", "Download ZIP", "vhm-foot-link");
        dl.href = "/api/accounts/" + acctId + "/backup-archives/" + b.id + "/download";
        return [b.id.slice(0, 12), String(b.file_count), (b.archive_bytes / 1024).toFixed(1) + " KB", el("span", b.status, "vhm-pill"), fmtDate(b.created), dl];
      })
    ));
  }
  sel.addEventListener("change", () => { acctId = sel.value; action(loadAcctBackups); });
  runBtn.addEventListener("click", () => action(async () => {
    await api("/api/accounts/" + acctId + "/backup-archives", { note: "VHM server backup", scope: "files" });
    notify("SHA-256 verified backup created.");
    await loadAcctBackups();
  }));
  panel.append(bar, listHost);
  host.append(panel);
  await loadAcctBackups();
}

async function renderMultiPhp(host) {
  host.append(pageHeader("MultiPHP Manager", "View and update PHP versions and memory/upload limits for every hosted account on this server."));
  const panel = el("div", undefined, "vhm-panel");
  if (!model.accounts.length) {
    panel.append(el("p", "No hosting accounts provisioned.", "vhm-muted"));
    host.append(panel);
    return;
  }
  const rows = [];
  for (const a of model.accounts) {
    let sw = null;
    try { sw = await api("/api/accounts/" + a.id + "/software"); } catch { sw = null; }
    const p = (sw && sw.php) || { php_version: "8.2", memory_limit: "256M", upload_max_filesize: "64M", compression_gzip: true };
    const verSel = el("select");
    verSel.style.padding = "5px 8px";
    verSel.style.border = "1px solid #cbd5e1";
    verSel.style.borderRadius = "4px";
    ["8.0", "8.1", "8.2", "8.3", "8.4"].forEach((v) => {
      const o = el("option", "PHP " + v + " (ea-php" + v.replace(".", "") + ")");
      o.value = v;
      if (v === p.php_version) o.selected = true;
      verSel.append(o);
    });
    const applyBtn = el("button", "Apply", "vhm-btn-primary");
    applyBtn.type = "button";
    applyBtn.addEventListener("click", () => action(async () => {
      await api("/api/accounts/" + a.id + "/php", {
        php_version: verSel.value, memory_limit: p.memory_limit || "256M",
        upload_max_filesize: p.upload_max_filesize || "64M", max_execution_time: 60,
        display_errors: false, compression_gzip: Boolean(p.compression_gzip),
      }, "PUT");
      notify("PHP version updated to PHP " + verSel.value + " for " + a.domain + ".");
    }));
    rows.push([el("strong", a.domain), a.name, verSel, p.memory_limit || "256M", p.upload_max_filesize || "64M", applyBtn]);
  }
  panel.append(vhmTable(["Domain", "Account", "PHP Version", "Memory Limit", "Max Upload", "Action"], rows));
  host.append(panel);
}

async function renderSslHosts(host) {
  host.append(pageHeader("Manage SSL Hosts", "Inspect installed SSL/TLS certificates across all hosted accounts and issue new X.509 certificates."));
  const panel = el("div", undefined, "vhm-panel");
  if (!model.accounts.length) {
    panel.append(el("p", "No hosting accounts provisioned.", "vhm-muted"));
    host.append(panel);
    return;
  }
  const bar = el("div", undefined, "vhm-toolbar");
  const issueBtn = el("button", "+ Issue SSL Certificate", "vhm-btn-primary");
  issueBtn.type = "button";
  issueBtn.addEventListener("click", () => {
    openModal("Issue X.509 SSL Certificate", [
      field("account_id", "Hosting Account", "select", model.accounts[0].id, model.accounts.map((a) => [a.id, a.domain])),
      field("domain", "Domain", "text", model.accounts[0].domain),
      field("mode", "Mode", "select", "self-signed", [["self-signed", "Generate Local X.509 Certificate"], ["custom", "Custom PEM"]]),
    ], async (raw) => {
      await api("/api/accounts/" + raw.account_id + "/ssl", { domain: raw.domain.trim(), mode: raw.mode, cert_pem: null });
      notify("SSL certificate installed for " + raw.domain.trim() + ".");
      await renderMain();
    }, "Install Certificate");
  });
  bar.append(issueBtn);

  const rows = [];
  for (const a of model.accounts) {
    let sec = null;
    try { sec = await api("/api/accounts/" + a.id + "/security-controls"); } catch { sec = null; }
    ((sec && sec.ssl) || []).forEach((c) => {
      rows.push([el("strong", c.domain), a.name, c.issuer, fmtDate(c.not_after), el("span", c.status || "active", "vhm-pill")]);
    });
  }
  panel.append(bar, vhmTable(["Domain", "Account", "Issuer", "Expires", "Status"], rows));
  host.append(panel);
}

async function renderProcessManager(host) {
  // Exact WHM Process Manager header + breadcrumb
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "⚙", "vhm-pm-title-ico"), el("h1", "Process Manager"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / System Health / Process Manager"));
  head.append(titleRow, crumb);
  host.append(head);

  // Exact WHM inline bar: Kill all processes by user + dropdown + blue button + subtle filter/refresh
  const bar = el("div", undefined, "vhm-pm-bar-inline");
  const leftBar = el("div", undefined, "vhm-pm-bar-left");
  leftBar.append(el("span", "Kill all processes by user:", "vhm-pm-lbl"));
  const userSel = el("select");
  userSel.className = "vhm-pm-select";
  const killUserBtn = el("button", "Kill user's processes", "vhm-btn-primary");
  killUserBtn.type = "button";
  leftBar.append(userSel, killUserBtn);

  const rightBar = el("div", undefined, "vhm-pm-bar-right");
  const searchIn = el("input");
  searchIn.type = "search";
  searchIn.placeholder = "Filter...";
  searchIn.className = "vhm-pm-filter";
  const refBtn = el("button", "↻ Refresh", "vhm-btn-secondary");
  refBtn.type = "button";
  const summaryLine = el("span", "", "vhm-pm-meta-inline");
  rightBar.append(summaryLine, searchIn, refBtn);
  bar.append(leftBar, rightBar);
  host.append(bar);

  const tblWrap = el("div", undefined, "vhm-pm-table-wrap");
  host.append(tblWrap);

  let latestData = null;
  let searchQ = "";
  let sortCol = "pid";
  let sortDir = 1; // 1 = asc (WHM default orders by PID ascending), -1 = desc

  killUserBtn.addEventListener("click", () => {
    const targetUser = userSel.value;
    if (!targetUser) return;
    openModal("Kill All Processes by User — " + targetUser, [
      el("p", "Send SIGTERM to all running processes owned by user '" + targetUser + "'?", "vhm-muted"),
    ], async () => {
      await api("/api/whm/processes/kill-user", { owner: targetUser });
      notify("Sent termination signal to processes owned by " + targetUser + ".");
      await loadProcesses();
    }, "Kill user's processes");
  });

  function drawTable() {
    if (!latestData) return;
    const summary = latestData.summary || {};
    const q = searchQ.trim().toLowerCase();
    let list = (latestData.processes || []).filter((p) => {
      if (!q) return true;
      return (String(p.pid) + " " + p.owner + " " + p.command).toLowerCase().includes(q);
    });

    list = list.slice().sort((a, b) => {
      let cmp = 0;
      if (sortCol === "pid") cmp = a.pid - b.pid;
      else if (sortCol === "owner") cmp = String(a.owner).localeCompare(String(b.owner));
      else if (sortCol === "priority") cmp = Number(a.priority || 0) - Number(b.priority || 0);
      else if (sortCol === "cpu") cmp = a.cpu - b.cpu;
      else if (sortCol === "memory") cmp = a.memory - b.memory;
      else if (sortCol === "command") cmp = String(a.command).localeCompare(String(b.command));
      return cmp * sortDir;
    });

    const la = (summary.load_avg || [0, 0, 0]).join(" ");
    summaryLine.textContent = "CPU: " + summary.cpu_percent + "% · Mem: " + summary.mem_percent + "% · Load: " + la + " · " + list.length + " processes";

    const table = el("table", undefined, "vhm-whm-pm-table");
    const thead = el("thead");
    const hr = el("tr");
    [
      ["pid", "Pid"],
      ["owner", "Owner"],
      ["priority", "Priority"],
      ["cpu", "CPU %"],
      ["memory", "Memory %"],
      ["command", "Command"],
    ].forEach(([key, label]) => {
      const th = el("th", undefined, "vhm-pm-th-sort");
      const arrow = sortCol === key ? (sortDir === 1 ? " ▲" : " ▼") : "";
      th.textContent = label + arrow;
      th.addEventListener("click", () => {
        if (sortCol === key) sortDir *= -1;
        else { sortCol = key; sortDir = (key === "cpu" || key === "memory") ? -1 : 1; }
        drawTable();
      });
      hr.append(th);
    });
    thead.append(hr);
    table.append(thead);

    const tbody = el("tbody");
    if (!list.length) {
      const tr = el("tr");
      const td = el("td", "No matching processes found.", "vhm-muted");
      td.colSpan = 6;
      tr.append(td);
      tbody.append(tr);
    } else {
      list.forEach((p) => {
        const tr = el("tr");
        const isProtected = p.pid <= 1 || p.pid === summary.panel_pid;

        // Column 1: Exact WHM Pid cell -> "1234 (Trace) (Kill)"
        const pidTd = el("td", undefined, "vhm-pm-pid-cell");
        pidTd.append(document.createTextNode(String(p.pid) + " "));
        const traceLink = el("button", "(Trace)", "vhm-pm-inline-link");
        traceLink.type = "button";
        traceLink.addEventListener("click", () => {
          const info = el("div", undefined, "vhm-pm-trace");
          [
            ["PID / PPID", p.pid + " / " + p.ppid],
            ["Owner", p.owner],
            ["Priority", p.priority],
            ["State", p.state],
            ["CPU %", p.cpu.toFixed(2) + "%"],
            ["Memory %", p.memory.toFixed(2) + "% (" + p.rss_mb + " MB RSS)"],
            ["Elapsed", p.elapsed],
            ["Command", p.command],
          ].forEach(([k, v]) => {
            const row = el("div", undefined, "vhm-pm-trace-row");
            row.append(el("strong", k + ":"), el("code", String(v)));
            info.append(row);
          });
          openModal("Trace Process — PID " + p.pid, [info], async () => {}, "Close");
        });
        pidTd.append(traceLink);

        if (!isProtected) {
          pidTd.append(document.createTextNode(" "));
          const killLink = el("button", "(Kill)", "vhm-pm-inline-link");
          killLink.type = "button";
          killLink.addEventListener("click", () => {
            openModal("Kill Process — PID " + p.pid, [
              el("p", "Terminate process PID " + p.pid + " owned by " + p.owner + "?", "vhm-muted"),
              el("code", p.command),
              field("force", "Signal", "select", "0", [["0", "SIGTERM (Normal)"], ["1", "SIGKILL (Force)"]]),
            ], async (raw) => {
              await api("/api/whm/processes/" + p.pid + "/kill", { force: raw.force === "1" });
              notify("Process PID " + p.pid + " terminated.");
              await loadProcesses();
            }, "Kill Process");
          });
          pidTd.append(killLink);
        }

        const ownerTd = el("td", p.owner);
        const prioTd = el("td", String(p.priority), "vhm-pm-num-cell");
        const cpuTd = el("td", Number(p.cpu || 0).toFixed(2), "vhm-pm-num-cell");
        const memTd = el("td", Number(p.memory || 0).toFixed(2), "vhm-pm-num-cell");
        const cmdTd = el("td", p.command, "vhm-pm-cmd-cell");

        tr.append(pidTd, ownerTd, prioTd, cpuTd, memTd, cmdTd);
        tbody.append(tr);
      });
    }
    table.append(tbody);
    tblWrap.replaceChildren(table);
  }

  async function loadProcesses() {
    latestData = await api("/api/whm/processes");
    const users = (latestData.users || []).filter((u) => u.toLowerCase() !== "root");
    userSel.replaceChildren();
    if (!users.length) {
      const o = el("option", "—"); o.value = ""; userSel.append(o);
      killUserBtn.disabled = true;
    } else {
      killUserBtn.disabled = false;
      users.forEach((u) => {
        const o = el("option", u); o.value = u; userSel.append(o);
      });
    }
    drawTable();
  }

  refBtn.addEventListener("click", () => action(loadProcesses));
  searchIn.addEventListener("input", () => { searchQ = searchIn.value; drawTable(); });
  await loadProcesses();
}

async function renderEmailDeliverability(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "✉", "vhm-pm-title-ico"), el("h1", "Email Deliverability"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Email / Email Deliverability"));
  const sub = el("p", "Use this interface to reduce the number of emails sent from this server that end up in spam folders (DKIM, SPF, DMARC, and Reverse DNS PTR).", "vhm-term-sub");
  head.append(titleRow, crumb, sub);
  host.append(head);

  const data = await api("/api/whm/email/deliverability");
  let selectedDomain = (data.domains && data.domains[0]) ? data.domains[0].domain : (data.hostname || "server1.madar.local");
  let dkimViewMode = "full";

  const domainBar = el("div", undefined, "vhm-panel vhm-ed-dombar");
  domainBar.append(el("strong", "Select Domain to Manage:"));
  const domSel = el("select"); domSel.className = "vhm-pm-select";
  (data.domains || []).forEach((d) => {
    const o = el("option", d.domain + (d.status === "valid" ? " (✓ VALID)" : " (⚠ PROBLEMS EXIST)"));
    o.value = d.domain;
    if (d.domain === selectedDomain) o.selected = true;
    domSel.append(o);
  });
  const repairAllBtn = el("button", "Repair Suggested Records", "vhm-btn-primary");
  repairAllBtn.type = "button";
  domainBar.append(domSel, repairAllBtn);
  host.append(domainBar);

  const bodyHost = el("div");
  host.append(bodyHost);

  function copyMini(text) {
    const b = el("button", "Copy 📋", "vhm-link-btn");
    b.type = "button";
    b.addEventListener("click", () => {
      if (navigator.clipboard) {
        navigator.clipboard.writeText(text).then(() => {
          b.textContent = "✓ Copied";
          setTimeout(() => { b.textContent = "Copy 📋"; }, 1400);
        });
      }
    });
    return b;
  }

  function kvField(label, value, extraBtns = []) {
    const wrap = el("div", undefined, "vhm-ed-kv");
    const row = el("div", undefined, "vhm-ed-kv-row");
    row.append(el("span", label, "vhm-ed-kv-lbl"));
    const valBox = el("div", value, "vhm-ed-kv-val");
    row.append(valBox);
    const foot = el("div", undefined, "vhm-ed-kv-foot");
    extraBtns.forEach((n) => foot.append(n));
    foot.append(copyMini(value));
    wrap.append(row, foot);
    return wrap;
  }

  async function drawManage(domName) {
    const rec = await api("/api/whm/email/deliverability?domain=" + encodeURIComponent(domName));
    const layout = el("div", undefined, "vhm-ed-layout");
    const main = el("div", undefined, "vhm-ed-main");
    const side = el("aside", undefined, "vhm-ed-side");

    const topSec = el("div", undefined, "vhm-ed-sec");
    topSec.append(
      el("div", "MANAGE THE DOMAIN", "vhm-ed-sec-title"),
      el("div", undefined, "vhm-ed-meta-block")
    );
    topSec.lastChild.append(
      el("strong", "Domain"), el("div", rec.domain, "vhm-ed-meta-val"),
      el("strong", "Mail HELO"), el("div", rec.mail_helo, "vhm-ed-meta-val")
    );
    main.append(topSec);

    // 1. DKIM
    const dkimSec = el("div", undefined, "vhm-ed-sec");
    const dkimHead = el("div", undefined, "vhm-ed-rec-head");
    dkimHead.append(
      el("strong", "DKIM"),
      el("span", rec.dkim.valid ? "✓ VALID" : "⚠ PROBLEMS EXIST", rec.dkim.valid ? "vhm-ed-ok" : "vhm-ed-warn")
    );
    dkimSec.append(
      dkimHead,
      el("p", rec.dkim.valid ? '"DKIM" is properly configured for this domain.' : '"DKIM" is missing or disabled for this domain.', "vhm-ed-desc"),
      el("div", 'Current "DKIM" (TXT) Record', "vhm-ed-sublbl")
    );
    const dkimDisplayVal = dkimViewMode === "split"
      ? (rec.dkim.value.match(/.{1,64}/g) || [rec.dkim.value]).map((c) => '"' + c + '"').join("\n")
      : rec.dkim.value;
    const toggleSplit = el("div", undefined, "vhm-ed-view-toggle");
    const btnFull = el("button", "Full", dkimViewMode === "full" ? "active" : ""); btnFull.type = "button";
    const btnSplit = el("button", "Split", dkimViewMode === "split" ? "active" : ""); btnSplit.type = "button";
    btnFull.addEventListener("click", () => { dkimViewMode = "full"; drawManage(domName); });
    btnSplit.addEventListener("click", () => { dkimViewMode = "split"; drawManage(domName); });
    toggleSplit.append(el("span", "View: "), btnFull, btnSplit);

    const privBtn = el("button", "View The Private Key 🔑", "vhm-link-btn"); privBtn.type = "button";
    privBtn.addEventListener("click", () => {
      const pre = el("pre", rec.dkim.private_key || "(No key)", "vhm-terminal");
      pre.style.maxHeight = "300px";
      pre.style.overflow = "auto";
      openModal("DKIM Private Key — " + rec.domain, [pre], async () => {}, "Close");
    });
    const regenBtn = el("button", "Regenerate Key ↻", "vhm-link-btn"); regenBtn.type = "button";
    regenBtn.addEventListener("click", () => action(async () => {
      await api("/api/whm/email/deliverability", { domain: rec.domain, regenerate_dkim: true }, "PUT");
      notify("New DKIM keypair generated for " + rec.domain + ".");
      await drawManage(domName);
    }));

    dkimSec.append(
      kvField("Name", rec.dkim.name),
      kvField("Value", dkimDisplayVal, [toggleSplit, privBtn, regenBtn])
    );
    main.append(dkimSec);

    // 2. SPF
    const spfSec = el("div", undefined, "vhm-ed-sec");
    const spfHead = el("div", undefined, "vhm-ed-rec-head");
    spfHead.append(
      el("strong", "SPF"),
      el("span", rec.spf.valid ? "✓ VALID" : "⚠ PROBLEMS EXIST", rec.spf.valid ? "vhm-ed-ok" : "vhm-ed-warn")
    );
    const spfCustBtn = el("button", "Customize ✎", "vhm-link-btn"); spfCustBtn.type = "button";
    spfCustBtn.addEventListener("click", () => {
      openModal("Customize SPF Record — " + rec.domain, [
        field("spf_record", "SPF TXT Value", "text", rec.spf.value),
      ], async (raw) => {
        await api("/api/whm/email/deliverability", { domain: rec.domain, spf_record: raw.spf_record.trim() }, "PUT");
        notify("SPF record updated for " + rec.domain + ".");
        await drawManage(domName);
      }, "Install SPF Record");
    });
    spfSec.append(
      spfHead,
      el("p", rec.spf.valid ? '"SPF" is properly configured for this domain.' : '"SPF" record needs repair.', "vhm-ed-desc"),
      el("div", 'Current "SPF" (TXT) Record', "vhm-ed-sublbl"),
      kvField("Name", rec.spf.name),
      kvField("Value", rec.spf.value, [spfCustBtn])
    );
    main.append(spfSec);

    // 3. DMARC
    const dmarcSec = el("div", undefined, "vhm-ed-sec");
    const dmarcHead = el("div", undefined, "vhm-ed-rec-head");
    dmarcHead.append(
      el("strong", "DMARC"),
      el("span", rec.dmarc.valid ? "✓ VALID" : "⚠ PROBLEMS EXIST", rec.dmarc.valid ? "vhm-ed-ok" : "vhm-ed-warn")
    );
    const dmarcCustBtn = el("button", "Customize ✎", "vhm-link-btn"); dmarcCustBtn.type = "button";
    dmarcCustBtn.addEventListener("click", () => {
      openModal("Customize DMARC Record — " + rec.domain, [
        field("dmarc_record", "DMARC TXT Value", "text", rec.dmarc.value),
      ], async (raw) => {
        await api("/api/whm/email/deliverability", { domain: rec.domain, dmarc_record: raw.dmarc_record.trim() }, "PUT");
        notify("DMARC record updated for " + rec.domain + ".");
        await drawManage(domName);
      }, "Install DMARC Record");
    });
    dmarcSec.append(
      dmarcHead,
      el("p", rec.dmarc.valid ? '"DMARC" is properly configured for this domain.' : '"DMARC" record needs repair.', "vhm-ed-desc"),
      el("div", 'Current "DMARC" (TXT) Record', "vhm-ed-sublbl"),
      kvField("Name", rec.dmarc.name),
      kvField("Value", rec.dmarc.value, [dmarcCustBtn])
    );
    main.append(dmarcSec);

    // 4. REVERSE DNS (PTR)
    const ptrSec = el("div", undefined, "vhm-ed-sec");
    const ptrHead = el("div", undefined, "vhm-ed-rec-head");
    ptrHead.append(
      el("strong", "REVERSE DNS (PTR)"),
      el("span", rec.ptr.valid ? "✓ VALID" : "⚠ PROBLEMS EXIST", rec.ptr.valid ? "vhm-ed-ok" : "vhm-ed-warn")
    );
    ptrSec.append(ptrHead);

    const heloNotice = el("div", 'The system uses a Mail HELO of "' + rec.mail_helo + '" when sending mail from the "' + rec.domain + '" domain.', "vhm-ed-bluebox");
    ptrSec.append(heloNotice);

    if (!rec.ptr.valid) {
      const warnBox = el("div", undefined, "vhm-ed-warnbox");
      warnBox.append(
        el("p", 'The system sends "' + rec.domain + '" outgoing email from the "' + rec.server_ip + '" IP address. The PTR value for this IP address should match your server\'s Mail HELO hostname ("' + rec.mail_helo + '").'),
        el("div", 'Suggested "PTR" (PTR) Record', "vhm-ed-sublbl"),
        kvField("Name", rec.ptr.suggested_name),
        kvField("Value", rec.ptr.suggested_value)
      );
      ptrSec.append(warnBox);
    } else {
      ptrSec.append(el("p", 'Reverse DNS (PTR) is valid: ' + rec.ptr.suggested_name + ' → ' + rec.ptr.actual, "vhm-ed-desc"));
    }
    main.append(ptrSec);

    // Right Sidebar
    const wantBox = el("div", undefined, "vhm-ed-sidebox");
    wantBox.append(el("div", "I WANT TO ...", "vhm-ed-side-title"));
    [
      ["🌐 Add an A Entry for Your Hostname", () => openView("dns_zones")],
      ["⚙ Change Hostname / Basic Setup", () => openView("whm_setup")],
      ["✉ Open Mail Queue Manager", () => openView("mail_queue")],
      ["🔍 Open Mail Troubleshooter", () => openView("mail_troubleshooter")],
    ].forEach(([lbl, fn]) => {
      const b = el("button", lbl, "vhm-ed-side-link");
      b.type = "button";
      b.addEventListener("click", fn);
      wantBox.append(b);
    });

    const helpBox = el("div", undefined, "vhm-ed-sidebox");
    helpBox.append(el("div", "NEED HELP?", "vhm-ed-side-title"));
    [
      ["What is DKIM?", "Cryptographically signs outgoing emails so receiving servers verify authenticity."],
      ["What is SPF?", "Lists the authorized IP addresses allowed to send mail on behalf of your domain."],
      ["What is DMARC?", "Tells receiving mail servers how to handle emails that fail SPF or DKIM checks."],
      ["What is PTR?", "Reverse DNS maps your server IP back to its hostname to prevent spam filtering."],
    ].forEach(([q, a]) => {
      const d = el("details", undefined, "vhm-ed-help-item");
      d.append(el("summary", q), el("p", a));
      helpBox.append(d);
    });

    side.append(wantBox, helpBox);
    layout.append(main, side);
    bodyHost.replaceChildren(layout);
  }

  domSel.addEventListener("change", () => { selectedDomain = domSel.value; action(() => drawManage(selectedDomain)); });
  repairAllBtn.addEventListener("click", () => action(async () => {
    await api("/api/whm/email/deliverability", { domain: selectedDomain, repair_all: true }, "PUT");
    notify("Repaired & synchronized DKIM, SPF, and DMARC records for " + selectedDomain + ".");
    await drawManage(selectedDomain);
  }));

  await drawManage(selectedDomain);
}

async function renderMailDeliveryReports(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "📊", "vhm-pm-title-ico"), el("h1", "Mail Delivery Reports"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Email / Mail Delivery Reports"));
  head.append(titleRow, crumb);
  host.append(head);

  const panel = el("div", undefined, "vhm-panel");
  const bar = el("div", undefined, "vhm-toolbar");
  const searchIn = el("input"); searchIn.type = "search"; searchIn.placeholder = "Search sender or recipient..."; searchIn.className = "vhm-filter-input";
  const evSel = el("select"); evSel.className = "vhm-pm-select";
  [["all", "All Events"], ["Accepted", "Accepted"], ["Deferred", "Deferred"], ["Failed", "Failed"]].forEach(([v, l]) => {
    const o = el("option", l); o.value = v; evSel.append(o);
  });
  const testBtn = el("button", "+ Record Test Delivery", "vhm-btn-primary"); testBtn.type = "button";
  const summarySpan = el("span", "", "vhm-muted");
  bar.append(searchIn, evSel, testBtn, summarySpan);
  const tblHost = el("div");
  panel.append(bar, tblHost);
  host.append(panel);

  let items = [];
  function draw() {
    const q = searchIn.value.trim().toLowerCase();
    const ev = evSel.value;
    const list = items.filter((r) => (ev === "all" || r.event === ev) && (!q || (r.sender + " " + r.recipient + " " + r.result).toLowerCase().includes(q)));
    tblHost.replaceChildren(vhmTable(
      ["Event", "From Address", "Sent Time", "Recipient", "Delivery Host", "Result"],
      list.map((r) => [
        el("span", r.event, "vhm-pill" + (r.event === "Failed" ? " err" : "")),
        r.sender, fmtDate(r.created), r.recipient, r.delivery_host, r.result,
      ])
    ));
  }
  async function load() {
    const data = await api("/api/whm/email/reports");
    items = data.items || [];
    const s = data.summary || {};
    summarySpan.textContent = "Total: " + (s.total || 0) + " · Accepted: " + (s.accepted || 0) + " · Deferred: " + (s.deferred || 0) + " · Failed: " + (s.failed || 0);
    draw();
  }
  searchIn.addEventListener("input", draw);
  evSel.addEventListener("change", draw);
  testBtn.addEventListener("click", () => {
    openModal("Record Test Delivery Event", [
      field("sender", "From Address", "email", "noreply@server1.madar.local"),
      field("recipient", "Recipient", "email", "client@example.com"),
      field("event", "Event Type", "select", "Accepted", [["Accepted", "Accepted (250 OK)"], ["Deferred", "Deferred (451)"], ["Failed", "Failed (550)"]]),
    ], async (raw) => {
      await api("/api/whm/email/reports/test", raw);
      notify("Delivery event recorded.");
      await load();
    }, "Record Event");
  });
  await load();
}

async function renderMailTroubleshooter(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "🔍", "vhm-pm-title-ico"), el("h1", "Mail Troubleshooter"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Email / Mail Troubleshooter"));
  const sub = el("p", "Trace how email addressed to any recipient is routed by this server (local mailbox vs remote SMTP delivery).", "vhm-term-sub");
  head.append(titleRow, crumb, sub);
  host.append(head);

  const panel = el("div", undefined, "vhm-panel");
  const form = el("form", undefined, "vhm-inline-row");
  const inp = el("input"); inp.type = "email"; inp.required = true; inp.placeholder = "Enter email address to trace (e.g. user@example.com)"; inp.className = "vhm-bs-input";
  const btn = el("button", "Submit", "vhm-btn-primary"); btn.type = "submit";
  form.append(inp, btn);
  const resHost = el("div");
  resHost.style.marginTop = "16px";
  panel.append(form, resHost);
  host.append(panel);

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      const data = await api("/api/whm/email/troubleshoot", { email: inp.value.trim() });
      resHost.replaceChildren(vhmTable(
        ["Stage", "Status", "Details"],
        (data.steps || []).map((st) => [
          el("strong", st.stage),
          el("span", st.status, "vhm-pill" + (st.status === "unresolved" || st.status === "warn" ? " err" : "")),
          st.detail,
        ])
      ));
    });
  });
}

async function renderTweakSettings(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "⚙", "vhm-pm-title-ico"), el("h1", "Tweak Settings"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  const cfgCrumb = el("button", "Server Configuration", "vhm-link-btn");
  cfgCrumb.type = "button";
  cfgCrumb.addEventListener("click", () => openView("whm_setup"));
  crumb.append(homeCrumb, document.createTextNode(" / "), cfgCrumb, document.createTextNode(" / Tweak Settings"));
  head.append(titleRow, crumb);
  host.append(head);

  const data = await api("/api/whm/tweak-settings");
  const cur = { ...(data.settings || {}) };
  const defs = data.defaults || {};

  const TWEAK_SCHEMA = [
    {
      key: "compression", label: "Compression",
      items: [
        { k: "gzip_level", type: "number", min: 1, max: 9, title: "Gzip compression level", desc: "Nginx gzip compression level (1 = fastest, 9 = smallest).", def: 6 },
        { k: "enable_http2", type: "bool", title: "Enable HTTP/2 on SSL virtual hosts", desc: "Serve HTTPS websites using HTTP/2 multiplexing.", def: true },
        { k: "compress_static_assets", type: "bool", title: "Compress static web assets", desc: "Automatically compress HTML, CSS, JS, and SVG files.", def: true },
        { k: "gzip_panel_output", type: "bool", title: "Use INFORMATION_SCHEMA / gzip compression for Vpanel responses", desc: "Enable HTTP compression for VHM and Vpanel web interfaces.", def: true },
      ],
    },
    {
      key: "vpanel", label: "Vpanel",
      items: [
        { k: "vpanel_display_quotas", type: "bool", title: "Display disk usage & quota bars in Vpanel", desc: "Show real-time disk and resource bars in the Jupiter sidebar.", def: true },
        { k: "vpanel_trash_auto_purge_days", type: "number", min: 0, max: 365, title: "File Manager Trash auto-purge age (days)", desc: "Automatically purge files older than this many days from .trash (0 = never).", def: 30 },
        { k: "vpanel_allow_lang_change", type: "bool", title: "Allow Vpanel users to change interface language", desc: "Permit hosting account users to switch between Arabic and English.", def: true },
        { k: "vpanel_show_disk_warnings", type: "bool", title: "Show disk quota warnings in Vpanel", desc: "Display a warning banner when an account nears its disk quota.", def: true },
        { k: "vpanel_enable_softaculous", type: "bool", title: "Enable Softaculous / App Installer strip in Vpanel", desc: "Show quick application installer cards on the Vpanel Tools home page.", def: true },
      ],
    },
    {
      key: "development", label: "Development",
      items: [
        { k: "dev_api_debug_log", type: "bool", title: "Enable verbose API debug logging", desc: "Log extended request diagnostics for troubleshooting integrations.", def: false },
        { k: "dev_verbose_errors", type: "bool", title: "Display detailed developer error traces", desc: "Include extended technical details in error responses (keep Off in production).", def: false },
        { k: "dev_allow_custom_hooks", type: "bool", title: "Allow custom provisioning hooks", desc: "Permit post-account-creation and post-backup automation hooks.", def: true },
      ],
    },
    {
      key: "display", label: "Display",
      items: [
        { k: "display_default_theme", type: "select", opts: [["jupiter", "jupiter"], ["jupiter-compact", "jupiter-compact"]], title: "Default Vpanel theme", desc: "Theme applied to newly created Vpanel accounts.", def: "jupiter" },
        { k: "display_default_locale", type: "select", opts: [["en", "English (en)"], ["ar", "Arabic (ar)"]], title: "Default panel locale", desc: "Default language for new user sessions.", def: "en" },
        { k: "display_accounts_per_page", type: "number", min: 10, max: 500, title: "Default accounts per page in List Accounts", desc: "Maximum number of account rows shown per page.", def: 30 },
        { k: "display_topbar_load", type: "bool", title: "Display server load averages in VHM top bar", desc: "Show live 1m / 5m / 15m load averages in the header.", def: true },
      ],
    },
    {
      key: "domains", label: "Domains",
      items: [
        { k: "allow_unregistered_domains", type: "bool", title: "Allow unregistered domains", desc: "Allow creation of domains that are not yet registered with a public registrar.", def: false },
        { k: "allow_remote_domains", type: "bool", title: "Allow Remote Domains", desc: "Allow creation of domains pointing to external nameservers.", def: false },
        { k: "allow_reseller_subdomains", type: "bool", title: "Allow Resellers to create subdomains of shared domains", desc: "Permit reseller accounts to provision subdomains under shared domains.", def: true },
        { k: "allow_cross_account_parking", type: "bool", title: "Allow users to park subdomains of the server's hostname", desc: "Permit parking subdomains that match the server hostname.", def: false },
        { k: "prevent_hostname_subdomains", type: "bool", title: "Prevent users from creating subdomains outside their public domain", desc: "Restrict subdomain creation to domains owned by the account.", def: true },
        { k: "enable_proxy_subdomains", type: "bool", title: "Proxy subdomains (vpanel., vhm., webmail.)", desc: "Automatically add proxy subdomain DNS records for new accounts.", def: true },
        { k: "default_dns_ttl", type: "number", min: 60, max: 86400, title: "Default DNS zone TTL (seconds)", desc: "Default TTL for newly created DNS zone records.", def: 14400 },
      ],
    },
    {
      key: "logging", label: "Logging",
      items: [
        { k: "log_style", type: "select", opts: [["combined", "combined"], ["common", "common"]], title: "Web server access log format", desc: "Combined includes referrers and user agents; common logs basic requests.", def: "combined" },
        { k: "log_rotate_mb", type: "number", min: 10, max: 4096, title: "Log rotation size threshold (MB)", desc: "Rotate Nginx and panel logs once they exceed this threshold.", def: 300 },
        { k: "archive_logs_monthly", type: "bool", title: "Archive logs in user home directory at end of each month", desc: "Compress and archive monthly access logs per hosting account.", def: true },
        { k: "audit_retention_days", type: "number", min: 7, max: 730, title: "VHM Audit Log retention (days)", desc: "Number of days to retain administrative audit events.", def: 90 },
      ],
    },
    {
      key: "mail", label: "Mail",
      items: [
        { k: "max_hourly_emails", type: "number", min: 10, max: 50000, title: "Max hourly emails per domain", desc: "Maximum outbound emails any single domain may send per hour.", def: 200 },
        { k: "max_defer_fail_pct", type: "number", min: 0, max: 100, title: "Maximum percentage of failed or deferred messages a domain may send per hour", desc: "Set 0 for Unlimited. Blocks compromised accounts from spamming.", def: 0 },
        { k: "default_catchall_action", type: "select", opts: [["fail", "fail (default)"], ["blackhole", "blackhole"], ["system", "system account"]], title: "Initial default/catch-all forwarder destination", desc: "Default handling for unrouted email addresses on new accounts.", def: "fail" },
        { k: "enable_boxtrapper", type: "bool", title: "Enable BoxTrapper spam trap", desc: "Allow Vpanel users to enable challenge-response spam filtering.", def: true },
        { k: "enable_spamassassin", type: "bool", title: "Enable Apache SpamAssassin™ spam filter", desc: "Enable incoming spam scoring and filtering rules.", def: true },
        { k: "prevent_nobody_mail", type: "bool", title: 'Prevent "nobody" from sending mail', desc: "Block unauthenticated PHP scripts from sending mail as the web user.", def: true },
        { k: "track_email_origin", type: "bool", title: "Track email origin via X-Source email headers", desc: "Insert origin headers to identify scripts sending outbound mail.", def: true },
        { k: "enable_mailing_lists", type: "bool", title: "Enable mailing lists", desc: "Allow hosting accounts to create and manage group mailing lists.", def: true },
        { k: "auto_dkim_spf_new_accounts", type: "bool", title: "Enable DKIM and SPF on newly created accounts", desc: "Automatically configure DKIM & SPF DNS records during account creation.", def: true },
      ],
    },
    {
      key: "notifications", label: "Notifications",
      items: [
        { k: "disk_warn_percent", type: "number", min: 50, max: 99, title: "Account disk usage warning threshold (%)", desc: "Warn account owner when disk usage exceeds this percentage.", def: 80 },
        { k: "disk_critical_percent", type: "number", min: 60, max: 100, title: "Account disk usage critical threshold (%)", desc: "Send critical alert when disk usage reaches this percentage.", def: 95 },
        { k: "bandwidth_warn_percent", type: "number", min: 50, max: 100, title: "Account bandwidth warning threshold (%)", desc: "Alert owner when monthly bandwidth usage exceeds this percentage.", def: 80 },
        { k: "notify_on_create", type: "bool", title: "Send notification when a new account is created", desc: "Email the server contact address upon new account provisioning.", def: true },
        { k: "notify_on_suspend", type: "bool", title: "Send notification when an account is suspended", desc: "Log and alert when an account is suspended or unsuspended.", def: true },
        { k: "notify_on_failed_login", type: "bool", title: "Send notification on brute-force login lockouts", desc: "Alert admin when repeated failed login attempts trigger a lockout.", def: true },
        { k: "cpu_load_alert_threshold", type: "number", min: 1, max: 128, title: "CPU load average alert threshold", desc: "Flag high server load in VHM monitoring when 5-min load exceeds this value.", def: 8 },
      ],
    },
    {
      key: "php", label: "PHP",
      items: [
        { k: "default_php", type: "select", opts: [["8.1", "PHP 8.1"], ["8.2", "PHP 8.2"], ["8.3", "PHP 8.3"], ["8.4", "PHP 8.4"]], title: "Default PHP version for new accounts", desc: "Default PHP-FPM runtime for newly provisioned accounts.", def: "8.3" },
        { k: "php_max_upload_mb", type: "number", min: 2, max: 2048, title: "Vpanel PHP max upload size (MB)", desc: "Applies live to upload_max_filesize in PHP-FPM on Linux.", def: 100 },
        { k: "php_max_post_mb", type: "number", min: 2, max: 2048, title: "Vpanel PHP max POST size (MB)", desc: "Applies live to post_max_size in PHP-FPM on Linux.", def: 105 },
        { k: "php_max_execution_time", type: "number", min: 15, max: 3600, title: "Vpanel PHP max execution time (seconds)", desc: "Applies live to max_execution_time in PHP-FPM.", def: 120 },
        { k: "php_memory_limit_mb", type: "number", min: 64, max: 8192, title: "Vpanel PHP memory limit (MB)", desc: "Applies live to memory_limit in PHP-FPM.", def: 256 },
        { k: "php_display_errors", type: "bool", title: "Display PHP errors globally", desc: "Keep Off in production to prevent leaking file paths.", def: false },
        { k: "php_allow_url_fopen", type: "bool", title: "Enable PHP allow_url_fopen", desc: "Allow PHP scripts to open remote URLs via file functions.", def: true },
      ],
    },
    {
      key: "redirection", label: "Redirection",
      items: [
        { k: "require_ssl", type: "bool", title: "Always redirect to SSL/TLS", desc: "Redirect HTTP panel requests to HTTPS automatically.", def: false },
        { k: "non_ssl_redirect_dest", type: "select", opts: [["origin", "Origin Domain Name"], ["hostname", "Hostname"]], title: "Non-SSL redirect destination", desc: "Destination used when redirecting non-SSL panel requests.", def: "origin" },
        { k: "ssl_redirect_dest", type: "select", opts: [["hostname", "SSL Certificate Name / Hostname"], ["origin", "Origin Domain Name"]], title: "SSL redirect destination", desc: "Destination used when redirecting SSL panel requests.", def: "hostname" },
        { k: "logout_redirect_url", type: "text", title: "Logout redirection URL", desc: "Optional URL to redirect users to after logging out of Vpanel.", def: "" },
      ],
    },
    {
      key: "security", label: "Security",
      items: [
        { k: "cookie_ip_validation", type: "select", opts: [["strict", "strict"], ["loose", "loose (default)"], ["disabled", "disabled"]], title: "Cookie IP validation", desc: "Validate that session cookies come from the same IP range as login.", def: "loose" },
        { k: "blank_referrer_check", type: "bool", title: "Blank referrer safety check", desc: "Block requests with missing HTTP Referer header on sensitive actions.", def: false },
        { k: "referrer_safety_check", type: "bool", title: "Referrer safety check", desc: "Only allow requests whose Referer matches the panel host.", def: true },
        { k: "session_ttl_hours", type: "number", min: 1, max: 168, title: "Session lifetime TTL (hours)", desc: "Hours before an inactive VHM/Vpanel session expires.", def: 8 },
        { k: "max_login_attempts", type: "number", min: 3, max: 50, title: "Brute-force lockout threshold (attempts)", desc: "Failed logins before locking out the client IP.", def: 8 },
        { k: "lockout_minutes", type: "number", min: 1, max: 1440, title: "Brute-force lockout duration (minutes)", desc: "Duration of IP lockout after exceeding failed login attempts.", def: 10 },
        { k: "enforce_admin_2fa", type: "bool", title: "Require Two-Factor Authentication (2FA) for VHM root/admins", desc: "Mandate TOTP authenticator code on VHM logins.", def: false },
        { k: "hide_php_header", type: "bool", title: "Hide PHP X-Powered-By header (expose_php = Off)", desc: "Applies live to PHP-FPM to hide PHP version headers.", def: true },
        { k: "min_password_strength", type: "number", min: 0, max: 100, title: "Minimum required password strength (0–100)", desc: "Minimum password complexity score enforced on account creation.", def: 65 },
        { k: "allow_password_reset", type: "bool", title: "Allow Vpanel users to reset passwords", desc: "Enable self-service password changes inside Vpanel.", def: true },
      ],
    },
    {
      key: "server", label: "Server",
      items: [
        { k: "max_http_body_mb", type: "number", min: 10, max: 2048, title: "Maximum HTTP request body size (MB)", desc: "Maximum upload body size permitted by Nginx virtual hosts.", def: 100 },
        { k: "max_concurrent_jobs", type: "number", min: 1, max: 32, title: "Max concurrent background queue workers", desc: "Maximum asynchronous jobs executed simultaneously.", def: 4 },
        { k: "worker_tick_seconds", type: "number", min: 10, max: 3600, title: "Background scheduler interval (seconds)", desc: "Polling interval for scheduled backups and provisioning jobs.", def: 60 },
        { k: "live_telemetry_enabled", type: "bool", title: "Enable live Linux telemetry polling", desc: "Collect real-time CPU, load, RAM, and disk metrics.", def: true },
        { k: "server_disk_alert_pct", type: "number", min: 50, max: 99, title: "System partition disk alert threshold (%)", desc: "Warn administrator when root filesystem exceeds this usage.", def: 90 },
      ],
    },
    {
      key: "software", label: "Software",
      items: [
        { k: "allow_app_toolkit", type: "bool", title: "Enable WordPress & Laravel App Toolkit", desc: "Allow Vpanel accounts to manage CMS and Laravel deployments.", def: true },
        { k: "auto_update_composer", type: "bool", title: "Keep Composer & CLI tools available globally", desc: "Expose Composer and PHP-CLI for customer web applications.", def: true },
        { k: "allow_app_manager", type: "bool", title: "Enable Node.js / Python / Ruby Application Manager", desc: "Allow accounts to register non-PHP web applications.", def: true },
      ],
    },
    {
      key: "sql", label: "SQL",
      items: [
        { k: "allow_remote_sql", type: "bool", title: "Allow remote MariaDB/MySQL connections", desc: "Permit authorized database users to connect remotely on port 3306.", def: false },
        { k: "sql_slow_query_sec", type: "number", min: 1, max: 120, title: "MariaDB slow query log threshold (seconds)", desc: "Log SQL statements exceeding this execution time.", def: 5 },
        { k: "sql_innodb_file_per_table", type: "bool", title: "Enable InnoDB file-per-table storage", desc: "Store each InnoDB table in its own .ibd file.", def: true },
        { k: "sql_max_user_connections", type: "number", min: 0, max: 500, title: "Max concurrent connections per DB user (0 = Unlimited)", desc: "Limit simultaneous MariaDB connections per tenant user.", def: 0 },
        { k: "sql_prefix_db_names", type: "bool", title: "Require database prefixing", desc: "Prefix newly created database names and users with the account username.", def: true },
      ],
    },
    {
      key: "stats_logs", label: "Stats and Logs",
      items: [
        { k: "stats_awstats", type: "bool", title: "Enable Awstats stats program", desc: "Allow accounts to view Awstats traffic reports.", def: true },
        { k: "stats_webalizer", type: "bool", title: "Enable Webalizer stats program", desc: "Allow accounts to view Webalizer traffic reports.", def: true },
        { k: "stats_analog", type: "bool", title: "Enable Analog Stats program", desc: "Allow accounts to view Analog Stats reports.", def: false },
        { k: "stats_interval_hours", type: "number", min: 1, max: 168, title: "Log processing interval (hours)", desc: "Frequency for updating account traffic and bandwidth statistics.", def: 24 },
        { k: "keep_raw_access_logs", type: "bool", title: "Retain raw access logs per domain", desc: "Allow Vpanel users to download raw Nginx access logs.", def: true },
      ],
    },
    {
      key: "stats_programs", label: "Stats Programs",
      items: [
        { k: "allow_user_stats_choice", type: "bool", title: "Allow users to choose their active stats programs", desc: "Enable Metrics Editor inside Vpanel.", def: true },
        { k: "stats_retention_days", type: "number", min: 7, max: 365, title: "Statistics retention period (days)", desc: "Number of days to keep processed analytics records.", def: 30 },
      ],
    },
    {
      key: "system", label: "System",
      items: [
        { k: "backup_retention_days", type: "number", min: 1, max: 365, title: "Backup archive retention (days)", desc: "Days to keep verified SHA-256 backup archives.", def: 7 },
        { k: "backup_staging_dir", type: "text", title: "Backup staging directory", desc: "Directory used to store temporary backup archives during generation.", def: "/opt/vpanel/state/backups" },
        { k: "backup_compression_level", type: "number", min: 1, max: 9, title: "Backup ZIP compression level (1–9)", desc: "Higher levels save disk space at slightly higher CPU usage.", def: 6 },
        { k: "allow_account_transfers", type: "bool", title: "Allow account backup/restore transfers", desc: "Permit exporting and restoring full account archives.", def: true },
        { k: "backup_suspended_accounts", type: "bool", title: "Include suspended accounts in scheduled backups", desc: "Continue backing up accounts even while suspended.", def: true },
      ],
    },
  ];

  let activeTab = "all";
  const form = el("form");

  // Exact WHM Scrollable Tab Strip with < and > buttons + Find input
  const tabBar = el("div", undefined, "vhm-bs-tabbar vhm-tw-tabbar");
  const navLeft = el("button", "‹", "vhm-tw-scroll-btn"); navLeft.type = "button";
  const tabsScroll = el("div", undefined, "vhm-tw-tabs-scroll");
  const navRight = el("button", "›", "vhm-tw-scroll-btn"); navRight.type = "button";
  navLeft.addEventListener("click", () => { tabsScroll.scrollBy({ left: -240, behavior: "smooth" }); });
  navRight.addEventListener("click", () => { tabsScroll.scrollBy({ left: 240, behavior: "smooth" }); });

  const tabBtns = {};
  [["all", "All"], ...TWEAK_SCHEMA.map((s) => [s.key, s.label])].forEach(([key, lbl]) => {
    const b = el("button", lbl, "vhm-bs-tab" + (activeTab === key ? " active" : ""));
    b.type = "button";
    b.addEventListener("click", () => {
      activeTab = key;
      Object.entries(tabBtns).forEach(([k, btn]) => btn.classList.toggle("active", k === key));
      applyFilter();
    });
    tabBtns[key] = b;
    tabsScroll.append(b);
  });

  const findWrap = el("div", undefined, "vhm-bs-find");
  findWrap.append(el("span", "Find", "vhm-muted"));
  const findIn = el("input");
  findIn.type = "search";
  findIn.placeholder = "Filter settings...";
  findWrap.append(findIn);
  tabBar.append(navLeft, tabsScroll, navRight, findWrap);
  form.append(tabBar);

  const box = el("div", undefined, "vhm-bs-box");
  const rowsMeta = [];

  TWEAK_SCHEMA.forEach((sec) => {
    const hdr = el("div", sec.label, "vhm-bs-sechead");
    box.append(hdr);
    rowsMeta.push({ isHeader: true, sec: sec.key, el: hdr });

    sec.items.forEach((item) => {
      const row = el("div", undefined, "vhm-bs-row vhm-tw-row");
      const left = el("div", undefined, "vhm-bs-desc");
      const titleLine = el("div", undefined, "vhm-tw-titleline");
      titleLine.append(el("span", item.title));
      const helpQ = el("span", "?", "vhm-tw-q");
      helpQ.title = item.desc;
      titleLine.append(helpQ);
      left.append(titleLine, el("p", item.desc, "vhm-tw-desc"));

      const right = el("div", undefined, "vhm-bs-ctrl");
      if (item.type === "bool") {
        const g = el("div", undefined, "vhm-bs-eth");
        [[true, "On"], [false, "Off"]].forEach(([val, lbl]) => {
          const lb = el("label", undefined, "vhm-bs-radio-row");
          const r = el("input");
          r.type = "radio"; r.name = item.k; r.value = val ? "1" : "0";
          r.checked = Boolean(cur[item.k]) === val;
          r.addEventListener("change", () => { cur[item.k] = val; });
          const isDef = item.def === val;
          lb.append(r, document.createTextNode(" " + lbl));
          if (isDef) lb.append(el("em", " default", "vhm-tw-def"));
          g.append(lb);
        });
        right.append(g);
      } else if (item.type === "select") {
        const sel = el("select"); sel.name = item.k; sel.className = "vhm-pm-select";
        item.opts.forEach(([v, l]) => {
          const o = el("option", l); o.value = v; if (String(cur[item.k]) === String(v)) o.selected = true; sel.append(o);
        });
        sel.addEventListener("change", () => { cur[item.k] = sel.value; });
        right.append(sel, el("div", "Default: " + item.def, "vhm-bs-req"));
      } else if (item.type === "text") {
        const inp = el("input");
        inp.type = "text"; inp.name = item.k; inp.className = "vhm-bs-input";
        inp.value = String(cur[item.k] ?? "");
        inp.addEventListener("input", () => { cur[item.k] = inp.value; });
        right.append(inp, el("div", "Default: " + (item.def || "blank"), "vhm-bs-req"));
      } else {
        const inp = el("input");
        inp.type = "number"; inp.name = item.k; inp.className = "vhm-bs-input";
        if (item.min !== undefined) inp.min = String(item.min);
        if (item.max !== undefined) inp.max = String(item.max);
        inp.value = String(cur[item.k] ?? "");
        inp.addEventListener("input", () => { cur[item.k] = Number(inp.value); });
        right.append(inp, el("div", "Default: " + item.def, "vhm-bs-req"));
      }

      row.append(left, right);
      box.append(row);
      rowsMeta.push({
        isHeader: false,
        sec: sec.key,
        search: (sec.label + " " + item.title + " " + item.desc + " " + item.k).toLowerCase(),
        el: row,
      });
    });
  });

  form.append(box);

  const footBar = el("div", undefined, "vhm-toolbar");
  const saveBtn = el("button", "Save", "vhm-btn-primary"); saveBtn.type = "submit";
  const resetBtn = el("button", "Reset to Defaults", "vhm-btn-secondary"); resetBtn.type = "button";
  resetBtn.addEventListener("click", () => action(async () => {
    await api("/api/whm/tweak-settings", { settings: defs }, "PUT");
    notify("Tweak Settings reset to system defaults.");
    await renderMain();
  }));
  footBar.append(saveBtn, resetBtn);
  form.append(footBar);

  function applyFilter() {
    const q = findIn.value.trim().toLowerCase();
    const visibleSec = new Set();
    rowsMeta.forEach((m) => {
      if (m.isHeader) return;
      const show = (activeTab === "all" || activeTab === m.sec) && (!q || m.search.includes(q));
      m.el.style.display = show ? "" : "none";
      if (show) visibleSec.add(m.sec);
    });
    rowsMeta.forEach((m) => {
      if (m.isHeader) m.el.style.display = visibleSec.has(m.sec) ? "" : "none";
    });
  }
  findIn.addEventListener("input", applyFilter);
  applyFilter();

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      const res = await api("/api/whm/tweak-settings", { settings: cur }, "PUT");
      notify("Tweak Settings saved (" + (res.changed ? res.changed.length : 0) + " setting(s) updated).");
    });
  });

  host.append(form);
}

async function renderChangeHostname(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "🌐", "vhm-pm-title-ico"), el("h1", "Change Hostname"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Networking Setup / Change Hostname"));
  head.append(titleRow, crumb);
  host.append(head);

  const data = await api("/api/whm/networking/hostname");
  const curHost = data.hostname || (whmSettings && whmSettings.hostname) || "server1.madar.local";

  const grid = el("div", undefined, "vhm-net-grid");
  const left = el("div", undefined, "vhm-net-col");
  const right = el("div", undefined, "vhm-net-col");

  // 1. Instructions card
  const instCard = el("div", undefined, "vhm-net-card");
  instCard.append(
    el("div", "Instructions", "vhm-net-head gray"),
    el("div",
      'It is important to choose a hostname that you will not be using for any account. Do not choose a potential service subdomain as a hostname (for example, vpanel.example.com or vhm.example.com). You should choose something that will be socially acceptable, as it will appear in all mail headers. Choose a hostname that is 60 characters or fewer. Your hostname must be a FQDN. All valid hostnames should have 2 dots in them. Hostnames should never begin with "www". Hostnames should also not begin with a digit, nor end with a hyphen ("-"). Only use lowercase, Latin-script letters in hostnames.',
      "vhm-net-body"
    )
  );

  // 2. Current Hostname card (soft blue header like WHM)
  const curCard = el("div", undefined, "vhm-net-card");
  const curValEl = el("div", curHost, "vhm-net-body vhm-net-mono");
  curCard.append(el("div", "Current Hostname", "vhm-net-head sky"), curValEl);

  // 3. Change Hostname card (solid WHM blue header)
  const chgCard = el("div", undefined, "vhm-net-card");
  chgCard.append(el("div", "Change Hostname", "vhm-net-head blue"));
  const chgBody = el("form", undefined, "vhm-net-body vhm-net-form");
  const lbl = el("label", "New Hostname:");
  const inp = el("input");
  inp.type = "text"; inp.required = true; inp.maxLength = 60; inp.value = curHost; inp.className = "vhm-bs-input";
  inp.style.maxWidth = "320px";
  const btn = el("button", "Change", "vhm-btn-primary");
  btn.type = "submit";
  btn.style.width = "fit-content";
  chgBody.append(lbl, inp, btn);
  chgCard.append(chgBody);

  chgBody.addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      const res = await api("/api/whm/networking/hostname", { hostname: inp.value.trim() }, "PUT");
      curValEl.textContent = res.hostname;
      if (whmSettings) whmSettings.hostname = res.hostname;
      const metaHost = $("#vhm-meta-host");
      if (metaHost) metaHost.textContent = res.hostname;
      notify("Hostname changed to " + res.hostname + (res.os_applied ? " (applied to Linux OS)." : "."));
    });
  });

  left.append(instCard, curCard, chgCard);

  // Right: Sample Hostnames card
  const sampCard = el("div", undefined, "vhm-net-card");
  sampCard.append(el("div", "Sample Hostnames", "vhm-net-head gray"));
  const ul = el("ul", undefined, "vhm-net-samples");
  ["server1.mywebhosting.com", "node01.cloudhosting.net", "vps1.yourcompany.com"].forEach((s) => ul.append(el("li", s)));
  const sampBody = el("div", undefined, "vhm-net-body");
  sampBody.append(ul);
  sampCard.append(sampBody);
  right.append(sampCard);

  grid.append(left, right);
  host.append(grid);
}

async function renderResolverConfig(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "🔧", "vhm-pm-title-ico"), el("h1", "Resolver Configuration"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn");
  homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Networking Setup / Resolver Configuration"));
  head.append(titleRow, crumb);
  host.append(head);

  const stageHost = el("div");
  host.append(stageHost);

  function renderIntro() {
    const wrap = el("div", undefined, "vhm-res-intro");
    wrap.append(el("p", "This wizard will guide you through setting up your resolver configuration (/etc/resolv.conf)."));
    const proceedBtn = el("button", "Proceed", "vhm-btn-primary");
    proceedBtn.type = "button";
    proceedBtn.addEventListener("click", () => action(renderStep2));
    wrap.append(proceedBtn);
    stageHost.replaceChildren(wrap);
  }

  async function renderStep2() {
    const data = await api("/api/whm/networking/resolvers");
    const list = data.resolvers || ["1.1.1.1", "8.8.8.8", ""];

    const panel = el("div", undefined, "vhm-panel");
    panel.append(
      el("h3", "Step 2: Configure DNS Resolvers (/etc/resolv.conf)"),
      el("p", "Enter up to three IPv4 or IPv6 resolver IP addresses. The primary resolver is required.", "vhm-muted")
    );

    const presets = el("div", undefined, "vhm-toolbar");
    [
      ["Cloudflare (1.1.1.1 / 1.0.0.1)", "1.1.1.1", "1.0.0.1", ""],
      ["Google DNS (8.8.8.8 / 8.8.4.4)", "8.8.8.8", "8.8.4.4", ""],
      ["Quad9 (9.9.9.9 / 149.112.112.112)", "9.9.9.9", "149.112.112.112", ""],
    ].forEach(([lbl, p1, p2, p3]) => {
      const b = el("button", lbl, "vhm-btn-secondary");
      b.type = "button";
      b.addEventListener("click", () => { in1.value = p1; in2.value = p2; in3.value = p3; });
      presets.append(b);
    });

    const form = el("form");
    const g = el("div", undefined, "vhm-form-grid");
    const f1 = field("primary", "Primary Resolver (Required)", "text", list[0] || "1.1.1.1");
    const in1 = f1.querySelector("input"); in1.required = true;
    const f2 = field("secondary", "Secondary Resolver", "text", list[1] || "8.8.8.8");
    const in2 = f2.querySelector("input");
    const f3 = field("tertiary", "Tertiary Resolver (Optional)", "text", list[2] || "");
    const in3 = f3.querySelector("input");
    g.append(f1, f2, f3);

    const actionsBar = el("div", undefined, "vhm-toolbar");
    const contBtn = el("button", "Continue", "vhm-btn-primary"); contBtn.type = "submit";
    const backBtn = el("button", "← Back", "vhm-btn-secondary"); backBtn.type = "button";
    backBtn.addEventListener("click", renderIntro);
    actionsBar.append(contBtn, backBtn);

    form.append(presets, g, actionsBar);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      action(async () => {
        const res = await api("/api/whm/networking/resolvers", {
          primary: in1.value.trim(),
          secondary: in2.value.trim(),
          tertiary: in3.value.trim(),
        }, "PUT");
        notify("Resolver configuration updated.");
        renderStep3(res);
      });
    });

    const curPre = el("pre", data.resolv_conf || "", "vhm-terminal");
    curPre.style.marginTop = "14px";
    panel.append(form, el("h4", "Current /etc/resolv.conf"), curPre);
    stageHost.replaceChildren(panel);
  }

  function renderStep3(res) {
    const box = el("div", undefined, "vhm-summary-ok");
    box.append(
      el("h3", "Resolver Configuration Complete!"),
      el("p", "Resolvers saved: " + (res.resolvers || []).join(", ") + (res.os_applied ? " (written to /etc/resolv.conf)." : " (saved to VHM configuration).")),
      el("p", "Live DNS Resolution Test (google.com): " + (res.dns_test_ok ? "✓ Resolved successfully" : "⚠ Could not resolve externally"))
    );
    const pre = el("pre", res.resolv_conf || "", "vhm-terminal");
    const retBtn = el("button", "← Return to Resolver Configuration", "vhm-btn-secondary");
    retBtn.type = "button";
    retBtn.style.marginTop = "12px";
    retBtn.addEventListener("click", renderIntro);
    box.append(pre, retBtn);
    stageHost.replaceChildren(box);
  }

  renderIntro();
}

async function renderSecurityAdvisor(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "🛡", "vhm-pm-title-ico"), el("h1", "Security Advisor"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn"); homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Security Center / Security Advisor"));
  head.append(titleRow, crumb);
  host.append(head);

  const data = await api("/api/whm/security/advisor");
  const s = data.summary || {};

  const topBar = el("div", undefined, "vhm-panel vhm-sa-summary");
  const badges = el("div", undefined, "vhm-inline-row");
  badges.append(
    el("span", "✓ Passed: " + (s.ok || 0), "vhm-sa-badge ok"),
    el("span", "⚠ Warnings: " + (s.warn || 0), "vhm-sa-badge warn"),
    el("span", "✕ Critical: " + (s.crit || 0), "vhm-sa-badge crit")
  );
  const rescanBtn = el("button", "↻ Scan Again", "vhm-btn-primary"); rescanBtn.type = "button";
  rescanBtn.addEventListener("click", () => action(() => renderMain()));
  topBar.append(badges, rescanBtn);
  host.append(topBar);

  const list = el("div", undefined, "vhm-sa-list");
  (data.checks || []).forEach((c) => {
    const card = el("div", undefined, "vhm-sa-card " + c.severity);
    const left = el("div");
    const ico = c.severity === "ok" ? "✓" : (c.severity === "crit" ? "✕" : "⚠");
    left.append(
      el("strong", ico + "  " + c.title),
      el("p", c.detail)
    );
    const actBtn = el("button", c.action_label || "Configure", "vhm-btn-secondary");
    actBtn.type = "button";
    actBtn.addEventListener("click", () => openView(c.action_view));
    card.append(left, actBtn);
    list.append(card);
  });
  host.append(list);
}

async function renderBruteForce(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "🛡", "vhm-pm-title-ico"), el("h1", "cPHulk Brute Force Protection"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn"); homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Security Center / cPHulk Brute Force Protection"));
  head.append(titleRow, crumb);
  host.append(head);

  let data = await api("/api/whm/security/bruteforce");
  let tab = "config";
  const tabHost = el("div");
  const bodyHost = el("div");
  host.append(tabHost, bodyHost);

  async function reload() {
    data = await api("/api/whm/security/bruteforce");
    draw();
  }

  function draw() {
    tabHost.replaceChildren(vhmSubtabs([
      ["config", "Configuration Settings"],
      ["whitelist", "Whitelist Management (" + (data.whitelist || []).length + ")"],
      ["blacklist", "Blacklist Management (" + (data.blacklist || []).length + ")"],
      ["history", "History Reports (" + (data.failures || []).length + ")"],
    ], tab, (t) => { tab = t; draw(); }));

    const cfg = data.config || {};
    if (tab === "config") {
      const panel = el("div", undefined, "vhm-panel");
      const statusBanner = el("div", undefined, "vhm-dc-banner" + (cfg.enabled ? " on" : ""));
      statusBanner.style.padding = "12px 14px";
      statusBanner.style.marginBottom = "16px";
      statusBanner.append(
        el("strong", "cPHulk Brute Force Protection is currently: " + (cfg.enabled ? "ENABLED" : "DISABLED")),
        (() => {
          const b = el("button", cfg.enabled ? "Disable Protection" : "Enable Protection", cfg.enabled ? "vhm-btn-danger" : "vhm-btn-primary");
          b.type = "button";
          b.addEventListener("click", () => action(async () => {
            await api("/api/whm/security/bruteforce", { ...cfg, enabled: !cfg.enabled }, "PUT");
            notify("Brute Force Protection " + (!cfg.enabled ? "enabled" : "disabled") + ".");
            await reload();
          }));
          return b;
        })()
      );

      const form = el("form");
      const g = el("div", undefined, "vhm-form-grid");
      g.append(
        field("max_ip_failures", "Max Failures per IP Address", "number", String(cfg.max_ip_failures || 8)),
        field("max_account_failures", "Max Failures per Account", "number", String(cfg.max_account_failures || 15)),
        field("lockout_minutes", "IP Lockout Duration (Minutes)", "number", String(cfg.lockout_minutes || 10)),
        field("block_ip_on_brute", "Block IP at Firewall on Brute Force", "select", cfg.block_ip_on_brute ? "1" : "0", [["1", "Yes (Recommended)"], ["0", "No"]])
      );
      const sub = el("button", "Save Settings", "vhm-btn-primary"); sub.type = "submit";
      form.append(g, sub);
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        action(async () => {
          const raw = Object.fromEntries(new FormData(form));
          await api("/api/whm/security/bruteforce", {
            enabled: Boolean(cfg.enabled),
            max_ip_failures: Number(raw.max_ip_failures),
            max_account_failures: Number(raw.max_account_failures),
            lockout_minutes: Number(raw.lockout_minutes),
            block_ip_on_brute: raw.block_ip_on_brute === "1",
          }, "PUT");
          notify("Brute Force configuration saved.");
          await reload();
        });
      });
      panel.append(statusBanner, form);
      bodyHost.replaceChildren(panel);
    } else if (tab === "whitelist" || tab === "blacklist") {
      const items = data[tab] || [];
      const panel = el("div", undefined, "vhm-panel");
      const form = el("form", undefined, "vhm-toolbar");
      const ipIn = el("input"); ipIn.type = "text"; ipIn.required = true; ipIn.placeholder = "IP or CIDR (e.g. 203.0.113.10 or 198.51.100.0/24)"; ipIn.className = "vhm-filter-input";
      const cmtIn = el("input"); cmtIn.type = "text"; cmtIn.placeholder = "Comment (optional)"; cmtIn.className = "vhm-filter-input";
      const addBtn = el("button", "+ Add to " + (tab === "whitelist" ? "Whitelist" : "Blacklist"), "vhm-btn-primary"); addBtn.type = "submit";
      form.append(ipIn, cmtIn, addBtn);
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        action(async () => {
          await api("/api/whm/security/bruteforce/ip", { list_type: tab, cidr: ipIn.value.trim(), comment: cmtIn.value.trim() });
          notify("Added " + ipIn.value.trim() + " to " + tab + ".");
          await reload();
        });
      });
      panel.append(form, vhmTable(
        ["IP / CIDR", "Comment", "Added", "Actions"],
        items.map((it) => {
          const del = el("button", "Delete", "vhm-btn-danger"); del.type = "button";
          del.addEventListener("click", () => action(async () => {
            await api("/api/whm/security/bruteforce/ip/" + it.id, undefined, "DELETE");
            notify("Entry removed.");
            await reload();
          }));
          return [el("strong", it.cidr), it.comment || "—", fmtDate(it.created), del];
        })
      ));
      bodyHost.replaceChildren(panel);
    } else {
      const panel = el("div", undefined, "vhm-panel");
      const bar = el("div", undefined, "vhm-toolbar");
      const flushBtn = el("button", "Flush Active Lockouts", "vhm-btn-danger"); flushBtn.type = "button";
      flushBtn.addEventListener("click", () => action(async () => {
        const res = await api("/api/whm/security/bruteforce/flush", {});
        notify("Cleared " + res.removed + " lockout record(s).");
        await reload();
      }));
      bar.append(flushBtn);
      panel.append(bar, vhmTable(
        ["Address / Bucket", "Failed Attempts", "Locked Until"],
        (data.failures || []).map((f) => [el("strong", f.address), String(f.attempts), fmtDate(f.until_time)])
      ));
      bodyHost.replaceChildren(panel);
    }
  }
  draw();
}

async function renderHostAccess(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "🛡", "vhm-pm-title-ico"), el("h1", "Host Access Control"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn"); homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Security Center / Host Access Control"));
  const sub = el("p", "Allow or deny access to specific server daemons (SSH, VHM, Vpanel, MariaDB, Nginx) by IP address or CIDR block.", "vhm-term-sub");
  head.append(titleRow, crumb, sub);
  host.append(head);

  const data = await api("/api/whm/security/host-access");
  const panel = el("div", undefined, "vhm-panel");
  const form = el("form", undefined, "vhm-toolbar");
  const dSel = el("select"); dSel.className = "vhm-pm-select";
  ["sshd", "vhm", "vpanel", "mariadb", "nginx", "ftpd", "ALL"].forEach((d) => { const o = el("option", d); o.value = d; dSel.append(o); });
  const ipIn = el("input"); ipIn.type = "text"; ipIn.required = true; ipIn.placeholder = "ALL or IP/CIDR (e.g. 203.0.113.0/24)"; ipIn.className = "vhm-filter-input";
  const aSel = el("select"); aSel.className = "vhm-pm-select";
  [["allow", "allow"], ["deny", "deny"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; aSel.append(o); });
  const cIn = el("input"); cIn.type = "text"; cIn.placeholder = "Comment"; cIn.className = "vhm-pm-filter";
  const addBtn = el("button", "+ Save Rule", "vhm-btn-primary"); addBtn.type = "submit";
  form.append(dSel, ipIn, aSel, cIn, addBtn);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      await api("/api/whm/security/host-access", { daemon: dSel.value, access_list: ipIn.value.trim(), action: aSel.value, comment: cIn.value.trim() });
      notify("Host Access rule added.");
      await renderMain();
    });
  });

  panel.append(form, vhmTable(
    ["Daemon", "Access List", "Action", "Comment", "Actions"],
    (data.rules || []).map((r) => {
      const del = el("button", "Delete", "vhm-btn-danger"); del.type = "button";
      del.addEventListener("click", () => action(async () => {
        await api("/api/whm/security/host-access/" + r.id, undefined, "DELETE");
        notify("Rule removed.");
        await renderMain();
      }));
      return [el("strong", r.daemon), r.access_list, el("span", r.action, "vhm-pill" + (r.action === "deny" ? " err" : "")), r.comment || "—", del];
    })
  ));
  host.append(panel);
}

async function renderSshTweak(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "🔑", "vhm-pm-title-ico"), el("h1", "SSH Password Authorization Tweak"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn"); homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Security Center / SSH Password Authorization Tweak"));
  head.append(titleRow, crumb);
  host.append(head);

  const data = await api("/api/whm/security/ssh");
  const cfg = data.config || {};
  const panel = el("div", undefined, "vhm-panel");
  panel.append(
    el("p", "SSH password authentication is currently: " + (cfg.password_auth ? "ENABLED" : "DISABLED") + " (Port " + (cfg.ssh_port || 22) + ").", "vhm-ed-bluebox"),
    el("p", "Warning: Before disabling SSH password authentication, verify that your SSH public key is installed in /root/.ssh/authorized_keys.", "vhm-muted")
  );
  const form = el("form");
  const g = el("div", undefined, "vhm-form-grid");
  g.append(
    field("password_auth", "SSH Password Authentication", "select", cfg.password_auth ? "1" : "0", [["1", "Enabled (Allow Password Login)"], ["0", "Disabled (SSH Key Only)"]]),
    field("permit_root_login", "PermitRootLogin Policy", "select", cfg.permit_root_login || "yes", [["yes", "yes (Allow Password & Key)"], ["prohibit-password", "prohibit-password (Key Only)"], ["no", "no (Disable Root SSH)"]])
  );
  const btn = el("button", "Apply SSH Policy", "vhm-btn-primary"); btn.type = "submit";
  form.append(g, btn);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      const raw = Object.fromEntries(new FormData(form));
      const res = await api("/api/whm/security/ssh", { password_auth: raw.password_auth === "1", permit_root_login: raw.permit_root_login }, "PUT");
      notify("SSH security policy saved" + (res.os_applied ? " and applied to sshd." : "."));
      await renderMain();
    });
  });
  panel.append(form);
  host.append(panel);
}

async function renderPasswordStrength(host) {
  const head = el("div", undefined, "vhm-pm-head");
  const titleRow = el("div", undefined, "vhm-pm-title-row");
  titleRow.append(el("span", "🔒", "vhm-pm-title-ico"), el("h1", "Password Strength Configuration"));
  const crumb = el("div", undefined, "vhm-pm-crumb");
  const homeCrumb = el("button", "Home", "vhm-link-btn"); homeCrumb.type = "button";
  homeCrumb.addEventListener("click", () => openView("home"));
  crumb.append(homeCrumb, document.createTextNode(" / Security Center / Password Strength Configuration"));
  const sub = el("p", "Set minimum required password strength scores (0–100) for all VHM and Vpanel password operations.", "vhm-term-sub");
  head.append(titleRow, crumb, sub);
  host.append(head);

  const data = await api("/api/whm/security/password-strength");
  const policies = { ...(data.policies || {}) };
  const panel = el("div", undefined, "vhm-panel");
  const form = el("form");

  [
    ["default", "Default Required Password Strength"],
    ["create_account", "Create a New Account (VHM)"],
    ["email_accounts", "Email Accounts (Vpanel)"],
    ["ftp_accounts", "FTP Accounts (Vpanel)"],
    ["mysql_users", "MariaDB / MySQL Database Users"],
    ["subusers", "Team Subusers (User Manager)"],
  ].forEach(([key, lbl]) => {
    const row = el("div", undefined, "vhm-ps-row");
    const valBadge = el("strong", String(policies[key] ?? 65) + " / 100");
    const slider = el("input");
    slider.type = "range"; slider.min = "0"; slider.max = "100"; slider.value = String(policies[key] ?? 65);
    slider.addEventListener("input", () => {
      policies[key] = Number(slider.value);
      valBadge.textContent = slider.value + " / 100";
    });
    row.append(el("span", lbl), slider, valBadge);
    form.append(row);
  });

  const btn = el("button", "Save", "vhm-btn-primary"); btn.type = "submit";
  btn.style.marginTop = "14px";
  form.append(btn);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      await api("/api/whm/security/password-strength", { policies }, "PUT");
      notify("Password strength policies saved.");
    });
  });
  panel.append(form);
  host.append(panel);
}

async function renderMain() {
  clearInterval(procRefreshTimer);
  procRefreshTimer = null;
  const host = $("#vhm-content");
  host.replaceChildren();
  if (currentView === "home") renderHome(host);
  else if (currentView === "list_accounts") await renderListAccounts(host);
  else if (currentView === "create_account") await renderCreateAccount(host);
  else if (currentView === "packages") await renderPackages(host);
  else if (currentView === "whm_setup") await renderWhmSetup(host);
  else if (currentView === "tweak_settings") await renderTweakSettings(host);
  else if (currentView === "change_hostname") await renderChangeHostname(host);
  else if (currentView === "resolver_config") await renderResolverConfig(host);
  else if (currentView === "security_advisor") await renderSecurityAdvisor(host);
  else if (currentView === "brute_force") await renderBruteForce(host);
  else if (currentView === "host_access") await renderHostAccess(host);
  else if (currentView === "ssh_tweak") await renderSshTweak(host);
  else if (currentView === "password_strength") await renderPasswordStrength(host);
  else if (currentView === "ip_functions") await renderIpFunctions(host);
  else if (currentView === "dns_cluster") await renderDnsCluster(host);
  else if (currentView === "dns_zones") await renderDnsZones(host);
  else if (currentView === "service_status") await renderServiceStatus(host);
  else if (currentView === "process_manager") await renderProcessManager(host);
  else if (currentView === "mail_queue") await renderMailQueueManager(host);
  else if (currentView === "email_deliverability") await renderEmailDeliverability(host);
  else if (currentView === "mail_reports") await renderMailDeliveryReports(host);
  else if (currentView === "mail_troubleshooter") await renderMailTroubleshooter(host);
  else if (currentView === "terminal") await renderTerminal(host);
  else if (currentView === "resellers") await renderResellers(host);
  else if (currentView === "security_center") await renderSecurityCenter(host);
  else if (currentView === "licenses") await renderLicenses(host);
  else if (currentView === "audit_log") await renderAuditLog(host);
  else if (currentView === "backups") await renderBackups(host);
  else if (currentView === "multiphp") await renderMultiPhp(host);
  else if (currentView === "ssl_hosts") await renderSslHosts(host);
  else if (currentView === "backup_recovery") HostingOperations.mountRecoveryReview(host, {
    request: api, accounts: model.accounts, version: model.version,
  });
  else if (currentView === "jobs") HostingOperations.mountJobs(host, {
    request: api, accounts: model.accounts, version: model.version, allowAll: true,
  });
  else if (currentView === "resources") HostingOperations.mountResources(host, {
    request: api, accounts: model.accounts, version: model.version,
  });
  else renderHome(host);
}

async function refreshAll() {
  model = await api("/api/overview");
  if (model.user.role !== "admin") {
    notify("VHM requires an Administrator account. Opening Vpanel (:8766) instead.", true);
  }
  try {
    const srv = await api("/api/whm/server");
    whmSettings = srv.settings || {};
    whmServices = srv;
  } catch {
    whmSettings = whmSettings || {};
    whmServices = whmServices || { services: [] };
  }
  const tel = (whmServices && whmServices.telemetry) || {};
  $("#vhm-meta-user").textContent = model.user.role === "admin" ? "root (" + model.user.email + ")" : model.user.email;
  $("#vhm-meta-host").textContent = whmSettings.hostname || "server1.madar.local";
  if (tel.os_name) $("#vhm-meta-os").textContent = tel.os_name + " (" + (tel.execution_mode || "local") + ")";
  if (tel.load_avg) $("#vhm-meta-load").textContent = tel.load_avg;
  $("#vhm-footer-ver").textContent = model.version || "0.5.0";
  $("#vhm-login-screen").hidden = true;
  $("#vhm-app").hidden = false;
  renderSidebar();
  await renderMain();
}

function bindGlobalEvents() {
  $("#vhm-home-brand").addEventListener("click", () => openView("home"));
  $("#vhm-bell-btn").addEventListener("click", () => openView("audit_log"));
  $("#vhm-logout-btn").addEventListener("click", () => action(async () => {
    await api("/api/logout", {});
    model = null;
    showLogin();
  }));
  $("#vhm-expand-all").addEventListener("click", () => {
    VHM_CATEGORIES.forEach((c) => expandedCats.add(c.name));
    renderSidebar();
  });
  $("#vhm-collapse-all").addEventListener("click", () => {
    expandedCats.clear();
    renderSidebar();
  });
  $("#vhm-side-search").addEventListener("input", (e) => {
    sideSearch = e.target.value;
    renderSidebar();
  });
  $("#vhm-top-search").addEventListener("input", (e) => {
    topSearch = e.target.value;
    renderSidebar();
    if (currentView === "home") renderMain();
  });
  document.querySelectorAll(".vhm-foot-link[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => openView(btn.dataset.view));
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !e.ctrlKey && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") {
      e.preventDefault();
      $("#vhm-top-search").focus();
    } else if (e.key === "/" && e.ctrlKey) {
      e.preventDefault();
      $("#vhm-side-search").focus();
    }
  });

  // Modal events
  $("#vhm-modal-close").addEventListener("click", () => $("#vhm-modal").close());
  $("#vhm-modal-cancel").addEventListener("click", () => $("#vhm-modal").close());
  $("#vhm-modal-form").addEventListener("submit", (e) => {
    e.preventDefault();
    if (!modalHandler) return;
    const raw = Object.fromEntries(new FormData($("#vhm-modal-form")));
    action(async () => {
      await modalHandler(raw);
      $("#vhm-modal").close();
    });
  });

  // Login & MFA forms
  document.querySelectorAll(".vhm-vpanel-url").forEach((link) => {
    link.href = VPANEL_ORIGIN;
  });
  $("#vhm-login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#vhm-login-error").textContent = "";
    const raw = Object.fromEntries(new FormData(e.target));
    const ident = (raw.username || raw.email || "").trim();
    try {
      const res = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: ident, password: raw.password }),
      });
      const data = await res.json();
      if (!res.ok) {
        $("#vhm-login-error").textContent = data.detail || "Invalid credentials";
        return;
      }
      if (data.mfa_required) {
        mfaToken = data.mfa_token;
        $("#vhm-login-form").hidden = true;
        $("#vhm-mfa-form").hidden = false;
        return;
      }
      await refreshAll();
    } catch (err) {
      $("#vhm-login-error").textContent = err.message || "Login failed";
    }
  });
  $("#vhm-mfa-back").addEventListener("click", () => {
    mfaToken = null;
    $("#vhm-mfa-form").hidden = true;
    $("#vhm-login-form").hidden = false;
  });
  $("#vhm-mfa-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#vhm-mfa-error").textContent = "";
    const raw = Object.fromEntries(new FormData(e.target));
    try {
      const res = await fetch("/api/login/mfa", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mfa_token: mfaToken, code: raw.code }),
      });
      const data = await res.json();
      if (!res.ok) {
        $("#vhm-mfa-error").textContent = data.detail || "Invalid code";
        return;
      }
      await refreshAll();
    } catch (err) {
      $("#vhm-mfa-error").textContent = err.message || "Verification failed";
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindGlobalEvents();
  window.addEventListener("hashchange", () => {
    if (!model) return;
    const next = readHashView();
    if (next !== currentView) openView(next, true);
  });
  currentView = readHashView();
  refreshAll().catch(() => showLogin());
});
