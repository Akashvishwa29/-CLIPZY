/* Dedicated Compare Page Controller (independent inputs, controls, state & /api/compare/*) */
(() => {
  const CMP_STAGES = [
    "Preparing Video A",
    "Preparing Video B",
    "Analyzing Video A",
    "Analyzing Video B",
    "Finding comparable events",
    "Synchronizing gameplay",
    "Detecting observable differences",
    "Generating captions",
    "Applying editing effects",
    "Rendering MP4",
    "Validating output",
    "Completed",
  ];

  const form = document.getElementById("compare-form");
  if (!form) return;

  // Controls
  const gameAInput = document.getElementById("cmp-game-a");
  const gameBInput = document.getElementById("cmp-game-b");
  const countGroup = document.getElementById("cmp-count-group");
  const customCountBtn = document.getElementById("cmp-custom-count-btn");
  const customCountWrap = document.getElementById("cmp-custom-count-wrap");
  const customCountInput = document.getElementById("cmp-custom-count-input");
  const customCountErr = document.getElementById("cmp-custom-count-err");

  const durGroup = document.getElementById("cmp-dur-group");
  const customDurBtn = document.getElementById("cmp-custom-dur-btn");
  const customDurWrap = document.getElementById("cmp-custom-dur-wrap");
  const customDurInput = document.getElementById("cmp-custom-dur-input");
  const customDurErr = document.getElementById("cmp-custom-dur-err");

  const categoryEl = document.getElementById("cmp-category");
  const layoutEl = document.getElementById("cmp-layout");
  const captionLangEl = document.getElementById("cmp-caption-lang");
  const outputResEl = document.getElementById("cmp-output-res");
  const captionStyleEl = document.getElementById("cmp-caption-style");
  const audioModeEl = document.getElementById("cmp-audio-mode");
  const memeSourceEl = document.getElementById("cmp-meme-source");
  const memeIntensityEl = document.getElementById("cmp-meme-intensity");
  const lowResEl = document.getElementById("cmp-low-res");
  const enCaptionsEl = document.getElementById("cmp-en-captions");
  const enMemesEl = document.getElementById("cmp-en-memes");
  const enZoomsEl = document.getElementById("cmp-en-zooms");
  const enSfxEl = document.getElementById("cmp-en-sfx");
  const enEffectsEl = document.getElementById("cmp-en-effects");

  const summaryText = document.getElementById("cmp-summary-text");
  const generateBtn = document.getElementById("cmp-generate-btn");

  const procSection = document.getElementById("cmp-proc-section");
  const procStageEl = document.getElementById("cmp-proc-stage");
  const procMsgEl = document.getElementById("cmp-proc-message");
  const procElapsedEl = document.getElementById("cmp-proc-elapsed");
  const procRatioEl = document.getElementById("cmp-proc-ratio");
  const stagePillsEl = document.getElementById("cmp-stage-pills");
  const procNoteEl = document.getElementById("cmp-proc-note");
  const procErrEl = document.getElementById("cmp-proc-error");
  const cancelBtn = document.getElementById("cmp-cancel-btn");

  const gallerySection = document.getElementById("cmp-gallery-section");
  const galleryGrid = document.getElementById("cmp-gallery-grid");
  const dlAllBtn = document.getElementById("cmp-download-all-btn");
  const clearBtn = document.getElementById("cmp-clear-btn");

  let cmpCountVal = "5";
  let cmpDurVal = "40";
  let cmpPollTimer = null;
  let cmpLatestClips = [];
  let cmpRenderedSig = "";
  const slotMode = { a: "youtube", b: "youtube" };
  let slotBlobUrls = { a: "", b: "" };

  function setupSlot(tag) {
    const tabYt = document.getElementById(`cmp-tab-yt-${tag}`);
    const tabUp = document.getElementById(`cmp-tab-up-${tag}`);
    const panelYt = document.getElementById(`cmp-panel-yt-${tag}`);
    const panelUp = document.getElementById(`cmp-panel-up-${tag}`);
    const urlEl = document.getElementById(`cmp-url-${tag}`);
    const pasteEl = document.getElementById(`cmp-paste-${tag}`);
    const clearEl = document.getElementById(`cmp-clear-${tag}`);
    const fileEl = document.getElementById(`cmp-file-${tag}`);
    const pathEl = document.getElementById(`cmp-path-${tag}`);
    const cloudEl = document.getElementById(`cmp-blob-${tag}`);
    const dropEl = document.getElementById(`cmp-drop-${tag}`);
    const browseEl = document.getElementById(`cmp-browse-${tag}`);
    const finderEl = document.getElementById(`cmp-finder-${tag}`);
    const errEl = document.getElementById(`cmp-err-${tag}`);
    const statusEl = document.getElementById(`cmp-status-${tag}`);
    const titleEl = document.getElementById(`cmp-title-${tag}`);
    const infoEl = document.getElementById(`cmp-info-${tag}`);
    const previewEl = document.getElementById(`cmp-preview-${tag}`);
    let youtubeProbe;

    function setTab(mode) {
      if (slotMode[tag] !== mode && mode === "youtube") youtubeProbe = undefined;
      slotMode[tag] = mode;
      const isYt = mode === "youtube";
      tabYt.setAttribute("aria-selected", String(isYt));
      tabUp.setAttribute("aria-selected", String(!isYt));
      panelYt.hidden = !isYt;
      panelUp.hidden = isYt;
      errEl.hidden = true;
    }

    function resetMeta(waitMsg) {
      statusEl.textContent = waitMsg || `Waiting for Video ${tag.toUpperCase()}`;
      titleEl.textContent = "—";
      infoEl.textContent = "—";
      previewEl.hidden = true;
      previewEl.removeAttribute("src");
      if (slotBlobUrls[tag]) {
        URL.revokeObjectURL(slotBlobUrls[tag]);
        slotBlobUrls[tag] = "";
      }
    }

    async function probeRemoteOrPath({ youtubeUrl = "", localPath = "" }) {
      const isCurrent = () => youtubeUrl
        ? slotMode[tag] === "youtube" && urlEl.value.trim() === youtubeUrl
        : slotMode[tag] === "upload" && pathEl.value === localPath;
      errEl.hidden = true;
      statusEl.textContent = "Checking metadata...";
      const fd = new FormData();
      if (youtubeUrl) fd.append("youtube_url", youtubeUrl);
      if (localPath) fd.append("local_path", localPath);
      try {
        const res = await fetch("/api/compare/probe", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok) {
          if (isCurrent()) {
            statusEl.textContent = "Source error";
            errEl.textContent = data.detail || "Could not probe source";
            errEl.hidden = false;
          }
          return ["bot_verification", "authentication_required", "restricted", "unavailable"].includes(data.code);
        }
        if (!isCurrent()) return false;
        statusEl.textContent = data.status;
        titleEl.textContent = data.title || "—";
        const durTxt = data.duration ? `${Math.round(data.duration)}s` : "—";
        infoEl.textContent = `${durTxt} · ${data.resolution}`;
        if (data.preview_url) {
          previewEl.src = data.preview_url;
          previewEl.hidden = false;
        } else {
          previewEl.hidden = true;
        }
      } catch (err) {
        if (isCurrent()) {
          statusEl.textContent = "Source error";
          errEl.textContent = err.message;
          errEl.hidden = false;
        }
      }
      return false;
    }

    function checkYouTube() {
      const url = urlEl.value.trim();
      if (slotMode[tag] !== "youtube" || !url) return false;
      if (youtubeProbe?.url !== url) {
        youtubeProbe = { url, blocked: probeRemoteOrPath({ youtubeUrl: url }) };
      }
      return youtubeProbe.blocked;
    }

    function loadUploadedFile(file) {
      cloudEl.value = "";
      errEl.hidden = true;
      pathEl.value = "";
      titleEl.textContent = file.name;
      statusEl.textContent = `Local upload (${(file.size / (1024 * 1024)).toFixed(1)} MB)`;
      if (slotBlobUrls[tag]) URL.revokeObjectURL(slotBlobUrls[tag]);
      slotBlobUrls[tag] = URL.createObjectURL(file);
      previewEl.src = slotBlobUrls[tag];
      previewEl.hidden = false;
      previewEl.onloadedmetadata = () => {
        const d = Number.isFinite(previewEl.duration) ? `${Math.round(previewEl.duration)}s` : "—";
        const r = previewEl.videoWidth ? `${previewEl.videoWidth}x${previewEl.videoHeight}` : "—";
        infoEl.textContent = `${d} · ${r}`;
      };
    }

    cloudEl.addEventListener("input", () => {
      if (!cloudEl.value.trim()) {
        resetMeta();
        return;
      }
      fileEl.value = "";
      pathEl.value = "";
      resetMeta();
      statusEl.textContent = "Cloud MP4 selected. Clipzy will verify it when you generate.";
    });

    tabYt.addEventListener("click", () => setTab("youtube"));
    tabUp.addEventListener("click", () => setTab("upload"));

    urlEl.addEventListener("change", () => {
      if (urlEl.value.trim()) checkYouTube();
      else {
        youtubeProbe = undefined;
        resetMeta();
      }
    });

    pasteEl.addEventListener("click", async () => {
      try {
        const txt = await navigator.clipboard.readText();
        if (txt) {
          urlEl.value = txt.trim();
          checkYouTube();
        }
      } catch {
        errEl.textContent = "Clipboard read blocked; paste with Cmd+V.";
        errEl.hidden = false;
      }
    });

    clearEl.addEventListener("click", () => {
      urlEl.value = "";
      youtubeProbe = undefined;
      errEl.hidden = true;
      resetMeta();
    });

    browseEl.addEventListener("click", () => fileEl.click());
    fileEl.addEventListener("change", () => {
      if (fileEl.files && fileEl.files[0]) loadUploadedFile(fileEl.files[0]);
    });

    finderEl.addEventListener("click", async () => {
      try {
        const res = await fetch("/api/pick-file", { method: "POST" });
        const data = await res.json();
        if (data.path) {
          fileEl.value = "";
          cloudEl.value = "";
          pathEl.value = data.path;
          probeRemoteOrPath({ localPath: data.path });
        }
      } catch (err) {
        errEl.textContent = "Finder picker failed: " + err.message;
        errEl.hidden = false;
      }
    });

    ["dragenter", "dragover"].forEach((ev) => {
      dropEl.addEventListener(ev, (e) => {
        e.preventDefault();
        dropEl.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((ev) => {
      dropEl.addEventListener(ev, (e) => {
        e.preventDefault();
        dropEl.classList.remove("dragover");
      });
    });
    dropEl.addEventListener("drop", (e) => {
      const files = e.dataTransfer?.files;
      if (files && files.length) {
        const dt = new DataTransfer();
        dt.items.add(files[0]);
        fileEl.files = dt.files;
        loadUploadedFile(files[0]);
      }
    });

    return { urlEl, fileEl, pathEl, cloudEl, errEl, checkYouTube };
  }

  const slotA = setupSlot("a");
  const slotB = setupSlot("b");

  // Single Source of Truth controls (preset vs custom)
  function parseIntRange(el, lo, hi) {
    const raw = el.value.trim();
    if (!/^\d+$/.test(raw)) return null;
    const n = Number(raw);
    return Number.isInteger(n) && n >= lo && n <= hi ? n : null;
  }

  function syncCustom(wrap, input, errEl, btn, isCustom) {
    wrap.hidden = !isCustom;
    input.disabled = !isCustom;
    input.required = isCustom;
    if (btn) btn.setAttribute("aria-expanded", String(isCustom));
    if (!isCustom) {
      input.setCustomValidity("");
      input.setAttribute("aria-invalid", "false");
      input.classList.remove("user-invalid-fallback");
      errEl.hidden = true;
    }
  }

  function resolveCompareSettings() {
    let countParam = cmpCountVal;
    let countValid = true;
    let countText = "";
    if (cmpCountVal === "auto") {
      countText = "Auto comparison clips";
    } else if (cmpCountVal === "custom") {
      const n = parseIntRange(customCountInput, 1, 30);
      if (n === null) {
        countValid = false;
        countText = "Invalid clip count";
      } else {
        countParam = String(n);
        countText = `${n} comparison clip${n === 1 ? "" : "s"}`;
      }
    } else {
      const n = Number(cmpCountVal);
      countText = `${n} comparison clip${n === 1 ? "" : "s"}`;
    }

    let autoDur = "false";
    let durParam = cmpDurVal;
    let durValid = true;
    let durText = "";
    if (cmpDurVal === "auto") {
      autoDur = "true";
      durParam = "40";
      durText = "Auto (30–50s)";
    } else if (cmpDurVal === "custom") {
      const d = Number(customDurInput.value.trim());
      if (!Number.isFinite(d) || d < 15 || d > 90) {
        durValid = false;
        durText = "Invalid duration";
      } else {
        durParam = String(Math.round(d * 10) / 10);
        durText = `${durParam} seconds`;
      }
    } else {
      durText = `${cmpDurVal} seconds`;
    }

    const resVal = lowResEl.value === "true" ? "720p" : (outputResEl.value || "1080p");
    return {
      valid: countValid && durValid,
      countValid,
      durValid,
      countParam,
      durParam,
      autoDur,
      resolution: resVal,
      summary: `${countText} × ${durText} | ${resVal} | 9:16 | MP4`,
    };
  }

  function updateSummary() {
    summaryText.textContent = resolveCompareSettings().summary;
  }

  function bindPills(group, onPick) {
    const btns = Array.from(group.querySelectorAll(".pill-btn"));
    btns.forEach((b) => {
      b.addEventListener("click", () => {
        btns.forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
        onPick(b.dataset.value);
      });
    });
  }

  bindPills(countGroup, (v) => {
    cmpCountVal = v;
    const isCustom = v === "custom";
    syncCustom(customCountWrap, customCountInput, customCountErr, customCountBtn, isCustom);
    updateSummary();
    if (isCustom) customCountInput.focus();
  });

  bindPills(durGroup, (v) => {
    cmpDurVal = v;
    const isCustom = v === "custom";
    syncCustom(customDurWrap, customDurInput, customDurErr, customDurBtn, isCustom);
    updateSummary();
    if (isCustom) customDurInput.focus();
  });

  customCountInput.addEventListener("input", () => {
    if (parseIntRange(customCountInput, 1, 30) !== null) {
      customCountErr.hidden = true;
      customCountInput.setAttribute("aria-invalid", "false");
    }
    updateSummary();
  });
  customCountInput.addEventListener("blur", () => {
    if (cmpCountVal === "custom" && parseIntRange(customCountInput, 1, 30) === null) {
      customCountErr.hidden = false;
      customCountInput.setAttribute("aria-invalid", "true");
    }
  });

  customDurInput.addEventListener("input", () => {
    const d = Number(customDurInput.value.trim());
    if (Number.isFinite(d) && d >= 15 && d <= 90) {
      customDurErr.hidden = true;
      customDurInput.setAttribute("aria-invalid", "false");
    }
    updateSummary();
  });
  customDurInput.addEventListener("blur", () => {
    const d = Number(customDurInput.value.trim());
    if (cmpDurVal === "custom" && (!Number.isFinite(d) || d < 15 || d > 90)) {
      customDurErr.hidden = false;
      customDurInput.setAttribute("aria-invalid", "true");
    }
  });

  outputResEl.addEventListener("change", updateSummary);
  lowResEl.addEventListener("change", updateSummary);

  syncCustom(customCountWrap, customCountInput, customCountErr, customCountBtn, false);
  syncCustom(customDurWrap, customDurInput, customDurErr, customDurBtn, false);
  updateSummary();

  // Populate only supported categories from backend
  async function loadCompareCategories() {
    try {
      const res = await fetch("/api/compare/categories");
      const data = await res.json();
      if (Array.isArray(data.categories) && data.categories.length) {
        categoryEl.replaceChildren();
        for (const c of data.categories) {
          const opt = document.createElement("option");
          opt.value = c.id;
          opt.textContent = c.label;
          categoryEl.append(opt);
        }
      }
    } catch (_) {}
  }

  function renderCompareStages(cur, st) {
    stagePillsEl.replaceChildren();
    const activeIdx = CMP_STAGES.indexOf(cur);
    CMP_STAGES.forEach((s, idx) => {
      const pill = document.createElement("span");
      pill.className = "stage-pill";
      if (st === "completed" || (activeIdx >= 0 && idx < activeIdx)) pill.classList.add("done");
      else if (idx === activeIdx && st === "running") pill.classList.add("active");
      pill.textContent = s;
      stagePillsEl.append(pill);
    });
  }

  function renderCompareGallery(clips) {
    cmpLatestClips = clips || [];
    if (window.setCompareClipsForGallery) window.setCompareClipsForGallery(cmpLatestClips);
    const sig = JSON.stringify(cmpLatestClips.map((c) => `${c.filename}:${c.size_mb}:${c.duration}`));
    if (sig === cmpRenderedSig) return;
    cmpRenderedSig = sig;
    galleryGrid.replaceChildren();
    if (!cmpLatestClips.length) {
      gallerySection.hidden = true;
      return;
    }
    gallerySection.hidden = false;
    for (const c of cmpLatestClips) {
      if (window.buildSharedClipCard) galleryGrid.append(window.buildSharedClipCard(c));
    }
  }

  function applyCompareSnapshot(st) {
    const pct = Math.round((st.progress || 0) * 100);
    if (st.status !== "idle") procSection.hidden = false;

    document.getElementById("cmp-progress").value = pct;
    procStageEl.textContent = st.stage || st.status;
    procMsgEl.textContent = `${st.message || st.status} (${pct}%)`;
    procElapsedEl.textContent = `${st.elapsed_sec || 0}s`;
    procRatioEl.textContent = `${st.completed_clips || 0} / ${st.requested_clips || (st.clips ? st.clips.length : "Auto")}`;
    renderCompareStages(st.stage || "Preparing Video A", st.status);

    procNoteEl.hidden = !st.selection_note;
    procNoteEl.textContent = st.selection_note || "";

    if (st.status === "running") {
      procErrEl.hidden = true;
      generateBtn.disabled = true;
      cancelBtn.hidden = false;
    } else if (st.status === "failed") {
      procErrEl.textContent = st.error || "Comparison failed.";
      procErrEl.hidden = false;
      generateBtn.disabled = false;
      cancelBtn.hidden = true;
      cancelBtn.disabled = false;
      stopCmpPolling();
    } else {
      procErrEl.hidden = true;
      generateBtn.disabled = false;
      cancelBtn.hidden = true;
      cancelBtn.disabled = false;
      renderCompareGallery(st.clips || []);
      stopCmpPolling();
    }
  }

  async function refreshCompareStatus() {
    try {
      const res = await fetch("/api/compare/status");
      const st = await res.json();
      applyCompareSnapshot(st);
      const isCloud = window.clipzyCloudMode && window.clipzyCloudMode();
      if (st.status === "running" && !cmpPollTimer && !isCloud) {
        startCmpPolling();
      }
    } catch (_) {}
  }
  window.refreshCompareStatus = refreshCompareStatus;

  function startCmpPolling() {
    stopCmpPolling();
    cmpPollTimer = setInterval(refreshCompareStatus, 900);
  }
  function stopCmpPolling() {
    if (cmpPollTimer) {
      clearInterval(cmpPollTimer);
      cmpPollTimer = null;
    }
  }

  cancelBtn.addEventListener("click", async () => {
    cancelBtn.disabled = true;
    await fetch("/api/compare/cancel", { method: "POST" });
  });

  dlAllBtn.addEventListener("click", () => {
    cmpLatestClips.forEach((c, idx) => {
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
  });

  clearBtn.addEventListener("click", async () => {
    const res = await fetch("/api/compare/clear", { method: "POST" });
    if (res.ok) {
      cmpRenderedSig = "";
      renderCompareGallery([]);
      await refreshCompareStatus();
    }
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (generateBtn.disabled) return;
    procErrEl.hidden = true;
    procNoteEl.hidden = true;

    const resolved = resolveCompareSettings();
    if (!resolved.countValid) {
      customCountErr.hidden = false;
      customCountInput.focus();
      return;
    }
    if (!resolved.durValid) {
      customDurErr.hidden = false;
      customDurInput.focus();
      return;
    }

    const fd = new FormData();
    const hasA = (slotMode.a === "youtube" && slotA.urlEl.value.trim()) || (slotMode.a === "upload" && ((slotA.fileEl.files && slotA.fileEl.files[0]) || slotA.pathEl.value.trim() || slotA.cloudEl.value.trim()));
    const hasB = (slotMode.b === "youtube" && slotB.urlEl.value.trim()) || (slotMode.b === "upload" && ((slotB.fileEl.files && slotB.fileEl.files[0]) || slotB.pathEl.value.trim() || slotB.cloudEl.value.trim()));

    if (!hasA) {
      slotA.errEl.textContent = "Provide a YouTube URL or local video for Video A.";
      slotA.errEl.hidden = false;
      return;
    }
    if (!hasB) {
      slotB.errEl.textContent = "Provide a YouTube URL or local video for Video B.";
      slotB.errEl.hidden = false;
      return;
    }

    const sourceSelection = () => [slotMode.a, slotA.urlEl.value, slotMode.b, slotB.urlEl.value];
    const sources = sourceSelection();
    generateBtn.disabled = true;
    const blocked = await Promise.all([slotA.checkYouTube(), slotB.checkYouTube()]);
    generateBtn.disabled = false;
    const currentSources = sourceSelection();
    if (blocked.some(Boolean) || sources.some((value, index) => value !== currentSources[index])) return;

    const isCloud = Boolean(window.clipzyCloudMode && window.clipzyCloudMode());
    const fA = slotA.fileEl.files && slotA.fileEl.files[0];
    const fB = slotB.fileEl.files && slotB.fileEl.files[0];
    const cloudA = slotA.cloudEl.value.trim();
    const cloudB = slotB.cloudEl.value.trim();
    const sizeA = slotMode.a === "upload" && !cloudA && fA ? fA.size : 0;
    const sizeB = slotMode.b === "upload" && !cloudB && fB ? fB.size : 0;
    if (isCloud && sizeA + sizeB > 4 * 1024 * 1024) {
      const msg = "Direct uploads are limited to 4 MB combined. For larger MP4s, paste their authorized cloud download links.";
      if (sizeA >= sizeB && sizeA > 0) {
        slotA.errEl.textContent = msg;
        slotA.errEl.hidden = false;
      } else {
        slotB.errEl.textContent = msg;
        slotB.errEl.hidden = false;
      }
      return;
    }

    if (slotMode.a === "youtube") fd.append("youtube_url_a", slotA.urlEl.value.trim());
    else if (cloudA) fd.append("blob_url_a", cloudA);
    else if (fA) fd.append("video_file_a", fA);
    else fd.append("local_path_a", slotA.pathEl.value.trim());

    if (slotMode.b === "youtube") fd.append("youtube_url_b", slotB.urlEl.value.trim());
    else if (cloudB) fd.append("blob_url_b", cloudB);
    else if (fB) fd.append("video_file_b", fB);
    else fd.append("local_path_b", slotB.pathEl.value.trim());

    fd.append("game_a", gameAInput.value.trim() || "GTA V");
    fd.append("game_b", gameBInput.value.trim() || "GTA VI");
    appendEditingSettings(fd, "compare");
    const watermark = document.getElementById("compare-channel-watermark");
    if (watermark.checked && watermark.value) fd.append("watermark_channel_id", watermark.value);
    fd.append("clip_count", resolved.countParam);
    fd.append("clip_duration", resolved.durParam);
    fd.append("automatic_duration", resolved.autoDur);
    fd.append("category", categoryEl.value);
    fd.append("layout", layoutEl.value);
    fd.append("caption_language", captionLangEl.value);
    fd.append("caption_style", captionStyleEl.value);
    fd.append("audio_mode", audioModeEl.value);
    fd.append("output_resolution", resolved.resolution);
    fd.append("low_resource", lowResEl.value);
    if (memeSourceEl) fd.append("meme_source", memeSourceEl.value);
    fd.append("meme_intensity", memeIntensityEl.value);
    fd.append("enable_captions", String(enCaptionsEl.checked));
    fd.append("enable_memes", String(enMemesEl.checked));
    fd.append("enable_zooms", String(enZoomsEl.checked));
    fd.append("enable_sound_effects", String(enSfxEl.checked));
    if (enEffectsEl) fd.append("enable_compare_effects", String(enEffectsEl.checked));
    if (isCloud) fd.append("stream", "1");

    generateBtn.disabled = true;
    procSection.hidden = false;
    procStageEl.textContent = "Preparing Video A";
    procMsgEl.textContent = "Starting comparison job...";
    renderCompareStages("Preparing Video A", "running");

    try {
      const res = await fetch("/api/compare/generate", { method: "POST", body: fd });
      const ctype = (res.headers.get("content-type") || "").toLowerCase();
      if (res.ok && ctype.includes("application/x-ndjson") && window.clipzyConsumeNdjson) {
        cmpRenderedSig = "";
        cancelBtn.hidden = false;
        await window.clipzyConsumeNdjson(res, applyCompareSnapshot);
        generateBtn.disabled = false;
        cancelBtn.hidden = true;
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Could not start comparison job (HTTP ${res.status})`);
      cmpRenderedSig = "";
      startCmpPolling();
    } catch (err) {
      procErrEl.textContent = err.message;
      procErrEl.hidden = false;
      generateBtn.disabled = false;
    }
  });

  loadCompareCategories();
  refreshCompareStatus();
})();
