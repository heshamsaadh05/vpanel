"use strict";

let consoleMode = "vpanel";

const hostingNavigation = [
  ["tools", "Tools", "▦", ""],
  ["domains_pro", "Sitejet Builder", "✦", "sitebuilder"],
  ["domains_pro", "WordPress Management", "W", "wordpress"],
  ["metrics_pro", "Site Quality Monitoring", "◔", ""],
  ["software_pro", "Softaculous Apps", "❖", "apps"],
  ["accountinfo", "Account Info", "◉", ""],
  ["jobs", "Jobs & Operations", "☷", ""],
  ["resources", "Resources & Sync", "↻", ""],
  ["security", "Password & Security", "◇", ""],
];

const toolGroups = [
  {
    name: "Email", icon: "✉", tools: [
      ["Email Accounts", "Manage mailboxes and quotas", "email", "mailboxes"],
      ["Forwarders", "Configure email forwarding rules", "email", "forwarders"],
      ["Email Routing", "Control domain mail routing", "email", "deliverability"],
      ["Autoresponders", "Automatic reply messages", "email", "autoresponders"],
      ["Default Address", "Catch-all unrouted email", "email", "deliverability"],
      ["Mailing Lists", "Group mailing lists", "email_pro", "lists"],
      ["Track Delivery", "Review email delivery logs", "email_pro", "delivery"],
      ["Global Email Filters", "Account-level mail rules", "email_pro", "filters"],
      ["Email Filters", "Mailbox-level mail rules", "email_pro", "filters"],
      ["Email Deliverability", "SPF, DKIM, and DMARC status", "email", "deliverability"],
      ["Address Importer", "Import CSV mailboxes/forwarders", "email_pro", "import"],
      ["Spam Filters", "Anti-spam filtering rules", "email", "deliverability"],
      ["Encryption", "Manage PGP public keys", "email_pro", "pgp"],
      ["BoxTrapper", "Challenge-response spam filter", "email_pro", "boxtrapper"],
      ["Calendars and Contacts Configuration", "CalDAV and CardDAV sync", "email_pro", "calendar"],
      ["Email Disk Usage", "Mailbox storage consumption", "email_pro", "disk"],
    ],
  },
  {
    name: "Files", icon: "▤", tools: [
      ["File Manager", "Open full-screen File Manager", "files", ""],
      ["Images", "Preview and manage account images", "files_pro", "images"],
      ["Directory Privacy", "Password-protect directories", "hosting_security", "dirprivacy"],
      ["Disk Usage", "Inspect disk usage and quotas", "metrics", ""],
      ["Web Disk", "Configure WebDAV access", "files_pro", "webdisk"],
      ["FTP Accounts", "Manage FTP access accounts", "software", "ftp"],
      ["Backup", "SHA-256 verified backups", "backups", ""],
      ["Backup Wizard", "Guided backup and safe restore", "backups", ""],
      ["Git™ Version Control", "Manage Git repositories", "files_pro", "git"],
    ],
  },
  {
    name: "Databases", icon: "🗄", tools: [
      ["phpMyAdmin", "Open full-screen phpMyAdmin 5.2.3", "db_studio", ""],
      ["Manage My Databases", "Databases, users, and privileges", "databases", ""],
      ["Database Wizard", "Step-by-step database setup", "databases", "wizard"],
      ["Remote Database Access", "Manage allowed remote hosts", "databases", ""],
    ],
  },
  {
    name: "Domains", icon: "◎", tools: [
      ["WordPress Management", "Manage WordPress sites", "domains_pro", "wordpress"],
      ["Sitejet Builder", "Design and publish site pages", "domains_pro", "sitebuilder"],
      ["Domains", "Manage addon and subdomains", "domains", "zones"],
      ["Redirects", "Configure 301/302 URL redirects", "domains", "redirects"],
      ["Zone Editor", "Manage DNS A, CNAME, MX, TXT records", "domains", "dns"],
      ["Dynamic DNS", "Dynamic IP update URLs", "domains_pro", "ddns"],
    ],
  },
  {
    name: "Metrics", icon: "↗", tools: [
      ["Visitors", "Recent site visits summary", "metrics_pro", ""],
      ["Site Quality Monitoring", "Uptime and readiness status", "metrics_pro", ""],
      ["Errors", "Account error and activity logs", "metrics", ""],
      ["Bandwidth", "Data transfer usage and quotas", "metrics_pro", ""],
      ["Raw Access", "Review access and change logs", "metrics", ""],
      ["Awstats", "Awstats analytics settings", "metrics_pro", ""],
      ["Analog Stats", "Analog Stats analytics settings", "metrics_pro", ""],
      ["Webalizer", "Webalizer analytics settings", "metrics_pro", ""],
      ["Webalizer FTP", "FTP usage reports", "software", "ftp"],
      ["Metrics Editor", "Choose analytics programs", "metrics_pro", ""],
      ["Resource Usage", "Disk, quota, and resource metrics", "metrics", ""],
      ["Jobs & Operations", "Inspect jobs and cancel queued work", "jobs", ""],
      ["Resources & Sync", "Account allocation and desired/observed state", "resources", ""],
    ],
  },
  {
    name: "Security", icon: "◇", tools: [
      ["SSH Access", "Manage SSH public keys", "hosting_security", "ssh"],
      ["IP Blocker", "Block IP addresses and CIDRs", "hosting_security", "ipblock"],
      ["SSL/TLS", "Install and manage SSL certificates", "hosting_security", "ssl"],
      ["Manage API Tokens", "Create scoped API tokens", "hosting_security", "tokens"],
      ["Hotlink Protection", "Prevent external image hotlinking", "security_pro", "hotlink"],
      ["ModSecurity", "Configure WAF rules", "security_pro", "waf"],
      ["Two-Factor Authentication", "TOTP MFA and recovery codes", "security", ""],
      ["SSL/TLS Status", "Inspect SSL certificate status", "hosting_security", "ssl"],
    ],
  },
  {
    name: "Software", icon: "⌘", tools: [
      ["PHP PEAR Packages", "Manage PHP PEAR packages", "software_pro", "packages"],
      ["Perl Modules", "Manage Perl modules", "software_pro", "packages"],
      ["RubyGems", "Manage RubyGems packages", "software_pro", "packages"],
      ["Optimize Website", "Configure Gzip compression", "software", "php"],
      ["Application Manager", "Deploy Node.js, Python, Ruby apps", "software_pro", "apps"],
      ["MultiPHP Manager", "Set account PHP version", "software", "php"],
      ["MultiPHP INI Editor", "Edit PHP ini directives", "software", "php"],
      ["Setup Node.js App", "Configure Node.js application", "software_pro", "apps"],
      ["Setup Python App", "Configure Python application", "software_pro", "apps"],
      ["Setup Ruby App", "Configure Ruby application", "software_pro", "apps"],
    ],
  },
  {
    name: "Advanced", icon: "⚙", tools: [
      ["Cron Jobs", "Schedule recurring commands", "software", "cron"],
      ["Track DNS", "Inspect DNS zone records", "domains", "dns"],
      ["Indexes", "Directory indexing behavior", "software_pro", "indexes"],
      ["Error Pages", "Customize HTTP error pages", "software", "errors"],
      ["Apache Handlers", "Map file extensions to handlers", "software_pro", "handlers"],
      ["MIME Types", "Define custom MIME types", "software_pro", "mime"],
    ],
  },
  {
    name: "Preferences", icon: "☷", tools: [
      ["Account Preferences", "Workspace display preferences", "preferences", ""],
      ["Password & Security", "Security, 2FA, and sessions", "security", ""],
      ["Change Language", "Switch interface language", "preferences", ""],
      ["Contact Information", "Update notification email", "preferences", ""],
      ["User Manager", "Manage subusers and team roles", "subusers", ""],
    ],
  },
];

function chooseConsole() {
  consoleMode = "vpanel";
  go("tools");
}

function openFileManagerTab(acctId = currentAccount) {
  const id = acctId || model?.accounts?.[0]?.id || "";
  const url = "/filemanager" + (id ? "?account=" + encodeURIComponent(id) : "");
  window.open(url, "_blank", "noopener");
}

function openPhpMyAdminTab(acctId = currentAccount) {
  const id = acctId || model?.accounts?.[0]?.id || "";
  const url = "/phpmyadmin" + (id ? "?account=" + encodeURIComponent(id) : "");
  window.open(url, "_blank", "noopener");
}

function selectedHostingAccount() {
  if (!model || !model.accounts) return null;
  if (!currentAccount) {
    const reqAcct = new URLSearchParams(location.search).get("account") || "";
    if (reqAcct && model.accounts.some((a) => a.id === reqAcct)) currentAccount = reqAcct;
  }
  if (!model.accounts.some((a) => a.id === currentAccount)) currentAccount = model.accounts[0]?.id || "";
  return model.accounts.find((a) => a.id === currentAccount) || null;
}

function renderConsoleNavigation() {
  // Always keep Vpanel standalone on port 8766 (VHM runs separately on port 8767).
  const vhmOnlyPages = ["overview", "accounts", "packages", "whm_config", "whm_services", "users", "licenses", "audit"];
  if (vhmOnlyPages.includes(currentPage)) currentPage = "tools";
  consoleMode = "vpanel";
  document.body.dataset.console = "vpanel";

  const brandLink = $(".sidebar .brand");
  if (brandLink) brandLink.href = "#tools";
  $("#console-brand").textContent = "Vpanel";
  $("#page-label").textContent = currentPage === "tools" ? "Tools" : (titles[currentPage] || currentPage);
  $("#page-title").textContent = currentPage === "tools" ? "Tools" : (titles[currentPage] || currentPage);
  $("#page-description").textContent = currentPage === "tools" ? "" : (descriptions[currentPage] || "");
  document.title = "Vpanel — " + (currentPage === "tools" ? "Tools" : (titles[currentPage] || currentPage));

  const nav = $("#console-nav");
  nav.replaceChildren();
  hostingNavigation.forEach(([page, title, icon, subtab]) => {
    const entry = button("", () => {
      if (page === "files") openFileManagerTab(currentAccount);
      else if (page === "db_studio") openPhpMyAdminTab(currentAccount);
      else if (typeof openHostingTool === "function") openHostingTool(page, subtab || "");
      else go(page);
    }, "nav-entry");
    entry.dataset.page = page;
    entry.append(el("span", icon, "menu-symbol"), el("span", title));
    const isSel = currentPage === page && (!subtab || (typeof currentControlTab !== "undefined" && currentControlTab === subtab));
    entry.classList.toggle("selected", isSel);
    nav.append(entry);
  });

  let counter = $("#account-count");
  if (!counter) { counter = el("span"); counter.id = "account-count"; counter.hidden = true; nav.append(counter); }
}

function overview(content) {
  currentPage = "tools";
  tools(content);
}

function toolSvgIcon(title, groupName) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", "18");
  svg.setAttribute("height", "18");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.8");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  let paths = [];
  if (title.includes("Git")) paths = ["M6 3v12", "M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6z", "M6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6z", "M18 9a9 9 0 0 1-9 9"];
  else if (title.includes("Images")) paths = ["M3 5h18v14H3z", "M8.5 10.5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z", "M21 15l-5-5L5 19"];
  else if (title.includes("Backup")) paths = ["M3 12a9 9 0 1 0 3-6.7L3 8", "M3 3v5h5", "M12 7v5l3 2"];
  else if (title.includes("FTP") || title.includes("Web Disk")) paths = ["M4 7h16v10H4z", "M8 17v2h8v-2", "M12 11v3"];
  else if (title.includes("WordPress") || title.includes("Sitejet")) paths = ["M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z", "M7 8l3 9 2-6 2 6 3-9"];
  else if (groupName === "Domains") paths = ["M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z", "M2 12h20", "M12 2a14 14 0 0 1 0 20", "M12 2a14 14 0 0 0 0 20"];
  else if (groupName === "Databases") paths = ["M12 3c4.97 0 9 1.34 9 3s-4.03 3-9 3-9-1.34-9-3 4.03-3 9-3z", "M3 6v6c0 1.66 4.03 3 9 3s9-1.34 9-3V6", "M3 12v6c0 1.66 4.03 3 9 3s9-1.34 9-3v-6"];
  else if (groupName === "Email") paths = ["M4 5h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z", "M22 7l-10 7L2 7"];
  else if (groupName === "Security") paths = ["M12 2l8 4v6c0 5.5-3.8 9.7-8 11-4.2-1.3-8-5.5-8-11V6l8-4z", "M9 12l2 2 4-4"];
  else if (groupName === "Metrics") paths = ["M3 3v18h18", "M7 15l4-4 3 3 5-7"];
  else if (groupName === "Software") paths = ["M4 4h16v6H4z", "M4 14h16v6H4z", "M8 7h.01", "M8 17h.01"];
  else if (groupName === "Advanced") paths = ["M12 2v4", "M12 18v4", "M4.93 4.93l2.83 2.83", "M16.24 16.24l2.83 2.83", "M2 12h4", "M18 12h4", "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"];
  else if (groupName === "Preferences") paths = ["M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2", "M12 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"];
  else paths = ["M3 6a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6z"];
  paths.forEach((d) => {
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", d);
    svg.append(p);
  });
  return svg;
}

function statBarRow(label, valueText, pct) {
  const row = el("div", undefined, "jp-stat-row");
  const top = el("div", undefined, "jp-stat-top");
  top.append(el("span", label), el("b", valueText));
  const bar = el("div", undefined, "jp-stat-bar");
  const fill = el("span", "", "jp-stat-fill" + (pct >= 80 ? " warn" : ""));
  fill.style.width = Math.max(2, Math.min(100, pct)) + "%";
  bar.append(fill);
  row.append(top, bar);
  return row;
}

function jpCopyBtn(getVal) {
  const b = el("button", "Copy", "jp-copy-btn");
  b.type = "button";
  b.title = "Copy to clipboard";
  b.addEventListener("click", () => {
    const val = typeof getVal === "function" ? getVal() : String(getVal || "");
    if (navigator.clipboard && val) {
      navigator.clipboard.writeText(val).then(() => {
        b.textContent = "Copied";
        setTimeout(() => { b.textContent = "Copy"; }, 1400);
      }).catch(() => {});
    }
  });
  return b;
}

function buildJupiterSidebar(account) {
  const aside = el("aside", undefined, "jp-tools-aside");

  // 1. General Information card (full Jupiter parity)
  const gen = el("div", undefined, "jp-side-card");
  gen.append(el("div", "General Information", "jp-side-head"));
  const genBody = el("div", undefined, "jp-side-body");

  if (model.accounts.length > 1) {
    const sw = el("div", undefined, "jp-info-item");
    sw.append(el("span", "Current Account"));
    const sel = el("select");
    model.accounts.forEach((a) => {
      const o = el("option", a.domain + " (" + a.name + ")");
      o.value = a.id;
      if (account && a.id === account.id) o.selected = true;
      sel.append(o);
    });
    sel.addEventListener("change", () => { currentAccount = sel.value; render(); });
    sw.append(sel);
    genBody.append(sw);
  }

  const accUser = account
    ? (account.name || account.domain.split(".")[0]).replace(/[^a-z0-9_.-]/gi, "").toLowerCase()
    : (model.user.username || model.user.email.split("@")[0]);
  const initialIp = (account && account.ip_address) || "—";
  const initialHome = "/home/" + (accUser || "account");

  // Current User
  const userItem = el("div", undefined, "jp-info-item");
  const userVal = el("strong", accUser || "account");
  userVal.dataset.info = "user";
  const userRow = el("div", undefined, "jp-info-val-row");
  userRow.append(userVal, jpCopyBtn(() => userVal.textContent));
  userItem.append(el("span", "Current User"), userRow);
  genBody.append(userItem);

  // Primary Domain + clickable link + SSL status badge
  const domItem = el("div", undefined, "jp-info-item");
  domItem.append(el("span", "Primary Domain"));
  if (account) {
    const domLink = el("a", account.domain + " ↗", "jp-domain-link");
    domLink.href = "http://" + account.domain;
    domLink.target = "_blank";
    domLink.rel = "noopener";
    domItem.append(domLink);
  } else {
    domItem.append(el("strong", "No account"));
  }
  const sslRow = el("div", undefined, "jp-ssl-status");
  sslRow.dataset.info = "ssl-status";
  sslRow.append(el("span", "Checking SSL status…", "jp-ssl-muted"));
  domItem.append(sslRow);
  genBody.append(domItem);

  // Shared IP Address
  const ipItem = el("div", undefined, "jp-info-item");
  const ipVal = el("strong", initialIp);
  ipVal.dataset.info = "ip";
  const ipRow = el("div", undefined, "jp-info-val-row");
  ipRow.append(ipVal, jpCopyBtn(() => ipVal.textContent));
  ipItem.append(el("span", "Shared IP Address"), ipRow);
  genBody.append(ipItem);

  // Home Directory
  const homeItem = el("div", undefined, "jp-info-item");
  const homeVal = el("strong", initialHome);
  homeVal.dataset.info = "home";
  const homeRow = el("div", undefined, "jp-info-val-row");
  homeRow.append(homeVal, jpCopyBtn(() => homeVal.textContent));
  homeItem.append(el("span", "Home Directory"), homeRow);
  genBody.append(homeItem);

  // Last Login IP Address
  const loginIpItem = el("div", undefined, "jp-info-item");
  const loginIpVal = el("strong", "—");
  loginIpVal.dataset.info = "last-login-ip";
  loginIpItem.append(el("span", "Last Login IP Address"), loginIpVal);
  genBody.append(loginIpItem);

  // Theme selector
  const themeItem = el("div", undefined, "jp-info-item");
  themeItem.append(el("span", "Theme"));
  const themeSel = el("select", undefined, "jp-theme-select");
  const savedTheme = localStorage.getItem("vpanel.theme") || "jupiter";
  [["jupiter", "Jupiter"], ["jupiter-compact", "Jupiter Compact"]].forEach(([v, lbl]) => {
    const o = el("option", lbl);
    o.value = v;
    if (v === savedTheme) o.selected = true;
    themeSel.append(o);
  });
  document.body.dataset.theme = savedTheme;
  themeSel.addEventListener("change", () => {
    localStorage.setItem("vpanel.theme", themeSel.value);
    document.body.dataset.theme = themeSel.value;
  });
  themeItem.append(themeSel);
  genBody.append(themeItem);

  const srvBtn = button("Server Information  ›", () => go("accountinfo"), "jp-srv-info-link");
  genBody.append(srvBtn);
  gen.append(genBody);

  // 2. Statistics card (populated live from /api/accounts/{id}/summary)
  const statCard = el("div", undefined, "jp-side-card");
  statCard.append(el("div", "Statistics", "jp-side-head"));
  const statBody = el("div", undefined, "jp-side-body");
  statBody.append(el("p", "Loading account statistics…", "muted"));
  statCard.append(statBody);

  if (account) {
    api("/api/accounts/" + account.id + "/summary").then((s) => {
      const q = s.quota || {};
      const diskMb = Number(((s.home_bytes || 0) / (1024 * 1024)).toFixed(2));
      const diskQuota = Number(q.disk_quota_mb || account.quota_mb || 5120);
      const maxDbs = Number(q.max_databases || 10);
      const maxMail = Number(q.max_mailboxes || 25);
      const maxDom = Number(q.max_domains || 5);
      const userNode = genBody.querySelector('[data-info="user"]');
      const ipNode = genBody.querySelector('[data-info="ip"]');
      const homeNode = genBody.querySelector('[data-info="home"]');
      const lastIpNode = genBody.querySelector('[data-info="last-login-ip"]');
      const sslNode = genBody.querySelector('[data-info="ssl-status"]');
      if (userNode && s.username) userNode.textContent = s.username;
      if (ipNode && s.server_ip) ipNode.textContent = s.server_ip;
      if (homeNode && s.home_dir) homeNode.textContent = s.home_dir;
      if (lastIpNode && s.last_login_ip) lastIpNode.textContent = s.last_login_ip;
      if (sslNode) {
        if (s.ssl_active) {
          sslNode.replaceChildren(
            el("span", "● Active", "jp-ssl-ok"),
            button("Manage SSL", () => { if (typeof openHostingTool === "function") openHostingTool("hosting_security", "ssl"); else go("hosting_security"); }, "jp-ssl-link")
          );
        } else {
          sslNode.replaceChildren(
            el("span", "○ Not Secured", "jp-ssl-warn"),
            button("Issue SSL ›", () => { if (typeof openHostingTool === "function") openHostingTool("hosting_security", "ssl"); else go("hosting_security"); }, "jp-ssl-link")
          );
        }
      }
      statBody.replaceChildren(
        statBarRow("Disk Usage", diskMb + " MB / " + diskQuota + " MB", Math.round((diskMb / Math.max(1, diskQuota)) * 100)),
        statBarRow("Databases", (s.databases_count || 0) + " / " + maxDbs, Math.round(((s.databases_count || 0) / Math.max(1, maxDbs)) * 100)),
        statBarRow("Email Accounts", (s.mail_count || 0) + " / " + maxMail, Math.round(((s.mail_count || 0) / Math.max(1, maxMail)) * 100)),
        statBarRow("Domains", (s.domains_count || 1) + " / " + maxDom, Math.round(((s.domains_count || 1) / Math.max(1, maxDom)) * 100)),
        statBarRow("SSL Certificates", String(s.ssl_count || 0) + " active", s.ssl_count ? 30 : 4),
        statBarRow("PHP Version", "PHP " + (s.php_version || "8.2"), 45),
        statBarRow("Backups", String(s.backup_count || 0) + " archives", s.backup_count ? 25 : 4)
      );
    }).catch(() => {
      statBody.replaceChildren(el("p", "Statistics unavailable.", "muted"));
    });
  }

  aside.append(gen, statCard);
  return aside;
}

function accountSummary() {
  return buildJupiterSidebar(selectedHostingAccount());
}

function tools(content) {
  const account = selectedHostingAccount();
  const layout = el("div", undefined, "jp-tools-layout");
  const mainCol = el("div", undefined, "jp-tools-main");
  const query = ($("#tool-search")?.value || "").trim().toLowerCase();

  for (const group of toolGroups) {
    const matching = group.tools.filter((tool) => (group.name + " " + tool[0] + " " + tool[1]).toLowerCase().includes(query));
    if (!matching.length) continue;

    const section = el("details", undefined, "jp-section");
    section.open = true;
    const summary = el("summary");
    summary.append(
      el("span", group.icon, "jp-sec-ico"),
      el("span", group.name),
      el("span", "⌄", "jp-sec-chev")
    );
    section.append(summary);

    const grid = el("div", undefined, "jp-tool-grid");
    matching.forEach(([title, detail, page, subtab]) => {
      const available = Boolean(page) && (["accountinfo", "security"].includes(page) || Boolean(account));
      const node = button("", () => {
        if (!available) {
          notify("No hosting account found. Create an account in VHM (:8767) first.", true);
          return;
        }
        if (page === "files") openFileManagerTab(account?.id);
        else if (page === "db_studio") openPhpMyAdminTab(account?.id);
        else if (typeof openHostingTool === "function") openHostingTool(page, subtab || "");
        else go(page);
      }, "jp-tool-item");
      node.title = detail;
      const ico = el("span", undefined, "jp-tool-ico");
      ico.append(toolSvgIcon(title, group.name));
      node.append(ico, el("span", title, "jp-tool-label"));
      grid.append(node);
    });
    section.append(grid);
    mainCol.append(section);
  }

  // Softaculous Apps Installer card (matching screenshot bottom section)
  if (!query || "softaculous wordpress joomla prestashop laravel drupal magento opencart phpbb".includes(query)) {
    const soft = el("details", undefined, "jp-section");
    soft.open = true;
    const sum = el("summary");
    sum.append(el("span", "❖", "jp-sec-ico"), el("span", "Softaculous Apps Installer"), el("span", "⌄", "jp-sec-chev"));
    soft.append(sum);
    const body = el("div", undefined, "jp-soft-row");
    body.append(el("div", "Scripts", "jp-soft-title"));
    const appsRow = el("div", undefined, "jp-soft-apps");
    [
      ["WordPress", "W", "wp", "domains_pro", "wordpress"],
      ["Joomla", "J", "jm", "software_pro", "apps"],
      ["PrestaShop", "P", "ps", "software_pro", "apps"],
      ["Laravel", "L", "lv", "software_pro", "apps"],
      ["Drupal", "D", "dr", "software_pro", "apps"],
      ["Magento", "M", "mg", "software_pro", "apps"],
      ["OpenCart", "O", "oc", "software_pro", "apps"],
      ["phpBB", "B", "pb", "software_pro", "apps"],
    ].forEach(([name, ltr, cls, page, subtab]) => {
      const b = button("", () => {
        if (!account) { notify("No hosting account found.", true); return; }
        if (typeof openHostingTool === "function") openHostingTool(page, subtab);
        else go(page);
      }, "jp-soft-app");
      b.append(el("span", ltr, "jp-soft-badge " + cls), el("span", name));
      appsRow.append(b);
    });
    body.append(appsRow);
    soft.append(body);
    mainCol.append(soft);
  }

  if (!mainCol.childElementCount) {
    mainCol.append(empty("No matching tools", "Try another search term."));
  }

  layout.append(mainCol, buildJupiterSidebar(account));
  content.append(layout);
}

function accountinfo(content) {
  const back = button("← Back to Tools", () => go("tools"), "jp-back-tools");
  content.append(back);
  const layout = el("div", undefined, "jp-tools-layout");
  const mainCol = el("div", undefined, "jp-tools-main");
  const account = selectedHostingAccount();
  if (account) {
    const actions = card("Account Quick Actions");
    const body = el("div", undefined, "card-body quick-actions");
    body.append(
      button("File Manager ↗", () => openFileManagerTab(account.id), "secondary"),
      button("phpMyAdmin ↗", () => openPhpMyAdminTab(account.id), "secondary"),
      button("Manage My Databases", () => go("databases"), "secondary"),
      button("Zone Editor (DNS)", () => openHostingTool("domains", "dns"), "secondary"),
      button("Backups", () => go("backups"), "secondary"),
      button("Disk & Metrics", () => go("metrics"), "secondary"),
      button("Jobs & Operations", () => go("jobs"), "secondary"),
      button("Resources & Sync", () => go("resources"), "secondary")
    );
    actions.append(body);
    mainCol.append(actions);
  }
  layout.append(mainCol, buildJupiterSidebar(account));
  content.append(layout);
}

// Keyboard shortcut '/' for Search Tools
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !e.ctrlKey && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") {
    const inp = $("#tool-search");
    if (inp) { e.preventDefault(); inp.focus(); }
  }
});

$("#tool-search").addEventListener("input", () => {
  if (model) {
    if (currentPage !== "tools") go("tools");
    else render();
  }
});
