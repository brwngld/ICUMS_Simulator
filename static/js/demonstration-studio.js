/* The Demonstration Studio page (2026-12-03): Record → Review → Done.

   Stage switching, the simulator frame guard, and — when recording is on —
   the recording controls, the recorded-actions list, the reference UCR
   picker, and the proposed steps a stopped recording offers. Every state
   change goes to the server; the page only shows what the server says. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);

  // --- Stages ----------------------------------------------------------------
  const showStage = (stage) => {
    document.querySelectorAll("[data-stage]").forEach((section) => { section.hidden = section.dataset.stage !== stage; });
    document.querySelectorAll("[data-stepper] [data-stage-link]").forEach((link) => {
      if (link.dataset.stageLink === stage) link.setAttribute("aria-current", "step");
      else link.removeAttribute("aria-current");
    });
    const url = new URL(window.location.href);
    url.searchParams.set("stage", stage);
    url.hash = "";
    window.history.replaceState(null, "", url);
  };
  document.querySelectorAll("[data-stage-link]").forEach((link) => link.addEventListener("click", (event) => {
    event.preventDefault();
    showStage(link.dataset.stageLink);
    window.scrollTo({ top: 0 });
  }));

  const upload = document.querySelector("[data-upload-input]");
  const uploadName = document.querySelector("[data-upload-name]");
  if (upload && uploadName) upload.addEventListener("change", () => { uploadName.textContent = upload.files[0] ? upload.files[0].name : ""; });

  document.querySelectorAll("form[data-confirm-submit]").forEach((form) => {
    form.addEventListener("submit", (event) => { if (!window.confirm(form.dataset.confirmSubmit)) event.preventDefault(); });
  });
  document.addEventListener("click", (event) => {
    document.querySelectorAll("details.tp-menu[open]").forEach((menu) => { if (!menu.contains(event.target)) menu.removeAttribute("open"); });
  });

  // A wider simulator: the recording panel steps aside.
  const expand = $("studioExpand");
  if (expand) expand.addEventListener("click", () => {
    const grid = document.querySelector("[data-studio-grid]");
    const wide = grid.classList.toggle("studio-wide");
    expand.textContent = wide ? "Show the recording panel" : "Wider simulator";
  });

  // --- Simulator frame guard --------------------------------------------------
  // The frame is read-only and limited to the simulator's service areas. A
  // refused post, an off-area link or a page that forbids framing would leave
  // a dead frame; instead it goes back to the last simulator screen it showed.
  const FRAME_AREAS = ["/practical/portal/", "/practical/cargo/", "/practical/clearance/", "/practical/single-window/"];
  const FRAME_NOTICE = "That page can't open inside the studio, so the simulator went back to your last screen.";
  let simFrame = $("simulatorFrame");
  let lastFrameScreen = simFrame ? simFrame.src : "";
  let frameBouncing = false;
  let frameNotice = "";
  let refreshStatus = () => {};
  const showFrameNotice = () => {
    const status = $("recStatus");
    if (!status) return;
    status.className = "status";
    status.textContent = frameNotice;
  };
  const frameScreen = (frame) => {
    try {
      const path = frame.contentWindow.location.pathname;
      const doc = frame.contentDocument;
      if (!doc || !FRAME_AREAS.some((area) => path.startsWith(area)) || !doc.querySelector(".sim-page")) return null;
      return frame.contentWindow.location.href;
    } catch {
      return null;
    }
  };
  const loadFrame = (url) => {
    const fresh = simFrame.cloneNode(false);
    fresh.src = url;
    simFrame.replaceWith(fresh);
    simFrame = fresh;
    watchFrame(fresh);
  };
  const watchFrame = (frame) => frame.addEventListener("load", () => {
    if (frame !== simFrame) return;
    const screen = frameScreen(frame);
    if (screen) {
      lastFrameScreen = screen;
      if (frameBouncing) frameBouncing = false;
      else if (frameNotice) { frameNotice = ""; refreshStatus(); }
      return;
    }
    if (frameBouncing || !lastFrameScreen) return;
    frameBouncing = true;
    frameNotice = FRAME_NOTICE;
    showFrameNotice();
    loadFrame(lastFrameScreen);
  });
  if (simFrame) watchFrame(simFrame);
  // Reload the frame so it renders with the server's current recording state
  // (the recorder is only served to a live recording).
  const reloadFrame = () => {
    if (!simFrame) return;
    frameNotice = "";
    loadFrame(frameScreen(simFrame) || lastFrameScreen || simFrame.src);
  };

  const live = window.demonstrationRecording;
  if (!live) return;

  // --- Recording ----------------------------------------------------------------
  let state = "idle";
  let liveSession = null;
  let liveEvents = [];
  let pollTimer = null;
  // The stopped session's id, kept in page state only: stopping unbinds the
  // browser, and Review fetches its proposals afterwards. The server re-checks
  // ownership on every request, so the id itself authorizes nothing.
  let retainedSessionId = null;

  const request = (url, body) => fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Accept": "application/json", "X-CSRFToken": live.csrfToken },
    body: JSON.stringify(body || {}),
  }).then(async (response) => {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || "That didn't work. Try again.");
      error.code = data.code || "";
      throw error;
    }
    return data;
  });

  // "ucr.create_form_opened" → "Ucr create form opened"; the screen name, when
  // known, follows it.
  const readable = (code) => {
    const words = code.split(/[._]/).filter(Boolean).join(" ");
    return words.charAt(0).toUpperCase() + words.slice(1);
  };
  const eventRow = (event) => {
    const row = document.createElement("li");
    const what = document.createElement("span");
    what.textContent = readable(event.action_code || event.event_type);
    row.append(what);
    const when = new Date(event.created_at);
    const time = document.createElement("small");
    time.textContent = isNaN(when) ? "" : when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    row.append(time);
    if (event.action_code) row.title = event.action_code + (event.route_name ? ` · ${event.route_name}` : "");
    return row;
  };

  const renderControls = () => {
    $("start").disabled = state === "recording" || state === "paused";
    $("start").textContent = state === "stopped" ? "● Record again" : "● Start recording";
    $("pause").disabled = state !== "recording";
    $("pause").hidden = state === "paused";
    $("resume").hidden = state !== "paused";
    $("stop").disabled = state !== "recording" && state !== "paused";
    $("reset").disabled = state === "idle";
  };
  const renderStatus = (message) => {
    const count = liveSession ? (liveSession.event_count ?? liveEvents.length) : liveEvents.length;
    $("count").textContent = `${count} action${count === 1 ? "" : "s"}`;
    $("events").replaceChildren(...liveEvents.map(eventRow));
    const status = $("recStatus");
    if (message) { status.className = "status"; status.textContent = message; return; }
    if (frameNotice) { showFrameNotice(); return; }
    status.className = state === "recording" ? "status live" : state === "stopped" ? "status success" : "status";
    if (state === "recording") status.innerHTML = '<span class="recordingDot"></span>Recording. Do the task in the simulator.';
    else if (state === "paused") status.textContent = "Paused. Saving in the simulator waits until you resume.";
    else if (state === "stopped") status.textContent = `Recording stopped: ${count} action${count === 1 ? "" : "s"}. ${live.mode === "version" ? "Choose what's marked next." : "Review the steps next."}`;
    else status.textContent = "Not recording yet.";
  };
  const applyPayload = (data) => {
    if (data && data.session) {
      liveSession = data.session;
      liveEvents = data.events || [];
      retainedSessionId = null;
    } else {
      liveSession = null;
      if (!retainedSessionId) liveEvents = [];
    }
    state = liveSession ? liveSession.state : (retainedSessionId ? "stopped" : "idle");
    renderStatus();
    renderControls();
    schedulePolling();
    $("referenceBlock").hidden = state !== "recording";
    if (state === "recording") loadReference();
    if (state === "stopped") { if (versionMode) loadCaptured(); else loadProposals(); }
    else if (!retainedSessionId) (versionMode ? resetCaptured : resetProposals)();
  };
  const loadSession = async () => {
    try {
      const response = await fetch(live.urls.session, { headers: { "Accept": "application/json" } });
      if (!response.ok) return;
      applyPayload(await response.json());
    } catch { /* the next poll retries */ }
  };
  const schedulePolling = () => {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
    if (state === "recording" || state === "paused") pollTimer = setInterval(loadSession, 5000);
  };
  refreshStatus = () => renderStatus();

  const versionMode = live.mode === "version";

  // --- Assessment version: the values the recording saved ---------------------
  const resetCaptured = () => {
    if (!$("fromRecording")) return;
    $("fromRecording").hidden = true;
    $("capturedValues").replaceChildren();
    $("goReview").disabled = true;
  };
  const loadCaptured = async () => {
    const target = retainedSessionId;
    if (!target) return;
    try {
      const response = await fetch(live.urls.captured.replace(live.sentinel, target), { headers: { "Accept": "application/json" } });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        resetCaptured();
        retainedSessionId = null;
        state = "idle";
        renderStatus(data.error || "That recording can't be used any more.");
        renderControls();
        return;
      }
      const records = (data.records || []).filter((record) => record.fields.length);
      $("capturedSession").value = target;
      $("capturedValues").replaceChildren(...records.map((record) => {
        const group = document.createElement("fieldset");
        group.className = "tp-captured";
        const legend = document.createElement("legend");
        legend.textContent = `${record.label} · saved as ${record.status_label}`;
        group.append(legend);
        record.fields.forEach((item) => {
          const row = document.createElement("label");
          row.className = "tp-captured__row";
          const box = document.createElement("input");
          box.type = "checkbox";
          box.name = "check";
          box.value = `${record.kind}:${item.field}`;
          box.checked = true;
          const name = document.createElement("span");
          name.textContent = item.label;
          const value = document.createElement("strong");
          value.textContent = item.value === true ? "Yes" : String(item.value);
          row.append(box, name, value);
          group.append(row);
        });
        return group;
      }));
      if (!records.length) {
        const none = document.createElement("p");
        none.className = "small muted";
        none.textContent = "This recording didn't save a record. Record the task again and save it in the simulator before you stop.";
        $("capturedValues").append(none);
      }
      $("fromRecording").hidden = false;
      $("goReview").disabled = false;
    } catch { /* a reload retries */ }
  };

  // --- Proposed steps from the stopped recording ------------------------------
  const withSession = (template, id) => template.replace(live.sentinel, id);
  const reviewNote = (message, isError) => {
    const note = $("reviewStatus");
    note.hidden = !message;
    note.className = isError ? "status" : "status success";
    note.textContent = message || "";
  };
  const resetProposals = () => {
    $("fromRecording").hidden = true;
    $("proposalList").replaceChildren();
    $("captureWarnings").hidden = true;
    $("goReview").disabled = true;
    reviewNote("");
  };
  // Proposed steps, one per recorded action. The wording is the server's
  // own; it is edited after the steps are added, in the step list below.
  const proposed = new Map();
  const proposalRow = (activity, index) => {
    proposed.set(activity.id, activity);
    const row = document.createElement("li");
    row.className = "tp-proposal";
    row.dataset.proposalId = activity.id;
    if (activity.has_condition) row.dataset.hasCondition = "1";
    const head = document.createElement("label");
    head.className = "tp-proposal__head";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = true;
    box.className = "proposal-include";
    box.setAttribute("aria-label", `Include step ${index + 1}`);
    const number = document.createElement("span");
    number.className = "tp-step-num";
    number.textContent = String(index + 1);
    const body = document.createElement("span");
    body.className = "tp-course__body";
    const title = document.createElement("strong");
    title.textContent = activity.title;
    const instruction = document.createElement("small");
    instruction.textContent = activity.instruction;
    body.append(title, instruction);
    head.append(box, number, body);
    row.append(head);
    box.addEventListener("change", () => { row.classList.toggle("is-off", !box.checked); });
    return row;
  };
  const proposalGroups = (activities) => {
    const groups = [];
    activities.forEach((activity, index) => {
      const key = `${activity.screen}|${activity.section || ""}`;
      let group = groups[groups.length - 1];
      if (!group || group.key !== key) {
        const label = activity.screen_label || "Simulator";
        group = { key, label: activity.section ? `${label} › ${activity.section}` : label, rows: [] };
        groups.push(group);
      }
      group.rows.push(proposalRow(activity, index));
    });
    return groups.map((group) => {
      const details = document.createElement("details");
      details.className = "tp-step-group";
      details.open = true;
      const summary = document.createElement("summary");
      const name = document.createElement("span");
      name.className = "tp-step-group__name";
      name.textContent = group.label;
      const count = document.createElement("small");
      count.className = "muted";
      count.textContent = `${group.rows.length} step${group.rows.length === 1 ? "" : "s"}`;
      summary.append(name, count);
      const list = document.createElement("ol");
      list.className = "tp-steps tp-steps--edit";
      list.append(...group.rows);
      details.append(summary, list);
      return details;
    });
  };
  const loadProposals = async () => {
    const target = retainedSessionId;
    if (!target) return;
    try {
      const response = await fetch(withSession(live.urls.proposals, target), { headers: { "Accept": "application/json" } });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        resetProposals();
        retainedSessionId = null;
        state = "idle";
        renderStatus(data.error || "That recording can't be reviewed any more.");
        renderControls();
        return;
      }
      const activities = data.activities || [];
      const warnings = $("captureWarnings");
      warnings.replaceChildren(...(data.capture_warnings || []).map((text) => {
        const line = document.createElement("p");
        line.textContent = text;
        return line;
      }));
      warnings.hidden = !(data.capture_warnings || []).length;
      proposed.clear();
      $("proposalList").replaceChildren(...proposalGroups(activities));
      $("proposedCount").textContent = String(activities.length);
      $("fromRecording").hidden = !activities.length;
      $("goReview").disabled = !activities.length;
      reviewNote("");
    } catch { /* a reload retries */ }
  };
  $("goReview").addEventListener("click", () => showStage("review"));
  if (!versionMode) $("applyProposals").addEventListener("click", async () => {
    const target = retainedSessionId;
    if (!target) return;
    const activities = [...document.querySelectorAll("#proposalList .tp-proposal")]
      .filter((row) => row.querySelector(".proposal-include").checked)
      .map((row) => {
        const activity = proposed.get(row.dataset.proposalId);
        return {
          proposal_id: activity.id,
          title: activity.title,
          instruction: activity.instruction,
          outcome: activity.outcome,
          hint: "",
          with_condition: Boolean(activity.has_condition),
        };
      });
    if (!activities.length) { reviewNote("Tick at least one step to add.", true); return; }
    const replace = $("replaceSteps");
    $("applyProposals").disabled = true;
    try {
      const data = await request(withSession(live.urls.convert, target), { activities, replace: Boolean(replace && replace.checked) });
      window.location.assign(data.lesson_url || live.reviewUrl);
    } catch (error) {
      reviewNote(error.message, true);
      $("applyProposals").disabled = false;
    }
  });

  // --- Lifecycle controls -----------------------------------------------------
  const control = (url, body) => async () => {
    if (!liveSession && url !== live.urls.start) return;
    try {
      let data;
      try {
        data = await request(url, body());
      } catch (error) {
        if (error.code !== "stale_session") throw error;
        // A save inside the frame moved the session on since the last poll:
        // refresh and try once more with what the server says now.
        await loadSession();
        if (!liveSession) throw error;
        data = await request(url, body());
      }
      if (data && data.session && data.session.state === "stopped") retainedSessionId = data.session.id;
      else if (data && data.session) retainedSessionId = null;
      await loadSession();
      if ((url === live.urls.start || url === live.urls.resume) && state === "recording") reloadFrame();
    } catch (error) {
      renderStatus(error.message);
      renderControls();
      if (error.code === "session_idle" || error.code === "no_active_session") await loadSession();
    }
  };
  const versioned = () => ({ session_id: liveSession && liveSession.id, version: liveSession && liveSession.version });
  $("start").addEventListener("click", control(live.urls.start, () => ({})));
  $("pause").addEventListener("click", control(live.urls.pause, versioned));
  $("resume").addEventListener("click", control(live.urls.resume, versioned));
  $("stop").addEventListener("click", control(live.urls.stop, versioned));
  $("reset").addEventListener("click", async () => {
    const target = liveSession ? liveSession.id : retainedSessionId;
    if (!target) return;
    if (!window.confirm("Discard this recording? What it recorded is deleted now.")) return;
    try {
      await request(live.urls.discard, { session_id: target });
      retainedSessionId = null;
      await loadSession();
    } catch (error) {
      renderStatus(error.message);
      renderControls();
    }
  });

  // --- Start from: a new UCR, or one made before ----------------------------------
  const referenceNote = (message) => {
    const note = $("referenceStatus");
    note.hidden = !message;
    note.textContent = message || "";
  };
  const renderSelectedReference = (selected) => {
    const line = $("referenceSelected");
    if (!selected) {
      line.hidden = true;
      line.textContent = "";
      $("referenceChoice").hidden = false;
      return;
    }
    $("referenceChoice").hidden = true;
    line.hidden = false;
    line.textContent = `${selected.intent === "continue" ? "Continuing" : "Copying values from"} ${selected.number} (${selected.status}) `;
    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "btn btn--quiet btn--sm";
    clear.textContent = "Change";
    clear.addEventListener("click", async () => {
      try {
        await request(live.urls.referenceClear, {});
        await loadReference();
      } catch (error) {
        referenceNote(error.message);
      }
    });
    line.append(clear);
  };
  const renderReferenceOptions = (options) => {
    const list = $("referenceList");
    list.hidden = false;
    list.replaceChildren(...options.map((option) => {
      const row = document.createElement("div");
      row.className = "tp-reference__row";
      const label = document.createElement("span");
      label.className = "small";
      label.textContent = `${option.ucr_no || option.temp_no} · ${option.status} · ${option.exporter_name || option.regime}`;
      row.append(label);
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "btn btn--secondary btn--sm";
      copy.textContent = "Copy values";
      copy.addEventListener("click", () => pickReference(option.id, "copy"));
      row.append(copy);
      if (option.status === "draft") {
        const cont = document.createElement("button");
        cont.type = "button";
        cont.className = "btn btn--secondary btn--sm";
        cont.textContent = "Continue it";
        cont.addEventListener("click", () => pickReference(option.id, "continue"));
        row.append(cont);
      }
      return row;
    }));
  };
  const pickReference = async (recordId, intent) => {
    try {
      const data = await request(live.urls.referenceSelect, { record_id: recordId, intent });
      renderSelectedReference(data.selected);
      referenceNote("");
      $("referenceList").hidden = true;
    } catch (error) {
      referenceNote(error.message);
    }
  };
  const loadReference = async () => {
    try {
      const response = await fetch(live.urls.reference, { headers: { "Accept": "application/json" } });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) return;
      renderSelectedReference(data.selected);
      if (!data.selected && data.options && data.options.length) renderReferenceOptions(data.options);
      else if (!data.selected) $("referenceList").hidden = true;
    } catch { /* keeps its last known state */ }
  };
  $("referenceNew").addEventListener("click", async () => {
    try {
      await request(live.urls.referenceClear, {});
      $("referenceList").hidden = true;
      referenceNote("The simulator starts a new UCR.");
    } catch (error) {
      referenceNote(error.message);
    }
  });
  $("referencePick").addEventListener("click", loadReference);

  loadSession();
})();
