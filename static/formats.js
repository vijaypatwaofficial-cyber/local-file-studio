/**
 * Single source of truth for conversion targets, compatibility rules,
 * drag-and-drop MIME inference, and logarithmic Target-MB slider math.
 */

export const CONVERT_TARGETS = [
  { id: "pdf", label: "PDF", hint: "Universal fixed-layout PDF document" },
  { id: "jpg", label: "JPG", hint: "Compact photographic JPEG image" },
  { id: "png", label: "PNG", hint: "Lossless image preserving transparency" },
  { id: "webp", label: "WebP", hint: "Modern lightweight image format" },
  { id: "docx", label: "DOCX", hint: "Editable Microsoft Word document" },
  { id: "txt", label: "TXT", hint: "Clean plain UTF-8 text" },
  { id: "md", label: "MD", hint: "Markdown structured text" },
  { id: "html", label: "HTML", hint: "Standalone offline web document" },
  { id: "xlsx", label: "XLSX", hint: "Excel spreadsheet workbook" },
  { id: "csv", label: "CSV", hint: "Comma-separated tabular values" },
];

export const WHEEL_COORDS = CONVERT_TARGETS.map((item, idx) => {
  const rad = ((idx * 36 - 90) * Math.PI) / 180;
  const r = 40.5;
  return {
    ...item,
    left: `${(50 + r * Math.cos(rad)).toFixed(1)}%`,
    top: `${(50 + r * Math.sin(rad)).toFixed(1)}%`,
  };
});

export const COMPATIBILITY_MAP = {
  jpg: ["pdf", "png", "webp"],
  jpeg: ["pdf", "png", "webp"],
  png: ["pdf", "jpg", "webp"],
  webp: ["pdf", "jpg", "png"],
  bmp: ["pdf", "jpg", "png", "webp"],
  tif: ["pdf", "jpg", "png", "webp"],
  tiff: ["pdf", "jpg", "png", "webp"],
  pdf: ["png", "jpg", "webp", "txt", "docx"],
  pptx: ["pdf", "txt"],
  docx: ["pdf", "md", "html", "txt"],
  md: ["pdf", "html", "txt", "docx"],
  html: ["pdf", "txt", "md", "docx"],
  htm: ["pdf", "txt", "md", "docx"],
  txt: ["pdf", "md", "html", "docx"],
  xlsx: ["pdf", "csv"],
  csv: ["pdf", "xlsx"],
  zip: [],
  lfsenc: [],
};

const MIME_TO_EXT = [
  ["image/jpeg", "jpg"],
  ["image/jpg", "jpg"],
  ["image/png", "png"],
  ["image/webp", "webp"],
  ["image/bmp", "bmp"],
  ["image/tiff", "tiff"],
  ["image/", "png"],
  ["application/pdf", "pdf"],
  ["application/vnd.openxmlformats-officedocument.presentationml.presentation", "pptx"],
  ["application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"],
  ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"],
  ["text/markdown", "md"],
  ["text/html", "html"],
  ["text/csv", "csv"],
  ["text/plain", "txt"],
  ["application/zip", "zip"],
  ["application/x-zip-compressed", "zip"],
];

export const IMAGE_EXTS = new Set(["jpg", "jpeg", "png", "webp", "bmp", "tiff", "tif"]);

export function normalizeExt(ext) {
  const low = (ext || "").toLowerCase().replace(/^\./, "");
  if (low === "jpeg") return "jpg";
  if (low === "htm") return "html";
  if (low === "tif") return "tiff";
  return low;
}

/**
 * Compute allowed target formats and human-readable disable reasons
 * from a list of staged files (or inferred extensions during dragover).
 */
export function getConvertCompatibility(files) {
  const reasons = new Map();
  if (!files || !files.length) {
    return {
      allowed: new Set(CONVERT_TARGETS.map((t) => t.id)),
      reasons,
      summaryError: null,
    };
  }

  const encryptedFile = files.find((f) => f.is_encrypted);
  if (encryptedFile) {
    CONVERT_TARGETS.forEach((t) => {
      reasons.set(t.id, `${encryptedFile.filename} is locked — unlock it first in Lock / Unlock`);
    });
    return {
      allowed: new Set(),
      reasons,
      summaryError: "Locked files must be unlocked in Lock / Unlock before converting.",
    };
  }

  const exts = files.map((f) => normalizeExt(f.extension));
  const uniqueExts = new Set(exts);
  const allowed = new Set();

  for (const tgt of CONVERT_TARGETS) {
    let ok = true;
    for (const ext of exts) {
      const list = COMPATIBILITY_MAP[ext] || [];
      if (!list.includes(tgt.id)) {
        ok = false;
        if (ext === "zip") {
          reasons.set(tgt.id, "Extract .zip archives in Zip / Unzip before converting");
        } else if (ext === "lfsenc") {
          reasons.set(tgt.id, "Unlock .lfsenc vaults in Lock / Unlock before converting");
        } else if (uniqueExts.size === 1 && ext === tgt.id) {
          reasons.set(tgt.id, `Already ${tgt.label} — use Compress & Target MB to shrink`);
        } else {
          reasons.set(tgt.id, `Cannot convert ${ext.toUpperCase()} → ${tgt.label}`);
        }
        break;
      }
    }
    if (ok) {
      allowed.add(tgt.id);
    }
  }

  const summaryError =
    allowed.size === 0
      ? reasons.values().next().value || "No common conversion target for these queued files."
      : null;

  return { allowed, reasons, summaryError };
}

export function inferFilesFromDragEvent(e) {
  const inferred = [];
  const items = e.dataTransfer?.items;
  if (items && items.length) {
    for (const item of items) {
      if (item.kind !== "file") continue;
      let ext = "";
      if (item.type) {
        const hit = MIME_TO_EXT.find(([prefix]) => item.type.startsWith(prefix));
        if (hit) ext = hit[1];
      }
      if (!ext && typeof item.getAsFile === "function") {
        const f = item.getAsFile();
        if (f?.name && f.name.includes(".")) {
          ext = normalizeExt(f.name.split(".").pop());
        }
      }
      if (ext) {
        inferred.push({ extension: ext, filename: `dragged.${ext}`, is_encrypted: ext === "lfsenc" });
      }
    }
  }
  return inferred;
}

// Target Size Logarithmic Slider Constants (10 KB -> 50 MB)
export const MIN_TARGET_BYTES = 10 * 1024;
export const MAX_TARGET_BYTES = 50 * 1024 * 1024;
export const SLIDER_STEPS = 1000;

export function clampTargetBytes(bytes) {
  if (!Number.isFinite(bytes)) return 10 * 1024 * 1024;
  return Math.min(MAX_TARGET_BYTES, Math.max(MIN_TARGET_BYTES, Math.round(bytes)));
}

export function sliderToBytes(pos) {
  const t = Math.min(1, Math.max(0, Number(pos) / SLIDER_STEPS));
  const raw = MIN_TARGET_BYTES * Math.pow(MAX_TARGET_BYTES / MIN_TARGET_BYTES, t);
  return clampTargetBytes(raw);
}

export function bytesToSlider(bytes) {
  const clamped = clampTargetBytes(bytes);
  const ratio = Math.log(clamped / MIN_TARGET_BYTES) / Math.log(MAX_TARGET_BYTES / MIN_TARGET_BYTES);
  return Math.round(ratio * SLIDER_STEPS);
}

export function formatTargetInputValue(bytes, unit) {
  const clamped = clampTargetBytes(bytes);
  if (unit === "kb") {
    return String(Number((clamped / 1024).toFixed(1)));
  }
  const mb = clamped / (1024 * 1024);
  if (mb >= 10) return String(Number(mb.toFixed(1)));
  if (mb >= 0.1) return String(Number(mb.toFixed(2)));
  return String(Number(mb.toFixed(3)));
}

export function truncateMiddle(text, maxLen = 34) {
  if (!text || text.length <= maxLen) return text;
  const dotIdx = text.lastIndexOf(".");
  const ext = dotIdx > 0 && text.length - dotIdx <= 8 ? text.slice(dotIdx) : "";
  const stem = ext ? text.slice(0, dotIdx) : text;
  const keep = Math.max(8, maxLen - ext.length - 3);
  const head = Math.ceil(keep * 0.62);
  const tail = Math.floor(keep * 0.38);
  return `${stem.slice(0, head)}...${stem.slice(Math.max(0, stem.length - tail))}${ext}`;
}
