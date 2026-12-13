"use strict";
const $ = (selector) => document.querySelector(selector);
let model = null;
let currentPage = "overview";
let currentAccount = "";
let modalSave = null;
let modalSuccessMessage = "تم حفظ التغييرات";
const titles = {
  overview: "Tools",
  accounts: "Hosting Accounts",
  files: "File Manager",
  backups: "Backup & Backup Wizard",
  licenses: "Licensing",
  users: "Users & Roles",
  audit: "Audit Log",
  features: "Feature Status",
  tools: "Tools",
  accountinfo: "Server & Account Information",
  security: "Password & Security",
  domains: "Domains & Zone Editor",
  databases: "Manage My Databases",
  email: "Email Accounts",
  hosting_security: "Security & SSL/TLS",
  software: "Software, PHP, Cron & FTP",
  metrics: "Metrics & Disk Usage",
  preferences: "Account Preferences",
  packages: "Packages & Quotas",
  files_pro: "Git™, Images & Web Disk",
  domains_pro: "WordPress, Sitejet & DDNS",
  db_studio: "phpMyAdmin",
  email_pro: "Advanced Email Tools",
  security_pro: "ModSecurity & Hotlink Protection",
  software_pro: "Application Manager & Handlers",
  metrics_pro: "Visitors, Bandwidth & Site Quality",
  subusers: "User Manager",
  whm_config: "Server Configuration",
  whm_services: "Service Status",
  jobs: "Jobs & Operations",
  resources: "Account Resources & Sync",
};
const descriptions = {
  overview: "",
  accounts: "Manage hosting accounts and access.",
  files: "Manage your website files.",
  backups: "Create SHA-256 verified backups, schedules, and safe restores.",
  licenses: "Manage platform licensing.",
  users: "Manage user permissions.",
  audit: "Review account activity logs.",
  features: "Inspect available hosting features.",
  tools: "",
  accountinfo: "Review hosting account details and quick actions.",
  security: "Manage Two-Factor Authentication (2FA), recovery codes, and active sessions.",
  domains: "Create and manage addon domains, subdomains, DNS Zone Editor records, and redirects.",
  databases: "Create, check, repair, and manage databases, users, and SQL privileges.",
  email: "Create and manage email accounts, forwarders, autoresponders, and deliverability.",
  hosting_security: "Manage SSL/TLS certificates, SSH keys, IP Blocker, Directory Privacy, and API tokens.",
  software: "Configure MultiPHP, Cron Jobs, FTP accounts, and custom HTTP error pages.",
  metrics: "Inspect real disk usage, quotas, and resource statistics.",
  preferences: "Update contact email, language, and account preferences.",
  packages: "Manage hosting plans and quotas.",
  files_pro: "Manage Git™ Version Control repositories, Images, and Web Disk.",
  domains_pro: "Manage WordPress installations, Sitejet Website Builder, and Dynamic DNS.",
  db_studio: "Manage databases and SQL queries via phpMyAdmin.",
  email_pro: "Track delivery, mailing lists, global/mailbox filters, CSV importer, PGP, and BoxTrapper.",
  security_pro: "Configure ModSecurity WAF and Hotlink Protection.",
  software_pro: "Manage Node.js/Python/Ruby apps, PEAR/Perl/RubyGems, Indexes, Apache Handlers, and MIME types.",
  metrics_pro: "Monitor visitors, bandwidth, Site Quality, and Awstats/Webalizer/Analog settings.",
  subusers: "Manage team subusers and service access.",
  whm_config: "Server configuration.",
  whm_services: "Server services and job queue.",
  jobs: "Inspect persisted jobs, filter results, and cancel queued work.",
  resources: "Read account allocation, measure workspace files, and inspect resource synchronization.",
};
const labels = {
  active: "نشط",
  suspended: "معلّق",
  ready: "جاهز",
  planned: "قيد التطوير",
  partial: "جزئي · محلي",
  admin: "مسؤول",
  reseller: "موزّع",
  customer: "عميل",
};
function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function button(text, action, cls = "link-button") {
  const node = el("button", text, cls);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}
function pill(state) {
  return el("span", labels[state] || state, "pill " + state);
}
function date(value) {
  return new Date(value * 1000).toLocaleString("ar-EG", {
    dateStyle: "short",
    timeStyle: "short",
  });
}
async function api(path, body, method) {
  const options = {
    method: method || (body === undefined ? "GET" : "POST"),
    headers: {},
  };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  if (model) options.headers["X-CSRF-Token"] = model.csrf;
  const response = await fetch(path, options);
  const value = await response.json();
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith("/api/login")) showLogin();
    const error = new Error(
      typeof value.detail === "string" ? value.detail : "راجع البيانات المدخلة",
    );
    error.status = response.status;
    throw error;
  }
  return value;
}
function notify(message, bad = false) {
  $("#notice").textContent = message;
  $("#notice").className = "notice" + (bad ? " bad" : "");
  $("#notice").hidden = false;
}
function showLogin() {
  model = null;
  $("#application").hidden = true;
  $("#login-screen").hidden = false;
  resetMfaLogin();
}
async function reload() {
  model = await api("/api/overview");
  $("#login-screen").hidden = true;
  $("#application").hidden = false;
  $("#email-label").textContent = model.user.email;
  $("#version").textContent = model.version;
  $("#account-count").textContent = model.accounts.length;
  render();
}
function card(title, description, action) {
  const node = el("section", undefined, "card");
  const head = el("div", undefined, "card-header");
  const text = el("div");
  text.append(el("h2", title));
  if (description) text.append(el("p", description));
  head.append(text);
  if (action) head.append(action);
  node.append(head);
  return node;
}
function empty(title, description) {
  const node = el("div", undefined, "empty");
  node.append(el("b", title), el("p", description));
  return node;
}
function table(headers, rows) {
  const wrap = el("div", undefined, "table-scroll"),
    t = el("table"),
    thead = el("thead"),
    tr = el("tr");
  headers.forEach((h) => tr.append(el("th", h)));
  thead.append(tr);
  t.append(thead);
  const body = el("tbody");
  rows.forEach((cells) => {
    const row = el("tr");
    cells.forEach((value) => {
      const td = el("td");
      td.append(
        value instanceof Node ? value : document.createTextNode(String(value)),
      );
      row.append(td);
    });
    body.append(row);
  });
  t.append(body);
  wrap.append(t);
  return wrap;
}
function go(page) {
  currentPage = page;
  location.hash = page;
  $("#notice").hidden = true;
  render();
  window.scrollTo({ top: 0, behavior: "instant" });
}
function render() {
  if (typeof renderConsoleNavigation === "function") renderConsoleNavigation();
  document
    .querySelectorAll("[data-page]")
    .forEach((node) =>
      node.classList.toggle("selected", node.dataset.page === currentPage),
    );
  $("#page-title").textContent = titles[currentPage];
  $("#page-label").textContent = titles[currentPage];
  $("#page-description").textContent = descriptions[currentPage];
  const content = $("#page-content");
  content.replaceChildren();
  if (currentPage === "backups" && model.backup_policy?.supported) {
    content.append(el("p", "الجدولة المحمية تعمل عند تشغيل دورة يدوية من VHM عبر طابور المهام؛ لا توجد خدمة خلفية تلقائية. أعد حفظ الجداول القديمة لإثبات الموافقة الحالية. عدد الاحتفاظ محفوظ كسياسة للمراجعة، ولا تُحذف الأرشيفات تلقائيًا في هذا المسار.", "summary-note"));
  }
  ({
    overview, accounts, files,
    backups: typeof verifiedBackups === "function" ? verifiedBackups : backups,
    licenses, users, audit, features, tools, accountinfo, security,
    domains, databases, email, hosting_security, software, metrics, preferences, packages,
    files_pro, domains_pro, db_studio, email_pro, security_pro, software_pro, metrics_pro, subusers, whm_config, whm_services,
    jobs: host => HostingOperations.mountJobs(host, {
      request: api, accounts: model.accounts, version: model.version,
      accountId: selectedHostingAccount()?.id, allowAll: false,
      onAccountChange: id => { currentAccount = id; },
    }),
    resources: host => HostingOperations.mountResources(host, {
      request: api, accounts: model.accounts, version: model.version,
      accountId: selectedHostingAccount()?.id,
      onAccountChange: id => { currentAccount = id; },
    }),
  })[currentPage](content);
}
function field(name, label, type = "text", options) {
  const l = el("label", label);
  const input = el(type === "select" ? "select" : "input");
  input.name = name;
  if (type !== "select") input.type = type;
  if (options)
    options.forEach(([value, title]) => {
      const option = el("option", title);
      option.value = value;
      input.append(option);
    });
  input.required = true;
  l.append(input);
  return l;
}
function modal(title, fields, save, options = {}) {
  $("#modal-title").textContent = title;
  $("#modal-fields").replaceChildren(...fields);
  $("#modal-error").textContent = "";
  modalSave = save;
  modalSuccessMessage = options.successMessage || "تم حفظ التغييرات";
  $("#modal-form button.primary").textContent = options.submitLabel || "حفظ التغييرات";
  $("#modal").showModal();
}
async function action(callback) {
  try {
    await callback();
  } catch (error) {
    notify(error.message, true);
  }
}
function accountRows(items) {
  return items.map((a) => [
    a.name,
    el("span", a.domain, "mono"),
    pill(a.status),
    date(a.created),
    button("فتح الملفات ↗", () => {
      currentAccount = a.id;
      if (typeof openFileManagerTab === "function") openFileManagerTab(a.id);
      else go("files");
    }),
  ]);
}
function workspaceOverview(content) {
  const stats = el("div", undefined, "stats");
  const active = model.accounts.filter((a) => a.status === "active").length;
  [
    ["حسابات الاستضافة", model.accounts.length, "حساب داخل مساحة العمل", "▦"],
    ["الحسابات النشطة", active, "يمكن تحرير ملفاتها", "↗"],
    ["التراخيص", model.licenses.length, "تراخيص منتج مدار", "◇"],
    [
      "الوظائف الجاهزة",
      model.features.filter((f) => f.status === "ready").length +
        "/" +
        model.features.length,
      "الوظائف المتاحة في الإصدار الحالي",
      "⌘",
    ],
  ].forEach(([name, value, note, icon]) => {
    const box = el("div", undefined, "stat"),
      top = el("div", undefined, "stat-top");
    top.append(el("span", name), el("span", icon, "stat-icon"));
    box.append(top, el("strong", value), el("small", note));
    stats.append(box);
  });
  content.append(stats);
  const grid = el("div", undefined, "grid-two");
  const recent = card(
    "حساباتك الأخيرة",
    "الوصول السريع إلى مساحات الاستضافة",
    button("عرض الكل ←", () => go("accounts")),
  );
  recent.append(
    model.accounts.length
      ? table(
          ["الحساب", "الدومين", "الحالة", "تاريخ الإنشاء", ""],
          accountRows(model.accounts.slice(-4)),
        )
      : empty(
          "ابدأ بأول حساب استضافة",
          "أنشئ حسابًا، ثم أضف الملفات وأنشئ نسخة احتياطية.",
        ),
  );
  grid.append(recent);
  const welcome = el("section", undefined, "card welcome");
  const body = el("div", undefined, "card-body");
  body.append(
    el("span", "البناء من الأساس", "eyebrow"),
    el("h2", "أدوات واضحة. تحكّم في التفاصيل."),
    el(
      "p",
      "مساحة العمل جاهزة لإدارة الملفات والتراخيص محليًا. ربط خدمات الاستضافة موضح في صفحة حالة الوظائف.",
    ),
  );
  const bar = el("div", undefined, "progress-line");
  bar.append(el("span"));
  body.append(bar);
  const milestone = el("div", undefined, "milestone");
  milestone.append(el("span", "النواة الأولى"), el("span", "4 من 12 مجالًا"));
  body.append(milestone);
  welcome.append(body);
  grid.append(welcome);
  content.append(grid);
  const quick = card("إجراءات سريعة", "اختر ما تريد إنجازه");
  const actions = el("div", undefined, "card-body quick-actions");
  [
    ["حسابات الاستضافة", "إدارة المالك والحالة", "accounts"],
    ["مدير الملفات", "فتح مساحة الحساب", "files"],
    ["النسخ الاحتياطي", "حفظ نسخة من الملفات", "backups"],
    ["التراخيص", "إصدار وتجديد وتعليق", "licenses"],
  ].forEach(([title, description, page]) => {
    const b = button(
      "↗",
      () =>
        page === "files" && typeof openFileManagerTab === "function"
          ? openFileManagerTab(currentAccount)
          : go(page),
      "quick",
    );
    b.append(el("b", title), el("small", description));
    actions.append(b);
  });
  quick.append(actions);
  content.append(quick);
}
function accounts(content) {
  const create =
    model.user.role === "admin"
      ? button(
          "+ إضافة حساب",
          () =>
            modal(
              "حساب استضافة جديد",
              [
                field("name", "اسم الحساب"),
                field("domain", "الدومين"),
                field(
                  "owner",
                  "المالك",
                  "select",
                  model.users.map((u) => [u.id, u.email]),
                ),
              ],
              (data) => api("/api/accounts", data),
            ),
          "primary",
        )
      : null;
  const node = card(
    "حسابات الاستضافة",
    "حالة الحساب تتحكم في تحرير ملفاته داخل مساحة العمل",
    create,
  );
  if (!model.accounts.length)
    node.append(
      empty("لا توجد حسابات بعد", "أضف حساب الاستضافة الأول من الزر أعلاه."),
    );
  else
    node.append(
      table(
        ["الحساب", "الدومين", "الحالة", "المالك", "إدارة"],
        model.accounts.map((a) => {
          const actions = el("div");
          actions.append(
            button("الملفات ↗", () => {
              currentAccount = a.id;
              if (typeof openFileManagerTab === "function")
                openFileManagerTab(a.id);
              else go("files");
            }),
          );
          if (model.user.role === "admin")
            actions.append(
              button(a.status === "active" ? "تعليق" : "إعادة تفعيل", () =>
                action(async () => {
                  await api("/api/accounts/" + a.id + "/status", {
                    status: a.status === "active" ? "suspended" : "active",
                  });
                  await reload();
                }),
              ),
            );
          return [
            a.name,
            el("span", a.domain, "mono"),
            pill(a.status),
            model.users.find((u) => u.id === a.owner)?.email ||
              model.user.email,
            actions,
          ];
        }),
      ),
    );
  content.append(node);
}
function accountSelect() {
  const l = field(
    "account",
    "حساب الاستضافة",
    "select",
    model.accounts.map((a) => [a.id, a.domain]),
  );
  const s = l.querySelector("select");
  if (model.accounts.some((a) => a.id === currentAccount))
    s.value = currentAccount;
  else currentAccount = s.value;
  s.addEventListener("change", () => {
    currentAccount = s.value;
    render();
  });
  return l;
}
function backups(content) {
  if (!model.accounts.length) {
    content.append(
      empty("لا توجد ملفات لنسخها", "أنشئ حسابًا وأضف ملفات أولًا."),
    );
    return;
  }
  const node = card("نسخ ملفات الحساب", "النسخة تشمل ملفات مساحة الحساب فقط");
  const body = el("div", undefined, "card-body"),
    toolbar = el("div", undefined, "toolbar"),
    list = el("div");
  toolbar.append(
    accountSelect(),
    button(
      "إنشاء نسخة الآن",
      () =>
        action(async () => {
          await api("/api/accounts/" + currentAccount + "/backups", {});
          await load();
          notify("تم إنشاء نسخة احتياطية");
        }),
      "primary",
    ),
  );
  async function load() {
    const values = await api("/api/accounts/" + currentAccount + "/backups");
    list.replaceChildren(
      values.length
        ? table(
            ["معرّف النسخة", "الحجم", "تنزيل"],
            values.map((b) => {
              const a = el("a", "تنزيل ZIP");
              a.href = "/api/accounts/" + currentAccount + "/backups/" + b.id;
              return [el("span", b.id, "mono"), b.bytes + " بايت", a];
            }),
          )
        : empty("لا توجد نسخ احتياطية", "أنشئ أول نسخة من الملفات."),
    );
  }
  body.append(toolbar, list);
  node.append(body);
  content.append(node);
  action(load);
}
function licenses(content) {
  const note = el(
    "p",
    "المنتج الحالي هو madar-panel. مفاتيح التكامل تحفظ على الخادم. مسار الأوامر يدعم منع تكرار الطلبات ويصدر تراخيص موقعة بـ Ed25519.",
    "summary-note",
  );
  content.append(note);
  const create =
    model.user.role === "admin"
      ? button(
          "+ إصدار ترخيص",
          () =>
            modal(
              "إصدار ترخيص مدار",
              [
                field("license_id", "معرّف الترخيص"),
                field("server_id", "معرّف الخادم"),
                field("days", "مدة الترخيص بالأيام", "number"),
              ],
              (data) =>
                api("/api/licenses/commands", {
                  ...data,
                  days: Number(data.days),
                  command_id: crypto.randomUUID(),
                  action: "issue",
                }),
            ),
          "primary",
        )
      : null;
  const node = card("تراخيص مدار", "كل ترخيص مرتبط بمعرّف خادم محدد", create);
  node.append(
    model.licenses.length
      ? table(
          ["الترخيص", "الخادم", "الحالة", "نهاية الصلاحية", "الأوامر"],
          model.licenses.map((l) => {
            const actions = el("div");
            actions.append(
              button("تجديد 30 يومًا", () => sendCommand(l, "renew")),
              button(l.status === "active" ? "تعليق" : "إعادة تفعيل", () =>
                sendCommand(l, l.status === "active" ? "suspend" : "unsuspend"),
              ),
            );
            return [
              el("span", l.id, "mono"),
              el("span", l.server_id, "mono"),
              pill(l.expires < Date.now() / 1000 ? "منتهي" : l.status),
              date(l.expires),
              actions,
            ];
          }),
        )
      : empty("لا توجد تراخيص", "أصدر ترخيصًا لمنتج مدار باستخدام معرّف الخادم."),
  );
  content.append(node);
  const contract = card(
    "واجهة ربط ResellerCenter",
    "POST /api/integration/commands",
  );
  const body = el("div", undefined, "card-body");
  body.append(
    el(
      "p",
      "الأوامر المتاحة: issue · renew · suspend · unsuspend · status",
      "mono",
    ),
    el(
      "p",
      "تحديث البرنامج ينتظر تنفيذ حزم التحديث الموقعة. ربط إضافات ResellerCenter المنشورة يحتاج ضبط عنوان الخدمة ومفتاحها.",
      "muted",
    ),
  );
  contract.append(body);
  content.append(contract);
}
async function sendCommand(license, actionName) {
  await action(async () => {
    await api("/api/licenses/commands", {
      command_id: crypto.randomUUID(),
      action: actionName,
      license_id: license.id,
    });
    await reload();
    notify("تم تنفيذ أمر الترخيص");
  });
}
function users(content) {
  if (model.user.role !== "admin") {
    content.append(
      empty("صلاحيات المسؤول مطلوبة", "إدارة المستخدمين متاحة لمسؤول النظام."),
    );
    return;
  }
  const create = button(
    "+ مستخدم جديد",
    () =>
      modal(
        "إضافة مستخدم",
        [
          field("email", "البريد الإلكتروني", "email"),
          field("password", "كلمة مرور، 12 حرفًا على الأقل", "password"),
          field("role", "الصلاحية", "select", [
            ["customer", "عميل"],
            ["reseller", "موزّع"],
            ["admin", "مسؤول"],
          ]),
        ],
        (data) => api("/api/users", data),
      ),
    "primary",
  );
  const node = card("المستخدمون", "كل حساب يستعرض الملفات التابعة له", create);
  node.append(
    table(
      ["المستخدم", "الصلاحية", "المعرّف"],
      model.users.map((u) => [u.email, pill(u.role), el("span", u.id, "mono")]),
    ),
  );
  content.append(node);
}
function audit(content) {
  const node = card("سجل النشاط", "آخر 25 عملية مسجلة");
  node.append(
    model.audit.length
      ? table(
          ["العملية", "الهدف", "المنفّذ", "التاريخ"],
          model.audit.map((a) => [
            el("span", a.action, "mono"),
            el("span", a.target, "mono"),
            el("span", a.actor, "mono"),
            date(a.created),
          ]),
        )
      : empty("لا يوجد نشاط متاح", "ستظهر العمليات هنا للمسؤول."),
  );
  content.append(node);
}
function features(content) {
  const grid = el("div", undefined, "feature-list");
  model.features.forEach((f) => {
    const node = el("article", undefined, "feature");
    node.append(pill(f.status), el("h3", f.name), el("p", f.detail));
    grid.append(node);
  });
  content.append(grid);
}

function resetMfaLogin() {
  $("#login-form").hidden = false;
  $("#mfa-login-form").hidden = true;
  $("#mfa-login-form").reset();
  $("#mfa-login-error").textContent = "";
}

function showRecoveryCodes(codes) {
  const warning = el("p", "احفظ هذه الرموز في مكان خاص الآن. لن تظهر مرة أخرى؛ كل رمز صالح لاستخدام واحد. لا تشاركها في مراسلات الدعم.", "summary-note");
  const values = el("textarea");
  values.readOnly = true;
  values.setAttribute("aria-label", "رموز الاسترداد الجديدة");
  values.value = codes.join("\n");
  modal("احفظ رموز الاسترداد", [warning, values], async () => {}, {submitLabel: "حفظتها وإغلاق", successMessage: "أُغلقت شاشة الرموز الخاصة."});
}

function security(content) {
  if (!model.security?.supported) {
    content.append(empty("عملية الخدمة الحالية تحتاج تحديثًا", "وحدة الأمان موجودة في المصدر، لكن الخدمة الجارية لا تعلن دعمها. يلزم تحميل الإصدار الجديد عند نقطة الدمج."));
    return;
  }
  const mfaCard = card("المصادقة الثنائية", "إعدادات حساب دخولك الشخصي. تغيير العامل يلغي الجلسات الأخرى ويُدوّر الجلسة الحالية.");
  const mfaBody = el("div", undefined, "card-body");
  const sessionCard = card("جلساتي النشطة", "المعلومات تخص جلساتك وحدك؛ وصف المتصفح يقدمه العميل ولا يثبت هوية جهاز موثوقة.");
  const sessionBody = el("div", undefined, "card-body");
  mfaCard.append(mfaBody); sessionCard.append(sessionBody);
  mfaBody.append(el("p", "جارٍ تحميل حالة الأمان…"));
  content.append(mfaCard, sessionCard);
  let state, sessions = [];

  function stepUp(title, endpoint, options = {}) {
    const password = field("password", "كلمة المرور الحالية", "password");
    password.querySelector("input").autocomplete = "current-password";
    const fields = [el("p", "يتطلب هذا الإجراء إثبات الهوية مجددًا.", "summary-note"), password];
    if (state.mfa_enabled) {
      const code = field("code", "رمز جديد من التطبيق أو رمز استرداد");
      code.querySelector("input").autocomplete = "one-time-code";
      fields.push(code);
    }
    modal(title, fields, async values => {
      const result = await api(endpoint, values);
      if (result.csrf) model.csrf = result.csrf;
      return result;
    }, options);
  }

  function renderMfa() {
    mfaBody.replaceChildren(el("p", state.mfa_enabled ? "الحالة: مفعّلة" : "الحالة: غير مفعّلة", "summary-note"));
    if (state.mfa_enabled) {
      mfaBody.append(el("p", "رموز الاسترداد المتبقية: " + state.recovery_codes_remaining));
      const actions = el("div", undefined, "quick-actions");
      actions.append(
        button("إصدار رموز استرداد جديدة", () => stepUp("استبدال رموز الاسترداد", "/api/security/mfa/recovery-codes", {submitLabel: "استبدال الرموز", successMessage: "أُلغيت الرموز القديمة والجلسات الأخرى."}), "secondary"),
        button("تعطيل المصادقة الثنائية", () => stepUp("تأكيد تعطيل المصادقة الثنائية", "/api/security/mfa/disable", {submitLabel: "تأكيد التعطيل", successMessage: "عُطلت المصادقة الثنائية لهذا الحساب وأُلغيت الجلسات الأخرى."}), "secondary"));
      mfaBody.append(actions);
      return;
    }
    const form = el("form");
    const password = field("password", "أكّد كلمة المرور لبدء الإعداد", "password");
    password.querySelector("input").autocomplete = "current-password";
    const submit = el("button", "بدء إعداد تطبيق المصادقة", "primary");
    submit.type = "submit";
    form.append(password, submit);
    form.addEventListener("submit", event => {
      event.preventDefault();
      submit.disabled = true;
      action(async () => {
        try {
          const setup = await api("/api/security/mfa/setup", Object.fromEntries(new FormData(form)));
          form.reset();
          const hint = el("p", "أضف المفتاح يدويًا في تطبيق المصادقة، ثم أدخل رمزه خلال عشر دقائق. المفتاح لا يفعّل الحماية قبل التحقق، ولا يُرسل إلى خدمة QR خارجية.", "summary-note");
          const secret = field("setup_secret", "مفتاح تطبيق المصادقة الخاص");
          secret.querySelector("input").value = setup.secret;
          secret.querySelector("input").readOnly = true;
          secret.querySelector("input").dir = "ltr";
          const verify = el("form");
          const code = field("code", "رمز تطبيق المصادقة لتأكيد الإعداد");
          code.querySelector("input").autocomplete = "one-time-code";
          code.querySelector("input").pattern = "[0-9]{6}";
          const enable = el("button", "تأكيد الرمز وتفعيل الحماية", "primary"); enable.type = "submit";
          verify.append(code, enable);
          verify.addEventListener("submit", event => {
            event.preventDefault(); enable.disabled = true;
            action(async () => {
              try {
                const result = await api("/api/security/mfa/enable", Object.fromEntries(new FormData(verify)));
                model.csrf = result.csrf;
                await reload();
                showRecoveryCodes(result.recovery_codes);
                notify("فُعّلت المصادقة الثنائية بعد إثبات الرمز وأُلغيت الجلسات الأخرى.");
              } finally { enable.disabled = false; }
            });
          });
          mfaBody.replaceChildren(hint, secret, verify);
        } finally { submit.disabled = false; }
      });
    });
    mfaBody.append(form);
  }

  async function loadSessions(cursor = "") {
    const data = await api("/api/security" + (cursor ? "?cursor=" + encodeURIComponent(cursor) : ""));
    if (!sessionBody.isConnected) return;
    state = data;
    sessions = cursor ? sessions.concat(data.sessions) : data.sessions;
    sessionBody.replaceChildren(table(["المتصفح", "بدء الجلسة", "آخر استخدام", "الانتهاء", ""], sessions.map(session => [
      session.device, date(session.created), date(session.last_seen), date(session.expires),
      session.current ? el("span", "الجلسة الحالية", "pill active") : button("إلغاء الجلسة", () => stepUp("إلغاء الجلسة المحددة", "/api/security/sessions/" + session.public_id + "/revoke", {submitLabel: "إلغاء هذه الجلسة", successMessage: "أُلغيت الجلسة المحددة."})),
    ])));
    if (data.next_cursor) sessionBody.append(button("تحميل جلسات أقدم", () => action(() => loadSessions(data.next_cursor)), "secondary"));
    sessionBody.append(button("إلغاء جميع الجلسات الأخرى", () => stepUp("تأكيد إلغاء الجلسات الأخرى", "/api/security/sessions/revoke-others", {submitLabel: "إلغاء الجلسات الأخرى", successMessage: "أُلغيت الجلسات الأخرى وبقيت الجلسة الحالية."}), "secondary"));
  }
  action(async () => {
    try { await loadSessions(); if (mfaBody.isConnected) renderMfa(); }
    catch (error) {
      mfaBody.replaceChildren(empty("تعذر تحميل حالة الأمان", error.message));
      sessionBody.replaceChildren(empty("تعذر تحميل الجلسات", "أعد تحميل الصفحة بعد معالجة الخطأ."));
      throw error;
    }
  });
}

$("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const b = event.target.querySelector("button");
  b.disabled = true;
  $("#login-error").textContent = "";
  try {
    const raw = Object.fromEntries(new FormData(event.target));
    const ident = (raw.username || raw.email || "").trim();
    const result = await api("/api/login", { username: ident, password: raw.password });
    event.target.reset();
    if (result.mfa_required) {
      $("#login-form").hidden = true;
      $("#mfa-login-form").hidden = false;
      $("#mfa-login-form input").focus();
      return;
    }
    resetMfaLogin();
    await reload();
  } catch (error) {
    $("#login-error").textContent = error.message;
  } finally {
    b.disabled = false;
  }
});
$("#mfa-login-form").addEventListener("submit", async event => {
  event.preventDefault();
  const submit = event.target.querySelector("button[type=submit]");
  submit.disabled = true; $("#mfa-login-error").textContent = "";
  try {
    await api("/api/login/mfa", Object.fromEntries(new FormData(event.target)));
    resetMfaLogin(); await reload();
  } catch (error) { $("#mfa-login-error").textContent = error.message; }
  finally { submit.disabled = false; }
});
$("#cancel-mfa-login").addEventListener("click", () => action(async () => {
  await api("/api/login/cancel", {}); resetMfaLogin();
}));
$("#modal-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const b = event.target.querySelector("button.primary");
  b.disabled = true;
  try {
    const result = await modalSave(Object.fromEntries(new FormData(event.target)));
    $("#modal").close();
    if (result?.logged_out) { showLogin(); return; }
    await reload();
    notify(modalSuccessMessage);
    if (result?.recovery_codes) showRecoveryCodes(result.recovery_codes);
  } catch (error) {
    $("#modal-error").textContent = error.message;
    $("#modal-form").querySelectorAll('input[type=password],input[name=code]').forEach(input => { input.value = ""; });
  } finally {
    b.disabled = false;
  }
});
$("#close-modal").addEventListener("click", () => $("#modal").close());
if ($("#cancel-modal")) {
  $("#cancel-modal").addEventListener("click", () => $("#modal").close());
}
$("#modal").addEventListener("click", (event) => {
  if (event.target === $("#modal")) $("#modal").close();
});
$("#refresh").addEventListener("click", () => action(reload));
$("#logout").addEventListener("click", () =>
  action(async () => {
    await api("/api/logout", {});
    showLogin();
  }),
);
document
  .querySelectorAll("[data-page]")
  .forEach((node) =>
    node.addEventListener("click", () => go(node.dataset.page)),
  );
window.addEventListener("hashchange", () => {
  const page = location.hash.slice(1);
  if (titles[page] && model) {
    currentPage = page;
    render();
  }
});
window.addEventListener("DOMContentLoaded", () => {
  if (titles[location.hash.slice(1)]) currentPage = location.hash.slice(1);
  reload().catch((err) => {
    if (!err || err.status === 401) showLogin();
    else notify(err.message || String(err), true);
  });
});
