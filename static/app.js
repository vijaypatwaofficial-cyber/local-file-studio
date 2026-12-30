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
  pdfOp: "merge_pdf", // merge_pdf | split_pdf
  splitMode: "burst", // burst | ranges
  secOp: "lock", // lock | unlock
  isDraggingOverWheel: false,
  dragTargetHints: null,
  estimateTimer: null,
  pollTimer: null,
};

const MIME_TO_TARGETS = {
  "image/": ["pdf", "jpg", "png", "webp"],
  "application/pdf": ["png", "jpg", "webp"],
  "application/vnd.openxmlformats-officedocument.presentationml.presentation": ["pdf"],
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ["pdf", "md"],
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ["pdf"],
  "text/markdown": ["pdf"],
  "text/html": ["pdf", "md", "docx"],
  "text/plain": ["pdf", "md", "docx"],
  "text/csv": ["pdf", "xlsx"],
  "application/zip": ["zip"],
  "application/x-zip-compressed": ["zip"],
};

const IMAGE_EXTS = new Set(["jpg", "jpeg", "png", "webp", "bmp", "tiff", "tif"]);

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
  setTimeout(() => el.remove(), 3800);
}

// Theme management
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("lfs-theme", theme);
  $("theme-icon-sun").classList.toggle("hidden", theme === "light");
  $("theme-icon-moon").classList.toggle("hidden", theme === "dark");
  $("meta-theme-color").setAttribute("content", theme === "dark" ? "#090d16" : "#f3f6fb");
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

function needsEstimate() {
  if (!state.files.length) return false;
  if (state.mode === "compress") return true;
  if (state.mode === "convert" && state.convertFormat === "pdf" && state.alsoCompressInConvert) return true;
  if (state.mode === "pdf_tools" && state.pdfOp === "merge_pdf" && state.alsoCompressInMerge) return true;
  return false;
}

function scheduleEstimate() {
  clearTimeout(state.estimateTimer);
  if (!needsEstimate()) {
    state.estimates.clear();
    state.estimateSummary = null;
    $("estimate-banner").classList.add("hidden");
    renderQueue();
    updateRunButtons();
    return;
  }
  $("estimate-banner").classList.remove("hidden");
  $("estimate-feasibility-pill").textContent = "Calculating…";
  state.estimateTimer = setTimeout(runEstimate, 160);
}

async function runEstimate() {
  if (!state.batchId || !state.files.length) return;
  const combinedPdf =
    (state.mode === "convert" && state.convertFormat === "pdf" && state.combineImagesPdf && state.files.every((f) => IMAGE_EXTS.has(f.extension)) && state.files.length > 1) ||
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
    });
    if (!res.ok) return;
    const data = await res.json();
    state.estimates = new Map(data.items.map((it) => [it.file_id, it]));
    state.estimateSummary = data;
    renderEstimateBanner();
    renderQueue();
    updateRunButtons();
  } catch {
    // Keep silent on transient abort
  }
}

function feasibilityLabel(status) {
  const labels = {
    already_under_target: "Already under target",
    achievable: "Achievable",
    tight_quality_tradeoff: "Tight tradeoff",
    below_floor: "Floor notice",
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
  pill.textContent = feasibilityLabel(data.overall_feasibility);
  $("estimate-orig-total").textContent = formatBytes(data.total_original_bytes);
  const low = formatBytes(data.total_estimated_min_bytes);
  const rec = formatBytes(data.total_estimated_recommended_bytes);
  $("estimate-range-total").textContent = low === rec ? rec : `${low} – ${rec}`;
  $("estimate-summary-hint").textContent = data.summary_hint;
}

async function stageFiles(fileList) {
  if (!fileList || !fileList.length) return;
  const form = new FormData();
  for (const f of fileList) {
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
    autoSelectSmartDefaults();
    renderAll();
    scheduleEstimate();
    refreshHealth();
    toast(`Staged ${fileList.length} file${fileList.length > 1 ? "s" : ""} locally`);
  } catch (err) {
    toast(err.message, true);
  }
}

function autoSelectSmartDefaults() {
  if (!state.files.length) return;
  const allTargets = getCompatibleConvertFormats();
  if (allTargets.length && !allTargets.includes(state.convertFormat)) {
    state.convertFormat = allTargets[0];
  }
  // Sync target slider scale roughly to max queued file
  const maxMb = Math.max(1, Math.ceil(Math.max(...state.files.map((f) => f.size_bytes)) / (1024 * 1024)));
  const slider = $("target-size-slider");
  if (state.targetUnit === "mb") {
    slider.max = String(Math.max(50, maxMb));
  }
  if (state.files.some((f) => f.is_encrypted)) {
    setSecurityOp("unlock");
  } else {
    setSecurityOp("lock");
  }
}

function getCompatibleConvertFormats() {
  if (!state.files.length) {
    return ["pdf", "jpg", "png", "webp", "docx", "txt", "md", "html", "xlsx", "csv"];
  }
  const sets = state.files.map((f) => new Set(f.supported_targets || []));
  const union = new Set();
  for (const s of sets) {
    for (const t of s) union.add(t);
  }
  return Array.from(union);
}

function updateConvertTargetChips() {
  const compatible = new Set(getCompatibleConvertFormats());
  const allBtns = $("convert-format-grid").querySelectorAll(".target-chip");
  allBtns.forEach((btn) => {
    const fmt = btn.dataset.fmt;
    const enabled = !state.files.length || compatible.has(fmt);
    btn.disabled = !enabled;
    btn.classList.toggle("active", fmt === state.convertFormat && enabled);
  });

  const hasImages = state.files.some((f) => IMAGE_EXTS.has(f.extension));
  $("image-pdf-options").classList.toggle("hidden", !(state.convertFormat === "pdf" && hasImages && state.files.length > 1));
  $("onepass-compress-box").classList.toggle("hidden", state.convertFormat !== "pdf");

  const imgOnly = state.files.length > 0 && state.files.every((f) => IMAGE_EXTS.has(f.extension));
  $("convert-compat-note").textContent = imgOnly && state.convertFormat === "pdf"
    ? "Images can combine into 1 PDF"
    : "Select output format";
}

function moveCompressControlsHost() {
  const shared = $("compress-shared-controls");
  const convertHost = $("convert-compress-controls");
  const mergeHost = $("merge-compress-controls");
  const compressHome = $("panel-compress");

  const inConvert = state.mode === "convert" && state.convertFormat === "pdf" && state.alsoCompressInConvert;
  const inMerge = state.mode === "pdf_tools" && state.pdfOp === "merge_pdf" && state.alsoCompressInMerge;

  convertHost.classList.toggle("hidden", !inConvert);
  mergeHost.classList.toggle("hidden", !inMerge);
  $("scope-toggle-box").classList.toggle("hidden", state.mode !== "compress");
  $("png-fallback-row").classList.toggle("hidden", state.mode !== "compress");

  if (inConvert) {
    convertHost.append(shared);
  } else if (inMerge) {
    mergeHost.append(shared);
  } else {
    compressHome.append(shared);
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

  const allowReorder = (state.mode === "pdf_tools" && state.pdfOp === "merge_pdf") ||
    (state.mode === "convert" && state.convertFormat === "pdf" && state.combineImagesPdf);

  state.files.forEach((f, idx) => {
    const card = document.createElement("div");
    card.className = "file-card";

    const top = document.createElement("div");
    top.className = "file-card-top";

    const ident = document.createElement("div");
    ident.className = "file-identity";

    const badge = document.createElement("div");
    badge.className = `type-badge kind-${f.kind}`;
    badge.textContent = (f.extension || "FILE").toUpperCase().slice(0, 4);

    const meta = document.createElement("div");
    meta.className = "file-meta";
    const nameEl = document.createElement("div");
    nameEl.className = "file-name";
    nameEl.textContent = f.filename;

    const sub = document.createElement("div");
    sub.className = "file-sub";
    const parts = [formatBytes(f.size_bytes)];
    if (f.width && f.height) parts.push(`${f.width}×${f.height}`);
    if (f.page_count) parts.push(`${f.page_count} page${f.page_count > 1 ? "s" : ""}`);
    if (f.zip_entries && f.zip_entries.length) parts.push(`${f.zip_entries.length} entries inside`);
    sub.textContent = parts.join(" · ");

    meta.append(nameEl, sub);
    if (f.is_encrypted) {
      const lockBadge = document.createElement("span");
      lockBadge.className = "lock-pill";
      lockBadge.textContent = "Locked";
      meta.appendChild(lockBadge);
    }
    ident.append(badge, meta);

    const ctrls = document.createElement("div");
    ctrls.className = "card-controls";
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

    top.append(ident, ctrls);
    card.appendChild(top);

    if (f.metadata_note) {
      const warn = document.createElement("div");
      warn.className = "warning-line";
      warn.textContent = f.metadata_note;
      card.appendChild(warn);
    }

    if (f.zip_entries && f.zip_entries.length && state.mode === "archive" && state.archiveOp === "unzip") {
      const tree = document.createElement("div");
      tree.className = "zip-tree";
      tree.textContent = f.zip_entries
        .slice(0, 25)
        .map((e) => `${e.name} (${formatBytes(e.uncompressed_size)})`)
        .join("\n") + (f.zip_entries.length > 25 ? `\n... +${f.zip_entries.length - 25} more` : "");
      card.appendChild(tree);
    }

    const est = state.estimates.get(f.file_id);
    if (est) {
      const estRow = document.createElement("div");
      estRow.className = "card-estimate";
      const left = document.createElement("span");
      const targetTxt = est.allocated_target_bytes ? ` · Target ${formatBytes(est.allocated_target_bytes)}` : "";
      left.innerHTML = `Est. <strong class="mono-num">${formatBytes(est.estimated_min_bytes)} – ${formatBytes(est.estimated_recommended_bytes)}</strong>${targetTxt}`;
      const pill = document.createElement("span");
      pill.className = `feas-pill feas-${est.feasibility}`;
      pill.textContent = feasibilityLabel(est.feasibility);
      estRow.append(left, pill);
      card.appendChild(estRow);

      const hint = document.createElement("div");
      hint.className = "panel-note";
      hint.textContent = est.strategy_hint;
      card.appendChild(hint);
    }

    list.appendChild(card);
  });
}

function getRunLabel() {
  if (!state.files.length) return "Add files to start";
  if (state.mode === "convert") {
    return `Convert to ${state.convertFormat.toUpperCase()}${state.alsoCompressInConvert && state.convertFormat === "pdf" ? " + Compress" : ""}`;
  }
  if (state.mode === "compress") {
    if (state.compKind === "target") {
      return `Compress to ${formatBytes(state.targetBytes)}`;
    }
    return `Compress (${state.preset})`;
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
  const ready = state.files.length > 0 && !state.activeJobId;
  const label = state.activeJobId ? "Processing…" : getRunLabel();
  $("run-batch-btn").disabled = !ready;
  $("mobile-run-btn").disabled = !ready;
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

  const pill = $("job-summary-pill");
  if (job.status === "running" || job.status === "queued") {
    pill.textContent = `${job.progress}% running…`;
  } else if (job.saved_percent > 0) {
    pill.textContent = `${formatBytes(job.total_original_bytes)} → ${formatBytes(job.total_output_bytes)} (-${job.saved_percent}%)`;
  } else {
    pill.textContent = `${job.items.filter((i) => i.status === "completed").length}/${job.items.length} ready`;
  }

  const dlAll = $("download-all-link");
  if (job.download_all_ready && (job.status === "completed" || job.status === "partial")) {
    dlAll.href = `/api/jobs/${job.job_id}/download-all`;
    dlAll.classList.remove("hidden");
  } else {
    dlAll.classList.add("hidden");
  }

  const list = $("results-list");
  list.innerHTML = "";
  job.items.forEach((it) => {
    const card = document.createElement("div");
    card.className = "file-card";

    const top = document.createElement("div");
    top.className = "file-card-top";
    const meta = document.createElement("div");
    meta.className = "file-meta";
    const title = document.createElement("div");
    title.className = "file-name";
    title.textContent = it.output_filename || it.source_filename;
    const sub = document.createElement("div");
    sub.className = "file-sub";
    if (it.status === "completed") {
      const pct = it.saved_percent > 0 ? ` (-${it.saved_percent}%)` : "";
      sub.innerHTML = `<span class="mono-num">${formatBytes(it.original_bytes)} → <strong>${formatBytes(it.output_bytes)}</strong>${pct}</span>`;
    } else {
      sub.textContent = `Status: ${it.status}`;
    }
    meta.append(title, sub);
    top.appendChild(meta);
    card.appendChild(top);

    const track = document.createElement("div");
    track.className = "progress-track";
    const fill = document.createElement("div");
    fill.className = "progress-fill";
    fill.style.width = `${it.progress}%`;
    track.appendChild(fill);
    card.appendChild(track);

    if (it.warnings && it.warnings.length) {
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
      const actions = document.createElement("div");
      actions.className = "result-actions";

      const dl = document.createElement("a");
      dl.className = "primary-btn-sm";
      dl.href = `/api/jobs/${job.job_id}/download/${it.output_file_id}`;
      dl.download = it.output_filename || "output";
      dl.textContent = "Save File";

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

      actions.append(dl, chainGroup);
      card.appendChild(actions);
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
    switchMode(destMode);
    autoSelectSmartDefaults();
    renderAll();
    scheduleEstimate();
    toast(`Loaded output into ${destMode} queue`);
  } catch (err) {
    toast(err.message, true);
  }
}

async function startBatchJob() {
  if (!state.batchId || !state.files.length || state.activeJobId) return;

  let apiMode = state.mode;
  if (state.mode === "archive") apiMode = state.archiveOp;
  if (state.mode === "pdf_tools") apiMode = state.pdfOp;
  if (state.mode === "security") apiMode = state.secOp;

  let secPassword = null;
  if (state.mode === "security") {
    secPassword = $("sec-password").value;
    if (!secPassword) {
      toast("Enter a password first", true);
      $("sec-password").focus();
      return;
    }
    if (state.secOp === "lock") {
      const confirmPwd = $("sec-password-confirm").value;
      if (secPassword !== confirmPwd) {
        toast("Passwords do not match", true);
        $("sec-password-confirm").focus();
        return;
      }
    }
  }

  const useCompress =
    state.mode === "compress" ||
    (state.mode === "convert" && state.convertFormat === "pdf" && state.alsoCompressInConvert) ||
    (state.mode === "pdf_tools" && state.pdfOp === "merge_pdf" && state.alsoCompressInMerge);

  const payload = {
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
    preset: useCompress && state.compKind === "preset" ? state.preset : null,
    target_bytes: useCompress && state.compKind === "target" ? state.targetBytes : null,
    scope: state.mode === "compress" ? state.scope : "each_file",
    preserve_crisp_text: state.preserveCrispText,
    allow_image_format_fallback: state.allowPngFallback,
    zip_compression: $("zip-compression-select").value,
    archive_name: $("archive-name-input").value || "bundle.zip",
    split_mode: state.splitMode,
    split_ranges: $("split-ranges-input").value || null,
    password: secPassword,
    lock_method: $("sec-lock-method").value,
    pdf_allow_print: $("sec-allow-print").checked,
    pdf_allow_copy: $("sec-allow-copy").checked,
    pdf_allow_modify: $("sec-allow-modify").checked,
  };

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
        else if (job.status === "partial") toast("Batch finished with some item warnings", true);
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
  document.querySelectorAll(".mode-tab").forEach((t) => {
    const active = t.dataset.mode === mode;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", active ? "true" : "false");
  });
  ["convert", "compress", "archive", "pdf_tools", "security"].forEach((m) => {
    $(`panel-${m}`).classList.toggle("hidden", m !== mode);
  });
  moveCompressControlsHost();
  renderAll();
  scheduleEstimate();
}

function setSecurityOp(op) {
  state.secOp = op;
  document.querySelectorAll("[data-sec-op]").forEach((b) => b.classList.toggle("active", b.dataset.secOp === op));
  $("sec-lock-only-opts").classList.toggle("hidden", op !== "lock");
  updateRunButtons();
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

function renderAll() {
  updateConvertTargetChips();
  updateFormatWheel();
  renderQueue();
  updateRunButtons();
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
    dot.setAttribute("r", "3.2");
    dot.setAttribute("class", "wheel-dot");
    dotsGroup.appendChild(dot);
  }
}

function inferTargetsFromDragEvent(e) {
  const items = e.dataTransfer?.items;
  if (!items || !items.length) return null;
  const inferred = new Set();
  for (const item of items) {
    if (item.kind !== "file" || !item.type) continue;
    for (const [prefix, targets] of Object.entries(MIME_TO_TARGETS)) {
      if (item.type.startsWith(prefix)) {
        targets.forEach((t) => inferred.add(t));
      }
    }
  }
  return inferred.size > 0 ? inferred : null;
}

function updateFormatWheel() {
  const nodes = document.querySelectorAll(".wheel-node");
  if (!nodes.length) return;

  const sourceExts = new Set(state.files.map((f) => (f.extension === "jpeg" ? "jpg" : f.extension)));
  const hasFiles = state.files.length > 0;
  const dragging = state.isDraggingOverWheel;

  const activeTargets = new Set();
  const compatibleTargets = new Set();

  if (state.mode === "convert") {
    const valid = dragging && state.dragTargetHints
      ? state.dragTargetHints
      : new Set(getCompatibleConvertFormats());
    valid.forEach((t) => compatibleTargets.add(t));

    if (valid.has(state.convertFormat)) {
      activeTargets.add(state.convertFormat);
    } else if (valid.size > 0) {
      const firstWheel = Array.from(nodes).map((n) => n.dataset.wheelFmt).find((f) => valid.has(f));
      if (firstWheel) activeTargets.add(firstWheel);
    }
  } else if (state.mode === "compress") {
    if (hasFiles) {
      sourceExts.forEach((e) => activeTargets.add(e));
    } else {
      ["pdf", "jpg", "png", "webp", "pptx", "docx"].forEach((f) => compatibleTargets.add(f));
    }
  } else if (state.mode === "archive") {
    activeTargets.add("zip");
  } else if (state.mode === "pdf_tools") {
    activeTargets.add("pdf");
  } else if (state.mode === "security") {
    activeTargets.add("lfsenc");
    if ($("sec-lock-method")?.value === "auto") {
      ["pdf", "docx", "pptx", "xlsx"].forEach((f) => compatibleTargets.add(f));
    }
  }

  const shouldRecedeOthers = dragging || hasFiles;

  nodes.forEach((node) => {
    const fmt = node.dataset.wheelFmt;
    const isTarget = activeTargets.has(fmt);
    const isCompat = !isTarget && compatibleTargets.has(fmt);
    const isSource = sourceExts.has(fmt);

    node.classList.toggle("is-target", isTarget);
    node.classList.toggle("is-source", isSource && !isTarget);
    node.classList.toggle("is-compatible", isCompat && (hasFiles || dragging));
    node.classList.toggle("is-receded", shouldRecedeOthers && !isTarget && !isCompat);
  });

  const hintEl = $("wheel-target-hint");
  if (hintEl) {
    const main = Array.from(activeTargets)[0]?.toUpperCase();
    if (dragging) {
      hintEl.textContent = main
        ? `Release to stage · Target highlighted: ${main}`
        : "Release files onto the wheel to stage locally";
    } else if (hasFiles && state.mode === "convert" && main) {
      hintEl.textContent = `Target format highlighted: ${main} · Tap another glowing node to switch`;
    } else if (main) {
      hintEl.textContent = `Selected target: ${main} · Drop files or click any wheel format`;
    } else {
      hintEl.textContent = "Click a format on the wheel or drop files to highlight your target format";
    }
  }
}

function syncTargetInputsFromBytes(bytes) {
  state.targetBytes = Math.max(1024, Math.round(bytes));
  const input = $("target-size-input");
  const slider = $("target-size-slider");
  if (state.targetUnit === "mb") {
    const mbVal = state.targetBytes / (1024 * 1024);
    input.value = mbVal >= 1 ? mbVal.toFixed(mbVal % 1 === 0 ? 0 : 1) : mbVal.toFixed(2);
    slider.min = "0.5";
    slider.step = "0.5";
    slider.value = String(Math.min(Number(slider.max), Math.max(0.5, mbVal)));
  } else {
    const kbVal = Math.round(state.targetBytes / 1024);
    input.value = String(kbVal);
    slider.min = "50";
    slider.max = "5000";
    slider.step = "50";
    slider.value = String(Math.min(5000, Math.max(50, kbVal)));
  }
  document.querySelectorAll("#quick-size-chips .chip-sm").forEach((c) => {
    c.classList.toggle("active", Number(c.dataset.bytes) === state.targetBytes);
  });
}

function bindEvents() {
  $("theme-toggle").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    applyTheme(cur === "dark" ? "light" : "dark");
  });

  // Privacy modal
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

  // Mode tabs
  document.querySelectorAll(".mode-tab").forEach((tab) => {
    tab.addEventListener("click", () => switchMode(tab.dataset.mode));
  });

  // Dropzone & file input
  const dz = $("dropzone");
  const fi = $("file-input");
  dz.addEventListener("click", () => fi.click());
  dz.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fi.click();
    }
  });
  $("add-more-btn").addEventListener("click", () => fi.click());
  fi.addEventListener("change", () => {
    if (fi.files.length) stageFiles(fi.files);
    fi.value = "";
  });

  ["dragenter", "dragover"].forEach((ev) => {
    dz.addEventListener(ev, (e) => {
      e.preventDefault();
      dz.classList.add("drag-over");
      state.isDraggingOverWheel = true;
      state.dragTargetHints = inferTargetsFromDragEvent(e);
      updateFormatWheel();
    });
  });
  ["dragleave", "drop"].forEach((ev) => {
    dz.addEventListener(ev, (e) => {
      e.preventDefault();
      if (ev === "dragleave" && dz.contains(e.relatedTarget)) return;
      dz.classList.remove("drag-over");
      state.isDraggingOverWheel = false;
      state.dragTargetHints = null;
      updateFormatWheel();
    });
  });
  dz.addEventListener("drop", (e) => {
    if (e.dataTransfer?.files?.length) stageFiles(e.dataTransfer.files);
  });

  document.querySelectorAll(".wheel-node").forEach((node) => {
    node.addEventListener("click", (e) => {
      e.stopPropagation();
      const fmt = node.dataset.wheelFmt;
      if (fmt === "zip") {
        switchMode("archive");
        return;
      }
      if (fmt === "lfsenc") {
        switchMode("security");
        return;
      }
      if (state.files.length > 0) {
        const compat = new Set(getCompatibleConvertFormats());
        if (!compat.has(fmt)) {
          toast(`Staged file(s) cannot convert directly to ${fmt.toUpperCase()}`, true);
          return;
        }
      }
      state.convertFormat = fmt;
      if (state.mode !== "convert") {
        switchMode("convert");
      } else {
        renderAll();
        scheduleEstimate();
      }
    });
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

  // Convert panel
  $("convert-format-grid").querySelectorAll(".target-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.convertFormat = btn.dataset.fmt;
      renderAll();
      scheduleEstimate();
    });
  });
  $("combine-images-pdf").addEventListener("change", (e) => {
    state.combineImagesPdf = e.target.checked;
    renderQueue();
  });
  $("pdf-page-size").addEventListener("change", (e) => {
    state.pageSize = e.target.value;
  });
  $("convert-also-compress").addEventListener("change", (e) => {
    state.alsoCompressInConvert = e.target.checked;
    moveCompressControlsHost();
    updateRunButtons();
    scheduleEstimate();
  });

  // Compress panel
  document.querySelectorAll("[data-comp-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.compKind = btn.dataset.compKind;
      document.querySelectorAll("[data-comp-kind]").forEach((b) => b.classList.toggle("active", b === btn));
      $("compress-target-wrap").classList.toggle("hidden", state.compKind !== "target");
      $("compress-preset-wrap").classList.toggle("hidden", state.compKind !== "preset");
      updateRunButtons();
      scheduleEstimate();
    });
  });

  document.querySelectorAll(".unit-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.targetUnit = btn.dataset.unit;
      document.querySelectorAll(".unit-btn").forEach((b) => b.classList.toggle("active", b === btn));
      syncTargetInputsFromBytes(state.targetBytes);
    });
  });

  $("target-size-input").addEventListener("input", (e) => {
    const num = parseFloat(e.target.value);
    if (!Number.isFinite(num) || num <= 0) return;
    state.targetBytes = Math.round(num * (state.targetUnit === "mb" ? 1024 * 1024 : 1024));
    updateRunButtons();
    scheduleEstimate();
  });

  $("target-size-slider").addEventListener("input", (e) => {
    const num = parseFloat(e.target.value);
    if (!Number.isFinite(num) || num <= 0) return;
    const bytes = num * (state.targetUnit === "mb" ? 1024 * 1024 : 1024);
    syncTargetInputsFromBytes(bytes);
    updateRunButtons();
    scheduleEstimate();
  });

  document.querySelectorAll("#quick-size-chips .chip-sm").forEach((chip) => {
    chip.addEventListener("click", () => {
      const b = Number(chip.dataset.bytes);
      state.targetUnit = b >= 1024 * 1024 ? "mb" : "kb";
      document.querySelectorAll(".unit-btn").forEach((u) => u.classList.toggle("active", u.dataset.unit === state.targetUnit));
      syncTargetInputsFromBytes(b);
      updateRunButtons();
      scheduleEstimate();
    });
  });

  document.querySelectorAll("[data-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.scope = btn.dataset.scope;
      document.querySelectorAll("[data-scope]").forEach((b) => b.classList.toggle("active", b === btn));
      scheduleEstimate();
    });
  });

  document.querySelectorAll(".preset-card").forEach((card) => {
    card.addEventListener("click", () => {
      state.preset = card.dataset.preset;
      document.querySelectorAll(".preset-card").forEach((c) => c.classList.toggle("active", c === card));
      updateRunButtons();
      scheduleEstimate();
    });
  });

  $("preserve-crisp-text").addEventListener("change", (e) => {
    state.preserveCrispText = e.target.checked;
    scheduleEstimate();
  });
  $("allow-png-fallback").addEventListener("change", (e) => {
    state.allowPngFallback = e.target.checked;
    scheduleEstimate();
  });

  // Archive panel
  document.querySelectorAll("[data-archive-op]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.archiveOp = btn.dataset.archiveOp;
      document.querySelectorAll("[data-archive-op]").forEach((b) => b.classList.toggle("active", b === btn));
      $("zip-create-opts").classList.toggle("hidden", state.archiveOp !== "zip");
      $("zip-extract-opts").classList.toggle("hidden", state.archiveOp !== "unzip");
      renderQueue();
      updateRunButtons();
    });
  });

  // PDF Tools panel
  document.querySelectorAll("[data-pdf-op]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.pdfOp = btn.dataset.pdfOp;
      document.querySelectorAll("[data-pdf-op]").forEach((b) => b.classList.toggle("active", b === btn));
      $("pdf-merge-opts").classList.toggle("hidden", state.pdfOp !== "merge_pdf");
      $("pdf-split-opts").classList.toggle("hidden", state.pdfOp !== "split_pdf");
      moveCompressControlsHost();
      renderQueue();
      updateRunButtons();
      scheduleEstimate();
    });
  });

  $("merge-also-compress").addEventListener("change", (e) => {
    state.alsoCompressInMerge = e.target.checked;
    moveCompressControlsHost();
    updateRunButtons();
    scheduleEstimate();
  });

  document.querySelectorAll("[data-split-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.splitMode = btn.dataset.splitMode;
      document.querySelectorAll("[data-split-mode]").forEach((b) => b.classList.toggle("active", b === btn));
      $("split-ranges-wrap").classList.toggle("hidden", state.splitMode !== "ranges");
    });
  });

  // Security Lock / Unlock panel
  document.querySelectorAll("[data-sec-op]").forEach((btn) => {
    btn.addEventListener("click", () => setSecurityOp(btn.dataset.secOp));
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

  $("sec-lock-method").addEventListener("change", (e) => {
    $("sec-pdf-perms").classList.toggle("hidden", e.target.value !== "auto");
    updateFormatWheel();
  });

  $("run-batch-btn").addEventListener("click", startBatchJob);
  $("mobile-run-btn").addEventListener("click", startBatchJob);
}

initTheme();
buildWheelDecorations();
bindEvents();
syncTargetInputsFromBytes(state.targetBytes);
refreshHealth();
renderAll();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
