/* otio-bridge 控制台前端（无依赖） */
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
    try { localStorage.setItem("ob-theme", theme); } catch (e) { /* ignore */ }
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
    if (!confirm("确定关闭整个 otio-bridge 服务？\n关闭后网页将无法使用，需在终端重新启动：python -m otio_bridge ui")) return;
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
    renderCompatHint();
    updatePreview();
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
      const copy = $("#f-copy") ? $("#f-copy").checked : true;
      bits.push(copy
        ? "将自动找回原始素材并封包进 OTIOZ 的 media/（协议要求包内相对路径；缺失时弹出素材链接）"
        : "未勾选封包：只写 content.otio，本地绝对路径素材在剪映里会离线");
      const fpsVal = $("#f-fps") ? $("#f-fps").value.trim() : "";
      bits.push(fpsVal
        ? "时间线帧率按高级选项 fps = " + fpsVal + " 统一写入"
        : "时间线帧率取输入时间线（高级选项 fps 可覆盖）");
    }
    el.textContent = bits.join(" · ");
  }

  function syncFormVisibility() {
    const kind = $("#f-kind").value;
    $("#wrap-to").classList.toggle("hidden", kind !== "convert");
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
    try {
      plan = await requestMediaPlan(payload);
    } catch (err) {
      toast("素材检查失败：" + (err && err.message ? err.message : "请求失败"), "error");
      return false;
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
    const kindLabel = it.kind === "audio" ? "音频" : (it.kind === "image" ? "图片" : "视频");
    const chosen = state.relinkChoices[it.key] || "";
    const opts = [`<option value=""${chosen ? "" : " selected"}>不链接（该素材不进包，输出中保持原路径）</option>`];
    for (const c of it.candidates || []) {
      const tag = c.confidence === "strong" ? "强匹配" : "弱匹配⚠";
      const detail = [];
      if (c.frames != null) detail.push(c.frames + " 帧");
      if (c.fps) detail.push((+c.fps).toFixed(3).replace(/\.?0+$/, "") + " fps");
      if (c.codec) detail.push(c.codec);
      if (c.width && c.height) detail.push(c.width + "×" + c.height);
      if (c.timecode) detail.push("TC " + c.timecode);
      const label = `[${tag}] ${c.name} — ${(c.reasons || []).join("、") || "未知"}（${detail.join(" · ")}）`;
      opts.push(`<option value="${esc(c.path)}"${chosen === c.path ? " selected" : ""}>${esc(label)}</option>`);
    }
    const custom = chosen && !(it.candidates || []).some((c) => c.path === chosen);
    if (custom) opts.push(`<option value="${esc(chosen)}" selected>手动选择：${esc(chosen)}</option>`);
    opts.push('<option value="__pick__">手动选择文件…</option>');
    const noteCls = it.status === "strong" ? "strong" : (it.status === "weak" ? "weak" : "none");
    return `<div class="relink-item" data-key="${esc(it.key)}">
      <div class="rl-title">${esc(it.name || it.key)}${relinkBadge(it)}<span class="rl-badge">${esc(kindLabel)}${it.clips > 1 ? " ×" + it.clips : ""}</span></div>
      <div class="rl-line"><b>原路径：</b>${esc(it.url || it.name || "")}</div>
      ${bits.length ? `<div class="rl-line"><b>期望：</b>${esc(bits.join(" · "))}</div>` : ""}
      <select class="rl-select" data-relink-select="${esc(it.key)}">${opts.join("")}</select>
      <div class="rl-note ${noteCls}">${esc(relinkNoteText(it))}</div>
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
      (state.relinkDirs.length ? state.relinkDirs.join("；") : "输入文件所在目录");
    $("#relink-list").innerHTML = need.map(relinkItemHtml).join("") ||
      '<div class="empty">没有需要链接的素材</div>';
  }

  async function pickPathNative(mode, start, title) {
    try {
      const r = await api("/api/pick", {
        method: "POST", body: { mode, start: start || "", title: title || "" }, timeout: 600000,
      });
      if (r && r.fallback) { toast("系统文件选择器不可用", "error"); return ""; }
      if (!r || r.cancelled || !r.path) return "";
      return r.path;
    } catch (err) {
      toast("系统选择器不可用：" + (err && err.message ? err.message : ""), "error");
      return "";
    }
  }

  async function onRelinkSelectChange(e) {
    const sel = e.target.closest("select[data-relink-select]");
    if (!sel) return;
    const key = sel.dataset.relinkSelect;
    const it = (state.relinkPlan && state.relinkPlan.items || []).find((x) => x.key === key);
    if (sel.value === "__pick__") {
      const start = it && it.url ? dirName(it.url) : "";
      const picked = await pickPathNative("file", start, "为「" + ((it && it.name) || key) + "」选择素材文件");
      if (!picked) { sel.value = state.relinkChoices[key] || ""; return; }
      state.relinkChoices[key] = picked;
      state.relinkPlan.items = (state.relinkPlan.items || []).map((x) => {
        if (x.key !== key) return x;
        const cands = (x.candidates || []).slice();
        if (!cands.some((c) => c.path === picked)) {
          cands.unshift({ path: picked, name: baseName(picked), score: 0, confidence: "manual",
                          reasons: ["手动选择"] });
        }
        return { ...x, candidates: cands };
      });
      renderRelinkModal();
      return;
    }
    state.relinkChoices[key] = sel.value;
    const note = sel.parentElement ? sel.parentElement.querySelector(".rl-note") : null;
    if (note) note.textContent = sel.value ? "已选择：将被封包（相对/绝对路径按输出格式转换）" : "不链接：该素材不会进包";
  }

  async function onRelinkAddDir() {
    const payload = state.relinkPayload;
    if (!payload) return;
    const p = await pickPathNative("dir", "", "添加素材搜索文件夹");
    if (!p) return;
    if (!state.relinkDirs.includes(p)) state.relinkDirs.push(p);
    try {
      const plan = await requestMediaPlan(payload);
      absorbPlan(plan, true);
      renderRelinkModal();
      toast(`已重新扫描：共 ${plan.total} 个素材，仍有 ${plan.missing} 个需链接`, plan.missing ? "" : "ok");
    } catch (err) {
      toast("重新扫描失败：" + (err && err.message ? err.message : ""), "error");
    }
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
    $("#relink-modal").classList.add("hidden");
    state.relinkPayload = null;
  }

  // ------------------------------------------------------------------ browse
  const browse = { target: null, mode: "file", data: null };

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

  async function openBrowse(targetId, mode) {
    const target = document.getElementById(targetId);
    browse.target = targetId;
    browse.mode = mode;
    browse.data = null;
    $("#browse-modal").classList.remove("hidden");
    $("#modal-title").textContent = mode === "dir" ? "选择文件夹" : "选择文件";
    $("#modal-pick-dir").style.display = mode === "dir" ? "" : "none";
    $("#modal-hint").textContent = mode === "dir" ? "进入目录后点「选择当前文件夹」" : "点击文件即可选中；点文件夹进入";
    let start = target ? target.value.trim() : "";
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

  function closeBrowse() {
    $("#browse-modal").classList.add("hidden");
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
        setTargetValue(item.dataset.file);
        closeBrowse();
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
    $("#f-to").addEventListener("change", () => { syncPackCheckbox(); renderCompatHint(); updatePreview(); });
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
      if (browse.data && browse.data.path) {
        setTargetValue(browse.data.path);
        closeBrowse();
      }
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
    $("#relink-modal").addEventListener("click", (e) => {
      if (e.target.id === "relink-modal") closeRelink();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (!$("#relink-modal").classList.contains("hidden")) { closeRelink(); return; }
      if (!$("#browse-modal").classList.contains("hidden")) closeBrowse();
    });
  }

  async function boot() {
    // 支持 ?theme=dark / ?theme=light 直接指定主题（否则用 localStorage / 系统偏好）
    const qp = new URLSearchParams(location.search).get("theme");
    applyTheme(qp === "light" || qp === "dark" ? qp : currentTheme());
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
