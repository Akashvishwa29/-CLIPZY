/* Local YouTube Studio. Google credentials and upload sessions stay on the server. */
(() => {
  const get = (id) => document.getElementById(`studio-${id}`);
  const form = get("form");
  const message = get("message");
  let account = {};
  let selected = null;
  let requestNumber = 0;
  let draftList = [];
  let categories = {};
  let confirmation = null;
  let confirmationVersion = 0;
  let uploading = false;
  let jobsRequest = null;
  const desktopOAuth = location.protocol === "http:" && location.hostname === "127.0.0.1";
  let connectionStatus = desktopOAuth ? "unchecked" : "web_oauth_unavailable";
  const diagnosticCodes = new Set([
    "configuration", "keychain", "disconnected", "network", "authorization",
  ]);

  async function api(path, method = "GET", body) {
    const response = await fetch(`/api/youtube${path}`, {
      method, cache: "no-store",
      ...(body === undefined ? {} : {
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    });
    const data = await response.json();
    if (!response.ok) {
      const detail = data.detail;
      const text = Array.isArray(detail) ? detail.map((item) => item.msg).join(" ") : detail?.message || detail;
      throw new Error(text || "YouTube Studio could not complete the request.");
    }
    return data;
  }

  function invalidateConfirmation() {
    confirmationVersion += 1;
    confirmation = null;
    get("confirm").checked = false;
    get("upload").disabled = true;
  }

  function updateDestination() {
    get("destination").textContent = account.channel
      ? `Destination channel: ${account.channel.name}`
      : "Connect a YouTube channel to upload from Clipzy.";
    const visibility = get("visibility");
    for (const option of visibility.options) {
      option.disabled = option.value !== "private" && account.channel &&
        (!account.allow_public || account.restricted?.includes(option.value));
    }
    if (visibility.selectedOptions[0]?.disabled) {
      visibility.value = "private";
      invalidateConfirmation();
    }
    get("visibility-note").hidden = ![...visibility.options].some((option) => option.disabled);
    get("visibility-note").textContent = "YouTube has restricted one or more visibility options for this destination.";
  }

  let branding = {};
  function previewPlacement() {
    const value = get("watermark-position").value;
    const preview = get("watermark-preview");
    preview.style.inset = value.startsWith("top") ? "2.25% auto auto" : "auto auto 2.25%";
    preview.style.left = value.endsWith("left") ? "4%" : "auto";
    preview.style.right = value.endsWith("right") ? "4%" : "auto";
    preview.style.width = `${get("watermark-size").value}%`;
    preview.style.opacity = Number(get("watermark-opacity").value) / 100;
  }

  for (const name of ["position", "size", "opacity"]) {
    get(`watermark-${name}`).addEventListener("input", previewPlacement);
  }
  get("watermark-save-placement").addEventListener("click", async () => {
    const size = get("watermark-size");
    const opacity = get("watermark-opacity");
    if (!size.value || !opacity.value || !size.reportValidity() || !opacity.reportValidity()) return;
    try {
      await api("/branding/placement", "PUT", {
        channel_id: branding.channel_id, position: get("watermark-position").value,
        size_percent: Number(size.value), opacity_percent: Number(opacity.value),
      });
      await checkBranding();
      message.textContent = "Watermark placement saved.";
    } catch (error) { message.textContent = error.message; }
  });
  get("watermark-remove").addEventListener("click", async () => {
    if (!branding.available || !window.confirm("Remove the saved watermark for this channel?")) return;
    try {
      await api(`/branding?channel_id=${encodeURIComponent(branding.channel_id)}`, "DELETE");
      await checkBranding();
      message.textContent = "Channel watermark removed.";
    } catch (error) { message.textContent = error.message; }
  });

  async function checkBranding() {
    const updated = await api("/branding");
    const form = get("branding-form");
    const preview = get("watermark-preview");
    if (updated.channel_id !== branding.channel_id) form.reset();
    branding = updated;
    form.hidden = !branding.channel_id;
    get("watermark-placement").hidden = !branding.available;
    if (branding.placement) {
      get("watermark-position").value = branding.placement.position;
      get("watermark-size").value = branding.placement.size_percent;
      get("watermark-opacity").value = branding.placement.opacity_percent;
      previewPlacement();
    }
    if (branding.available) {
      preview.src = `/api/youtube/branding/preview?channel_id=${encodeURIComponent(branding.channel_id)}&v=${Date.now()}`;
    } else preview.removeAttribute("src");
    for (const label of document.querySelectorAll("[data-branding-control]")) {
      const checkbox = label.querySelector("input");
      if (!branding.available || checkbox.value !== branding.channel_id) checkbox.checked = false;
      checkbox.value = branding.available ? branding.channel_id : "";
      label.hidden = !branding.available;
      label.querySelector("[data-branding-label]").textContent =
        branding.available ? `Apply ${branding.channel_name || "channel"} watermark` : "Apply channel watermark";
    }
  }

  get("branding-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = get("watermark-file").files[0];
    if (!file || !branding.channel_id) return;
    const body = new FormData();
    body.append("channel_id", branding.channel_id);
    body.append("watermark", file);
    try {
      const response = await fetch("/api/youtube/branding", { method: "POST", body });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not save the PNG.");
      get("branding-form").reset();
      await checkBranding();
      message.textContent = "Channel watermark saved.";
    } catch (error) {
      message.textContent = error.message;
    }
  });

  async function checkAccount(refresh = false) {
    const next = await api(`/account?refresh=${refresh}`);
    connectionStatus = next.channel ? (refresh ? "verified" : "connected")
      : diagnosticCodes.has(next.error_code) ? next.error_code : "channel_unavailable";
    if (next.channel?.id !== account.channel?.id) invalidateConfirmation();
    account = next;
    const channel = account.channel;
    get("channel").textContent = channel?.name || "YouTube account";
    get("account-status").textContent = channel
      ? "Connected"
      : account.message || "Disconnected";
    const avatar = get("avatar");
    avatar.hidden = !channel?.avatar;
    if (channel?.avatar) avatar.src = channel.avatar;
    else avatar.removeAttribute("src");
    const profiles = account.channels || [];
    const select = get("select-channel");
    const placeholder = new Option("Select a saved channel", "");
    placeholder.disabled = true;
    select.replaceChildren(placeholder, ...profiles.map((profile) => new Option(profile.name || profile.id, profile.id)));
    select.value = channel?.id || "";
    get("channel-picker").hidden = profiles.length === 0;
    get("connect").textContent = profiles.length ? "Connect another channel" : "Connect YouTube Account";
    get("connect-form").hidden = false;
    get("connect").disabled = !account.configured || account.error_code === "keychain";
    get("desktop-setup").hidden = account.configured;
    get("disconnect").hidden = !channel && !account.authorization_saved;
    updateDestination();
    await checkBranding();
  }

  function renderList() {
    const list = get("clips");
    list.replaceChildren();
    if (!draftList.length) {
      list.textContent = "Generate a clip to prepare it for review.";
      return;
    }
    for (const draft of draftList) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn-secondary";
      button.textContent = `${draft.metadata.title} · ${draft.kind}`;
      button.setAttribute("aria-current", String(selected?.id === draft.id));
      button.addEventListener("click", () => window.openYouTubeReview(draft.id));
      list.append(button);
    }
  }

  function displayMetadata(metadata) {
    for (const [field, value] of Object.entries(metadata)) {
      if (field === "alternatives") continue;
      const input = form.elements.namedItem(field);
      if (input) input.value = Array.isArray(value) ? value.join(field === "hashtags" ? " " : ", ") : value;
    }
    const choices = get("alternatives");
    choices.replaceChildren();
    for (const title of metadata.alternatives || []) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn-secondary";
      button.textContent = title;
      button.addEventListener("click", () => {
        get("title").value = title;
        get("title").dispatchEvent(new Event("input", { bubbles: true }));
      });
      choices.append(button);
    }
  }

  function readMetadata() {
    return {
      language: get("language").value,
      title: get("title").value,
      description: get("description").value,
      hashtags: get("hashtags").value.trim().split(/\s+/).filter(Boolean),
      tags: get("tags").value.split(",").map((tag) => tag.trim()).filter(Boolean),
      category: get("category").value,
    };
  }

  async function openDraft(id, focus = false) {
    const current = ++requestNumber;
    const draft = await api(`/clips/${encodeURIComponent(id)}`);
    if (current !== requestNumber) return;
    selected = draft;
    form.reset();
    invalidateConfirmation();
    get("category").replaceChildren(...Object.entries(categories).map(([key, value]) => new Option(value, key)));
    const source = `/api/youtube/clips/${draft.id}/video`;
    get("video").src = source;
    get("download").href = `${source}?download=true`;
    get("media-info").textContent = `${draft.filename} · ${draft.duration}s · ${draft.resolution} · ${(draft.bytes / 1048576).toFixed(2)} MB`;
    get("review").hidden = false;
    displayMetadata(draft.metadata);
    updateDestination();
    renderList();
    if (focus) get("review-title").focus();
  }

  function report(error) {
    message.textContent = error.message;
  }

  async function activate() {
    if (!desktopOAuth) {
      get("account-status").textContent = "Hosted YouTube connection is unavailable.";
      get("connect-form").hidden = true;
      get("check").hidden = true;
      get("web-setup").hidden = false;
      get("clips").textContent = "Find available MP4s under Generated Clips.";
      return;
    }
    const url = new URL(location.href);
    const status = url.searchParams.get("connection");
    if (status) {
      message.textContent = {
        connected: "Google authorization completed.",
        keychain: "Could not save authorization. Unlock your macOS login Keychain and retry.",
        network: "Could not reach Google. Check your connection and retry.",
        configuration: "Check the Desktop OAuth configuration and YouTube API access.",
        exchange: "Google could not finish authorization. Check the Desktop OAuth client settings.",
        failed: "Google authorization did not complete. Choose the intended YouTube channel and grant access.",
      }[status] || "";
      url.searchParams.delete("connection");
      history.replaceState(history.state, "", url);
    }
    const check = checkAccount().catch((error) => {
      connectionStatus = "request_failed";
      report(error);
    });
    refreshJobs().catch(report);
    const result = await api("/clips");
    draftList = result.clips;
    categories = result.categories;
    renderList();
    const id = url.searchParams.get("clip");
    if (id && id !== selected?.id) await openDraft(id, true);
    await check;
  }

  window.openYouTubeReview = (id) => {
    if (location.pathname === "/youtube" && selected?.id === id) return;
    history.pushState({ view: "youtube" }, "", `/youtube?clip=${encodeURIComponent(id)}`);
    switchView("youtube", false);
  };

  document.addEventListener("clipzy:view", (event) => {
    if (event.detail === "youtube") activate().catch(report);
    else get("video").pause();
  });
  get("check").addEventListener("click", async () => {
    const button = get("check");
    button.disabled = true;
    try {
      await checkAccount(true);
      message.textContent = account.channel ? "Google verified the selected YouTube channel."
        : get("account-status").textContent;
    } catch (error) {
      connectionStatus = "request_failed";
      report(error);
    } finally {
      button.disabled = false;
    }
  });
  get("diagnostics").addEventListener("click", async () => {
    const diagnostic = `Clipzy YouTube Studio\nMode: ${desktopOAuth ? "desktop" : "hosted"}\nStatus: ${connectionStatus}`;
    try {
      await navigator.clipboard.writeText(diagnostic);
      message.textContent = "Connection diagnostics copied.";
    } catch {
      message.textContent = diagnostic;
    }
  });
  get("select-channel").addEventListener("change", async (event) => {
    const select = event.currentTarget;
    select.disabled = true;
    invalidateConfirmation();
    try {
      await api("/select-channel", "POST", { channel_id: select.value });
      await checkAccount();
    } catch (error) {
      select.value = account.channel?.id || "";
      message.textContent = error.message;
    } finally {
      select.disabled = false;
    }
  });

  get("disconnect").addEventListener("click", async () => {
    try {
      await api("/disconnect", "POST");
      await checkAccount();
      message.textContent = "YouTube authorization disconnected.";
      await refreshJobs();
    } catch (error) {
      report(error);
    }
  });
  get("regenerate").addEventListener("click", async () => {
    const id = selected.id;
    try {
      const metadata = await api(`/clips/${id}/regenerate?language=${get("language").value}`, "POST");
      if (selected.id === id) {
        displayMetadata(metadata);
        form.dispatchEvent(new Event("input", { bubbles: true }));
        message.textContent = "Metadata regenerated locally.";
      }
    } catch (error) {
      report(error);
    }
  });
  get("save").addEventListener("click", async () => {
    const id = selected.id;
    try {
      const draft = await api(`/clips/${id}`, "PUT", readMetadata());
      if (selected.id === id) selected = draft;
      draftList = draftList.map((entry) => entry.id === id ? draft : entry);
      renderList();
      message.textContent = "Metadata saved locally.";
    } catch (error) {
      report(error);
    }
  });
  function readReview() {
    return {
      ...readMetadata(),
      channel_id: account.channel?.id,
      visibility: get("visibility").value,
      audience: get("audience").value === "true",
      disclosure: get("disclosure").value === "true",
      confirmed: get("confirm").checked,
    };
  }

  form.addEventListener("input", (event) => {
    if (event.target !== get("confirm")) invalidateConfirmation();
  });
  get("confirm").addEventListener("change", async () => {
    if (!get("confirm").checked) {
      invalidateConfirmation();
      return;
    }
    if (!form.reportValidity() || !account.channel) {
      invalidateConfirmation();
      if (!account.channel) message.textContent = "Connect a channel before confirming your review.";
      return;
    }
    const version = ++confirmationVersion;
    const review = readReview();
    try {
      const receipt = await api(`/clips/${selected.id}/confirm`, "POST", review);
      if (version !== confirmationVersion) return;
      confirmation = receipt.confirmation;
      get("upload").disabled = uploading;
    } catch (error) {
      if (version !== confirmationVersion) return;
      invalidateConfirmation();
      report(error);
    }
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (uploading || !confirmation || !get("confirm").checked || !form.reportValidity()) return;
    const approval = { review: readReview(), confirmation };
    uploading = true;
    invalidateConfirmation();
    try {
      await api(`/clips/${selected.id}/upload`, "POST", approval);
      message.textContent = "Upload queued. You can continue using Clipzy.";
      await refreshJobs();
    } catch (error) {
      report(error);
    } finally {
      uploading = false;
      get("upload").disabled = !confirmation;
    }
  });

  const states = {
    queued: "Queued", uploading: "Uploading", paused: "Paused", interrupted: "Interrupted",
    verifying: "Verifying video ID", verification_pending: "Awaiting verification",
    uncertain: "Completion unconfirmed", uploaded: "Upload verified", recorded: "Local upload record",
    removed: "Studio copy removed",
  };
  const bytes = new Intl.NumberFormat();

  function jobButton(label, action) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn-secondary";
    button.textContent = label;
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await action();
      } catch (error) {
        report(error);
      } finally {
        button.disabled = false;
      }
    });
    return button;
  }

  function jobLink(label, href) {
    const link = document.createElement("a");
    link.className = "btn-secondary";
    link.textContent = label;
    link.href = href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  }

  async function restoreReview(job) {
    const saved = await api(`/uploads/${job.id}/review`);
    history.replaceState({ view: "youtube" }, "", `/youtube?clip=${encodeURIComponent(saved.clip_id)}`);
    await openDraft(saved.clip_id, true);
    if (selected?.id !== saved.clip_id) return;
    displayMetadata(saved.form);
    get("visibility").value = saved.form.visibility;
    get("audience").value = String(saved.form.audience);
    get("disclosure").value = String(saved.form.disclosure);
    updateDestination();
    invalidateConfirmation();
    message.textContent = "Review the saved upload settings and confirm again to resume.";
  }

  function renderJob(job) {
    const row = document.createElement("article");
    row.className = "studio-job";
    const title = document.createElement("strong");
    title.textContent = job.title;
    const detail = document.createElement("p");
    detail.className = "hint";
    const date = new Date((job.uploaded_at ?? job.created_at) * 1000).toLocaleString();
    detail.textContent = [job.filename, job.channel.name, date, states[job.state]].filter(Boolean).join(" · ");
    row.append(title, detail);
    if (!["recorded", "removed"].includes(job.state)) {
      const transfer = document.createElement("p");
      transfer.className = "hint";
      transfer.textContent = `${bytes.format(job.bytes)} / ${bytes.format(job.total)} bytes confirmed by YouTube`;
      row.append(transfer);
      if (["uploading", "paused", "queued", "interrupted"].includes(job.state)) {
        const progress = document.createElement("progress");
        progress.max = job.total;
        progress.value = job.bytes;
        progress.setAttribute("aria-label", `Confirmed upload bytes for ${job.title}`);
        row.append(progress);
      }
    }
    const publishing = document.createElement("p");
    publishing.className = "hint";
    publishing.textContent = [
      `Requested visibility: ${job.requested_visibility}`,
      job.actual_visibility && `YouTube visibility: ${job.actual_visibility}`,
      job.processing && `Processing: ${job.processing}`,
      job.youtube_status && `YouTube upload status: ${job.youtube_status}`,
    ].filter(Boolean).join(" · ");
    row.append(publishing);
    if (job.error) {
      const error = document.createElement("p");
      error.className = "hint";
      error.textContent = job.error;
      row.append(error);
    }
    const actions = document.createElement("div");
    actions.className = "studio-actions";
    if (job.url) actions.append(jobLink("Open on YouTube", job.url), jobLink("Open in Studio", job.studio_url));
    if (job.state === "uploaded" || job.state === "verification_pending") {
      actions.append(jobButton("Check YouTube status", async () => {
        await api(`/uploads/${job.id}/refresh`, "POST");
        await refreshJobs();
      }));
    } else if (["uploading", "queued"].includes(job.state)) {
      actions.append(jobButton("Pause upload", async () => {
        const result = await api(`/uploads/${job.id}/pause`, "POST");
        message.textContent = result.message;
        await refreshJobs();
      }));
    } else if (["paused", "interrupted", "uncertain"].includes(job.state)) {
      actions.append(jobButton(job.state === "uncertain" ? "Review and check session" : "Review to resume",
        () => restoreReview(job)));
    }
    if (actions.childElementCount) row.append(actions);
    return row;
  }

  function renderJobs(id, jobs, empty) {
    const list = get(id);
    const signature = JSON.stringify(jobs);
    if (list.dataset.signature === signature) return;
    list.dataset.signature = signature;
    list.replaceChildren(...jobs.map(renderJob));
    if (!jobs.length) list.textContent = empty;
  }

  function refreshJobs() {
    if (jobsRequest) return jobsRequest;
    jobsRequest = api("/uploads").then(({ uploads }) => {
      const complete = (job) => ["uploaded", "recorded", "removed"].includes(job.state);
      renderJobs("queue", uploads.filter((job) => !complete(job)), "No pending uploads.");
      renderJobs("history", uploads.filter(complete), "No verified uploads yet.");
      const restricted = uploads.filter((job) => job.channel.id === account.channel?.id && (
        job.error_code === "visibility" || job.actual_visibility === "private"
      )).map((job) => job.requested_visibility).filter((visibility) => visibility !== "private");
      account.restricted = [...new Set([...(account.restricted || []), ...restricted])];
      updateDestination();
    }).finally(() => { jobsRequest = null; });
    return jobsRequest;
  }

  get("remove").addEventListener("click", async () => {
    const id = selected.id;
    if (!window.confirm("Remove this local Studio MP4 and draft? Any pending upload for this copy will be cancelled.")) return;
    try {
      await api(`/clips/${id}`, "DELETE");
      if (selected?.id === id) {
        invalidateConfirmation();
        selected = null;
        get("review").hidden = true;
        get("video").removeAttribute("src");
        get("video").load();
        history.replaceState(history.state, "", "/youtube");
      }
      draftList = draftList.filter((draft) => draft.id !== id);
      renderList();
      message.textContent = "Local Studio copy removed.";
      await refreshJobs();
    } catch (error) {
      report(error);
    }
  });

  document.querySelectorAll("[data-studio-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        const field = button.dataset.studioCopy;
        const metadata = readMetadata();
        const value = Array.isArray(metadata[field])
          ? metadata[field].join(field === "tags" ? ", " : " ")
          : metadata[field];
        await navigator.clipboard.writeText(value);
        message.textContent = `Copied ${field}.`;
      } catch {
        message.textContent = "Could not use the clipboard. Select and copy the metadata from the review form.";
      }
    });
  });
  if (location.pathname === "/youtube") activate().catch(report);
  else if (desktopOAuth) checkBranding().catch(() => {});

  if (desktopOAuth) {
    setInterval(() => {
      if (location.pathname === "/youtube" && !document.hidden) refreshJobs().catch(report);
    }, 1600);
  }
})();
