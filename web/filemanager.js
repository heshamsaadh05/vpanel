"use strict";

const $ = (s) => document.querySelector(s);
const SETTINGS_KEY = "vpanel.filemanager.settings";

let model = null;
let accountId = "";
let currentDir = "public_html";
let trashMode = false;
let entries = [];
let selected = new Set();
let lastClickedIdx = -1;
let treeData = [];
let expandedDirs = new Set(["", "public_html"]);
let navHistory = [];
let navIndex = -1;
let searchQuery = "";
let modalHandler = null;
let editorCtx = null;

function loadSettings() {
  try {
    const raw = JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}");
    return {
      defaultDir: typeof raw.defaultDir === "string" ? raw.defaultDir : "public_html",
      showHidden: Boolean(raw.showHidden),
      skipEncodingCheck: Boolean(raw.skipEncodingCheck),
    };
  } catch {
    return { defaultDir: "public_html", showHidden: false, skipEncodingCheck: false };
  }
}

function saveSettings(s) {
  localStorage.setItem(SETTINGS_KEY, JSON.stringify(s));
}

let settings = loadSettings();

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function notify(msg, bad = false) {
  const box = $("#fm-notice");
  box.textContent = msg;
  box.className = "fm-notice" + (bad ? " bad" : "");
  box.hidden = false;
}

async function api(path, body, method) {
  const opts = { method: method || (body === undefined ? "GET" : "POST"), headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  if (model) opts.headers["X-CSRF-Token"] = model.csrf;
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) {
    if (res.status === 401) {
      $("#fm-app").hidden = true;
      $("#fm-unauth").hidden = false;
    }
    throw new Error(typeof data.detail === "string" ? data.detail : "حدث خطأ أثناء تنفيذ العملية");
  }
  return data;
}

function formatSize(bytes, isDir) {
  if (isDir) return "4 KB";
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / (1024 * 1024)).toFixed(2) + " MB";
}

function formatDate(ts) {
  return new Date(ts * 1000).toLocaleString("en-US", {
    month: "short", day: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function entryIcon(item) {
  if (item.directory) {
    if (item.path === "public_html") return "🌐";
    if (item.name === "mail") return "✉";
    if (item.name === ".trash") return "🗑";
    if (item.name === "public_ftp") return "⇄";
    return "📁";
  }
  if (item.archive) return "🗜";
  if (item.previewable) return "🖼";
  if (item.ext === ".html" || item.ext === ".htm") return "🌐";
  if (item.ext === ".php" || item.ext === ".py" || item.ext === ".js") return "📜";
  return "📄";
}

function runAction(fn) {
  Promise.resolve().then(fn).catch((err) => notify(err.message, true));
}

function updateToolbarState() {
  const count = selected.size;
  const first = count === 1 ? entries.find((e) => (trashMode ? e.trash_id : e.path) === Array.from(selected)[0]) : null;

  const setDisabled = (act, disabled) => {
    const btn = document.querySelector(`[data-act="${act}"]`);
    if (btn) btn.disabled = disabled;
  };

  setDisabled("new-file", trashMode);
  setDisabled("new-folder", trashMode);
  setDisabled("upload", trashMode);
  setDisabled("copy", trashMode || count === 0);
  setDisabled("move", trashMode || count === 0);
  setDisabled("download", trashMode || !first || first.directory);
  setDisabled("delete", count === 0);
  setDisabled("restore", !trashMode || count === 0);
  setDisabled("rename", trashMode || !first);
  setDisabled("edit", trashMode || !first || first.directory || !first.editable);
  setDisabled("html-edit", trashMode || !first || first.directory || ![".html", ".htm"].includes(first.ext));
  setDisabled("permissions", trashMode || !first);
  setDisabled("view", trashMode || !first || first.directory);
  setDisabled("extract", trashMode || !first || !first.archive);
  setDisabled("compress", trashMode || count === 0);

  $("#nav-back").disabled = navIndex <= 0;
  $("#nav-forward").disabled = navIndex >= navHistory.length - 1;
  $("#nav-up").disabled = trashMode || currentDir === "";
  $("#nav-view-trash").classList.toggle("active", trashMode);
}

function renderTree() {
  const host = $("#fm-tree");
  host.replaceChildren();

  function addNode(label, path, icon, children, depth) {
    const row = el("div", undefined, "fm-tree-row" + (!trashMode && currentDir === path ? " active" : ""));
    row.style.paddingLeft = (6 + depth * 14) + "px";
    const hasKids = children && children.length > 0;
    if (hasKids) {
      const tgl = el("button", expandedDirs.has(path) ? "−" : "+", "fm-tree-toggle");
      tgl.type = "button";
      tgl.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (expandedDirs.has(path)) expandedDirs.delete(path);
        else expandedDirs.add(path);
        renderTree();
      });
      row.append(tgl);
    } else {
      row.append(el("span", "", "fm-tree-spacer"));
    }
    row.append(el("span", icon), el("span", label));
    row.addEventListener("click", () => runAction(() => navigate(path)));
    host.append(row);
    if (hasKids && expandedDirs.has(path)) {
      children.forEach((c) => addNode(c.name, c.path, c.path === "public_html" ? "🌐" : "📁", c.children, depth + 1));
    }
  }

  addNode("(/home/" + accountId.slice(0, 8) + ")", "", "🏠", treeData, 0);
}

function renderTable() {
  const tbody = $("#fm-tbody");
  tbody.replaceChildren();
  $("#fm-empty").hidden = entries.length > 0;
  $("#fm-status-count").textContent = (trashMode ? "Trash: " : "") + entries.length + " items · " + selected.size + " selected";

  entries.forEach((item, idx) => {
    const key = trashMode ? item.trash_id : item.path;
    const tr = el("tr", undefined, selected.has(key) ? "selected" : "");
    const nameTd = el("td");
    const nameWrap = el("div", undefined, "fm-name-cell");
    nameWrap.append(el("span", trashMode ? (item.directory ? "📁" : "📄") : entryIcon(item)));
    nameWrap.append(el("span", trashMode ? item.original_path : (searchQuery ? item.path : item.name)));
    nameTd.append(nameWrap);

    const sizeTd = el("td", formatSize(item.bytes, item.directory));
    const modTd = el("td", formatDate(trashMode ? item.deleted_at : item.mtime));
    const typeTd = el("td", trashMode ? (item.directory ? "httpd/unix-directory" : "trashed-file") : item.type);
    const permTd = el("td");
    permTd.append(el("span", trashMode ? "----" : item.mode, "fm-perm-badge"));

    tr.append(nameTd, sizeTd, modTd, typeTd, permTd);

    tr.addEventListener("click", (ev) => {
      if (ev.shiftKey && lastClickedIdx >= 0) {
        const [lo, hi] = [Math.min(lastClickedIdx, idx), Math.max(lastClickedIdx, idx)];
        if (!ev.ctrlKey && !ev.metaKey) selected.clear();
        for (let i = lo; i <= hi; i++) {
          selected.add(trashMode ? entries[i].trash_id : entries[i].path);
        }
      } else if (ev.ctrlKey || ev.metaKey) {
        if (selected.has(key)) selected.delete(key);
        else selected.add(key);
      } else {
        selected.clear();
        selected.add(key);
      }
      lastClickedIdx = idx;
      renderTable();
      updateToolbarState();
    });

    tr.addEventListener("dblclick", () => {
      if (trashMode) return;
      if (item.directory) runAction(() => navigate(item.path));
      else if (item.editable) runAction(() => openEditor(item.path, false));
      else if (item.previewable) runAction(() => openViewer(item));
      else window.location.href = "/api/accounts/" + accountId + "/fm/download?path=" + encodeURIComponent(item.path);
    });

    tr.addEventListener("contextmenu", (ev) => {
      ev.preventDefault();
      if (!selected.has(key)) {
        selected.clear();
        selected.add(key);
        renderTable();
        updateToolbarState();
      }
      showContextMenu(ev.clientX, ev.clientY, item);
    });

    tbody.append(tr);
  });
}

function showContextMenu(x, y, item) {
  const menu = $("#fm-context");
  menu.replaceChildren();
  const actions = trashMode
    ? [["↺ Restore", "restore"], ["✕ Permanently Delete", "delete"]]
    : [
        ...(item.directory ? [["📂 Open", "open-dir"]] : [["⇩ Download", "download"], ["👁 View", "view"], ["⌨ Edit", "edit"], ["▤ HTML Editor", "html-edit"]]),
        ["---"],
        ["❐ Copy", "copy"],
        ["✥ Move", "move"],
        ["✎ Rename", "rename"],
        ["🔑 Change Permissions", "permissions"],
        ...(item.archive ? [["⇶ Extract", "extract"]] : []),
        ["🗜 Compress", "compress"],
        ["---"],
        ["✖ Delete", "delete"],
      ];
  actions.forEach(([label, act]) => {
    if (label === "---") { menu.append(el("hr")); return; }
    const b = el("button", label);
    b.type = "button";
    if (act === "edit" && !item.editable) b.disabled = true;
    if (act === "html-edit" && ![".html", ".htm"].includes(item.ext)) b.disabled = true;
    b.addEventListener("click", () => {
      menu.hidden = true;
      if (act === "open-dir") runAction(() => navigate(item.path));
      else triggerAction(act);
    });
    menu.append(b);
  });
  menu.style.left = Math.min(x, window.innerWidth - 210) + "px";
  menu.style.top = Math.min(y, window.innerHeight - 320) + "px";
  menu.hidden = false;
}

document.addEventListener("click", () => { $("#fm-context").hidden = true; });

async function loadTreeAndList() {
  const base = "/api/accounts/" + accountId + "/fm";
  const [treeRes, listRes] = await Promise.all([
    api(base + "/tree?show_hidden=" + (settings.showHidden ? "true" : "false")),
    trashMode
      ? api(base + "/trash")
      : api(base + "/list?path=" + encodeURIComponent(currentDir) + "&show_hidden=" + (settings.showHidden ? "true" : "false") + "&q=" + encodeURIComponent(searchQuery) + "&scope=" + encodeURIComponent($("#fm-search-scope").value)),
  ]);
  treeData = treeRes.children || [];
  entries = trashMode ? (listRes.items || []) : (listRes.entries || []);
  $("#fm-path-input").value = trashMode ? "/.trash" : (currentDir ? "/" + currentDir : "/");
  renderTree();
  renderTable();
  updateToolbarState();
}

async function navigate(dirPath, pushHistory = true) {
  trashMode = false;
  searchQuery = "";
  $("#fm-search-input").value = "";
  currentDir = dirPath.replace(/^\/+|\/+$/g, "");
  if (currentDir) {
    let acc = "";
    currentDir.split("/").forEach((part) => {
      acc = acc ? acc + "/" + part : part;
      expandedDirs.add(acc);
    });
  }
  selected.clear();
  if (pushHistory) {
    navHistory = navHistory.slice(0, navIndex + 1);
    navHistory.push(currentDir);
    navIndex = navHistory.length - 1;
  }
  await loadTreeAndList();
}

function openModal(title, fields, submitLabel, handler) {
  $("#fm-modal-title").textContent = title;
  $("#fm-modal-body").replaceChildren(...fields);
  $("#fm-modal-err").textContent = "";
  $("#fm-modal-submit").textContent = submitLabel || "تنفيذ";
  modalHandler = handler;
  $("#fm-modal").showModal();
}

function makeInput(name, labelText, defaultVal = "", type = "text", required = true) {
  const lbl = el("label", labelText);
  const inp = el("input");
  inp.name = name;
  inp.type = type;
  inp.value = defaultVal;
  inp.required = required;
  inp.dir = "ltr";
  lbl.append(inp);
  return lbl;
}

async function openEditor(filePath, htmlMode) {
  const data = await api("/api/accounts/" + accountId + "/files?path=" + encodeURIComponent(filePath));
  editorCtx = { path: filePath, revision: data.revision, htmlMode };
  $("#fm-editor-path").textContent = filePath;
  $("#fm-editor-rev").textContent = "SHA-256: " + data.revision;
  $("#fm-editor-textarea").value = data.content;
  const preview = $("#fm-html-preview");
  preview.hidden = !htmlMode;
  if (htmlMode) preview.srcdoc = data.content;
  $("#fm-editor-history").hidden = true;
  $("#fm-editor-dialog").showModal();
}

async function openViewer(item) {
  const dlUrl = "/api/accounts/" + accountId + "/fm/download?path=" + encodeURIComponent(item.path) + "&inline=true";
  if (item.previewable) {
    const img = el("img", undefined, "fm-view-img");
    img.src = dlUrl;
    img.alt = item.name;
    openModal("معاينة: " + item.name, [img], "إغلاق", async () => {});
    return;
  }
  if (item.editable) {
    const data = await api("/api/accounts/" + accountId + "/files?path=" + encodeURIComponent(item.path));
    openModal("عرض: " + item.name, [el("pre", data.content, "fm-view-pre")], "إغلاق", async () => {});
    return;
  }
  window.open(dlUrl, "_blank");
}

function openUploadModal() {
  const drop = el("div", "اسحب الملفات هنا أو انقر لاختيار ملفات من جهازك (حتى 10 MB للملف)", "fm-dropzone");
  const fileIn = el("input");
  fileIn.type = "file";
  fileIn.multiple = true;
  fileIn.hidden = true;
  const ovLabel = el("label", undefined, "fm-check-row");
  const ovCb = el("input");
  ovCb.type = "checkbox";
  ovCb.checked = true;
  ovLabel.append(ovCb, el("span", "الكتابة فوق الملفات الموجودة (Overwrite existing files)"));
  const log = el("div");

  async function processFiles(fileList) {
    for (const file of Array.from(fileList)) {
      const buf = await file.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let bin = "";
      for (let i = 0; i < bytes.length; i += 8192) bin += String.fromCharCode(...bytes.subarray(i, i + 8192));
      await api("/api/accounts/" + accountId + "/fm/upload", {
        dir_path: currentDir,
        filename: file.name,
        content_base64: btoa(bin),
        overwrite: ovCb.checked,
      });
      log.append(el("div", "✔ " + file.name + " (" + file.size + " B)"));
    }
    notify("اكتمل رفع الملفات بنجاح.");
    await loadTreeAndList();
  }

  drop.addEventListener("click", () => fileIn.click());
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("dragover"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault();
    drop.classList.remove("dragover");
    if (e.dataTransfer.files.length) runAction(() => processFiles(e.dataTransfer.files));
  });
  fileIn.addEventListener("change", () => {
    if (fileIn.files.length) runAction(() => processFiles(fileIn.files));
  });

  openModal("رفع الملفات إلى: /" + currentDir, [ovLabel, drop, fileIn, log], "تم", async () => {});
}

function openChmodModal(item) {
  let val = parseInt(item.mode, 8) || 0o644;
  const grid = el("div", undefined, "fm-chmod-grid");
  const modeDisplay = el("strong", "Mode: " + item.mode);
  const groups = [["User", [0o400, 0o200, 0o100]], ["Group", [0o040, 0o020, 0o010]], ["World", [0o004, 0o002, 0o001]]];
  const labels = ["Read (4)", "Write (2)", "Execute (1)"];
  const calc = () => "0" + val.toString(8).padStart(3, "0");

  groups.forEach(([title, masks]) => {
    const col = el("div", undefined, "fm-chmod-col");
    col.append(el("b", title));
    masks.forEach((m, i) => {
      const row = el("label", undefined, "fm-check-row");
      const cb = el("input");
      cb.type = "checkbox";
      cb.checked = Boolean(val & m);
      cb.addEventListener("change", () => {
        val = cb.checked ? (val | m) : (val & ~m);
        modeDisplay.textContent = "Mode: " + calc();
      });
      row.append(cb, el("span", labels[i]));
      col.append(row);
    });
    grid.append(col);
  });

  openModal("Change Permissions: " + item.path, [grid, modeDisplay], "Change Permissions", async () => {
    await api("/api/accounts/" + accountId + "/fm/chmod", { path: item.path, mode: calc() });
    notify("تم تحديث الصلاحيات إلى " + calc());
    await loadTreeAndList();
  });
}

function triggerAction(act) {
  const base = "/api/accounts/" + accountId + "/fm";
  const selectedArr = Array.from(selected);
  const first = selectedArr.length === 1 ? entries.find((e) => (trashMode ? e.trash_id : e.path) === selectedArr[0]) : null;

  if (act === "new-file") {
    openModal("New File / إنشاء ملف جديد", [makeInput("name", "New File Name", "newfile.txt")], "Create New File", async (v) => {
      const rel = (currentDir ? currentDir + "/" : "") + v.name.replace(/^\/+/, "");
      await api("/api/accounts/" + accountId + "/files", { path: rel, content: "", expected_revision: "missing" }, "PUT");
      await loadTreeAndList();
      notify("تم إنشاء الملف: " + rel);
    });
  } else if (act === "new-folder") {
    openModal("New Folder / إنشاء مجلد جديد", [makeInput("name", "New Folder Name", "new-folder")], "Create New Folder", async (v) => {
      const rel = (currentDir ? currentDir + "/" : "") + v.name.replace(/^\/+/, "");
      await api("/api/accounts/" + accountId + "/files/mkdir", { path: rel });
      await loadTreeAndList();
      notify("تم إنشاء المجلد: " + rel);
    });
  } else if (act === "upload") {
    openUploadModal();
  } else if (act === "download" && first && !first.directory) {
    window.location.href = base + "/download?path=" + encodeURIComponent(first.path);
  } else if (act === "copy" && selectedArr.length) {
    openModal("Copy (" + selectedArr.length + " items)", [makeInput("destination_dir", "Destination Directory", currentDir || "public_html", "text", false)], "Copy File(s)", async (v) => {
      await api(base + "/copy", { paths: selectedArr, destination_dir: v.destination_dir.replace(/^\/+/, "") });
      await loadTreeAndList();
      notify("تم النسخ بنجاح.");
    });
  } else if (act === "move" && selectedArr.length) {
    openModal("Move (" + selectedArr.length + " items)", [makeInput("destination_dir", "Destination Directory", currentDir || "public_html", "text", false)], "Move File(s)", async (v) => {
      await api(base + "/move", { paths: selectedArr, destination_dir: v.destination_dir.replace(/^\/+/, "") });
      selected.clear();
      await loadTreeAndList();
      notify("تم النقل بنجاح.");
    });
  } else if (act === "rename" && first) {
    openModal("Rename: " + first.name, [makeInput("new_path", "New Name / Path", first.path)], "Rename File", async (v) => {
      await api("/api/accounts/" + accountId + "/files/rename", { old_path: first.path, new_path: v.new_path.replace(/^\/+/, "") });
      selected.clear();
      await loadTreeAndList();
      notify("تم تغيير الاسم بنجاح.");
    });
  } else if (act === "delete" && selectedArr.length) {
    if (trashMode) {
      openModal("حذف نهائي من السلة", [el("p", "سيتم حذف " + selectedArr.length + " عنصر نهائيًا ولا يمكن التراجع.")], "Permanently Delete", async () => {
        for (const tid of selectedArr) {
          await api(base + "/trash?trash_id=" + encodeURIComponent(tid), undefined, "DELETE");
        }
        selected.clear();
        await loadTreeAndList();
        notify("تم الحذف النهائي.");
      });
    } else {
      const skipLbl = el("label", undefined, "fm-check-row");
      const skipCb = el("input"); skipCb.type = "checkbox";
      skipLbl.append(skipCb, el("span", "Skip the trash and permanently delete the files (حذف نهائي دون السلة)"));
      openModal("Delete (" + selectedArr.length + " items)", [el("p", "تأكيد حذف العناصر المحددة؟"), skipLbl], "Confirm", async () => {
        if (skipCb.checked) await api(base + "/delete-permanent", { paths: selectedArr });
        else await api(base + "/trash", { paths: selectedArr });
        selected.clear();
        await loadTreeAndList();
        notify(skipCb.checked ? "تم الحذف النهائي." : "تم النقل إلى سلة المهملات.");
      });
    }
  } else if (act === "restore" && trashMode && selectedArr.length) {
    runAction(async () => {
      for (const tid of selectedArr) {
        await api(base + "/trash/restore", { trash_id: tid });
      }
      selected.clear();
      await loadTreeAndList();
      notify("تمت استعادة العناصر بنجاح.");
    });
  } else if (act === "edit" && first && !first.directory) {
    runAction(() => openEditor(first.path, false));
  } else if (act === "html-edit" && first && !first.directory) {
    runAction(() => openEditor(first.path, true));
  } else if (act === "permissions" && first) {
    openChmodModal(first);
  } else if (act === "view" && first && !first.directory) {
    runAction(() => openViewer(first));
  } else if (act === "compress" && selectedArr.length) {
    const defZip = (currentDir ? currentDir + "/" : "") + (first ? first.name : "archive") + ".zip";
    openModal("Compress (" + selectedArr.length + " items)", [makeInput("archive_path", "Archive Path (.zip)", defZip)], "Compress File(s)", async (v) => {
      await api(base + "/compress", { paths: selectedArr, archive_path: v.archive_path.replace(/^\/+/, "") });
      await loadTreeAndList();
      notify("تم ضغط الملفات في أرشيف ZIP.");
    });
  } else if (act === "extract" && first && first.archive) {
    openModal("Extract: " + first.name, [makeInput("destination_dir", "Extract to Directory", currentDir || "public_html", "text", false)], "Extract File(s)", async (v) => {
      await api(base + "/extract", { archive_path: first.path, destination_dir: v.destination_dir.replace(/^\/+/, "") });
      await loadTreeAndList();
      notify("تم استخراج الأرشيف بنجاح.");
    });
  }
}

function bindEvents() {
  document.querySelectorAll("#fm-primary-bar [data-act]").forEach((btn) => {
    btn.addEventListener("click", () => triggerAction(btn.dataset.act));
  });

  $("#fm-account-select").addEventListener("change", () => {
    accountId = $("#fm-account-select").value;
    const acct = model.accounts.find((a) => a.id === accountId);
    $("#fm-account-label").textContent = acct ? acct.domain : "";
    navHistory = [];
    navIndex = -1;
    runAction(() => navigate(settings.defaultDir));
  });

  $("#fm-path-form").addEventListener("submit", (e) => {
    e.preventDefault();
    runAction(() => navigate($("#fm-path-input").value));
  });
  $("#fm-home-icon-btn").addEventListener("click", () => runAction(() => navigate("")));
  $("#fm-collapse-all").addEventListener("click", () => {
    if (expandedDirs.size > 1) expandedDirs = new Set([""]);
    else {
      expandedDirs.add("");
      treeData.forEach((n) => expandedDirs.add(n.path));
    }
    renderTree();
  });

  $("#nav-home").addEventListener("click", () => runAction(() => navigate("")));
  $("#nav-up").addEventListener("click", () => {
    if (!currentDir) return;
    const parent = currentDir.includes("/") ? currentDir.slice(0, currentDir.lastIndexOf("/")) : "";
    runAction(() => navigate(parent));
  });
  $("#nav-back").addEventListener("click", () => {
    if (navIndex > 0) {
      navIndex -= 1;
      runAction(() => navigate(navHistory[navIndex], false));
    }
  });
  $("#nav-forward").addEventListener("click", () => {
    if (navIndex < navHistory.length - 1) {
      navIndex += 1;
      runAction(() => navigate(navHistory[navIndex], false));
    }
  });
  $("#nav-reload").addEventListener("click", () => runAction(loadTreeAndList));
  $("#nav-select-all").addEventListener("click", () => {
    entries.forEach((e) => selected.add(trashMode ? e.trash_id : e.path));
    renderTable();
    updateToolbarState();
  });
  $("#nav-unselect-all").addEventListener("click", () => {
    selected.clear();
    renderTable();
    updateToolbarState();
  });
  $("#nav-view-trash").addEventListener("click", () => {
    trashMode = !trashMode;
    selected.clear();
    runAction(loadTreeAndList);
  });
  $("#nav-empty-trash").addEventListener("click", () => {
    openModal("Empty Trash / إفراغ السلة", [el("p", "سيتم حذف جميع الملفات الموجودة في سلة المهملات نهائيًا.")], "Empty Trash", async () => {
      await api("/api/accounts/" + accountId + "/fm/trash", undefined, "DELETE");
      selected.clear();
      await loadTreeAndList();
      notify("تم إفراغ سلة المهملات.");
    });
  });

  $("#fm-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    trashMode = false;
    searchQuery = $("#fm-search-input").value.trim();
    runAction(loadTreeAndList);
  });

  $("#fm-settings-btn").addEventListener("click", () => {
    const defSel = el("label", "Open directory by default");
    const sel = el("select");
    sel.name = "defaultDir";
    [["", "Home Directory (/home)"], ["public_html", "Web Root (/public_html)"]].forEach(([val, txt]) => {
      const o = el("option", txt);
      o.value = val;
      sel.append(o);
    });
    sel.value = settings.defaultDir;
    defSel.append(sel);

    const hiddenLbl = el("label", undefined, "fm-check-row");
    const hiddenCb = el("input");
    hiddenCb.type = "checkbox";
    hiddenCb.name = "showHidden";
    hiddenCb.checked = settings.showHidden;
    hiddenLbl.append(hiddenCb, el("span", "Show Hidden Files (dotfiles)"));

    openModal("Preferences / إعدادات مدير الملفات", [defSel, hiddenLbl], "Save", async () => {
      settings = { ...settings, defaultDir: sel.value, showHidden: hiddenCb.checked };
      saveSettings(settings);
      await loadTreeAndList();
      notify("تم حفظ الإعدادات.");
    });
  });

  $("#fm-modal-close").addEventListener("click", () => $("#fm-modal").close());
  $("#fm-modal-cancel").addEventListener("click", () => $("#fm-modal").close());
  $("#fm-modal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#fm-modal-err").textContent = "";
    const btn = $("#fm-modal-submit");
    btn.disabled = true;
    try {
      const values = Object.fromEntries(new FormData(e.target));
      await modalHandler(values);
      $("#fm-modal").close();
    } catch (err) {
      $("#fm-modal-err").textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  });

  $("#fm-editor-textarea").addEventListener("input", () => {
    if (editorCtx && editorCtx.htmlMode) {
      $("#fm-html-preview").srcdoc = $("#fm-editor-textarea").value;
    }
  });
  $("#fm-editor-save").addEventListener("click", () => runAction(async () => {
    if (!editorCtx) return;
    const res = await api("/api/accounts/" + accountId + "/files", {
      path: editorCtx.path,
      content: $("#fm-editor-textarea").value,
      expected_revision: editorCtx.revision,
    }, "PUT");
    editorCtx.revision = res.revision;
    $("#fm-editor-rev").textContent = "SHA-256: " + res.revision;
    notify(res.changed ? "تم حفظ الملف بنجاح." : "المحتوى مطابق.");
    await loadTreeAndList();
  }));
  $("#fm-editor-history-btn").addEventListener("click", () => runAction(async () => {
    if (!editorCtx) return;
    const histBox = $("#fm-editor-history");
    const res = await api("/api/accounts/" + accountId + "/file-revisions?path=" + encodeURIComponent(editorCtx.path));
    histBox.replaceChildren();
    if (!res.items.length) {
      histBox.textContent = "لا توجد إصدارات سابقة لهذا الملف.";
    } else {
      res.items.forEach((r) => {
        const row = el("div", formatDate(r.created) + " · " + r.before_bytes + " B · ");
        const btn = el("button", "استعادة هذا الإصدار", "fm-btn");
        btn.addEventListener("click", () => runAction(async () => {
          await api("/api/accounts/" + accountId + "/file-revisions/" + r.id + "/restore", {
            expected_revision: editorCtx.revision,
            confirm_path: editorCtx.path,
          });
          await openEditor(editorCtx.path, editorCtx.htmlMode);
          notify("تمت استعادة الإصدار السابق.");
        }));
        row.append(btn);
        histBox.append(row);
      });
    }
    histBox.hidden = !histBox.hidden;
  }));
  $("#fm-editor-close").addEventListener("click", () => $("#fm-editor-dialog").close());
}

async function init() {
  try {
    model = await api("/api/overview");
  } catch {
    $("#fm-unauth").hidden = false;
    return;
  }
  if (!model.accounts.length) {
    $("#fm-unauth").hidden = false;
    return;
  }
  const params = new URLSearchParams(location.search);
  const requested = params.get("account");
  accountId = model.accounts.some((a) => a.id === requested) ? requested : model.accounts[0].id;

  const sel = $("#fm-account-select");
  model.accounts.forEach((a) => {
    const o = el("option", a.domain + " (" + a.name + ")");
    o.value = a.id;
    sel.append(o);
  });
  sel.value = accountId;
  const acct = model.accounts.find((a) => a.id === accountId);
  $("#fm-account-label").textContent = acct ? acct.domain : "";

  $("#fm-app").hidden = false;
  bindEvents();
  await navigate(settings.defaultDir);
}

init();
