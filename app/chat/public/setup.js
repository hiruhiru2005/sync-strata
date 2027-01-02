// 11/15 app1115: the start settings, the first-run guide and "stop" choices, for a relay the launcher (sync.py) started.
// - The settings sheet: the model, quality or speed, the RAM limit and the VRAM kept free, each "automatic" by default. They are
//   the launcher's settings.json (GET/POST /m/settings) and take effect at the next start.
// - The first-run guide opens by itself when /m/models says first_run (no model, or a shared part missing): the model to download,
//   how big (the shared parts it needs included), the free space, and the button (11/17: the relay's download list does the rest).
// - "Stop": Strata only, or everything (this page then loses its connection too).
// strata.js (loaded before) gives Models, loadModels, modelsPost, fmtGiB, fmtSpeed, fmtLeft, startStrata, stopStrata.
"use strict";

const Setup = (() => {
  // --- settings ---
  async function settingsCall(body) {
    let r;
    try {
      r = await fetch("/m/settings", body
        ? { method: "POST", headers: { "x-dsh-mobile": "1", "content-type": "application/json" }, credentials: "same-origin", cache: "no-store", body: JSON.stringify(body) }
        : { cache: "no-store", credentials: "same-origin" });
    } catch {
      throw new Error(tr("Cannot reach the PC"));
    }
    let b = {};
    try { b = await r.json(); } catch { /* not JSON */ }
    if (!r.ok || !b.ok) throw new Error(b.error || tr("Failed (HTTP {0})", [r.status]));
    return b;
  }

  function openSettingsSheet() {
    const body = h("div", { class: "set-body" }, h("div", { class: "sheet-note muted" }, tr("Reading the settings…")));
    const note = h("div", { class: "sheet-note muted" }, tr("Takes effect from the next start."));
    let cur = null;
    // 12/19 engine 3 (0.3.0 P3c; the owner 12/19 10:33 and 10:52): the data location - where the models and the chat cache are - and moving
    // it to another folder.  The relay's /m/data: the places and the move's state; the plan, the move, continue / put back / stop are
    // offered on the PC's own screen only.  The launcher moves; while it does, the relay refuses starts, downloads and removals.
    let data = null;      // the last GET /m/data
    let dplan = null;     // { dest, plan }: what "Check" answered, waiting for "Move"
    let dtimer = null;
    let dclosed = false;
    let dbusy = false;
    const DATA_WHY = {
      running: "It is in use. It can be moved after Strata stops.", busy: "A download, a check, a part update or a deletion is in progress.", moving: "The data location is being moved. Please wait until it finishes.", locked: "The data location is being moved. Please wait until it finishes.",
      same: "That folder is the current one, inside it, or inside the app's folder.", inside: "That folder is the current one, inside it, or inside the app's folder.", dest_not_empty: "The models or sessions folder there is not empty.",
      // 12/19 (P3b-c): why the engines stayed (the launcher's kinds)
      e_running: "An engine was running or being started.", e_busy: "Another update or engine install was in progress.", e_moving: "The data location is being moved. Please wait until it finishes.", e_refused: "The engines could not be moved there (the folder, or its free space).", e_failed: "The engines could not be moved.",
      space: "There is not enough free space there, or that drive cannot hold large files.", filesystem: "There is not enough free space there, or that drive cannot hold large files.", open: "Another program has its files open.", link: "It is in a place the app does not manage.",
    };
    const dataBox = h("div", { class: "set-group" });
    // Full app uninstall section (PC screen only, progressive disclosure: button -> selection -> warning box -> modal confirm).
    const uninstallBox = h("div", { class: "set-card set-danger", "data-uninstall-box": "1" });
    let uOpen = false;
    let uMode = "keep";
    let uPlan = null;
    let uBusy = false;
    async function uCall(method, action, mode) {
      let r;
      try {
        r = await fetch(`/m/uninstall/${action}?mode=${encodeURIComponent(mode)}&lang=${encodeURIComponent(I18n.lang || "ja")}`,
          { method, headers: { "x-dsh-mobile": "1" }, credentials: "same-origin", cache: "no-store" });
      } catch {
        throw new Error(tr("Cannot reach the PC"));
      }
      let b = {};
      try { b = await r.json(); } catch { /* not JSON */ }
      if (!r.ok && !b.error && !b.kind) throw new Error(tr("Failed (HTTP {0})", [r.status]));
      return b;
    }
    function uninstallDraw() {
      if (!data || !data.ok) { uninstallBox.replaceChildren(); uninstallBox.classList.add("hidden"); return; }
      uninstallBox.classList.remove("hidden");
      const out = [h("div", { class: "set-card-title set-danger-title" }, tr("Danger zone"))];
      if (!data.pc) {
        out.push(h("div", { class: "set-note muted small" }, tr("Uninstall can be run from the PC's screen.")));
        uninstallBox.replaceChildren(...out);
        return;
      }
      if (!uOpen) {
        out.push(
          h("div", { class: "set-danger-row" },
            h("div", { class: "set-danger-info" },
              h("div", { class: "set-label" }, tr("Uninstall Sync-Strata")),
              h("div", { class: "set-note muted small" }, tr("Choose what to remove (app, engines, shared parts, and optionally models & chats)."))),
            h("button", {
              class: "btn slim danger-outline", type: "button", disabled: uBusy, "data-uninstall-open": "1",
              onclick: () => { uOpen = true; uPlan = null; uninstallDraw(); },
            }, tr("Uninstall Sync-Strata…"))),
        );
        uninstallBox.replaceChildren(...out);
        return;
      }
      const panelKids = [
        h("div", { class: "set-label" }, tr("Uninstall Sync-Strata")),
        h("div", { class: "set-note muted small" }, tr("Choose what to remove (app, engines, shared parts, and optionally models & chats).")),
        h("div", { class: "set-choices" }, [
          h("button", {
            class: `chip${uMode === "keep" ? " on" : ""}`, type: "button", disabled: uBusy, "data-uninstall-mode": "keep",
            "aria-pressed": uMode === "keep" ? "true" : "false",
            onclick: () => { uMode = "keep"; uPlan = null; uninstallDraw(); },
          }, tr("Keep models and chats")),
          h("button", {
            class: `chip${uMode === "all" ? " on" : ""}`, type: "button", disabled: uBusy, "data-uninstall-mode": "all",
            "aria-pressed": uMode === "all" ? "true" : "false",
            onclick: () => { uMode = "all"; uPlan = null; uninstallDraw(); },
          }, tr("Remove models and chats too")),
        ]),
      ];
      if (uPlan && uPlan.plan) {
        const p = uPlan.plan;
        const rmSize = dsize(p.remove_bytes || 0);
        const targetItems = (p.remove || []).map((it) => {
          const desc = it.path || it.key || (it.count ? `${it.count}` : it.kind);
          return h("div", { class: "uninstall-item small" }, `• [${it.kind}] ${desc}`);
        });
        panelKids.push(
          h("div", { class: "uninstall-warn-box", role: "alert", "data-uninstall-warn": "1" },
            h("div", { class: "uninstall-warn-title" }, tr("Warning: This action cannot be undone")),
            h("div", { class: "set-note small" }, tr("Deleted files do not go to the Recycle Bin. Review the targets below before continuing.")),
            h("div", { class: "uninstall-sizes small" },
              h("span", { class: "uninstall-size-rm" }, tr("Will remove: {0}", [rmSize])),
              p.keep && p.keep.length ? h("span", { class: "muted" }, tr("Will keep: {0}", [dsize(p.keep_bytes || 0)])) : null),
            targetItems.length ? h("div", { class: "uninstall-list" }, ...targetItems) : null),
          h("div", { class: "model-acts" },
            h("button", {
              class: "btn slim danger", type: "button", disabled: uBusy || !p.ok, "data-uninstall-confirm": "1",
              onclick: async () => {
                const detail = uMode === "all"
                  ? tr("The app, engines, downloaded models, settings and chats will be removed from this PC.")
                  : tr("The app and engines will be removed. Your models and chats will be kept.");
                const ok = await confirmSheet({
                  title: tr("Uninstall Sync-Strata?"),
                  message: `${tr("Confirm uninstall: {0} will be permanently deleted from this PC.", [rmSize])}\n\n${detail}`,
                  okLabel: tr("Uninstall"), danger: true,
                });
                if (!ok) return;
                uBusy = true;
                uninstallDraw();
                try {
                  const res = await uCall("POST", "run", uMode);
                  if (!res.ok) throw new Error(res.error || tr("Could not start uninstall."));
                  toast(tr("Uninstalling Sync-Strata… This page will disconnect."));
                  sheet.close(true);
                } catch (e) {
                  toast(e.message);
                  uBusy = false;
                  uninstallDraw();
                }
              },
            }, tr("Proceed to uninstall…")),
            h("button", { class: "btn slim ghost", type: "button", disabled: uBusy, onclick: () => { uPlan = null; uninstallDraw(); } }, tr("Cancel")),
          ),
        );
      } else {
        panelKids.push(h("div", { class: "model-acts" },
          h("button", {
            class: "btn slim primary", type: "button", disabled: uBusy, "data-uninstall-check": "1",
            onclick: async () => {
              uBusy = true;
              uninstallDraw();
              try {
                const res = await uCall("GET", "plan", uMode);
                if (!res.ok || !res.plan) throw new Error(res.error || tr("Could not check uninstall plan."));
                uPlan = res;
              } catch (e) {
                toast(e.message);
              }
              uBusy = false;
              uninstallDraw();
            },
          }, tr("Check what will be removed")),
          h("button", {
            class: "btn slim ghost", type: "button", disabled: uBusy, "data-uninstall-close": "1",
            onclick: () => { uOpen = false; uPlan = null; uninstallDraw(); },
          }, tr("Close")),
        ));
      }
      out.push(h("div", { class: "uninstall-panel", "data-uninstall-panel": "1" }, ...panelKids));
      uninstallBox.replaceChildren(...out);
    }
    const dsize = (b) => (b >= 0.1 * GIB ? fmtGiB(b) : `${I18n.num(Math.max(1, Math.round((b || 0) / 1e6)))} MB`);
    async function dataCall(method, what, q) {
      let r;
      try {
        r = await fetch(`/m/data${what ? "/" + what : ""}${q ? "?" + q : ""}`, { method, headers: { "x-dsh-mobile": "1" }, credentials: "same-origin", cache: "no-store" });
      } catch {
        throw new Error(tr("Cannot reach the PC"));
      }
      let b = {};
      try { b = await r.json(); } catch { /* not JSON */ }
      if (!r.ok && !b.error && !b.kind) throw new Error(tr("Failed (HTTP {0})", [r.status]));
      return b;
    }
    async function dataLoad(fresh) {   // fresh: the sheet has just opened - the relay asks the launcher for the folders again
      clearTimeout(dtimer);
      try { data = await dataCall("GET", "", fresh ? "fresh=1" : ""); } catch { data = null; }
      if (dclosed) return;
      dataDraw();
      uninstallDraw();
      const m = data && data.move;
      if (m && (m.running || m.active)) dtimer = setTimeout(() => dataLoad(), 1000);   // a move is under way or stopped partway: keep looking
    }
    const dataDo = (fn) => async () => {
      if (dbusy) return;
      dbusy = true;
      dataDraw();
      try { await fn(); } catch (e) { toast(e.message); }
      dbusy = false;
      await dataLoad();
    };
    const whyLines = (blockers) => (blockers || []).map((b) => h("div", { class: "set-note small fit-warn" }, tr(DATA_WHY[b] || "Cannot be moved now")));
    function dataDraw() {
      const out = [h("div", { class: "set-label muted small" }, tr("Data location"))];
      const btn = (cls, label, fn) => h("button", { class: `btn slim ${cls}`, type: "button", disabled: dbusy, onclick: fn }, label);
      if (!data || !data.ok) { dataBox.replaceChildren(); return; }
      const m = data.move || {};
      if (!data.pc) {   // a phone: no folders, no buttons
        out.push(h("div", { class: "set-note muted small" }, tr(m.running || m.active ? "The data location is being moved. Please wait until it finishes." : "The data location can be moved from the PC's screen.")));
        dataBox.replaceChildren(...out);
        return;
      }
      out.push(h("div", { class: "set-note small" }, tr("Models: {0}", [data.models_dir || ""])), h("div", { class: "set-note small" }, tr("Chat cache: {0}", [data.sessions_dir || ""])));
      if (data.engines && data.engines.dir) out.push(h("div", { class: "set-note small" }, tr("Engines: {0}", [data.engines.dir])));   // 12/19 (P3b-c)
      const last = data.last;
      if (m.running && (m.kind === "engines" || (m.engines && m.engines.state === "moving"))) {   // 12/19 (P3b-c): the installer is moving the engines (it cannot be stopped partway)
        out.push(h("div", { class: "set-note small" }, tr("Moving the engines…")));
      } else if (m.running) {
        out.push(h("div", { class: "set-note small" }, tr("Moving… {0} / {1}", [dsize(m.done_bytes), dsize(m.total_bytes)])),
          h("div", { class: "model-acts" }, btn("ghost", tr("Stop the move"), dataDo(() => dataCall("POST", "stop")))));
      } else if (m.active) {   // stopped partway (or it failed, or the old files are open): continue, or - before the switch - put it back
        out.push(h("div", { class: "set-note small fit-warn" }, tr(last && last.state === "waiting_open" ? "Another program has the old files open. Close it, then continue." : "The move stopped partway.")));
        out.push(h("div", { class: "model-acts" }, btn("primary", tr("Continue"), dataDo(() => dataCall("POST", "resume"))),
          m.state === "copying" ? btn("ghost", tr("Restore"), dataDo(async () => { const r = await dataCall("POST", "abort"); if (!r.ok) throw new Error(tr("Cannot be moved now")); })) : null));
      } else {
        if (m.restart || (last && last.ok && last.state === "done")) out.push(h("div", { class: "set-note small ok-note" }, tr("Moved. Close the app and open it again.")));
        if (last && last.ok && last.state === "done" && last.differs) out.push(h("div", { class: "set-note muted small" }, tr("{0} files already differed from the model list before the move. The moved copies are the same as the originals.", [I18n.num(last.differs)])));
        // 12/19 (P3b-c): the engines - moved along, or still in the old place (with the reason), and the way to move them now
        const le = last && last.engines;
        if (le && le.state === "moved") out.push(h("div", { class: "set-note small ok-note" }, tr("The engines were moved too.")));
        if (le && le.state === "left") {
          out.push(h("div", { class: "set-note small fit-warn" }, tr("The engines are still in the old place.")));
          if (DATA_WHY["e_" + le.why]) out.push(h("div", { class: "set-note muted small" }, tr(DATA_WHY["e_" + le.why])));
        }
        if (data.engines_can_move && !dplan) {
          if (!(le && le.state === "left")) out.push(h("div", { class: "set-note muted small" }, tr("The engines are still in the old place.")));
          out.push(h("div", { class: "model-acts" }, btn("ghost", tr("Move the engines too"), dataDo(async () => {
            const r = await dataCall("POST", "engines");
            if (!r.ok) throw new Error(r.error || tr("Cannot be moved now"));
          }))));
        }
        if (last && last.ok && last.state === "done" && last.left) out.push(h("div", { class: "set-note small fit-warn" }, tr("{0} items could not be removed from the old folder.", [I18n.num(last.left)])));
        if (last && !last.ok && last.state === "refused") out.push(h("div", { class: "set-note small fit-warn" }, tr("Cannot be moved now")), ...whyLines(last.blockers));
        if (dplan) {
          const p = dplan.plan;
          out.push(h("div", { class: "set-note small" }, tr("{0} files, {1} will be moved to {2}.", [I18n.num(p.files), dsize(p.bytes), dplan.dest])),
            h("div", { class: "set-note muted small" }, p.same_volume ? tr("Same drive: it takes a moment.") : tr("Another drive: the files are copied and checked. Free space needed: {0} (free now: {1}).", [dsize(p.need_bytes), dsize(p.free_bytes || 0)])));
          if (p.engines && p.engines.count) out.push(h("div", { class: "set-note muted small" }, tr("{0} engines ({1}) are moved too.", [I18n.num(p.engines.count), dsize(p.engines.bytes)])));   // 12/19 (P3b-c)
          if (p.hardlinked_files) out.push(h("div", { class: "set-note muted small" }, tr("{0} files ({1}) are hard links. Moved to another drive they become full copies, and the old drive gets no space back.", [I18n.num(p.hardlinked_files), dsize(p.hardlinked_bytes)])));
          if (p.unknown_count) out.push(h("div", { class: "set-note muted small" }, tr("{0} files the app does not manage stay where they are.", [I18n.num(p.unknown_count)])));
          if (!p.ok) out.push(h("div", { class: "set-note small fit-warn" }, tr("Cannot be moved now")), ...whyLines(p.blockers));
          out.push(h("div", { class: "model-acts" },
            p.ok ? btn("primary", tr("Move"), dataDo(async () => {
              const dest = dplan.dest;
              dplan = null;
              const r = await dataCall("POST", "move", `dest=${encodeURIComponent(dest)}`);
              if (!r.ok) throw new Error(r.error || tr("Cannot be moved now"));
            })) : null,
            btn("ghost", tr("Cancel"), () => { dplan = null; dataDraw(); })));
        } else {
          out.push(h("div", { class: "model-acts" }, btn("ghost", tr("Move to another folder…"), () => openPrompt({
            title: tr("Folder to move to"), value: "", placeholder: "", okLabel: tr("Check"), note: tr("A models, a sessions and an engines folder are made inside it."),
            ...(typeof pickFolderInto === "function" ? { extraAction: { label: tr("Browse…"), onClick: pickFolderInto } } : {}),
            onSubmit: async (text) => {
              const dest = String(text || "").trim();
              const r = await dataCall("POST", "plan", `dest=${encodeURIComponent(dest)}`);
              if (!r.ok || !r.plan) throw new Error(r.error || tr("Cannot be moved now"));
              dplan = { dest: r.plan.dest || dest, plan: r.plan };
              dataDraw();
            },
          }))));
        }
      }
      dataBox.replaceChildren(...out);
    }
    const choice = (label, name, options, help) => h("div", { class: "set-group set-row" },
      h("div", { class: "set-row-head" },
        h("div", { class: "set-label" }, label),
        h("div", { class: "set-choices" }, options.map(([v, text]) => h("button", {
          class: `chip${String(cur.settings[name]) === String(v) ? " on" : ""}`, type: "button",
          "aria-pressed": String(cur.settings[name]) === String(v) ? "true" : "false",
          onclick: () => save({ [name]: v }),
        }, text)))),
      help ? h("div", { class: "set-note muted small" }, help) : null);
    // a number: "automatic" or the value (tap it to type another)
    const number = (label, name, unit, help, placeholder) => {
      const v = cur.settings[name];
      const custom = v !== "auto";
      const ask = () => openPrompt({
        title: label, value: custom ? String(v) : "", placeholder, okLabel: tr("Save"), note: help,
        onSubmit: async (text) => { await save({ [name]: text.replace(/[^\d.]/g, "") }); },
      });
      return h("div", { class: "set-group set-row" },
        h("div", { class: "set-row-head" },
          h("div", { class: "set-label" }, label),
          h("div", { class: "set-choices" },
            h("button", { class: `chip${custom ? "" : " on"}`, type: "button", "aria-pressed": custom ? "false" : "true", onclick: () => save({ [name]: "auto" }) }, tr("Automatic")),
            h("button", { class: `chip${custom ? " on" : ""}`, type: "button", "aria-pressed": custom ? "true" : "false", onclick: ask },
              custom ? `${I18n.num(v)} ${unit}` : tr("Set a value…")))),
        h("div", { class: "set-note muted small" }, help));
    };
    const setCard = (titleText, items, cls = "") => {
      const flat = (items || []).flat().filter(Boolean);
      if (!flat.length) return null;
      return h("section", { class: `set-card${cls ? " " + cls : ""}` },
        titleText ? h("div", { class: "set-card-title" }, titleText) : null,
        ...flat);
    };
    function render() {
      if (!cur) return;
      if (cur.settings && cur.settings.ram_squeeze == null) cur.settings.ram_squeeze = "auto";   // 11/16: not set = the default, on
      // 11/20 0.1.3: not set = off.  12/04 エンジン 3（検閲解除の直し 2 の続き）: 起動器の settings_raw は値の無い鍵を "auto" で返すので，
      // null だけでは当たらず，入・切のどちらも選ばれていない見え方だった（入にしたことの無い家のほとんど）．"auto" も切として見せる
      if (cur.settings && (cur.settings.refusal_reduction == null || cur.settings.refusal_reduction === "auto")) cur.settings.refusal_reduction = "off";
      // 11/16 本人: the phone connection moved out of here to its own icon on the session list (Remote.openSheet)
      // 12/04 エンジン 3（Melc．管理の決め 17:27 の B の 3）: 準備中（pending）のモデルは選べる物に出さない（起動器は選ばず，中継も断る）．
      // 今の設定がそれなら，その 1 つは残す（設定の値を隠さない）
      const pendingOf = (m) => (typeof m === "string" ? !!(modelOf(m) || {}).pending : !!(m && m.pending));
      const idOf = (m) => (typeof m === "string" ? m : m.id);
      const models = (cur.models || []).filter((m) => !pendingOf(m) || String(cur.settings.model) === idOf(m))
        .map((m) => (typeof m === "string" ? [m, (modelOf(m) || {}).name || m] : [m.id, m.name || m.id]));
      // 0.3.1 P2-5: Manual GPU selector dropdown (gpu_device <-> sync env --json gpu_choices)
      const gpuChoices = Array.isArray(cur.gpu_choices) && cur.gpu_choices.length
        ? cur.gpu_choices
        : (Spec.v && Array.isArray(Spec.v.gpu_choices) ? Spec.v.gpu_choices : []);
      const curGpuRaw = cur.settings && cur.settings.gpu_device != null ? String(cur.settings.gpu_device).trim() : "";
      const curGpu = !curGpuRaw || curGpuRaw === "auto" ? "auto" : curGpuRaw;
      let gpuRow = null;
      if (gpuChoices.length > 0 || (cur.settings && "gpu_device" in cur.settings)) {
        const gpuLabel = (g) => {
          const parts = [g.name || g.id];
          const meta = [];
          if (g.backend) meta.push(String(g.backend).toUpperCase());
          if (Number(g.vram_gib) > 0) meta.push(`${I18n.num(Math.round(Number(g.vram_gib) * 10) / 10)} GB`);
          if (g.integrated) meta.push(tr("Integrated"));
          return meta.length ? `${parts[0]} (${meta.join(" · ")})` : parts[0];
        };
        const opts = [h("option", { value: "auto" }, tr("Automatic"))];
        for (const g of gpuChoices) {
          if (!g || !g.id) continue;
          opts.push(h("option", { value: String(g.id) }, gpuLabel(g)));
        }
        if (curGpu !== "auto" && !gpuChoices.some((g) => g && String(g.id) === curGpu)) {
          opts.push(h("option", { value: curGpu }, curGpu));
        }
        const selEl = h("select", {
          class: "set-select", "aria-label": tr("GPU device"), "data-setting": "gpu_device",
          onchange: (e) => save({ gpu_device: e.target.value }),
        }, ...opts);
        selEl.value = curGpu;
        gpuRow = h("div", { class: "set-group set-row" },
          h("div", { class: "set-row-head" },
            h("div", { class: "set-label" }, tr("GPU device")),
            selEl),
          h("div", { class: "set-note muted small" }, tr("Choose which GPU runs Strata on multi-GPU PCs. Automatic selects the best GPU.")));
      }
      const startupCard = setCard(tr("Model & Startup"), [
        choice(tr("Model"), "model", [["auto", tr("Automatic")], ...models], tr("Automatic: the model that suits this PC")),
        gpuRow,
        choice(tr("Tail skip at start"), "tail_skip", [["auto", tr("Automatic")], ...SHOWN_R.filter((r) => r === 10 || !(Spec.v && Spec.v.tail_skip_off)).map((r) => [r, Spec.v && Spec.rec(String(cur.settings.model) !== "auto" ? modelOf(cur.settings.model) : null) === r ? `${rLabel(r)} · ${tr("Recommended for this PC")}` : rLabel(r)])],
          tr("Applies only when another program uses the API.")),
      ]);
      const memItems = [
        number(tr("RAM limit"), "ram_max_gib", "GiB", tr("Automatic: follows the free RAM"), "20"),
        number(tr("VRAM kept free"), "vram_reserve_mib", "MiB", tr("Automatic"), "1024"),
        choice(tr("Memory push-out"), "ram_squeeze", [["auto", tr("Push out")], ["off", tr("Leave alone")]],
          tr("When starting or switching models, other apps' memory is pushed out and given to the model. No apps are closed.")),
      ];
      if (cur.settings && "session_cache_mode" in cur.settings) {
        if (!["auto", "ram-only", "ssd"].includes(String(cur.settings.session_cache_mode))) cur.settings.session_cache_mode = "auto";
        memItems.push(choice(
          tr("Conversation switch cache"), "session_cache_mode",
          [["auto", tr("Auto")], ["ram-only", tr("RAM only (no SSD writes)")], ["ssd", tr("SSD (always save)")]],
          tr("Auto: kept in RAM when there is room, otherwise on the SSD. RAM only: nothing is written to the SSD. SSD: saved to the SSD every time and not kept in RAM. The RAM part changes from the next start."),
        ));
      }
      const memCard = setCard(tr("Memory & Performance"), memItems);

      // Context & Generation card (1M context for BOTH Melc-L q4_lite AND Balt m5n!)
      const genItems = [];
      const rawModels = (Array.isArray(cur.models) && cur.models.length) ? cur.models : ((Models.list && Models.list.models) || []);
      const lcModelObj = (m) => (typeof m === "string" ? modelOf(m) : m);
      const shapeNames = rawModels.map(lcModelObj).filter((m) => m && ["q4_lite", "m5n"].includes(m.shape) && !m.pending).map((m) => m.name || m.id);
      if (shapeNames.length && cur.settings && "long_context" in cur.settings) {
        if (cur.settings.long_context == null || cur.settings.long_context === "auto") cur.settings.long_context = "off";
        if (cur.settings.long_sessions == null || cur.settings.long_sessions === "auto") cur.settings.long_sessions = "off";
        const lcn = cur.long_context_note;
        const lcr = cur.settings.long_context === "on" && lcn && lcn.refused;
        const lcNote = !lcr ? [] : [h("div", { class: "set-note small fit-warn" },
          lcr.code === "ram" ? tr("Long context was not used at the last start. It needs {0} GB of RAM or more (this PC has {1} GB).", [I18n.num(lcr.need_gb), I18n.num(lcr.have_gb)])
            : lcr.code === "shape" ? tr("Long context was not used at the last start. It works with {0} only.", [shapeNames.join("・")])
              : tr("Long context was not used at the last start. Not enough RAM and VRAM."))];
        genItems.push(
          h("div", { class: "set-group" },
            choice(tr("Long context (1M tokens, {0} only)", [shapeNames.join("・")]), "long_context", [["off", tr("Leave alone")], ["on", tr("Use")]],
              tr("With Use, Strata starts more slowly and uses about 8 GiB more RAM.")),
            ...lcNote,
            h("div", { class: "set-note muted small" }, tr("On a PC with 32 GB of RAM or less, replies can be slow because part of the model is read from the SSD. With free RAM, it moves into RAM little by little over the first few minutes after the start.")),
            h("div", { class: "set-note muted small" }, tr("The quality of answers past 262,144 tokens has not been checked yet."))),
          choice(tr("Long conversations (over 262,144 tokens)"), "long_sessions", [["off", tr("Do not keep")], ["one", tr("Keep one")]],
            tr("A long conversation's cache is about 10 GB.")),
        );
      }
      if (typeof CtxSettings !== "undefined") genItems.push(...CtxSettings.extras());
      const ft = cur.features || {};
      if (ft.script_guard && cur.settings && "script_guard" in cur.settings) {
        if (cur.settings.script_guard == null || cur.settings.script_guard === "auto") cur.settings.script_guard = "auto";
        if (cur.settings.script_guard_words == null || cur.settings.script_guard_words === "auto") cur.settings.script_guard_words = "on";
        const sgOff = cur.settings.script_guard === "off";
        genItems.push(choice(tr("Keep the reply in the request's writing system"), "script_guard", [["auto", tr("Use")], ["off", tr("Leave alone")]],
          tr("Lowers characters of another script mixed into a reply, such as simplified Chinese in Japanese.")));
        if (ft.script_guard_words) genItems.push(choice(tr("Also lower English words mixed in"), "script_guard_words", [["on", tr("Use")], ["off", tr("Leave alone")]],
          sgOff ? tr("Has no effect while the setting above is off.") : tr("Words you wrote in the request are kept.")));
      }
      const rn = refusalNow();
      genItems.push(
        h("div", { class: "set-group" },
          choice(tr("Fewer refusals (uncensored, experimental)"), "refusal_reduction", [["off", tr("Leave alone")], ["on", tr("Reduce")]],
            tr("With Reduce, the model declines less often. Its safety behavior is weakened too, so you are responsible for what you have it write.")),
          h("div", { class: "set-note muted small" }, tr("After a switch, each earlier chat is read again from the start the first time (a long one takes one to a few minutes).")),
          rn || null),
      );
      const genCard = setCard(tr("Context & Generation"), genItems);

      // Search & Data card
      const sdItems = [];
      if (cur.settings && "search_profile" in cur.settings) {
        if (cur.settings.search_profile == null || cur.settings.search_profile === "auto") cur.settings.search_profile = "standard";
        sdItems.push(
          h("div", { class: "set-group" },
            choice(tr("Web search sources"), "search_profile", [["standard", tr("Standard")], ["full", tr("Full")]],
              tr("Standard uses the basic search sources. Full uses more search sources.")),
            h("div", { class: "set-note small fit-warn" }, tr("Use Full at your own risk. Some search sources may show a temporary limit or a verification page.")),
            h("div", { class: "set-note muted small" }, tr("Takes effect from the next search. If you run your own RustXNG (port 8888), its settings are used and this choice does nothing."))),
        );
      }
      sdItems.push(dataBox);
      if (typeof UpdateView !== "undefined") sdItems.push(...UpdateView.extras());
      const sdCard = setCard(tr("Search & Data"), sdItems);

      body.replaceChildren(...[startupCard, memCard, genCard, sdCard, uninstallBox].filter(Boolean));
    }
    // 12/04 エンジン 3（検閲解除の直し 1・2．管理の GO 17:31）: 「拒否を減らす」が動いている Strata に効いているか．起動器の settings の
    // refusal（最後の起動の設定 cfg\auto.json が掛けた方向の本数．動いているエンジンはこの設定で起きた）と，動いているか（/m/strata）から．
    // 0.1.3・0.1.4 では，入にしてもアプリを開き直すとエンジンが使い回され，効かないままになりえた（sync up は動いているエンジンを使う）．
    // 設定と違えばそう書き，同じモデル・同じ R で起動し直すボタンを出す（dsh の「今すぐ切り替える（dsh を再起動）」と同じ形）．
    // 止まっている時は出さない（上の「次の起動から反映されます」のとおり）．方向の無いモデル（12/04 までは形の違うモデル＝Melc-L）の時も出さない．
    // 文は下書き（本人の確認待ち）
    function refusalNow() {
      const st = Store.S.strata;
      const rs = cur && cur.refusal;
      const ls = rs && rs.last_start;
      const want = String(cur && cur.settings && cur.settings.refusal_reduction) === "on";
      // 12/07（draft-uncensor-1207 の画面．draft-cli-settings-1207 の M2）: 起動器の notices（共有の設定で方向が切られている・古い exe・
      // 起動の記録の照らし）を，入の時（この起動だけの入も含む）に 1 件ずつ注意の行で出す．どの戻り値の前にも並べる．文は下書き
      const ns = (rs && Array.isArray(rs.notices)) ? rs.notices : [];
      const warn = (want || (ls && ls.on)) && ns.length ? ns.map((n) => h("div", { class: "set-note small fit-warn" }, n.text)) : [];
      const withWarn = (el) => (warn.length ? h("div", { class: "set-group" }, ...warn, ...(el ? [el] : [])) : el);
      // 12/04（エンジン 2 のレビュー 18:05 の 3）: 方向のファイルが無い（壊れた入れ先・作者の並び）と，入でも掛けられない．起動し直しても
      // 変わらないので，起動し直すボタンは出さずにそう書く（止まっていても）
      // 12/05 エンジン 3（② の下書き）: available は最後の起動のモデルの方向の有無（起動器 refusal_state）．形のあるモデルで方向が無い時は，
      // 前と同じく何も出さない（下の covered）
      if (want && rs && rs.available === false && !(ls && ls.shape)) {
        return withWarn(h("div", { class: "set-note small fit-warn" }, tr("The direction files were not found, so it does not take effect. Update or reinstall Sync-Strata.")));
      }
      // 12/05（② の下書き）: covered＝そのモデルに方向がある（Melc-L も Qwen4-35B-A3B の方向があれば出す）．前の版の起動器は covered が無いので shape で
      if (!st || !st.online || !ls || (ls.covered === undefined ? ls.shape : !ls.covered)) return withWarn(null);
      // 動いているエンジンの名乗りが最後の起動の物と違えば（ほかの SYNC_HOME・ほかの道で同じ口に起こした），その設定とはみなさない（(c)）
      if (ls.model && typeof st.model === "string" && st.model && ls.model.toLowerCase() !== st.model.toLowerCase()) return withWarn(null);
      // 12/07: sync up --refusal-reduction (this start only): say so, and no restart button (it would start with the saved setting).
      // The notices of draft-uncensor-1207 (warn) are kept in front of it.
      if (ls.once && ls.once.refusal_reduction !== undefined) {
        return h("div", { class: "set-group" }, ...warn,
          h("div", { class: "set-note muted small" }, tr("Running Strata: {0} for this start only (sync up --refusal-reduction)",
            [ls.on ? tr("Reduce") : tr("Leave alone")])));
      }
      if (ls.on === want) {
        return withWarn(h("div", { class: "set-note muted small" }, ls.on ? tr("Running Strata: Reduce ({0} directions)", [ls.vectors]) : tr("Running Strata: Leave alone")));
      }
      const run = Models.list && Models.list.running;
      const m = run && run.model ? modelOf(run.model) : null;
      const r = m ? (SHOWN_R.includes(Number(run.r)) ? Number(run.r) : Spec.rec(m) || m.default_r || 7) : null;   // 12/08 (audit 8a): Melc's own
      return h("div", { class: "set-group" }, ...warn,
        h("div", { class: "set-note small fit-warn" }, tr("Not yet in the running Strata. It takes effect when Strata starts again.")),
        m ? h("button", { class: "btn slim", type: "button", onclick: async () => {
          sheet.close(true);
          try { await startStrata(m.preset, { model: m.id, r, restart: true, name: `${m.name} ${rLabel(r)}` }); } catch (e) { toast(e.message); }
        } }, tr("Apply now (restart Strata)")) : null);
    }
    async function save(change) {
      try {
        cur = await settingsCall(change);
        // 12/19: the search profile takes effect at the next search, not at the next start
        toast(change && "search_profile" in change ? tr("Saved. It takes effect from the next search") : tr("Saved. It takes effect at the next start"));
      } catch (e) {
        toast(e.message);
        throw e;
      }
      render();
    }
    const sheet = openSheet([h("div", { class: "sheet-title" }, tr("Strata settings")), note, body],   // 11/20 0.1.3 本人: 題は「Strata の設定」
      { onClose: () => { dclosed = true; clearTimeout(dtimer); } });   // 12/19 (P3c): the data location's polling ends with the sheet
    dataLoad(true);
    // 12/04: the model list too (refusalNow restarts the running model with its R: /m/models "running")
    (Spec.v ? Promise.resolve() : Spec.load()).then(() => (Models.list ? null : loadModels().catch(() => {}))).then(() => settingsCall(null))
      .then((b) => { cur = b; render(); }, (e) => body.replaceChildren(h("div", { class: "sheet-note fit-warn" }, e.message)));
  }

  // --- stop: Strata only, or everything ---
  function openStopSheet() {
    const sh = openSheet([h("div", { class: "sheet-title" }, tr("Stop")),
      sheetItem("power", tr("Stop Strata"), async () => { sh.close(true); try { await stopStrata(); } catch (e) { toast(e.message); } }),
      sheetItem("stop", tr("Stop everything (this page also disconnects)"), async () => {
        sh.close(true);
        const ok = await confirmSheet({
          title: tr("Stop everything?"),
          message: tr("To use it again, start it on the PC."),
          okLabel: tr("Stop everything"), danger: true,
        });
        if (!ok) return;
        try {
          const r = await fetch("/m/shutdown?what=all", { method: "POST", headers: { "x-dsh-mobile": "1" }, credentials: "same-origin", cache: "no-store" });
          const b = await r.json().catch(() => ({}));
          if (!r.ok || !b.ok) throw new Error(b.error || tr("Failed (HTTP {0})", [r.status]));
          if (typeof Store !== "undefined" && typeof Store.markStopped === "function") Store.markStopped();
          toast(tr("Stopping everything"));
        } catch (e) { toast(e.message); }
      }, "bad"),
      h("button", { class: "btn wide-in ghost", type: "button", onclick: () => sh.close() }, tr("Cancel"))]);
  }

  // --- the first-run guide (2-step base-model -> family tier picker) ---
  // Step 1: flat list of base models (model name + series name only; no Recommended badge, no specialty text).
  // Step 2: selected family's sizes with PC-spec Recommended badge + initial selection, Back button, and understated RAM note.
  let guideOpen = false;
  function openGuide() {
    if (guideOpen) return;
    guideOpen = true;
    const head = h("div", { class: "guide-step-head" });
    const title = h("div", { class: "sheet-title" }, tr("Choose a base model"));
    const intro = h("div", { class: "sheet-note muted" }, tr("Once the download finishes, Strata can start."));
    const list = h("div", { class: "msel-group" });
    const free = h("div", { class: "sheet-note muted hidden" });
    const all = h("button", { class: "btn wide-in primary hidden", type: "button" }, tr("Getting ready…"));
    const later = h("button", { class: "btn wide-in ghost", type: "button" }, tr("Later"));
    let closed = false;
    let timer = null;
    let step = 1;
    let famId = null;
    let selId = null;

    function activeOrMissingModel(L) {
      const ms = (L && L.models || []).filter((m) => !m.pending);
      return ms.find((m) => queueOf(m.id)) || ms.find(dlActive)
        || ms.find((m) => m.local && m.local.complete && m.shared_missing && m.shared_missing.length) || null;
    }
    function sizeNeed(m) {
      if (!m || !m.local) return 0;
      return (m.local.complete ? 0 : Math.max(0, m.local.total_bytes - m.local.have_bytes)) + (m.shared_bytes || 0);
    }
    function ramNoteText(m, fit) {
      if (m.blocked === "vram") return tr("This PC's GPU cannot run it. It needs {0} GB of VRAM or more.", [m.vram_need_gb]);   // 12/27 (0.3.0)
      if (!fit || fit.fits) return "";
      if (fit.ramShort && m.fits_ram_gib) return tr("For {0} GB+ RAM (may be slower on this PC)", [m.fits_ram_gib]);
      if (fit.vramShort && m.fits_vram_gib) return tr("For {0} GB+ VRAM (may be slower on this PC)", [m.fits_vram_gib]);
      return "";
    }
    function baseCard(fam, spec) {
      return h("button", {
        class: "msel-item strata-model guide-base-card", type: "button", "data-base-family": fam.id,
        onclick: () => {
          famId = fam.id;
          const rec = ModelFamilies.recommendInFamily(fam.models, spec);
          const first = fam.models.find((x) => !x.pending);
          selId = (rec && rec.id) || (first && first.id) || null;
          step = 2;
          render();
        },
      },
      h("div", { class: "msel-text" },
        h("div", { class: "msel-name" }, fam.base_model),
        h("div", { class: "msel-note muted" }, fam.name)),
      h("span", { class: "msel-chev", html: ICONS.chevron }));
    }
    function tierRow(m, recId, spec) {
      if (m.pending) {
        return h("div", { class: "msel-item strata-model pending", "data-model": m.id, "aria-disabled": "true" },
          h("div", { class: "msel-text" },
            h("div", { class: "msel-name" }, m.name, h("span", { class: "model-tags" }, [h("span", { class: "mini model-tag" }, tr("Coming soon"))]))));
      }
      const d = m.download;
      const q = queueOf(m.id);
      const on = selId === m.id;
      const isRec = recId === m.id;
      const fit = ModelFamilies.fitInfo(m, spec);
      const need = sizeNeed(m);
      const tags = isRec ? [h("span", { class: "mini model-tag rec" }, tr("Recommended"))] : [];
      const lines = [h("div", { class: "msel-note" }, m.local.complete
        ? tr("Downloaded · {0}", [fmtGiB(m.local.total_bytes)])
        : tr("Model · {0} to download", [fmtGiB(need)]))];
      const rn = ramNoteText(m, fit);
      if (rn) lines.push(h("div", { class: "msel-note muted ram-note" }, rn));
      const acts = [];
      if (dlActive(m)) {
        const [pct, text] = progressText(d);
        const fill = h("div", { class: "ctx-fill" });
        fill.style.width = `${pct}%`;
        lines.push(h("div", { class: "ctx-bar dl-bar" }, fill), h("div", { class: "msel-note dl-text" }, text));
        acts.push(h("button", { class: "btn slim ghost", type: "button", onclick: (e) => { e.stopPropagation(); act(() => modelsPost("cancel", m.id)); } }, tr("Stop the download")));
      } else if (q) {
        lines.push(h("div", { class: "msel-note" }, tr("Waiting to download")));
        acts.push(h("button", { class: "btn slim ghost", type: "button", onclick: (e) => { e.stopPropagation(); act(() => modelsPost("cancel", m.id)); } }, tr("Take off the list")));
      } else if (d && d.state === "failed" && d.error) {
        lines.push(h("div", { class: "msel-note fit-warn" }, dlFailText(d)));
      }
      return h("div", {
        class: `msel-item strata-model${on ? " current" : ""}`, role: "radio", tabindex: "0",
        "data-model": m.id, "aria-checked": on ? "true" : "false",
        onclick: (e) => { if (e.target.closest("button")) return; selId = m.id; render(); },
        onkeydown: (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); selId = m.id; render(); } },
      },
      h("div", { class: "msel-text" },
        h("div", { class: "msel-name" }, m.name, tags.length ? h("span", { class: "model-tags" }, tags) : null),
        lines, acts.length ? h("div", { class: "model-acts" }, acts) : null),
      on ? h("span", { class: "msel-check", html: ICONS.check }) : null);
    }
    async function act(fn) {
      try { await fn(); } catch (e) { toast(e.message); }
      await loadModels();
      render();
    }
    function render() {
      const L = Models.list;
      if (!L) return;
      const grouped = ModelFamilies.classify(L);
      const spec = ModelFamilies.specOf(L, Spec.v);
      const liveM = activeOrMissingModel(L);
      const queued = (L.queue || []).length > 0;
      const lacks = !!liveM && (!liveM.local.complete || (liveM.shared_pending && liveM.shared_pending.length > 0));

      if (!L.first_run && !lacks && !queued) {
        head.replaceChildren();
        title.textContent = tr("Ready");
        intro.textContent = tr("Strata can start now.");
        list.replaceChildren();
        free.textContent = "";
        free.classList.add("hidden");
        all.classList.remove("hidden");
        all.textContent = tr("Start Strata");
        all.disabled = !!(Store.S.strata && Store.S.strata.online);
        if (typeof EnvCheck !== "undefined") EnvCheck.guide(list, all);
        all.onclick = () => {
          const allReady = (L.models || []).filter((x) => !x.pending && x.local && x.local.complete && x.blocked !== "vram");
          const m2 = (selId && allReady.find((x) => x.id === selId))
            || allReady.find((x) => !x.legacy && x.recommended) || allReady.find((x) => !x.legacy && x.recommend !== false)
            || allReady.find((x) => x.recommend !== false) || allReady[0];
          const r = Spec.rec(m2) || (m2 && m2.default_r) || 7;
          if (m2) startStrata(m2.preset, { model: m2.id, r, name: `${m2.name} ${rLabel(r)}` }).catch((e) => toast(e.message));
          sh.close();
        };
        return;
      }

      // If a download or shared-part fetch is already active, jump directly to its family in Step 2.
      if (liveM && step === 1) {
        const lf = grouped.families.find((f) => f.models.some((x) => x.id === liveM.id));
        if (lf) { famId = lf.id; selId = liveM.id; step = 2; }
      }

      const families = grouped.families;
      const fam = step === 2 ? families.find((f) => f.id === famId) : null;
      if (step === 1 || !fam) {
        step = 1;
        head.replaceChildren();
        title.textContent = tr("Choose a base model");
        intro.textContent = tr("Once the download finishes, Strata can start.");
        list.replaceChildren(...families.map((f) => baseCard(f, spec)));
        free.textContent = "";
        free.classList.add("hidden");
        all.classList.add("hidden");
        return;
      }

      const rec = ModelFamilies.recommendInFamily(fam.models, spec);
      const recId = rec ? rec.id : null;
      let m = fam.models.find((x) => x.id === selId && !x.pending) || (rec && rec.model) || fam.models.find((x) => !x.pending) || null;
      if (m) selId = m.id;

      const backBtn = h("button", {
        class: "btn slim ghost guide-back", type: "button",
        onclick: () => { step = 1; famId = null; selId = null; render(); },
      }, h("span", { class: "guide-back-ico", html: ICONS.back }), tr("Back"));
      head.replaceChildren(backBtn);
      title.textContent = fam.name;
      intro.textContent = fam.base_model;

      const shared = sharedRow(L, () => act(() => stopSharedParts()));
      list.replaceChildren(...fam.models.map((x) => tierRow(x, recId, spec)), ...(shared ? [shared] : []));
      const need = m ? sizeNeed(m) : 0;
      const fb = (m && m.free_bytes) ?? L.free_bytes;
      free.classList.remove("hidden");
      free.textContent = fb != null ? tr("Free space: {0} (to download: {1})", [fmtGiB(fb), fmtGiB(need)]) : tr("To download: {0}", [fmtGiB(need)]);
      free.classList.toggle("fit-warn", fb != null && fb < need + 2 * GIB);
      const resume = !!m && m.local.have_bytes + m.local.partial_bytes > 0 && !m.local.complete;
      all.classList.remove("hidden");
      all.textContent = queued ? tr("Downloading…") : resume ? tr("Resume the download") : tr("Download ({0})", [fmtGiB(need)]);
      all.disabled = queued || !m || m.blocked === "vram";
      all.onclick = () => m && act(() => modelsPost("download", m.id));
      if (typeof EnvCheck !== "undefined") EnvCheck.guide(list, all);
    }
    async function poll() {
      if (!Spec.v) await Spec.load();
      await loadModels();
      if (closed) return;
      render();
      timer = setTimeout(poll, Models.list && (Models.list.active || (Models.list.queue || []).length) ? 1000 : 3000);
    }
    later.onclick = () => sh.close();
    const sh = openSheet([head, title, intro, list, free, all, later], {
      onClose: () => { closed = true; guideOpen = false; clearTimeout(timer); try { sessionStorage.setItem("dsh-setup-later", "1"); } catch { /* private */ } },
    });
    render();
    poll();
  }

  // opens the guide once per page load, when logged in and the relay says first_run (not again after "Later" in this tab)
  let asked = false;
  async function maybeGuide() {
    if (asked || Store.S.conn !== "online") return;
    asked = true;
    try { if (sessionStorage.getItem("dsh-setup-later")) return; } catch { /* private */ }
    await loadModels();
    const L = Models.list;
    if (L && L.catalog_error && !(L.models || []).length) { toast(tr("Could not read the model list.")); return; }
    if (L && L.first_run && guideHasWork(L)) openGuide();
  }
  function guideHasWork(L) {
    const ms = (L.models || []).filter((m) => !m.pending);
    if ((L.queue || []).length || ms.some(dlActive)) return true;
    const active = ms.filter((m) => !m.legacy);
    const pool = active.length ? active : ms;
    return pool.some((m) => {
      const need = (m.local.complete ? 0 : m.local.total_bytes - m.local.have_bytes) + (m.shared_bytes || 0);
      return need > 0;
    });
  }
  Store.on((topic) => { if (topic === "conn") maybeGuide(); });
  setTimeout(maybeGuide, 1500);

  // 11/20 0.1.3 本人の決定（GitHub Issue #5）: 画面の言語を起動の道具の設定 ui_lang にも残し，窓の部品（閉じる小窓・起動中・状態の窓）が
  // 同じ言語で出るようにする．「自動」は auto（窓の部品は OS の言語）．起動の道具から起こした中継でなければ何もしない（404 は黙る）
  async function saveLang(code) {
    try { await settingsCall({ ui_lang: code || "auto" }); } catch { /* 起動の道具が無い中継・古い起動の道具 */ }
  }
  // 開いたときに 1 回: 0.1.2 までに画面で選んだ言語（この端末にだけ残っていた）を ui_lang にそろえる
  async function syncLang() {
    try {
      const b = await settingsCall(null);
      const want = I18n.saved() || "auto";
      if (b.settings && b.schema && b.schema.ui_lang && (b.settings.ui_lang || "auto") !== want) await saveLang(want);
    } catch { /* 同上 */ }
  }
  return { openSettingsSheet, openStopSheet, openGuide, settingsCall, saveLang, syncLang, launcher: () => !!(Models.list && Models.list.launcher) };
})();
