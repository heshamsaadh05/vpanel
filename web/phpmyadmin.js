"use strict";

let model = null;
let currentAccount = "";
let currentControlTab = "";
let toastTimer = null;

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function button(text, fn, cls = "pma-btn") {
  const node = el("button", text, cls);
  node.type = "button";
  node.addEventListener("click", fn);
  return node;
}

function notify(msg, bad = false) {
  const box = document.getElementById("pma-toast");
  if (!box) return;
  box.textContent = msg;
  box.className = "pma-standalone-toast" + (bad ? " err" : "");
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 4500);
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
    if (res.status === 401) {
      document.getElementById("pma-root").hidden = true;
      document.getElementById("pma-unauth").hidden = false;
    }
    throw new Error(data.detail || "Request failed");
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

function go(page) {
  window.open("/#" + encodeURIComponent(page), "_blank", "noopener");
}

function accountRequired(container) {
  if (!model || !model.accounts || !model.accounts.length) {
    container.replaceChildren(el("div", "No hosting accounts found. Create an account in VHM first.", "pma-notice err"));
    return null;
  }
  if (!model.accounts.some((a) => a.id === currentAccount)) {
    currentAccount = model.accounts[0].id;
  }
  return model.accounts.find((a) => a.id === currentAccount);
}

function accountToolbar() {
  return document.createDocumentFragment();
}

function mountAccountSwitcher() {
  if (!model || !model.accounts || model.accounts.length < 2) return;
  const bar = document.querySelector(".pma-server-bar");
  if (!bar || bar.querySelector(".pma-standalone-acct")) return;
  const wrap = el("div", undefined, "pma-standalone-acct");
  const sel = el("select");
  sel.title = "Switch hosting account";
  model.accounts.forEach((a) => {
    const opt = el("option", a.domain);
    opt.value = a.id;
    if (a.id === currentAccount) opt.selected = true;
    sel.append(opt);
  });
  sel.addEventListener("change", () => {
    currentAccount = sel.value;
    const url = new URL(window.location.href);
    url.searchParams.set("account", currentAccount);
    window.history.replaceState({}, "", url.toString());
    renderStandalonePma();
  });
  wrap.append(el("span", "Account:"), sel);
  bar.append(wrap);
}

function renderStandalonePma() {
  const root = document.getElementById("pma-root");
  root.replaceChildren();
  db_studio(root);
  const obs = new MutationObserver(() => mountAccountSwitcher());
  obs.observe(root, { childList: true, subtree: true });
  mountAccountSwitcher();
}

async function bootPhpMyAdmin() {
  try {
    const res = await fetch("/api/overview");
    if (!res.ok) {
      document.getElementById("pma-unauth").hidden = false;
      return;
    }
    model = await res.json();
    const params = new URLSearchParams(window.location.search);
    const reqAcct = params.get("account") || "";
    if (reqAcct && model.accounts.some((a) => a.id === reqAcct)) {
      currentAccount = reqAcct;
    } else if (model.accounts.length) {
      currentAccount = model.accounts[0].id;
    }
    document.getElementById("pma-root").hidden = false;
    renderStandalonePma();
  } catch {
    document.getElementById("pma-unauth").hidden = false;
  }
}

document.addEventListener("DOMContentLoaded", bootPhpMyAdmin);
