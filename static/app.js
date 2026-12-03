const STAGES = [
  "Preparing video",
  "Transcribing audio",
  "Finding highlights",
  "Selecting clips",
  "Generating captions",
  "Adding effects",
  "Rendering MP4",
  "Validating output",
  "Completed",
];

const shell = document.getElementById("app-shell");
const collapseBtn = document.getElementById("collapse-sidebar-btn");
const mobileNavBtn = document.getElementById("mobile-nav-btn");
const navButtons = Array.from(document.querySelectorAll(".nav-item"));
const views = {
  overview: document.getElementById("view-overview"),
  create: document.getElementById("view-create"),
  compare: document.getElementById("view-compare"),
  trends: document.getElementById("view-trends"),
  planner: document.getElementById("view-planner"),
  clips: document.getElementById("view-clips"),
  settings: document.getElementById("view-settings"),
  youtube: document.getElementById("view-youtube"),
};

// Source tabs
const tabUrl = document.getElementById("tab-youtube");
const tabUpload = document.getElementById("tab-upload");
const panelUrl = document.getElementById("panel-youtube");
const panelUpload = document.getElementById("panel-upload");
const urlInput = document.getElementById("youtube_url");
const pasteBtn = document.getElementById("paste-url-btn");
const clearUrlBtn = document.getElementById("clear-url-btn");
const urlErrorEl = document.getElementById("url-inline-error");

// Upload dropzone
const dropzone = document.getElementById("upload-dropzone");
const fileInput = document.getElementById("video_file");
const browseBtn = document.getElementById("browse-files-btn");
const finderBtn = document.getElementById("finder-pick-btn");
const localPathInput = document.getElementById("local_path");
const selectedFilePill = document.getElementById("selected-file-pill");
const selectedFileName = document.getElementById("selected-file-name");

// Quantity & Duration
const countGroup = document.getElementById("clip-count-group");
const customCountBtn = document.getElementById("custom-count-btn");
const customCountWrap = document.getElementById("custom-count-wrap");
const customCountInput = document.getElementById("custom-count-input");
const customCountErr = document.getElementById("custom-count-error");
const durGroup = document.getElementById("clip-duration-group");
const customDurBtn = document.getElementById("custom-duration-btn");
const customDurWrap = document.getElementById("custom-duration-wrap");
const customDurInput = document.getElementById("custom-duration-input");
const customDurErr = document.getElementById("custom-duration-error");
const genSummaryText = document.getElementById("generation-summary-text");

// Advanced controls
const captionLangEl = document.getElementById("caption_language");
const captionStyleEl = document.getElementById("caption_style");
const editingStyleEl = document.getElementById("editing_style");
const outputResEl = document.getElementById("output_resolution");
const enCaptionsEl = document.getElementById("enable_captions");
const enMemesEl = document.getElementById("enable_memes");
const enZoomsEl = document.getElementById("enable_zooms");
const enSfxEl = document.getElementById("enable_sound_effects");
const memeSourceEl = document.getElementById("meme_source");
const memeIntensityEl = document.getElementById("meme_intensity");
const memeFormatEl = document.getElementById("meme_format");
const memeStyleEl = document.getElementById("meme_style");
const memeProviderBadges = document.getElementById("meme-provider-badges");

// Form & Status
const form = document.getElementById("clip-form");
const generateBtn = document.getElementById("generate-btn");
const procSection = document.getElementById("processing-section");
const procStageEl = document.getElementById("proc-stage");
const procProgressEl = document.getElementById("job-progress");
const procMessageEl = document.getElementById("proc-message");
const procElapsedEl = document.getElementById("proc-elapsed");
const procClipsRatioEl = document.getElementById("proc-clips-ratio");
const stagePillsEl = document.getElementById("stage-pills");
const procErrorEl = document.getElementById("proc-error");
const procNoteEl = document.getElementById("proc-note");
const cancelBtn = document.getElementById("cancel-btn");

// Galleries & Overview
const createGallerySection = document.getElementById("create-gallery-section");
const createGalleryGrid = document.getElementById("create-gallery-grid");
const allClipsGrid = document.getElementById("all-clips-grid");
const allClipsEmpty = document.getElementById("all-clips-empty");
const downloadAllBtn1 = document.getElementById("download-all-btn-1");
const downloadAllBtn2 = document.getElementById("download-all-btn-2");
const clearClipsBtn1 = document.getElementById("clear-clips-btn-1");
const clearClipsBtn2 = document.getElementById("clear-clips-btn-2");
const navClipsBadge = document.getElementById("nav-clips-badge");

const ovCountEl = document.getElementById("ov-count");
const ovDurEl = document.getElementById("ov-dur");
const ovSizeEl = document.getElementById("ov-size");
const ovStatusEl = document.getElementById("ov-status");
const ovRecentEl = document.getElementById("ov-recent");

const engineDot = document.getElementById("engine-dot");
const engineText = document.getElementById("engine-text");
const sysTableBody = document.getElementById("sys-table-body");
const memeProvidersTable = document.getElementById("meme-providers-table");
const memeAttributionsList = document.getElementById("meme-attributions-list");

let activeSourceMode = "youtube";
let selectedCountVal = "5";
let selectedDurVal = "40";
let pollTimer = null;
let latestClips = [];
let latestCompareClips = [];
let activeClipFilter = "all";
let renderedClipsSig = "";

// Navigation + SPA route syncing (/compare, /overview, /clips, /settings, /)
const ROUTE_MAP = {
  "/": "create",
  "/create": "create",
  "/compare": "compare",
  "/trends": "trends",
  "/planner": "planner",
  "/analytics": "planner",
  "/overview": "overview",
  "/clips": "clips",
  "/settings": "settings",
  "/youtube": "youtube",
};

function switchView(viewName, pushHistory = true) {
  if (!views[viewName]) viewName = "create";
  for (const [k, el] of Object.entries(views)) {
    el.hidden = k !== viewName;
  }
  for (const btn of navButtons) {
    const active = btn.dataset.view === viewName;
    btn.setAttribute("aria-current", active ? "page" : "false");
  }
  if (pushHistory && window.history && window.history.pushState) {
    const targetPath = viewName === "create" ? "/" : `/${viewName}`;
    if (window.location.pathname !== targetPath) {
      window.history.pushState({ view: viewName }, "", targetPath);
    }
  }
  shell.classList.remove("mobile-nav-open");
  document.dispatchEvent(new CustomEvent("clipzy:view", { detail: viewName }));
}

for (const btn of navButtons) {
  btn.addEventListener("click", () => switchView(btn.dataset.view, true));
}

window.addEventListener("popstate", () => {
  const v = ROUTE_MAP[window.location.pathname] || "create";
  switchView(v, false);
});

const initialView = ROUTE_MAP[window.location.pathname] || "create";
switchView(initialView, false);

collapseBtn.addEventListener("click", () => {
  const collapsed = shell.classList.toggle("sidebar-collapsed");
  collapseBtn.setAttribute("aria-expanded", String(!collapsed));
});

mobileNavBtn.addEventListener("click", () => {
  shell.classList.toggle("mobile-nav-open");
});

// Accessible Source Tabs
function selectSourceTab(mode) {
  activeSourceMode = mode;
  const isYt = mode === "youtube";
  tabUrl.setAttribute("aria-selected", String(isYt));
  tabUpload.setAttribute("aria-selected", String(!isYt));
  panelUrl.hidden = !isYt;
  panelUpload.hidden = isYt;
  urlErrorEl.hidden = true;
}

tabUrl.addEventListener("click", () => selectSourceTab("youtube"));
tabUpload.addEventListener("click", () => selectSourceTab("upload"));
[tabUrl, tabUpload].forEach((tab) => {
  tab.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      const next = tab === tabUrl ? tabUpload : tabUrl;
      next.focus();
      selectSourceTab(next === tabUrl ? "youtube" : "upload");
    }
  });
});

function validateUrlText(val) {
  const s = val.trim();
  if (!s) return "";
  try {
    const u = new URL(s);
    const h = u.hostname.toLowerCase();
    if (!["http:", "https:"].includes(u.protocol) || (!h.includes("youtube.com") && !h.includes("youtu.be"))) {
      return "Enter a valid YouTube replay URL (youtube.com or youtu.be).";
    }
    return "";
  } catch {
    return "Enter a valid YouTube URL starting with https://";
  }
}

urlInput.addEventListener("blur", () => {
  const err = validateUrlText(urlInput.value);
  urlErrorEl.textContent = err;
  urlErrorEl.hidden = !err;
});
urlInput.addEventListener("input", () => {
  if (!urlErrorEl.hidden) {
    urlErrorEl.hidden = true;
  }
});

pasteBtn.addEventListener("click", async () => {
  try {
    const txt = await navigator.clipboard.readText();
    if (txt) {
      urlInput.value = txt.trim();
      const err = validateUrlText(urlInput.value);
      urlErrorEl.textContent = err;
      urlErrorEl.hidden = !err;
    }
  } catch {
    urlErrorEl.textContent = "Clipboard read permission blocked; paste with Cmd+V.";
    urlErrorEl.hidden = false;
    urlInput.focus();
  }
});

clearUrlBtn.addEventListener("click", () => {
  urlInput.value = "";
  urlErrorEl.hidden = true;
  urlInput.focus();
});

// Upload & Dropzone
const cloudMp4Input = document.getElementById("cloud-mp4-url");
cloudMp4Input.addEventListener("input", () => {
  if (!cloudMp4Input.value.trim()) return;
  fileInput.value = "";
  localPathInput.value = "";
  selectedFilePill.hidden = true;
});

function showSelectedFile(name, bytes) {
  cloudMp4Input.value = "";
  const sizeStr = bytes ? ` (${(bytes / (1024 * 1024)).toFixed(1)} MB)` : "";
  selectedFileName.textContent = `${name}${sizeStr}`;
  selectedFilePill.hidden = false;
}

browseBtn.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  if (fileInput.files && fileInput.files[0]) {
    localPathInput.value = "";
    const f = fileInput.files[0];
    showSelectedFile(f.name, f.size);
  }
});

finderBtn.addEventListener("click", async () => {
  try {
    const res = await fetch("/api/pick-file", { method: "POST" });
    const data = await res.json();
    if (data.path) {
      fileInput.value = "";
      localPathInput.value = data.path;
      const base = data.path.split("/").pop() || data.path;
      showSelectedFile(base, 0);
    }
  } catch (err) {
    procErrorEl.textContent = "Could not open Finder picker: " + err.message;
    procErrorEl.hidden = false;
    procSection.hidden = false;
  }
});

["dragenter", "dragover"].forEach((evt) => {
  dropzone.addEventListener(evt, (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
});
["dragleave", "drop"].forEach((evt) => {
  dropzone.addEventListener(evt, (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
  });
});
dropzone.addEventListener("drop", (e) => {
  const files = e.dataTransfer?.files;
  if (files && files.length) {
    const dt = new DataTransfer();
    dt.items.add(files[0]);
    fileInput.files = dt.files;
    localPathInput.value = "";
    showSelectedFile(files[0].name, files[0].size);
  }
});

// Pill Selection Groups & Single Source of Truth Settings Resolver
function linkFieldError(inputEl, shown) {
  const errorId = inputEl.dataset.error;
  if (!errorId) return;
  const ids = (inputEl.getAttribute("aria-describedby") || "").split(/\s+/).filter((id) => id && id !== errorId);
  if (shown) ids.push(errorId);
  if (ids.length) inputEl.setAttribute("aria-describedby", ids.join(" "));
  else inputEl.removeAttribute("aria-describedby");
}

function clearFieldError(inputEl, errEl) {
  inputEl.setCustomValidity("");
  inputEl.setAttribute("aria-invalid", "false");
  inputEl.classList.remove("user-invalid-fallback");
  errEl.hidden = true;
  linkFieldError(inputEl, false);
}

function showFieldError(inputEl, errEl, msg) {
  inputEl.setCustomValidity(msg);
  inputEl.setAttribute("aria-invalid", "true");
  inputEl.classList.add("user-invalid-fallback");
  errEl.hidden = false;
  linkFieldError(inputEl, true);
}

function parseCustomCount() {
  const raw = customCountInput.value.trim();
  if (!/^\d+$/.test(raw)) return null;
  const n = Number(raw);
  return Number.isInteger(n) && n >= 1 && n <= 30 ? n : null;
}

function parseCustomDuration() {
  const raw = customDurInput.value.trim();
  if (!raw) return null;
  const d = Number(raw);
  return Number.isFinite(d) && d >= 15 && d <= 90 ? Math.round(d * 10) / 10 : null;
}

function resolveGenerationSettings() {
  let clipCountParam = selectedCountVal;
  let countValid = true;
  let countLabel = "";
  if (selectedCountVal === "auto") {
    countLabel = "Auto clips";
  } else if (selectedCountVal === "custom") {
    const n = parseCustomCount();
    if (n === null) {
      countValid = false;
      countLabel = "Invalid clip count";
    } else {
      clipCountParam = String(n);
      countLabel = `${n} clip${n === 1 ? "" : "s"}`;
    }
  } else {
    const n = Number(selectedCountVal);
    countLabel = `${n} clip${n === 1 ? "" : "s"}`;
  }

  let autoDurParam = "false";
  let clipDurParam = selectedDurVal;
  let durValid = true;
  let durLabel = "";
  if (selectedDurVal === "auto") {
    autoDurParam = "true";
    clipDurParam = "40";
    durLabel = "Auto (30–50s)";
  } else if (selectedDurVal === "custom") {
    const d = parseCustomDuration();
    if (d === null) {
      durValid = false;
      durLabel = "Invalid duration";
    } else {
      clipDurParam = String(d);
      durLabel = `${d} seconds`;
    }
  } else {
    durLabel = `${selectedDurVal} seconds`;
  }

  const resLabel = outputResEl.value || "1080p";
  return {
    valid: countValid && durValid,
    countValid,
    durValid,
    clipCountParam,
    clipDurParam,
    autoDurParam,
    outputResolution: resLabel,
    summaryText: `${countLabel} × ${durLabel} | ${resLabel} | MP4`,
  };
}

function updateGenerationSummary() {
  if (!genSummaryText) return;
  genSummaryText.textContent = resolveGenerationSettings().summaryText;
}

function syncCustomInputState(wrapEl, inputEl, errEl, customBtn, isCustom) {
  wrapEl.hidden = !isCustom;
  inputEl.disabled = !isCustom;
  inputEl.required = isCustom;
  if (customBtn) customBtn.setAttribute("aria-expanded", String(isCustom));
  if (!isCustom) {
    clearFieldError(inputEl, errEl);
  }
}

function setupPillGroup(container, onSelect) {
  const buttons = Array.from(container.querySelectorAll(".pill-btn"));
  buttons.forEach((btn) => {
    btn.addEventListener("click", () => {
      buttons.forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
      onSelect(btn.dataset.value);
    });
  });
}

setupPillGroup(countGroup, (val) => {
  selectedCountVal = val;
  const isCustom = val === "custom";
  syncCustomInputState(customCountWrap, customCountInput, customCountErr, customCountBtn, isCustom);
  updateGenerationSummary();
  if (isCustom) customCountInput.focus();
});

setupPillGroup(durGroup, (val) => {
  selectedDurVal = val;
  const isCustom = val === "custom";
  syncCustomInputState(customDurWrap, customDurInput, customDurErr, customDurBtn, isCustom);
  updateGenerationSummary();
  if (isCustom) customDurInput.focus();
});

customCountInput.addEventListener("input", () => {
  if (selectedCountVal === "custom" && parseCustomCount() !== null) {
    clearFieldError(customCountInput, customCountErr);
  }
  updateGenerationSummary();
});

customCountInput.addEventListener("blur", () => {
  if (selectedCountVal !== "custom") return;
  if (parseCustomCount() === null) {
    showFieldError(customCountInput, customCountErr, "Enter a whole number from 1 to 30.");
  } else {
    clearFieldError(customCountInput, customCountErr);
  }
});

customDurInput.addEventListener("input", () => {
  if (selectedDurVal === "custom" && parseCustomDuration() !== null) {
    clearFieldError(customDurInput, customDurErr);
  }
  updateGenerationSummary();
});

customDurInput.addEventListener("blur", () => {
  if (selectedDurVal !== "custom") return;
  if (parseCustomDuration() === null) {
    showFieldError(customDurInput, customDurErr, "Enter a duration between 15 and 90 seconds.");
  } else {
    clearFieldError(customDurInput, customDurErr);
  }
});

outputResEl.addEventListener("change", updateGenerationSummary);

// Ensure clean initial state on load (inactive custom inputs hidden & disabled)
syncCustomInputState(customCountWrap, customCountInput, customCountErr, customCountBtn, false);
syncCustomInputState(customDurWrap, customDurInput, customDurErr, customDurBtn, false);
updateGenerationSummary();

// Gallery Cards
function buildClipCard(clip) {
  const card = document.createElement("article");
  card.className = "clip-card";

  const frame = document.createElement("div");
  frame.className = "video-frame";

  const video = document.createElement("video");
  video.preload = "metadata";
  video.controls = true;
  video.playsInline = true;
  video.src = clip.preview_url;

  const durBadge = document.createElement("span");
  durBadge.className = "dur-badge";
  durBadge.textContent = `${Math.round(clip.duration)}s`;

  frame.append(video, durBadge);

  const body = document.createElement("div");
  body.className = "clip-body";

  const title = document.createElement("div");
  title.className = "clip-title";
  title.title = clip.title || clip.filename;
  title.textContent = clip.title || clip.clip_id;

  const sub = document.createElement("div");
  sub.className = "clip-sub";
  const memeNote = clip.memes_count ? ` · ${clip.memes_count} meme${clip.memes_count > 1 ? "s" : ""}` : "";
  sub.textContent = `${clip.duration}s · ${clip.resolution} · ${clip.size_mb} MB${memeNote}`;

  const actions = document.createElement("div");
  actions.className = "clip-actions";

  const playBtn = document.createElement("button");
  playBtn.type = "button";
  playBtn.className = "btn-icon";
  playBtn.setAttribute("aria-label", `Play or pause ${clip.filename}`);
  playBtn.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="6 4 20 12 6 20 6 4"/></svg>`;
  playBtn.addEventListener("click", () => {
    // Pause other previews so videos never all play simultaneously
    document.querySelectorAll("video").forEach((v) => {
      if (v !== video && !v.paused) v.pause();
    });
    if (video.paused) video.play();
    else video.pause();
  });

  const fsBtn = document.createElement("button");
  fsBtn.type = "button";
  fsBtn.className = "btn-icon";
  fsBtn.setAttribute("aria-label", `Fullscreen ${clip.filename}`);
  fsBtn.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg>`;
  fsBtn.addEventListener("click", () => {
    if (video.requestFullscreen) video.requestFullscreen();
  });

  const dl = document.createElement("a");
  dl.className = "btn-dl";
  dl.href = clip.download_url;
  dl.setAttribute("download", clip.filename);
  dl.textContent = "Download MP4";

  actions.append(playBtn, fsBtn, dl);
  if (clip.youtube_review_id) {
    const review = document.createElement("a");
    review.className = "btn-secondary";
    review.href = `/youtube?clip=${encodeURIComponent(clip.youtube_review_id)}`;
    review.textContent = "Review & Upload";
    review.addEventListener("click", (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || !window.openYouTubeReview) return;
      event.preventDefault();
      window.openYouTubeReview(clip.youtube_review_id);
    });
    actions.append(review);
  }
  body.append(title, sub);
  if (clip.quality_review) {
    const { status, warnings, repair, metrics } = clip.quality_review;
    const review = document.createElement("details");
    review.className = "clip-sub";
    const summary = document.createElement("summary");
    const label = status === "passed" ? "Passed" : status === "needs_review" ? "Check suggested" : "Unavailable";
    summary.textContent = `Quality review · ${label}`;
    review.append(summary);
    if (repair === "succeeded" || repair === "failed") {
      const note = document.createElement("p");
      note.textContent = repair === "succeeded" ? "Export format corrected." : "Export format could not be corrected.";
      review.append(note);
    }
    if (metrics) {
      const measured = document.createElement("p");
      const values = [
        `${metrics.black_seconds}s black`,
        `${metrics.silent_seconds}s low audio`,
        `${metrics.invalid_caption_cues} invalid planned caption cues`,
      ];
      if (metrics.peak_dbfs !== null) values.push(`peak ${metrics.peak_dbfs} dBFS`);
      measured.textContent = values.join(" · ");
      review.append(measured);
    }
    if (warnings.length) {
      const list = document.createElement("ul");
      for (const warning of warnings) {
        const item = document.createElement("li");
        item.textContent = warning;
        list.append(item);
      }
      review.append(list);
    }
    body.append(review);
  }
  body.append(actions);
  card.append(frame, body);
  return card;
}

function _filteredAllClips() {
  const viral = (latestClips || []).map((c) => ({ ...c, clip_type: c.clip_type || "viral" }));
  const cmp = (latestCompareClips || []).map((c) => ({ ...c, clip_type: "comparison" }));
  if (activeClipFilter === "viral") return viral;
  if (activeClipFilter === "comparison") return cmp;
  return [...viral, ...cmp];
}

function renderAllClipsTab() {
  const allTotal = (latestClips?.length || 0) + (latestCompareClips?.length || 0);
  navClipsBadge.textContent = String(allTotal);
  navClipsBadge.hidden = allTotal === 0;

  const list = _filteredAllClips();
  allClipsGrid.replaceChildren();
  if (list.length === 0) {
    allClipsEmpty.hidden = false;
    downloadAllBtn2.disabled = true;
    clearClipsBtn2.disabled = allTotal === 0;
    return;
  }
  allClipsEmpty.hidden = true;
  downloadAllBtn2.disabled = false;
  clearClipsBtn2.disabled = false;
  for (const c of list) {
    allClipsGrid.append(buildClipCard(c));
  }
}

window.setCompareClipsForGallery = function (cmpClips) {
  latestCompareClips = cmpClips || [];
  renderAllClipsTab();
};

window.buildSharedClipCard = buildClipCard;

const clipsFilterGroup = document.getElementById("clips-filter-group");
if (clipsFilterGroup) {
  const fBtns = Array.from(clipsFilterGroup.querySelectorAll("[data-filter]"));
  fBtns.forEach((b) => {
    b.addEventListener("click", () => {
      activeClipFilter = b.dataset.filter || "all";
      fBtns.forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      renderAllClipsTab();
    });
  });
}

function renderGalleries(clips) {
  latestClips = clips || [];
  const sig = JSON.stringify(latestClips.map((c) => `${c.filename}:${c.size_mb}:${c.duration}`));
  if (sig !== renderedClipsSig) {
    renderedClipsSig = sig;
    createGalleryGrid.replaceChildren();
    if (latestClips.length === 0) {
      createGallerySection.hidden = true;
    } else {
      createGallerySection.hidden = false;
      for (const c of latestClips) {
        createGalleryGrid.append(buildClipCard(c));
      }
    }
  }
  renderAllClipsTab();
}

function downloadAllClips() {
  const list = _filteredAllClips();
  if (!list.length) return;
  list.forEach((c, idx) => {
    setTimeout(() => {
      const a = document.createElement("a");
      a.href = c.download_url;
      a.setAttribute("download", c.filename);
      a.style.display = "none";
      document.body.appendChild(a);
      a.click();
      a.remove();
    }, idx * 350);
  });
}

async function clearAllClips() {
  const [r1, r2] = await Promise.all([
    fetch("/api/clear", { method: "POST" }).catch(() => null),
    fetch("/api/compare/clear", { method: "POST" }).catch(() => null),
  ]);
  if ((r1 && r1.ok) || (r2 && r2.ok)) {
    renderedClipsSig = "";
    latestCompareClips = [];
    renderGalleries([]);
    await refreshStatus();
    if (window.refreshCompareStatus) await window.refreshCompareStatus();
  }
}

downloadAllBtn1.addEventListener("click", downloadAllClips);
downloadAllBtn2.addEventListener("click", downloadAllClips);
clearClipsBtn1.addEventListener("click", clearAllClips);
clearClipsBtn2.addEventListener("click", clearAllClips);

// Stage pills
function renderStages(currentStage, jobStatus) {
  stagePillsEl.replaceChildren();
  const activeIdx = STAGES.indexOf(currentStage);
  STAGES.forEach((st, idx) => {
    const span = document.createElement("span");
    span.className = "stage-pill";
    if (jobStatus === "completed" || (activeIdx >= 0 && idx < activeIdx)) {
      span.classList.add("done");
    } else if (idx === activeIdx && jobStatus === "running") {
      span.classList.add("active");
    }
    span.textContent = st;
    stagePillsEl.append(span);
  });
}

function updateOverview(st) {
  const stats = st.session_stats || { total_clips: 0, total_duration_sec: 0, total_size_mb: 0 };
  ovCountEl.textContent = String(stats.total_clips);
  ovDurEl.textContent = `${stats.total_duration_sec}s`;
  ovSizeEl.textContent = `${stats.total_size_mb} MB`;
  ovStatusEl.textContent = st.stage || st.status;

  ovRecentEl.replaceChildren();
  const clips = st.clips || [];
  if (!clips.length) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = "No clips generated in this session yet. Go to Create Clips to get started.";
    ovRecentEl.append(p);
    return;
  }
  const grid = document.createElement("div");
  grid.className = "gallery-grid";
  clips.slice(0, 4).forEach((c) => grid.append(buildClipCard(c)));
  ovRecentEl.append(grid);
}

let cloudStreamingMode = false;

window.clipzyCloudMode = () => cloudStreamingMode;
window.clipzyConsumeNdjson = async function consumeNdjson(res, onState) {
  if (!res.body || typeof res.body.getReader !== "function") {
    const text = await res.text();
    for (const line of text.split("\n")) {
      const clean = line.trim();
      if (!clean) continue;
      const ev = JSON.parse(clean);
      if (ev.type === "status" && ev.state) onState(ev.state);
    }
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let nl = buf.indexOf("\n");
    while (nl !== -1) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (line) {
        try {
          const ev = JSON.parse(line);
          if (ev.type === "status" && ev.state) onState(ev.state);
        } catch (_) {}
      }
      nl = buf.indexOf("\n");
    }
  }
  if (buf.trim()) {
    try {
      const ev = JSON.parse(buf.trim());
      if (ev.type === "status" && ev.state) onState(ev.state);
    } catch (_) {}
  }
};

function applyStatusSnapshot(st) {
  const pct = Math.round((st.progress || 0) * 100);

  if (st.status !== "idle") {
    procSection.hidden = false;
  }
  procProgressEl.value = pct;
  procStageEl.textContent = st.stage || st.status;
  procMessageEl.textContent = `${st.message || st.status} (${pct}%)`;
  procElapsedEl.textContent = `${st.elapsed_sec || 0}s`;
  procClipsRatioEl.textContent = `${st.completed_clips || 0} / ${st.requested_clips || (st.clips ? st.clips.length : "Auto")}`;
  renderStages(st.stage || "Preparing video", st.status);

  procNoteEl.hidden = !st.selection_note;
  procNoteEl.textContent = st.selection_note || "";

  const readyLabel = cloudStreamingMode ? "Cloud engine ready" : "Local engine ready";
  if (st.status === "running") {
    procErrorEl.hidden = true;
    generateBtn.disabled = true;
    cancelBtn.hidden = false;
    engineDot.className = "status-dot busy";
    engineText.textContent = st.stage || "Processing...";
  } else if (st.status === "failed") {
    procErrorEl.textContent = st.error || "Video processing failed.";
    procErrorEl.hidden = false;
    generateBtn.disabled = false;
    cancelBtn.hidden = true;
    cancelBtn.disabled = false;
    engineDot.className = "status-dot err";
    engineText.textContent = "Last job failed";
    stopPolling();
  } else {
    procErrorEl.hidden = true;
    generateBtn.disabled = false;
    cancelBtn.hidden = true;
    cancelBtn.disabled = false;
    engineDot.className = "status-dot";
    engineText.textContent = readyLabel;
    renderGalleries(st.clips || []);
    loadMemeStatus();
    stopPolling();
  }
  updateOverview(st);
}

async function refreshStatus() {
  try {
    const res = await fetch("/api/status");
    const st = await res.json();
    applyStatusSnapshot(st);
    if (st.status === "running" && !pollTimer && !cloudStreamingMode) {
      startPolling();
    }
  } catch (_) {}
}

function startPolling() {
  stopPolling();
  pollTimer = setInterval(refreshStatus, 900);
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

cancelBtn.addEventListener("click", async () => {
  cancelBtn.disabled = true;
  await fetch("/api/cancel", { method: "POST" });
});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  procErrorEl.hidden = true;
  procNoteEl.hidden = true;

  // 1. Validate source
  const ytVal = urlInput.value.trim();
  const hasFile = Boolean(fileInput.files && fileInput.files[0]);
  const hasLocalPath = Boolean(localPathInput.value.trim());
  const cloudMp4Url = cloudMp4Input.value.trim();

  if (activeSourceMode === "youtube") {
    if (!ytVal) {
      urlErrorEl.textContent = "Paste a YouTube URL or switch to Upload Video.";
      urlErrorEl.hidden = false;
      urlInput.focus();
      return;
    }
    const uErr = validateUrlText(ytVal);
    if (uErr) {
      urlErrorEl.textContent = uErr;
      urlErrorEl.hidden = false;
      urlInput.focus();
      return;
    }
  } else if (!hasFile && !hasLocalPath && !cloudMp4Url) {
    procSection.hidden = false;
    procErrorEl.textContent = "Choose a video file or paste an authorized cloud MP4 link.";
    procErrorEl.hidden = false;
    return;
  }

  // 2. Single source of truth for clip count, duration & resolution
  const resolved = resolveGenerationSettings();
  if (!resolved.countValid) {
    showFieldError(customCountInput, customCountErr, "Enter a whole number from 1 to 30.");
    procSection.hidden = false;
    procErrorEl.textContent = "Custom clip quantity must be a whole number from 1 to 30.";
    procErrorEl.hidden = false;
    customCountInput.focus();
    return;
  }
  if (!resolved.durValid) {
    showFieldError(customDurInput, customDurErr, "Enter a duration between 15 and 90 seconds.");
    procSection.hidden = false;
    procErrorEl.textContent = "Custom duration must be between 15 and 90 seconds.";
    procErrorEl.hidden = false;
    customDurInput.focus();
    return;
  }

  const fd = new FormData();
  if (activeSourceMode === "youtube") {
    fd.append("youtube_url", ytVal);
  } else if (cloudMp4Url) {
    fd.append("blob_url", cloudMp4Url);
  } else if (hasFile) {
    if (cloudStreamingMode && fileInput.files[0].size > 4 * 1024 * 1024) {
      procSection.hidden = false;
      procErrorEl.textContent = "Direct uploads are limited to 4 MB. For a larger MP4, paste its authorized cloud download link.";
      procErrorEl.hidden = false;
      return;
    }
    fd.append("video_file", fileInput.files[0]);
  } else {
    fd.append("local_path", localPathInput.value.trim());
  }

  appendEditingSettings(fd, "create");
  const watermark = document.getElementById("create-channel-watermark");
  if (watermark.checked && watermark.value) fd.append("watermark_channel_id", watermark.value);
  fd.append("clip_count", resolved.clipCountParam);
  fd.append("clip_duration", resolved.clipDurParam);
  fd.append("automatic_duration", resolved.autoDurParam);
  fd.append("caption_language", captionLangEl.value);
  fd.append("caption_style", captionStyleEl.value);
  fd.append("editing_style", editingStyleEl.value);
  fd.append("clipping_mode", document.getElementById("clipping_mode").value);
  fd.append("output_resolution", resolved.outputResolution);
  fd.append("enable_captions", String(enCaptionsEl.checked));
  fd.append("enable_memes", String(enMemesEl.checked));
  fd.append("enable_zooms", String(enZoomsEl.checked));
  fd.append("enable_sound_effects", String(enSfxEl.checked));
  fd.append("meme_source", memeSourceEl.value);
  fd.append("meme_intensity", memeIntensityEl.value);
  fd.append("meme_format", memeFormatEl.value);
  fd.append("meme_style", memeStyleEl.value);
  if (cloudStreamingMode) {
    fd.append("stream", "1");
  }

  generateBtn.disabled = true;
  procSection.hidden = false;
  procProgressEl.value = 1;
  procStageEl.textContent = "Preparing video";
  procMessageEl.textContent = "Starting job...";
  renderStages("Preparing video", "running");

  try {
    const res = await fetch("/api/generate", { method: "POST", body: fd });
    const ctype = (res.headers.get("content-type") || "").toLowerCase();
    if (res.ok && ctype.includes("application/x-ndjson")) {
      renderedClipsSig = "";
      cancelBtn.hidden = false;
      await window.clipzyConsumeNdjson(res, applyStatusSnapshot);
      generateBtn.disabled = false;
      cancelBtn.hidden = true;
      return;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `Could not start job (HTTP ${res.status})`);
    }
    renderedClipsSig = "";
    startPolling();
  } catch (err) {
    procErrorEl.textContent = err.message;
    procErrorEl.hidden = false;
    generateBtn.disabled = false;
  }
});

async function loadSystemInfo() {
  try {
    const res = await fetch("/api/system");
    const sys = await res.json();
    cloudStreamingMode = Boolean(sys.cloud_streaming);
    if (cloudStreamingMode && engineText.textContent === "Local engine ready") {
      engineText.textContent = "Cloud engine ready";
    }

    const rows = [
      ["Operating System", sys.os],
      ["Chip Architecture", sys.arch],
      ["Unified Memory", `${sys.ram_gb} GB`],
      ["Free Disk Space", `${sys.free_disk_gb} GB`],
      ["Video Encoder", `${sys.encoder} (${sys.videotoolbox ? "VideoToolbox HW" : "CPU fallback"})`],
      ["Speech Engine", sys.whisper_backend],
      ["Supported Formats", (sys.supported_formats || []).join(", ")],
      ["Storage Mode", sys.storage_mode],
    ];
    sysTableBody.replaceChildren();
    for (const [k, v] of rows) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.textContent = k;
      const td = document.createElement("td");
      td.textContent = v;
      tr.append(th, td);
      sysTableBody.append(tr);
    }
  } catch (_) {
  }
}

async function loadMemeStatus() {
  try {
    const res = await fetch("/api/memes/status");
    const data = await res.json();
    const providers = data.providers || [];
    const attrs = data.attributions || [];

    if (memeProviderBadges) {
      memeProviderBadges.replaceChildren();
      for (const p of providers) {
        const badge = document.createElement("span");
        badge.className = `provider-badge${p.available ? " ready" : ""}`;
        badge.title = p.license || p.detail || "";
        const dot = document.createElement("span");
        dot.className = "provider-dot";
        const label = document.createElement("span");
        label.textContent = p.available ? `${p.name}: Ready` : `${p.name}: Not configured`;
        badge.append(dot, label);
        memeProviderBadges.append(badge);
      }
    }

    if (memeProvidersTable) {
      memeProvidersTable.replaceChildren();
      for (const p of providers) {
        const tr = document.createElement("tr");
        const th = document.createElement("th");
        th.scope = "row";
        th.textContent = p.name;
        const td = document.createElement("td");
        td.textContent = `${p.available ? "Ready" : "Not configured"} — ${p.detail || p.license || ""}`;
        tr.append(th, td);
        memeProvidersTable.append(tr);
      }
    }

    if (memeAttributionsList) {
      memeAttributionsList.replaceChildren();
      if (!attrs.length) {
        memeAttributionsList.textContent = "No memes recorded yet.";
      } else {
        const list = document.createElement("div");
        list.className = "attr-list";
        for (const a of attrs) {
          const row = document.createElement("div");
          row.className = "attr-row";
          const left = document.createElement("span");
          left.textContent = `${a.asset_id} (${a.provider} · ${a.category})`;
          const right = document.createElement("span");
          right.className = "hint";
          right.textContent = `${a.attribution || "Internal local asset"} · used ${a.usage_count}x`;
          row.append(left, right);
          list.append(row);
        }
        memeAttributionsList.append(list);
      }
    }
  } catch (_) {
    /* keep UI resilient if endpoint unavailable during restart */
  }
}

loadSystemInfo();
loadMemeStatus();
refreshStatus();
