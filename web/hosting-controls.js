"use strict";

let currentControlTab = "";

function openHostingTool(page, tab = "") {
  currentControlTab = tab;
  go(page);
}

function subtabsBar(tabs, activeTab, onChange) {
  const bar = el("div", undefined, "subtabs");
  tabs.forEach(([id, label]) => {
    const btn = button(label, () => onChange(id), "subtab" + (activeTab === id ? " active" : ""));
    bar.append(btn);
  });
  return bar;
}

function accountRequired(content) {
  if (!model.accounts.length) {
    content.append(empty("لا يوجد حساب استضافة", "أنشئ حساب استضافة أولًا من لوحة VHM ثم عد إلى هذه الأداة."));
    return null;
  }
  if (!model.accounts.some((a) => a.id === currentAccount)) {
    currentAccount = model.accounts[0].id;
  }
  return model.accounts.find((a) => a.id === currentAccount);
}

function formatBytes(bytes) {
  if (bytes < 1024) return bytes + " بايت";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " ك.ب";
  return (bytes / (1024 * 1024)).toFixed(2) + " م.ب";
}

function accountToolbar(extraButtons = []) {
  const bar = el("div", undefined, "toolbar");
  bar.append(accountSelect(), ...extraButtons);
  return bar;
}

function copyButton(label, text) {
  return button(label, () => {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => notify("تم النسخ إلى الحافظة.")).catch(() => notify("انسخ النص يدويًا من الشاشة."));
    } else {
      notify("انسخ النص يدويًا: " + String(text).slice(0, 60));
    }
  }, "secondary");
}

/* 1. Verified Backups + Pre-Restore Safety Snapshot + Schedules (P0-C) */
function verifiedBackups(content) {
  const account = accountRequired(content);
  if (!account) return;
  let statusBanner = null;

  const shell = el("div", undefined, "mmdb-shell");
  shell.dir = "ltr";
  const backRow = el("div", undefined, "toolbar");
  backRow.append(button("← Back to Tools", () => go("tools"), "jp-back-tools"));
  const out = el("div");

  function openRestoreModal(archive) {
    modal(
      "Restore Backup Archive",
      [
        el("p", "A pre-restore safety snapshot will be created automatically. Type the domain (" + account.domain + ") to confirm:", "mmdb-note"),
        field("confirm_domain", "Confirm Domain (" + account.domain + ")"),
        field("mode", "Restore Mode", "select", [["replace", "Full Replace"], ["merge", "Merge with Existing Files"]]),
      ],
      (data) => api("/api/accounts/" + currentAccount + "/backup-archives/" + archive.id + "/restore", data),
      { submitLabel: "Start Safe Restore", successMessage: "Backup restored with pre-restore safety snapshot." }
    );
  }

  async function loadAll() {
    const [archivesRes, scheduleRes, restoresRes, legacyList] = await Promise.all([
      api("/api/accounts/" + currentAccount + "/backup-archives"),
      api("/api/accounts/" + currentAccount + "/backup-schedule"),
      api("/api/accounts/" + currentAccount + "/backup-restores"),
      api("/api/accounts/" + currentAccount + "/backups"),
    ]);

    const bannerNode = statusBanner
      ? el("div", statusBanner.text, "mmdb-status-banner " + (statusBanner.ok ? "ok" : "err"))
      : null;

    // 1. Create Verified Backup Form
    const createForm = el("form", undefined, "mmdb-inline-action");
    const noteIn = el("input", undefined, "mmdb-wide-input");
    noteIn.placeholder = "Backup note (optional, e.g. pre-update)";
    const scopeSel = el("select", undefined, "mmdb-wide-input");
    [["files", "Website Files (public_html)"], ["full", "Full Home Directory"]].forEach(([v, l]) => {
      const o = el("option", l); o.value = v; scopeSel.append(o);
    });
    const createBtn = el("button", "+ Generate Full Backup", "mmdb-btn-primary");
    createBtn.type = "submit";
    createForm.append(noteIn, scopeSel, createBtn);
    createForm.addEventListener("submit", (ev) => {
      ev.preventDefault();
      action(async () => {
        await api("/api/accounts/" + currentAccount + "/backup-archives", { note: noteIn.value.trim(), scope: scopeSel.value });
        statusBanner = { ok: true, text: "SHA-256 verified backup archive created successfully." };
        await loadAll();
      });
    });

    // 2. Archives Table
    const wrap = el("div", undefined, "mmdb-table-wrap");
    const tbl = el("table", undefined, "mmdb-table");
    tbl.innerHTML = "<thead><tr><th>Archive ID</th><th>Files</th><th>Size</th><th>Status</th><th>Created</th><th>Actions</th></tr></thead>";
    const tbody = el("tbody");
    if (!archivesRes.items.length) {
      const tr = el("tr"); const td = el("td", "No verified backups yet. Click '+ Generate Full Backup' above.", "mmdb-empty-cell"); td.colSpan = 6; tr.append(td); tbody.append(tr);
    } else {
      archivesRes.items.forEach((b) => {
        const tr = el("tr");
        const acts = el("div", undefined, "mmdb-actions-cell");
        const verBtn = el("button", "Verify SHA-256", "mmdb-action-link");
        verBtn.type = "button";
        verBtn.addEventListener("click", () => action(async () => {
          await api("/api/accounts/" + currentAccount + "/backup-archives/" + b.id + "/verify", {});
          statusBanner = { ok: true, text: "Archive " + b.id.slice(0, 12) + " passed SHA-256 integrity verification." };
          await loadAll();
        }));
        const resBtn = el("button", "Restore", "mmdb-action-link");
        resBtn.type = "button";
        resBtn.addEventListener("click", () => openRestoreModal(b));
        const dl = el("a", "Download ZIP", "mmdb-action-link");
        dl.href = "/api/accounts/" + currentAccount + "/backup-archives/" + b.id + "/download";
        acts.append(verBtn, resBtn, dl);
        const tdA = el("td"); tdA.append(acts);
        tr.append(el("td", b.id.slice(0, 12)), el("td", String(b.file_count)), el("td", formatBytes(b.archive_bytes)), el("td", b.status), el("td", date(b.created)), tdA);
        tbody.append(tr);
      });
    }
    tbl.append(tbody); wrap.append(tbl);

    // 3. Automated Schedule Form
    const schedForm = el("form", undefined, "mmdb-form-stack");
    const enSel = el("select", undefined, "mmdb-wide-input");
    [["true", "Enabled"], ["false", "Disabled"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; if (String(Boolean(scheduleRes.enabled)) === v) o.selected = true; enSel.append(o); });
    const cadIn = el("input", undefined, "mmdb-wide-input"); cadIn.type = "number"; cadIn.value = String(scheduleRes.cadence_hours || 24);
    const retIn = el("input", undefined, "mmdb-wide-input"); retIn.type = "number"; retIn.value = String(scheduleRes.retain_count || 7);
    const saveSched = el("button", "Save Backup Schedule", "mmdb-btn-primary"); saveSched.type = "submit";
    schedForm.append(
      el("h2", "Automated Backup Schedule & Retention"),
      el("span", "Schedule Status", "mmdb-field-label"), enSel,
      el("span", "Frequency (Hours)", "mmdb-field-label"), cadIn,
      el("span", "Retention Count (Keep Last N Archives)", "mmdb-field-label"), retIn,
      el("div", undefined, "mmdb-btn-row")
    );
    schedForm.lastChild.append(saveSched);
    schedForm.addEventListener("submit", (ev) => {
      ev.preventDefault();
      action(async () => {
        await api("/api/accounts/" + currentAccount + "/backup-schedule", {
          enabled: enSel.value === "true", cadence_hours: Number(cadIn.value || 24), retain_count: Number(retIn.value || 7), scope: "files",
        }, "PUT");
        statusBanner = { ok: true, text: "Backup schedule saved." };
        await loadAll();
      });
    });

    const nodes = [
      ...(bannerNode ? [bannerNode] : []),
      el("h2", "Backup & Backup Wizard — " + account.domain),
      el("p", "Generate SHA-256 verified ZIP archives, verify integrity, download backups, or perform safe restores with automatic pre-restore snapshots.", "mmdb-intro-text"),
      createForm,
      wrap,
      schedForm,
    ];

    if (restoresRes.items.length) {
      const rw = el("div", undefined, "mmdb-table-wrap");
      const rt = el("table", undefined, "mmdb-table");
      rt.innerHTML = "<thead><tr><th>Restore ID</th><th>Backup ID</th><th>Safety Snapshot</th><th>Mode</th><th>Status</th><th>Date</th></tr></thead>";
      const rb = el("tbody");
      restoresRes.items.forEach((r) => {
        const tr = el("tr");
        tr.append(el("td", r.id.slice(0, 10)), el("td", r.backup_id.slice(0, 10)), el("td", (r.pre_restore_backup_id || "-").slice(0, 10)), el("td", r.mode), el("td", r.status), el("td", date(r.created)));
        rb.append(tr);
      });
      rt.append(rb); rw.append(rt);
      nodes.push(el("h2", "Restore History"), rw);
    }

    if (legacyList.length) {
      const lw = el("div", undefined, "mmdb-table-wrap");
      const lt = el("table", undefined, "mmdb-table");
      lt.innerHTML = "<thead><tr><th>Archive ID</th><th>Size</th><th>Download</th></tr></thead>";
      const lb = el("tbody");
      legacyList.forEach((b) => {
        const tr = el("tr");
        const a = el("a", "Download ZIP", "mmdb-action-link");
        a.href = "/api/accounts/" + currentAccount + "/backups/" + b.id;
        const td = el("td"); td.append(a);
        tr.append(el("td", b.id), el("td", formatBytes(b.bytes)), td);
        lb.append(tr);
      });
      lt.append(lb); lw.append(lt);
      nodes.push(el("h2", "Quick ZIP Archives"), lw);
    }

    out.replaceChildren(...nodes);
  }

  shell.append(backRow, out);
  content.append(shell);
  action(loadAll);
}

/* 2. Domains, DNS Records & Redirects */
function domains(content) {
  const account = accountRequired(content);
  if (!account) return;
  let activeTab = ["zones", "dns", "redirects"].includes(currentControlTab) ? currentControlTab : "zones";
  let domSearch = "";
  let dnsSearch = "";
  let dnsTypeFilter = "ALL";
  let showCreateDom = false;
  let statusBanner = null;

  const shell = el("div", undefined, "mmdb-shell");
  shell.dir = "ltr";
  const backRow = el("div", undefined, "toolbar");
  backRow.append(button("← Back to Tools", () => go("tools"), "jp-back-tools"));
  const tabsHost = el("div");
  const viewHost = el("div");

  async function load() {
    const data = await api("/api/accounts/" + currentAccount + "/domains");
    const domainChoices = [[data.primary_domain, data.primary_domain]].concat(data.domains.map((d) => [d.domain, d.domain]));

    function renderTab() {
      tabsHost.replaceChildren(
        subtabsBar(
          [["zones", "Domains"], ["dns", "Zone Editor (DNS)"], ["redirects", "Redirects"]],
          activeTab,
          (t) => { activeTab = t; currentControlTab = t; statusBanner = null; renderTab(); }
        )
      );
      const bannerNode = statusBanner
        ? el("div", statusBanner.text, "mmdb-status-banner " + (statusBanner.ok ? "ok" : "err"))
        : null;

      if (activeTab === "zones") {
        const sec = el("div", undefined, "mmdb-section");
        const topBar = el("div", undefined, "mmdb-inline-action");
        const searchIn = el("input", undefined, "mmdb-wide-input");
        searchIn.style.maxWidth = "320px";
        searchIn.placeholder = "Search domains...";
        searchIn.value = domSearch;
        const createBtn = el("button", showCreateDom ? "Cancel" : "Create A New Domain", "mmdb-btn-primary");
        createBtn.type = "button";
        createBtn.addEventListener("click", () => { showCreateDom = !showCreateDom; renderTab(); });
        topBar.append(searchIn, createBtn);

        const nodes = [
          ...(bannerNode ? [bannerNode] : []),
          el("p", "Create and manage addon domains, subdomains, and document roots for " + data.primary_domain + ".", "mmdb-intro-text"),
          topBar,
        ];

        if (showCreateDom) {
          const form = el("form", undefined, "mmdb-form-stack");
          form.style.background = "#f8fafc";
          form.style.border = "1px solid #e2e8f0";
          form.style.borderRadius = "6px";
          form.style.padding = "16px";
          form.style.marginBottom = "16px";
          const domIn = el("input", undefined, "mmdb-wide-input");
          domIn.placeholder = "example.com or sub." + data.primary_domain;
          domIn.required = true;
          const kindSel = el("select", undefined, "mmdb-wide-input");
          [["addon", "Addon Domain"], ["subdomain", "Subdomain"], ["alias", "Alias (Parked)"]].forEach(([v, l]) => {
            const o = el("option", l); o.value = v; kindSel.append(o);
          });
          const shareLbl = el("label", undefined, "mmdb-priv-item");
          const shareChk = el("input"); shareChk.type = "checkbox"; shareChk.checked = false;
          shareLbl.append(shareChk, el("span", 'Share document root ("/public_html") with "' + data.primary_domain + '".'));
          const docIn = el("input", undefined, "mmdb-wide-input");
          docIn.value = "public_html/site";
          domIn.addEventListener("input", () => {
            if (!shareChk.checked) docIn.value = domIn.value.trim() ? domIn.value.trim() : "public_html/site";
          });
          shareChk.addEventListener("change", () => {
            docIn.value = shareChk.checked ? "public_html" : (domIn.value.trim() || "public_html/site");
            docIn.disabled = shareChk.checked;
          });
          const subBtn = el("button", "Submit", "mmdb-btn-primary");
          subBtn.type = "submit";
          form.append(
            el("h3", "Create A New Domain"),
            el("span", "Domain", "mmdb-field-label"), domIn,
            el("span", "Type", "mmdb-field-label"), kindSel,
            shareLbl,
            el("span", "Document Root (File System Location)", "mmdb-field-label"), docIn,
            el("div", undefined, "mmdb-btn-row")
          );
          form.lastChild.append(subBtn);
          form.addEventListener("submit", (ev) => {
            ev.preventDefault();
            action(async () => {
              await api("/api/accounts/" + currentAccount + "/domains", {
                domain: domIn.value.trim(),
                kind: kindSel.value,
                docroot: shareChk.checked ? "public_html" : (docIn.value.trim() || "public_html"),
              });
              showCreateDom = false;
              statusBanner = { ok: true, text: 'Domain "' + domIn.value.trim() + '" has been created.' };
              await load();
            });
          });
          nodes.push(form);
        }

        const allDoms = [{ id: null, domain: data.primary_domain, kind: "primary", docroot: "public_html", status: "active" }, ...data.domains];
        const tblHost = el("div");
        function drawDomTable() {
          const q = domSearch.trim().toLowerCase();
          const filtered = allDoms.filter((d) => !q || (d.domain + " " + d.docroot + " " + d.kind).toLowerCase().includes(q));
          const wrap = el("div", undefined, "mmdb-table-wrap");
          const tbl = el("table", undefined, "mmdb-table");
          tbl.innerHTML = "<thead><tr><th>Domain</th><th>Document Root</th><th>Type</th><th>Status</th><th>Actions</th></tr></thead>";
          const tbody = el("tbody");
          filtered.forEach((d) => {
            const tr = el("tr");
            const acts = el("div", undefined, "mmdb-actions-cell");
            const dnsBtn = el("button", "Zone Editor", "mmdb-action-link");
            dnsBtn.type = "button";
            dnsBtn.addEventListener("click", () => { activeTab = "dns"; currentControlTab = "dns"; renderTab(); });
            const fmBtn = el("button", "Open Files ↗", "mmdb-action-link");
            fmBtn.type = "button";
            fmBtn.addEventListener("click", () => openFileManagerTab(currentAccount));
            acts.append(dnsBtn, fmBtn);
            if (d.id) {
              const delBtn = el("button", "Remove", "mmdb-action-link danger");
              delBtn.type = "button";
              delBtn.addEventListener("click", () => {
                if (!confirm('Remove domain "' + d.domain + '"?')) return;
                action(async () => {
                  await api("/api/accounts/" + currentAccount + "/domains/" + d.id, undefined, "DELETE");
                  statusBanner = { ok: true, text: 'Domain "' + d.domain + '" removed.' };
                  await load();
                });
              });
              acts.append(delBtn);
            }
            tr.append(
              el("td", d.domain),
              el("td", "/" + d.docroot),
              el("td", d.kind === "primary" ? "Main Domain" : d.kind),
              el("td", d.status),
              (() => { const td = el("td"); td.append(acts); return td; })()
            );
            tbody.append(tr);
          });
          tbl.append(tbody);
          wrap.append(tbl);
          tblHost.replaceChildren(wrap);
        }
        searchIn.addEventListener("input", () => { domSearch = searchIn.value; drawDomTable(); });
        drawDomTable();
        nodes.push(tblHost);
        sec.append(...nodes);
        viewHost.replaceChildren(sec);
      } else if (activeTab === "dns") {
        const sec = el("div", undefined, "mmdb-section");
        const quickBar = el("div", undefined, "toolbar");
        function openDnsModal(presetType) {
          const nameIn = field("name", "Valid zone name (e.g. @ or www)");
          nameIn.querySelector("input").value = presetType === "CNAME" ? "www" : "@";
          const ttlIn = field("ttl", "TTL (Seconds)", "number");
          ttlIn.querySelector("input").value = "3600";
          const typeSel = field("record_type", "Type", "select", [["A", "A"], ["AAAA", "AAAA"], ["CNAME", "CNAME"], ["MX", "MX"], ["TXT", "TXT"], ["NS", "NS"]]);
          if (presetType) typeSel.querySelector("select").value = presetType;
          modal(
            "Add " + (presetType || "DNS") + " Record",
            [field("domain", "Domain", "select", domainChoices), typeSel, nameIn, field("value", "Record Value"), ttlIn],
            (form) => api("/api/accounts/" + currentAccount + "/dns", { ...form, ttl: Number(form.ttl || 3600), priority: 10 }),
            { submitLabel: "Save Record", successMessage: "DNS record saved." }
          );
        }
        [["+ A Record", "A"], ["+ CNAME Record", "CNAME"], ["+ MX Record", "MX"], ["+ TXT Record", "TXT"]].forEach(([lbl, tp]) => {
          const b = el("button", lbl, "mmdb-btn-secondary");
          b.type = "button";
          b.addEventListener("click", () => openDnsModal(tp));
          quickBar.append(b);
        });
        const mailPreset = el("button", "Auto-Add Mail DNS (MX+SPF+DMARC)", "mmdb-btn-primary");
        mailPreset.type = "button";
        mailPreset.addEventListener("click", () => action(async () => {
          const res = await api("/api/accounts/" + currentAccount + "/dns/mail-preset", {});
          statusBanner = { ok: true, text: "Added " + res.added + " mail DNS record(s) on " + res.domain + "." };
          await load();
        }));
        quickBar.append(mailPreset);

        const filterBar = el("div", undefined, "mmdb-inline-action");
        const qIn = el("input", undefined, "mmdb-wide-input");
        qIn.style.maxWidth = "260px";
        qIn.placeholder = "Filter records...";
        qIn.value = dnsSearch;
        filterBar.append(qIn);
        ["ALL", "A", "AAAA", "CNAME", "MX", "TXT", "NS"].forEach((tp) => {
          const fb = el("button", tp, dnsTypeFilter === tp ? "mmdb-btn-primary" : "mmdb-btn-secondary");
          fb.type = "button";
          fb.addEventListener("click", () => { dnsTypeFilter = tp; renderTab(); });
          filterBar.append(fb);
        });

        const tblHost = el("div");
        function drawDns() {
          const q = dnsSearch.trim().toLowerCase();
          const list = data.dns_records.filter((r) => (dnsTypeFilter === "ALL" || r.record_type === dnsTypeFilter) && (!q || (r.domain + " " + r.name + " " + r.value).toLowerCase().includes(q)));
          const wrap = el("div", undefined, "mmdb-table-wrap");
          const tbl = el("table", undefined, "mmdb-table");
          tbl.innerHTML = "<thead><tr><th>Name</th><th>TTL</th><th>Type</th><th>Record</th><th>Actions</th></tr></thead>";
          const tbody = el("tbody");
          if (!list.length) {
            const tr = el("tr"); const td = el("td", "No DNS records match this filter.", "mmdb-empty-cell"); td.colSpan = 5; tr.append(td); tbody.append(tr);
          } else {
            list.forEach((r) => {
              const tr = el("tr");
              const del = el("button", "Delete", "mmdb-action-link danger");
              del.type = "button";
              del.addEventListener("click", () => action(async () => {
                await api("/api/accounts/" + currentAccount + "/dns/" + r.id, undefined, "DELETE");
                statusBanner = { ok: true, text: "DNS record deleted." };
                await load();
              }));
              const tdAct = el("td"); tdAct.append(del);
              tr.append(el("td", r.name + "." + r.domain), el("td", String(r.ttl)), el("td", r.record_type), el("td", r.value), tdAct);
              tbody.append(tr);
            });
          }
          tbl.append(tbody); wrap.append(tbl); tblHost.replaceChildren(wrap);
        }
        qIn.addEventListener("input", () => { dnsSearch = qIn.value; drawDns(); });
        drawDns();

        sec.append(
          ...(bannerNode ? [bannerNode] : []),
          el("h2", "Zone Editor"),
          quickBar,
          filterBar,
          tblHost
        );
        if (data.zone_preview) {
          sec.append(el("h3", "BIND Zone File Preview"), copyButton("Copy Zone File", data.zone_preview), el("pre", data.zone_preview, "code-preview"));
        }
        viewHost.replaceChildren(sec);
      } else {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const typeSel = el("select", undefined, "mmdb-wide-input");
        [["301", "Permanent (301)"], ["302", "Temporary (302)"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; typeSel.append(o); });
        const domSel = el("select", undefined, "mmdb-wide-input");
        domainChoices.forEach(([v, l]) => { const o = el("option", l); o.value = v; domSel.append(o); });
        const pathIn = el("input", undefined, "mmdb-wide-input"); pathIn.value = "/"; pathIn.placeholder = "/old-page";
        const targetIn = el("input", undefined, "mmdb-wide-input"); targetIn.placeholder = "https://example.com/new-page"; targetIn.required = true;
        const addBtn = el("button", "Add", "mmdb-btn-primary"); addBtn.type = "submit";
        form.append(
          el("h2", "Add a Redirect"),
          el("span", "Type", "mmdb-field-label"), typeSel,
          el("span", "https?://(www.)?", "mmdb-field-label"), domSel,
          el("span", "/ Path", "mmdb-field-label"), pathIn,
          el("span", "Redirects to", "mmdb-field-label"), targetIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(addBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/redirects", {
              source_domain: domSel.value,
              source_path: pathIn.value.trim() || "/",
              target_url: targetIn.value.trim(),
              status_code: Number(typeSel.value),
            });
            statusBanner = { ok: true, text: "Redirect added successfully." };
            await load();
          });
        });

        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Domain &amp; Path</th><th>Redirects To</th><th>Type</th><th>Actions</th></tr></thead>";
        const tbody = el("tbody");
        if (!data.redirects.length) {
          const tr = el("tr"); const td = el("td", "No redirects configured.", "mmdb-empty-cell"); td.colSpan = 4; tr.append(td); tbody.append(tr);
        } else {
          data.redirects.forEach((r) => {
            const tr = el("tr");
            const del = el("button", "Delete", "mmdb-action-link danger");
            del.type = "button";
            del.addEventListener("click", () => action(async () => {
              await api("/api/accounts/" + currentAccount + "/redirects/" + r.id, undefined, "DELETE");
              statusBanner = { ok: true, text: "Redirect deleted." };
              await load();
            }));
            const tdA = el("td"); tdA.append(del);
            tr.append(el("td", r.source_domain + r.source_path), el("td", r.target_url), el("td", String(r.status_code)), tdA);
            tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "Current Redirects"), wrap);
        viewHost.replaceChildren(sec);
      }
    }
    renderTab();
  }

  shell.append(backRow, tabsHost, viewHost);
  content.append(shell);
  action(load);
}

/* 3. Manage My Databases (Vpanel Jupiter Style) */
function databases(content) {
  const account = accountRequired(content);
  if (!account) return;

  const SQL_PRIVILEGES = [
    "ALTER", "ALTER ROUTINE", "CREATE", "CREATE ROUTINE",
    "CREATE TEMPORARY TABLES", "CREATE VIEW", "DELETE", "DROP",
    "EVENT", "EXECUTE", "INDEX", "INSERT",
    "LOCK TABLES", "REFERENCES", "SELECT", "SHOW VIEW",
    "TRIGGER", "UPDATE",
  ];

  function scorePassword(pw) {
    if (!pw) return { score: 0, label: "Very Weak (0/100)", cls: "weak" };
    let score = Math.min(45, pw.length * 3);
    if (/[a-z]/.test(pw)) score += 12;
    if (/[A-Z]/.test(pw)) score += 14;
    if (/[0-9]/.test(pw)) score += 14;
    if (/[^a-zA-Z0-9]/.test(pw)) score += 15;
    score = Math.min(100, score);
    if (score < 35) return { score, label: `Very Weak (${score}/100)`, cls: "weak" };
    if (score < 60) return { score, label: `Weak (${score}/100)`, cls: "weak" };
    if (score < 80) return { score, label: `Fair (${score}/100)`, cls: "fair" };
    if (score < 92) return { score, label: `Strong (${score}/100)`, cls: "strong" };
    return { score, label: `Very Strong (${score}/100)`, cls: "very-strong" };
  }

  function generateStrongPassword() {
    const sets = [
      "abcdefghijkmnopqrstuvwxyz",
      "ABCDEFGHJKLMNPQRSTUVWXYZ",
      "23456789",
      "!@#$%^&*-_=+",
    ];
    const all = sets.join("");
    const buf = new Uint32Array(16);
    crypto.getRandomValues(buf);
    const chars = [];
    sets.forEach((s, i) => chars.push(s[buf[i] % s.length]));
    for (let i = sets.length; i < 16; i += 1) {
      chars.push(all[buf[i] % all.length]);
    }
    for (let i = chars.length - 1; i > 0; i -= 1) {
      const j = buf[i] % (i + 1);
      [chars[i], chars[j]] = [chars[j], chars[i]];
    }
    return chars.join("");
  }

  function withPrefix(prefix, raw) {
    const clean = (raw || "").trim().toLowerCase();
    if (!clean) return "";
    return clean.startsWith(prefix) ? clean : prefix + clean;
  }

  function renderIconSvg(kind) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    let paths = [];
    if (kind === "rename") paths = ["M12 20h9", "M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"];
    else if (kind === "trash") paths = ["M3 6h18", "M8 6V4h8v2", "M6 6l1 14h10l1-14"];
    else if (kind === "key") paths = ["M21 2l-2 2m-7.6 7.6a5.5 5.5 0 1 1-7.8 7.8 5.5 5.5 0 0 1 7.8-7.8zm0 0L15.5 7.5m0 0 3 3L22 7l-3-3"];
    paths.forEach((d) => {
      const p = document.createElementNS(ns, "path");
      p.setAttribute("d", d);
      svg.append(p);
    });
    return svg;
  }

  function actionLink(iconKind, text, onClick, danger = false) {
    const btn = el("button", undefined, "mmdb-action-link" + (danger ? " danger" : ""));
    btn.type = "button";
    if (iconKind) btn.append(renderIconSvg(iconKind));
    btn.append(el("span", text));
    btn.addEventListener("click", onClick);
    return btn;
  }

  const state = {
    mode: currentControlTab === "wizard" ? "wizard" : "manage",
    wizardStep: 1,
    wizardDb: null,
    wizardUser: null,
    wizardPrivs: "ALL PRIVILEGES",
    searchInput: "",
    searchActive: "",
    pageSize: 10,
    page: 1,
    modifyBanner: null,
  };

  const manageModeBtn = button("Manage My Databases", () => {
    state.mode = "manage";
    currentControlTab = "";
    load();
  }, "subtab");
  const wizardModeBtn = button("Database Wizard", () => {
    state.mode = "wizard";
    state.wizardStep = 1;
    state.wizardDb = null;
    state.wizardUser = null;
    currentControlTab = "wizard";
    load();
  }, "subtab");
  const studioBtn = button("phpMyAdmin ↗", () => (typeof openPhpMyAdminTab === "function" ? openPhpMyAdminTab(currentAccount) : window.open("/phpmyadmin?account=" + encodeURIComponent(currentAccount), "_blank", "noopener")), "secondary");
  const headerActions = el("div", undefined, "row-actions");
  headerActions.append(manageModeBtn, wizardModeBtn, studioBtn);

  const panel = card(
    state.mode === "wizard" ? "Database Wizard — معالج قواعد البيانات" : "Manage My Databases — إدارة قواعد البيانات",
    "إنشاء وإدارة قواعد بيانات MySQL/MariaDB والمستخدمين وفحص وإصلاح الجداول والصلاحيات.",
    headerActions
  );
  const body = el("div", undefined, "card-body");
  const out = el("div", undefined, "mmdb-shell");
  out.dir = "ltr";

  async function load() {
    manageModeBtn.className = "subtab" + (state.mode === "manage" ? " active" : "");
    wizardModeBtn.className = "subtab" + (state.mode === "wizard" ? " active" : "");
    const titleEl = panel.querySelector(".card-header h2");
    if (titleEl) {
      titleEl.textContent = state.mode === "wizard"
        ? "Database Wizard — معالج قواعد البيانات"
        : "Manage My Databases — إدارة قواعد البيانات";
    }

    const data = await api("/api/accounts/" + currentAccount + "/databases");
    const prefix = data.prefix || "db_";
    const databasesList = data.databases || [];
    const usersList = data.users || [];
    const grantsList = data.grants || [];

    function buildPrivilegesPicker(initialPrivString) {
      const selected = new Set();
      const rawUpper = (initialPrivString || "ALL PRIVILEGES").toUpperCase();
      if (rawUpper === "ALL PRIVILEGES") {
        SQL_PRIVILEGES.forEach((p) => selected.add(p));
      } else if (rawUpper === "READ ONLY") {
        ["SELECT", "SHOW VIEW"].forEach((p) => selected.add(p));
      } else if (rawUpper === "READ WRITE") {
        ["SELECT", "INSERT", "UPDATE", "DELETE"].forEach((p) => selected.add(p));
      } else {
        rawUpper.split(",").map((s) => s.trim()).forEach((p) => {
          if (SQL_PRIVILEGES.includes(p)) selected.add(p);
        });
      }

      const pickerWrap = el("div", undefined, "mmdb-priv-picker");
      const allRow = el("label", undefined, "mmdb-priv-all");
      const allCb = el("input");
      allCb.type = "checkbox";
      allCb.checked = selected.size === SQL_PRIVILEGES.length;
      allRow.append(allCb, el("strong", "ALL PRIVILEGES"));

      const grid = el("div", undefined, "mmdb-priv-grid");
      const itemCheckboxes = [];
      SQL_PRIVILEGES.forEach((priv) => {
        const lbl = el("label", undefined, "mmdb-priv-item");
        const cb = el("input");
        cb.type = "checkbox";
        cb.checked = selected.has(priv);
        cb.addEventListener("change", () => {
          if (cb.checked) selected.add(priv);
          else selected.delete(priv);
          allCb.checked = selected.size === SQL_PRIVILEGES.length;
        });
        itemCheckboxes.push([priv, cb]);
        lbl.append(cb, el("span", priv));
        grid.append(lbl);
      });

      allCb.addEventListener("change", () => {
        itemCheckboxes.forEach(([priv, cb]) => {
          cb.checked = allCb.checked;
          if (allCb.checked) selected.add(priv);
          else selected.delete(priv);
        });
      });

      pickerWrap.append(allRow, grid);
      return {
        node: pickerWrap,
        value: () =>
          selected.size === SQL_PRIVILEGES.length
            ? "ALL PRIVILEGES"
            : Array.from(selected).join(", "),
      };
    }

    function openPrivilegesModal(dbObj, userObj, currentPrivString) {
      const wrap = el("div", undefined, "mmdb-priv-wrap");
      wrap.dir = "ltr";
      const meta = el("div", undefined, "mmdb-priv-meta");
      meta.append(
        el("div", `User: ${userObj.db_user}@${userObj.host}`),
        el("div", `Database: ${dbObj.db_name}`)
      );
      const picker = buildPrivilegesPicker(currentPrivString);
      wrap.append(meta, picker.node);
      modal(
        "Manage User Privileges",
        [wrap],
        async () => {
          const privValue = picker.value();
          if (!privValue) throw new Error("اختر صلاحية واحدة على الأقل.");
          await api("/api/accounts/" + currentAccount + "/db-grants", {
            db_id: dbObj.id,
            user_id: userObj.id,
            privileges: privValue,
          });
          await load();
        },
        { submitLabel: "Make Changes", successMessage: "تم حفظ صلاحيات المستخدم بنجاح." }
      );
    }

    function openRenameDbModal(dbObj) {
      const wrap = el("div");
      wrap.dir = "ltr";
      const lbl = el("label", "New Database Name");
      const inp = el("input");
      inp.value = dbObj.db_name;
      inp.required = true;
      lbl.append(inp);
      wrap.append(lbl);
      modal(
        "Rename Database",
        [wrap],
        async () => {
          await api("/api/accounts/" + currentAccount + "/databases/" + dbObj.id + "/rename", {
            new_name: inp.value.trim().toLowerCase(),
          });
          await load();
        },
        { submitLabel: "Proceed", successMessage: "تم تغيير اسم قاعدة البيانات." }
      );
    }

    function openChangePasswordModal(userObj) {
      const wrap = el("div");
      wrap.dir = "ltr";
      const lbl1 = el("label", "Password");
      const pw1 = el("input");
      pw1.type = "password";
      pw1.required = true;
      pw1.minLength = 8;
      lbl1.append(pw1);

      const lbl2 = el("label", "Password (Again)");
      const pw2 = el("input");
      pw2.type = "password";
      pw2.required = true;
      pw2.minLength = 8;
      lbl2.append(pw2);

      const genBtn = button("Password Generator", () => {
        const pw = generateStrongPassword();
        pw1.type = "text";
        pw2.type = "text";
        pw1.value = pw;
        pw2.value = pw;
      }, "secondary");

      wrap.append(lbl1, lbl2, genBtn);
      modal(
        `Change Password: ${userObj.db_user}`,
        [wrap],
        async () => {
          if (pw1.value !== pw2.value) throw new Error("كلمتا المرور غير متطابقتين.");
          await api("/api/accounts/" + currentAccount + "/db-users/" + userObj.id + "/password", {
            password: pw1.value,
          });
          await load();
        },
        { submitLabel: "Change Password", successMessage: "تم تحديث كلمة مرور مستخدم قاعدة البيانات." }
      );
    }

    function openRenameUserModal(userObj) {
      const wrap = el("div");
      wrap.dir = "ltr";
      const lbl = el("label", "New Username");
      const inp = el("input");
      inp.value = userObj.db_user;
      inp.required = true;
      lbl.append(inp);
      wrap.append(lbl);
      modal(
        "Rename Database User",
        [wrap],
        async () => {
          await api("/api/accounts/" + currentAccount + "/db-users/" + userObj.id + "/rename", {
            new_user: inp.value.trim().toLowerCase(),
          });
          await load();
        },
        { submitLabel: "Proceed", successMessage: "تم تغيير اسم المستخدم." }
      );
    }

    function render() {
      const topAnchor = el("div");
      topAnchor.id = "mmdb-top-anchor";

      const intro = el("div", undefined, "mmdb-intro-row");
      const introText = el(
        "p",
        "Manage large amounts of information over the web easily. Databases are necessary to run many web-based applications, such as bulletin boards, content management systems, and online shopping carts.",
        "mmdb-intro-text"
      );
      const jumpDown = el("button", "↓ Jump to Database Users", "mmdb-jump-link");
      jumpDown.type = "button";
      jumpDown.addEventListener("click", () => {
        const elUsers = document.getElementById("mmdb-users-anchor");
        if (elUsers) elUsers.scrollIntoView({ behavior: "smooth", block: "start" });
      });
      intro.append(introText, jumpDown);

      // Section 1: Create New Database
      const secCreateDb = el("section", undefined, "mmdb-section");
      secCreateDb.append(el("h2", "Create New Database"));
      const createDbForm = el("form", undefined, "mmdb-form-stack");
      const newDbLbl = el("label", "New Database:", "mmdb-field-label");
      const dbPrefixGroup = el("div", undefined, "mmdb-prefix-group");
      const dbPrefixAddon = el("span", prefix, "mmdb-prefix-addon");
      const dbSuffixInput = el("input");
      dbSuffixInput.type = "text";
      dbSuffixInput.placeholder = "database_name";
      dbSuffixInput.required = true;
      dbPrefixGroup.append(dbPrefixAddon, dbSuffixInput);
      const createDbBtn = button("Create Database", undefined, "mmdb-btn-primary");
      createDbBtn.type = "submit";
      createDbForm.append(newDbLbl, dbPrefixGroup, el("div", undefined, "mmdb-btn-row"));
      createDbForm.lastChild.append(createDbBtn);
      createDbForm.addEventListener("submit", (ev) => {
        ev.preventDefault();
        action(async () => {
          const fullName = withPrefix(prefix, dbSuffixInput.value);
          await api("/api/accounts/" + currentAccount + "/databases", { db_name: fullName });
          notify(`Created database "${fullName}".`);
          await load();
        });
      });
      secCreateDb.append(createDbForm);

      // Section 2: Modify Databases
      const secModifyDb = el("section", undefined, "mmdb-section");
      secModifyDb.append(el("h2", "Modify Databases"));

      if (state.modifyBanner) {
        const banner = el("div", undefined, "mmdb-status-banner " + (state.modifyBanner.ok ? "ok" : "err"));
        const bText = el("div", `${state.modifyBanner.title}: ${state.modifyBanner.detail}`);
        const bClose = button("×", () => {
          state.modifyBanner = null;
          render();
        }, "subtle");
        banner.append(bText, bClose);
        secModifyDb.append(banner);
      }

      const checkRowLbl = el("label", "Check Database", "mmdb-field-label");
      const checkRow = el("div", undefined, "mmdb-inline-action");
      const checkSel = el("select");
      const repairRowLbl = el("label", "Repair Database", "mmdb-field-label");
      const repairRow = el("div", undefined, "mmdb-inline-action");
      const repairSel = el("select");

      if (!databasesList.length) {
        [checkSel, repairSel].forEach((sel) => {
          const opt = el("option", "No databases available");
          opt.value = "";
          sel.append(opt);
          sel.disabled = true;
        });
      } else {
        databasesList.forEach((d) => {
          const o1 = el("option", d.db_name);
          o1.value = d.id;
          const o2 = el("option", d.db_name);
          o2.value = d.id;
          checkSel.append(o1);
          repairSel.append(o2);
        });
      }

      const checkBtn = button("Check Database", () => {
        if (!checkSel.value) return;
        action(async () => {
          const res = await api("/api/accounts/" + currentAccount + "/databases/" + checkSel.value + "/check", {});
          state.modifyBanner = {
            ok: res.ok,
            title: `Check Database (${res.db_name})`,
            detail: `${res.status} — ${(res.details || []).join("; ")}`,
          };
          render();
        });
      }, "mmdb-btn-primary");
      checkBtn.disabled = !databasesList.length;

      const repairBtn = button("Repair Database", () => {
        if (!repairSel.value) return;
        action(async () => {
          const res = await api("/api/accounts/" + currentAccount + "/databases/" + repairSel.value + "/repair", {});
          state.modifyBanner = {
            ok: res.ok,
            title: `Repair Database (${res.db_name})`,
            detail: `${res.status} — ${(res.details || []).join("; ")}`,
          };
          render();
        });
      }, "mmdb-btn-primary");
      repairBtn.disabled = !databasesList.length;

      checkRow.append(checkSel, checkBtn);
      repairRow.append(repairSel, repairBtn);
      secModifyDb.append(checkRowLbl, checkRow, repairRowLbl, repairRow);

      // Section 3: Current Databases
      const secCurrentDb = el("section", undefined, "mmdb-section");
      secCurrentDb.append(el("h2", "Current Databases"));

      const searchForm = el("form", undefined, "mmdb-search-row");
      const searchBox = el("input");
      searchBox.type = "search";
      searchBox.placeholder = "Search";
      searchBox.value = state.searchInput;
      searchBox.addEventListener("input", () => {
        state.searchInput = searchBox.value;
        if (!searchBox.value && state.searchActive) {
          state.searchActive = "";
          state.page = 1;
          render();
        }
      });
      const goSearchBtn = button("Go", undefined, "mmdb-btn-primary");
      goSearchBtn.type = "submit";
      searchForm.append(searchBox, goSearchBtn);
      searchForm.addEventListener("submit", (ev) => {
        ev.preventDefault();
        state.searchActive = state.searchInput.trim().toLowerCase();
        state.page = 1;
        render();
      });
      secCurrentDb.append(searchForm);

      const filteredDbs = databasesList.filter((d) =>
        !state.searchActive || d.db_name.toLowerCase().includes(state.searchActive)
      );
      const perPage = state.pageSize === "All" ? Math.max(1, filteredDbs.length) : Number(state.pageSize);
      const totalPages = Math.max(1, Math.ceil(filteredDbs.length / perPage));
      if (state.page > totalPages) state.page = totalPages;
      const startIdx = (state.page - 1) * perPage;
      const visibleDbs = filteredDbs.slice(startIdx, startIdx + perPage);

      const dbTableWrap = el("div", undefined, "mmdb-table-wrap");
      const dbTable = el("table", undefined, "mmdb-table");
      const dbHead = el("thead");
      const dbHeadRow = el("tr");
      ["Database", "Size", "Privileged Users", "Actions"].forEach((col) => {
        dbHeadRow.append(el("th", col));
      });
      dbHead.append(dbHeadRow);
      const dbBody = el("tbody");

      if (!visibleDbs.length) {
        const emptyRow = el("tr");
        const td = el("td", state.searchActive ? "No databases match your search." : "No databases created yet.");
        td.colSpan = 4;
        td.className = "mmdb-empty-cell";
        emptyRow.append(td);
        dbBody.append(emptyRow);
      } else {
        visibleDbs.forEach((d) => {
          const tr = el("tr");
          tr.append(
            el("td", d.db_name, "mono"),
            el("td", d.size_label || "0 KB")
          );

          const privTd = el("td", undefined, "mmdb-priv-cell");
          const dbGrants = grantsList.filter((g) => g.db_id === d.id);
          if (!dbGrants.length) {
            privTd.append(el("span", "—", "mmdb-muted"));
          } else {
            dbGrants.forEach((g) => {
              const chip = el("span", undefined, "mmdb-priv-chip");
              const uObj = usersList.find((u) => u.id === g.user_id) || { id: g.user_id, db_user: g.db_user, host: g.host };
              const userLink = el("button", g.db_user, "mmdb-link-btn");
              userLink.type = "button";
              userLink.title = `Privileges: ${g.privileges}`;
              userLink.addEventListener("click", () => openPrivilegesModal(d, uObj, g.privileges));

              const revokeBtn = el("button", undefined, "mmdb-trash-mini");
              revokeBtn.type = "button";
              revokeBtn.title = `Revoke ${g.db_user} from ${d.db_name}`;
              revokeBtn.append(renderIconSvg("trash"));
              revokeBtn.addEventListener("click", () => {
                action(async () => {
                  await api(`/api/accounts/${currentAccount}/db-grants/${d.id}/${g.user_id}`, undefined, "DELETE");
                  notify(`Revoked ${g.db_user} from ${d.db_name}.`);
                  await load();
                });
              });

              chip.append(userLink, revokeBtn);
              privTd.append(chip);
            });
          }
          tr.append(privTd);

          const actTd = el("td", undefined, "mmdb-actions-cell");
          actTd.append(
            actionLink("rename", "Rename", () => openRenameDbModal(d)),
            actionLink("trash", "Delete", () => {
              const confirmMsg = el("p", `Are you sure you want to permanently delete the database "${d.db_name}"?`);
              modal(
                "Delete Database",
                [confirmMsg],
                async () => {
                  await api("/api/accounts/" + currentAccount + "/databases/" + d.id, undefined, "DELETE");
                  await load();
                },
                { submitLabel: "Delete Database", successMessage: "تم حذف قاعدة البيانات." }
              );
            }, true)
          );
          tr.append(actTd);
          dbBody.append(tr);
        });
      }
      dbTable.append(dbHead, dbBody);
      dbTableWrap.append(dbTable);
      secCurrentDb.append(dbTableWrap);

      const pager = el("div", undefined, "mmdb-pager");
      const sizeLbl = el("span", "Page Size");
      const sizeSel = el("select");
      ["10", "25", "50", "All"].forEach((optVal) => {
        const opt = el("option", optVal);
        opt.value = optVal;
        if (String(state.pageSize) === optVal) opt.selected = true;
        sizeSel.append(opt);
      });
      sizeSel.addEventListener("change", () => {
        state.pageSize = sizeSel.value === "All" ? "All" : Number(sizeSel.value);
        state.page = 1;
        render();
      });

      const navBtns = el("div", undefined, "mmdb-pager-btns");
      const firstB = button("<<", () => { state.page = 1; render(); }, "mmdb-page-btn");
      const prevB = button("<", () => { state.page = Math.max(1, state.page - 1); render(); }, "mmdb-page-btn");
      const nextB = button(">", () => { state.page = Math.min(totalPages, state.page + 1); render(); }, "mmdb-page-btn");
      const lastB = button(">>", () => { state.page = totalPages; render(); }, "mmdb-page-btn");
      firstB.disabled = state.page <= 1;
      prevB.disabled = state.page <= 1;
      nextB.disabled = state.page >= totalPages;
      lastB.disabled = state.page >= totalPages;
      navBtns.append(firstB, prevB, nextB, lastB);
      pager.append(sizeLbl, sizeSel, navBtns);
      secCurrentDb.append(pager);

      const jumpUpRow = el("div", undefined, "mmdb-jump-row");
      const jumpUp = el("button", "↑ Jump to Databases", "mmdb-jump-link");
      jumpUp.type = "button";
      jumpUp.addEventListener("click", () => {
        const elTop = document.getElementById("mmdb-top-anchor");
        if (elTop) elTop.scrollIntoView({ behavior: "smooth", block: "start" });
      });
      jumpUpRow.append(jumpUp);
      secCurrentDb.append(jumpUpRow);

      // Heading: Database Users
      const usersHeading = el("h1", "Database Users", "mmdb-major-heading");
      usersHeading.id = "mmdb-users-anchor";

      // Section 4: Add New User
      const secAddUser = el("section", undefined, "mmdb-section");
      secAddUser.append(el("h2", "Add New User"));
      const userForm = el("form", undefined, "mmdb-form-stack");

      const unameLbl = el("label", "Username", "mmdb-field-label");
      const uPrefixGroup = el("div", undefined, "mmdb-prefix-group");
      const uPrefixAddon = el("span", prefix, "mmdb-prefix-addon");
      const uSuffixInput = el("input");
      uSuffixInput.type = "text";
      uSuffixInput.placeholder = "db_user";
      uSuffixInput.required = true;
      uPrefixGroup.append(uPrefixAddon, uSuffixInput);

      const pwLbl1 = el("label", "Password", "mmdb-field-label");
      const pwInput1 = el("input", undefined, "mmdb-wide-input");
      pwInput1.type = "password";
      pwInput1.required = true;
      pwInput1.minLength = 8;

      const pwLbl2 = el("label", "Password (Again)", "mmdb-field-label");
      const pwInput2 = el("input", undefined, "mmdb-wide-input");
      pwInput2.type = "password";
      pwInput2.required = true;
      pwInput2.minLength = 8;

      const strengthLbl = el("label", "Strength", "mmdb-field-label");
      const strengthRow = el("div", undefined, "mmdb-strength-row");
      const strengthTrack = el("div", undefined, "mmdb-strength-track");
      const strengthFill = el("div", undefined, "mmdb-strength-fill weak");
      const strengthText = el("span", "Very Weak (0/100)", "mmdb-strength-text");
      strengthTrack.append(strengthFill, strengthText);

      const genPwBtn = button("Password Generator", () => {
        const pw = generateStrongPassword();
        pwInput1.type = "text";
        pwInput2.type = "text";
        pwInput1.value = pw;
        pwInput2.value = pw;
        updateStrength();
        notify("تم توليد كلمة مرور قوية في الحقلين.");
      }, "mmdb-btn-secondary");
      genPwBtn.type = "button";
      strengthRow.append(strengthTrack, genPwBtn);

      function updateStrength() {
        const st = scorePassword(pwInput1.value);
        strengthFill.style.width = st.score + "%";
        strengthFill.className = "mmdb-strength-fill " + st.cls;
        strengthText.textContent = st.label;
      }
      pwInput1.addEventListener("input", updateStrength);

      const hostLbl = el("label", "Allowed Host (Optional)", "mmdb-field-label");
      const hostInput = el("input", undefined, "mmdb-wide-input");
      hostInput.type = "text";
      hostInput.value = "localhost";
      hostInput.placeholder = "localhost, %, or IPv4";

      const createUserBtn = button("Create User", undefined, "mmdb-btn-primary");
      createUserBtn.type = "submit";
      const createUserRow = el("div", undefined, "mmdb-btn-row");
      createUserRow.append(createUserBtn);

      userForm.append(
        unameLbl, uPrefixGroup,
        pwLbl1, pwInput1,
        pwLbl2, pwInput2,
        strengthLbl, strengthRow,
        hostLbl, hostInput,
        createUserRow
      );
      userForm.addEventListener("submit", (ev) => {
        ev.preventDefault();
        action(async () => {
          if (pwInput1.value !== pwInput2.value) {
            throw new Error("كلمتا المرور غير متطابقتين.");
          }
          const fullUser = withPrefix(prefix, uSuffixInput.value);
          await api("/api/accounts/" + currentAccount + "/db-users", {
            db_user: fullUser,
            password: pwInput1.value,
            host: hostInput.value.trim() || "localhost",
          });
          notify(`Created database user "${fullUser}".`);
          await load();
        });
      });
      secAddUser.append(userForm);

      // Section 5: Add User To Database
      const secAssign = el("section", undefined, "mmdb-section");
      secAssign.append(el("h2", "Add User To Database"));
      const assignForm = el("form", undefined, "mmdb-form-stack");
      const assignUserLbl = el("label", "User", "mmdb-field-label");
      const assignUserSel = el("select", undefined, "mmdb-wide-input");
      const assignDbLbl = el("label", "Database", "mmdb-field-label");
      const assignDbSel = el("select", undefined, "mmdb-wide-input");

      if (!usersList.length) {
        const opt = el("option", "No database users available");
        opt.value = "";
        assignUserSel.append(opt);
        assignUserSel.disabled = true;
      } else {
        usersList.forEach((u) => {
          const opt = el("option", u.db_user + (u.host && u.host !== "localhost" ? `@${u.host}` : ""));
          opt.value = u.id;
          assignUserSel.append(opt);
        });
      }

      if (!databasesList.length) {
        const opt = el("option", "No databases available");
        opt.value = "";
        assignDbSel.append(opt);
        assignDbSel.disabled = true;
      } else {
        databasesList.forEach((d) => {
          const opt = el("option", d.db_name);
          opt.value = d.id;
          assignDbSel.append(opt);
        });
      }

      const addAssignBtn = button("Add", undefined, "mmdb-btn-primary");
      addAssignBtn.type = "submit";
      addAssignBtn.disabled = !usersList.length || !databasesList.length;
      const addAssignRow = el("div", undefined, "mmdb-btn-row");
      addAssignRow.append(addAssignBtn);

      assignForm.append(assignUserLbl, assignUserSel, assignDbLbl, assignDbSel, addAssignRow);
      assignForm.addEventListener("submit", (ev) => {
        ev.preventDefault();
        const dbObj = databasesList.find((d) => d.id === assignDbSel.value);
        const userObj = usersList.find((u) => u.id === assignUserSel.value);
        if (!dbObj || !userObj) return;
        const existingGrant = grantsList.find((g) => g.db_id === dbObj.id && g.user_id === userObj.id);
        openPrivilegesModal(dbObj, userObj, existingGrant ? existingGrant.privileges : "ALL PRIVILEGES");
      });
      secAssign.append(assignForm);

      // Section 6: Current Users
      const secCurrentUsers = el("section", undefined, "mmdb-section");
      secCurrentUsers.append(el("h2", "Current Users"));
      const usersTableWrap = el("div", undefined, "mmdb-table-wrap");
      const usersTable = el("table", undefined, "mmdb-table");
      const uHead = el("thead");
      const uHeadRow = el("tr");
      uHeadRow.append(el("th", "Users"), el("th", "Actions"));
      uHead.append(uHeadRow);
      const uBody = el("tbody");

      if (!usersList.length) {
        const tr = el("tr");
        const td = el("td", "No database users created yet.");
        td.colSpan = 2;
        td.className = "mmdb-empty-cell";
        tr.append(td);
        uBody.append(tr);
      } else {
        usersList.forEach((u) => {
          const tr = el("tr");
          const nameCell = el("td", undefined, "mono");
          nameCell.append(el("span", u.db_user));
          if (u.host && u.host !== "localhost") {
            nameCell.append(el("small", " @" + u.host, "mmdb-muted"));
          }
          const actCell = el("td", undefined, "mmdb-actions-cell");
          actCell.append(
            actionLink("key", "Change Password", () => openChangePasswordModal(u)),
            actionLink("rename", "Rename", () => openRenameUserModal(u)),
            actionLink("trash", "Delete", () => {
              const confirmMsg = el("p", `Are you sure you want to delete the database user "${u.db_user}"?`);
              modal(
                "Delete Database User",
                [confirmMsg],
                async () => {
                  await api("/api/accounts/" + currentAccount + "/db-users/" + u.id, undefined, "DELETE");
                  await load();
                },
                { submitLabel: "Delete User", successMessage: "تم حذف مستخدم قاعدة البيانات." }
              );
            }, true)
          );
          tr.append(nameCell, actCell);
          uBody.append(tr);
        });
      }
      usersTable.append(uHead, uBody);
      usersTableWrap.append(usersTable);
      secCurrentUsers.append(usersTableWrap);

      function renderWizard() {
        const intro = el(
          "p",
          "Databases allow you to store lots of information in an easily-accessible way. Many web applications, including some bulletin boards and content management systems, require databases. To use a database, you'll need to create it. Only users that have privileges to access a database can read from or write to that database.",
          "mmdb-intro-text"
        );

        const stepper = el("div", undefined, "dbwiz-stepper");
        [
          [1, "Step 1: Create A Database"],
          [2, "Step 2: Create Database Users"],
          [3, "Step 3: Add user to database"],
          [4, "Step 4: Complete the task"],
        ].forEach(([num, label]) => {
          const item = el("span", label, "dbwiz-step" + (state.wizardStep === num ? " active" : state.wizardStep > num ? " done" : ""));
          stepper.append(item);
        });

        const nodes = [intro, stepper];

        if (state.wizardStep === 1) {
          const sec = el("section", undefined, "mmdb-section");
          sec.append(el("h2", "Step 1: Create A Database"));
          const form = el("form", undefined, "mmdb-form-stack");
          const lbl = el("label", "New Database:", "mmdb-field-label");
          const group = el("div", undefined, "mmdb-prefix-group");
          const addon = el("span", prefix, "mmdb-prefix-addon");
          const inp = el("input");
          inp.type = "text";
          inp.maxLength = Math.max(8, 48 - prefix.length);
          inp.required = true;
          group.append(addon, inp);

          const note = el("p", "Note: 54 characters max.", "mmdb-note");
          const btnRow = el("div", undefined, "mmdb-btn-row");
          const nextBtn = button("Next Step", undefined, "mmdb-btn-primary");
          nextBtn.type = "submit";
          btnRow.append(nextBtn);

          form.append(lbl, group, note, btnRow);
          form.addEventListener("submit", (ev) => {
            ev.preventDefault();
            action(async () => {
              const fullName = withPrefix(prefix, inp.value);
              const created = await api("/api/accounts/" + currentAccount + "/databases", { db_name: fullName });
              state.wizardDb = created;
              state.wizardStep = 2;
              await load();
            });
          });
          sec.append(form);
          nodes.push(sec);
        } else if (state.wizardStep === 2 && state.wizardDb) {
          const okBanner = el("div", undefined, "mmdb-status-banner ok");
          okBanner.append(el("div", `You have created a MySQL database named "${state.wizardDb.db_name}".`));
          nodes.push(okBanner);

          const sec = el("section", undefined, "mmdb-section");
          sec.append(el("h2", "Step 2: Create Database Users"));
          const form = el("form", undefined, "mmdb-form-stack");

          const uLbl = el("label", "Username:", "mmdb-field-label");
          const uGroup = el("div", undefined, "mmdb-prefix-group");
          const uAddon = el("span", prefix, "mmdb-prefix-addon");
          const uInp = el("input");
          uInp.type = "text";
          uInp.maxLength = Math.max(8, 48 - prefix.length);
          uInp.required = true;
          uGroup.append(uAddon, uInp);
          const uNote = el("p", "Note: 54 characters max.", "mmdb-note");

          const pLbl1 = el("label", "Password:", "mmdb-field-label");
          const pInp1 = el("input", undefined, "mmdb-wide-input");
          pInp1.type = "password";
          pInp1.required = true;
          pInp1.minLength = 8;

          const pLbl2 = el("label", "Password (Again):", "mmdb-field-label");
          const pInp2 = el("input", undefined, "mmdb-wide-input");
          pInp2.type = "password";
          pInp2.required = true;
          pInp2.minLength = 8;

          const sLbl = el("label", "Strength", "mmdb-field-label");
          const sRow = el("div", undefined, "mmdb-strength-row");
          const sTrack = el("div", undefined, "mmdb-strength-track");
          const sFill = el("div", undefined, "mmdb-strength-fill weak");
          const sTxt = el("span", "Very Weak (0/100)", "mmdb-strength-text");
          sTrack.append(sFill, sTxt);

          const updateWizStrength = () => {
            const st = scorePassword(pInp1.value);
            sFill.style.width = st.score + "%";
            sFill.className = "mmdb-strength-fill " + st.cls;
            sTxt.textContent = st.label;
          };
          pInp1.addEventListener("input", updateWizStrength);

          const genBtn = button("Password Generator", () => {
            const pw = generateStrongPassword();
            pInp1.type = "text";
            pInp2.type = "text";
            pInp1.value = pw;
            pInp2.value = pw;
            updateWizStrength();
            notify("تم توليد كلمة مرور قوية في الحقلين.");
          }, "mmdb-btn-secondary");
          genBtn.type = "button";
          sRow.append(sTrack, genBtn);

          const btnRow = el("div", undefined, "mmdb-btn-row row-actions");
          const createBtn = button("Create User", undefined, "mmdb-btn-primary");
          createBtn.type = "submit";
          btnRow.append(createBtn);

          if (usersList.length) {
            const existingSel = el("select");
            usersList.forEach((u) => {
              const opt = el("option", u.db_user);
              opt.value = u.id;
              existingSel.append(opt);
            });
            const useExistingBtn = button("Use Existing User →", () => {
              const found = usersList.find((u) => u.id === existingSel.value);
              if (!found) return;
              state.wizardUser = found;
              state.wizardStep = 3;
              renderWizard();
            }, "mmdb-btn-secondary");
            useExistingBtn.type = "button";
            btnRow.append(existingSel, useExistingBtn);
          }

          form.append(uLbl, uGroup, uNote, pLbl1, pInp1, pLbl2, pInp2, sLbl, sRow, btnRow);
          form.addEventListener("submit", (ev) => {
            ev.preventDefault();
            action(async () => {
              if (pInp1.value !== pInp2.value) throw new Error("كلمتا المرور غير متطابقتين.");
              const fullUser = withPrefix(prefix, uInp.value);
              const created = await api("/api/accounts/" + currentAccount + "/db-users", {
                db_user: fullUser,
                password: pInp1.value,
                host: "localhost",
              });
              state.wizardUser = created;
              state.wizardStep = 3;
              await load();
            });
          });
          sec.append(form);
          nodes.push(sec);
        } else if (state.wizardStep === 3 && state.wizardDb && state.wizardUser) {
          const okBanner = el("div", undefined, "mmdb-status-banner ok");
          okBanner.append(el("div", `You have created a MySQL user named "${state.wizardUser.db_user}".`));
          nodes.push(okBanner);

          const sec = el("section", undefined, "mmdb-section");
          sec.append(el("h2", "Step 3: Add user to the database."));
          const meta = el("div", undefined, "mmdb-priv-meta");
          meta.append(
            el("div", `User: ${state.wizardUser.db_user}`),
            el("div", `Database: ${state.wizardDb.db_name}`)
          );
          const picker = buildPrivilegesPicker("ALL PRIVILEGES");
          const btnRow = el("div", undefined, "mmdb-btn-row");
          const finishBtn = button("Next Step", () => {
            action(async () => {
              const privValue = picker.value();
              if (!privValue) throw new Error("اختر صلاحية واحدة على الأقل.");
              const res = await api("/api/accounts/" + currentAccount + "/db-grants", {
                db_id: state.wizardDb.id,
                user_id: state.wizardUser.id,
                privileges: privValue,
              });
              state.wizardPrivs = res.privileges || privValue;
              state.wizardStep = 4;
              await load();
            });
          }, "mmdb-btn-primary");
          btnRow.append(finishBtn);
          sec.append(meta, picker.node, btnRow);
          nodes.push(sec);
        } else if (state.wizardStep === 4 && state.wizardDb && state.wizardUser) {
          const okBanner = el("div", undefined, "mmdb-status-banner ok");
          okBanner.append(
            el("div", `You have added the user "${state.wizardUser.db_user}" to the database "${state.wizardDb.db_name}".`)
          );
          nodes.push(okBanner);

          const sec = el("section", undefined, "mmdb-section");
          sec.append(el("h2", "Step 4: Complete the task."));
          const summary = el("div", undefined, "mmdb-priv-meta");
          summary.append(
            el("div", `Database: ${state.wizardDb.db_name}`),
            el("div", `Username: ${state.wizardUser.db_user}`),
            el("div", `Host: ${state.wizardUser.host || "localhost"}`),
            el("div", `Privileges: ${state.wizardPrivs}`)
          );

          const links = el("div", undefined, "dbwiz-links");
          links.append(
            actionLink("", "Add another database", () => {
              state.wizardStep = 1;
              state.wizardDb = null;
              state.wizardUser = null;
              renderWizard();
            }),
            actionLink("", "Add another user for your database", () => {
              state.wizardStep = 2;
              state.wizardUser = null;
              renderWizard();
            }),
            actionLink("", "Return to Manage My Databases", () => {
              state.mode = "manage";
              currentControlTab = "";
              load();
            }),
            actionLink("", "Return to Home", () => go("tools"))
          );
          sec.append(summary, links);
          nodes.push(sec);
        }

        out.replaceChildren(...nodes);
      }

      if (state.mode === "wizard") {
        renderWizard();
        return;
      }

      out.replaceChildren(
        topAnchor,
        intro,
        secCreateDb,
        secModifyDb,
        secCurrentDb,
        usersHeading,
        secAddUser,
        secAssign,
        secCurrentUsers
      );
    }

    render();
  }

  body.append(accountToolbar(), out);
  panel.append(body);
  content.append(panel);
  action(load);
}

/* 4. Email Accounts, Forwarders, Autoresponders & Deliverability */
function email(content) {
  const account = accountRequired(content);
  if (!account) return;
  let activeTab = ["mailboxes", "forwarders", "autoresponders", "deliverability"].includes(currentControlTab) ? currentControlTab : "mailboxes";
  let showCreateMail = false;
  let mailSearch = "";
  let statusBanner = null;

  const shell = el("div", undefined, "mmdb-shell");
  shell.dir = "ltr";
  const backRow = el("div", undefined, "toolbar");
  backRow.append(button("← Back to Tools", () => go("tools"), "jp-back-tools"));
  const tabsHost = el("div");
  const viewHost = el("div");

  function genPass() {
    const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$%^&*";
    let out = "";
    for (let i = 0; i < 14; i++) out += chars[Math.floor(Math.random() * chars.length)];
    return out;
  }

  async function load() {
    const data = await api("/api/accounts/" + currentAccount + "/mail");

    function renderTab() {
      tabsHost.replaceChildren(
        subtabsBar(
          [["mailboxes", "Email Accounts"], ["forwarders", "Forwarders"], ["autoresponders", "Autoresponders"], ["deliverability", "Email Deliverability & Spam"]],
          activeTab,
          (t) => { activeTab = t; currentControlTab = t; statusBanner = null; renderTab(); }
        )
      );
      const bannerNode = statusBanner
        ? el("div", statusBanner.text, "mmdb-status-banner " + (statusBanner.ok ? "ok" : "err"))
        : null;

      if (activeTab === "mailboxes") {
        const sec = el("div", undefined, "mmdb-section");
        const topBar = el("div", undefined, "mmdb-inline-action");
        const qIn = el("input", undefined, "mmdb-wide-input");
        qIn.style.maxWidth = "300px";
        qIn.placeholder = "Search email accounts...";
        qIn.value = mailSearch;
        const createBtn = el("button", showCreateMail ? "Cancel" : "+ Create", "mmdb-btn-primary");
        createBtn.type = "button";
        createBtn.addEventListener("click", () => { showCreateMail = !showCreateMail; renderTab(); });
        topBar.append(qIn, createBtn, el("span", "Total Accounts: " + data.accounts.length, "mmdb-note"));

        const nodes = [
          ...(bannerNode ? [bannerNode] : []),
          el("h2", "Email Accounts"),
          topBar,
        ];

        if (showCreateMail) {
          const form = el("form", undefined, "mmdb-form-stack");
          form.style.background = "#f8fafc";
          form.style.border = "1px solid #e2e8f0";
          form.style.borderRadius = "6px";
          form.style.padding = "16px";
          form.style.marginBottom = "16px";
          const userGrp = el("div", undefined, "mmdb-prefix-group");
          const localIn = el("input");
          localIn.placeholder = "username";
          localIn.required = true;
          const domAddon = el("span", "@" + account.domain, "mmdb-prefix-addon");
          userGrp.append(localIn, domAddon);

          const passRow = el("div", undefined, "mmdb-inline-action");
          const passIn = el("input", undefined, "mmdb-wide-input");
          passIn.type = "text";
          passIn.placeholder = "Enter or generate strong password (10+ chars)";
          passIn.required = true;
          const genBtn = el("button", "Generate", "mmdb-btn-secondary");
          genBtn.type = "button";
          genBtn.addEventListener("click", () => { passIn.value = genPass(); });
          passRow.append(passIn, genBtn);

          const quotaIn = el("input", undefined, "mmdb-wide-input");
          quotaIn.type = "number";
          quotaIn.value = "1024";
          quotaIn.min = "50";

          const subBtn = el("button", "+ Create", "mmdb-btn-primary");
          subBtn.type = "submit";
          form.append(
            el("h3", "Create An Email Account"),
            el("span", "Username", "mmdb-field-label"), userGrp,
            el("span", "Password", "mmdb-field-label"), passRow,
            el("span", "Storage Space (MB)", "mmdb-field-label"), quotaIn,
            el("div", undefined, "mmdb-btn-row")
          );
          form.lastChild.append(subBtn);
          form.addEventListener("submit", (ev) => {
            ev.preventDefault();
            action(async () => {
              await api("/api/accounts/" + currentAccount + "/mail/accounts", {
                local_part: localIn.value.trim(),
                domain: account.domain,
                password: passIn.value,
                quota_mb: Number(quotaIn.value || 1024),
              });
              showCreateMail = false;
              statusBanner = { ok: true, text: 'Email account "' + localIn.value.trim() + "@" + account.domain + '" created.' };
              await load();
            });
          });
          nodes.push(form);
        }

        const tblHost = el("div");
        function drawMail() {
          const q = mailSearch.trim().toLowerCase();
          const list = data.accounts.filter((m) => !q || m.email.toLowerCase().includes(q));
          const wrap = el("div", undefined, "mmdb-table-wrap");
          const tbl = el("table", undefined, "mmdb-table");
          tbl.innerHTML = "<thead><tr><th>Account</th><th>Storage: Allocated</th><th>Status</th><th>Actions</th></tr></thead>";
          const tbody = el("tbody");
          if (!list.length) {
            const tr = el("tr"); const td = el("td", "No email accounts yet. Click + Create to add one.", "mmdb-empty-cell"); td.colSpan = 4; tr.append(td); tbody.append(tr);
          } else {
            list.forEach((m) => {
              const tr = el("tr");
              const acts = el("div", undefined, "mmdb-actions-cell");
              const mngBtn = el("button", "Manage", "mmdb-action-link");
              mngBtn.type = "button";
              mngBtn.addEventListener("click", () => {
                const qF = field("quota_mb", "Allocated Storage Space (MB)", "number");
                qF.querySelector("input").value = String(m.quota_mb);
                const pF = field("password", "New Password (leave blank to keep)", "password");
                pF.querySelector("input").required = false;
                modal("Manage Email Account: " + m.email, [qF, pF],
                  (form) => api("/api/accounts/" + currentAccount + "/mail/accounts/" + m.id, { quota_mb: Number(form.quota_mb), password: form.password || "" }, "PATCH"),
                  { submitLabel: "Update Email Settings", successMessage: "Email account updated." }
                );
              });
              const devBtn = el("button", "Connect Devices", "mmdb-action-link");
              devBtn.type = "button";
              devBtn.addEventListener("click", () => {
                const cfg = [
                  "Username: " + m.email,
                  "Incoming Server: mail." + account.domain + " (IMAP Port: 993 SSL/TLS | POP3 Port: 995 SSL/TLS)",
                  "Outgoing Server: mail." + account.domain + " (SMTP Port: 465 SSL/TLS)",
                  "Authentication: Required for IMAP, POP3, and SMTP.",
                ].join("\n");
                modal("Mail Client Manual Settings — " + m.email, [el("pre", cfg, "code-preview")], async () => ({}), { submitLabel: "Done", successMessage: "Settings viewed." });
              });
              const delBtn = el("button", "Delete", "mmdb-action-link danger");
              delBtn.type = "button";
              delBtn.addEventListener("click", () => {
                if (!confirm('Delete email account "' + m.email + '"?')) return;
                action(async () => {
                  await api("/api/accounts/" + currentAccount + "/mail/accounts/" + m.id, undefined, "DELETE");
                  statusBanner = { ok: true, text: 'Deleted "' + m.email + '".' };
                  await load();
                });
              });
              acts.append(mngBtn, devBtn, delBtn);
              const tdA = el("td"); tdA.append(acts);
              tr.append(el("td", m.email), el("td", "0 MB / " + m.quota_mb + " MB"), el("td", m.status), tdA);
              tbody.append(tr);
            });
          }
          tbl.append(tbody); wrap.append(tbl); tblHost.replaceChildren(wrap);
        }
        qIn.addEventListener("input", () => { mailSearch = qIn.value; drawMail(); });
        drawMail();
        nodes.push(tblHost);
        sec.append(...nodes);
        viewHost.replaceChildren(sec);
      } else if (activeTab === "forwarders") {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const srcIn = el("input", undefined, "mmdb-wide-input"); srcIn.placeholder = "info@" + account.domain; srcIn.required = true;
        const dstIn = el("input", undefined, "mmdb-wide-input"); dstIn.placeholder = "destination@example.com"; dstIn.required = true;
        const addBtn = el("button", "Add Forwarder", "mmdb-btn-primary"); addBtn.type = "submit";
        form.append(
          el("h2", "Add a New Forwarder"),
          el("span", "Address to Forward", "mmdb-field-label"), srcIn,
          el("span", "Forward to Email Address", "mmdb-field-label"), dstIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(addBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/mail/forwarders", { source_email: srcIn.value.trim(), destination_email: dstIn.value.trim() });
            statusBanner = { ok: true, text: "Forwarder added." };
            await load();
          });
        });
        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Address</th><th>Forward To</th><th>Actions</th></tr></thead>";
        const tbody = el("tbody");
        if (!data.forwarders.length) {
          const tr = el("tr"); const td = el("td", "No forwarders configured.", "mmdb-empty-cell"); td.colSpan = 3; tr.append(td); tbody.append(tr);
        } else {
          data.forwarders.forEach((f) => {
            const tr = el("tr");
            const del = el("button", "Delete", "mmdb-action-link danger");
            del.type = "button";
            del.addEventListener("click", () => action(async () => { await api("/api/accounts/" + currentAccount + "/mail/forwarders/" + f.id, undefined, "DELETE"); await load(); }));
            const tdA = el("td"); tdA.append(del);
            tr.append(el("td", f.source_email), el("td", f.destination_email), tdA);
            tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "Email Account Forwarders"), wrap);
        viewHost.replaceChildren(sec);
      } else if (activeTab === "autoresponders") {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const emIn = el("input", undefined, "mmdb-wide-input"); emIn.placeholder = "support@" + account.domain; emIn.required = true;
        const subIn = el("input", undefined, "mmdb-wide-input"); subIn.placeholder = "Out of Office / We received your message"; subIn.required = true;
        const bodyIn = el("textarea", undefined, "mmdb-wide-input"); bodyIn.rows = 3; bodyIn.placeholder = "Autoresponder message body..."; bodyIn.required = true;
        const saveBtn = el("button", "Create Autoresponder", "mmdb-btn-primary"); saveBtn.type = "submit";
        form.append(
          el("h2", "Add Autoresponder"),
          el("span", "Email", "mmdb-field-label"), emIn,
          el("span", "Subject", "mmdb-field-label"), subIn,
          el("span", "Body", "mmdb-field-label"), bodyIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(saveBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/mail/autoresponders", { email: emIn.value.trim(), subject: subIn.value.trim(), body: bodyIn.value.trim(), enabled: true }, "PUT");
            statusBanner = { ok: true, text: "Autoresponder saved." };
            await load();
          });
        });
        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Email</th><th>Subject</th><th>Status</th></tr></thead>";
        const tbody = el("tbody");
        if (!data.autoresponders.length) {
          const tr = el("tr"); const td = el("td", "No autoresponders configured.", "mmdb-empty-cell"); td.colSpan = 3; tr.append(td); tbody.append(tr);
        } else {
          data.autoresponders.forEach((a) => {
            const tr = el("tr");
            tr.append(el("td", a.email), el("td", a.subject), el("td", a.enabled ? "Active" : "Disabled"));
            tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "Current Autoresponders"), wrap);
        viewHost.replaceChildren(sec);
      } else {
        const d = data.deliverability;
        const s = data.settings;
        const sec = el("div", undefined, "mmdb-section");
        const fixDnsBtn = (!d.has_mx || !d.has_spf || !d.has_dmarc)
          ? button("Install Suggested MX / SPF / DMARC Records", () => action(async () => {
              const res = await api("/api/accounts/" + currentAccount + "/dns/mail-preset", {});
              statusBanner = { ok: true, text: "Installed " + res.added + " DNS deliverability record(s)." };
              await load();
            }), "mmdb-btn-primary")
          : null;
        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Deliverability Check</th><th>Status</th></tr></thead>";
        const tbody = el("tbody");
        [["MX Record", d.has_mx ? "Valid" : "Missing"], ["SPF Record", d.has_spf ? "Valid" : "Missing"], ["DMARC Record", d.has_dmarc ? "Valid" : "Missing"], ["DKIM Signing", d.dkim_enabled ? "Valid" : "Disabled"]].forEach(([k, v]) => {
          const tr = el("tr"); tr.append(el("td", k), el("td", v)); tbody.append(tr);
        });
        tbl.append(tbody); wrap.append(tbl);

        const form = el("form", undefined, "mmdb-form-stack");
        const spamSel = el("select", undefined, "mmdb-wide-input");
        [["true", "Enabled (Apache SpamAssassin)"], ["false", "Disabled"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; if (String(Boolean(s.spam_filter)) === v) o.selected = true; spamSel.append(o); });
        const catchSel = el("select", undefined, "mmdb-wide-input");
        [["reject", "Discard / Reject"], ["forward", "Forward to Email Address"], ["blackhole", "Blackhole"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; if ((s.catch_all_mode || "reject") === v) o.selected = true; catchSel.append(o); });
        const catchIn = el("input", undefined, "mmdb-wide-input"); catchIn.value = s.catch_all_target || ""; catchIn.placeholder = "catchall@" + account.domain;
        const spfIn = el("input", undefined, "mmdb-wide-input"); spfIn.value = s.spf_policy || "v=spf1 +a +mx ~all";
        const saveBtn = el("button", "Save Deliverability & Spam Settings", "mmdb-btn-primary"); saveBtn.type = "submit";
        form.append(
          el("h2", "Spam Filters & Default Address"),
          el("span", "Spam Filter", "mmdb-field-label"), spamSel,
          el("span", "Default Address (Catch-all)", "mmdb-field-label"), catchSel,
          el("span", "Forward Target", "mmdb-field-label"), catchIn,
          el("span", "SPF Policy", "mmdb-field-label"), spfIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(saveBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/mail/settings", {
              spam_filter: spamSel.value === "true", spam_threshold: 5,
              catch_all_mode: catchSel.value, catch_all_target: catchIn.value.trim(),
              dkim_enabled: true, spf_policy: spfIn.value.trim(),
            }, "PUT");
            statusBanner = { ok: true, text: "Email deliverability & spam settings saved." };
            await load();
          });
        });
        sec.append(...(bannerNode ? [bannerNode] : []), el("h2", "Email Deliverability — " + account.domain), ...(fixDnsBtn ? [fixDnsBtn] : []), wrap, form);
        viewHost.replaceChildren(sec);
      }
    }
    renderTab();
  }

  shell.append(backRow, tabsHost, viewHost);
  content.append(shell);
  action(load);
}

/* 5. Hosting Security: SSL, SSH Keys, IP Blocks, Directory Privacy, API Scoped Tokens */
function hosting_security(content) {
  const account = accountRequired(content);
  if (!account) return;
  let activeTab = ["ssl", "ssh", "ipblock", "tokens", "dirprivacy"].includes(currentControlTab) ? currentControlTab : "ssl";
  let statusBanner = null;

  const shell = el("div", undefined, "mmdb-shell");
  shell.dir = "ltr";
  const backRow = el("div", undefined, "toolbar");
  backRow.append(button("← Back to Tools", () => go("tools"), "jp-back-tools"));
  const tabsHost = el("div");
  const viewHost = el("div");

  async function load() {
    const [secData, tokensData] = await Promise.all([
      api("/api/accounts/" + currentAccount + "/security-controls"),
      api("/api/scoped-tokens"),
    ]);

    function renderTab() {
      tabsHost.replaceChildren(
        subtabsBar(
          [["ssl", "SSL/TLS"], ["ssh", "SSH Access"], ["ipblock", "IP Blocker"], ["tokens", "Manage API Tokens"], ["dirprivacy", "Directory Privacy"]],
          activeTab,
          (t) => { activeTab = t; currentControlTab = t; statusBanner = null; renderTab(); }
        )
      );
      const bannerNode = statusBanner
        ? el("div", statusBanner.text, "mmdb-status-banner " + (statusBanner.ok ? "ok" : "err"))
        : null;

      if (activeTab === "ssl") {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const domIn = el("input", undefined, "mmdb-wide-input"); domIn.value = account.domain; domIn.required = true;
        const modeSel = el("select", undefined, "mmdb-wide-input");
        [["letsencrypt", "Let's Encrypt (AutoSSL ACME — Linux Live)"], ["self-signed", "Generate Local X.509 Certificate"], ["custom", "Install Custom PEM Certificate"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; modeSel.append(o); });
        const pemIn = el("textarea", undefined, "mmdb-wide-input"); pemIn.rows = 3; pemIn.placeholder = "-----BEGIN CERTIFICATE----- (Custom mode only)";
        const subBtn = el("button", "Install SSL Certificate", "mmdb-btn-primary"); subBtn.type = "submit";
        form.append(
          el("h2", "SSL/TLS Certificates"),
          el("span", "Domain", "mmdb-field-label"), domIn,
          el("span", "Certificate Mode", "mmdb-field-label"), modeSel,
          el("span", "PEM Certificate (Optional)", "mmdb-field-label"), pemIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(subBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/ssl", { domain: domIn.value.trim(), mode: modeSel.value, cert_pem: pemIn.value.trim() || null });
            statusBanner = { ok: true, text: 'SSL certificate installed for "' + domIn.value.trim() + '".' };
            await load();
          });
        });

        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Domain</th><th>Issuer</th><th>Expires</th><th>Status</th><th>Certificate</th></tr></thead>";
        const tbody = el("tbody");
        if (!secData.ssl.length) {
          const tr = el("tr"); const td = el("td", "No SSL certificates installed yet.", "mmdb-empty-cell"); td.colSpan = 5; tr.append(td); tbody.append(tr);
        } else {
          secData.ssl.forEach((c) => {
            const tr = el("tr");
            const viewBtn = el("button", "View PEM", "mmdb-action-link");
            viewBtn.type = "button";
            viewBtn.addEventListener("click", () => action(async () => {
              const full = await api("/api/accounts/" + currentAccount + "/ssl/" + c.id + "/pem");
              const ta = el("textarea", undefined, "mmdb-wide-input");
              ta.readOnly = true; ta.rows = 8; ta.value = full.cert_pem;
              modal("SSL Certificate: " + full.domain, [el("p", "Subject: " + full.subject, "mmdb-note"), ta, copyButton("Copy PEM", full.cert_pem)], async () => ({}), { submitLabel: "Close", successMessage: "Certificate inspected." });
            }));
            const tdV = el("td"); tdV.append(viewBtn);
            tr.append(el("td", c.domain), el("td", c.issuer), el("td", date(c.not_after)), el("td", c.status), tdV);
            tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "Installed SSL Hosts"), wrap);
        viewHost.replaceChildren(sec);
      } else if (activeTab === "ssh") {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const lblIn = el("input", undefined, "mmdb-wide-input"); lblIn.placeholder = "Key Name (e.g. laptop-ed25519)"; lblIn.required = true;
        const keyIn = el("textarea", undefined, "mmdb-wide-input"); keyIn.rows = 3; keyIn.placeholder = "ssh-ed25519 AAAAC3Nza..."; keyIn.required = true;
        const subBtn = el("button", "Import SSH Key", "mmdb-btn-primary"); subBtn.type = "submit";
        form.append(
          el("h2", "SSH Access — Manage Public Keys"),
          el("span", "Key Label", "mmdb-field-label"), lblIn,
          el("span", "Public Key", "mmdb-field-label"), keyIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(subBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/ssh-keys", { label: lblIn.value.trim(), public_key: keyIn.value.trim() });
            statusBanner = { ok: true, text: "SSH public key authorized." };
            await load();
          });
        });
        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Name</th><th>Algorithm</th><th>Fingerprint</th><th>Actions</th></tr></thead>";
        const tbody = el("tbody");
        if (!secData.ssh_keys.length) {
          const tr = el("tr"); const td = el("td", "No SSH keys authorized.", "mmdb-empty-cell"); td.colSpan = 4; tr.append(td); tbody.append(tr);
        } else {
          secData.ssh_keys.forEach((k) => {
            const tr = el("tr");
            const del = el("button", "Delete", "mmdb-action-link danger");
            del.type = "button";
            del.addEventListener("click", () => action(async () => { await api("/api/accounts/" + currentAccount + "/ssh-keys/" + k.id, undefined, "DELETE"); await load(); }));
            const tdA = el("td"); tdA.append(del);
            tr.append(el("td", k.label), el("td", k.algorithm), el("td", k.fingerprint), tdA);
            tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "Authorized Public Keys"), wrap);
        viewHost.replaceChildren(sec);
      } else if (activeTab === "ipblock") {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const ipIn = el("input", undefined, "mmdb-wide-input"); ipIn.placeholder = "203.0.113.5 or 198.51.100.0/24"; ipIn.required = true;
        const rsnIn = el("input", undefined, "mmdb-wide-input"); rsnIn.placeholder = "Reason (optional)";
        const subBtn = el("button", "Add IP Block", "mmdb-btn-primary"); subBtn.type = "submit";
        form.append(
          el("h2", "IP Blocker"),
          el("span", "IP Address or CIDR Range", "mmdb-field-label"), ipIn,
          el("span", "Reason", "mmdb-field-label"), rsnIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(subBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/ip-blocks", { cidr_or_ip: ipIn.value.trim(), reason: rsnIn.value.trim() });
            statusBanner = { ok: true, text: 'Blocked "' + ipIn.value.trim() + '".' };
            await load();
          });
        });
        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Blocked IP / CIDR</th><th>Reason</th><th>Actions</th></tr></thead>";
        const tbody = el("tbody");
        if (!secData.ip_blocks.length) {
          const tr = el("tr"); const td = el("td", "No IP addresses currently blocked.", "mmdb-empty-cell"); td.colSpan = 3; tr.append(td); tbody.append(tr);
        } else {
          secData.ip_blocks.forEach((b) => {
            const tr = el("tr");
            const del = el("button", "Remove", "mmdb-action-link danger");
            del.type = "button";
            del.addEventListener("click", () => action(async () => { await api("/api/accounts/" + currentAccount + "/ip-blocks/" + b.id, undefined, "DELETE"); await load(); }));
            const tdA = el("td"); tdA.append(del);
            tr.append(el("td", b.cidr_or_ip), el("td", b.reason || "—"), tdA);
            tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "Currently-Blocked IP Addresses"), wrap);
        viewHost.replaceChildren(sec);
      } else if (activeTab === "tokens") {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const nIn = el("input", undefined, "mmdb-wide-input"); nIn.placeholder = "Token Name (e.g. ci-deploy)"; nIn.required = true;
        const scSel = el("select", undefined, "mmdb-wide-input");
        [["files:read", "files:read (Read Files)"], ["files:write", "files:write (Read & Write Files)"], ["backups:read", "backups:read"], ["backups:write", "backups:write"], ["jobs:read", "jobs:read"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; scSel.append(o); });
        const subBtn = el("button", "Create API Token", "mmdb-btn-primary"); subBtn.type = "submit";
        form.append(
          el("h2", "Manage API Tokens"),
          el("span", "API Token Name", "mmdb-field-label"), nIn,
          el("span", "Permission Scope", "mmdb-field-label"), scSel,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(subBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            const res = await api("/api/scoped-tokens", { name: nIn.value.trim(), account_id: currentAccount, scopes: [scSel.value], ttl_seconds: 86400 * 30 });
            statusBanner = { ok: true, text: "Token created — copy it now (shown once): " + res.token };
            await load();
          });
        });
        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Name</th><th>Scopes</th><th>Expires</th><th>Status</th><th>Actions</th></tr></thead>";
        const tbody = el("tbody");
        if (!tokensData.items.length) {
          const tr = el("tr"); const td = el("td", "No API tokens created.", "mmdb-empty-cell"); td.colSpan = 5; tr.append(td); tbody.append(tr);
        } else {
          tokensData.items.forEach((t) => {
            const tr = el("tr");
            const tdA = el("td");
            if (!t.revoked_at) {
              const rev = el("button", "Revoke", "mmdb-action-link danger");
              rev.type = "button";
              rev.addEventListener("click", () => action(async () => { await api("/api/scoped-tokens/" + t.id + "/revoke", {}); await load(); }));
              tdA.append(rev);
            } else { tdA.textContent = "—"; }
            tr.append(el("td", t.name), el("td", t.scopes.join(", ")), el("td", date(t.expires)), el("td", t.revoked_at ? "Revoked" : "Active"), tdA);
            tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "Active API Tokens"), wrap);
        viewHost.replaceChildren(sec);
      } else {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const pIn = el("input", undefined, "mmdb-wide-input"); pIn.placeholder = "public_html/admin"; pIn.required = true;
        const rIn = el("input", undefined, "mmdb-wide-input"); rIn.placeholder = "Protected Area"; rIn.required = true;
        const uIn = el("input", undefined, "mmdb-wide-input"); uIn.placeholder = "Username"; uIn.required = true;
        const pwIn = el("input", undefined, "mmdb-wide-input"); pwIn.type = "password"; pwIn.placeholder = "Password (8+ chars)"; pwIn.required = true;
        const subBtn = el("button", "Save Directory Privacy", "mmdb-btn-primary"); subBtn.type = "submit";
        form.append(
          el("h2", "Directory Privacy"),
          el("span", "Directory Path", "mmdb-field-label"), pIn,
          el("span", "Protected Directory Label (Realm)", "mmdb-field-label"), rIn,
          el("span", "Authorized Username", "mmdb-field-label"), uIn,
          el("span", "Password", "mmdb-field-label"), pwIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(subBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/directory-privacy", { rel_path: pIn.value.trim(), realm: rIn.value.trim(), username: uIn.value.trim(), password: pwIn.value, enabled: true }, "PUT");
            statusBanner = { ok: true, text: 'Password protection enabled on "' + pIn.value.trim() + '".' };
            await load();
          });
        });
        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Directory</th><th>Label</th><th>Username</th><th>Status</th></tr></thead>";
        const tbody = el("tbody");
        if (!secData.directory_privacy.length) {
          const tr = el("tr"); const td = el("td", "No password-protected directories.", "mmdb-empty-cell"); td.colSpan = 4; tr.append(td); tbody.append(tr);
        } else {
          secData.directory_privacy.forEach((d) => {
            const tr = el("tr"); tr.append(el("td", d.rel_path), el("td", d.realm), el("td", d.username), el("td", d.enabled ? "Protected" : "Disabled")); tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "Protected Directories"), wrap);
        viewHost.replaceChildren(sec);
      }
    }
    renderTab();
  }

  shell.append(backRow, tabsHost, viewHost);
  content.append(shell);
  action(load);
}

/* 6. Software: PHP Versions/INI, Cron Jobs, FTP Accounts, Error Pages */
function software(content) {
  const account = accountRequired(content);
  if (!account) return;
  let activeTab = ["php", "cron", "ftp", "errors"].includes(currentControlTab) ? currentControlTab : "php";
  let statusBanner = null;

  const shell = el("div", undefined, "mmdb-shell");
  shell.dir = "ltr";
  const backRow = el("div", undefined, "toolbar");
  backRow.append(button("← Back to Tools", () => go("tools"), "jp-back-tools"));
  const tabsHost = el("div");
  const viewHost = el("div");

  async function load() {
    const data = await api("/api/accounts/" + currentAccount + "/software");

    function renderTab() {
      tabsHost.replaceChildren(
        subtabsBar(
          [["php", "MultiPHP Manager & INI"], ["cron", "Cron Jobs"], ["ftp", "FTP Accounts"], ["errors", "Error Pages"]],
          activeTab,
          (t) => { activeTab = t; currentControlTab = t; statusBanner = null; renderTab(); }
        )
      );
      const bannerNode = statusBanner
        ? el("div", statusBanner.text, "mmdb-status-banner " + (statusBanner.ok ? "ok" : "err"))
        : null;

      if (activeTab === "php") {
        const p = data.php;
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const ver = el("select", undefined, "mmdb-wide-input");
        [["8.0", "PHP 8.0 (ea-php80)"], ["8.1", "PHP 8.1 (ea-php81)"], ["8.2", "PHP 8.2 (ea-php82)"], ["8.3", "PHP 8.3 (ea-php83)"], ["8.4", "PHP 8.4 (ea-php84)"]].forEach(([v, l]) => {
          const o = el("option", l); o.value = v; if (v === p.php_version) o.selected = true; ver.append(o);
        });
        const mem = el("select", undefined, "mmdb-wide-input");
        ["128M", "256M", "512M", "1024M"].forEach((v) => { const o = el("option", v); o.value = v; if (v === p.memory_limit) o.selected = true; mem.append(o); });
        const up = el("select", undefined, "mmdb-wide-input");
        ["16M", "32M", "64M", "128M", "256M"].forEach((v) => { const o = el("option", v); o.value = v; if (v === p.upload_max_filesize) o.selected = true; up.append(o); });
        const gzip = el("select", undefined, "mmdb-wide-input");
        [["true", "Enabled (Compress All Content)"], ["false", "Disabled"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; if (String(Boolean(p.compression_gzip)) === v) o.selected = true; gzip.append(o); });
        const submit = el("button", "Apply PHP Settings", "mmdb-btn-primary"); submit.type = "submit";
        form.append(
          el("h2", "MultiPHP Manager & INI Editor — " + account.domain),
          el("span", "PHP Version", "mmdb-field-label"), ver,
          el("span", "memory_limit", "mmdb-field-label"), mem,
          el("span", "upload_max_filesize", "mmdb-field-label"), up,
          el("span", "Optimize Website (Gzip Compression)", "mmdb-field-label"), gzip,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(submit);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/php", {
              php_version: ver.value, memory_limit: mem.value, upload_max_filesize: up.value,
              max_execution_time: 60, display_errors: false, compression_gzip: gzip.value === "true",
            }, "PUT");
            statusBanner = { ok: true, text: "PHP settings applied (PHP " + ver.value + ")." };
            await load();
          });
        });
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h3", "Generated Nginx / PHP-FPM Vhost Preview"), copyButton("Copy Vhost", data.vhost_preview), el("pre", data.vhost_preview, "code-preview"));
        viewHost.replaceChildren(sec);
      } else if (activeTab === "cron") {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const preset = el("select", undefined, "mmdb-wide-input");
        [
          ["", "-- Common Settings --"],
          ["* * * * *", "Once Per Minute (* * * * *)"],
          ["*/5 * * * *", "Once Per Five Minutes (*/5 * * * *)"],
          ["0,30 * * * *", "Twice Per Hour (0,30 * * * *)"],
          ["0 * * * *", "Once Per Hour (0 * * * *)"],
          ["0 0,12 * * *", "Twice Per Day (0 0,12 * * *)"],
          ["0 0 * * *", "Once Per Day (0 0 * * *)"],
          ["0 0 * * 0", "Once Per Week (0 0 * * 0)"],
          ["0 0 1 * *", "Once Per Month (0 0 1 * *)"],
        ].forEach(([v, l]) => { const o = el("option", l); o.value = v; preset.append(o); });
        const fMin = el("input", undefined, "mmdb-wide-input"); fMin.value = "*/15";
        const fHr = el("input", undefined, "mmdb-wide-input"); fHr.value = "*";
        const fDay = el("input", undefined, "mmdb-wide-input"); fDay.value = "*";
        const fMon = el("input", undefined, "mmdb-wide-input"); fMon.value = "*";
        const fWday = el("input", undefined, "mmdb-wide-input"); fWday.value = "*";
        const cmdIn = el("input", undefined, "mmdb-wide-input"); cmdIn.placeholder = "/usr/local/bin/php /home/" + account.domain.split(".")[0] + "/public_html/artisan schedule:run"; cmdIn.required = true;
        preset.addEventListener("change", () => {
          if (!preset.value) return;
          const parts = preset.value.split(" ");
          if (parts.length === 5) [fMin.value, fHr.value, fDay.value, fMon.value, fWday.value] = parts;
        });
        const addBtn = el("button", "Add New Cron Job", "mmdb-btn-primary"); addBtn.type = "submit";
        form.append(
          el("h2", "Add New Cron Job"),
          el("span", "Common Settings:", "mmdb-field-label"), preset,
          el("span", "Minute:", "mmdb-field-label"), fMin,
          el("span", "Hour:", "mmdb-field-label"), fHr,
          el("span", "Day:", "mmdb-field-label"), fDay,
          el("span", "Month:", "mmdb-field-label"), fMon,
          el("span", "Weekday:", "mmdb-field-label"), fWday,
          el("span", "Command:", "mmdb-field-label"), cmdIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(addBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          const sched = [fMin.value.trim(), fHr.value.trim(), fDay.value.trim(), fMon.value.trim(), fWday.value.trim()].join(" ");
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/cron-jobs", { schedule: sched, command: cmdIn.value.trim(), enabled: true });
            statusBanner = { ok: true, text: "Cron job added (" + sched + ")." };
            await load();
          });
        });

        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Schedule</th><th>Command</th><th>Status</th><th>Actions</th></tr></thead>";
        const tbody = el("tbody");
        if (!data.cron_jobs.length) {
          const tr = el("tr"); const td = el("td", "No cron jobs configured.", "mmdb-empty-cell"); td.colSpan = 4; tr.append(td); tbody.append(tr);
        } else {
          data.cron_jobs.forEach((c) => {
            const tr = el("tr");
            const acts = el("div", undefined, "mmdb-actions-cell");
            const tog = el("button", c.enabled ? "Disable" : "Enable", "mmdb-action-link");
            tog.type = "button";
            tog.addEventListener("click", () => action(async () => { await api("/api/accounts/" + currentAccount + "/cron-jobs/" + c.id, {}, "PATCH"); await load(); }));
            const del = el("button", "Delete", "mmdb-action-link danger");
            del.type = "button";
            del.addEventListener("click", () => action(async () => { await api("/api/accounts/" + currentAccount + "/cron-jobs/" + c.id, undefined, "DELETE"); await load(); }));
            acts.append(tog, del);
            const tdA = el("td"); tdA.append(acts);
            tr.append(el("td", c.schedule), el("td", c.command), el("td", c.enabled ? "Active" : "Disabled"), tdA);
            tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "Current Cron Jobs"), wrap);
        viewHost.replaceChildren(sec);
      } else if (activeTab === "ftp") {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const userGrp = el("div", undefined, "mmdb-prefix-group");
        const uIn = el("input"); uIn.placeholder = "ftpuser"; uIn.required = true;
        userGrp.append(uIn, el("span", "@" + account.domain, "mmdb-prefix-addon"));
        const pIn = el("input", undefined, "mmdb-wide-input"); pIn.type = "password"; pIn.placeholder = "Password (10+ chars)"; pIn.required = true;
        const dIn = el("input", undefined, "mmdb-wide-input"); dIn.value = "public_html";
        const qIn = el("input", undefined, "mmdb-wide-input"); qIn.type = "number"; qIn.value = "1024";
        const addBtn = el("button", "Create FTP Account", "mmdb-btn-primary"); addBtn.type = "submit";
        form.append(
          el("h2", "Add FTP Account"),
          el("span", "Log In", "mmdb-field-label"), userGrp,
          el("span", "Password", "mmdb-field-label"), pIn,
          el("span", "Directory", "mmdb-field-label"), dIn,
          el("span", "Quota (MB)", "mmdb-field-label"), qIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(addBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/ftp-accounts", {
              username: uIn.value.trim(), rel_path: dIn.value.trim() || "public_html",
              password: pIn.value, quota_mb: Number(qIn.value || 1024),
            });
            statusBanner = { ok: true, text: 'FTP account "' + uIn.value.trim() + "@" + account.domain + '" created.' };
            await load();
          });
        });

        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Log In</th><th>Path</th><th>Quota</th><th>Actions</th></tr></thead>";
        const tbody = el("tbody");
        if (!data.ftp_accounts.length) {
          const tr = el("tr"); const td = el("td", "No FTP accounts configured.", "mmdb-empty-cell"); td.colSpan = 4; tr.append(td); tbody.append(tr);
        } else {
          data.ftp_accounts.forEach((f) => {
            const tr = el("tr");
            const acts = el("div", undefined, "mmdb-actions-cell");
            const cfgBtn = el("button", "Configure FTP Client", "mmdb-action-link");
            cfgBtn.type = "button";
            cfgBtn.addEventListener("click", () => {
              const info = "FTP Username: " + f.username + "@" + account.domain + "\nFTP Server: ftp." + account.domain + "\nFTP & explicit FTPS port: 21\nDirectory: /" + f.rel_path;
              modal("Manual FTP Client Settings", [el("pre", info, "code-preview")], async () => ({}), { submitLabel: "Done", successMessage: "Viewed." });
            });
            const del = el("button", "Delete", "mmdb-action-link danger");
            del.type = "button";
            del.addEventListener("click", () => action(async () => { await api("/api/accounts/" + currentAccount + "/ftp-accounts/" + f.id, undefined, "DELETE"); await load(); }));
            acts.append(cfgBtn, del);
            const tdA = el("td"); tdA.append(acts);
            tr.append(el("td", f.username + "@" + account.domain), el("td", "/" + f.rel_path), el("td", f.quota_mb + " MB"), tdA);
            tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, el("h2", "FTP Accounts"), wrap);
        viewHost.replaceChildren(sec);
      } else {
        const sec = el("div", undefined, "mmdb-section");
        const form = el("form", undefined, "mmdb-form-stack");
        const codeSel = el("select", undefined, "mmdb-wide-input");
        [["403", "403 (Forbidden)"], ["404", "404 (Not Found)"], ["500", "500 (Internal Server Error)"], ["503", "503 (Service Unavailable)"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; codeSel.append(o); });
        const pIn = el("input", undefined, "mmdb-wide-input"); pIn.value = "public_html/404.html"; pIn.required = true;
        const saveBtn = el("button", "Save Error Page", "mmdb-btn-primary"); saveBtn.type = "submit";
        form.append(
          el("h2", "Error Pages"),
          el("span", "HTTP Status Code", "mmdb-field-label"), codeSel,
          el("span", "Custom HTML Path", "mmdb-field-label"), pIn,
          el("div", undefined, "mmdb-btn-row")
        );
        form.lastChild.append(saveBtn);
        form.addEventListener("submit", (ev) => {
          ev.preventDefault();
          action(async () => {
            await api("/api/accounts/" + currentAccount + "/error-pages", { status_code: Number(codeSel.value), rel_path: pIn.value.trim() }, "PUT");
            statusBanner = { ok: true, text: "Custom error page " + codeSel.value + " saved." };
            await load();
          });
        });
        const wrap = el("div", undefined, "mmdb-table-wrap");
        const tbl = el("table", undefined, "mmdb-table");
        tbl.innerHTML = "<thead><tr><th>Status Code</th><th>File Path</th><th>Updated</th></tr></thead>";
        const tbody = el("tbody");
        if (!data.error_pages.length) {
          const tr = el("tr"); const td = el("td", "No custom error pages configured.", "mmdb-empty-cell"); td.colSpan = 3; tr.append(td); tbody.append(tr);
        } else {
          data.error_pages.forEach((e) => {
            const tr = el("tr"); tr.append(el("td", String(e.status_code)), el("td", e.rel_path), el("td", date(e.updated))); tbody.append(tr);
          });
        }
        tbl.append(tbody); wrap.append(tbl);
        sec.append(...(bannerNode ? [bannerNode] : []), form, wrap);
        viewHost.replaceChildren(sec);
      }
    }
    renderTab();
  }

  shell.append(backRow, tabsHost, viewHost);
  content.append(shell);
  action(load);
}

/* 7. Disk Usage, Metrics, Jobs Queue & Drift */
function metrics(content) {
  const account = accountRequired(content);
  if (!account) return;
  const shell = el("div", undefined, "mmdb-shell");
  shell.dir = "ltr";
  const backRow = el("div", undefined, "toolbar");
  backRow.append(button("← Back to Tools", () => go("tools"), "jp-back-tools"));
  const out = el("div");

  async function load() {
    const data = await api("/api/accounts/" + currentAccount + "/metrics");
    const stats = el("div", undefined, "console-stats");
    stats.append(
      statCard("Actual Disk Usage", formatBytes(data.home_bytes), "/home/" + account.id.slice(0, 8)),
      statCard("Backup Archives", String(data.backup_count), formatBytes(data.backup_bytes)),
      statCard("Package Disk Quota", data.quota ? data.quota.disk_mb_limit + " MB" : "Default", data.quota ? "Mail: " + data.quota.emails_used + "/" + data.quota.max_emails : "No package"),
      statCard("Resource Sync", String(data.resource_states.length), data.resource_states.filter((s) => s.sync_status !== "converged").length + " pending")
    );
    const makeTbl = (hdrs, rows, emptyMsg) => {
      const w = el("div", undefined, "mmdb-table-wrap");
      const t = el("table", undefined, "mmdb-table");
      t.innerHTML = "<thead><tr>" + hdrs.map((h) => "<th>" + h + "</th>").join("") + "</tr></thead>";
      const tb = el("tbody");
      if (!rows.length) { const tr = el("tr"); const td = el("td", emptyMsg, "mmdb-empty-cell"); td.colSpan = hdrs.length; tr.append(td); tb.append(tr); }
      else rows.forEach((r) => { const tr = el("tr"); r.forEach((c) => tr.append(el("td", String(c)))); tb.append(tr); });
      t.append(tb); w.append(t); return w;
    };
    out.replaceChildren(
      el("h2", "Disk Usage & Resource Metrics — " + account.domain),
      stats,
      el("h2", "Directory Disk Breakdown"),
      makeTbl(["Name", "Type", "Size"], data.breakdown.map((b) => [b.name, b.kind, formatBytes(b.bytes)]), "Directory is empty."),
      el("h2", "Resource Sync State (Desired vs Observed)"),
      makeTbl(["Resource", "Type", "Sync Status", "Desired", "Observed"], data.resource_states.map((s) => [s.resource_key, s.resource_type, s.sync_status, s.desired_version, s.observed_version]), "No resource sync records yet."),
      el("h2", "Recent Account Activity & Logs"),
      makeTbl(["Action", "Target", "Timestamp"], data.audit.map((a) => [a.action, a.target, date(a.created)]), "No recent activity logged.")
    );
  }

  shell.append(backRow, out);
  content.append(shell);
  action(load);
}

/* 8. Account Preferences */
function preferences(content) {
  const account = accountRequired(content);
  if (!account) return;
  let statusBanner = null;
  const shell = el("div", undefined, "mmdb-shell");
  shell.dir = "ltr";
  const backRow = el("div", undefined, "toolbar");
  backRow.append(button("← Back to Tools", () => go("tools"), "jp-back-tools"));
  const out = el("div");

  async function load() {
    const pref = await api("/api/accounts/" + currentAccount + "/preferences");
    const form = el("form", undefined, "mmdb-form-stack");
    const emailIn = el("input", undefined, "mmdb-wide-input"); emailIn.type = "email"; emailIn.value = pref.contact_email || ""; emailIn.placeholder = "alerts@" + account.domain;
    const langSel = el("select", undefined, "mmdb-wide-input");
    [["en", "English"], ["ar", "العربية (Arabic)"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; if ((pref.language || "en") === v) o.selected = true; langSel.append(o); });
    const notSel = el("select", undefined, "mmdb-wide-input");
    [["true", "Enabled — Send Backup & Quota Notifications"], ["false", "Disabled"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; if (String(Boolean(pref.notify_backup)) === v) o.selected = true; notSel.append(o); });
    const btn = el("button", "Save Preferences", "mmdb-btn-primary"); btn.type = "submit";
    form.append(
      el("h2", "Contact Information & Account Preferences — " + account.domain),
      el("span", "Contact & Alert Email", "mmdb-field-label"), emailIn,
      el("span", "Preferred Interface Language", "mmdb-field-label"), langSel,
      el("span", "Backup Notifications", "mmdb-field-label"), notSel,
      el("div", undefined, "mmdb-btn-row")
    );
    form.lastChild.append(btn);
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      action(async () => {
        await api("/api/accounts/" + currentAccount + "/preferences", {
          contact_email: emailIn.value.trim(), language: langSel.value, notify_backup: notSel.value === "true",
        }, "PUT");
        statusBanner = { ok: true, text: "Account preferences saved." };
        await load();
      });
    });
    const bannerNode = statusBanner ? el("div", statusBanner.text, "mmdb-status-banner ok") : null;
    out.replaceChildren(...(bannerNode ? [bannerNode] : []), form);
  }

  shell.append(backRow, out);
  content.append(shell);
  action(load);
}

/* 9. VHM Packages, Reseller Pools & Durable Jobs */
function packages(content) {
  if (model.user.role !== "admin" && model.user.role !== "reseller") {
    content.append(empty("صلاحية المسؤول أو الموزّع مطلوبة", "إدارة الباقات متاحة في لوحة VHM."));
    return;
  }
  const pkgCard = card(
    "باقات الاستضافة وتعيين الحصص",
    "إنشاء باقات الموارد وربطها بحسابات الاستضافة ومراقبة المهام",
    button("+ باقة جديدة", () =>
      modal(
        "إنشاء باقة استضافة",
        [
          field("name", "اسم الباقة"),
          field("slug", "المعرّف الإنجليزي (مثل starter-1g)"),
          field("disk_mb", "مساحة القرص (MB)", "number"),
          field("bandwidth_mb", "الترافيك (MB)", "number"),
          field("max_domains", "الحد الأقصى للنطاقات", "number"),
          field("max_databases", "الحد الأقصى لقواعد البيانات", "number"),
          field("max_emails", "الحد الأقصى لصناديق البريد", "number"),
          field("max_backups", "الحد الأقصى للنسخ", "number"),
        ],
        (form) => api("/api/packages", {
          name: form.name, slug: form.slug,
          disk_mb: Number(form.disk_mb), bandwidth_mb: Number(form.bandwidth_mb),
          max_domains: Number(form.max_domains), max_databases: Number(form.max_databases),
          max_emails: Number(form.max_emails), max_backups: Number(form.max_backups),
        }),
        { submitLabel: "إنشاء الباقة", successMessage: "تم إنشاء الباقة." }
      ),
      "primary"
    )
  );
  const body = el("div", undefined, "card-body");
  const listWrap = el("div");
  const jobsWrap = el("div");

  async function load() {
    const [pkgRes, jobsRes] = await Promise.all([api("/api/packages"), api("/api/jobs")]);
    const assignBtn = pkgRes.items.length && model.accounts.length
      ? button("تعيين باقة لحساب", () =>
          modal(
            "تعيين باقة لحساب استضافة",
            [
              field("account_id", "الحساب", "select", model.accounts.map((a) => [a.id, a.domain])),
              field("package_id", "الباقة", "select", pkgRes.items.map((p) => [p.id, p.name + " (" + p.disk_mb + " MB)"])),
            ],
            (form) => api("/api/accounts/" + form.account_id + "/package", { package_id: form.package_id }, "PUT"),
            { submitLabel: "تطبيق الباقة", successMessage: "تم تطبيق الباقة وحدود الحصص على الحساب." }
          ),
          "secondary"
        )
      : null;

    const bar = el("div", undefined, "toolbar");
    if (assignBtn) bar.append(assignBtn);
    listWrap.replaceChildren(
      bar,
      pkgRes.items.length
        ? table(
            ["الباقة", "المعرّف", "القرص", "النطاقات", "القواعد", "البريد"],
            pkgRes.items.map((p) => [p.name, el("span", p.slug, "mono"), p.disk_mb + " MB", String(p.max_domains), String(p.max_databases), String(p.max_emails)])
          )
        : empty("لا توجد باقات بعد", "أنشئ أول باقة استضافة من الزر أعلاه.")
    );
    jobsWrap.replaceChildren(
      el("h3", "طابور المهام الدائمة (Durable Jobs)"),
      jobsRes.items.length
        ? table(
            ["المعرّف", "النوع", "المورد", "الحالة", "المحاولات"],
            jobsRes.items.slice(0, 15).map((j) => [el("span", j.id.slice(0, 10), "mono"), el("span", j.job_type, "mono"), el("span", j.resource_key, "mono"), pill(j.state === "succeeded" ? "active" : "planned"), String(j.attempts)])
          )
        : empty("طابور المهام فارغ", "تظهر المهام غير المتزامنة هنا عند جدولتها.")
    );
  }

  body.append(listWrap, jobsWrap);
  pkgCard.append(body);
  content.append(pkgCard);
  action(load);
}
