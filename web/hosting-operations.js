"use strict";

// Shared by the two consoles. Keep requests scoped to the account captured by
// each view; never render arbitrary worker payloads, credentials or raw errors.
window.HostingOperations = (() => {
  const node = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = String(text);
    if (cls) n.className = cls;
    return n;
  };
  const states = {
    queued: "في الانتظار", running: "قيد التنفيذ", succeeded: "نجحت",
    failed: "فشلت", rolled_back: "تم التراجع", cancelled: "ملغاة",
  };
  const stamp = ts => ts ? new Date(ts * 1000).toLocaleString("ar-EG") : "—";
  const number = n => Number(n || 0).toLocaleString("en-US");
  const mib = n => number(n) + " MiB";
  function btn(label, handler) {
    const b = node("button", label); b.type = "button";
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await handler(); } finally { b.disabled = false; }
    });
    return b;
  }
  function select(label, values, value) {
    const wrap = node("label", label), input = node("select");
    values.forEach(([id, text]) => {
      const option = node("option", text); option.value = id; input.append(option);
    });
    if (values.some(([id]) => id === value)) input.value = value;
    wrap.append(input); return { wrap, input };
  }
  function grid(headers, rows) {
    const wrap = node("div", undefined, "ops-table-wrap"), t = node("table");
    const head = node("thead"), tr = node("tr"), body = node("tbody");
    headers.forEach(h => tr.append(node("th", h))); head.append(tr);
    rows.forEach(row => {
      const r = node("tr");
      row.forEach(value => {
        const cell = node("td"); cell.append(value instanceof Node ? value : node("span", value ?? "—")); r.append(cell);
      }); body.append(r);
    });
    if (!rows.length) {
      const r = node("tr"), cell = node("td", "لا توجد سجلات لهذه الخيارات.");
      cell.colSpan = headers.length; r.append(cell); body.append(r);
    }
    t.append(head, body); wrap.append(t); return wrap;
  }
  function shell(host, title, description) {
    const root = node("section", undefined, "hosting-operations"); root.dir = "rtl";
    const status = node("p", "", "ops-status"); status.role = "status";
    const error = node("p", "", "ops-error"); error.role = "alert";
    root.append(node("h2", title), node("p", description, "ops-muted"), status, error); host.append(root);
    const report = text => { status.textContent = text; error.textContent = ""; };
    const run = async fn => {
      error.textContent = "";
      try { return await fn(); }
      catch (e) { if (root.isConnected) { status.textContent = ""; error.textContent = e.message || "تعذر إكمال الطلب؛ حدّث البيانات وحاول مجددًا."; } }
    };
    return { root, report, run };
  }
  const supported = v => {
    const [major, minor] = String(v || "0").split(".").map(Number);
    return major > 0 || minor >= 4;
  };
  function requireService(host, version) {
    if (supported(version)) return true;
    const n = node("p", "تحتاج هذه الصفحة إلى خدمة 0.4.0 أو أحدث. العملية الحالية لم تُحمّل خدمات المهام والحصص بعد.", "hosting-operations");
    host.append(n); return false;
  }
  function accountPicker(accounts, value, all) {
    return select("حساب الاستضافة", [
      ...(all ? [["", "جميع الحسابات وموارد النظام"]] : []),
      ...accounts.map(a => [a.id, a.domain]),
    ], value);
  }
  function mountJobs(host, options) {
    if (!requireService(host, options.version)) return;
    const { request, accounts, allowAll = false } = options;
    const { root, report, run } = shell(host, "المهام والعمليات", "آخر 100 مهمة مطابقة للمرشحات. انتظار المهمة لا يعني تنفيذها؛ التنفيذ يحتاج دورة worker. يمكن إلغاء المهام المنتظرة فقط.");
    if (!allowAll && !accounts.length) { root.append(node("p", "لا يوجد حساب استضافة متاح.")); return; }
    const picker = accountPicker(accounts, options.accountId || "", allowAll);
    const filter = select("حالة المهمة", [["", "كل الحالات"], ...Object.entries(states)], "");
    const toolbar = node("div", undefined, "ops-toolbar"), listing = node("div"), detail = node("div");
    let generation = 0;
    const active = () => root.isConnected;
    async function showDetail(id) {
      const ticket = ++generation;
      const job = await request("/api/jobs/" + encodeURIComponent(id));
      if (!active() || ticket !== generation) return;
      detail.replaceChildren(node("h3", "تفاصيل المهمة"), grid(["الحقل", "القيمة"], [
        ["المعرّف", job.id], ["النوع", job.job_type], ["الحالة", states[job.state] || job.state],
        ["المحاولات", number(job.attempts) + " / " + number(job.max_attempts)],
        ["الإنشاء", stamp(job.created)], ["بدء التنفيذ", stamp(job.started_at)],
        ["النهاية", stamp(job.finished_at)], ["المحاولة التالية", job.state === "queued" ? stamp(job.next_run_at) : "—"],
        ["نسخة الملفات الناتجة", job.result?.backup_id || "—"],
      ]));
      if (job.error_message) detail.append(node("p", "سُجل خطأ أثناء التنفيذ. راجع سجل الخادم الخاص للتفاصيل.", "ops-error"));
      if (job.state === "queued") {
        const confirm = node("div", undefined, "ops-confirm");
        confirm.append(node("p", "هل تريد إلغاء هذه المهمة المنتظرة؟ لن يؤثر ذلك على المهام الأخرى."),
          btn("تأكيد إلغاء المهمة", () => run(async () => {
            const result = await request("/api/jobs/" + encodeURIComponent(id) + "/cancel", {});
            if (result.state !== "cancelled") throw new Error("لم يؤكد الخادم إلغاء المهمة.");
            await load(); report("تم إلغاء المهمة وتحديث القائمة.");
          })));
        detail.append(confirm);
      }
      detail.append(btn("تحديث تفاصيل المهمة", () => run(() => showDetail(id))));
    }
    async function load() {
      const ticket = ++generation;
      const query = new URLSearchParams();
      if (picker.input.value) query.set("account_id", picker.input.value);
      if (filter.input.value) query.set("state", filter.input.value);
      detail.replaceChildren(); report("جارٍ تحميل المهام…");
      const data = await request("/api/jobs?" + query.toString());
      if (!active() || ticket !== generation) return;
      listing.replaceChildren(grid(["النوع", "الحساب", "الحالة", "المحاولات", "الإنشاء", ""], (data.items || []).map(j => [
        j.job_type, accounts.find(a => a.id === j.account_id)?.domain || "مورد نظام",
        states[j.state] || j.state, number(j.attempts) + "/" + number(j.max_attempts), stamp(j.created),
        btn("تفاصيل", () => run(() => showDetail(j.id))),
      ])));
      report("عدد المهام المعروضة: " + data.items.length + " (الحد الأقصى 100).");
    }
    picker.input.addEventListener("change", () => {
      options.onAccountChange?.(picker.input.value); run(load);
    });
    filter.input.addEventListener("change", () => run(load));
    toolbar.append(picker.wrap, filter.wrap, btn("تحديث المهام", () => run(load)));
    root.append(toolbar, listing, detail); run(load);
  }
  function mountResources(host, options) {
    if (!requireService(host, options.version)) return;
    const { request, accounts } = options;
    const { root, report, run } = shell(host, "موارد الحساب والتزامن", "القرص قياس لملفات مساحة العمل. حدود الباقة وتخصيص الموزع بيانات محلية؛ ليست حصص نظام تشغيل أو قياسًا حيًا للبريد والترافيك. تطابق الحالة لا يثبت تشغيل خدمة Linux.");
    if (!accounts.length) { root.append(node("p", "لا يوجد حساب استضافة متاح.")); return; }
    const picker = accountPicker(accounts, options.accountId, false), out = node("div");
    const toolbar = node("div", undefined, "ops-toolbar"); let generation = 0;
    async function load(refresh = false) {
      const id = picker.input.value, ticket = ++generation;
      out.replaceChildren(); report("جارٍ قراءة موارد الحساب…");
      const quotaPath = "/api/accounts/" + encodeURIComponent(id) + "/quota";
      const quotaRequest = refresh ? request(quotaPath + "/refresh", {}) : request(quotaPath);
      const [quota, resources] = await Promise.all([
        quotaRequest.catch(e => { if (e.status === 404) return null; throw e; }),
        request("/api/resource-states?account_id=" + encodeURIComponent(id)),
      ]);
      if (!root.isConnected || ticket !== generation) return;
      const blocks = [node("h3", "الحصة المخصصة")];
      if (!quota) blocks.push(node("p", "لم تُعيّن باقة لهذا الحساب بعد. عيّنها من VHM ← Packages."));
      else blocks.push(grid(["المورد", "الاستخدام المسجل", "الحد"], [
        ["ملفات القرص", number(quota.disk_bytes_used) + " بايت (" + (quota.disk_bytes_used / 1048576).toFixed(3) + " MiB)", mib(quota.disk_mb_limit)],
        ["الترافيك", "غير مقاس هنا", mib(quota.bandwidth_mb_limit)],
        ["النطاقات", number(quota.domains_used), number(quota.max_domains)],
        ["قواعد البيانات", number(quota.databases_used), number(quota.max_databases)],
        ["البريد", number(quota.emails_used), number(quota.max_emails)],
        ["النسخ", number(quota.backups_used), number(quota.max_backups)],
      ]), node("p", "آخر تحديث لسجل الحصة: " + stamp(quota.updated), "ops-muted"));
      blocks.push(node("h3", "الحالة المرغوبة والمرصودة"), grid(["المورد", "النوع", "التطابق", "المرغوبة", "المرصودة", "آخر تحديث"],
        resources.items.map(s => [s.resource_key, s.resource_type, s.in_sync ? "متطابق" : "غير متطابق · " + s.sync_status,
          number(s.desired_version), number(s.observed_version), stamp(s.updated)])));
      out.replaceChildren(...blocks);
      report(refresh && quota ? "أُعيد قياس ملفات الحساب وحُدث سجل الحصة." : "تمت قراءة الموارد من الخادم.");
    }
    picker.input.addEventListener("change", () => {
      options.onAccountChange?.(picker.input.value); run(() => load());
    });
    toolbar.append(picker.wrap, btn("تحديث العرض", () => run(() => load())), btn("إعادة قياس ملفات القرص", () => run(() => load(true))));
    root.append(toolbar, out); run(() => load());
  }
  function mountAllocations(host, options) {
    if (!requireService(host, options.version)) return;
    const { request, users } = options;
    const { root, report, run } = shell(host, "تخصيص حصص الموزعين", "تُحجز موارد الباقات المرتبطة بالموزع من هذا الرصيد. تعليق التخصيص يمنع تعيين باقات جديدة له؛ لا يوقف مواقع أو خدمات الخادم.");
    const resellers = users.filter(u => u.role === "reseller");
    if (!resellers.length) { root.append(node("p", "أنشئ مستخدمًا بدور Reseller أولًا.")); return; }
    const picker = select("الموزّع", resellers.map(u => [u.id, u.email]), resellers[0].id), out = node("div");
    let generation = 0;
    async function load() {
      const id = picker.input.value, ticket = ++generation;
      out.replaceChildren(); report("جارٍ قراءة التخصيص…");
      const current = await request("/api/resellers/" + encodeURIComponent(id) + "/allocation").catch(e => { if (e.status === 404) return null; throw e; });
      if (!root.isConnected || ticket !== generation) return;
      const form = node("form"), fields = node("div", undefined, "ops-fields");
      const specs = [["max_accounts", "حد الحسابات", 1, 10000, 10], ["max_disk_mb", "رصيد القرص (MiB)", 10, 10485760, 10240],
        ["max_bandwidth_mb", "رصيد الترافيك (MiB)", 100, 104857600, 102400]];
      specs.forEach(([name, label, min, max, fallback]) => {
        const wrap = node("label", label), input = node("input");
        Object.assign(input, { name, type: "number", min: String(min), max: String(max), step: "1", required: true, value: String(current?.[name] ?? fallback) });
        wrap.append(input); fields.append(wrap);
      });
      const status = select("حالة التخصيص", [["active", "نشط"], ["suspended", "معلق"]], current?.status || "active");
      status.input.name = "status"; fields.append(status.wrap);
      const submit = node("button", "حفظ تخصيص الموزّع"); submit.type = "submit";
      form.append(fields, submit);
      form.addEventListener("submit", event => {
        event.preventDefault(); submit.disabled = true;
        run(async () => {
          const data = Object.fromEntries(new FormData(form));
          specs.forEach(([key]) => { data[key] = Number(data[key]); });
          await request("/api/resellers/" + encodeURIComponent(id) + "/allocation", data, "PUT");
          if (!root.isConnected || picker.input.value !== id) return;
          await load(); report("حُفظ التخصيص وأُعيدت قراءته من الخادم.");
        }).finally(() => { submit.disabled = false; });
      });
      out.replaceChildren(node("p", current ? "التخصيص الحالي محفوظ." : "لا يوجد تخصيص محفوظ بعد."), grid(["المورد", "المحجوز", "الرصيد الحالي"], [
        ["الحسابات", number(current?.accounts_used), current ? number(current.max_accounts) : "—"],
        ["القرص", mib(current?.disk_mb_allocated), current ? mib(current.max_disk_mb) : "—"],
        ["الترافيك", mib(current?.bandwidth_mb_allocated), current ? mib(current.max_bandwidth_mb) : "—"],
      ]), form); report("");
    }
    picker.input.addEventListener("change", () => run(load));
    root.append(picker.wrap, out); run(load);
  }
  function mountRecoveryReview(host, options) {
    const { request, accounts } = options;
    const { root, report, run } = shell(host, "مراجعة تعافي النسخ", "للمسؤول فقط. افحص الملفات والمهام أولًا، ثم أكّد الإجراء المقترح بكتابة الدومين ومعرّف المهمة. لا تُحذف الملفات أو تُعتمد تلقائيًا، ولا تعني إعادة الجدولة تنفيذ المهمة.");
    if (!accounts.length) { root.append(node("p", "لا يوجد حساب متاح للمراجعة.")); return; }
    const picker = accountPicker(accounts, "", false), list = node("div"), detail = node("div");
    const toolbar = node("div", undefined, "ops-toolbar"); let generation = 0;
    const endpoint = id => "/api/admin/backup-recovery/" + encodeURIComponent(id);
    const live = ticket => root.isConnected && ticket === generation;
    async function inspect(id, filename) {
      const ticket = ++generation;
      detail.replaceChildren(); report("جارٍ قراءة البيان وحساب البصمة…");
      const info = await request(endpoint(id) + "/artifacts/" + encodeURIComponent(filename));
      if (!live(ticket)) return;
      detail.replaceChildren(node("h3", "فحص ملف بلا سجل"), node("p", info.notice, "ops-muted"), grid(["الحقل", "القيمة"], [
        ["الملف", info.filename], ["SHA-256 المحسوبة", info.sha256],
        ["عدد الملفات المعلن في البيان", number(info.declared_file_count)],
        ["حجم المحتوى المعلن (بايت)", number(info.declared_total_bytes)],
        ["تحقق كامل من المحتوى", info.contents_verified ? "نعم" : "لا؛ لم يُعتمد الأرشيف"],
      ])); report("اكتملت قراءة البيان. بقي الملف محفوظًا دون تغيير.");
    }
    async function preview(id, jobId) {
      const ticket = ++generation;
      detail.replaceChildren(); report("جارٍ إعادة التحقق من المهمة والملفات…");
      const plan = await request(endpoint(id) + "/jobs/" + encodeURIComponent(jobId) + "/plan");
      if (!live(ticket)) return;
      const complete = plan.mode === "complete_checkpoint";
      const form = node("form", undefined, "ops-confirm"), fields = node("div", undefined, "ops-fields");
      for (const [name, label, maxLength] of [["confirm_domain", "اكتب الدومين للتأكيد", 253], ["confirm_job_id", "اكتب معرّف المهمة للتأكيد", 64]]) {
        const wrap = node("label", label), input = node("input");
        Object.assign(input, { name, required: true, maxLength, autocomplete: "off" });
        wrap.append(input); fields.append(wrap);
      }
      const submit = node("button", complete ? "تأكيد إتمام النتيجة المحفوظة" : "تأكيد منح محاولة واحدة"); submit.type = "submit";
      form.append(fields, submit);
      form.addEventListener("submit", event => {
        event.preventDefault(); submit.disabled = true;
        run(async () => {
          if (!live(ticket)) throw new Error("تغيّر سياق المراجعة؛ أعد المعاينة.");
          const result = await request(endpoint(id) + "/jobs/" + encodeURIComponent(jobId) + "/resolve", {
            ...Object.fromEntries(new FormData(form)), plan_digest: plan.plan_digest,
          });
          const persisted = await request("/api/jobs/" + encodeURIComponent(jobId));
          if (persisted.state !== result.job.state) throw new Error("تغيّرت حالة المهمة؛ حدّث القائمة لرؤية نتيجتها الحالية.");
          if (!live(ticket)) return;
          await load();
          if (root.isConnected && picker.input.value === id) report(complete ? "ثُبت إتمام المهمة باستخدام النسخة المحققة نفسها دون إنشاء نسخة جديدة." : "مُنحت محاولة واحدة وأُعيدت المهمة للانتظار؛ لم تُنفذ نسخة من هذه الشاشة.");
        }).finally(() => { submit.disabled = false; });
      });
      detail.replaceChildren(node("h3", "معاينة الإجراء"), node("p", complete
        ? "سيُثبت نجاح المهمة بعد التحقق الكامل من النسخة المسجلة. لا إنشاء أو استعادة أو حذف ملفات."
        : "ستُمنح المهمة محاولة إضافية واحدة مع بقاء سجل المحاولات. التنفيذ لاحقًا عبر العامل، مع إعادة فحص الصلاحيات."),
        grid(["الحقل", "القيمة"], [["الدومين", plan.domain], ["معرّف المهمة", plan.job_id],
          ["النسخة المحفوظة", plan.backup_id || "لا توجد نتيجة محفوظة"], ["المحاولات السابقة", number(plan.attempts)]]), form);
      report("اكتملت المعاينة؛ يلزم التأكيد الصريح لتنفيذ الإجراء.");
    }
    async function load() {
      const ticket = ++generation, id = picker.input.value;
      list.replaceChildren(); detail.replaceChildren(); report("جارٍ قراءة ملفات ومهام الحساب…");
      let data;
      try { data = await request(endpoint(id)); }
      catch (error) {
        if (error.status === 404) throw new Error("خدمة المراجعة غير متاحة في العملية الحالية أو أزيل الحساب. حدّث الخدمة والبيانات.");
        throw error;
      }
      if (!live(ticket)) return;
      list.replaceChildren(node("h3", "ملفات ZIP بلا سجل"),
        node("p", "الجرد محدود إلى " + data.scan_limit + " مدخل مجلد. لا يقرأ محتويات الملفات حتى طلب الفحص.", "ops-muted"),
        grid(["اسم الملف", "الإجراء"], data.orphans.map(file => [file.filename,
          file.inspectable ? btn("قراءة البيان والبصمة", () => run(() => inspect(id, file.filename))) : "الاسم يحتاج مراجعة محلية"])),
        node("h3", "مهام الإنشاء الفاشلة أو قيد التنفيذ"),
        node("p", "حتى " + data.job_limit + " مهمة. المعاينة ترفض المهمة ذات المهلة أو القفل النشط.", "ops-muted"),
        grid(["المعرّف", "الحالة", "المحاولات", "نتيجة محفوظة", "الإجراء"], data.jobs.map(job => [job.id,
          states[job.state] || job.state, number(job.attempts) + "/" + number(job.max_attempts), job.has_result ? "نعم" : "لا",
          btn("معاينة الحل", () => run(() => preview(id, job.id)))])));
      report(data.truncated ? "الجرد غير مكتمل لكثرة الملفات؛ تُمنع إعادة الإنشاء حتى الفحص المحلي." : "تم الجرد للقراءة فقط؛ لم تتغير الملفات أو المهام.");
    }
    picker.input.addEventListener("change", () => run(load));
    toolbar.append(picker.wrap, btn("تحديث المراجعة", () => run(load)));
    root.append(toolbar, list, detail); run(load);
  }
  return { mountJobs, mountResources, mountAllocations, mountRecoveryReview };
})();
