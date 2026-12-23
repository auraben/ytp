const lookupForm = document.getElementById("lookup-form");
const queryInput = document.getElementById("query");
const lookupBtn = document.getElementById("lookup-btn");
const quickKind = document.getElementById("quick-kind");
const quickDownload = document.getElementById("quick-download");
const lookupError = document.getElementById("lookup-error");
const searchResults = document.getElementById("search-results");
const result = document.getElementById("result");
const progressCard = document.getElementById("progress-card");
const progressTitle = document.getElementById("progress-title");
const progressBar = document.getElementById("progress-bar");
const progressPercent = document.getElementById("progress-percent");
const progressText = document.getElementById("progress-text");
const saveLink = document.getElementById("save-link");
const videoFormats = document.getElementById("video-formats");
const audioFormats = document.getElementById("audio-formats");

let currentQuery = "";
let lookedUpQuery = "";
let lookupSeq = 0;
let pollTimer = null;

function showError(message) {
  lookupError.textContent = message;
  lookupError.classList.remove("hidden");
}

function clearError() {
  lookupError.textContent = "";
  lookupError.classList.add("hidden");
}

function formatBytes(bytes) {
  if (!bytes) return "size unknown";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

function formatDuration(info) {
  if (info.duration_string) return info.duration_string;
  if (!info.duration) return "unknown duration";
  const minutes = Math.floor(info.duration / 60);
  const seconds = String(info.duration % 60).padStart(2, "0");
  return `${minutes}:${seconds}`;
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || "Request failed");
  }
  return data;
}

function renderFormats(container, items, kind) {
  container.innerHTML = "";
  if (!items.length) {
    container.innerHTML = `<p class="muted">No ${kind} formats found.</p>`;
    return;
  }
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "format";
    const label = document.createElement("span");
    label.className = "format-label";
    if (kind === "video") {
      label.textContent = [
        item.resolution,
        item.ext.toUpperCase(),
        item.has_audio ? "audio" : "video",
        item.filesize ? formatBytes(item.filesize) : null,
      ]
        .filter(Boolean)
        .join(" · ");
    } else {
      label.textContent = [
        item.abr ? `${Math.round(item.abr)} kbps` : null,
        item.ext.toUpperCase(),
        item.filesize ? formatBytes(item.filesize) : null,
      ]
        .filter(Boolean)
        .join(" · ");
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "format-btn";
    button.textContent = "Download";
    button.addEventListener("click", () => {
      startDownload({ mode: "format", format_id: item.format_id });
    });
    row.append(label, button);
    container.append(row);
  }
}

function renderInfo(info) {
  document.getElementById("thumb").src = info.thumbnail || "";
  document.getElementById("thumb").alt = info.title;
  document.getElementById("title").textContent = info.title;
  document.getElementById("details").textContent = [
    info.uploader,
    formatDuration(info),
    info.view_count ? `${info.view_count.toLocaleString()} views` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  document.getElementById("video-id").textContent = `Video ID: ${info.id}`;
  renderFormats(videoFormats, info.video_formats, "video");
  renderFormats(audioFormats, info.audio_formats, "audio");
  result.classList.remove("hidden");
}

function setProgress(percent) {
  const value = Math.max(0, Math.min(100, Number(percent) || 0));
  progressBar.style.width = `${value}%`;
  progressPercent.textContent = `${Math.round(value)}%`;
}

async function startDownload(payload) {
  clearError();
  saveLink.classList.add("hidden");
  progressCard.classList.remove("hidden");
  progressTitle.textContent = "Starting download…";
  setProgress(0);
  progressText.textContent = "Queued";
  window.scrollTo({ top: 0, behavior: "smooth" });

  try {
    const job = await api("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: currentQuery, ...payload }),
    });
    pollJob(job.job_id);
  } catch (error) {
    progressTitle.textContent = "Download failed";
    progressText.textContent = error.message;
  }
}

function pollJob(jobId) {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    try {
      const job = await api(`/api/jobs/${jobId}`);
      setProgress(job.progress || 0);
      if (job.status === "queued") {
        progressTitle.textContent = "Queued";
        progressText.textContent = "Waiting for a free download slot";
      } else if (job.status === "downloading") {
        progressTitle.textContent = "Downloading…";
        progressText.textContent = [ `${job.progress}%`, job.speed, job.eta != null ? `ETA ${job.eta}s` : null ]
          .filter(Boolean)
          .join(" · ");
      } else if (job.status === "processing") {
        progressTitle.textContent = "Processing…";
        progressText.textContent = "Merging or converting with ffmpeg";
      } else if (job.status === "finished") {
        clearInterval(pollTimer);
        setProgress(100);
        progressTitle.textContent = "Ready";
        progressText.textContent = `${job.filename} · ${formatBytes(job.filesize)}`;
        saveLink.href = `/api/jobs/${jobId}/file`;
        saveLink.download = job.filename || "download";
        saveLink.classList.remove("hidden");
        saveLink.click();
      } else if (job.status === "error") {
        clearInterval(pollTimer);
        progressTitle.textContent = "Download failed";
        progressText.textContent = job.error || "Unknown error";
      }
    } catch (error) {
      clearInterval(pollTimer);
      progressTitle.textContent = "Download failed";
      progressText.textContent = error.message;
    }
  }, 700);
}

function showTab(name) {
  for (const other of document.querySelectorAll(".tab")) {
    other.classList.toggle("active", other.dataset.tab === name);
  }
  document.getElementById("tab-video").classList.toggle("hidden", name !== "video");
  document.getElementById("tab-audio").classList.toggle("hidden", name !== "audio");
  if (quickKind.value !== name) quickKind.value = name;
}

function isVideoRef(value) {
  const text = value.trim();
  if (/^[A-Za-z0-9_-]{11}$/.test(text)) return true;
  return /(?:youtube\.com|youtu\.be)\//i.test(text) || /^(?:www\.)?(?:youtube\.com|youtu\.be)\//i.test(text);
}

function clearSearchResults() {
  searchResults.innerHTML = "";
  searchResults.classList.add("hidden");
}

function renderSearchResults(payload) {
  searchResults.innerHTML = "";
  if (!payload.results.length) {
    searchResults.innerHTML = `<p class="muted">No videos found.</p>`;
    searchResults.classList.remove("hidden");
    return;
  }
  for (const item of payload.results) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "format search-hit";
    const meta = [item.uploader, item.duration_string].filter(Boolean).join(" · ");
    row.innerHTML = `<span class="format-label"><strong>${item.title}</strong>${meta ? `<span class="muted"> · ${meta}</span>` : ""}</span>`;
    row.addEventListener("click", () => {
      queryInput.value = item.url;
      clearSearchResults();
      lookup(item.url);
    });
    searchResults.append(row);
  }
  searchResults.classList.remove("hidden");
}

async function search(rawValue) {
  const value = (rawValue ?? queryInput.value).trim();
  if (!value) {
    showError("Enter a search, URL, or video ID.");
    return;
  }
  const seq = ++lookupSeq;
  clearError();
  result.classList.add("hidden");
  lookupBtn.disabled = true;
  lookupBtn.textContent = "Searching…";
  try {
    const payload = await api(`/api/search?q=${encodeURIComponent(value)}&limit=8`);
    if (seq !== lookupSeq) return;
    renderSearchResults(payload);
  } catch (error) {
    if (seq !== lookupSeq) return;
    clearSearchResults();
    showError(error.message);
  } finally {
    if (seq === lookupSeq) {
      lookupBtn.disabled = false;
      lookupBtn.textContent = "Search";
    }
  }
}

function findOrLookup(rawValue) {
  const value = (rawValue ?? queryInput.value).trim();
  if (!value) {
    showError("Enter a search, URL, or video ID.");
    return;
  }
  if (isVideoRef(value)) {
    clearSearchResults();
    lookup(value);
  } else {
    window.location.href = `/search?q=${encodeURIComponent(value)}`;
  }
}

async function lookup(rawValue) {
  const value = (rawValue ?? queryInput.value).trim();
  if (!value) {
    showError("Paste a YouTube URL or video ID.");
    return;
  }
  const seq = ++lookupSeq;
  clearError();
  lookupBtn.disabled = true;
  lookupBtn.textContent = "Looking up…";
  clearSearchResults();
  currentQuery = value;
  try {
    const info = await api("/api/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: value }),
    });
    if (seq !== lookupSeq) return;
    currentQuery = info.url;
    lookedUpQuery = value;
    renderInfo(info);
  } catch (error) {
    if (seq !== lookupSeq) return;
    result.classList.add("hidden");
    showError(error.message);
  } finally {
    if (seq === lookupSeq) {
      lookupBtn.disabled = false;
      lookupBtn.textContent = "Search";
    }
  }
}

lookupForm.addEventListener("submit", (event) => {
  event.preventDefault();
  findOrLookup();
});

queryInput.addEventListener("paste", (event) => {
  const pasted = event.clipboardData?.getData("text")?.trim();
  window.setTimeout(() => {
    const value = pasted || queryInput.value.trim();
    if (value) findOrLookup(value);
  }, 0);
});

quickKind.addEventListener("change", () => {
  showTab(quickKind.value);
});

quickDownload.addEventListener("click", () => {
  const value = queryInput.value.trim();
  if (!value) {
    showError("Enter a search, URL, or video ID.");
    return;
  }
  if (!isVideoRef(value)) {
    showError("Choose a search result, or paste a URL or video ID.");
    return;
  }
  currentQuery = value;
  if (lookedUpQuery !== value) lookup(value);
  if (quickKind.value === "audio") {
    startDownload({
      mode: "audio",
      audio_format: document.getElementById("audio-format").value,
      audio_quality: document.getElementById("audio-quality").value,
    });
  } else {
    startDownload({ mode: "best" });
  }
});

document.getElementById("best-btn").addEventListener("click", () => {
  startDownload({ mode: "best" });
});

document.getElementById("audio-btn").addEventListener("click", () => {
  startDownload({
    mode: "audio",
    audio_format: document.getElementById("audio-format").value,
    audio_quality: document.getElementById("audio-quality").value,
  });
});

for (const tab of document.querySelectorAll(".tab")) {
  tab.addEventListener("click", () => showTab(tab.dataset.tab));
}

const bootParams = new URLSearchParams(window.location.search);
const bootVideo = bootParams.get("v");
if (bootVideo) {
  queryInput.value = bootVideo;
  lookup(bootVideo);
}
