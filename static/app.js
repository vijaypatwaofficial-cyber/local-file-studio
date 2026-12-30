import {
  CONVERT_TARGETS,
  IMAGE_EXTS,
  MAX_TARGET_BYTES,
  MIN_TARGET_BYTES,
  WHEEL_COORDS,
  bytesToSlider,
  clampTargetBytes,
  formatTargetInputValue,
  getConvertCompatibility,
  inferFilesFromDragEvent,
  sliderToBytes,
  truncateMiddle,
} from "./formats.js";

const state = {
  mode: "convert", // convert | compress | archive | pdf_tools | security
  batchId: null,
  files: [],
  estimates: new Map(),
  estimateSummary: null,
  activeJobId: null,
  resultsJob: null,
  convertFormat: "pdf",
  combineImagesPdf: true,
  pageSize: "fit",
  pdfDpi: 150,
  convertQuality: 92,
  alsoCompressInConvert: false,
  alsoCompressInMerge: false,
  compKind: "target", // target | preset
  preset: "medium",
  targetBytes: 10 * 1024 * 1024,
  targetUnit: "mb",
  scope: "each_file",
  preserveCrispText: true,
  allowPngFallback: true,
  archiveOp: "zip", // zip | unzip
  archiveName: "bundle.zip",
  zipCompression: "deflate",
  pdfOp: "merge_pdf", // merge_pdf | split_pdf
  splitMode: "burst", // burst | ranges
  splitRanges: "",
  secOp: "lock", // lock | unlock
  lockMethod: "auto", // auto | vault
  pdfAllowPrint: true,
  pdfAllowCopy: true,
  pdfAllowModify: false,
  isDraggingOverDrop: false,
  dragInferredFiles: [],
  hoveredWheelFmt: null,
  estimateTimer: null,
  estimateController: null,
  pollTimer: null,
};

function $(id) {
  return document.getElementById(id);
}

function formatBytes(bytes) {
  if (bytes === null || bytes === undefined) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function toast(msg, isError = false) {
  const el = document.createElement("div");
  el.className = `toast${isError ? " error" : ""}`;
  el.textContent = msg;
  $("toast-container").appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("lfs-theme", theme);
  $("theme-icon-sun").classList.toggle("hidden", theme === "light");
  $("theme-icon-moon").classList.toggle("hidden", theme === "dark");
  $("meta-theme-color").setAttribute("content", theme === "dark" ? "#080c15" : "#f3f6fb");
}

function initTheme() {
  const saved = localStorage.getItem("lfs-theme");
  if (saved === "light" || saved === "dark") {
    applyTheme(saved);
  } else {
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    applyTheme(prefersDark ? "dark" : "light");
  }
}

async function refreshHealth() {
  try {
    const res = await fetch("/api/health");
    if (!res.ok) throw new Error("Health check failed");
    const data = await res.json();
    $("privacy-badge-text").textContent = data.local_only ? "100% Local · Zero Upload" : "Local Engine Ready";
    $("modal-bind-host").textContent = data.bind_host;
    $("modal-raster-backend").textContent = data.raster_backend;
    $("modal-disk-usage").textContent = formatBytes(data.disk_usage_bytes);
  } catch {
    $("privacy-badge-text").textContent = "Offline Engine Unavailable";
  }
}

// =========================================================================
// Dynamic Tab Mounting (unmounts inactive panels & wheel SVG cleanly)
// =========================================================================

function mountDropArea() {
  const mount = $("stage-drop-mount");
  mount.innerHTML = "";
  const tplId = state.mode === "convert" ? "tpl-drop-wheel" : "tpl-drop-compact";
  mount.appendChild($(tplId).content.cloneNode(true));

  const dz = $("dropzone");
  const fi = $("file-input");

  dz.addEventListener("click", () => fi.click());
  dz.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fi.click();
    }
  });

  dz.addEventListener("dragenter", (e) => {
    e.preventDefault();
    const wasDragging = state.isDraggingOverDrop;
    state.isDraggingOverDrop = true;
    state.dragInferredFiles = inferFilesFromDragEvent(e);
    dz.classList.add("drag-over");
    if (state.mode === "convert" && !wasDragging) updateConvertVisuals();
  });

  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    if (!state.isDraggingOverDrop) {
      state.isDraggingOverDrop = true;
      state.dragInferredFiles = inferFilesFromDragEvent(e);
      dz.classList.add("drag-over");
      if (state.mode === "convert") updateConvertVisuals();
    }
  });

  dz.addEventListener("dragleave", (e) => {
    e.preventDefault();
    if (dz.contains(e.relatedTarget)) return;
    clearDragState();
  });

  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    clearDragState();
    if (e.dataTransfer?.files?.length) stageFiles(e.dataTransfer.files);
  });

  if (state.mode === "convert") {
    buildWheelDecorations();
    renderWheelNodes();
  } else {
    updateCompactDropzone();
  }
}

function clearDragState() {
  state.isDraggingOverDrop = false;
  state.dragInferredFiles = [];
  state.hoveredWheelFmt = null;
  const dz = $("dropzone");
  if (dz) dz.classList.remove("drag-over");
  if (state.mode === "convert") updateConvertVisuals();
}

function buildWheelDecorations() {
  const ticksGroup = $("wheel-ticks");
  const dotsGroup = $("wheel-dots");
  if (!ticksGroup || !dotsGroup || ticksGroup.childElementCount > 0) return;

  const ns = ticksGroup.namespaceURI;
  const cx = 210;
  const cy = 210;

  for (let i = 0; i < 72; i += 1) {
    const angle = (i * 5 * Math.PI) / 180;
    const isMajor = i % 6 === 0;
    const r1 = isMajor ? 120 : 124;
    const r2 = 132;
    const line = document.createElementNS(ns, "line");
    line.setAttribute("x1", (cx + r1 * Math.cos(angle)).toFixed(1));
    line.setAttribute("y1", (cy + r1 * Math.sin(angle)).toFixed(1));
    line.setAttribute("x2", (cx + r2 * Math.cos(angle)).toFixed(1));
    line.setAttribute("y2", (cy + r2 * Math.sin(angle)).toFixed(1));
    line.setAttribute("class", isMajor ? "wheel-tick major" : "wheel-tick");
    ticksGroup.appendChild(line);
  }

  for (let i = 0; i < 10; i += 1) {
    const angle = ((i * 36 + 18 - 90) * Math.PI) / 180;
    const r = 170;
    const dot = document.createElementNS(ns, "circle");
    dot.setAttribute("cx", (cx + r * Math.cos(angle)).toFixed(1));
    dot.setAttribute("cy", (cy + r * Math.sin(angle)).toFixed(1));
    dot.setAttribute("r", "3");
    dot.setAttribute("class", "wheel-dot");
    dotsGroup.appendChild(dot);
  }
}

function renderWheelNodes() {
  const layer = $("wheel-nodes-layer");
  if (!layer) return;
  layer.innerHTML = "";

  WHEEL_COORDS.forEach((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "wheel-node";
    btn.dataset.wheelFmt = item.id;
    btn.style.left = item.left;
    btn.style.top = item.top;
    btn.textContent = item.label;

    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      selectConvertTarget(item.id);
    });

    btn.addEventListener("dragenter", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (btn.classList.contains("is-disabled")) return;
      if (!state.isDraggingOverDrop || state.hoveredWheelFmt !== item.id) {
        state.isDraggingOverDrop = true;
        state.hoveredWheelFmt = item.id;
        $("dropzone")?.classList.add("drag-over");
        updateConvertVisuals();
      }
    });

    btn.addEventListener("dragover", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (btn.classList.contains("is-disabled")) return;
      if (!state.isDraggingOverDrop || state.hoveredWheelFmt !== item.id) {
        state.isDraggingOverDrop = true;
        state.hoveredWheelFmt = item.id;
        updateConvertVisuals();
      }
    });

    btn.addEventListener("dragleave", (e) => {
      e.stopPropagation();
      if (state.hoveredWheelFmt === item.id) {
        state.hoveredWheelFmt = null;
        updateConvertVisuals();
      }
    });

    btn.addEventListener("drop", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const dropped = e.dataTransfer?.files;
      const canDropOnPill = !btn.classList.contains("is-disabled");
      clearDragState();
      if (canDropOnPill) {
        state.convertFormat = item.id;
      }
      if (dropped?.length) stageFiles(dropped, canDropOnPill ? item.id : null);
    });

    layer.appendChild(btn);
  });
}

function updateCompactDropzone() {
  const pill = $("compact-staged-pill");
  const summary = $("compact-drop-summary");
  const pdfSummary = $("compact-pdf-summary");
  if (!pill || !summary) return;

  pill.textContent = `${state.files.length} file${state.files.length === 1 ? "" : "s"}`;
  if (!state.files.length) {
    summary.textContent = "100% offline processing on your machine";
  } else {
    const total = state.files.reduce((acc, f) => acc + f.size_bytes, 0);
    summary.textContent = `${state.files.length} file${state.files.length === 1 ? "" : "s"} staged (${formatBytes(total)})`;
  }

  if (pdfSummary) {
    const showPdfList = state.mode === "pdf_tools" && state.files.some((f) => f.extension === "pdf");
    pdfSummary.classList.toggle("hidden", !showPdfList);
    pdfSummary.innerHTML = "";
    if (showPdfList) {
      state.files
        .filter((f) => f.extension === "pdf")
        .slice(0, 6)
        .forEach((f) => {
          const chip = document.createElement("span");
          chip.className = "compact-pdf-chip";
          const pages = f.page_count ? `${f.page_count}p` : "PDF";
          chip.textContent = `${truncateMiddle(f.filename, 20)} (${pages})`;
          pdfSummary.appendChild(chip);
        });
    }
  }
}

function mountActivePanel() {
  const mount = $("panel-mount");
  mount.innerHTML = "";
  mount.appendChild($(`tpl-panel-${state.mode}`).content.cloneNode(true));

  if (state.mode === "convert") {
    initConvertPanel();
  } else if (state.mode === "compress") {
    mountCompressControls($("compress-panel-host"));
  } else if (state.mode === "archive") {
    initArchivePanel();
  } else if (state.mode === "pdf_tools") {
    initPdfToolsPanel();
  } else if (state.mode === "security") {
    initSecurityPanel();
  }
}

function mountCompressControls(hostEl) {
  if (!hostEl) return;
  hostEl.innerHTML = "";
  hostEl.appendChild($("tpl-compress-controls").content.cloneNode(true));

  $("scope-toggle-box").classList.toggle("hidden", state.mode !== "compress");
  $("png-fallback-row").classList.toggle("hidden", state.mode !== "compress");

  const syncStrategyUI = () => {
    document.querySelectorAll("[data-comp-kind]").forEach((b) => {
      b.classList.toggle("active", b.dataset.compKind === state.compKind);
    });
    $("compress-target-wrap").classList.toggle("hidden", state.compKind !== "target");
    $("compress-preset-wrap").classList.toggle("hidden", state.compKind !== "preset");
  };

  document.querySelectorAll("[data-comp-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.compKind = btn.dataset.compKind;
      syncStrategyUI();
      updateRunButtons();
      scheduleEstimate();
    });
  });

  document.querySelectorAll(".unit-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.unit === state.targetUnit);
    btn.addEventListener("click", () => {
      state.targetUnit = btn.dataset.unit;
      document.querySelectorAll(".unit-btn").forEach((b) => b.classList.toggle("active", b === btn));
      syncTargetInputsFromBytes(state.targetBytes, true);
      updateRunButtons();
      syncInstantEstimatePreview();
      scheduleEstimate(75);
    });
  });

  const numInput = $("target-size-input");
  const slider = $("target-size-slider");

  numInput.addEventListener("input", () => {
    const raw = parseFloat(numInput.value);
    if (!Number.isFinite(raw) || raw <= 0) return;
    const factor = state.targetUnit === "mb" ? 1024 * 1024 : 1024;
    const rawBytes = raw * factor;
    const clamped = clampTargetBytes(rawBytes);
    state.targetBytes = clamped;
    // Clamp immediately if user typed over max (e.g., 812000), but avoid overwriting in-progress <10 KB digits like "4" before "40"
    if (rawBytes > MAX_TARGET_BYTES) {
      numInput.value = formatTargetInputValue(clamped, state.targetUnit);
    }
    slider.value = String(bytesToSlider(clamped));
    syncQuickChips(clamped);
    updateRunButtons();
    syncInstantEstimatePreview();
    scheduleEstimate(75);
  });

  numInput.addEventListener("change", () => {
    const raw = parseFloat(numInput.value);
    const factor = state.targetUnit === "mb" ? 1024 * 1024 : 1024;
    const rawBytes = Number.isFinite(raw) && raw > 0 ? raw * factor : MIN_TARGET_BYTES;
    const clamped = clampTargetBytes(rawBytes);
    const outOfBounds = !Number.isFinite(raw) || raw <= 0 || rawBytes < MIN_TARGET_BYTES || rawBytes > MAX_TARGET_BYTES;
    syncTargetInputsFromBytes(clamped, outOfBounds);
    updateRunButtons();
    syncInstantEstimatePreview();
    scheduleEstimate(0);
  });

  slider.addEventListener("input", () => {
    const bytes = sliderToBytes(slider.value);
    syncTargetInputsFromBytes(bytes, true);
    updateRunButtons();
    syncInstantEstimatePreview();
    scheduleEstimate(75);
  });

  document.querySelectorAll("#quick-size-chips .chip-sm").forEach((chip) => {
    chip.addEventListener("click", () => {
      const b = clampTargetBytes(Number(chip.dataset.bytes));
      state.targetUnit = b >= 1024 * 1024 ? "mb" : "kb";
      document.querySelectorAll(".unit-btn").forEach((u) => u.classList.toggle("active", u.dataset.unit === state.targetUnit));
      syncTargetInputsFromBytes(b, true);
      updateRunButtons();
      syncInstantEstimatePreview();
      scheduleEstimate(0);
    });
  });

  document.querySelectorAll("[data-scope]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.scope === state.scope);
    btn.addEventListener("click", () => {
      state.scope = btn.dataset.scope;
      document.querySelectorAll("[data-scope]").forEach((b) => b.classList.toggle("active", b === btn));
      scheduleEstimate();
    });
  });

  document.querySelectorAll(".preset-card").forEach((card) => {
    card.classList.toggle("active", card.dataset.preset === state.preset);
    card.addEventListener("click", () => {
      state.preset = card.dataset.preset;
      document.querySelectorAll(".preset-card").forEach((c) => c.classList.toggle("active", c === card));
      updateRunButtons();
      scheduleEstimate();
    });
  });

  const crispEl = $("preserve-crisp-text");
  crispEl.checked = state.preserveCrispText;
  crispEl.addEventListener("change", (e) => {
    state.preserveCrispText = e.target.checked;
    syncInstantEstimatePreview();
    scheduleEstimate(0);
  });

  const fallbackEl = $("allow-png-fallback");
  fallbackEl.checked = state.allowPngFallback;
  fallbackEl.addEventListener("change", (e) => {
    state.allowPngFallback = e.target.checked;
    syncInstantEstimatePreview();
    scheduleEstimate(0);
  });

  syncStrategyUI();
  syncTargetInputsFromBytes(state.targetBytes, true);
}

function syncQuickChips(bytes) {
  document.querySelectorAll("#quick-size-chips .chip-sm").forEach((c) => {
    c.classList.toggle("active", Math.abs(Number(c.dataset.bytes) - bytes) < 2048);
  });
}

function syncTargetInputsFromBytes(bytes, updateTextInput = true) {
  const clamped = clampTargetBytes(bytes);
  state.targetBytes = clamped;
  const input = $("target-size-input");
  const slider = $("target-size-slider");
  if (!input || !slider) return;

  if (state.targetUnit === "mb") {
    input.min = "0.01";
    input.max = "50";
    input.step = "any";
  } else {
    input.min = "10";
    input.max = "51200";
    input.step = "any";
  }
  if (updateTextInput) {
    input.value = formatTargetInputValue(clamped, state.targetUnit);
  }
  slider.value = String(bytesToSlider(clamped));
  syncQuickChips(clamped);
}

function initConvertPanel() {
  renderMobileConvertGrid();

  const combineEl = $("combine-images-pdf");
  combineEl.checked = state.combineImagesPdf;
  combineEl.addEventListener("change", (e) => {
    state.combineImagesPdf = e.target.checked;
    renderQueue();
    scheduleEstimate();
  });

  const sizeEl = $("pdf-page-size");
  sizeEl.value = state.pageSize;
  sizeEl.addEventListener("change", (e) => {
    state.pageSize = e.target.value;
  });

  const dpiEl = $("pdf-export-dpi");
  dpiEl.value = String(state.pdfDpi);
  dpiEl.addEventListener("change", (e) => {
    state.pdfDpi = Number(e.target.value);
  });

  const qualEl = $("convert-img-quality");
  qualEl.value = String(state.convertQuality);
  qualEl.addEventListener("change", (e) => {
    state.convertQuality = Number(e.target.value);
  });

  const alsoEl = $("convert-also-compress");
  alsoEl.checked = state.alsoCompressInConvert;
  alsoEl.addEventListener("change", (e) => {
    state.alsoCompressInConvert = e.target.checked;
    const host = $("convert-compress-controls");
    host.classList.toggle("hidden", !state.alsoCompressInConvert);
    if (state.alsoCompressInConvert) {
      mountCompressControls(host);
    } else {
      host.innerHTML = "";
    }
    updateRunButtons();
    scheduleEstimate();
  });

  if (state.alsoCompressInConvert && state.convertFormat === "pdf") {
    const host = $("convert-compress-controls");
    host.classList.remove("hidden");
    mountCompressControls(host);
  }

  updateConvertVisuals();
}

function renderMobileConvertGrid() {
  const grid = $("mobile-convert-grid");
  if (!grid) return;
  grid.innerHTML = "";
  CONVERT_TARGETS.forEach((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "target-chip";
    btn.dataset.fmt = item.id;
    btn.textContent = item.label;
    btn.addEventListener("click", () => selectConvertTarget(item.id));
    grid.appendChild(btn);
  });
}

function selectConvertTarget(fmt) {
  const { allowed, reasons } = getConvertCompatibility(state.files);
  if (state.files.length > 0 && !allowed.has(fmt)) {
    toast(reasons.get(fmt) || `Cannot convert queued files to ${fmt.toUpperCase()}`, true);
    return;
  }
  state.convertFormat = fmt;
  if (fmt !== "pdf" && state.alsoCompressInConvert) {
    state.alsoCompressInConvert = false;
  }
  const alsoChk = $("convert-also-compress");
  if (alsoChk) alsoChk.checked = state.alsoCompressInConvert;
  if (state.mode === "convert") {
    const host = $("convert-compress-controls");
    if (host) {
      host.classList.toggle("hidden", !(fmt === "pdf" && state.alsoCompressInConvert));
      if (fmt === "pdf" && state.alsoCompressInConvert && !host.childElementCount) {
        mountCompressControls(host);
      } else if (fmt !== "pdf") {
        host.innerHTML = "";
      }
    }
  }
  updateConvertVisuals();
  renderQueue();
  updateRunButtons();
  scheduleEstimate();
}

function updateConvertVisuals() {
  if (state.mode !== "convert") return;

  const draggingWithInfo = state.isDraggingOverDrop && state.dragInferredFiles.length > 0;
  const evalList = draggingWithInfo ? state.dragInferredFiles : state.files;
  const { allowed, reasons, summaryError } = getConvertCompatibility(evalList);

  // Auto-correct selected format if queued files invalidate it
  if (!draggingWithInfo && state.files.length > 0 && allowed.size > 0 && !allowed.has(state.convertFormat)) {
    state.convertFormat = allowed.has("pdf") ? "pdf" : Array.from(allowed)[0];
  }

  const activeTarget = state.hoveredWheelFmt && allowed.has(state.hoveredWheelFmt)
    ? state.hoveredWheelFmt
    : (allowed.has(state.convertFormat) ? state.convertFormat : Array.from(allowed)[0] || null);

  const sourceExts = new Set(state.files.map((f) => (f.extension === "jpeg" ? "jpg" : f.extension)));
  const shouldRecede = state.isDraggingOverDrop || state.files.length > 0;

  // Update radial wheel nodes
  document.querySelectorAll(".wheel-node").forEach((node) => {
    const fmt = node.dataset.wheelFmt;
    const isAllowed = allowed.has(fmt);
    const isHovered = state.hoveredWheelFmt === fmt && isAllowed;
    const isTarget = activeTarget === fmt && isAllowed && !state.hoveredWheelFmt;
    const isCompat = isAllowed && !isTarget && !isHovered;
    const isSource = sourceExts.has(fmt);

    node.classList.toggle("is-disabled", !isAllowed);
    node.classList.toggle("is-drag-hovered", isHovered);
    node.classList.toggle("is-target", isTarget);
    node.classList.toggle("is-source", isSource && !isTarget);
    node.classList.toggle("is-compatible", isCompat && shouldRecede);
    node.classList.toggle("is-receded", shouldRecede && !isAllowed);

    if (!isAllowed) {
      node.setAttribute("aria-disabled", "true");
      node.title = reasons.get(fmt) || "Not supported for queued file(s)";
    } else {
      node.removeAttribute("aria-disabled");
      const meta = CONVERT_TARGETS.find((t) => t.id === fmt);
      node.title = meta ? meta.hint : fmt.toUpperCase();
    }
  });

  // Update wheel status hint
  const hintEl = $("wheel-target-hint");
  if (hintEl) {
    if (state.hoveredWheelFmt && allowed.has(state.hoveredWheelFmt)) {
      hintEl.textContent = `Drop to convert → ${state.hoveredWheelFmt.toUpperCase()}`;
    } else if (state.isDraggingOverDrop) {
      hintEl.textContent = activeTarget
        ? `Release in center to stage · Target: ${activeTarget.toUpperCase()}`
        : "Release files onto wheel to stage";
    } else if (summaryError) {
      hintEl.textContent = summaryError;
    } else if (state.files.length > 0 && activeTarget) {
      hintEl.textContent = `Target: ${activeTarget.toUpperCase()} · Incompatible formats disabled`;
    } else {
      hintEl.textContent = "Click a format on the wheel or drop files to convert";
    }
  }

  // Update mobile (<640px) fallback grid
  document.querySelectorAll("#mobile-convert-grid .target-chip").forEach((chip) => {
    const fmt = chip.dataset.fmt;
    const isAllowed = allowed.has(fmt);
    chip.classList.toggle("active", fmt === state.convertFormat && isAllowed);
    chip.classList.toggle("is-disabled", !isAllowed);
    chip.disabled = !isAllowed;
    chip.title = !isAllowed ? (reasons.get(fmt) || "Incompatible") : "";
  });

  // Update right Context Settings card
  const targetMeta = CONVERT_TARGETS.find((t) => t.id === state.convertFormat);
  const badgeEl = $("context-target-badge");
  const descEl = $("context-target-desc");
  const errEl = $("convert-compat-error");
  if (badgeEl && descEl) {
    badgeEl.textContent = targetMeta ? targetMeta.label : state.convertFormat.toUpperCase();
    descEl.textContent = targetMeta ? targetMeta.hint : "";
  }
  if (errEl) {
    errEl.classList.toggle("hidden", !summaryError);
    if (summaryError) errEl.textContent = summaryError;
  }

  const hasImages = state.files.some((f) => IMAGE_EXTS.has(f.extension));
  const hasPdf = state.files.some((f) => f.extension === "pdf");
  $("image-pdf-options")?.classList.toggle(
    "hidden",
    !(state.convertFormat === "pdf" && hasImages && state.files.length > 1)
  );
  $("pdf-image-options")?.classList.toggle(
    "hidden",
    !(hasPdf && ["png", "jpg", "webp"].includes(state.convertFormat))
  );
  $("image-quality-options")?.classList.toggle(
    "hidden",
    !(hasImages && ["jpg", "webp"].includes(state.convertFormat))
  );
  if (state.convertFormat !== "pdf" && state.alsoCompressInConvert) {
    state.alsoCompressInConvert = false;
    const alsoChk = $("convert-also-compress");
    if (alsoChk) alsoChk.checked = false;
    const host = $("convert-compress-controls");
    if (host) {
      host.classList.add("hidden");
      host.innerHTML = "";
    }
  }
  $("onepass-compress-box")?.classList.toggle("hidden", state.convertFormat !== "pdf");
}

function initArchivePanel() {
  const syncOp = () => {
    document.querySelectorAll("[data-archive-op]").forEach((b) => {
      b.classList.toggle("active", b.dataset.archiveOp === state.archiveOp);
    });
    $("zip-create-opts").classList.toggle("hidden", state.archiveOp !== "zip");
    $("zip-extract-opts").classList.toggle("hidden", state.archiveOp !== "unzip");
  };

  document.querySelectorAll("[data-archive-op]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.archiveOp = btn.dataset.archiveOp;
      syncOp();
      renderQueue();
      updateRunButtons();
    });
  });

  const nameEl = $("archive-name-input");
  nameEl.value = state.archiveName;
  nameEl.addEventListener("input", (e) => {
    state.archiveName = e.target.value;
  });

  const compEl = $("zip-compression-select");
  compEl.value = state.zipCompression;
  compEl.addEventListener("change", (e) => {
    state.zipCompression = e.target.value;
  });

  syncOp();
}

function initPdfToolsPanel() {
  const syncOp = () => {
    document.querySelectorAll("[data-pdf-op]").forEach((b) => {
      b.classList.toggle("active", b.dataset.pdfOp === state.pdfOp);
    });
    $("pdf-merge-opts").classList.toggle("hidden", state.pdfOp !== "merge_pdf");
    $("pdf-split-opts").classList.toggle("hidden", state.pdfOp !== "split_pdf");
  };

  const syncSplit = () => {
    document.querySelectorAll("[data-split-mode]").forEach((b) => {
      b.classList.toggle("active", b.dataset.splitMode === state.splitMode);
    });
    $("split-ranges-wrap").classList.toggle("hidden", state.splitMode !== "ranges");
  };

  document.querySelectorAll("[data-pdf-op]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.pdfOp = btn.dataset.pdfOp;
      syncOp();
      renderQueue();
      updateRunButtons();
      scheduleEstimate();
    });
  });

  const mergeCompEl = $("merge-also-compress");
  mergeCompEl.checked = state.alsoCompressInMerge;
  mergeCompEl.addEventListener("change", (e) => {
    state.alsoCompressInMerge = e.target.checked;
    const host = $("merge-compress-controls");
    host.classList.toggle("hidden", !state.alsoCompressInMerge);
    if (state.alsoCompressInMerge) {
      mountCompressControls(host);
    } else {
      host.innerHTML = "";
    }
    updateRunButtons();
    scheduleEstimate();
  });

  if (state.alsoCompressInMerge && state.pdfOp === "merge_pdf") {
    const host = $("merge-compress-controls");
    host.classList.remove("hidden");
    mountCompressControls(host);
  }

  document.querySelectorAll("[data-split-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.splitMode = btn.dataset.splitMode;
      syncSplit();
    });
  });

  const rangesEl = $("split-ranges-input");
  rangesEl.value = state.splitRanges;
  rangesEl.addEventListener("input", (e) => {
    state.splitRanges = e.target.value;
  });

  syncOp();
  syncSplit();
}

function initSecurityPanel() {
  const syncSecOp = () => {
    document.querySelectorAll("[data-sec-op]").forEach((b) => {
      b.classList.toggle("active", b.dataset.secOp === state.secOp);
    });
    $("sec-lock-only-opts").classList.toggle("hidden", state.secOp !== "lock");
    updateRunButtons();
  };

  const syncMethodCards = () => {
    document.querySelectorAll(".radio-card").forEach((card) => {
      const val = card.dataset.lockCard;
      const active = val === state.lockMethod;
      card.classList.toggle("active", active);
      card.querySelector("input").checked = active;
    });
    $("sec-pdf-perms").classList.toggle("hidden", state.lockMethod !== "auto");
  };

  document.querySelectorAll("[data-sec-op]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.secOp = btn.dataset.secOp;
      syncSecOp();
    });
  });

  $("sec-toggle-eye").addEventListener("click", () => {
    const pwdEl = $("sec-password");
    const confEl = $("sec-password-confirm");
    const nextType = pwdEl.type === "password" ? "text" : "password";
    pwdEl.type = nextType;
    confEl.type = nextType;
  });

  $("sec-password").addEventListener("input", (e) => {
    const res = evaluatePasswordStrength(e.target.value);
    $("sec-strength-label").textContent = res.label;
    $("sec-strength-hint").textContent = res.hint;
    $("sec-strength-bars").setAttribute("data-level", String(res.level));
  });

  document.querySelectorAll('input[name="sec-lock-method"]').forEach((radio) => {
    radio.addEventListener("change", (e) => {
      state.lockMethod = e.target.value;
      syncMethodCards();
    });
  });

  const pPrint = $("sec-allow-print");
  const pCopy = $("sec-allow-copy");
  const pMod = $("sec-allow-modify");
  pPrint.checked = state.pdfAllowPrint;
  pCopy.checked = state.pdfAllowCopy;
  pMod.checked = state.pdfAllowModify;
  pPrint.addEventListener("change", (e) => { state.pdfAllowPrint = e.target.checked; });
  pCopy.addEventListener("change", (e) => { state.pdfAllowCopy = e.target.checked; });
  pMod.addEventListener("change", (e) => { state.pdfAllowModify = e.target.checked; });

  syncSecOp();
  syncMethodCards();
}

function evaluatePasswordStrength(pwd) {
  if (!pwd) return { level: 0, label: "Enter password", hint: "Use 12+ chars with uppercase, numbers, and symbols." };
  let score = 0;
  if (pwd.length >= 8) score += 1;
  if (pwd.length >= 12) score += 1;
  if (/[A-Z]/.test(pwd) && /[a-z]/.test(pwd)) score += 1;
  if (/\d/.test(pwd) && /[^A-Za-z0-9]/.test(pwd)) score += 1;
  if (pwd.length < 6) score = 1;
  const levels = [
    { label: "Enter password", hint: "Use 12+ chars with uppercase, numbers, and symbols." },
    { label: "Weak", hint: "Short or simple passwords can be guessed—add length and symbols." },
    { label: "Fair", hint: "Decent start—reaching 12+ characters makes brute-forcing impractical." },
    { label: "Strong", hint: "Great complexity for offline AES-256 protection." },
    { label: "Top-Notch", hint: "Excellent! Resistant to offline cracking in any language." },
  ];
  return { level: score, ...levels[score] };
}

// =========================================================================
// Estimation, Staging & Compact Queue/Results Rendering
// =========================================================================

function needsEstimate() {
  if (!state.files.length) return false;
  if (state.mode === "compress") return true;
  if (state.mode === "convert" && state.convertFormat === "pdf" && state.alsoCompressInConvert) return true;
  if (state.mode === "pdf_tools" && state.pdfOp === "merge_pdf" && state.alsoCompressInMerge) return true;
  return false;
}

function syncInstantEstimatePreview() {
  if (!needsEstimate()) return;
  const banner = $("estimate-banner");
  const pill = $("estimate-feasibility-pill");
  const origEl = $("estimate-orig-total");
  const rangeEl = $("estimate-range-total");
  const hintEl = $("estimate-summary-hint");
  const actionEl = $("estimate-raster-action");
  if (!banner || !pill) return;

  banner.classList.remove("hidden");
  const totalOrig = state.files.reduce((acc, f) => acc + f.size_bytes, 0);
  if (origEl) origEl.textContent = formatBytes(totalOrig);

  if (state.compKind === "target") {
    const allUnder = state.scope === "total_batch"
      ? totalOrig <= state.targetBytes
      : state.files.every((f) => f.size_bytes <= state.targetBytes);

    if (allUnder) {
      pill.className = "feas-pill feas-already_under_target";
      pill.textContent = "Already under target";
      if (rangeEl) rangeEl.textContent = formatBytes(totalOrig);
      if (hintEl) hintEl.textContent = "All files already fit within your target size.";
      if (actionEl) {
        actionEl.classList.add("hidden");
        actionEl.innerHTML = "";
      }
    } else {
      pill.className = "feas-pill feas-achievable";
      pill.textContent = "Will compress";
      if (rangeEl) rangeEl.textContent = `≤ ${formatBytes(state.targetBytes)}`;
      if (hintEl) hintEl.textContent = `Targeting ${formatBytes(state.targetBytes)} across ${state.files.length} file${state.files.length === 1 ? "" : "s"}…`;
      if (actionEl) {
        actionEl.classList.add("hidden");
        actionEl.innerHTML = "";
      }
    }
  } else {
    pill.className = "feas-pill feas-achievable";
    pill.textContent = "Will compress";
  }
}

function scheduleEstimate(delayMs = 100) {
  clearTimeout(state.estimateTimer);
  if (!needsEstimate()) {
    if (state.estimateController) {
      state.estimateController.abort();
      state.estimateController = null;
    }
    state.estimates.clear();
    state.estimateSummary = null;
    $("estimate-banner").classList.add("hidden");
    renderQueue();
    updateRunButtons();
    return;
  }
  syncInstantEstimatePreview();
  state.estimateTimer = setTimeout(runEstimate, delayMs);
}

async function runEstimate() {
  if (!state.batchId || !state.files.length) return;
  if (state.estimateController) {
    state.estimateController.abort();
  }
  const controller = new AbortController();
  state.estimateController = controller;

  const combinedPdf =
    (state.mode === "convert" &&
      state.convertFormat === "pdf" &&
      state.combineImagesPdf &&
      state.files.every((f) => IMAGE_EXTS.has(f.extension)) &&
      state.files.length > 1) ||
    (state.mode === "pdf_tools" && state.pdfOp === "merge_pdf" && state.alsoCompressInMerge);

  const payload = {
    batch_id: state.batchId,
    file_ids: state.files.map((f) => f.file_id),
    preset: state.compKind === "preset" ? state.preset : null,
    target_bytes: state.compKind === "target" ? state.targetBytes : null,
    scope: state.mode === "compress" ? state.scope : "each_file",
    preserve_crisp_text: state.preserveCrispText,
    convert_to_pdf: state.mode === "convert" && state.convertFormat === "pdf",
    combined_pdf: combinedPdf,
    allow_image_format_fallback: state.allowPngFallback,
  };
  try {
    const res = await fetch("/api/estimate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    if (!res.ok) return;
    const data = await res.json();
    if (controller.signal.aborted) return;
    state.estimates = new Map(data.items.map((it) => [it.file_id, it]));
    state.estimateSummary = data;
    renderEstimateBanner();
    renderQueue();
    updateRunButtons();
  } catch {
    // Silent on transient abort
  }
}

function feasibilityLabel(status, data = null) {
  if (status === "below_floor" && data && state.preserveCrispText && state.files.some((f) => f.extension === "pdf")) {
    return `Best with crisp text: ${formatBytes(data.total_estimated_min_bytes)}`;
  }
  const labels = {
    already_under_target: "Already under target",
    achievable: "Will compress",
    tight_quality_tradeoff: "Will compress (tight)",
    below_floor: "Below floor",
  };
  return labels[status] || status;
}

function renderEstimateBanner() {
  const banner = $("estimate-banner");
  const data = state.estimateSummary;
  if (!data) {
    banner.classList.add("hidden");
    return;
  }
  banner.classList.remove("hidden");
  const pill = $("estimate-feasibility-pill");
  pill.className = `feas-pill feas-${data.overall_feasibility}`;
  pill.textContent = feasibilityLabel(data.overall_feasibility, data);
  $("estimate-orig-total").textContent = formatBytes(data.total_original_bytes);
  const low = formatBytes(data.total_estimated_min_bytes);
  const rec = formatBytes(data.total_estimated_recommended_bytes);
  $("estimate-range-total").textContent = low === rec ? rec : `${low} – ${rec}`;
  $("estimate-summary-hint").textContent = data.summary_hint;

  const actionEl = $("estimate-raster-action");
  if (actionEl) {
    actionEl.innerHTML = "";
    const showAgg =
      data.overall_feasibility === "below_floor" &&
      state.mode === "compress" &&
      state.compKind === "target" &&
      state.preserveCrispText &&
      state.files.some((f) => f.extension === "pdf");
    actionEl.classList.toggle("hidden", !showAgg);
    if (showAgg) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "aggressive-btn";
      btn.textContent = "Compress aggressively (rasterize pages)";
      btn.addEventListener("click", () => {
        state.preserveCrispText = false;
        const crispChk = $("preserve-crisp-text");
        if (crispChk) crispChk.checked = false;
        scheduleEstimate(0);
        startBatchJob();
      });
      actionEl.appendChild(btn);
    }
  }
}

function pulseQueueFeedback() {
  const badge = $("queue-count-badge");
  if (badge) {
    badge.classList.remove("pulse-badge");
    void badge.offsetWidth;
    badge.classList.add("pulse-badge");
  }
  const qHeader = $("queue-header");
  if (qHeader) {
    const rect = qHeader.getBoundingClientRect();
    if (rect.top > window.innerHeight - 40) {
      qHeader.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }
}

async function stageFiles(fileList, forcedConvertTarget = null) {
  const filesArr = Array.from(fileList || []);
  if (!filesArr.length) return;
  const form = new FormData();
  for (const f of filesArr) {
    form.append("files", f);
  }
  if (state.batchId) {
    form.append("batch_id", state.batchId);
  }
  try {
    const res = await fetch("/api/stage", { method: "POST", body: form });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || "Failed to stage files");
    }
    const data = await res.json();
    state.batchId = data.batch_id;
    state.files = data.files;
    if (forcedConvertTarget) {
      const { allowed, reasons } = getConvertCompatibility(state.files);
      if (allowed.has(forcedConvertTarget)) {
        state.convertFormat = forcedConvertTarget;
      } else {
        toast(reasons.get(forcedConvertTarget) || `Cannot convert staged file(s) to ${forcedConvertTarget.toUpperCase()}`, true);
      }
    }
    autoSelectSmartDefaults();
    renderAll();
    pulseQueueFeedback();
    scheduleEstimate();
    refreshHealth();
    toast(`Staged ${filesArr.length} file${filesArr.length > 1 ? "s" : ""} locally`);
  } catch (err) {
    toast(err.message, true);
  }
}

function autoSelectSmartDefaults() {
  if (!state.files.length) return;
  const { allowed } = getConvertCompatibility(state.files);
  if (allowed.size > 0 && !allowed.has(state.convertFormat)) {
    state.convertFormat = allowed.has("pdf") ? "pdf" : Array.from(allowed)[0];
  }
  state.secOp = state.files.some((f) => f.is_encrypted) ? "unlock" : "lock";
  if (state.mode === "security") {
    mountActivePanel();
  }
}

function renderQueue() {
  const list = $("queue-list");
  list.innerHTML = "";
  const hasFiles = state.files.length > 0;
  $("empty-queue-hint").classList.toggle("hidden", hasFiles);
  $("add-more-btn").classList.toggle("hidden", !hasFiles);
  $("clear-queue-btn").classList.toggle("hidden", !hasFiles);
  $("queue-count-badge").textContent = `${state.files.length} file${state.files.length === 1 ? "" : "s"}`;
  const totalBytes = state.files.reduce((acc, f) => acc + f.size_bytes, 0);
  $("queue-bytes-badge").textContent = hasFiles ? formatBytes(totalBytes) : "";

  if (state.mode !== "convert") updateCompactDropzone();

  const allowReorder =
    (state.mode === "pdf_tools" && state.pdfOp === "merge_pdf") ||
    (state.mode === "convert" && state.convertFormat === "pdf" && state.combineImagesPdf);

  state.files.forEach((f, idx) => {
    const card = document.createElement("div");
    card.className = "file-card queue-row";

    const main = document.createElement("div");
    main.className = "row-main";

    const ident = document.createElement("div");
    ident.className = "file-identity";

    const badge = document.createElement("div");
    badge.className = `type-badge kind-${f.kind}`;
    badge.textContent = (f.extension || "FILE").toUpperCase().slice(0, 4);

    const info = document.createElement("div");
    info.className = "row-info";

    const nameEl = document.createElement("span");
    nameEl.className = "file-name";
    nameEl.title = f.filename;
    nameEl.textContent = truncateMiddle(f.filename, 36);

    const sub = document.createElement("span");
    sub.className = "file-sub mono-num";
    const parts = [formatBytes(f.size_bytes)];
    if (f.width && f.height) parts.push(`${f.width}×${f.height}`);
    if (f.page_count) parts.push(`${f.page_count}p`);
    if (f.zip_entries && f.zip_entries.length) parts.push(`${f.zip_entries.length} entries`);
    sub.textContent = parts.join(" · ");

    info.append(nameEl, sub);

    if (f.is_encrypted) {
      const lockBadge = document.createElement("span");
      lockBadge.className = "lock-pill";
      lockBadge.textContent = "Locked";
      info.appendChild(lockBadge);
    }

    const est = state.estimates.get(f.file_id);
    if (est) {
      const pill = document.createElement("span");
      pill.className = `feas-pill feas-${est.feasibility}`;
      pill.title = est.strategy_hint;
      pill.textContent = `~${formatBytes(est.estimated_recommended_bytes)}`;
      info.appendChild(pill);
    }

    ident.append(badge, info);

    const ctrls = document.createElement("div");
    ctrls.className = "row-actions";
    if (allowReorder && state.files.length > 1) {
      const up = document.createElement("button");
      up.type = "button";
      up.className = "mini-btn";
      up.textContent = "↑";
      up.title = "Move up";
      up.disabled = idx === 0;
      up.addEventListener("click", () => {
        [state.files[idx - 1], state.files[idx]] = [state.files[idx], state.files[idx - 1]];
        renderQueue();
      });

      const down = document.createElement("button");
      down.type = "button";
      down.className = "mini-btn";
      down.textContent = "↓";
      down.title = "Move down";
      down.disabled = idx === state.files.length - 1;
      down.addEventListener("click", () => {
        [state.files[idx + 1], state.files[idx]] = [state.files[idx], state.files[idx + 1]];
        renderQueue();
      });
      ctrls.append(up, down);
    }

    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "mini-btn";
    rm.textContent = "✕";
    rm.title = "Remove from queue";
    rm.addEventListener("click", async () => {
      if (state.batchId) {
        await fetch(`/api/stage/${state.batchId}/files/${f.file_id}`, { method: "DELETE" }).catch(() => {});
      }
      state.files = state.files.filter((item) => item.file_id !== f.file_id);
      renderAll();
      scheduleEstimate();
    });
    ctrls.appendChild(rm);

    main.append(ident, ctrls);
    card.appendChild(main);

    if (f.metadata_note) {
      const warn = document.createElement("div");
      warn.className = "warning-line";
      warn.textContent = f.metadata_note;
      card.appendChild(warn);
    }

    if (f.zip_entries && f.zip_entries.length && state.mode === "archive" && state.archiveOp === "unzip") {
      const tree = document.createElement("div");
      tree.className = "zip-tree";
      tree.textContent =
        f.zip_entries
          .slice(0, 20)
          .map((e) => `${e.name} (${formatBytes(e.uncompressed_size)})`)
          .join("\n") + (f.zip_entries.length > 20 ? `\n... +${f.zip_entries.length - 20} more` : "");
      card.appendChild(tree);
    }

    list.appendChild(card);
  });
}

function getRunLabel() {
  if (!state.files.length) return "Add files to start";
  if (state.mode === "convert") {
    const { allowed } = getConvertCompatibility(state.files);
    if (!allowed.has(state.convertFormat)) return "Incompatible target format";
    return `Convert to ${state.convertFormat.toUpperCase()}${state.alsoCompressInConvert && state.convertFormat === "pdf" ? " + Compress" : ""}`;
  }
  if (state.mode === "compress") {
    return state.compKind === "target" ? `Compress to ${formatBytes(state.targetBytes)}` : `Compress (${state.preset})`;
  }
  if (state.mode === "archive") {
    return state.archiveOp === "zip" ? "Create ZIP Archive" : "Extract ZIP Files";
  }
  if (state.mode === "security") {
    return state.secOp === "lock" ? "Lock Files with AES-256" : "Unlock Protected Files";
  }
  return state.pdfOp === "merge_pdf" ? "Merge PDFs" : "Split PDF";
}

function updateRunButtons() {
  let valid = state.files.length > 0 && !state.activeJobId;
  if (valid && state.mode === "convert") {
    const { allowed } = getConvertCompatibility(state.files);
    if (!allowed.has(state.convertFormat)) valid = false;
  }
  const label = state.activeJobId ? "Processing…" : getRunLabel();
  $("run-batch-btn").disabled = !valid;
  $("mobile-run-btn").disabled = !valid;
  $("run-batch-label").textContent = label;
  $("mobile-run-btn").textContent = state.activeJobId ? "Working…" : "Run";
  $("mobile-bar-status").textContent = `${state.files.length} file${state.files.length === 1 ? "" : "s"} staged`;
  $("mobile-bar-est").textContent = state.estimateSummary
    ? `Est. ${formatBytes(state.estimateSummary.total_estimated_recommended_bytes)}`
    : "100% offline engine";
}

function renderResults() {
  const section = $("results-section");
  const job = state.resultsJob;
  if (!job) {
    section.classList.add("hidden");
    return;
  }
  section.classList.remove("hidden");

  const readyItems = job.items.filter((i) => i.status === "completed" && i.output_file_id);
  const failedCount = job.items.filter((i) => i.status === "failed").length;
  const readyCount = readyItems.length;

  const pill = $("job-summary-pill");
  const failedPill = $("job-failed-pill");
  if (job.status === "running" || job.status === "queued") {
    pill.textContent = `${job.progress}% running…`;
    failedPill.classList.add("hidden");
  } else if (job.saved_percent > 0 && failedCount === 0) {
    pill.textContent = `${formatBytes(job.total_original_bytes)} → ${formatBytes(job.total_output_bytes)} (-${job.saved_percent}%)`;
    failedPill.classList.add("hidden");
  } else {
    pill.textContent = `${readyCount}/${job.items.length} ready`;
    failedPill.classList.toggle("hidden", failedCount === 0);
    if (failedCount > 0) failedPill.textContent = `${failedCount} failed`;
  }

  const dlAll = $("download-all-link");
  const dlLabel = $("download-all-label");
  if (job.download_all_ready && (job.status === "completed" || job.status === "partial") && readyCount > 0) {
    dlAll.href = `/api/jobs/${job.job_id}/download-all`;
    dlLabel.textContent = failedCount > 0 ? `Download ${readyCount} Ready (.zip)` : "Download All (.zip)";
    dlAll.classList.remove("hidden");
  } else {
    dlAll.classList.add("hidden");
  }

  const list = $("results-list");
  list.innerHTML = "";
  job.items.forEach((it) => {
    const card = document.createElement("div");
    card.className = "file-card queue-row";

    const main = document.createElement("div");
    main.className = "row-main";

    const ident = document.createElement("div");
    ident.className = "file-identity";

    const outName = it.output_filename || it.source_filename;
    const ext = outName.includes(".") ? outName.split(".").pop().toUpperCase().slice(0, 4) : "OUT";
    const badge = document.createElement("div");
    badge.className = `type-badge${ext === "PDF" ? " kind-pdf" : (ext === "ZIP" || ext === "LFSE" ? " kind-vault" : "")}`;
    badge.textContent = ext;

    const info = document.createElement("div");
    info.className = "row-info";

    const title = document.createElement("span");
    title.className = "file-name";
    title.title = outName;
    title.textContent = truncateMiddle(outName, 34);

    const sub = document.createElement("span");
    sub.className = "file-sub mono-num";
    if (it.status === "completed") {
      const pct = it.saved_percent > 0 ? ` (-${it.saved_percent}%)` : "";
      sub.textContent = `${formatBytes(it.original_bytes)} → ${formatBytes(it.output_bytes)}${pct}`;
    } else {
      sub.textContent = it.status;
    }

    info.append(title, sub);
    ident.append(badge, info);

    const actions = document.createElement("div");
    actions.className = "row-actions";
    if (it.status === "completed" && it.output_file_id) {
      const dl = document.createElement("a");
      dl.className = "primary-btn-sm";
      dl.href = `/api/jobs/${job.job_id}/download/${it.output_file_id}`;
      dl.download = it.output_filename || "output";
      dl.textContent = "Save";
      actions.appendChild(dl);
    }

    main.append(ident, actions);
    card.appendChild(main);

    if (it.status === "running" || it.status === "queued") {
      const track = document.createElement("div");
      track.className = "progress-track";
      const fill = document.createElement("div");
      fill.className = "progress-fill";
      fill.style.transform = `scaleX(${Math.max(0.05, it.progress / 100)})`;
      track.appendChild(fill);
      card.appendChild(track);
    }

    if (it.details && it.details.can_rasterize_aggressively && it.status === "completed") {
      const floorBox = document.createElement("div");
      floorBox.className = "crisp-floor-box";
      const msg = document.createElement("span");
      msg.className = "crisp-floor-text";
      msg.textContent = `Best with crisp text: ${formatBytes(it.output_bytes)}`;
      const aggBtn = document.createElement("button");
      aggBtn.type = "button";
      aggBtn.className = "aggressive-btn";
      aggBtn.textContent = "Compress aggressively (rasterize pages)";
      aggBtn.addEventListener("click", () => runAggressiveRasterize(job.job_id, it));
      floorBox.append(msg, aggBtn);
      card.appendChild(floorBox);
    } else if (it.warnings && it.warnings.length) {
      for (const w of it.warnings) {
        const wEl = document.createElement("div");
        wEl.className = "warning-line";
        wEl.textContent = w;
        card.appendChild(wEl);
      }
    }
    if (it.error) {
      const eEl = document.createElement("div");
      eEl.className = "error-line";
      eEl.textContent = it.error;
      card.appendChild(eEl);
    }

    if (it.status === "completed" && it.output_file_id) {
      const chainBar = document.createElement("div");
      chainBar.className = "result-actions";
      const chainGroup = document.createElement("div");
      chainGroup.className = "chain-group";
      const lbl = document.createElement("span");
      lbl.className = "chain-label";
      lbl.textContent = "Send to:";
      chainGroup.appendChild(lbl);

      [
        ["Compress", "compress"],
        ["Convert", "convert"],
        ["Zip", "archive"],
        ["Lock", "security"],
      ].forEach(([text, destMode]) => {
        const cBtn = document.createElement("button");
        cBtn.type = "button";
        cBtn.className = "chain-btn";
        cBtn.textContent = text;
        cBtn.addEventListener("click", () => chainOutputToMode(job.job_id, it.output_file_id, destMode));
        chainGroup.appendChild(cBtn);
      });
      chainBar.appendChild(chainGroup);
      card.appendChild(chainBar);
    }

    list.appendChild(card);
  });
}

async function chainOutputToMode(jobId, fileId, destMode) {
  try {
    const res = await fetch("/api/stage/from-output", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: jobId, file_id: fileId }),
    });
    if (!res.ok) throw new Error("Could not promote output to staging");
    const data = await res.json();
    state.batchId = data.batch_id;
    state.files = data.files;
    autoSelectSmartDefaults();
    switchMode(destMode);
    pulseQueueFeedback();
    toast(`Loaded output into ${destMode} queue`);
  } catch (err) {
    toast(err.message, true);
  }
}

async function dispatchBatchJob(payload) {
  try {
    const res = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || "Job failed to start");
    }
    const job = await res.json();
    state.activeJobId = job.job_id;
    state.resultsJob = job;
    updateRunButtons();
    renderResults();
    pollJob(job.job_id);
  } catch (err) {
    toast(err.message, true);
  }
}

async function runAggressiveRasterize(jobId, item) {
  if (state.activeJobId) return;
  const requestedTarget = clampTargetBytes(item.details?.target_bytes_requested || state.targetBytes);
  state.preserveCrispText = false;
  state.targetBytes = requestedTarget;
  const crispChk = $("preserve-crisp-text");
  if (crispChk) crispChk.checked = false;

  let batchId = state.batchId;
  let fileIds = state.files.some((f) => f.file_id === item.source_file_id) ? [item.source_file_id] : null;
  if (!batchId || !fileIds) {
    try {
      const res = await fetch("/api/stage/from-output", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ job_id: jobId, file_id: item.output_file_id }),
      });
      if (!res.ok) throw new Error("Could not re-stage file for aggressive compression");
      const data = await res.json();
      state.batchId = data.batch_id;
      state.files = data.files;
      batchId = data.batch_id;
      fileIds = data.files.map((f) => f.file_id);
      renderAll();
    } catch (err) {
      toast(err.message, true);
      return;
    }
  }

  toast(`Rasterizing pages toward ${formatBytes(requestedTarget)}…`);
  await dispatchBatchJob({
    batch_id: batchId,
    mode: "compress",
    file_ids: fileIds,
    target_bytes: requestedTarget,
    scope: "each_file",
    preserve_crisp_text: false,
    allow_image_format_fallback: state.allowPngFallback,
  });
}

async function startBatchJob() {
  if (!state.batchId || !state.files.length || state.activeJobId) return;

  if (state.mode === "convert") {
    const { allowed, reasons } = getConvertCompatibility(state.files);
    if (!allowed.has(state.convertFormat)) {
      toast(reasons.get(state.convertFormat) || "Selected conversion is not valid for these files", true);
      return;
    }
  }

  let apiMode = state.mode;
  if (state.mode === "archive") apiMode = state.archiveOp;
  if (state.mode === "pdf_tools") apiMode = state.pdfOp;
  if (state.mode === "security") apiMode = state.secOp;

  let secPassword = null;
  if (state.mode === "security") {
    secPassword = $("sec-password")?.value || "";
    if (!secPassword) {
      toast("Enter a password first", true);
      $("sec-password")?.focus();
      return;
    }
    if (state.secOp === "lock") {
      const confirmPwd = $("sec-password-confirm")?.value || "";
      if (secPassword !== confirmPwd) {
        toast("Passwords do not match", true);
        $("sec-password-confirm")?.focus();
        return;
      }
    }
  }

  const useCompress =
    state.mode === "compress" ||
    (state.mode === "convert" && state.convertFormat === "pdf" && state.alsoCompressInConvert) ||
    (state.mode === "pdf_tools" && state.pdfOp === "merge_pdf" && state.alsoCompressInMerge);

  await dispatchBatchJob({
    batch_id: state.batchId,
    mode: apiMode,
    file_ids: state.files.map((f) => f.file_id),
    target_format: state.mode === "convert" ? state.convertFormat : null,
    page_size: state.pageSize,
    combine_images_to_pdf:
      state.mode === "convert" &&
      state.convertFormat === "pdf" &&
      state.combineImagesPdf &&
      state.files.every((f) => IMAGE_EXTS.has(f.extension)) &&
      state.files.length > 1,
    convert_quality: state.mode === "convert" && ["jpg", "webp"].includes(state.convertFormat) ? state.convertQuality : null,
    pdf_dpi: state.pdfDpi,
    preset: useCompress && state.compKind === "preset" ? state.preset : null,
    target_bytes: useCompress && state.compKind === "target" ? state.targetBytes : null,
    scope: state.mode === "compress" ? state.scope : "each_file",
    preserve_crisp_text: state.preserveCrispText,
    allow_image_format_fallback: state.allowPngFallback,
    zip_compression: state.zipCompression,
    archive_name: state.archiveName || "bundle.zip",
    split_mode: state.splitMode,
    split_ranges: state.splitRanges || null,
    password: secPassword,
    lock_method: state.lockMethod,
    pdf_allow_print: state.pdfAllowPrint,
    pdf_allow_copy: state.pdfAllowCopy,
    pdf_allow_modify: state.pdfAllowModify,
  });
}

function pollJob(jobId) {
  clearTimeout(state.pollTimer);
  state.pollTimer = setTimeout(async () => {
    try {
      const res = await fetch(`/api/jobs/${jobId}`);
      if (!res.ok) throw new Error("Lost job status");
      const job = await res.json();
      state.resultsJob = job;
      renderResults();
      if (job.status === "queued" || job.status === "running") {
        pollJob(jobId);
      } else {
        state.activeJobId = null;
        updateRunButtons();
        refreshHealth();
        if (job.status === "completed") toast("Batch completed locally");
        else if (job.status === "partial") toast("Batch finished with some item failures", true);
        else toast("Batch failed — check item details", true);
      }
    } catch (err) {
      state.activeJobId = null;
      updateRunButtons();
      toast(err.message, true);
    }
  }, 180);
}

function switchMode(mode) {
  state.mode = mode;
  clearDragState();
  document.querySelectorAll(".mode-tab").forEach((t) => {
    const active = t.dataset.mode === mode;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", active ? "true" : "false");
  });
  mountDropArea();
  mountActivePanel();
  renderAll();
  scheduleEstimate();
}

function renderAll() {
  if (state.mode === "convert") updateConvertVisuals();
  renderQueue();
  updateRunButtons();
}

function bindGlobalEvents() {
  $("theme-toggle").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    applyTheme(cur === "dark" ? "light" : "dark");
  });

  const openModal = () => {
    refreshHealth();
    $("privacy-modal").classList.remove("hidden");
    $("privacy-badge").setAttribute("aria-expanded", "true");
  };
  const closeModal = () => {
    $("privacy-modal").classList.add("hidden");
    $("privacy-badge").setAttribute("aria-expanded", "false");
  };
  $("privacy-badge").addEventListener("click", openModal);
  $("privacy-modal-close").addEventListener("click", closeModal);
  $("privacy-modal-done").addEventListener("click", closeModal);
  $("privacy-modal").addEventListener("click", (e) => {
    if (e.target === $("privacy-modal")) closeModal();
  });

  $("cleanup-storage-btn").addEventListener("click", async () => {
    const res = await fetch("/api/cleanup", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      $("modal-disk-usage").textContent = formatBytes(data.disk_usage_bytes);
      toast(`Cleared ${data.removed_entries} idle temp folder(s)`);
    }
  });

  document.querySelectorAll(".mode-tab").forEach((tab) => {
    tab.addEventListener("click", () => switchMode(tab.dataset.mode));
  });

  const fi = $("file-input");
  $("add-more-btn").addEventListener("click", () => fi.click());
  fi.addEventListener("change", () => {
    const picked = Array.from(fi.files || []);
    fi.value = "";
    if (picked.length) stageFiles(picked);
  });

  $("clear-queue-btn").addEventListener("click", async () => {
    if (state.batchId) {
      await fetch(`/api/stage/${state.batchId}`, { method: "DELETE" }).catch(() => {});
    }
    state.batchId = null;
    state.files = [];
    state.estimates.clear();
    state.estimateSummary = null;
    $("estimate-banner").classList.add("hidden");
    renderAll();
  });

  $("run-batch-btn").addEventListener("click", startBatchJob);
  $("mobile-run-btn").addEventListener("click", startBatchJob);
}

initTheme();
bindGlobalEvents();
mountDropArea();
mountActivePanel();
refreshHealth();
renderAll();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
