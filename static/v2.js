/* Clipzy AI V2 Controllers: Trend Radar, Planner & Analytics, Long Highlight 16:9, Optional Instagram */
(function () {
  function provenanceClass(prov) {
    if (prov === "live") return "v2-badge v2-badge-live";
    if (prov === "cached") return "v2-badge v2-badge-cached";
    if (prov === "local") return "v2-badge v2-badge-local";
    return "v2-badge v2-badge-est";
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  // --- Phase 5: Trend Radar ---
  const trCategory = document.getElementById("trend-category");
  const trRegion = document.getElementById("trend-region");
  const trQuery = document.getElementById("trend-query");
  const trRefresh = document.getElementById("trend-refresh-btn");
  const trProvBadge = document.getElementById("trend-provenance-badge");
  const trSources = document.getElementById("trend-sources-health");
  const trErrors = document.getElementById("trend-errors");
  const trRecsGrid = document.getElementById("trend-recs-grid");
  const trItemsGrid = document.getElementById("trend-items-grid");
  const trHistory = document.getElementById("trend-history-list");

  document.getElementById("youtube-research-run").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const status = document.getElementById("youtube-research-status");
    const results = document.getElementById("youtube-research-results");
    const topic = document.getElementById("youtube-research-topic").value.trim();
    button.disabled = true;
    status.textContent = "Loading YouTube observations…";
    results.replaceChildren();
    try {
      const response = await fetch("/api/trends/youtube", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({region: trRegion.value, topic}),
      });
      const data = await response.json();
      if (!response.ok) throw new Error("Could not query YouTube.");
      const label = data.mode === "search" ? "Recent videos ordered by views" : "Regional most-popular chart";
      status.textContent = data.provenance === "unavailable" ? data.notice :
        `YouTube · ${label} · ${data.provenance} · ${data.fetched_iso}${data.notice ? ` · ${data.notice}` : ""}`;
      for (const video of data.items) {
        const item = document.createElement("li");
        const link = document.createElement("a");
        link.href = video.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = video.title;
        const detail = document.createTextNode(` · ${video.channel} · ${video.published.slice(0, 10)}`);
        item.append(link, detail);
        results.append(item);
      }
      if (data.provenance !== "unavailable" && !data.items.length) {
        status.textContent += " · No matching videos";
      }
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  async function loadTrends(forceRefresh = false) {
    if (!trCategory) return;
    trRefresh.disabled = true;
    try {
      const qs = new URLSearchParams({
        category: trCategory.value,
        region: trRegion.value,
        query: trQuery.value.trim(),
        refresh: forceRefresh ? "1" : "0",
      });
      const res = await fetch(`/api/trends?${qs.toString()}`);
      const data = await res.json();
      trProvBadge.className = provenanceClass(data.provenance);
      trProvBadge.textContent = `${(data.provenance || "cached").toUpperCase()} · ${data.fetched_iso || ""}`;

      trSources.replaceChildren();
      for (const s of data.sources || []) {
        const b = el("span", s.state === "ready" ? "v2-badge v2-badge-live" : "v2-badge v2-badge-est", `${s.name}: ${s.state} (${s.quota_used_today}/${s.quota_daily_limit})`);
        b.title = s.last_error || s.license || "";
        trSources.append(b);
      }

      if ((data.errors || []).length) {
        trErrors.textContent = `Source notices: ${data.errors.join(" | ")}`;
        trErrors.hidden = false;
      } else {
        trErrors.hidden = true;
      }

      trRecsGrid.replaceChildren();
      for (const r of data.recommendations || []) {
        const card = el("div", "v2-card-item");
        const top = el("div", "v2-row");
        top.append(el("span", provenanceClass(r.provenance), r.provenance), el("span", "v2-badge", `Workflow: ${r.suggested_workflow}`), el("span", "v2-badge", `Occ: ${r.opportunity_score}/100`));
        const title = el("strong", "", r.topic);
        const hook = el("div", "hint", `Hook (Hinglish): ${r.hook_hinglish}`);
        const why = el("div", "hint", r.rationale);
        const actions = el("div", "v2-row");
        const planBtn = el("button", "btn-secondary", "Send to Planner");
        planBtn.type = "button";
        planBtn.addEventListener("click", async () => {
          await fetch("/api/planner/items", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              title: r.topic,
              topic: r.topic,
              format_type: r.suggested_workflow === "compare" ? "compare" : (r.suggested_workflow === "long_highlight" ? "long_highlight" : "short"),
              status: "idea",
              trend_topic: r.topic,
              notes: r.hook_hinglish,
            }),
          });
          planBtn.textContent = "Saved to Planner";
          planBtn.disabled = true;
        });
        actions.append(planBtn);
        card.append(top, title, hook, why, actions);
        trRecsGrid.append(card);
      }
      if (!(data.recommendations || []).length) {
        trRecsGrid.append(el("p", "hint", "No recommendations available yet. Click Refresh Live Feeds."));
      }

      trItemsGrid.replaceChildren();
      for (const item of data.items || []) {
        const card = el("div", "v2-card-item");
        const top = el("div", "v2-row");
        top.append(
          el("span", provenanceClass(item.provenance), item.provenance),
          el("span", "v2-badge", `Opp ${item.opportunity_score}`),
          el("span", "v2-badge", `Conf ${item.confidence_score}`),
          el("span", "v2-badge v2-badge-est", `Comp (Est): ${item.competition_label}`)
        );
        const link = el("strong", "", item.topic);
        const inputs = item.score_inputs || {};
        const detail = el("div", "hint", `Inputs — traffic: ${inputs.approx_traffic || 0}, relevance: ${inputs.relevance || 0}, feeds: ${inputs.source_count || 0}`);
        card.append(top, link, detail);
        trItemsGrid.append(card);
      }

      trHistory.replaceChildren();
      const hist = data.history || [];
      if (!hist.length) {
        trHistory.textContent = "No snapshots stored yet.";
      } else {
        for (const h of hist) {
          trHistory.append(el("div", "", `${h.fetched_iso} · ${h.region}/${h.category} (${h.provenance}, ${h.item_count} topics) — Top: ${h.top_topic}`));
        }
      }
    } catch (err) {
      if (trErrors) {
        trErrors.textContent = `Could not load trends: ${err.message}`;
        trErrors.hidden = false;
      }
    } finally {
      trRefresh.disabled = false;
    }
  }

  if (trRefresh) {
    trRefresh.addEventListener("click", () => loadTrends(true));
    trCategory.addEventListener("change", () => loadTrends(false));
    trRegion.addEventListener("change", () => loadTrends(false));
  }

  // --- Phase 6: Content Planner & Channel Analytics ---
  const plBanner = document.getElementById("planner-reminders-banner");
  const plRemList = document.getElementById("planner-reminders-list");
  const plAddForm = document.getElementById("planner-add-form");
  const plTitle = document.getElementById("plan-title");
  const plFormat = document.getElementById("plan-format");
  const plDate = document.getElementById("plan-date");
  const plNotes = document.getElementById("plan-notes");
  const plWarn = document.getElementById("planner-warning");
  const plGoalsForm = document.getElementById("planner-goals-form");
  const plDaily = document.getElementById("goal-daily");
  const plWeekly = document.getElementById("goal-weekly");
  const plTime = document.getElementById("goal-time");
  const plIcsBtn = document.getElementById("planner-ics-btn");
  const plList = document.getElementById("planner-items-list");
  const anProv = document.getElementById("analytics-prov-badge");
  const anRefresh = document.getElementById("analytics-refresh-btn");
  const anCards = document.getElementById("analytics-cards");
  const anRecs = document.getElementById("analytics-recs");
  const anMissing = document.getElementById("analytics-missing");

  async function loadPlanner() {
    if (!plList) return;
    const res = await fetch("/api/planner");
    const data = await res.json();
    if (plIcsBtn) plIcsBtn.href = `/api/planner/export.ics?channel_id=${encodeURIComponent(data.channel_id || "")}`;
    if (data.goals) {
      plDaily.value = data.goals.daily_limit;
      plWeekly.value = data.goals.weekly_limit;
      plTime.value = data.goals.preferred_time || "18:00";
    }
    const rems = data.reminders || [];
    plBanner.hidden = rems.length === 0;
    plRemList.replaceChildren(...rems.map((r) => el("div", "", `${r.scheduled_date} ${r.preferred_time} — ${r.title} (${r.format_type})`)));

    plList.replaceChildren();
    for (const it of data.items || []) {
      const card = el("div", "v2-card-item");
      const meta = el("div", "v2-row");
      meta.append(el("span", "v2-badge", it.format_type), el("span", "v2-badge", it.status), el("span", "hint", it.scheduled_date || "Unscheduled"));
      const title = el("strong", "", it.title);
      const notes = el("div", "hint", it.notes || "");
      const row = el("div", "v2-row");
      const sel = document.createElement("select");
      sel.className = "input-control";
      sel.style.maxWidth = "130px";
      for (const s of ["idea", "planned", "ready", "uploaded"]) {
        const o = document.createElement("option");
        o.value = s;
        o.textContent = s;
        if (s === it.status) o.selected = true;
        sel.append(o);
      }
      sel.addEventListener("change", async () => {
        await fetch(`/api/planner/items/${encodeURIComponent(it.id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ channel_id: it.channel_id, status: sel.value }),
        });
        loadPlanner();
      });
      const delBtn = el("button", "btn-secondary", "Delete");
      delBtn.type = "button";
      delBtn.addEventListener("click", async () => {
        await fetch(`/api/planner/items/${encodeURIComponent(it.id)}?channel_id=${encodeURIComponent(it.channel_id)}`, { method: "DELETE" });
        loadPlanner();
      });
      row.append(sel, delBtn);
      card.append(meta, title, notes, row);
      plList.append(card);
    }
    if (!(data.items || []).length) {
      plList.append(el("p", "hint", "No planned videos for this channel yet."));
    }
  }

  async function loadAnalytics(forceRefresh = false) {
    if (!anCards) return;
    const res = await fetch(`/api/analytics?refresh=${forceRefresh ? "1" : "0"}`);
    const data = await res.json();
    anProv.className = provenanceClass(data.provenance);
    anProv.textContent = `${(data.provenance || "local").toUpperCase()} · ${data.channel_id}`;

    anCards.replaceChildren();
    const loc = data.local_telemetry || {};
    const localCard = el("div", "v2-card-item");
    localCard.append(
      el("span", "v2-badge v2-badge-local", "LOCAL TELEMETRY"),
      el("strong", "", `Drafts: ${loc.retained_drafts_count || 0} · Recorded Uploads: ${loc.channel_uploads_completed || 0}`),
      el("div", "hint", `Channel scope: ${data.channel_id}`)
    );
    anCards.append(localCard);

    if (data.youtube_stats) {
      const yt = data.youtube_stats;
      const ytCard = el("div", "v2-card-item");
      ytCard.append(
        el("span", provenanceClass(data.provenance), `YOUTUBE (${data.provenance})`),
        el("strong", "", yt.channel_title || data.channel_id),
        el("div", "hint", `Subscribers: ${yt.subscriber_count ?? "unavailable"} · Views: ${yt.view_count ?? "unavailable"} · Videos: ${yt.video_count ?? "unavailable"}`)
      );
      anCards.append(ytCard);
      for (const video of data.recent_videos || []) {
        const videoCard = el("div", "v2-card-item");
        videoCard.append(
          el("span", "v2-badge", "YOUTUBE"),
          el("strong", "", video.title),
          el("div", "hint", `Views: ${video.views ?? "unavailable"} · Likes: ${video.likes ?? "unavailable"} · Comments: ${video.comments ?? "unavailable"}`)
        );
        anCards.append(videoCard);
      }
    }

    anRecs.replaceChildren();
    for (const r of data.recommendations || []) {
      const c = el("div", "v2-card-item");
      c.append(el("strong", "", r.title), el("div", "hint", r.detail));
      anRecs.append(c);
    }

    anMissing.replaceChildren();
    for (const m of data.missing_metrics || []) {
      anMissing.append(el("div", "", `• ${m.metric} (${m.status}): ${m.reason}`));
    }
  }

  if (plAddForm) {
    plAddForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      plWarn.hidden = true;
      const res = await fetch("/api/planner/items", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: plTitle.value.trim(),
          format_type: plFormat.value,
          scheduled_date: plDate.value,
          status: plDate.value ? "planned" : "idea",
          notes: plNotes.value.trim(),
        }),
      });
      const out = await res.json();
      if (!res.ok) {
        plWarn.textContent = out.detail || "Could not add item.";
        plWarn.hidden = false;
        return;
      }
      if (out.cadence_warning) {
        plWarn.textContent = out.cadence_warning;
        plWarn.hidden = false;
      }
      plTitle.value = "";
      plNotes.value = "";
      await loadPlanner();
    });
  }

  if (plGoalsForm) {
    plGoalsForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      await fetch("/api/planner/goals", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          daily_limit: Number(plDaily.value || 2),
          weekly_limit: Number(plWeekly.value || 7),
          preferred_time: plTime.value || "18:00",
        }),
      });
      await loadPlanner();
    });
  }

  if (anRefresh) {
    anRefresh.addEventListener("click", () => loadAnalytics(true));
  }

  // --- Phase 7: Long Highlight Horizontal 16:9 ---
  const lhBtn = document.getElementById("lh-generate-btn");
  const lhSegs = document.getElementById("lh-segments");
  const lhDur = document.getElementById("lh-seg-dur");
  const lhRes = document.getElementById("lh-resolution");
  const lhStatus = document.getElementById("lh-status-text");
  const lhErr = document.getElementById("lh-error");
  const lhResult = document.getElementById("lh-result");
  const lhVideo = document.getElementById("lh-video");
  const lhDl = document.getElementById("lh-download");
  const lhCopy = document.getElementById("lh-copy-chapters");
  const lhBadge = document.getElementById("lh-quality-badge");
  const lhPre = document.getElementById("lh-chapters-pre");
  let lhPoll = null;

  function renderLongResult(st) {
    if (!st) return;
    lhStatus.textContent = st.message ? `${st.message} (${Math.round((st.progress || 0) * 100)}%)` : "";
    if (st.status === "failed") {
      lhErr.textContent = st.error || "Long highlight failed.";
      lhErr.hidden = false;
      lhBtn.disabled = false;
      if (lhPoll) { clearInterval(lhPoll); lhPoll = null; }
      return;
    }
    if (st.status === "completed" && (st.clips || []).length) {
      const c = st.clips[0];
      lhVideo.src = c.preview_url;
      lhDl.href = c.download_url;
      lhDl.setAttribute("download", c.filename);
      lhPre.textContent = c.chapters_text || "";
      const qr = c.quality_review || {};
      lhBadge.className = qr.status === "passed" ? "v2-badge v2-badge-live" : "v2-badge v2-badge-est";
      lhBadge.textContent = `Quality: ${qr.status || "checked"} (${c.resolution})`;
      lhResult.hidden = false;
      lhBtn.disabled = false;
      if (lhPoll) { clearInterval(lhPoll); lhPoll = null; }
    }
  }

  if (lhBtn) {
    lhBtn.addEventListener("click", async () => {
      lhErr.hidden = true;
      const ytEl = document.getElementById("youtube_url");
      const fileEl = document.getElementById("video_file");
      const pathEl = document.getElementById("local_path");
      const fd = new FormData();
      const cloudUrl = document.getElementById("tab-upload").getAttribute("aria-selected") === "true"
        ? document.getElementById("cloud-mp4-url").value.trim() : "";
      if (cloudUrl) fd.append("blob_url", cloudUrl);
      else if (fileEl && fileEl.files && fileEl.files[0]) fd.append("video_file", fileEl.files[0]);
      else if (pathEl && pathEl.value.trim()) fd.append("local_path", pathEl.value.trim());
      else if (ytEl && ytEl.value.trim()) fd.append("youtube_url", ytEl.value.trim());
      else {
        lhErr.textContent = "Paste a YouTube link or upload/select a local video above first.";
        lhErr.hidden = false;
        return;
      }
      fd.append("segment_count", lhSegs.value || "4");
      fd.append("segment_duration", lhDur.value || "20");
      fd.append("output_resolution", lhRes.value || "1080p");
      const wm = document.getElementById("create-channel-watermark");
      if (wm && wm.checked && wm.value) fd.append("watermark_channel_id", wm.value);
      const isCloud = Boolean(window.clipzyCloudMode && window.clipzyCloudMode());
      if (isCloud) fd.append("stream", "1");

      lhBtn.disabled = true;
      lhStatus.textContent = "Starting 16:9 compilation...";
      try {
        const res = await fetch("/api/long-highlight/generate", { method: "POST", body: fd });
        const ctype = (res.headers.get("content-type") || "").toLowerCase();
        if (res.ok && ctype.includes("application/x-ndjson") && window.clipzyConsumeNdjson) {
          await window.clipzyConsumeNdjson(res, renderLongResult);
          lhBtn.disabled = false;
          return;
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || "Could not start compilation.");
        if (lhPoll) clearInterval(lhPoll);
        lhPoll = setInterval(async () => {
          const sr = await fetch("/api/long-highlight/status");
          renderLongResult(await sr.json());
        }, 1200);
      } catch (err) {
        lhErr.textContent = err.message;
        lhErr.hidden = false;
        lhBtn.disabled = false;
      }
    });
    if (lhCopy) {
      lhCopy.addEventListener("click", async () => {
        if (lhPre.textContent && navigator.clipboard) {
          await navigator.clipboard.writeText(lhPre.textContent);
          lhCopy.textContent = "Copied Chapters";
          setTimeout(() => { lhCopy.textContent = "Copy YouTube Chapters"; }, 1800);
        }
      });
    }
  }

  // --- Phase 8: Optional Instagram Integration ---
  const igStatus = document.getElementById("ig-status-text");
  const igConnectForm = document.getElementById("ig-connect-form");
  const igUserInput = document.getElementById("ig-user-id");
  const igTokInput = document.getElementById("ig-access-token");
  const igDisconnect = document.getElementById("ig-disconnect-btn");
  const igPubForm = document.getElementById("ig-publish-form");
  const igVideoUrl = document.getElementById("ig-video-url");
  const igCaption = document.getElementById("ig-caption");
  const igRights = document.getElementById("ig-confirm-rights");
  const igPro = document.getElementById("ig-confirm-pro");
  const igPubResult = document.getElementById("ig-publish-result");
  const localInstagram = location.protocol === "http:" && location.hostname === "127.0.0.1";

  async function loadInstagramStatus() {
    if (!igStatus) return;
    if (!localInstagram) {
      igStatus.textContent = "Download your MP4 from Generated Clips and upload it in Instagram.";
      return;
    }
    try {
      const res = await fetch("/api/instagram/status");
      if (!res.ok) {
        igStatus.textContent = "Instagram API requires running Clipzy locally on 127.0.0.1.";
        return;
      }
      const data = await res.json();
      if (data.connected) {
        igStatus.textContent = `Connected: @${data.username} (${data.account_type}) · User ID ${data.ig_user_id}`;
        igDisconnect.hidden = false;
      } else {
        igStatus.textContent = "Not connected (optional — manual MP4 upload & caption copy always available).";
        igDisconnect.hidden = true;
      }
    } catch (_) {}
  }

  if (igConnectForm) igConnectForm.hidden = !localInstagram;
  if (igPubForm) igPubForm.hidden = !localInstagram;
  if (localInstagram && igConnectForm) {
    igConnectForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      igPubResult.textContent = "";
      const res = await fetch("/api/instagram/connect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ig_user_id: igUserInput.value.trim(), access_token: igTokInput.value.trim() }),
      });
      const out = await res.json().catch(() => ({}));
      if (!res.ok) {
        igPubResult.textContent = (out.detail && out.detail.message) || out.detail || "Could not verify Instagram account.";
        return;
      }
      igTokInput.value = "";
      await loadInstagramStatus();
    });
  }
  if (localInstagram && igDisconnect) {
    igDisconnect.addEventListener("click", async () => {
      await fetch("/api/instagram/disconnect", { method: "POST" });
      await loadInstagramStatus();
    });
  }
  if (localInstagram && igPubForm) {
    igPubForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      igPubResult.textContent = "Sending publish request...";
      const res = await fetch("/api/instagram/publish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          video_url: igVideoUrl.value.trim(),
          caption: igCaption.value,
          confirmed_rights: Boolean(igRights.checked),
          confirmed_professional: Boolean(igPro.checked),
        }),
      });
      const out = await res.json().catch(() => ({}));
      igPubResult.textContent = res.ok
        ? `Instagram status: ${out.status} ${out.media_id ? `(media ${out.media_id})` : ""}`
        : ((out.detail && out.detail.message) || out.detail || "Publish blocked.");
    });
  }

  document.addEventListener("clipzy:view", (ev) => {
    const v = ev && ev.detail;
    if (v === "trends") loadTrends(false);
    if (v === "planner") {
      loadPlanner();
      loadAnalytics(false);
    }
    if (v === "youtube") loadInstagramStatus();
  });
})();
