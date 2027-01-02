// What the list and the chat can do to a session (pin, archive, rename) and to workspaces (pick, rename, add a
// folder). dsh keeps a session in the workspace of the folder it was created in and has no call that moves it
// to another one, so a workspace can only be chosen when a session is created.
"use strict";

async function setPinned(id, on) {
  try {
    Store.applyRegistry(await (on ? Api.pin(id) : Api.unpin(id)));
    return true;
  } catch (e) {
    toast(errorText(e));
    return false;
  }
}

// A session that still runs something is refused by dsh; after asking, the same call is repeated with stopActivity.
async function setArchived(id, on) {
  try {
    if (!on) {
      Store.applyRegistry(await Api.unarchive(id));
      toast(tr("Restored"));
      return true;
    }
    try {
      Store.applyRegistry(await Api.archive(id));
    } catch (e) {
      if (e.code !== "workspace/session-active") throw e;
      const ok = await confirmSheet({
        title: tr("Stop the running work and archive?"),
        message: tr("This conversation is working now. It will be stopped, then archived."),
        okLabel: tr("Stop and archive"), danger: true,
      });
      if (!ok) return false;
      Store.applyRegistry(await Api.archive(id, true));
    }
    toast(tr("Session archived"));
    return true;
  } catch (e) {
    toast(errorText(e));
    return false;
  }
}

// 11/27 (Sync-Strata 0.2.0, m1127-gui-delete): delete a chat completely - dsh has no delete, only archive, so the chat is archived
// (its running work stopped) and the relay (POST /m/chat/purge) removes what dsh keeps of it and of the chats it called, the
// attachments only they used, and the saved K/V of them; then it is taken out of the archive list.  Asked once, as a danger.
async function purgeSession(id) {
  const self = Store.S.sessions.get(id);
  const running = !!(self && self.running) || Store.runningUnder(id) > 0;   // the chat or one of the chats it called works now
  const ok = await confirmSheet({
    title: tr("Delete completely"),
    message: [tr("This conversation will be deleted. This cannot be undone."), tr("The records of the work it called (subagents) are deleted too."),
      tr("Chat cache saved by an earlier version is removed after 2 days unused, or when the storage limit is reached."),
      running ? tr("Running work is stopped first.") : ""].filter(Boolean).join("\n"),
    okLabel: tr("Delete completely"), danger: true,
  });
  if (!ok) return false;
  try {
    if (!Store.isArchived(id)) Store.applyRegistry(await Api.archive(id, true));
    const r = await fetch(`/m/chat/purge?id=${encodeURIComponent(id)}`, { method: "POST", headers: { "x-dsh-mobile": "1" }, credentials: "same-origin", cache: "no-store" });
    const b = await r.json().catch(() => ({}));
    if (!r.ok || !b.ok) throw new Error(b.error || tr("Failed (HTTP {0})", [r.status]));
    // out of this page's lists at once, with the chats it called (b.ids).  dsh keeps a chat it has loaded in its own list until it
    // lets it go (a restart), so the relay remembers the deleted ids and the page leaves them out (Store.forget / GET /m/chat/purged).
    // The chat stays archived: dsh's archive gate keeps a chat it still holds from running a step (and writing its record again).
    const gone = new Set([id, ...(Array.isArray(b.ids) ? b.ids : [])]);
    for (let grew = true; grew;) {
      grew = false;
      for (const [cid, c] of Store.S.children) if (!gone.has(cid) && gone.has(c.parentSessionId)) { gone.add(cid); grew = true; }
    }
    Store.forget([...gone]);
    toast(b.kv_error ? tr("Deleted. Some cache could not be removed: {0}", [b.kv_error]) : tr("Deleted"));
    return true;
  } catch (e) {
    toast(errorText(e));
    return false;
  }
}

// 11/27 (Sync-Strata 0.2.0, m1127-gui-workdir): dsh cannot move a chat to another folder, so a new chat starts there: the folder
// picked here becomes the new-chat screen's folder.
function newSessionElsewhere(currentWs, go) {
  const start = (w) => {
    if (!w || !w.workspaceId) return;
    try { localStorage.setItem("dsh-mobile-workspace", w.workspaceId); } catch { /* the screen falls back to the first folder */ }
    if (go) go("#/new"); else location.hash = "#/new";
  };
  openWorkspaceSheet({ currentId: currentWs && currentWs.workspaceId, title: tr("New chat in another folder"), onPick: start, onAdded: start });
}

function renameSession(id) {
  const t = Store.title(id);
  openPrompt({
    title: tr("Rename session"), value: t === tr("New session") ? "" : t, placeholder: tr("Session name"),
    onSubmit: async (v) => { const r = await Api.rename(id, v); Store.setTitle(id, r.title); },
  });
}

function sheetItem(iconName, label, fn, cls = "") {
  return h("button", { class: `sheet-item with-icon ${cls}`, type: "button", onclick: fn }, icon(iconName), label);
}

// 11/10: セッションの権限（作者の決め：右上のメニューからセッションの権限を変えられるようにする）．dsh の permission presets
// （いまは 閲覧のみ・ワークスペース内で編集・フルアクセス）から選ぶ．いまの値は session/control の permissions.currentValue，
// 切り替えは「/permission <名前>」（dsh の画面の選び方と同じ）．フルアクセスは dsh の画面と同じく一度だけ確かめる
const PERMISSION_NAMES = () => ({
  "read-only": [tr("Read only"), tr("Reads only. Asks before any change")],
  "workspace-write": [tr("Edit in workspace"), tr("Free to change inside the work folder. Asks outside it")],
  "danger-full-access": [tr("Full access"), tr("Runs anything without asking")],
  auto: [tr("Auto review"), tr("An AI checks each action before it runs (experimental)")],
  custom: [tr("Custom"), ""],
});
const permissionOf = (id) => { const p = Store.S.projections.get(id); return (p && p.permissions && p.permissions.currentValue) || null; };
const permissionName = (v, name) => (v && PERMISSION_NAMES()[v] && PERMISSION_NAMES()[v][0]) || name || v || "—";
let permCatalog = null;   // the last catalog read; the sheet opens with it at once and reads it again behind

function permissionItem(id, fn) {
  const b = sheetItem("shield", tr("Change permissions"), fn);
  const v = permissionOf(id);
  if (v) b.append(h("span", { class: "sheet-item-val" }, permissionName(v)));
  return b;
}

async function openPermissionSheet(id) {
  const fresh = Api.permissionCatalog().then((c) => { permCatalog = c; return c; });
  let cat = permCatalog;
  if (!cat) {
    try { cat = await fresh; } catch (e) { toast(errorText(e)); return; }
  } else fresh.catch(() => {});
  const options = (cat && cat.options) || [];
  if (!options.length) { toast(tr("This dsh has no permission choices")); return; }
  const cur = permissionOf(id);
  const pick = async (o) => {
    if (o.value === cur) { s.close(); return; }
    const name = permissionName(o.value, o.name);
    if (o.value === "danger-full-access" || o.value === "auto") {
      s.close(true);
      if (!(await confirmSheet({ title: tr("Switch to {0}?", [name]), okLabel: tr("Switch"), danger: o.value === "danger-full-access" }))) return;
    } else s.close();
    try {
      const r = await Api.command(id, `/permission ${o.value}`);
      if (r === undefined || r === null) throw new Error(tr("dsh has no /permission command"));
      toast(tr("Permissions set to “{0}”", [name]));
    } catch (e) { toast(errorText(e)); }
  };
  const s = openSheet([
    h("div", { class: "msel-head" },
      h("button", { class: "msel-x", type: "button", "aria-label": tr("Close"), html: ICONS.close, onclick: () => s.close() }),
      h("div", { class: "msel-title" }, tr("Choose permissions")),
      h("div", { class: "msel-x-pad" })),
    h("div", { class: "msel-group" }, options.map((o) => {
      const on = o.value === cur;
      const names = PERMISSION_NAMES();
      const note = (names[o.value] && names[o.value][1]) || o.description || "";
      return h("button", { class: `msel-item${on ? " current" : ""}`, type: "button", onclick: () => pick(o) },
        h("div", { class: "msel-text" }, h("div", { class: "msel-name" }, permissionName(o.value, o.name)),
          note ? h("div", { class: "msel-note" }, note) : null),
        on ? h("span", { class: "msel-check", html: ICONS.check }) : null);
    }))]);
}

// The menu behind a card's "…" button, a long press, and the chat's menu. opts.after(kind) runs once an action
// succeeded; opts.extra(close) adds more rows (the chat's reload and stop); opts.footer is a small note at the end.
function openSessionActions(id, opts = {}) {
  const archived = Store.isArchived(id);
  const pinned = Store.isPinned(id);
  const w = Store.workspaceOf(id);
  const run = (fn, kind) => async () => {
    s.close(true);
    if ((await fn()) !== false && opts.after) opts.after(kind);
  };
  const s = openSheet([
    h("div", { class: "sheet-title" }, Store.title(id)),
    w ? h("div", { class: "sheet-note muted" }, `${Store.workspaceName(w)} • ${w.path}`) : null,
    archived ? null : sheetItem("pin", pinned ? tr("Unpin") : tr("Pin"), run(() => setPinned(id, !pinned), pinned ? "unpin" : "pin")),
    sheetItem("edit", tr("Rename"), () => { s.close(true); renameSession(id); }),
    archived
      ? sheetItem("restore", tr("Restore from archive"), run(() => setArchived(id, false), "unarchive"))
      : sheetItem("archive", tr("Archive"), run(() => setArchived(id, true), "archive")),
    sheetItem("folderPlus", tr("New chat in another folder"), () => { s.close(true); newSessionElsewhere(w, opts.go); }),   // 11/27 (0.2.0)
    opts.extra ? opts.extra((instant) => s.close(instant)) : null,
    sheetItem("trash", tr("Delete completely"), run(() => purgeSession(id), "purge"), "bad"),   // 11/27 (0.2.0): last, as a danger
    opts.footer ? h("div", { class: "sheet-note muted" }, opts.footer) : null,
  ]);
}

// --- workspaces ---

// onPick(workspace | {workspaceId: "all"}) after a row is tapped. includeAll adds the "すべて" row used as a list filter.
function openWorkspaceSheet({ currentId, includeAll = false, title = tr("Workspace"), onPick, onAdded, onRemoved }) {
  const list = h("div", { class: "ws-list" });
  let activeId = currentId;

  function row(id, name, sub, w) {
    const cur = id === activeId;
    return h("div", { class: `ws-row${cur ? " current" : ""}` },
      h("button", { class: "ws-main", type: "button", onclick: () => { s.close(); onPick(w || { workspaceId: id }); } },
        h("div", { class: "ws-name" }, name, cur ? icon("check", "small") : null),
        sub ? h("div", { class: "ws-path muted small" }, sub) : null),
      w ? h("button", { class: "icon-btn small", type: "button", "aria-label": tr("Rename"), html: ICONS.edit, onclick: () => renameWorkspace(w) }) : null,
      w ? h("button", { class: "icon-btn small danger-icon", type: "button", "aria-label": tr("Remove workspace"), html: ICONS.trash, onclick: () => removeWorkspace(w) }) : null);
  }

  function render() {
    const rows = [];
    if (includeAll) rows.push(row("all", tr("All workspaces"), "", null));
    for (const w of Store.S.workspaces) rows.push(row(w.workspaceId, Store.workspaceName(w), w.path, w));
    if (!Store.S.workspaces.length) rows.push(h("div", { class: "empty muted small" }, tr("No workspaces. Add a folder.")));
    list.replaceChildren(...rows);
  }

  function renameWorkspace(w) {
    openPrompt({
      title: tr("Rename workspace"), value: Store.workspaceName(w), placeholder: tr("Workspace name"),
      note: tr("The PC's dsh page shows the new name too."),
      onSubmit: async (v) => { await Api.renameWorkspace(w.workspaceId, v); },
    });
  }

  async function removeWorkspace(w) {
    const ok = await confirmRemoveWorkspace(w);
    if (!ok) return;
    if (activeId === w.workspaceId) {
      const next = includeAll ? { workspaceId: "all" } : (Store.S.workspaces[0] || null);
      activeId = next ? next.workspaceId : null;
      if (onRemoved) onRemoved(w, next);
      else if (next && onPick) onPick(next);
    } else if (onRemoved) {
      onRemoved(w, null);
    }
    render();
  }

  const off = Store.on((topic) => { if (topic === "workspaces") render(); });
  const s = openSheet([
    h("div", { class: "sheet-title" }, title),
    list,
    sheetItem("folderPlus", tr("Add a folder…"), () => { s.close(true); openAddWorkspace({ onAdded }); }),
  ], { onClose: off });
  render();
}

// 0.3.1 P1-3 + P2-2: shared non-destructive workspace unregister helper (used by both Workspace sheet & sidebar project header)
async function confirmRemoveWorkspace(w) {
  const name = Store.workspaceName(w);
  const ok = await confirmSheet({
    title: tr("Remove “{0}” from workspaces?", [name]),
    message: [tr("Only the registration is removed. The folder and files on your PC are not deleted."), w.path || ""].filter(Boolean).join("\n"),
    okLabel: tr("Remove"), danger: true,
  });
  if (!ok) return false;
  try {
    await Api.deleteWorkspace(w.workspaceId);
    if (Store.removeWorkspace) Store.removeWorkspace(w.workspaceId);
    try {
      if (localStorage.getItem("dsh-mobile-filter") === w.workspaceId) localStorage.setItem("dsh-mobile-filter", "all");
      if (localStorage.getItem("dsh-mobile-workspace") === w.workspaceId) localStorage.removeItem("dsh-mobile-workspace");
    } catch { /* private mode */ }
    toast(tr("Workspace removed"));
    return true;
  } catch (e) {
    toast(errorText(e));
    return false;
  }
}

// 0.3.1 P2-1: fallback directory browser sheet powered by GET /api/fs/list (works on remote browsers and headless Linux)
function openFolderBrowser({ initialPath = "", onChoose }) {
  let curPath = initialPath || "";
  let parentPath = null;
  let homePath = "";
  const pathEl = h("div", { class: "fs-path muted small" }, curPath || tr("Loading…"));
  const navBar = h("div", { class: "fs-nav" });
  const listEl = h("div", { class: "fs-list" });
  const pickBtn = h("button", { class: "btn primary", type: "button", disabled: true }, tr("Select this folder"));
  let seq = 0;

  async function load(p) {
    const my = ++seq;
    listEl.replaceChildren(h("div", { class: "sheet-note muted" }, tr("Loading…")));
    try {
      const q = p ? `?path=${encodeURIComponent(p)}` : "";
      const r = await fetch(`/api/fs/list${q}`, { credentials: "same-origin", cache: "no-store" });
      const b = await r.json().catch(() => ({}));
      if (my !== seq) return;
      if (!r.ok || !b.ok) throw new Error(b.error || tr("Failed (HTTP {0})", [r.status]));
      curPath = b.path || "";
      parentPath = b.parent !== undefined ? b.parent : null;
      homePath = b.home || homePath;
      pathEl.textContent = curPath || tr("Drives");
      pickBtn.disabled = !curPath;
      navBar.replaceChildren(
        parentPath !== null
          ? h("button", { class: "btn slim ghost", type: "button", onclick: () => load(parentPath) }, tr("Up"))
          : null,
        homePath && homePath !== curPath
          ? h("button", { class: "btn slim ghost", type: "button", onclick: () => load(homePath) }, tr("Home"))
          : null,
      );
      const dirs = Array.isArray(b.dirs) ? b.dirs : [];
      if (!dirs.length) {
        listEl.replaceChildren(h("div", { class: "sheet-note muted" }, tr("No subfolders")));
      } else {
        listEl.replaceChildren(...dirs.map((d) => h("button", { class: "sheet-item with-icon fs-row", type: "button", onclick: () => load(d.path) },
          icon("folder", "small"), h("span", { class: "fs-name ellipsis" }, d.name))));
      }
    } catch (e) {
      if (my !== seq) return;
      listEl.replaceChildren(h("div", { class: "sheet-note fit-warn" }, errorText(e)));
    }
  }

  pickBtn.addEventListener("click", () => {
    if (!curPath) return;
    s.close();
    if (onChoose) onChoose(curPath);
  });
  const s = openSheet([
    h("div", { class: "sheet-title" }, tr("Choose a folder")),
    pathEl,
    navBar,
    listEl,
    h("div", { class: "form-actions" },
      h("button", { class: "btn ghost", type: "button", onclick: () => s.close() }, tr("Cancel")),
      pickBtn),
  ]);
  load(curPath);
}

// 0.3.1 P2-1: try native OS folder dialog first (localhost PC); automatically fall back to built-in /api/fs/list browser.
async function pickFolderInto(input) {
  const initialPath = (input && input.value ? input.value.trim() : "");
  let b = null;
  try {
    const r = await fetch("/api/workspace/pick", {
      method: "POST",
      headers: { "content-type": "application/json", "x-dsh-mobile": "1" },
      credentials: "same-origin",
      cache: "no-store",
      body: JSON.stringify({ initialPath }),
    });
    b = await r.json().catch(() => null);
  } catch { b = { ok: false, fallback: "browse" }; }
  if (b && b.ok && b.path) {
    input.value = b.path;
    input.focus();
    return;
  }
  if (b && b.cancelled) return;
  openFolderBrowser({
    initialPath,
    onChoose: (p) => { input.value = p; input.focus(); },
  });
}

// 0.3.1 P2-1: supports typing a path, native OS folder picker ("Browse…"), and fallback server directory browser.
function openAddWorkspace({ onAdded }) {
  openPrompt({
    title: tr("Add a folder"), placeholder: tr("e.g. {0}", [DSH_CONFIG.workspacePathExample]), okLabel: tr("Add"),
    note: tr("Type the path of a folder on this PC, or press Browse to pick one."),
    extraAction: { label: tr("Browse…"), onClick: pickFolderInto },
    onSubmit: async (v) => {
      const r = await Api.createWorkspace(v.replace(/^["']+|["']+$/g, "").trim());
      toast(r.created ? tr("Added as a workspace") : tr("This folder is already registered"));
      if (onAdded) onAdded(r.workspace);
    },
  });
}