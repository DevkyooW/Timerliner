/* Timerliner 控制台前端（无依赖） */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const state = {
    health: null,
    offline: true,
    restarting: false,
    tasks: [],
    counts: {},
    formats: null,
    expanded: new Set(),
    autoScroll: new Set(),
    details: new Map(),
    ticking: false,
    toastTimer: null,
    detect: null,
    jypack: null,
    preview: null,
    timelines: null,
    tlAll: false,
    tlSel: new Set(),
    // 素材封包 / 重链
    relinkDirs: [],
    relinkPlan: null,
    relinkChoices: {},
    relinkPayload: null,
    busy: false,
    // 文件搜索视图（缩略图 / 列表 / 大中小图标）与弱匹配对比窗口
    search: { key: null, sel: "", mode: "md" },
    compare: { key: null, focus: "" },
  };
  let detectTimer = null;
  let detectSeq = 0;
  let jypackSeq = 0;
  let previewSeq = 0;
  let timelinesSeq = 0;
  const SOURCE_ONLY_FORMATS = new Set(["jypack", "draft"]);

  // ---------------------------------------------------------------- theme
  function currentTheme() {
    return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
  }
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem("timerliner-theme", theme); } catch (e) { /* ignore */ }
    const btn = $("#btn-theme");
    if (btn) btn.textContent = theme === "light" ? "深色模式" : "浅色模式";
  }
  function toggleTheme() {
    applyTheme(currentTheme() === "light" ? "dark" : "light");
  }

  // ------------------------------------------------------ XML 来源软件识别
  const CONF_LABEL = { high: "高", medium: "中", low: "低", user: "手动指定" };

  function renderDetectHint() {
    const el = $("#f-detect");
    if (!el) return;
    const sel = $("#f-xmlsrc");
    const src = sel ? sel.value : "auto";
    if (src !== "auto") {
      const opt = sel.options[sel.selectedIndex];
      el.textContent = "已手动指定来源：" + (opt ? opt.textContent : src) + "（不使用自动判断）";
      return;
    }
    const d = state.detect;
    if (!d) {
      el.textContent = "选好输入文件后自动判断是哪个软件导出的 XML";
      return;
    }
    if (d.error) {
      el.textContent = "无法判断来源：" + d.error;
      return;
    }
    const bits = ["自动识别：" + (d.label || d.app || "未知")];
    if (d.confidence) bits.push("置信度 " + (CONF_LABEL[d.confidence] || d.confidence));
    if (d.xml_kind === "xmeml" && d.version) bits.push("xmeml v" + d.version);
    if (d.format) bits.push("格式 " + d.format);
    if (d.signals && d.signals.length) bits.push("依据：" + d.signals.join("、"));
    if (d.optimizations && d.optimizations.length) bits.push("将映射：" + d.optimizations.join("、"));
    el.textContent = bits.join(" · ");
  }

  function scheduleDetect() {
    clearTimeout(detectTimer);
    detectTimer = setTimeout(runDetect, 350);
  }

  async function runDetect() {
    const input = $("#f-input").value.trim();
    if (!input) {
      state.detect = null;
      state.jypack = null;
      state.preview = null;
      renderAllHints();
      return;
    }
    const seq = ++detectSeq;
    try {
      const d = await api("/api/detect?path=" + encodeURIComponent(input), { timeout: 8000 });
      if (seq !== detectSeq) return;
      state.detect = d;
    } catch (err) {
      if (seq !== detectSeq) return;
      state.detect = { error: err && err.message ? err.message : "请求失败" };
    }
    renderAllHints();
    await runJypackInspect();
    await runTimelines();
    if (isXmlInput(input)) await runPreview();
  }

  function renderAllHints() {
    renderDetectHint();
    renderFormatHint();
    syncTargetOptions();
    renderCompatHint();
    renderXmlVisibility();
    renderJypack();
    updatePreview();
  }

  function fmtLabel(name) {
    if (!state.formats) return name;
    const f = (state.formats.formats || []).find((x) => x.name === name);
    return f ? f.label : name;
  }

  // 输入识别提示（选择文件后立即显示，跟随文件自动判断）
  function renderFormatHint() {
    const el = $("#f-input-hint");
    if (!el) return;
    const kind = $("#f-kind") ? $("#f-kind").value : "convert";
    const d = state.detect;
    const input = $("#f-input").value.trim();
    if (!input) {
      el.textContent = "选择后自动识别格式，并决定可用的转换方式";
      return;
    }
    if (!d) { el.textContent = "识别中…"; return; }
    if (d.error) { el.textContent = "未能识别：" + d.error; return; }
    const bits = ["已识别：" + fmtLabel(d.format) + "（" + d.format + "）"];
    if (d.label) bits.push("来源：" + d.label);
    if (SOURCE_ONLY_FORMATS.has(d.format)) bits.push("只读来源格式，可导出为 OTIO / FCPXML / XML / PRPROJ / DRT / DRP / DRA / EDL / AAF");
    if (d.format === "dra") bits.push("DRA 项目存档：读取 project.drp + MediaFiles/（媒体/代理），失效路径按文件名重链到 MediaFiles");
    if (d.signals && d.signals.length) bits.push("依据：" + d.signals.join("、"));
    if (kind === "extract" && !SOURCE_ONLY_FORMATS.has(d.format)) bits.push("提示：解包只对 JYPACK / 剪映草稿有效");
    el.textContent = bits.join(" · ");
  }

  function isXmlInput(p) {
    const d = state.detect;
    if (d && (d.format === "xmeml" || d.format === "fcpxml")) return true;
    return /\.(xml|fcpxml|fcpxmld)$/i.test(String(p || "").trim());
  }

  // 只有输入是 XML 时才显示「XML 来源软件」；默认自动判断
  function renderXmlVisibility() {
    const wrap = $("#wrap-xmlsrc");
    if (!wrap) return;
    const kind = $("#f-kind") ? $("#f-kind").value : "convert";
    wrap.classList.toggle("hidden", !(kind === "convert" && isXmlInput($("#f-input").value.trim())));
  }

  // 预览解析结果（XML 自动判断后直接显示）
  async function runPreview() {
    const input = $("#f-input").value.trim();
    const el = $("#f-xml-preview");
    if (!input || !isXmlInput(input)) {
      state.preview = null;
      if (el) el.classList.add("hidden");
      return;
    }
    const seq = ++previewSeq;
    const src = $("#f-xmlsrc") ? $("#f-xmlsrc").value : "auto";
    try {
      const p = await api("/api/preview?path=" + encodeURIComponent(input) +
        "&xmlSource=" + encodeURIComponent(src), { timeout: 15000 });
      if (seq !== previewSeq) return;
      state.preview = p;
    } catch (err) {
      if (seq !== previewSeq) return;
      state.preview = { error: err && err.message ? err.message : "预览失败" };
    }
    renderPreview();
  }

  function renderPreview() {
    const el = $("#f-xml-preview");
    if (!el) return;
    const p = state.preview;
    if (!p) { el.classList.add("hidden"); el.textContent = ""; return; }
    if (p.error) { el.textContent = "预览失败：" + p.error; el.classList.remove("hidden"); return; }
    const bits = [];
    if (p.name) bits.push("时间线「" + p.name + "」");
    if (p.rate) bits.push(p.rate + " fps");
    if (p.track_count != null) bits.push(p.track_count + " 轨");
    if (p.clip_count != null) bits.push(p.clip_count + " 片段");
    if (p.transition_count) bits.push(p.transition_count + " 转场");
    if (p.effect_count) bits.push(p.effect_count + " 变速/效果");
    if (p.report && p.report.mapped) {
      const m = p.report.mapped;
      const mapped = [];
      if (m.speed) mapped.push("变速 " + m.speed);
      if (m.freeze) mapped.push("冻结帧 " + m.freeze);
      if (m.transitions) mapped.push("转场 " + m.transitions);
      if (mapped.length) bits.push("将映射：" + mapped.join("、"));
      if (p.report.dropped_count) bits.push("将丢弃 " + p.report.dropped_count + " 项");
    }
    el.textContent = "预览：" + bits.join(" · ");
    el.classList.remove("hidden");
  }

  // ------------------------------------------------------ JYPACK 选项（多时间线 / 素材）
  function isJypackInput(p) {
    const s = String(p || "").trim();
    if (/\.(jypack|zip|dra)$/i.test(s)) return true;
    const d = state.detect;
    return !!(d && (d.format === "jypack" || d.format === "draft" || d.format === "dra"));
  }

  async function runJypackInspect() {
    const input = $("#f-input").value.trim();
    if (!isJypackInput(input)) {
      state.jypack = null;
      renderJypack();
      return;
    }
    const seq = ++jypackSeq;
    try {
      const d = await api("/api/jypack/inspect?path=" + encodeURIComponent(input), { timeout: 15000 });
      if (seq !== jypackSeq) return;
      state.jypack = d;
    } catch (err) {
      if (seq !== jypackSeq) return;
      state.jypack = null;
    }
    renderJypack();
  }

  function renderJypack() {
    const wrap = $("#wrap-jypack");
    if (!wrap) return;
    const kind = $("#f-kind") ? $("#f-kind").value : "convert";
    const d = state.jypack;
    const show = kind === "convert" && d && d.ok;
    wrap.classList.toggle("hidden", !show);
    if (!show) return;

    const timelines = d.timelines || [];
    const tlCount = d.timeline_count || timelines.length;
    const hasMedia = !!d.has_media;
    const isDra = d.kind === "dra";
    const isFolder = d.kind === "draft_folder";
    const what = isDra ? "DaVinci Resolve 项目存档 (DRA)" : (isFolder ? "剪映草稿文件夹" : "JYPACK 包");
    const bits = [`${what}：共 ${tlCount} 条时间线`];
    if (isDra) {
      bits.push(hasMedia ? `MediaFiles 含 ${d.media_count} 个媒体/代理文件` : "未包含媒体文件");
    } else {
      bits.push(hasMedia ? `含 ${d.media_count} 个素材文件` : "没有打包素材文件");
    }
    if (timelines.some((t) => t.encrypted)) bits.push("含加密时间线（离线解密失败）");
    $("#jp-info").textContent = bits.join(" · ");
    const mediaRow = $("#jp-media-row");
    mediaRow.classList.toggle("hidden", !hasMedia);
  }

  // ------------------------------------------------------ 多时间线选择（复选下拉 + 全部）
  async function runTimelines() {
    const input = $("#f-input").value.trim();
    if (!input) {
      state.timelines = null;
      state.tlSel = new Set();
      state.tlAll = false;
      renderTimelines();
      return;
    }
    const seq = ++timelinesSeq;
    try {
      const d = await api("/api/timelines?path=" + encodeURIComponent(input), { timeout: 15000 });
      if (seq !== timelinesSeq) return;
      state.timelines = d;
      const items = d.timelines || [];
      if (!state.tlSel.size || !items.some((t) => state.tlSel.has(t.index))) {
        state.tlSel = new Set(items.length ? [items[0].index] : []);
      }
      state.tlAll = items.length > 0 && items.every((t) => state.tlSel.has(t.index));
    } catch (err) {
      if (seq !== timelinesSeq) return;
      state.timelines = null;
      state.tlSel = new Set();
    }
    renderTimelines();
    renderPreview();
  }

  function tlMetaText(t) {
    const bits = [];
    if (t.fps) bits.push((+t.fps).toFixed(3).replace(/\.?0+$/, "") + "fps");
    if (t.width && t.height) bits.push(t.width + "×" + t.height);
    return bits.join(" ");
  }

  function renderTimelines() {
    const wrap = $("#wrap-timelines");
    if (!wrap) return;
    const kind = $("#f-kind") ? $("#f-kind").value : "convert";
    const items = (state.timelines && state.timelines.timelines) || [];
    const show = items.length > 1 && kind === "convert";
    wrap.hidden = !show;
    wrap.classList.toggle("hidden", !show);
    if (!show) return;
    const menu = $("#tl-menu");
    menu.innerHTML = items.map((t) => {
      const id = String(t.id || "").slice(0, 12);
      const meta = tlMetaText(t);
      const checked = state.tlSel.has(t.index) ? "checked" : "";
      return `<label class="tl-item" role="option" data-index="${t.index}">
        <input type="checkbox" data-tlindex="${t.index}" ${checked}>
        <span class="tl-id" title="${esc(t.id || "")}">#${t.index}${id ? " · " + esc(id) : ""}</span>
        <span class="tl-name" title="${esc(t.name)}">${esc(t.name)}</span>
        ${meta ? `<span class="tl-meta">${esc(meta)}</span>` : ""}
      </label>`;
    }).join("");
    renderTlSummary();
  }

  function renderTlSummary() {
    const items = (state.timelines && state.timelines.timelines) || [];
    const n = [...state.tlSel].length;
    const sum = $("#tl-summary");
    if (sum) {
      sum.textContent = state.tlAll && items.length > 1
        ? `全部 ${items.length} 条时间线`
        : `已选 ${n}/${items.length} 条时间线`;
    }
    const all = $("#tl-all");
    if (all) all.checked = state.tlAll && items.length > 1;
    const hint = $("#tl-hint");
    if (hint) {
      hint.textContent = state.tlAll && items.length > 1
        ? "将导出全部时间线：每条时间线单独一个文件（<文件名>_<时间线名>.<扩展名>），输出到 <文件名>_timelines 目录"
        : "将只导出勾选的时间线；勾选右侧「全部」可一次导出所有时间线";
    }
  }

  const STATUS_LABEL = {
    queued: "排队中",
    running: "运行中",
    succeeded: "已完成",
    failed: "失败",
    cancelled: "已取消",
    interrupted: "已中断",
  };
  const KIND_LABEL = { convert: "转换", inspect: "检查", extract: "解包" };

  // ---------------------------------------------------------------- helpers
  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }
  function baseName(p) {
    const s = String(p || "").replace(/[\\/]+$/, "");
    const i = Math.max(s.lastIndexOf("\\"), s.lastIndexOf("/"));
    return i >= 0 ? s.slice(i + 1) : s;
  }
  function baseNoExt(p) {
    const b = baseName(p);
    const i = b.lastIndexOf(".");
    return i > 0 ? b.slice(0, i) : b;
  }
  function dirName(p) {
    const s = String(p || "").replace(/[\\/]+$/, "");
    const i = Math.max(s.lastIndexOf("\\"), s.lastIndexOf("/"));
    return i >= 0 ? s.slice(0, i) : "";
  }
  function pathSep(p) {
    return /^[a-zA-Z]:/.test(String(p || "")) || String(p || "").includes("\\") ? "\\" : "/";
  }
  function fmtUptime(sec) {
    sec = Math.max(0, Math.floor(sec));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    if (h > 0) return `${h}h${String(m).padStart(2, "0")}m`;
    if (m > 0) return `${m}m${String(s).padStart(2, "0")}s`;
    return `${s}s`;
  }
  function fmtDur(sec) {
    if (sec == null || !isFinite(sec)) return "";
    if (sec < 60) return sec.toFixed(sec < 10 ? 1 : 0) + "s";
    return Math.floor(sec / 60) + "m" + String(Math.floor(sec % 60)).padStart(2, "0") + "s";
  }
  function fmtSize(n) {
    if (n == null) return "";
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(2) + " MB";
    return (n / 1024 / 1024 / 1024).toFixed(2) + " GB";
  }
  function fmtTime(epoch) {
    if (!epoch) return "";
    const d = new Date(epoch * 1000);
    const now = new Date();
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    const ss = String(d.getSeconds()).padStart(2, "0");
    const sameDay = d.toDateString() === now.toDateString();
    return sameDay ? `${hh}:${mm}:${ss}` : `${d.getMonth() + 1}-${d.getDate()} ${hh}:${mm}`;
  }

  // ---------------------------------------------------- 素材属性 / 缩略图
  const AUDIO_EXT = new Set(["wav", "aif", "aiff", "mp3", "aac", "m4a", "flac", "ogg", "wma", "caf", "opus"]);
  const IMAGE_EXT = new Set(["png", "jpg", "jpeg", "tif", "tiff", "bmp", "webp", "exr", "dpx", "tga", "gif", "heic"]);

  function kindOfPath(p) {
    const ext = (baseName(p).split(".").pop() || "").toLowerCase();
    if (AUDIO_EXT.has(ext)) return "audio";
    if (IMAGE_EXT.has(ext)) return "image";
    return "video";
  }
  function kindLabel(kind) {
    return kind === "audio" ? "音频" : (kind === "image" ? "图片" : "视频");
  }
  function confLabel(conf) {
    if (conf === "strong") return "强匹配";
    if (conf === "weak") return "弱匹配";
    if (conf === "name") return "同名";
    if (conf === "manual") return "手动";
    return conf || "候选";
  }
  function thumbUrl(path, w) {
    return "/api/media/thumb?w=" + (w || 160) + "&path=" + encodeURIComponent(path || "");
  }
  function thumbHtml(path, w, cls) {
    return `<span class="thumb-wrap loading ${cls || ""}">` +
      `<span class="thumb-fallback">${esc(kindLabel(kindOfPath(path)))}</span>` +
      `<img class="thumb-img" loading="lazy" decoding="async" alt="" src="${esc(thumbUrl(path, w))}">` +
      `</span>`;
  }
  function fmtFps(f) {
    const n = Number(f);
    if (!isFinite(n) || n <= 0) return "";
    return String(Math.round(n * 1000) / 1000);
  }
  function fmtSeconds(s) {
    const n = Number(s);
    if (!isFinite(n) || n < 0) return "";
    if (n < 60) return n.toFixed(2) + " 秒";
    const m = Math.floor(n / 60);
    return m + " 分 " + (n - m * 60).toFixed(2) + " 秒";
  }
  function fmtBitrate(b) {
    const n = Number(b);
    if (!isFinite(n) || n <= 0) return "";
    return n >= 1e6 ? (n / 1e6).toFixed(1) + " Mbps" : Math.round(n / 1e3) + " kbps";
  }
  function fmtDateTime(epoch) {
    if (!epoch) return "";
    const d = new Date(epoch * 1000);
    const p2 = (v) => String(v).padStart(2, "0");
    return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
  }
  function candAttrs(c) {
    const d = [];
    if (c.frames != null) d.push(c.frames + " 帧");
    if (c.duration != null) d.push(fmtSeconds(c.duration));
    if (c.fps) d.push(fmtFps(c.fps) + " fps");
    if (c.codec) d.push(c.codec);
    if (c.width && c.height) d.push(c.width + "×" + c.height);
    if (c.timecode) d.push("TC " + c.timecode);
    if (c.size != null) d.push(fmtSize(c.size));
    return d;
  }
  // 所需文件应当有的属性（来自时间线）
  function expectedRows(it) {
    const e = it.expected || {};
    const rows = [];
    rows.push(["文件名", baseName(it.url || it.name || "") || "—"]);
    rows.push(["原路径", it.url || it.name || "—"]);
    rows.push(["类型", kindLabel(it.kind) + (it.clips > 1 ? ` · 时间线里引用 ${it.clips} 段` : "")]);
    const use = [];
    if (e.frames != null) use.push(`共需 ${e.frames} 帧`);
    if (e.start) use.push(`入点 ${e.start} 帧`);
    if (e.duration != null) use.push(`片段时长 ${e.duration} 帧`);
    rows.push(["片段使用", use.join(" · ") || "—"]);
    rows.push(["素材总帧数", e.file_frames != null ? `${e.file_frames} 帧` : "工程未记录"]);
    rows.push(["需要时长", e.seconds != null ? fmtSeconds(e.seconds) : "工程未记录"]);
    rows.push(["帧率", e.fps ? fmtFps(e.fps) + " fps" : "工程未记录"]);
    rows.push(["编码", e.codec || "工程未记录"]);
    rows.push(["分辨率", e.width && e.height ? `${e.width}×${e.height}` : "工程未记录"]);
    rows.push(["时间码", "工程未记录（候选素材自带的时间码见下方）"]);
    return rows;
  }
  function expectedInlineHtml(it) {
    const e = it.expected || {};
    const bits = ["文件名 " + (baseName(it.url || it.name || "") || "—")];
    if (e.file_frames != null) bits.push(`素材 ${e.file_frames} 帧`);
    if (e.frames != null) bits.push(`片段需 ${e.frames} 帧`);
    if (e.fps) bits.push(fmtFps(e.fps) + " fps");
    if (e.codec) bits.push("编码 " + e.codec);
    if (e.width && e.height) bits.push(`${e.width}×${e.height}`);
    return `<b>所需文件：</b>${esc(bits.join(" · "))}`;
  }
  // 候选素材属性 + 与「所需文件」逐项比对（ok / warn / bad）
  function compareRows(it, c) {
    const e = it.expected || {};
    const rows = [];
    const expFrames = e.file_frames != null ? e.file_frames : e.frames;
    if (c.frames != null) {
      let state = "";
      if (expFrames != null) {
        const diff = Math.abs(c.frames - expFrames);
        if (e.frames != null && c.frames + 2 < e.frames) state = "bad";
        else if (diff <= 1) state = "ok";
        else if (c.frames >= expFrames) state = "warn";
        else state = "bad";
      }
      rows.push({ label: "帧数", value: `${c.frames} 帧` + (expFrames != null ? `（需要 ${expFrames}）` : ""), state });
    } else {
      rows.push({ label: "帧数", value: "未知", state: "" });
    }
    rows.push({ label: "时长", value: c.duration != null ? fmtSeconds(c.duration) : "未知", state: "" });
    if (c.fps) {
      const ok = e.fps && Math.abs(Number(e.fps) - Number(c.fps)) <= 0.02;
      rows.push({ label: "帧率", value: fmtFps(c.fps) + " fps" + (e.fps ? `（需要 ${fmtFps(e.fps)}）` : ""), state: e.fps ? (ok ? "ok" : "bad") : "" });
    }
    if (c.codec) {
      const ok = e.codec && String(e.codec).toLowerCase() === String(c.codec).toLowerCase();
      rows.push({ label: "编码", value: c.codec + (e.codec ? `（需要 ${e.codec}）` : ""), state: e.codec ? (ok ? "ok" : "bad") : "" });
    }
    if (c.width && c.height) {
      const known = e.width && e.height;
      const ok = known && Number(e.width) === Number(c.width) && Number(e.height) === Number(c.height);
      rows.push({ label: "分辨率", value: `${c.width}×${c.height}` + (known ? `（需要 ${e.width}×${e.height}）` : ""), state: known ? (ok ? "ok" : "bad") : "" });
    }
    rows.push({ label: "时间码", value: c.timecode || "无", state: "" });
    if (c.pix_fmt) rows.push({ label: "像素格式", value: c.pix_fmt, state: "" });
    if (c.sample_rate) {
      rows.push({ label: "音频", value: `${c.sample_rate} Hz` + (c.channels ? ` · ${c.channels} 声道` : ""), state: "" });
    }
    if (c.bitrate) rows.push({ label: "码率", value: fmtBitrate(c.bitrate), state: "" });
    if (c.size != null) rows.push({ label: "大小", value: fmtSize(c.size), state: "" });
    if (c.mtime) rows.push({ label: "修改时间", value: fmtDateTime(c.mtime), state: "" });
    return rows;
  }

  async function api(path, { method = "GET", body = null, timeout = 15000 } = {}) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeout);
    try {
      const res = await fetch(path, {
        method,
        headers: body != null ? { "Content-Type": "application/json" } : undefined,
        body: body != null ? JSON.stringify(body) : undefined,
        signal: ctrl.signal,
        cache: "no-store",
      });
      let data = null;
      try { data = await res.json(); } catch (e) { /* ignore */ }
      if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
      return data;
    } finally {
      clearTimeout(timer);
    }
  }

  function toast(msg, kind) {
    const el = $("#toast");
    el.textContent = msg;
    el.className = "toast" + (kind === "error" ? " error" : kind === "ok" ? " ok" : "");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.add("hidden"), 3600);
  }

  // ------------------------------------------------------------- service UI
  function renderService() {
    const pill = $("#service-pill");
    const txt = $("#service-text");
    pill.className = "pill";
    if (state.restarting) {
      pill.classList.add("pill-restarting");
      txt.textContent = "正在重启服务…";
    } else if (state.health && !state.offline) {
      const h = state.health;
      const c = h.task_counts || {};
      pill.classList.add("pill-ok");
      txt.textContent = `运行中 · PID ${h.pid} · ${h.host}:${h.port} · 已运行 ${fmtUptime(h.uptime_sec)} · ${c.running || 0} 运行 / ${c.queued || 0} 排队`;
    } else if (state.restarting) {
      pill.classList.add("pill-restarting");
    } else {
      pill.classList.add("pill-off");
      txt.textContent = "服务已关闭或未连接";
    }
    const offline = state.offline || !state.health;
    $("#btn-restart").disabled = offline || state.restarting;
    $("#btn-shutdown").disabled = offline || state.restarting;
    if (offline && !state.restarting) showOffline(); else hideOffline();
  }

  function showOffline() {
    $("#offline-banner").classList.remove("hidden");
  }
  function hideOffline() {
    $("#offline-banner").classList.add("hidden");
  }

  async function doRestart() {
    if (state.restarting) return;
    if (!confirm("重启服务会中断正在运行的任务，确定继续？")) return;
    const oldPid = state.health ? state.health.pid : null;
    state.restarting = true;
    renderService();
    try {
      await api("/api/service/restart", { method: "POST", body: {} });
    } catch (err) {
      state.restarting = false;
      renderService();
      toast("重启请求失败：" + err.message, "error");
      return;
    }
    const deadline = Date.now() + 30000;
    let ok = false;
    while (Date.now() < deadline) {
      await sleep(500);
      try {
        const h = await api("/api/health", { timeout: 2000 });
        if (h && h.ok && (oldPid == null || h.pid !== oldPid)) {
          ok = true;
          break;
        }
      } catch (e) { /* 旧进程已退出，新进程还在绑定端口 */ }
    }
    state.restarting = false;
    if (ok) {
      state.offline = false;
      toast("服务已重启", "ok");
      await tick(true);
      renderService();
    } else {
      state.offline = true;
      state.health = null;
      renderService();
      toast("重启超时：请检查终端输出后手动刷新页面", "error");
    }
  }

  async function doShutdown() {
    if (!confirm("确定关闭 Timerliner 服务？")) return;
    try {
      await api("/api/service/shutdown", { method: "POST", body: {} });
    } catch (err) {
      toast("关闭请求失败：" + err.message, "error");
    }
    state.offline = true;
    state.health = null;
    renderService();
  }

  // ------------------------------------------------------------------ tasks
  function optionsSummary(t) {
    const o = t.options || {};
    const bits = [];
    if (t.from_format) bits.push("来自 " + t.from_format);
    if (t.to_format) bits.push("输出 " + t.to_format);
    if (o.fps != null) bits.push("fps " + o.fps);
    if (o.fcpxml_version) bits.push("FCPXML " + o.fcpxml_version);
    if (o.drop_frame === true) bits.push("丢帧");
    if (o.drop_frame === false) bits.push("非丢帧");
    if (o.copy_media) bits.push("复制媒体");
    if (o.template_drp) bits.push("模板 DRP");
    if (o.timeline_index) bits.push("时间线 #" + o.timeline_index);
    if (o.xml_source && o.xml_source !== "auto") bits.push("XML 来源 " + o.xml_source);
    if (o.no_media) bits.push("不含媒体");
    return bits.join(" · ");
  }

  function taskHtml(t) {
    const st = t.status || "queued";
    const expanded = state.expanded.has(t.id);
    const detail = state.details.get(t.id);
    const start = t.started_at || t.created_at;
    const end = t.finished_at || (st === "running" ? Date.now() / 1000 : null);
    const elapsed = end && start ? fmtDur(end - start) : "";
    const size = t.output_exists && t.output_size != null ? fmtSize(t.output_size) : "";
    const opts = optionsSummary(t);
    const acts = [];
    acts.push(`<button class="btn btn-mini btn-ghost" data-act="toggle" data-id="${t.id}">${expanded ? "收起日志" : "查看日志"}</button>`);
    if (st === "queued" || st === "running") {
      acts.push(`<button class="btn btn-mini btn-ghost" data-act="cancel" data-id="${t.id}">取消</button>`);
    }
    if (st === "failed" || st === "cancelled" || st === "interrupted") {
      acts.push(`<button class="btn btn-mini btn-ghost" data-act="retry" data-id="${t.id}">重试</button>`);
    }
    if (t.output_exists) {
      acts.push(`<button class="btn btn-mini btn-ghost" data-act="reveal" data-id="${t.id}" data-path="${esc(t.output)}">打开位置</button>`);
    }
    if (["succeeded", "failed", "cancelled", "interrupted"].includes(st)) {
      acts.push(`<button class="btn btn-mini btn-ghost" data-act="remove" data-id="${t.id}">删除记录</button>`);
    }
    const metaBits = [];
    metaBits.push(`创建 ${esc(fmtTime(t.created_at))}`);
    if (elapsed) metaBits.push(`耗时 ${esc(elapsed)}`);
    if (size) metaBits.push(`输出 ${esc(size)}`);
    if (t.output_exists === false && st === "succeeded") metaBits.push("输出文件不存在");
    if (opts) metaBits.push(esc(opts));

    const log = expanded
      ? `<pre class="task-log" data-id="${t.id}">${esc(detail && detail.log ? detail.log : "（加载日志中…）")}</pre>`
      : "";

    return `
      <div class="task status-${esc(st)}" data-task="${t.id}">
        <div class="task-head">
          <span class="badge ${esc(st)}">${st === "running" ? '<span class="spin"></span>' : ""}${esc(STATUS_LABEL[st] || st)}</span>
          <span class="kind-tag">${esc(KIND_LABEL[t.kind] || t.kind)}</span>
          <span class="task-title" title="${esc(t.output)}">${esc(baseName(t.output))}</span>
          <span class="task-time">${esc(fmtTime(t.created_at))}</span>
        </div>
        <div class="task-paths" title="${esc(t.input)} → ${esc(t.output)}">
          <code>${esc(t.input)}</code> <span class="arrow">→</span> <code>${esc(t.output)}</code>
        </div>
        <div class="task-meta">${metaBits.map((b) => `<span>${b}</span>`).join("")}${t.error ? `<span class="err" title="${esc(t.error)}">${esc(t.error)}</span>` : ""}</div>
        <div class="task-actions">${acts.join("")}</div>
        ${log}
      </div>`;
  }

  function renderTasks() {
    const list = $("#task-list");
    const empty = $("#task-empty");
    if (!state.tasks.length) {
      list.innerHTML = "";
      empty.classList.remove("hidden");
      return;
    }
    empty.classList.add("hidden");
    // 保 scroll
    const scrolls = {};
    list.querySelectorAll(".task-log").forEach((el) => {
      scrolls[el.dataset.id] = {
        top: el.scrollTop,
        bottom: el.scrollHeight - el.scrollTop - el.clientHeight < 26,
      };
    });
    list.innerHTML = state.tasks.map(taskHtml).join("");
    list.querySelectorAll(".task-log").forEach((el) => {
      const id = el.dataset.id;
      const s = scrolls[id];
      if (!s || s.bottom || state.autoScroll.has(id)) {
        el.scrollTop = el.scrollHeight;
        state.autoScroll.delete(id);
      } else {
        el.scrollTop = s.top;
      }
    });
    $("#task-count").textContent = String(state.tasks.length);
  }

  async function refreshDetails(forceIds) {
    let changed = false;
    for (const id of [...state.expanded]) {
      const t = state.tasks.find((x) => x.id === id);
      const st = t ? t.status : "";
      const need =
        (forceIds && forceIds.includes(id)) ||
        !state.details.has(id) ||
        st === "running" || st === "queued";
      if (!need) continue;
      try {
        const d = await api("/api/tasks/" + encodeURIComponent(id), { timeout: 6000 });
        const prev = state.details.get(id);
        const next = d.task;
        if (!prev || prev.log !== next.log || prev.status !== next.status) {
          state.details.set(id, next);
          changed = true;
        }
      } catch (e) { /* ignore */ }
    }
    return changed;
  }

  // ------------------------------------------------------------------- tick
  async function tick(force) {
    if (state.restarting) return;
    if (state.ticking && !force) return;
    state.ticking = true;
    try {
      let h = null;
      try {
        h = await api("/api/health", { timeout: 3500 });
      } catch (e) { h = null; }
      if (h && h.ok) {
        state.health = h;
        state.offline = false;
        const data = await api("/api/tasks", { timeout: 8000 });
        state.tasks = data.tasks || [];
        state.counts = data.counts || {};
        await refreshDetails(null);
        renderTasks();
        renderService();
      } else {
        state.offline = true;
        state.health = null;
        renderService();
      }
    } catch (e) {
      state.offline = true;
      state.health = null;
      renderService();
    } finally {
      state.ticking = false;
    }
  }

  // ---------------------------------------------------------------- task ops
  async function onTaskClick(e) {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    const id = btn.dataset.id;
    const act = btn.dataset.act;
    try {
      if (act === "toggle") {
        if (state.expanded.has(id)) {
          state.expanded.delete(id);
        } else {
          state.expanded.add(id);
          state.autoScroll.add(id);
          await refreshDetails([id]);
        }
        renderTasks();
      } else if (act === "cancel") {
        await api(`/api/tasks/${encodeURIComponent(id)}/cancel`, { method: "POST", body: {} });
        toast("已请求取消", "ok");
        await tick(true);
      } else if (act === "retry") {
        await api(`/api/tasks/${encodeURIComponent(id)}/retry`, { method: "POST", body: {} });
        toast("已创建重试任务", "ok");
        await tick(true);
      } else if (act === "remove") {
        await api(`/api/tasks/${encodeURIComponent(id)}`, { method: "DELETE" });
        state.expanded.delete(id);
        state.details.delete(id);
        await tick(true);
      } else if (act === "reveal") {
        await api("/api/reveal", { method: "POST", body: { path: btn.dataset.path || "" } });
      }
    } catch (err) {
      toast(err.message || "操作失败", "error");
    }
  }

  // -------------------------------------------------------------------- form
  function populateFormats() {
    const sel = $("#f-to");
    if (!state.formats || !sel) return;
    // 可写格式全部列出；jypack / 剪映草稿是只读来源，不在其中（can_write=False）
    const list = state.formats.formats.filter((f) => f.can_write && !SOURCE_ONLY_FORMATS.has(f.name));
    const prev = sel.value;
    sel.innerHTML = list.map((f) =>
      `<option value="${esc(f.name)}">${esc(f.label)} (${esc(f.name)} · ${esc(f.extensions[0] || "")})</option>`).join("");
    if (prev && [...sel.options].some((o) => o.value === prev)) {
      sel.value = prev;
    } else if (sel.options.length) {
      sel.selectedIndex = 0;
    }
    syncTargetOptions();
  }

  // 根据输入格式调整目标格式列表（默认避开同格式；同格式允许但给出提示）
  function syncTargetOptions() {
    const sel = $("#f-to");
    if (!sel || !state.formats) return;
    const d = state.detect;
    const src = d && !d.error ? (d.format || "") : "";
    const opts = [...sel.options];
    if (!opts.length) return;
    opts.forEach((o) => {
      const base = (state.formats.formats.find((f) => f.name === o.value) || {});
      let label = `${base.label || o.value} (${o.value} · ${(base.extensions || [""])[0] || ""})`;
      if (src && o.value === src) label += " — 输入同格式";
      o.textContent = label;
      o.disabled = false;
    });
    if (src && sel.value === src) {
      const prefer = (src === "otio" || src === "otioz") ? "fcpxml" : "otio";
      const cand = opts.find((o) => o.value === prefer) || opts.find((o) => o.value !== src);
      if (cand) sel.value = cand.value;
    }
    syncPackCheckbox();
    syncJianyingCheckbox();
    renderCompatHint();
    updatePreview();
  }

  // 仅目标为 OTIOZ 时显示「剪映优化」勾选框，随勾选状态切换说明
  function syncJianyingCheckbox() {
    const wrap = $("#wrap-jianying");
    const kind = $("#f-kind") ? $("#f-kind").value : "convert";
    const to = $("#f-to") ? $("#f-to").value : "";
    if (wrap) wrap.classList.toggle("hidden", !(kind === "convert" && to === "otioz"));
    const hint = $("#f-jianying-hint");
    const box = $("#f-jianying");
    if (hint && box) {
      hint.textContent = box.checked
        ? "勾选：使用剪映支持的字段和格式（按剪映 OTIO 开放草稿协议裁剪，可直接导入剪映专业版）"
        : "不勾选：按 OTIOZ 官方公开标准匹配、转换，应转尽转（完整保留 effects / 转场 / 标记 / 元数据 / 原帧率）";
    }
  }

  // 目标为 OTIOZ / DRA 时默认勾选「封包素材」（用户可手动取消）
  function syncPackCheckbox() {
    const sel = $("#f-to");
    const box = $("#f-copy");
    if (!sel || !box) return;
    const pack = sel.value === "otioz" || sel.value === "dra";
    if (pack && sel.dataset.packWas !== "1") box.checked = true;
    sel.dataset.packWas = pack ? "1" : "0";
  }

  // 转换方向 / 兼容性提示
  function renderCompatHint() {
    const el = $("#f-compat");
    if (!el) return;
    const kind = $("#f-kind") ? $("#f-kind").value : "convert";
    if (kind !== "convert") { el.textContent = ""; return; }
    const d = state.detect;
    const target = $("#f-to") ? $("#f-to").value : "";
    const bits = [];
    if (d && !d.error) {
      const src = d.format || "";
      if (SOURCE_ONLY_FORMATS.has(src)) {
        bits.push("JYPACK / 剪映草稿为只读来源（不能作为输出格式），可转到全部可写格式");
      }
      if (src && target && src === target) {
        bits.push("⚠ 源与目标同为 " + src + "：将按结构重写，等于复制，通常无需这样做");
      }
      if (src === "edl") bits.push("EDL 不携带帧率，读取默认 25 fps，可在高级选项里指定 fps");
    }
    if (target === "drp" || target === "dra") {
      const tpl = $("#f-template") ? $("#f-template").value.trim() : "";
      if (!tpl) bits.push("写出 ." + target + " 需要模板 DRP（请在高级选项选择模板）");
      if (target === "dra") {
        const copy = $("#f-copy") ? $("#f-copy").checked : true;
        bits.push(copy
          ? ".dra 输出为目录：project.drp + MediaFiles/，将自动找回原始素材并封包进 MediaFiles/（缺失时弹出素材链接）"
          : ".dra 输出为目录：project.drp + MediaFiles/（未勾选封包，不会复制素材）");
      }
    }
    if (target === "otioz") {
      const jy = $("#f-jianying") ? $("#f-jianying").checked : true;
      bits.push(jy
        ? "剪映优化：按剪映 OTIO 协议裁剪字段与格式"
        : "标准 OTIOZ：按官方公开标准应转尽转，完整保留标准字段");
      const copy = $("#f-copy") ? $("#f-copy").checked : true;
      bits.push(copy
        ? "将自动找回原始素材并封包进 OTIOZ 的 media/（包内相对路径；缺失时弹出素材链接）"
        : "未勾选封包：只写 content.otio，本地绝对路径素材在导入端可能离线");
      const fpsVal = $("#f-fps") ? $("#f-fps").value.trim() : "";
      bits.push(fpsVal
        ? "时间线帧率按高级选项 fps = " + fpsVal + " 统一写入"
        : (jy ? "时间线帧率取输入时间线（剪映优化会统一所有时间值）" : "保留输入时间线各素材原帧率（高级选项 fps 可覆盖）"));
    }
    el.textContent = bits.join(" · ");
  }

  function syncFormVisibility() {
    const kind = $("#f-kind").value;
    $("#wrap-to").classList.toggle("hidden", kind !== "convert");
    syncJianyingCheckbox();
    $("#wrap-copy").classList.toggle("hidden", kind !== "convert");
    $("#wrap-nomedia").classList.toggle("hidden", kind !== "extract");
    renderFormatHint();
    renderCompatHint();
    renderXmlVisibility();
    renderJypack();
    updatePreview();
  }

  function updatePreview() {
    const kind = $("#f-kind").value;
    const input = $("#f-input").value.trim();
    const dir = $("#f-dir").value.trim() || (input ? dirName(input) : "");
    let name = $("#f-name").value.trim();
    const to = $("#f-to").value;
    if (!name && input) {
      const stem = baseNoExt(input);
      if (kind === "convert") {
        name = stem + (defaultExtFor(to) || "<新扩展名>");
      } else if (kind === "extract") {
        name = stem + "_extracted";
      } else {
        name = stem + "_inspect.json";
      }
    }
    if (!input && !dir && !name) {
      $("#f-preview").textContent = "";
      return;
    }
    const sep = pathSep(dir || input);
    const full = (dir ? dir.replace(/[\\/]+$/, "") + sep : "") + name;
    $("#f-preview").textContent = full ? "输出：" + full : "";
  }

  function defaultExtFor(fmt) {
    if (!state.formats) return "";
    const f = state.formats.formats.find((x) => x.name === fmt);
    return f && f.extensions && f.extensions.length ? f.extensions[0] : "";
  }

  async function onSubmit(e) {
    e.preventDefault();
    const kind = $("#f-kind").value;
    const input = $("#f-input").value.trim();
    if (!input) {
      toast("请填写输入文件路径", "error");
      $("#f-input").focus();
      return;
    }
    const payload = {
      kind,
      input,
      outputDir: $("#f-dir").value.trim(),
      outputName: $("#f-name").value.trim(),
      toFormat: kind === "convert" ? ($("#f-to").value || null) : null,
      fromFormat: "auto",
      overwrite: $("#f-overwrite").checked,
      options: {
        xmlSource: $("#f-xmlsrc").value,
        fps: $("#f-fps").value.trim() || null,
        fcpxmlVersion: $("#f-fcpxml").value,
        dropFrame: $("#f-df").value || null,
        timelineIndex: Number($("#f-timeline").value || 0),
        templateDrp: $("#f-template").value.trim() || null,
        baseDir: $("#f-basedir").value.trim() || null,
        copyMedia: $("#f-copy").checked,
        jianyingOptimize: $("#f-jianying") ? $("#f-jianying").checked : true,
        noMedia: $("#f-nomedia").checked,
      },
    };
    if (state.jypack && state.jypack.ok && kind === "convert") {
      payload.options.jypackExtractMedia = !!(state.jypack.has_media && $("#jp-media") && $("#jp-media").checked);
    } else {
      payload.options.jypackExtractMedia = false;
    }
    // 多时间线选择（统一）：全部 / 勾选的序号列表
    const items = (state.timelines && state.timelines.timelines) || [];
    if (items.length > 1 && kind === "convert") {
      const picked = items.filter((t) => state.tlAll || state.tlSel.has(t.index)).map((t) => t.index);
      if (!picked.length) {
        toast("请至少选择一条时间线", "error");
        return;
      }
      payload.timelines = picked.length === items.length ? "all" : picked;
    } else {
      payload.timelines = "all";
    }
    // OTIOZ / DRA 封包：先检查素材，缺失时弹出素材链接框
    const targetFmt = kind === "convert" ? ($("#f-to").value || "") : "";
    const wantsPack = kind === "convert" && (targetFmt === "otioz" || targetFmt === "dra") &&
      payload.options.copyMedia;
    if (wantsPack) {
      const go = await prepareMediaPack(payload);
      if (!go) return;
    }
    await submitTask(payload);
  }

  async function submitTask(payload) {
    const btn = $("#btn-submit");
    btn.disabled = true;
    try {
      const r = await api("/api/tasks", { method: "POST", body: payload });
      toast("已创建任务：" + baseName(r.task.output), "ok");
      state.expanded.add(r.task.id);
      state.autoScroll.add(r.task.id);
      await tick(true);
    } catch (err) {
      toast(err.message || "创建任务失败", "error");
    } finally {
      btn.disabled = false;
    }
  }

  // ------------------------------------------------------ 素材链接 / 封包
  async function requestMediaPlan(payload) {
    const q = new URLSearchParams();
    q.set("path", payload.input);
    const tls = payload.timelines;
    if (Array.isArray(tls)) q.set("timelines", tls.join(","));
    else if (tls != null && tls !== "") q.set("timelines", String(tls));
    const o = payload.options || {};
    if (o.xmlSource) q.set("xmlSource", o.xmlSource);
    if (o.fps) q.set("fps", o.fps);
    for (const d of state.relinkDirs) q.append("relinkDir", d);
    return await api("/api/media/plan?" + q.toString(), { timeout: 300000 });
  }

  function absorbPlan(plan, keepChoices) {
    state.relinkPlan = plan;
    const items = plan.items || [];
    const prev = keepChoices ? state.relinkChoices : {};
    const choices = {};
    for (const it of items) {
      const old = prev[it.key];
      if (old && (it.candidates || []).some((c) => c.path === old)) {
        choices[it.key] = old;
      } else if (old && it.resolved && it.path === old) {
        choices[it.key] = old;
      } else if (it.resolved && it.path) {
        choices[it.key] = it.path;
      } else if (it.status === "strong" && it.suggested) {
        choices[it.key] = it.suggested;
      } else {
        choices[it.key] = "";
      }
    }
    state.relinkChoices = choices;
  }

  async function prepareMediaPack(payload) {
    let plan;
    const btn = $("#btn-submit");
    const prevText = btn ? btn.textContent : "";
    if (btn) { btn.disabled = true; btn.textContent = "正在检查素材…"; }
    setBusy(true, "正在检查素材…");
    try {
      plan = await requestMediaPlan(payload);
    } catch (err) {
      toast("素材检查失败：" + (err && err.message ? err.message : "请求失败"), "error");
      return false;
    } finally {
      setBusy(false);
      if (btn) { btn.disabled = false; btn.textContent = prevText; }
    }
    absorbPlan(plan, false);
    const need = (plan.items || []).filter((it) => !it.resolved);
    if (need.length) {
      state.relinkPayload = payload;
      renderRelinkModal();
      $("#relink-modal").classList.remove("hidden");
      return false;
    }
    payload.options.mediaMap = { ...state.relinkChoices };
    payload.options.relinkDirs = state.relinkDirs.slice();
    return true;
  }

  function relinkBadge(it) {
    if (it.status === "strong") return '<span class="rl-badge strong">强匹配</span>';
    if (it.status === "weak") return '<span class="rl-badge weak">弱匹配</span>';
    return '<span class="rl-badge none">无候选</span>';
  }

  function relinkNoteText(it) {
    if (!it.candidates || !it.candidates.length) return "没有找到候选素材：可添加搜索文件夹，或手动选择文件";
    const best = it.candidates[0];
    const why = (best.reasons || []).join("、") || "证据不足";
    return it.status === "weak"
      ? "弱匹配：文件名不一致，仅" + why + " —— 需手动选择确认"
      : "建议：" + best.name + "（" + why + "）";
  }

  function relinkItemHtml(it) {
    const exp = it.expected || {};
    const bits = [];
    if (exp.frames) bits.push(`片段使用 ${exp.frames} 帧`);
    if (exp.seconds != null) bits.push(`${exp.seconds}s`);
    if (exp.fps) bits.push(`${exp.fps} fps`);
    if (exp.codec) bits.push("编码 " + exp.codec);
    const chosen = state.relinkChoices[it.key] || "";
    const cands = it.candidates || [];
    const opts = [`<option value=""${chosen ? "" : " selected"}>不链接（该素材不进包，输出中保持原路径）</option>`];
    for (const c of cands) {
      const tag = c.confidence === "strong" ? "强匹配" : (c.confidence === "weak" ? "弱匹配⚠" : confLabel(c.confidence));
      const label = `[${tag}] ${c.name} — ${(c.reasons || []).join("、") || "未知"}（${candAttrs(c).join(" · ")}）`;
      opts.push(`<option value="${esc(c.path)}"${chosen === c.path ? " selected" : ""}>${esc(label)}</option>`);
    }
    const custom = chosen && !cands.some((c) => c.path === chosen);
    if (custom) opts.push(`<option value="${esc(chosen)}" selected>手动选择：${esc(chosen)}</option>`);
    opts.push('<option value="__pick__">手动选择文件…</option>');
    const noteCls = it.status === "strong" ? "strong" : (it.status === "weak" ? "weak" : "none");
    // 有匹配就给缩略图：点强匹配直接选中，点弱匹配弹对比窗口人工确认
    const thumbs = cands.length
      ? `<div class="rl-thumbs">${cands.map((c) => {
          const weak = c.confidence === "weak";
          return `<button type="button" class="rl-thumb${chosen === c.path ? " sel" : ""}${weak ? " weak" : ""}"` +
            ` data-rl-thumb="${esc(c.path)}" data-key="${esc(it.key)}"` +
            ` title="${esc(c.name)}${weak ? "（弱匹配：点开对比窗口确认）" : ""}">` +
            `${thumbHtml(c.path, 160)}<span class="rl-thumb-cap">${esc(confLabel(c.confidence))}</span></button>`;
        }).join("")}</div>`
      : "";
    return `<div class="relink-item" data-key="${esc(it.key)}">
      <div class="rl-title">${esc(it.name || it.key)}${relinkBadge(it)}<span class="rl-badge">${esc(kindLabel(it.kind))}${it.clips > 1 ? " ×" + it.clips : ""}</span></div>
      <div class="rl-line"><b>原路径：</b>${esc(it.url || it.name || "")}</div>
      ${bits.length ? `<div class="rl-line"><b>期望：</b>${esc(bits.join(" · "))}</div>` : ""}
      ${thumbs}
      <select class="rl-select" data-relink-select="${esc(it.key)}">${opts.join("")}</select>
      <div class="rl-note ${noteCls}">${esc(relinkNoteText(it))}</div>
      <div class="rl-actions">
        <button type="button" class="btn btn-mini btn-ghost" data-rl-search="${esc(it.key)}">搜索文件…</button>
        ${cands.length ? `<button type="button" class="btn btn-mini btn-ghost" data-rl-compare="${esc(it.key)}">对比候选…</button>` : ""}
      </div>
    </div>`;
  }

  function renderRelinkModal() {
    const plan = state.relinkPlan;
    if (!plan) return;
    const items = plan.items || [];
    const need = items.filter((it) => !it.resolved);
    const chosenCount = need.filter((it) => state.relinkChoices[it.key]).length;
    $("#relink-summary").textContent =
      `共 ${plan.total} 个素材：${plan.resolved} 个已找到，${need.length} 个需要链接（已选 ${chosenCount} 个）。` +
      `未链接的素材不会封包，输出里保持原路径。搜索目录：` +
      (state.relinkDirs.length ? state.relinkDirs.join("；") : "输入文件所在目录") +
      (plan.scanned != null ? `（已扫描 ${plan.scanned} 个媒体文件）` : "");
    $("#relink-list").innerHTML = need.map(relinkItemHtml).join("") ||
      '<div class="empty">没有需要链接的素材</div>';
  }

  // 原生选择器：返回路径；用户取消返回 ""；不可用返回 null（调用方退回网页目录浏览）
  async function pickPathNative(mode, start, title) {
    try {
      const r = await api("/api/pick", {
        method: "POST", body: { mode, start: start || "", title: title || "" }, timeout: 600000,
      });
      if (r && r.fallback) return null;
      if (!r || r.cancelled || !r.path) return "";
      return r.path;
    } catch (err) {
      return null;
    }
  }

  function pickViaBrowse(mode, start) {
    return new Promise((resolve) => {
      browse.onPick = (picked) => resolve(picked || "");
      openBrowse(null, mode, start || "");
    });
  }

  async function pickPath(mode, title, start) {
    const native = await pickPathNative(mode, start || "", title);
    if (native) return native;
    if (native === "") return "";            // 用户主动取消
    return await pickViaBrowse(mode, start); // 原生选择器不可用 → 网页目录浏览
  }

  function findItem(key) {
    return ((state.relinkPlan && state.relinkPlan.items) || []).find((x) => x.key === key) || null;
  }

  function setChoice(key, path) {
    state.relinkChoices[key] = path || "";
    renderRelinkModal();
  }

  function upsertCandidate(key, entry) {
    if (!state.relinkPlan) return;
    state.relinkPlan.items = (state.relinkPlan.items || []).map((x) => {
      if (x.key !== key) return x;
      const cands = (x.candidates || []).slice();
      const i = cands.findIndex((c) => c.path === entry.path);
      if (i >= 0) cands[i] = { ...cands[i], ...entry };
      else cands.unshift(entry);
      return { ...x, candidates: cands };
    });
  }

  // 手动选择文件：补齐属性（帧数 / 帧率 / 时间码 …）后加入候选并直接选中
  async function manualPickFor(key) {
    const it = findItem(key);
    const start = (it && it.url ? dirName(it.url) : "") || state.relinkDirs[state.relinkDirs.length - 1] || "";
    const picked = await pickPath("file", "为「" + ((it && it.name) || key) + "」选择素材文件", start);
    if (!picked) return;
    let info = {};
    try {
      const r = await api("/api/media/probe?path=" + encodeURIComponent(picked), { timeout: 30000 });
      info = (r && r.file) || {};
    } catch (e) { /* 属性读不到不影响选择 */ }
    upsertCandidate(key, { ...info, path: picked, name: baseName(picked), score: 0,
                           confidence: "manual", reasons: ["手动选择"] });
    state.relinkChoices[key] = picked;
    if (state.search.key === key) state.search.sel = picked;
    renderRelinkModal();
    if (state.search.key === key) renderSearchView();
    toast("已选择：" + picked, "ok");
  }

  // 点候选：强匹配 / 同名 / 手动直接选中；弱匹配必须弹对比窗口人工确认
  function onCandidateClick(key, path) {
    const it = findItem(key);
    const c = it && (it.candidates || []).find((x) => x.path === path);
    if (!c) return;
    if (c.confidence === "weak") {
      openCompare(key, path);
      return;
    }
    setChoice(key, path);
    if (state.search.key === key) {
      state.search.sel = path;
      renderSearchView();
    }
  }

  function onRelinkClick(e) {
    const thumb = e.target.closest("[data-rl-thumb]");
    if (thumb) { onCandidateClick(thumb.dataset.key, thumb.dataset.rlThumb); return; }
    const search = e.target.closest("[data-rl-search]");
    if (search) { openSearchView(search.dataset.rlSearch); return; }
    const cmp = e.target.closest("[data-rl-compare]");
    if (cmp) { openCompare(cmp.dataset.rlCompare, ""); }
  }

  async function onRelinkSelectChange(e) {
    const sel = e.target.closest("select[data-relink-select]");
    if (!sel) return;
    const key = sel.dataset.relinkSelect;
    if (sel.value === "__pick__") {
      sel.value = state.relinkChoices[key] || "";
      await manualPickFor(key);
      return;
    }
    const it = findItem(key);
    const c = it && (it.candidates || []).find((x) => x.path === sel.value);
    if (c && c.confidence === "weak") {
      openCompare(key, c.path);  // 弱匹配：先在对比窗口确认
      renderRelinkModal();       // 还原下拉，确认后再真正选中
      return;
    }
    setChoice(key, sel.value);
  }

  // ---------------------------------------------------------- 搜索进度 / 转圈
  let busyPoll = null;

  function setBusyText(text) {
    for (const id of ["search-busy-text", "relink-busy-text"]) {
      const el = document.getElementById(id);
      if (el) el.textContent = text;
    }
  }

  function setBusy(on, text) {
    state.busy = !!on;
    for (const id of ["search-busy", "relink-busy"]) {
      const el = document.getElementById(id);
      if (el) el.classList.toggle("hidden", !on);
    }
    if (text) setBusyText(text);
    document.querySelectorAll("#search-add-dir, #search-rescan, #search-manual, #relink-add-dir")
      .forEach((b) => { b.disabled = !!on; });
    if (on && !busyPoll) busyPoll = setInterval(pollProgress, 700);
    if (!on && busyPoll) { clearInterval(busyPoll); busyPoll = null; }
  }

  async function pollProgress() {
    if (!state.busy) return;
    try {
      const p = await api("/api/media/progress", { timeout: 5000 });
      if (!state.busy || !p || !p.active) return;
      const bits = [];
      if (p.phase === "scan") bits.push("正在扫描" + (p.dir ? " " + p.dir : ""));
      else if (p.phase === "probe") bits.push("正在读取素材属性");
      if (p.scanned) bits.push("已找到 " + p.scanned + " 个媒体文件");
      if (p.probed) bits.push("已探测 " + p.probed + " 个");
      if (bits.length) setBusyText("正在搜索… " + bits.join(" · "));
    } catch (e) { /* 进度拿不到不影响搜索 */ }
  }

  // 选定文件夹 → 转圈搜索 → 有匹配就重画（缩略图按需加载）
  async function rescanMedia() {
    const payload = state.relinkPayload;
    if (!payload) { toast("没有可重新搜索的任务", "error"); return; }
    if (state.busy) return;
    const last = state.relinkDirs[state.relinkDirs.length - 1];
    setBusy(true, "正在搜索" + (last ? "：" + last : "…"));
    try {
      const plan = await requestMediaPlan(payload);
      absorbPlan(plan, true);
      renderRelinkModal();
      if (state.search.key) renderSearchView();
      toast("搜索完成：共 " + plan.total + " 个素材，仍有 " + plan.missing + " 个需链接",
            plan.missing ? "" : "ok");
    } catch (err) {
      toast("搜索失败：" + (err && err.message ? err.message : "请求失败"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function onRelinkAddDir() {
    if (state.busy) return;
    const p = await pickPath("dir", "添加素材搜索文件夹",
                            state.relinkDirs[state.relinkDirs.length - 1] || "");
    if (!p) return;
    if (!state.relinkDirs.includes(p)) state.relinkDirs.push(p);
    await rescanMedia();
  }

  async function onRelinkContinue() {
    const payload = state.relinkPayload;
    if (!payload) return;
    const map = {};
    for (const [k, v] of Object.entries(state.relinkChoices)) {
      if (v) map[k] = v;
    }
    payload.options.mediaMap = map;
    payload.options.relinkDirs = state.relinkDirs.slice();
    payload.options.copyMedia = true;
    $("#relink-modal").classList.add("hidden");
    state.relinkPayload = null;
    await submitTask(payload);
  }

  function closeRelink() {
    closeCompare();
    closeSearchView();
    $("#relink-modal").classList.add("hidden");
    state.relinkPayload = null;
  }

  // ---------------------------------------------------------- 文件搜索视图
  const VIEW_MODES = ["list", "lg", "md", "sm"];
  const VIEW_THUMB_W = { list: 96, lg: 480, md: 320, sm: 160 };

  function openSearchView(key) {
    if (!findItem(key)) return;
    state.search.key = key;
    state.search.sel = state.relinkChoices[key] || "";
    renderSearchView();
    $("#search-modal").classList.remove("hidden");
  }

  function closeSearchView() {
    $("#search-modal").classList.add("hidden");
    state.search.key = null;
    state.search.sel = "";
  }

  function setViewMode(mode) {
    state.search.mode = VIEW_MODES.includes(mode) ? mode : "md";
    try { localStorage.setItem("timerliner-view", state.search.mode); } catch (e) { /* ignore */ }
    renderSearchView();
  }

  function fileItemHtml(it, c, mode) {
    const sel = state.search.sel === c.path;
    const weak = c.confidence === "weak";
    const cls = "file-item" + (mode === "list" ? " list" : " grid") + (sel ? " sel" : "") + (weak ? " weak" : "");
    const badge = `<span class="rl-badge ${weak ? "weak" : "strong"}">${esc(confLabel(c.confidence))}</span>`;
    const reasons = esc((c.reasons || []).join("、") || "—");
    const compareBtn = weak
      ? `<button type="button" class="btn btn-mini" data-compare="${esc(c.path)}">对比选择</button>`
      : "";
    const thumb = thumbHtml(c.path, VIEW_THUMB_W[mode] || 320, mode === "list" ? "t-list" : "");
    if (mode === "list") {
      return `<div class="${cls}" data-file="${esc(c.path)}">
        ${thumb}
        <div class="fi-main">
          <div class="fi-name">${esc(c.name)}${badge}</div>
          <div class="fi-attrs">${esc(candAttrs(c).join(" · ") || "属性未知")}</div>
          <div class="fi-path">${esc(c.path)}</div>
        </div>
        <div class="fi-side">
          <div class="fi-score">${c.score != null ? c.score + " 分" : ""}</div>
          <div class="fi-reasons">${reasons}</div>
          ${compareBtn}
        </div>
      </div>`;
    }
    return `<div class="${cls}" data-file="${esc(c.path)}">
      ${thumb}
      <div class="fi-name" title="${esc(c.name)}">${esc(c.name)}${badge}</div>
      <div class="fi-attrs">${esc(candAttrs(c).join(" · ") || "属性未知")}</div>
      <div class="fi-reasons">${reasons}</div>
      ${compareBtn}
    </div>`;
  }

  function renderSearchView() {
    const s = state.search;
    const it = findItem(s.key);
    if (!it) { closeSearchView(); return; }
    const cands = it.candidates || [];
    const plan = state.relinkPlan || {};
    $("#search-title").textContent = "搜索素材文件 · " + (it.name || it.key);
    $("#search-sub").textContent =
      `候选 ${cands.length} 个` +
      (plan.scanned != null ? ` · 已扫描 ${plan.scanned} 个媒体文件` : "") +
      (it.status === "weak" ? " · 弱匹配需在对比窗口确认" : "");
    document.querySelectorAll("#search-modes [data-view]").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === s.mode);
    });
    const dirs = plan.search_dirs || [];
    $("#search-dirs").innerHTML = dirs.length
      ? dirs.map((d) => `<span class="chip" title="${esc(d)}">${esc(d)}</span>`).join("")
      : '<span class="hint">输入文件所在目录</span>';
    $("#search-expected").innerHTML = expectedInlineHtml(it);
    const box = $("#search-results");
    box.className = "file-view view-" + s.mode;
    box.innerHTML = cands.length
      ? cands.map((c) => fileItemHtml(it, c, s.mode)).join("")
      : '<div class="empty">没有匹配项。点「添加文件夹…」扩大搜索范围，或「手动选择文件…」。</div>';
    const selCand = cands.find((c) => c.path === s.sel);
    const confirmed = !!s.sel && state.relinkChoices[it.key] === s.sel;
    $("#search-hint").textContent = s.sel
      ? (confirmed ? "已选用：" : "已选：") + s.sel +
        (selCand && selCand.confidence === "weak" && !confirmed ? "（弱匹配，需在对比窗口确认）" : "")
      : "点击选择文件；点弱匹配会打开对比窗口";
    $("#search-apply").disabled = !s.sel;
  }

  function onSearchClick(e) {
    const cmp = e.target.closest("[data-compare]");
    if (cmp) { openCompare(state.search.key, cmp.dataset.compare); return; }
    const item = e.target.closest(".file-item");
    if (!item) return;
    onCandidateClick(state.search.key, item.dataset.file);
  }

  function applySearchSelection() {
    const s = state.search;
    if (!s.key || !s.sel) return;
    setChoice(s.key, s.sel);
    closeSearchView();
  }

  // -------------------------------------------------------- 弱匹配对比窗口
  function openCompare(key, focusPath) {
    if (!findItem(key)) return;
    state.compare.key = key;
    state.compare.focus = focusPath || "";
    renderCompare();
    $("#compare-modal").classList.remove("hidden");
    if (state.compare.focus) {
      const card = Array.from(document.querySelectorAll("#compare-list .cmp-card"))
        .find((el) => el.dataset.cmp === state.compare.focus);
      if (card && card.scrollIntoView) card.scrollIntoView({ block: "nearest" });
    }
  }

  function closeCompare() {
    $("#compare-modal").classList.add("hidden");
    state.compare.key = null;
    state.compare.focus = "";
  }

  function compareCardHtml(it, c) {
    const weak = c.confidence === "weak";
    const chosen = state.relinkChoices[it.key] === c.path;
    const rows = compareRows(it, c);
    return `<div class="cmp-card${chosen ? " sel" : ""}${state.compare.focus === c.path ? " focus" : ""}" data-cmp="${esc(c.path)}">
      <div class="cmp-thumb">${thumbHtml(c.path, 480)}</div>
      <div class="cmp-info">
        <div class="cmp-name">${esc(c.name)}<span class="rl-badge ${weak ? "weak" : "strong"}">${esc(confLabel(c.confidence))}</span>${c.score != null ? `<span class="cmp-score">${c.score} 分</span>` : ""}</div>
        <div class="cmp-path">${esc(c.path)}</div>
        <div class="cmp-reasons">依据：${esc((c.reasons || []).join("、") || "—")}</div>
        <div class="attr-grid">${rows.map((r) => `<div class="attr-k">${esc(r.label)}</div><div class="attr-v ${r.state}">${esc(r.value)}</div>`).join("")}</div>
        <div class="cmp-actions">
          <button type="button" class="btn btn-primary btn-mini" data-cmp-pick="${esc(c.path)}">${chosen ? "已选用" : "选用这个"}</button>
        </div>
      </div>
    </div>`;
  }

  function renderCompare() {
    const it = findItem(state.compare.key);
    if (!it) { closeCompare(); return; }
    const cands = it.candidates || [];
    $("#compare-title").textContent =
      (it.status === "weak" ? "弱匹配 · 人工确认 — " : "候选对比 — ") + (it.name || it.key);
    $("#compare-expected").innerHTML = expectedRows(it)
      .map(([k, v]) => `<div class="attr-k">${esc(k)}</div><div class="attr-v">${esc(v)}</div>`).join("");
    $("#compare-cand-title").textContent = `候选项（${cands.length}）`;
    $("#compare-list").innerHTML = cands.length
      ? cands.map((c) => compareCardHtml(it, c)).join("")
      : '<div class="empty">没有候选项</div>';
    $("#compare-hint").textContent =
      "绿色 = 与所需文件一致，黄色 = 可容纳但不完全一致，红色 = 不一致。选用后才会写进 mediaMap；不选则该素材不封包。";
  }

  function onCompareClick(e) {
    const b = e.target.closest("[data-cmp-pick]");
    if (!b) return;
    const key = state.compare.key;
    if (!key) return;
    const path = b.dataset.cmpPick;
    setChoice(key, path);
    if (state.search.key === key) {
      state.search.sel = path;
      renderSearchView();
    }
    closeCompare();
    toast("已选用：" + baseName(path), "ok");
  }

  // ------------------------------------------------------------------ browse
  const browse = { target: null, mode: "file", data: null, onPick: null };

  async function openNativePicker(targetId, mode) {
    // 记住目标输入框：原生选择器返回后要把路径回填到它
    browse.target = targetId;
    const target = document.getElementById(targetId);
    const cur = target ? target.value.trim() : "";
    let start = cur;
    if (start && mode === "file") start = dirName(start);
    if (start && !/^[a-zA-Z]:[\\/]/.test(start) && !start.startsWith("/")) start = "";
    const title = mode === "dir"
      ? (targetId === "f-input" ? "选择文件夹（DRA 项目存档 / 剪映草稿文件夹）" : "选择文件夹")
      : (targetId === "f-template" ? "选择模板 DRP" : "选择文件");
    try {
      const r = await api("/api/pick", { method: "POST", body: { mode, start, title }, timeout: 600000 });
      if (r && r.fallback) {
        await openBrowse(targetId, mode);
        return;
      }
      if (!r || r.cancelled || !r.path) return;
      setTargetValue(r.path, targetId);
      toast("已选择：" + r.path, "ok");
    } catch (err) {
      // 原生选择器不可用（无桌面环境等）→ 退回网页目录浏览
      await openBrowse(targetId, mode);
    }
  }

  function setTargetValue(path, targetId) {
    const id = targetId || browse.target;
    const el = id ? document.getElementById(id) : null;
    if (el) {
      el.value = path;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }

  async function openBrowse(targetId, mode, startPath) {
    const target = targetId ? document.getElementById(targetId) : null;
    browse.target = targetId;
    browse.mode = mode;
    browse.data = null;
    $("#browse-modal").classList.remove("hidden");
    $("#modal-title").textContent = mode === "dir" ? "选择文件夹" : "选择文件";
    $("#modal-pick-dir").style.display = mode === "dir" ? "" : "none";
    $("#modal-hint").textContent = mode === "dir" ? "进入目录后点「选择当前文件夹」" : "点击文件即可选中；点文件夹进入";
    let start = startPath != null ? String(startPath) : (target ? target.value.trim() : "");
    if (start && mode === "file") start = dirName(start);
    await loadBrowse(start);
  }

  async function loadBrowse(path) {
    let data;
    try {
      data = await api("/api/browse?path=" + encodeURIComponent(path || ""), { timeout: 8000 });
    } catch (err) {
      if (path) {
        try {
          data = await api("/api/browse?path=", { timeout: 8000 });
        } catch (e2) {
          toast(e2.message || "读取目录失败", "error");
          return;
        }
      } else {
        toast(err.message || "读取目录失败", "error");
        return;
      }
    }
    browse.data = data;
    renderBrowse();
  }

  function renderBrowse() {
    const data = browse.data;
    if (!data || !data.path) {
      $("#modal-path-input").value = "";
      $("#modal-list").innerHTML = '<div class="empty">请选择磁盘</div>';
    } else {
      $("#modal-path-input").value = data.path;
      const rows = [];
      if (data.parent) {
        rows.push(`<div class="browse-item dir" data-nav="${esc(data.parent)}"><span class="ico">..</span><span class="name">上一级</span></div>`);
      }
      for (const d of data.dirs || []) {
        rows.push(`<div class="browse-item dir" data-nav="${esc(d.path)}"><span class="ico">DIR</span><span class="name">${esc(d.name)}</span></div>`);
      }
      for (const f of data.files || []) {
        const disabled = browse.mode === "dir";
        rows.push(`<div class="browse-item ${disabled ? "disabled" : ""}" data-file="${esc(f.path)}"><span class="ico">${esc((f.ext || "").replace(".", "").toUpperCase() || "FILE")}</span><span class="name">${esc(f.name)}</span><span class="sz">${esc(fmtSize(f.size))}</span></div>`);
      }
      if (!rows.length) rows.push('<div class="empty">空目录</div>');
      $("#modal-list").innerHTML = rows.join("");
    }
    const drives = data && data.drives ? data.drives : [];
    $("#modal-drives").innerHTML = drives
      .map((d) => `<button class="btn btn-mini btn-ghost" data-nav="${esc(d)}">${esc(d)}</button>`)
      .join("");
  }

  // 选定 / 取消：有回调（搜索文件夹、手动选文件）走回调，否则回填到目标输入框
  function finishBrowse(path) {
    const cb = browse.onPick;
    browse.onPick = null;
    $("#browse-modal").classList.add("hidden");
    if (cb) cb(path || "");
    else if (path) setTargetValue(path);
  }

  function closeBrowse() {
    finishBrowse("");
  }

  function onBrowseClick(e) {
    const item = e.target.closest(".browse-item");
    if (item) {
      if (item.dataset.nav) {
        loadBrowse(item.dataset.nav);
        return;
      }
      if (item.dataset.file) {
        if (browse.mode !== "file") return;
        finishBrowse(item.dataset.file);
      }
    }
  }

  // -------------------------------------------------------------------- bind
  function bind() {
    $("#btn-theme").addEventListener("click", toggleTheme);
    $("#btn-restart").addEventListener("click", doRestart);
    $("#btn-shutdown").addEventListener("click", doShutdown);
    $("#btn-reconnect").addEventListener("click", () => tick(true));
    $("#btn-refresh").addEventListener("click", () => tick(true));
    $("#task-list").addEventListener("click", onTaskClick);

    $("#btn-clear").addEventListener("click", async () => {
      try {
        const r = await api("/api/tasks/clear", { method: "POST", body: {} });
        state.expanded.clear();
        state.details.clear();
        toast(`已清理 ${r.removed} 条记录`, "ok");
        await tick(true);
      } catch (err) {
        toast(err.message || "清理失败", "error");
      }
    });

    $("#f-kind").addEventListener("change", () => { renderTimelines(); syncFormVisibility(); });
    // 时间线多选下拉
    const tlToggle = $("#tl-toggle");
    if (tlToggle) {
      tlToggle.addEventListener("click", (e) => {
        e.stopPropagation();
        const menu = $("#tl-menu");
        const open = menu.classList.toggle("hidden") === false;
        tlToggle.setAttribute("aria-expanded", open ? "true" : "false");
      });
    }
    const tlMenu = $("#tl-menu");
    if (tlMenu) {
      tlMenu.addEventListener("click", (e) => e.stopPropagation());
      tlMenu.addEventListener("change", (e) => {
        const cb = e.target.closest("input[data-tlindex]");
        if (!cb) return;
        const idx = Number(cb.dataset.tlindex);
        if (cb.checked) state.tlSel.add(idx); else state.tlSel.delete(idx);
        const items = (state.timelines && state.timelines.timelines) || [];
        state.tlAll = items.length > 0 && items.every((t) => state.tlSel.has(t.index));
        renderTlSummary();
      });
    }
    const tlAll = $("#tl-all");
    if (tlAll) {
      tlAll.addEventListener("change", () => {
        const items = (state.timelines && state.timelines.timelines) || [];
        state.tlAll = tlAll.checked;
        state.tlSel = new Set(state.tlAll ? items.map((t) => t.index) : (items.length ? [items[0].index] : []));
        renderTimelines();
      });
    }
    document.addEventListener("click", () => {
      const menu = $("#tl-menu");
      if (menu && !menu.classList.contains("hidden")) {
        menu.classList.add("hidden");
        const t = $("#tl-toggle");
        if (t) t.setAttribute("aria-expanded", "false");
      }
    });
    for (const id of ["f-input", "f-dir", "f-name"]) {
      const el = document.getElementById(id);
      el.addEventListener("input", updatePreview);
      el.addEventListener("change", updatePreview);
    }
    $("#f-to").addEventListener("change", () => { syncPackCheckbox(); syncJianyingCheckbox(); renderCompatHint(); updatePreview(); });
    $("#f-jianying").addEventListener("change", () => { syncJianyingCheckbox(); renderCompatHint(); });
    $("#f-copy").addEventListener("change", renderCompatHint);
    $("#f-fps").addEventListener("input", renderCompatHint);
    $("#f-fps").addEventListener("change", renderCompatHint);
    $("#f-template").addEventListener("input", renderCompatHint);
    $("#f-template").addEventListener("change", renderCompatHint);
    $("#f-input").addEventListener("input", scheduleDetect);
    $("#f-xmlsrc").addEventListener("change", () => { renderDetectHint(); runPreview(); });
    $("#task-form").addEventListener("submit", onSubmit);

    document.querySelectorAll("[data-browse]").forEach((btn) => {
      btn.addEventListener("click", () => openNativePicker(btn.dataset.target, btn.dataset.browse));
    });

    $("#modal-close").addEventListener("click", closeBrowse);
    $("#modal-list").addEventListener("click", onBrowseClick);
    $("#modal-drives").addEventListener("click", (e) => {
      const b = e.target.closest("[data-nav]");
      if (b) loadBrowse(b.dataset.nav);
    });
    $("#modal-go").addEventListener("click", () => loadBrowse($("#modal-path-input").value.trim()));
    $("#modal-path-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        loadBrowse($("#modal-path-input").value.trim());
      }
    });
    $("#modal-pick-dir").addEventListener("click", () => {
      if (browse.data && browse.data.path) finishBrowse(browse.data.path);
    });
    $("#browse-modal").addEventListener("click", (e) => {
      if (e.target.id === "browse-modal") closeBrowse();
    });
    // 素材链接弹窗
    $("#relink-close").addEventListener("click", closeRelink);
    $("#relink-cancel").addEventListener("click", closeRelink);
    $("#relink-continue").addEventListener("click", onRelinkContinue);
    $("#relink-add-dir").addEventListener("click", onRelinkAddDir);
    $("#relink-list").addEventListener("change", onRelinkSelectChange);
    $("#relink-list").addEventListener("click", onRelinkClick);
    $("#relink-modal").addEventListener("click", (e) => {
      if (e.target.id === "relink-modal") closeRelink();
    });
    // 文件搜索视图
    $("#search-close").addEventListener("click", closeSearchView);
    $("#search-cancel").addEventListener("click", closeSearchView);
    $("#search-apply").addEventListener("click", applySearchSelection);
    $("#search-add-dir").addEventListener("click", onRelinkAddDir);
    $("#search-rescan").addEventListener("click", rescanMedia);
    $("#search-manual").addEventListener("click", () => {
      if (state.search.key) manualPickFor(state.search.key);
    });
    $("#search-results").addEventListener("click", onSearchClick);
    $("#search-modes").addEventListener("click", (e) => {
      const b = e.target.closest("[data-view]");
      if (b) setViewMode(b.dataset.view);
    });
    $("#search-modal").addEventListener("click", (e) => {
      if (e.target.id === "search-modal") closeSearchView();
    });
    // 弱匹配对比窗口
    $("#compare-close").addEventListener("click", closeCompare);
    $("#compare-cancel").addEventListener("click", closeCompare);
    $("#compare-list").addEventListener("click", onCompareClick);
    $("#compare-modal").addEventListener("click", (e) => {
      if (e.target.id === "compare-modal") closeCompare();
    });
    // 缩略图加载状态（捕获阶段监听 img 的 load / error）
    document.addEventListener("load", (e) => {
      const t = e.target;
      if (t && t.classList && t.classList.contains("thumb-img") && t.parentElement) {
        t.parentElement.classList.remove("loading");
      }
    }, true);
    document.addEventListener("error", (e) => {
      const t = e.target;
      if (t && t.classList && t.classList.contains("thumb-img") && t.parentElement) {
        t.parentElement.classList.remove("loading");
        t.parentElement.classList.add("noimg");
      }
    }, true);
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (!$("#compare-modal").classList.contains("hidden")) { closeCompare(); return; }
      if (!$("#search-modal").classList.contains("hidden")) { closeSearchView(); return; }
      if (!$("#relink-modal").classList.contains("hidden")) { closeRelink(); return; }
      if (!$("#browse-modal").classList.contains("hidden")) closeBrowse();
    });
  }

  async function boot() {
    // 支持 ?theme=dark / ?theme=light 直接指定主题（否则用 localStorage / 系统偏好）
    const qp = new URLSearchParams(location.search).get("theme");
    applyTheme(qp === "light" || qp === "dark" ? qp : currentTheme());
    try {
      const v = localStorage.getItem("timerliner-view");
      if (VIEW_MODES.includes(v)) state.search.mode = v;
    } catch (e) { /* ignore */ }
    bind();
    syncFormVisibility();
    renderDetectHint();
    try {
      state.formats = await api("/api/formats");
      populateFormats();
    } catch (e) { /* 服务可能未起 */ }
    await tick(true);
    setInterval(() => tick(false), 1500);
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
