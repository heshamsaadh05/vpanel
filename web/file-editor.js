"use strict";

// Vpanel-grade File Manager with Directory Tree, Multi-Select Toolbar, Upload/Download,
// Copy/Move, ZIP Compress/Extract, 3x3 Chmod Matrix, Trash/Restore, and Versioned Code Editor.
function fmIcon(item) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", "18");
  svg.setAttribute("height", "18");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", item.directory ? "#d97706" : item.archive ? "#7c3aed" : item.previewable ? "#059669" : "#315ba5");
  svg.setAttribute("stroke-width", "1.8");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  let paths = [];
  if (item.directory) paths = ["M3 6h6l2 2h10v11H3z"];
  else if (item.archive) paths = ["M4 4h16v16H4z", "M12 4v16", "M10 8h4", "M10 12h4", "M10 16h4"];
  else if (item.previewable) paths = ["M3 5h18v14H3z", "M8.5 10.5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z", "M21 15l-5-5L5 19"];
  else paths = ["M6 3h9l5 5v13H6z", "M14 3v5h5"];
  paths.forEach(d => {
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", d);
    svg.append(p);
  });
  return svg;
}

function files(content) {
  if (!model.accounts.length) {
    content.append(empty("اختر حسابًا لإدارة ملفاته", "أنشئ حساب استضافة أولًا."));
    return;
  }
  if (!model.accounts.some(a => a.id === currentAccount)) currentAccount = model.accounts[0].id;
  const accountId = currentAccount;
  const endpoint = "/api/accounts/" + accountId;
  const fmEndpoint = endpoint + "/fm";

  let currentDir = "public_html";
  let currentEntries = [];
  let selectedPaths = new Set();
  let showHidden = false;
  let searchQuery = "";
  let expectedRevision = null;
  let loadedPath = "";
  let dirty = false;
  let requestId = 0;
  let historyRows = [];

  const shell = card(
    "مدير الملفات",
    "واجهة إدارة ملفات متكاملة: شجرة المجلدات، الرفع والتنزيل، الضغط والاستخراج، الصلاحيات، سلة المهملات، والمحرر بإصداراته.",
    button(
      "فتح مدير الملفات الكامل (تبويب جديد) ↗",
      () =>
        typeof openFileManagerTab === "function"
          ? openFileManagerTab(accountId)
          : window.open("/filemanager?account=" + encodeURIComponent(accountId), "_blank", "noopener"),
      "primary",
    ),
  );
  const body = el("div", undefined, "card-body fm-shell");

  const topBar = el("div", undefined, "fm-topbar");
  const selector = accountSelect();
  const searchInput = el("input");
  searchInput.type = "search";
  searchInput.placeholder = "ابحث بالاسم داخل المجلد…";
  searchInput.className = "fm-search";

  const hiddenWrap = el("label", undefined, "fm-check-label");
  const hiddenCb = el("input");
  hiddenCb.type = "checkbox";
  const hiddenTxt = el("span", "إظهار الملفات المخفية (.dotfiles)");
  hiddenWrap.append(hiddenCb, hiddenTxt);

  const fileUploadInput = el("input");
  fileUploadInput.type = "file";
  fileUploadInput.hidden = true;
  topBar.append(selector, searchInput, hiddenWrap, fileUploadInput);

  const actionBar = el("div", undefined, "fm-toolbar");
  const breadcrumbs = el("div", undefined, "fm-breadcrumbs");
  const layout = el("div", undefined, "fm-layout");
  const treePane = el("aside", undefined, "fm-tree");
  const listPane = el("div", undefined, "fm-main");

  // Versioned Code Editor & Preview Card
  const editorCard = card("المحرر ومعاينة الملفات", "يحفظ إصدارًا قبل كل تعديل ويرفض تعارض المحررين.");
  const editorBody = el("div", undefined, "card-body");
  const pathField = field("path", "مسار الملف المفتوح");
  const pathInput = pathField.querySelector("input");
  pathInput.value = "public_html/index.html";
  pathInput.dir = "ltr";
  const status = el("p", "اختر ملفًا نصيًا للتحرير أو اضغط «+ ملف جديد».", "file-revision-status");
  status.setAttribute("role", "status");
  const editor = el("textarea", undefined, "versioned-editor");
  editor.setAttribute("aria-label", "محتوى الملف");
  editor.dir = "ltr";
  editor.spellcheck = false;
  editor.disabled = true;
  const imagePreview = el("div", undefined, "fm-img-preview");
  imagePreview.hidden = true;
  const historyWrap = el("div");

  const saveBtn = button("حفظ التعديلات", () => action(async () => {
    if (loadedPath !== pathInput.value || !expectedRevision) throw new Error("افتح هذا الملف أو أنشئ ملفًا جديدًا أولًا.");
    saveBtn.disabled = true;
    editor.disabled = true;
    try {
      const result = await api(endpoint + "/files", {
        path: loadedPath, content: editor.value, expected_revision: expectedRevision,
      }, "PUT");
      expectedRevision = result.revision;
      dirty = false;
      status.textContent = "تم التحقق من الحفظ · SHA-256: " + result.revision;
      notify(result.changed ? "تم حفظ الملف وحفظ الإصدار السابق." : "المحتوى مطابق؛ لم ينشأ إصدار جديد.");
      await Promise.all([loadList(), loadHistory()]);
    } finally {
      saveBtn.disabled = false;
      editor.disabled = false;
    }
  }), "primary");
  saveBtn.disabled = true;

  function confirmDiscard() {
    return !dirty || window.confirm("توجد تعديلات غير محفوظة في المحرر. هل تريد متابعة فتح عنصر آخر؟");
  }

  function renderBreadcrumbs() {
    breadcrumbs.replaceChildren();
    const parts = currentDir ? currentDir.split("/") : [];
    const homeBtn = button("home", () => action(() => navigateTo("")), "fm-crumb");
    breadcrumbs.append(homeBtn);
    let accum = "";
    parts.forEach(part => {
      accum = accum ? accum + "/" + part : part;
      const target = accum;
      breadcrumbs.append(el("span", "/"), button(part, () => action(() => navigateTo(target)), "fm-crumb"));
    });
  }

  function renderTreeNodes(nodes, container, depth = 0) {
    nodes.forEach(n => {
      const row = button(n.name, () => action(() => navigateTo(n.path)), "fm-tree-item" + (currentDir === n.path ? " active" : ""));
      row.style.paddingRight = (12 + depth * 14) + "px";
      container.append(row);
      if (n.children && n.children.length) renderTreeNodes(n.children, container, depth + 1);
    });
  }

  async function loadTree() {
    const data = await api(fmEndpoint + "/tree");
    if (!treePane.isConnected) return;
    treePane.replaceChildren(
      el("div", "شجرة المجلدات", "fm-tree-title"),
      button("home (الجذر)", () => action(() => navigateTo("")), "fm-tree-item" + (currentDir === "" ? " active" : ""))
    );
    if (data.children) renderTreeNodes(data.children, treePane, 1);
  }

  function singleSelected() {
    if (selectedPaths.size !== 1) throw new Error("اختر عنصرًا واحدًا فقط لهذه العملية.");
    return Array.from(selectedPaths)[0];
  }

  function requireSelected() {
    if (!selectedPaths.size) throw new Error("حدد ملفًا أو مجلدًا واحدًا على الأقل.");
    return Array.from(selectedPaths);
  }

  function openChmodModal(targetPath, currentMode = "0644") {
    let val = parseInt(currentMode, 8) || 0o644;
    const grid = el("div", undefined, "fm-chmod-grid");
    const modeLabel = el("p", "القيمة الرقمية: " + currentMode, "summary-note");
    const bits = [
      ["المالك (User)", [0o400, 0o200, 0o100]],
      ["المجموعة (Group)", [0o040, 0o020, 0o010]],
      ["الآخرون (World)", [0o004, 0o002, 0o001]],
    ];
    const permNames = ["قراءة (R)", "كتابة (W)", "تنفيذ (X)"];
    function computeStr() {
      return "0" + val.toString(8).padStart(3, "0");
    }
    bits.forEach(([label, masks]) => {
      const col = el("div", undefined, "fm-chmod-col");
      col.append(el("b", label));
      masks.forEach((mask, idx) => {
        const lbl = el("label", undefined, "fm-check-label");
        const cb = el("input");
        cb.type = "checkbox";
        cb.checked = Boolean(val & mask);
        cb.addEventListener("change", () => {
          val = cb.checked ? (val | mask) : (val & ~mask);
          modeLabel.textContent = "القيمة الرقمية: " + computeStr();
        });
        lbl.append(cb, el("span", permNames[idx]));
        col.append(lbl);
      });
      grid.append(col);
    });
    modal(
      "تعديل الصلاحيات: " + targetPath,
      [grid, modeLabel],
      () => api(fmEndpoint + "/chmod", { path: targetPath, mode: computeStr() }),
      { submitLabel: "حفظ الصلاحيات", successMessage: "تم تحديث صلاحيات العنصر." }
    );
  }

  async function openEntry(item) {
    if (item.directory) {
      await navigateTo(item.path);
      return;
    }
    if (item.previewable) {
      imagePreview.hidden = false;
      const img = el("img");
      img.src = fmEndpoint + "/download?path=" + encodeURIComponent(item.path) + "&inline=true";
      img.alt = item.name;
      imagePreview.replaceChildren(el("p", "معاينة الصورة: " + item.path, "summary-note"), img);
      if (!item.editable) {
        editor.disabled = true;
        saveBtn.disabled = true;
        return;
      }
    } else {
      imagePreview.hidden = true;
    }
    if (!confirmDiscard()) return;
    const generation = ++requestId;
    const value = await api(endpoint + "/files?path=" + encodeURIComponent(item.path));
    if (!body.isConnected || generation !== requestId) return;
    pathInput.value = item.path;
    editor.value = value.content;
    expectedRevision = value.revision;
    loadedPath = item.path;
    editor.disabled = false;
    saveBtn.disabled = false;
    dirty = false;
    status.textContent = "الإصدار المفتوح · SHA-256: " + value.revision;
    await loadHistory();
    editorCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  async function loadList() {
    renderBreadcrumbs();
    const res = await api(
      fmEndpoint + "/list?path=" + encodeURIComponent(currentDir) +
      "&show_hidden=" + (showHidden ? "true" : "false") +
      "&q=" + encodeURIComponent(searchQuery)
    );
    if (!listPane.isConnected) return;
    currentEntries = res.entries;
    selectedPaths = new Set(Array.from(selectedPaths).filter(p => currentEntries.some(e => e.path === p)));

    const selectAll = el("input");
    selectAll.type = "checkbox";
    selectAll.checked = currentEntries.length > 0 && selectedPaths.size === currentEntries.length;
    selectAll.addEventListener("change", () => {
      if (selectAll.checked) currentEntries.forEach(e => selectedPaths.add(e.path));
      else selectedPaths.clear();
      renderTable();
    });

    function renderTable() {
      const rows = currentEntries.map(item => {
        const cb = el("input");
        cb.type = "checkbox";
        cb.checked = selectedPaths.has(item.path);
        cb.addEventListener("change", () => {
          if (cb.checked) selectedPaths.add(item.path);
          else selectedPaths.delete(item.path);
        });
        const nameBtn = button("", () => action(() => openEntry(item)), "fm-name-btn");
        nameBtn.append(fmIcon(item), el("span", searchQuery ? item.path : item.name));

        const acts = el("div", undefined, "row-actions");
        if (item.directory) {
          acts.append(button("فتح", () => action(() => navigateTo(item.path))));
        } else {
          if (item.editable || item.previewable) {
            acts.append(button(item.previewable && !item.editable ? "معاينة" : "تحرير", () => action(() => openEntry(item))));
          }
          const dl = el("a", "تنزيل", "link-button");
          dl.href = fmEndpoint + "/download?path=" + encodeURIComponent(item.path);
          acts.append(dl);
        }
        if (item.archive) {
          acts.append(button("استخراج", () => action(async () => {
            const dest = field("destination_dir", "مجلد الاستخراج");
            dest.querySelector("input").value = currentDir || "public_html";
            dest.querySelector("input").dir = "ltr";
            modal("استخراج الأرشيف: " + item.name, [dest], async form => {
              await api(fmEndpoint + "/extract", { archive_path: item.path, destination_dir: form.destination_dir });
              await Promise.all([loadTree(), loadList()]);
            }, { submitLabel: "استخراج", successMessage: "تم استخراج الأرشيف بأمان." });
          })));
        }
        acts.append(button("صلاحيات", () => openChmodModal(item.path, item.mode)));

        return [
          cb,
          nameBtn,
          item.directory ? "مجلد" : (typeof formatBytes === "function" ? formatBytes(item.bytes) : item.bytes + " B"),
          el("span", item.mode, "mono"),
          date(item.mtime),
          acts,
        ];
      });
      listPane.replaceChildren(
        rows.length
          ? table([selectAll, "الاسم", "الحجم", "الصلاحيات", "آخر تعديل", "الإجراءات"], rows)
          : empty("المجلد فارغ", "ارفع ملفًا أو أنشئ ملفًا/مجلدًا جديدًا من الشريط أعلاه.")
      );
    }
    renderTable();
  }

  async function navigateTo(dirPath) {
    currentDir = dirPath;
    selectedPaths.clear();
    await Promise.all([loadTree(), loadList()]);
  }

  async function openTrashModal() {
    const res = await api(fmEndpoint + "/trash");
    if (!res.items.length) {
      notify("سلة المهملات فارغة.");
      return;
    }
    const wrap = el("div");
    wrap.append(
      table(["المسار الأصلي", "الحجم", "استعادة / حذف"], res.items.map(t => {
        const rowActs = el("div", undefined, "row-actions");
        rowActs.append(
          button("استعادة", () => action(async () => {
            await api(fmEndpoint + "/trash/restore", { trash_id: t.trash_id });
            $("#modal").close();
            await Promise.all([loadTree(), loadList()]);
            notify("تمت استعادة: " + t.original_path);
          })),
          button("حذف نهائي", () => action(async () => {
            await api(fmEndpoint + "/trash?trash_id=" + encodeURIComponent(t.trash_id), undefined, "DELETE");
            $("#modal").close();
            notify("تم الحذف النهائي.");
          }))
        );
        return [el("span", t.original_path, "mono"), String(t.bytes) + " B", rowActs];
      }))
    );
    modal("سلة المهملات (" + res.items.length + ")", [wrap], () => api(fmEndpoint + "/trash", undefined, "DELETE"),
      { submitLabel: "إفراغ السلة نهائيًا", successMessage: "تم إفراغ سلة المهملات." });
  }

  // Toolbar Actions (exact Vpanel File Manager controls)
  actionBar.append(
    button("+ ملف", () => {
      const f = field("path", "اسم ومسار الملف الجديد");
      f.querySelector("input").value = (currentDir ? currentDir + "/" : "") + "new-file.txt";
      f.querySelector("input").dir = "ltr";
      modal("إنشاء ملف جديد", [f], async form => {
        await api(endpoint + "/files", { path: form.path, content: "", expected_revision: "missing" }, "PUT");
        await loadList();
      }, { submitLabel: "إنشاء الملف", successMessage: "تم إنشاء الملف." });
    }, "primary"),
    button("+ مجلد", () => {
      const d = field("path", "اسم ومسار المجلد الجديد");
      d.querySelector("input").value = (currentDir ? currentDir + "/" : "") + "new-folder";
      d.querySelector("input").dir = "ltr";
      modal("إنشاء مجلد جديد", [d], async form => {
        await api(endpoint + "/files/mkdir", form);
        await Promise.all([loadTree(), loadList()]);
      }, { submitLabel: "إنشاء المجلد", successMessage: "تم إنشاء المجلد." });
    }, "secondary"),
    button("رفع ملف", () => fileUploadInput.click(), "secondary"),
    button("نسخ", () => action(() => {
      const paths = requireSelected();
      const dest = field("destination_dir", "المجلد الهدف للنسخ");
      dest.querySelector("input").value = currentDir || "public_html";
      dest.querySelector("input").dir = "ltr";
      modal("نسخ " + paths.length + " عنصر", [dest], async form => {
        await api(fmEndpoint + "/copy", { paths, destination_dir: form.destination_dir });
        await Promise.all([loadTree(), loadList()]);
      }, { submitLabel: "نسخ", successMessage: "تم النسخ بنجاح." });
    }), "secondary"),
    button("نقل", () => action(() => {
      const paths = requireSelected();
      const dest = field("destination_dir", "المجلد الهدف للنقل");
      dest.querySelector("input").value = currentDir || "public_html";
      dest.querySelector("input").dir = "ltr";
      modal("نقل " + paths.length + " عنصر", [dest], async form => {
        await api(fmEndpoint + "/move", { paths, destination_dir: form.destination_dir });
        await Promise.all([loadTree(), loadList()]);
      }, { submitLabel: "نقل", successMessage: "تم النقل بنجاح." });
    }), "secondary"),
    button("إعادة تسمية", () => action(() => {
      const src = singleSelected();
      const np = field("new_path", "المسار الجديد");
      np.querySelector("input").value = src;
      np.querySelector("input").dir = "ltr";
      modal("إعادة تسمية: " + src, [np], async form => {
        await api(endpoint + "/files/rename", { old_path: src, new_path: form.new_path });
        await Promise.all([loadTree(), loadList()]);
      }, { submitLabel: "تطبيق التسمية", successMessage: "تمت إعادة التسمية." });
    }), "secondary"),
    button("ضغط ZIP", () => action(() => {
      const paths = requireSelected();
      const arch = field("archive_path", "مسار ملف ZIP الناتج");
      arch.querySelector("input").value = (currentDir ? currentDir + "/" : "") + "archive.zip";
      arch.querySelector("input").dir = "ltr";
      modal("ضغط " + paths.length + " عنصر في ZIP", [arch], async form => {
        await api(fmEndpoint + "/compress", { paths, archive_path: form.archive_path });
        await loadList();
      }, { submitLabel: "إنشاء ZIP", successMessage: "تم إنشاء ملف ZIP." });
    }), "secondary"),
    button("صلاحيات", () => action(() => {
      const target = singleSelected();
      const item = currentEntries.find(e => e.path === target);
      openChmodModal(target, item ? item.mode : "0644");
    }), "secondary"),
    button("حذف للسلة", () => action(async () => {
      const paths = requireSelected();
      if (!window.confirm("نقل " + paths.length + " عنصر إلى سلة المهملات؟")) return;
      await api(fmEndpoint + "/trash", { paths });
      selectedPaths.clear();
      await Promise.all([loadTree(), loadList()]);
      notify("تم نقل العناصر المحددة إلى سلة المهملات.");
    }), "secondary"),
    button("سلة المهملات", () => action(openTrashModal), "secondary")
  );

  fileUploadInput.addEventListener("change", () => {
    const file = fileUploadInput.files && fileUploadInput.files[0];
    if (!file) return;
    action(async () => {
      const buf = await file.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let bin = "";
      for (let i = 0; i < bytes.length; i += 8192) {
        bin += String.fromCharCode(...bytes.subarray(i, i + 8192));
      }
      await api(fmEndpoint + "/upload", {
        dir_path: currentDir,
        filename: file.name,
        content_base64: btoa(bin),
        overwrite: true,
      });
      fileUploadInput.value = "";
      await loadList();
      notify("تم رفع الملف: " + file.name);
    });
  });

  hiddenCb.addEventListener("change", () => {
    showHidden = hiddenCb.checked;
    action(loadList);
  });
  searchInput.addEventListener("input", () => {
    searchQuery = searchInput.value;
    action(loadList);
  });

  async function restorePlan(row) {
    if (!confirmDiscard()) return;
    const url = endpoint + "/file-revisions/" + row.id;
    const plan = await api(url + "/restore-plan");
    const summary = el("p", "استعادة ملف واحد: " + plan.path + " · " + plan.bytes + " بايت. ستُحفظ نسخة من الملف الحالي قبل الاستبدال.", "summary-note");
    const confirmation = field("confirm_path", "اكتب مسار الملف لتأكيد الاستعادة: " + plan.path);
    confirmation.querySelector("input").dir = "ltr";
    modal("معاينة استعادة إصدار الملف", [summary, confirmation], async values => {
      await api(url + "/restore", { expected_revision: plan.current_revision, confirm_path: values.confirm_path });
      dirty = false;
      await loadList();
    }, { submitLabel: "استعادة الإصدار", successMessage: "استُعيد الملف بنجاح." });
  }

  async function loadHistory(cursor = "") {
    const requestedPath = pathInput.value;
    const response = await api(endpoint + "/file-revisions?path=" + encodeURIComponent(requestedPath) +
      (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""));
    if (!editorBody.isConnected || pathInput.value !== requestedPath) return;
    historyRows = cursor ? historyRows.concat(response.items) : response.items;
    historyWrap.replaceChildren(
      el("h3", "سجل إصدارات الملف"),
      historyRows.length ? table(
        ["تاريخ الحفظ", "الحجم", "SHA-256 السابق", ""],
        historyRows.map(row => [
          date(row.created),
          row.before_bytes + " بايت",
          el("span", row.before_hash.slice(0, 16) + "…", "mono"),
          button("استعادة", () => action(() => restorePlan(row))),
        ])
      ) : empty("لا توجد إصدارات سابقة", "يُحفظ إصدار تلقائي قبل كل تعديل.")
    );
  }

  pathInput.addEventListener("input", () => { saveBtn.disabled = pathInput.value !== loadedPath; });
  editor.addEventListener("input", () => { dirty = true; });

  const edBar = el("div", undefined, "toolbar");
  edBar.append(
    pathField,
    button("فتح من المسار", () => action(() => openEntry({ path: pathInput.value, name: pathInput.value.split("/").pop(), directory: false, editable: true, previewable: false })), "secondary"),
    saveBtn,
    button("سجل الإصدارات", () => action(() => loadHistory()), "secondary")
  );
  editorBody.append(edBar, status, imagePreview, editor, historyWrap);
  editorCard.append(editorBody);

  layout.append(treePane, listPane);
  body.append(topBar, actionBar, breadcrumbs, layout);
  shell.append(body);
  content.append(shell, editorCard);
  action(() => Promise.all([loadTree(), loadList()]));
}
