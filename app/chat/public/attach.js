// 10/30 作者の決め：スマホ版の画面で，＋ボタンから画像（対応しているならファイルも）を送れるようにする．
// 画像は dsh の送信の部品 {type:"image", mediaType, data(base64), name} で送る（png・jpeg・webp・gif．大きい写真は画像の読み取りの上限の面積（0.2.2 から．11/17 からは長い辺 768 px，その前は 2,048）の
// JPEG に縮める）．ファイルは POST /api/session/uploadFileBinary?sessionId=…&name=…（中身そのまま）で dsh に預け，返ってきた控えを
// {type:"file", receiptId} で送る（dsh-client-file-upload と同じ道）．
// 画像を読めるのは dsh の設定の「画像あり」のモデル（strata-vision）だけで，ほかのモデルに送ると dsh が断る
// （session/attachment-invalid，MODEL_DOES_NOT_SUPPORT_IMAGES）ので，今のモデルが画像なしなら確かめてから切り替えて送る．
// Strata が画像なしで動いているときは送らずに知らせる（Strata が要求ごと断るため．付けた画像は入力欄に残る）．
"use strict";

const Attach = (() => {
  const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];
  // 11/17 作者の決め：解像度を 750 くらいに落として，画像の読み取り（エンコーダ）を速くする: 長い辺 768 px に縮める．
  // 768 は画像の読み取りの元の大きさ（mmproj の clip.vision.image_size．16 px の区切り × 2×2 で 32 px が 1 トークン）．
  // エンジン側の上限（起動の設定の vision.max_tokens）も 768×768＝576 トークンに合わせる
  // 0.2.2 #16（12/16 作者の決め，エンジン 1 と合わせた）: 長い辺 768 px の決め打ちをやめ，serve の読み取りの上限の面積
  // （image_max_tokens × image_token_px²．中継の /m/strata が serve の /metrics から渡す）に縮める．比は保つので，横長・縦長の
  // 画像も上限のトークンを使い切る．上限が上がれば画面を直さずに大きく送る．値が無い時（Strata が止まっている・Hy4・Inkling・
  // 古い serve）は 576 と 32 で，0（上限なし）の時は dsh の上限（画素の数 2048×2048・長い辺 8,192 px）だけで縮める．
  // 16 の 2 つ目の直し（12/16 エンジン 3．管理 10:22）: 前は dsh の上限を「長い辺 2,048 px」と誤って書き，横長・縦長の画像を読み取りの
  // 上限より小さく縮めていた（16:9 は 3,136 トークンの上限で 2,304）．dsh-0.2.0-rc.2 の上限は，預かる時（dsh-attachment-local の
  // normalizedImageMaxPixels・normalizedImageMaxDimension）も頼みに入れる時（dsh-llm-pi-ai の requestImagePixelBudget）も画素の数
  // 4,194,304 で，長い辺は 8,192 px まで通す
  const FALLBACK_TOKENS = 576;
  const FALLBACK_TOKEN_PX = 32;
  const DSH_MAX_PIXELS = 2048 * 2048;
  const DSH_MAX_DIMENSION = 8192;
  // 縮める先の {w, h}（縮めなくてよい時は null）．上限がある時は辺を 1 トークンの px の倍に切り下げる: 読み取りは辺をその倍に
  // 四捨五入してから上限と比べ，超えた時だけ比を保って切り下げる（mtmd の mtmd-image.cpp の calc_size_preserved_ratio・自前の塔の
  // image_prep.cpp の smart_resize．エンジン 1 が確かめた）ので，倍でない辺は面積の内でも四捨五入で上限を超え，縮め直されることがある
  function sizeFor(w, h) {
    const st = (typeof Store !== "undefined" && Store.S && Store.S.strata) || {};
    const tokens = Number.isFinite(st.image_max_tokens) && st.image_max_tokens >= 0 ? st.image_max_tokens : FALLBACK_TOKENS;
    const px = Number.isFinite(st.image_token_px) && st.image_token_px > 0 ? st.image_token_px : FALLBACK_TOKEN_PX;
    let s = Math.min(1, Math.sqrt(DSH_MAX_PIXELS / (w * h)), DSH_MAX_DIMENSION / Math.max(w, h));
    if (tokens > 0) s = Math.min(s, Math.sqrt((tokens * px * px) / (w * h)));
    if (s >= 1) return null;
    // 1e-6: 1600 × 0.64 は 1023.99… でなく 1024 に
    const side = (v) => { const x = Math.floor(v * s + 1e-6); return tokens > 0 ? Math.max(px, Math.floor(x / px) * px) : Math.max(1, x); };
    return { w: side(w), h: side(h) };
  }
  const MAX_BYTES = 3 * 1024 * 1024;

  const isImage = (file) => /^image\//.test(file.type || "") || /\.(png|jpe?g|webp|gif|heic|heif|bmp)$/i.test(file.name || "");
  const fmtSize = (n) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

  // 隠した <input type=file> で選ばせる．選ばずに閉じたときは [] を返す
  function pick({ accept = "", capture = null, multiple = true } = {}) {
    return new Promise((resolve) => {
      const input = h("input", { type: "file", accept: accept || null, capture, multiple: multiple || null, style: "display:none" });
      const done = (files) => { input.remove(); resolve(files); };
      input.addEventListener("change", () => done([...(input.files || [])]));
      input.addEventListener("cancel", () => done([]));
      document.body.append(input);
      input.click();
    });
  }

  function base64(blob) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result).replace(/^data:[^,]*,/, ""));
      r.onerror = () => reject(r.error || new Error(tr("Cannot read it")));
      r.readAsDataURL(blob);
    });
  }

  async function imagePart(file) {
    let blob = file;
    let type = (file.type || "").toLowerCase();
    let bmp = null;
    try { bmp = await createImageBitmap(file); } catch { /* この端末のブラウザーでは描けない形式 */ }
    const size = bmp ? sizeFor(bmp.width, bmp.height) : null;
    const big = !!size;
    if (!IMAGE_TYPES.includes(type) || file.size > MAX_BYTES || big) {
      if (!bmp) throw new Error(tr("{0}: this image format cannot be read", [file.name || tr("image")]));
      const c = document.createElement("canvas");
      c.width = size ? size.w : bmp.width;
      c.height = size ? size.h : bmp.height;
      c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
      blob = await new Promise((res) => c.toBlob(res, "image/jpeg", 0.85));
      if (!blob) throw new Error(tr("{0}: could not be made smaller", [file.name || tr("image")]));
      type = "image/jpeg";
    }
    if (bmp && bmp.close) bmp.close();
    const name = type === "image/jpeg" && !/\.jpe?g$/i.test(file.name || "") ? `${(file.name || "image").replace(/\.[^.]*$/, "")}.jpg` : (file.name || "image");
    return { type: "image", mediaType: type, data: await base64(blob), name };
  }

  function visionModel() {
    const cat = Store.S.catalog;
    const g = cat && cat.groups.find((x) => x.id === "strata");
    // 11/10: 画像を読めないモデルの会話に画像を付けたら，R7（いつもの精度）に切り替える（無ければ前からの strata-vision）
    return (g && (g.models.find((m) => m.id === "strata-r7") || g.models.find((m) => /vision/i.test(m.id)))) || null;
  }
  // 11/10: strata-r4 .. strata-r7 も画像あり（dsh の設定で input に image）．画像を付けても strata-vision に切り替えない（選んだ R が外れるので）
  const acceptsImages = (sel) => !!(sel && sel.provider === "strata" && (/vision/i.test(sel.model || "") || /^strata-r\d+$/.test(sel.model || "")));
  function vulkanNoVision() {
    const st = Store.S.strata;
    if (st && st.vision_unavailable_reason === "vulkan_no_vision") return true;
    if (st && st.vision_available === false && st.backend === "vulkan") return true;
    if (typeof Spec !== "undefined" && Spec.v && Spec.v.vision_available === false && Spec.v.backend === "vulkan") return true;
    if (typeof Models !== "undefined" && Models.list && Models.list.vision_available === false && Models.list.backend === "vulkan") return true;
    return false;
  }

  // atts: [{kind: "image" | "file", file}]．sel: その会話の今のモデル（新しい会話では選んだもの）
  async function send({ sessionId, text, atts, mode = "queue", sel }) {
    if (atts.some((a) => a.kind === "image")) {
      const st = Store.S.strata;
      if (vulkanNoVision() && !(st && st.online && st.images)) {
        throw new Error(tr("Image reading is not available with the Vulkan backend on this PC."));
      }
      if (st && st.online && !st.images) {
        throw new Error(tr("The running Strata cannot read images. Restart Strata, then send again (the images are still in the box)"));
      }
      if (!acceptsImages(sel)) {
        const vm = visionModel();
        if (!vm) throw new Error(tr("dsh has no model that reads images (strata-vision) in its settings"));
        const ok = await confirmSheet({
          title: tr("Switching to a model that reads images"),
          message: tr("Only “{0}” can read images. This conversation will switch to it before sending (you can switch back later).", [vm.name]),
          okLabel: tr("Switch and send"),
        });
        if (!ok) throw new Error(tr("Not sent (the images are still in the box)"));
        const eff = sel && sel.reasoningEffort;
        await Api.selectModel(sessionId, "strata", vm.id, eff).catch(() => Api.selectModel(sessionId, "strata", vm.id));
      }
    }
    return Api.prompt(sessionId, text, mode, await parts(sessionId, atts));
  }

  // 付けたものを送信の部品に（画像は縮めて base64，ファイルは預けて控え）．11/14: スラッシュ命令の submittedAttachments もこの形
  async function parts(sessionId, atts) {
    const out = [];
    for (const a of atts) {
      if (a.kind === "image") out.push(await imagePart(a.file));
      else out.push({ type: "file", receiptId: (await Api.uploadFile(sessionId, a.file)).receiptId });
    }
    return out;
  }

  // ＋ボタンのシート: 写真・カメラ・ファイル．選んだものを add(files, kind) に渡す
  function openSheetFor(add) {
    const noVis = vulkanNoVision() && !(Store.S.strata && Store.S.strata.online && Store.S.strata.images);
    const row = (ic, title, note, fn, disabled = false) => h("button", {
      class: `sheet-item with-icon${disabled ? " muted" : ""}`, type: "button", disabled,
      ...(disabled ? { "aria-disabled": "true" } : {}),
      onclick: async () => { if (disabled) return; s.close(true); const f = await fn(); if (f.length) add(f); },
    },
    icon(ic),
    h("span", { class: "att-row" }, h("span", {}, title), h("span", { class: "muted small" }, note)));
    const s = openSheet([
      h("div", { class: "sheet-title" }, tr("Attach images or files")),
      // Attach.pick を通して呼ぶ（試験で選ぶ部分を差し替えられるように）
      row("image", tr("Choose photos or images"), noVis ? tr("Not available with the Vulkan backend on this PC") : tr("Sent as images. Strata (with images) looks at them and answers"), () => Attach.pick({ accept: "image/*" }).then((f) => f.map((x) => ({ file: x, kind: "image" }))), noVis),
      row("camera", tr("Take a photo"), noVis ? tr("Not available with the Vulkan backend on this PC") : tr("The photo is sent as an image"), () => Attach.pick({ accept: "image/*", capture: "environment", multiple: false }).then((f) => f.map((x) => ({ file: x, kind: "image" }))), noVis),
      row("file", tr("Choose files"), tr("Uploaded to dsh as files (images too). The agent reads them"), () => Attach.pick({}).then((f) => f.map((x) => ({ file: x, kind: "file" })))),
    ]);
  }

  return { pick, isImage, fmtSize, send, parts, visionModel, openSheetFor, vulkanNoVision };
})();
