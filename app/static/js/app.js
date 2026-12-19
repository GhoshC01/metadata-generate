(() => {
  const STORAGE_KEY = "metafile_session";
  const UPLOAD_GAP_MS = 1000;
  const DEFAULT_SESSION_HOURS = 8;
  const META_FIELDS = [
    "Department Name",
    "Sub Department Name",
    "Folder Name",
    "FILE NAME",
    "File No",
    "Keyword",
    "Year",
    "additional key words",
    "Category Name",
    "Page No",
    "RECORD NO",
  ];

  const FILTER_TITLES = {
    all: "All files",
    processing: "Processing",
    completed: "Completed",
    failed: "Failed",
  };

  const FILTER_HINTS = {
    all: "Every uploaded PDF — click a completed file to edit metadata.",
    processing: "Queued and in-progress jobs (FIFO).",
    completed: "Finished PDFs with metadata ready to edit.",
    failed: "Failed jobs — retry or delete.",
  };

  const els = {
    apiKey: document.getElementById("apiKey"),
    fileList: document.getElementById("fileList"),
    fileEmpty: document.getElementById("fileEmpty"),
    filesTitle: document.getElementById("filesTitle"),
    filesHint: document.getElementById("filesHint"),
    dropzone: document.getElementById("dropzone"),
    fileInput: document.getElementById("fileInput"),
    browseBtn: document.getElementById("browseBtn"),
    uploadStatus: document.getElementById("uploadStatus"),
    healthPill: document.getElementById("healthPill"),
    toast: document.getElementById("toast"),
    countAll: document.getElementById("countAll"),
    countProcessing: document.getElementById("countProcessing"),
    countCompleted: document.getElementById("countCompleted"),
    countFailed: document.getElementById("countFailed"),
    inboxMeter: document.getElementById("inboxMeter"),
    metaModal: document.getElementById("metaModal"),
    metaForm: document.getElementById("metaForm"),
    metaFileLabel: document.getElementById("metaFileLabel"),
    metaSaveBtn: document.getElementById("metaSaveBtn"),
    metaDownloadBtn: document.getElementById("metaDownloadBtn"),
    metaDeleteBtn: document.getElementById("metaDeleteBtn"),
    metaCloseBtn: document.getElementById("metaCloseBtn"),
    excelPreview: document.getElementById("excelPreview"),
    excelEmpty: document.getElementById("excelEmpty"),
    excelHint: document.getElementById("excelHint"),
    excelNavCount: document.getElementById("excelNavCount"),
    downloadAllBtn: document.getElementById("downloadAllBtn"),
    keyGate: document.getElementById("keyGate"),
    sessionBar: document.getElementById("sessionBar"),
    sessionLabel: document.getElementById("sessionLabel"),
    loginBtn: document.getElementById("loginBtn"),
    logoutBtn: document.getElementById("logoutBtn"),
    refreshBtn: document.getElementById("refreshBtn"),
    pageUpload: document.getElementById("pageUpload"),
    pageFiles: document.getElementById("pageFiles"),
    pageExcel: document.getElementById("pageExcel"),
  };

  let jobs = [];
  let filter = "all";
  let currentPage = "upload";
  let selectedId = null;
  let toastTimer = null;
  let inboxCount = 0;
  let inboxLimit = 15;
  let uploading = false;
  let lastJobsSignature = "";
  let editingJobId = null;
  let sessionHours = DEFAULT_SESSION_HOURS;
  let sessionTimer = null;
  let activePollTimer = null;
  let cachedKey = "";

  function readSession() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      const data = JSON.parse(raw);
      if (!data?.key || !data?.expiresAt) return null;
      if (Date.now() >= Number(data.expiresAt)) {
        localStorage.removeItem(STORAGE_KEY);
        return null;
      }
      return data;
    } catch {
      localStorage.removeItem(STORAGE_KEY);
      return null;
    }
  }

  function writeSession(key) {
    const expiresAt = Date.now() + sessionHours * 60 * 60 * 1000;
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ key, expiresAt }));
    cachedKey = key;
    return expiresAt;
  }

  function clearSession() {
    localStorage.removeItem(STORAGE_KEY);
    cachedKey = "";
  }

  function apiKey() {
    const session = readSession();
    if (session?.key) {
      cachedKey = session.key;
      return session.key;
    }
    return (cachedKey || els.apiKey.value || "").trim();
  }

  function headers(json = false) {
    const h = { "X-API-Key": apiKey() };
    if (json) h["Content-Type"] = "application/json";
    return h;
  }

  function formatRemaining(expiresAt) {
    const ms = Math.max(0, expiresAt - Date.now());
    const totalMin = Math.floor(ms / 60000);
    const h = Math.floor(totalMin / 60);
    const m = totalMin % 60;
    if (h > 0) return `${h}h ${m}m left`;
    return `${m}m left`;
  }

  function showLoggedOut() {
    els.keyGate.hidden = false;
    els.sessionBar.hidden = true;
    els.apiKey.value = "";
    if (sessionTimer) {
      clearInterval(sessionTimer);
      sessionTimer = null;
    }
  }

  function showLoggedIn(expiresAt) {
    els.keyGate.hidden = true;
    els.sessionBar.hidden = false;
    els.sessionLabel.textContent = `Session · ${formatRemaining(expiresAt)}`;
    if (sessionTimer) clearInterval(sessionTimer);
    sessionTimer = setInterval(() => {
      const session = readSession();
      if (!session) {
        logout("Session expired. Enter API key again.");
        return;
      }
      els.sessionLabel.textContent = `Session · ${formatRemaining(session.expiresAt)}`;
    }, 30000);
  }

  async function login() {
    const key = (els.apiKey.value || "").trim();
    if (!key) {
      showToast("Enter API key");
      els.apiKey.focus();
      return;
    }
    cachedKey = key;
    try {
      await api("/api/health", { headers: { "X-API-Key": key } });
    } catch (err) {
      cachedKey = "";
      showToast(err.message || "Invalid API key");
      return;
    }
    const expiresAt = writeSession(key);
    showLoggedIn(expiresAt);
    lastJobsSignature = "";
    els.uploadStatus.textContent = "";
    await refreshHealth();
    await refreshJobs();
    showToast(`Unlocked · session ${sessionHours}h`);
  }

  function logout(message) {
    clearSession();
    jobs = [];
    selectedId = null;
    editingJobId = null;
    lastJobsSignature = "";
    stopActivePolling();
    hideMetadataEditor();
    showLoggedOut();
    renderAll();
    els.healthPill.textContent = "API key required";
    els.healthPill.className = "health-pill degraded";
    els.uploadStatus.textContent = message || "Logged out.";
    if (message) showToast(message);
  }

  function showToast(message) {
    els.toast.hidden = false;
    els.toast.textContent = message;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      els.toast.hidden = true;
    }, 3200);
  }

  async function api(path, options = {}) {
    const res = await fetch(path, options);
    let body = null;
    const contentType = res.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      try {
        body = await res.json();
      } catch {
        body = null;
      }
    } else if (!res.ok) {
      body = null;
    } else {
      return res;
    }
    if (!res.ok) {
      if (res.status === 401 && path !== "/api/health") {
        logout("Session invalid. Enter API key again.");
      }
      const detail = body?.detail || res.statusText || "Request failed";
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return body;
  }

  function stageLabel(stage, status) {
    if (status === "queued") return "Queued in inbox (FIFO)";
    const map = {
      ocr: "OCR",
      embedding: "Embeddings",
      retrieval: "Retrieval",
      llm: "LLM extraction",
      validation: "Validation",
      completed: "Completed",
      failed: "Failed",
      processing: "Processing",
    };
    return map[stage] || stage || status;
  }

  function matchesFilter(job) {
    if (filter === "all") return true;
    if (filter === "processing") return job.status === "queued" || job.status === "processing";
    return job.status === filter;
  }

  function canDelete(job) {
    return job.status === "queued" || job.status === "failed" || job.status === "completed";
  }

  function updateInboxMeter() {
    if (!els.inboxMeter) return;
    els.inboxMeter.textContent = `Inbox ${inboxCount} / ${inboxLimit}`;
    els.inboxMeter.classList.toggle("is-full", inboxCount >= inboxLimit);
  }

  function setPage(page, nextFilter) {
    if (page === "excel") currentPage = "excel";
    else if (page === "files") currentPage = "files";
    else currentPage = "upload";

    if (currentPage === "files" && nextFilter) {
      filter = nextFilter;
    }

    els.pageUpload.hidden = currentPage !== "upload";
    els.pageFiles.hidden = currentPage !== "files";
    els.pageExcel.hidden = currentPage !== "excel";
    els.pageUpload.classList.toggle("is-active", currentPage === "upload");
    els.pageFiles.classList.toggle("is-active", currentPage === "files");
    els.pageExcel.classList.toggle("is-active", currentPage === "excel");

    document.querySelectorAll(".page-btn").forEach((btn) => {
      const btnPage = btn.dataset.page || "upload";
      const btnFilter = btn.dataset.filter || "";
      const active =
        btnPage === currentPage &&
        (btnPage !== "files" || btnFilter === filter);
      btn.classList.toggle("is-active", active);
    });

    if (currentPage === "files") {
      if (els.filesTitle) els.filesTitle.textContent = FILTER_TITLES[filter] || "All files";
      if (els.filesHint) els.filesHint.textContent = FILTER_HINTS[filter] || FILTER_HINTS.all;
      renderFiles();
    }
  }

  function selectJob(jobId, { openModal = true } = {}) {
    selectedId = jobId;
    const job = jobs.find((j) => j.job_id === jobId);
    renderFiles();
    renderExcelPreview();
    if (job && job.status === "completed" && job.metadata) {
      if (openModal) showMetadataEditor(job);
    } else if (openModal) {
      hideMetadataEditor();
    }
  }

  function hideMetadataEditor() {
    editingJobId = null;
    els.metaModal.hidden = true;
    els.metaForm.innerHTML = "";
    document.body.classList.remove("modal-open");
  }

  function showMetadataEditor(job) {
    editingJobId = job.job_id;
    els.metaModal.hidden = false;
    document.body.classList.add("modal-open");
    els.metaFileLabel.textContent = `${job.file_name || "document.pdf"} · ${job.job_id}`;
    els.metaForm.innerHTML = "";
    const meta = job.metadata || {};
    for (const field of META_FIELDS) {
      const wrap = document.createElement("div");
      wrap.className = "meta-field" + (field === "additional key words" || field === "Keyword" ? " full" : "");
      const id = `meta-${field.replace(/\s+/g, "-")}`;
      const value = meta[field] == null ? "" : String(meta[field]);
      const isLong = field === "additional key words" || field === "Keyword";
      wrap.innerHTML = `
        <label for="${id}">${escapeHtml(field)}</label>
        ${
          isLong
            ? `<textarea id="${id}" name="${escapeHtml(field)}" rows="2">${escapeHtml(value)}</textarea>`
            : `<input id="${id}" name="${escapeHtml(field)}" type="text" value="${escapeAttr(value)}" />`
        }
      `;
      els.metaForm.appendChild(wrap);
    }
  }

  function readMetadataForm() {
    const out = {};
    for (const field of META_FIELDS) {
      const el = els.metaForm.querySelector(`[name="${CSS.escape(field)}"]`);
      let value = el ? el.value.trim() : "";
      if (field === "Page No") {
        out[field] = value === "" ? null : Number(value);
        if (value !== "" && Number.isNaN(out[field])) out[field] = null;
      } else {
        out[field] = value === "" ? null : value;
      }
    }
    return out;
  }

  function updateNavCounts() {
    const processing = jobs.filter((j) => j.status === "queued" || j.status === "processing");
    const completed = jobs.filter((j) => j.status === "completed");
    const failed = jobs.filter((j) => j.status === "failed");
    els.countAll.textContent = String(jobs.length);
    els.countProcessing.textContent = String(processing.length);
    els.countCompleted.textContent = String(completed.length);
    els.countFailed.textContent = String(failed.length);
    if (els.excelNavCount) els.excelNavCount.textContent = String(completed.length);
    updateInboxMeter();
  }

  function renderFiles() {
    updateNavCounts();
    if (!els.fileList) return;

    const visible = jobs
      .filter(matchesFilter)
      .slice()
      .sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")));

    els.fileList.innerHTML = "";
    els.fileEmpty.hidden = visible.length > 0;
    if (els.filesTitle) els.filesTitle.textContent = FILTER_TITLES[filter] || "All files";
    if (els.filesHint) els.filesHint.textContent = FILTER_HINTS[filter] || FILTER_HINTS.all;

    for (const job of visible) {
      const li = document.createElement("li");
      li.className = "file-item" + (job.job_id === selectedId ? " is-selected" : "");
      const stage = stageLabel(job.stage, job.status);
      const actions = [];
      if (job.status === "failed") {
        actions.push(`<button type="button" class="btn-ghost" data-retry="${job.job_id}">Retry</button>`);
      }
      if (canDelete(job)) {
        actions.push(`<button type="button" class="btn-delete" data-delete="${job.job_id}">Delete</button>`);
      }
      li.innerHTML = `
        <p class="file-name">${escapeHtml(job.file_name || "document.pdf")}</p>
        <p class="file-meta">
          <span><span class="status-dot ${job.status}"></span>${job.status}</span>
          <span>${job.progress || 0}%</span>
          <span>${escapeHtml(stage)}</span>
          <span>${escapeHtml(job.folder || "—")}</span>
        </p>
        ${
          job.status === "failed" && job.error
            ? `<p class="file-error">${escapeHtml(job.error)}</p>`
            : ""
        }
        ${actions.length ? `<div class="file-actions">${actions.join("")}</div>` : ""}
      `;
      li.querySelector("[data-delete]")?.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteJob(job.job_id, job.file_name);
      });
      li.querySelector("[data-retry]")?.addEventListener("click", (e) => {
        e.stopPropagation();
        retryJob(job.job_id);
      });
      li.addEventListener("click", () => selectJob(job.job_id));
      els.fileList.appendChild(li);
    }
  }

  function completedJobsOrdered() {
    return jobs
      .filter((j) => j.status === "completed" && j.metadata)
      .slice()
      .sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")));
  }

  function renderExcelPreview() {
    const completed = completedJobsOrdered();

    els.excelPreview.innerHTML = "";
    els.excelEmpty.hidden = completed.length > 0;
    if (els.excelHint) {
      els.excelHint.textContent = completed.length
        ? `${completed.length} row${completed.length === 1 ? "" : "s"} · click a row to edit · joined in upload order`
        : "0 rows · finished PDFs join here one by one";
    }
    if (!completed.length) return;

    const table = document.createElement("table");
    table.className = "excel-table";
    const thead = document.createElement("thead");
    thead.innerHTML = `<tr><th class="col-index">#</th>${META_FIELDS.map(
      (f) => `<th>${escapeHtml(f)}</th>`
    ).join("")}</tr>`;
    table.appendChild(thead);
    const tbody = document.createElement("tbody");
    completed.forEach((job, index) => {
      const tr = document.createElement("tr");
      if (job.job_id === selectedId) tr.classList.add("is-active");
      const cells = META_FIELDS.map((f) => {
        const v = job.metadata?.[f];
        const text = v == null ? "" : String(v);
        return `<td title="${escapeAttr(text)}">${escapeHtml(text)}</td>`;
      }).join("");
      tr.innerHTML = `<td class="col-index">${index + 1}</td>${cells}`;
      tr.addEventListener("click", () => selectJob(job.job_id));
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    els.excelPreview.appendChild(table);
  }

  function syncActivePolling() {
    const active = jobs.some((j) => j.status === "queued" || j.status === "processing");
    if (active && readSession()) {
      if (!activePollTimer) {
        activePollTimer = setInterval(() => {
          if (!readSession()) {
            stopActivePolling();
            return;
          }
          lastJobsSignature = "";
          refreshJobs();
        }, 5000);
      }
    } else {
      stopActivePolling();
    }
  }

  function stopActivePolling() {
    if (activePollTimer) {
      clearInterval(activePollTimer);
      activePollTimer = null;
    }
  }

  function renderAll() {
    renderFiles();
    renderExcelPreview();
    if (editingJobId) {
      const job = jobs.find((j) => j.job_id === editingJobId);
      if (job && job.status === "completed" && job.metadata) {
        const active = document.activeElement;
        const editing =
          active && els.metaForm.contains(active) && (active.tagName === "INPUT" || active.tagName === "TEXTAREA");
        if (!editing) showMetadataEditor(job);
      } else {
        hideMetadataEditor();
      }
    }
  }

  function jobsSignature(list, inbox) {
    return JSON.stringify({
      inbox,
      jobs: list.map((j) => [
        j.job_id,
        j.status,
        j.progress,
        j.stage,
        j.error || "",
        j.processed_pages ?? null,
        j.total_pages ?? null,
        j.folder || "",
        j.metadata ? JSON.stringify(j.metadata) : "",
      ]),
    });
  }

  function escapeHtml(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function escapeAttr(value) {
    return escapeHtml(value).replaceAll("`", "&#96;");
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  async function refreshJobs() {
    const session = readSession();
    if (!session) {
      if (lastJobsSignature !== "nokey") {
        jobs = [];
        inboxCount = 0;
        lastJobsSignature = "nokey";
        hideMetadataEditor();
        renderAll();
        els.uploadStatus.textContent = "Unlock with API key to load jobs.";
      }
      return;
    }
    try {
      const data = await api("/api/jobs", { headers: headers() });
      inboxCount = data.inbox_count ?? 0;
      inboxLimit = data.inbox_limit ?? 15;
      const summaries = data.jobs || [];

      const enriched = await Promise.all(
        summaries.map(async (job) => {
          if (job.status !== "queued" && job.status !== "processing") {
            return job;
          }
          try {
            const detail = await api(`/api/metadata/${job.job_id}`, { headers: headers() });
            return {
              ...job,
              progress: detail.progress ?? job.progress,
              stage: detail.stage ?? job.stage,
              total_pages: detail.total_pages,
              processed_pages: detail.processed_pages,
              folder: detail.folder ?? job.folder,
              error: detail.error ?? job.error,
              status: detail.status ?? job.status,
              metadata: detail.metadata ?? job.metadata,
            };
          } catch {
            return job;
          }
        })
      );
      const signature = jobsSignature(enriched, inboxCount);
      if (signature === lastJobsSignature) return;
      lastJobsSignature = signature;
      jobs = enriched;
      renderAll();
      syncActivePolling();
    } catch (err) {
      els.uploadStatus.textContent = err.message;
    }
  }

  async function refreshHealth() {
    if (!readSession()) {
      els.healthPill.textContent = "Locked";
      els.healthPill.className = "health-pill degraded";
      return;
    }
    try {
      const data = await api("/api/health", { headers: headers() });
      els.healthPill.textContent = data.status === "ok" ? "API ok" : "API degraded";
      els.healthPill.className = "health-pill " + (data.status === "ok" ? "ok" : "degraded");
    } catch {
      els.healthPill.textContent = "Unauthorized / offline";
      els.healthPill.className = "health-pill degraded";
    }
  }

  async function uploadFiles(fileList) {
    if (uploading) {
      showToast("Upload already in progress");
      return;
    }
    const files = [...fileList].filter(
      (f) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf")
    );
    if (!files.length) {
      showToast("Only PDF files are accepted");
      return;
    }
    if (!readSession()) {
      showToast("Unlock with API key first");
      showLoggedOut();
      els.apiKey.focus();
      return;
    }

    uploading = true;
    els.browseBtn.disabled = true;
    let ok = 0;
    try {
      for (let i = 0; i < files.length; i += 1) {
        const file = files[i];
        els.uploadStatus.textContent = `Uploading ${i + 1}/${files.length}: ${file.name}`;
        const body = new FormData();
        body.append("file", file);
        try {
          const res = await api("/api/metadata", {
            method: "POST",
            headers: { "X-API-Key": apiKey() },
            body,
          });
          ok += 1;
          if (res.inbox_count != null) inboxCount = res.inbox_count;
          if (res.inbox_limit != null) inboxLimit = res.inbox_limit;
          updateInboxMeter();
        } catch (err) {
          showToast(`${file.name}: ${err.message}`);
          if (String(err.message).includes("Inbox full")) break;
        }
        if (i < files.length - 1) await sleep(UPLOAD_GAP_MS);
      }
    } finally {
      uploading = false;
      els.browseBtn.disabled = false;
    }

    els.uploadStatus.textContent = ok
      ? `Queued ${ok} PDF(s). Oldest uploads are processed first.`
      : "";
    if (ok) showToast(`${ok} file(s) queued`);
    lastJobsSignature = "";
    await refreshJobs();
  }

  async function deleteJob(jobId, fileName) {
    if (!readSession()) {
      showToast("Unlock with API key first");
      return;
    }
    if (!confirm(`Delete ${fileName || "this PDF"} and its metadata?`)) return;
    try {
      const res = await api(`/api/metadata/${jobId}`, {
        method: "DELETE",
        headers: headers(),
      });
      if (res.inbox_count != null) inboxCount = res.inbox_count;
      if (selectedId === jobId || editingJobId === jobId) {
        selectedId = null;
        hideMetadataEditor();
      }
      showToast("Deleted");
      lastJobsSignature = "";
      await refreshJobs();
    } catch (err) {
      showToast(err.message);
    }
  }

  async function saveMetadata() {
    if (!editingJobId || !apiKey()) return;
    const metadata = readMetadataForm();
    try {
      const res = await api(`/api/metadata/${editingJobId}`, {
        method: "PUT",
        headers: headers(true),
        body: JSON.stringify(metadata),
      });
      showToast("Metadata saved");
      lastJobsSignature = "";
      await refreshJobs();
      const job = jobs.find((j) => j.job_id === editingJobId);
      if (job) {
        job.metadata = res.metadata;
        showMetadataEditor(job);
      }
    } catch (err) {
      showToast(err.message);
    }
  }

  async function downloadExcel(jobId) {
    if (!readSession()) {
      showToast("Unlock with API key first");
      return;
    }
    const path = jobId ? `/api/metadata/${jobId}/excel` : "/api/exports/metadata.xlsx";
    try {
      const res = await fetch(path, { headers: headers() });
      if (!res.ok) {
        let detail = res.statusText;
        try {
          const body = await res.json();
          detail = body.detail || detail;
        } catch {
          /* ignore */
        }
        throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = jobId ? `metadata_${jobId}.xlsx` : "metadata_all.xlsx";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("Excel downloaded");
    } catch (err) {
      showToast(err.message);
    }
  }

  async function retryJob(jobId) {
    if (!readSession()) {
      showToast("Unlock with API key first");
      return;
    }
    try {
      await api(`/api/metadata/${jobId}/retry`, { method: "POST", headers: headers() });
      showToast("Re-queued (FIFO)");
      lastJobsSignature = "";
      await refreshJobs();
    } catch (err) {
      showToast(err.message);
    }
  }

  function wireUpload() {
    const openPicker = () => els.fileInput.click();
    els.browseBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      openPicker();
    });
    els.dropzone.addEventListener("click", openPicker);
    els.dropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openPicker();
      }
    });
    els.fileInput.addEventListener("change", () => {
      if (els.fileInput.files?.length) uploadFiles(els.fileInput.files);
      els.fileInput.value = "";
    });

    ["dragenter", "dragover"].forEach((evt) => {
      els.dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        els.dropzone.classList.add("is-drag");
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      els.dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        els.dropzone.classList.remove("is-drag");
      });
    });
    els.dropzone.addEventListener("drop", (e) => {
      if (e.dataTransfer?.files?.length) uploadFiles(e.dataTransfer.files);
    });
  }

  function wireNav() {
    document.querySelectorAll(".page-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const page = btn.dataset.page || "upload";
        const nextFilter = btn.dataset.filter || undefined;
        setPage(page, nextFilter);
      });
    });
  }

  function wireMeta() {
    els.metaSaveBtn.addEventListener("click", (e) => {
      e.preventDefault();
      saveMetadata();
    });
    els.metaDownloadBtn.addEventListener("click", () => {
      if (editingJobId) downloadExcel(editingJobId);
    });
    els.metaDeleteBtn.addEventListener("click", () => {
      if (!editingJobId) return;
      const job = jobs.find((j) => j.job_id === editingJobId);
      deleteJob(editingJobId, job?.file_name);
    });
    els.metaCloseBtn.addEventListener("click", () => hideMetadataEditor());
    els.metaModal.querySelectorAll("[data-close-modal]").forEach((el) => {
      el.addEventListener("click", () => hideMetadataEditor());
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !els.metaModal.hidden) hideMetadataEditor();
    });
    els.downloadAllBtn.addEventListener("click", () => downloadExcel(null));
  }

  async function loadUiConfig() {
    try {
      const data = await fetch("/api/ui-config").then((r) => r.json());
      if (data?.session_hours) sessionHours = Number(data.session_hours) || DEFAULT_SESSION_HOURS;
    } catch {
      sessionHours = DEFAULT_SESSION_HOURS;
    }
  }

  function init() {
    els.loginBtn.addEventListener("click", () => login());
    els.apiKey.addEventListener("keydown", (e) => {
      if (e.key === "Enter") login();
    });
    els.logoutBtn.addEventListener("click", () => logout("Logged out."));
    els.refreshBtn.addEventListener("click", async () => {
      if (!readSession()) {
        showToast("Session expired");
        showLoggedOut();
        return;
      }
      lastJobsSignature = "";
      await refreshHealth();
      await refreshJobs();
      showToast("Refreshed");
    });

    wireUpload();
    wireNav();
    wireMeta();
    setPage("upload");

    loadUiConfig().then(() => {
      const session = readSession();
      if (session) {
        cachedKey = session.key;
        showLoggedIn(session.expiresAt);
        refreshHealth();
        refreshJobs();
      } else {
        showLoggedOut();
        els.healthPill.textContent = "Locked";
        els.healthPill.className = "health-pill degraded";
        els.uploadStatus.textContent = "Enter API key to unlock.";
      }
    });
  }

  init();
})();
