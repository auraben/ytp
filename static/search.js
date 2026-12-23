const searchForm = document.getElementById("search-form");
const queryInput = document.getElementById("search-query");
const suggestionsBox = document.getElementById("search-suggestions");
const filterToggle = document.getElementById("filter-toggle");
const filtersBox = document.getElementById("search-filters");
const typeSelect = document.getElementById("filter-type");
const durationSelect = document.getElementById("filter-duration");
const uploadSelect = document.getElementById("filter-upload");
const resultsBox = document.getElementById("search-results");
const statusText = document.getElementById("search-status");
const errorBox = document.getElementById("search-error");
const errorText = document.getElementById("search-error-text");
const emptyBox = document.getElementById("search-empty");
const emptyText = document.getElementById("search-empty-text");
const moreBox = document.getElementById("search-more");
const moreBtn = document.getElementById("search-more-btn");
const progressCard = document.getElementById("progress-card");
const progressTitle = document.getElementById("progress-title");
const progressBar = document.getElementById("progress-bar");
const progressPercent = document.getElementById("progress-percent");
const progressText = document.getElementById("progress-text");
const saveLink = document.getElementById("save-link");

let cursor = null;
let loading = false;
let downloadedIds = new Set();
let suggestTimer = null;
let pollTimer = null;
let activeQuery = "";

function escapeHtml(value) {
  return String(value || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || data.error || "Request failed");
  }
  return data;
}

function setProgress(percent) {
  const value = Math.max(0, Math.min(100, Number(percent) || 0));
  progressBar.style.width = `${value}%`;
  progressPercent.textContent = `${Math.round(value)}%`;
}

function showError(message) {
  errorText.textContent = message;
  errorBox.classList.remove("hidden");
}

function clearMessages() {
  errorBox.classList.add("hidden");
  emptyBox.classList.add("hidden");
  errorText.textContent = "";
}

function durationLabel(item) {
  if (item.duration) return item.duration;
  const seconds = Number(item.duration_seconds);
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const secs = String(Math.floor(seconds % 60)).padStart(2, "0");
  if (hours) return `${hours}:${String(minutes).padStart(2, "0")}:${secs}`;
  return `${minutes}:${secs}`;
}

function isPlayable(item) {
  return ["video", "live", "shorts"].includes(item.type) && item.id;
}

function openItem(item) {
  if (isPlayable(item)) {
    window.location.href = `/?v=${encodeURIComponent(item.id)}`;
    return;
  }
  if (item.type === "channel" && item.id) {
    loadChannel(item.id);
    return;
  }
  if (item.type === "playlist" && item.id) {
    loadPlaylist(item.id);
    return;
  }
  if (item.url) window.open(item.url, "_blank", "noopener,noreferrer");
}

function renderCard(item) {
  const card = document.createElement("article");
  card.className = "yt-dl-card yt-dl-card--interactive";
  card.tabIndex = 0;
  card.setAttribute("role", "link");
  const duration = durationLabel(item);
  const saved = isPlayable(item) && downloadedIds.has(item.id);
  card.innerHTML = `
    <div class="yt-dl-thumb-wrap">
      ${item.thumbnail ? `<img src="${escapeHtml(item.thumbnail)}" alt="" loading="lazy" class="yt-dl-thumb" />` : `<div class="yt-dl-thumb yt-dl-thumb--empty">${escapeHtml(item.type || "video")}</div>`}
      ${item.type === "playlist" ? `<span class="youtube-playlist-badge">Playlist</span>` : ""}
      ${duration ? `<span class="youtube-duration-badge">${escapeHtml(duration)}</span>` : ""}
      ${saved ? `<span class="yt-downloaded-badge">Saved</span>` : ""}
    </div>
    <div class="yt-dl-info">
      <div class="yt-dl-title">${escapeHtml(item.title || "Untitled")}</div>
      <div class="yt-search-stats-row">
        <span class="yt-dl-format-chip yt-dl-format-chip--type">${escapeHtml(item.type || "video")}</span>
        ${duration ? `<span class="yt-dl-format-chip yt-dl-format-chip--meta">${escapeHtml(duration)}</span>` : ""}
        ${item.views_text ? `<span class="yt-search-stat">${escapeHtml(item.views_text)} views</span>` : ""}
        ${item.published ? `<span class="yt-search-stat yt-search-stat--muted">${escapeHtml(item.published)}</span>` : ""}
      </div>
      ${!item.channel && item.subtitle ? `<div class="yt-dl-meta">${escapeHtml(item.subtitle)}</div>` : ""}
      <div class="yt-search-footer-row">
        ${item.channel ? `<span class="yt-dl-channel-link">${escapeHtml(item.channel)}</span>` : `<span class="yt-search-footer-spacer"></span>`}
        ${isPlayable(item) ? `<button class="youtube-download-button youtube-download-button--compact" type="button" data-download="${escapeHtml(item.id)}">Download</button>` : ""}
      </div>
    </div>
  `;
  card.addEventListener("click", (event) => {
    if (event.target.closest("[data-download]")) return;
    openItem(item);
  });
  card.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openItem(item);
    }
  });
  const downloadBtn = card.querySelector("[data-download]");
  if (downloadBtn) {
    downloadBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      startDownload(item.id, item.title);
    });
  }
  return card;
}

function renderItems(items, append) {
  if (!append) resultsBox.innerHTML = "";
  for (const item of items) resultsBox.append(renderCard(item));
}

function updateUrl(params) {
  const next = new URL(window.location.href);
  next.pathname = "/search";
  next.search = "";
  for (const [key, value] of Object.entries(params)) {
    if (value) next.searchParams.set(key, value);
  }
  window.history.replaceState({}, "", next);
}

async function refreshDownloadedIds() {
  try {
    const data = await api("/api/youtube/downloaded-ids");
    downloadedIds = new Set(data.ids || []);
  } catch {
    downloadedIds = new Set();
  }
}

async function runSearch(append) {
  const query = queryInput.value.trim();
  if (!append && !query) {
    showError("Enter a search.");
    return;
  }
  if (loading) return;
  loading = true;
  moreBtn.disabled = true;
  clearMessages();
  statusText.textContent = append ? "Loading more results..." : "Loading YouTube results...";
  if (!append) {
    resultsBox.innerHTML = "";
    moreBox.classList.add("hidden");
    activeQuery = query;
    updateUrl({
      q: query,
      type: typeSelect.value,
      duration: durationSelect.value,
      uploadDate: uploadSelect.value,
    });
  }
  try {
    const params = new URLSearchParams();
    if (append && cursor) {
      params.set("cursor", cursor);
    } else {
      params.set("q", query);
      params.set("type", typeSelect.value);
      params.set("duration", durationSelect.value);
      params.set("uploadDate", uploadSelect.value);
      params.set("limit", "20");
    }
    const data = await api(`/api/youtube/search?${params.toString()}`);
    const items = data.items || [];
    cursor = data.cursor || null;
    renderItems(items, append);
    moreBox.classList.toggle("hidden", !cursor);
    if (!append && !items.length) {
      emptyText.textContent = `No YouTube results found for “${query}”. Try different keywords or filters.`;
      emptyBox.classList.remove("hidden");
    }
    statusText.textContent = "";
  } catch (error) {
    if (!append) resultsBox.innerHTML = "";
    showError(error.message);
    statusText.textContent = "";
  } finally {
    loading = false;
    moreBtn.disabled = false;
  }
}

async function loadChannel(channelId) {
  clearMessages();
  resultsBox.innerHTML = "";
  moreBox.classList.add("hidden");
  statusText.textContent = "Loading channel...";
  updateUrl({ channel: channelId });
  try {
    const data = await api(`/api/youtube/channels/${encodeURIComponent(channelId)}`);
    const items = data.videos?.latest || [];
    statusText.textContent = data.channel?.title || "Channel";
    renderItems(items, false);
    if (!items.length) {
      emptyText.textContent = "This channel has no videos to show.";
      emptyBox.classList.remove("hidden");
    }
  } catch (error) {
    showError(error.message);
    statusText.textContent = "";
  }
}

async function loadPlaylist(playlistId) {
  clearMessages();
  resultsBox.innerHTML = "";
  moreBox.classList.add("hidden");
  statusText.textContent = "Loading playlist...";
  updateUrl({ playlist: playlistId });
  try {
    const data = await api(`/api/youtube/playlists/${encodeURIComponent(playlistId)}`);
    const items = data.items || [];
    statusText.textContent = data.info?.title || "Playlist";
    renderItems(items, false);
    if (!items.length) {
      emptyText.textContent = "This playlist has no videos to show.";
      emptyBox.classList.remove("hidden");
    }
  } catch (error) {
    showError(error.message);
    statusText.textContent = "";
  }
}

async function startDownload(videoId, title) {
  saveLink.classList.add("hidden");
  progressCard.classList.remove("hidden");
  progressTitle.textContent = title || "Starting download…";
  setProgress(0);
  progressText.textContent = "Queued";
  window.scrollTo({ top: 0, behavior: "smooth" });
  try {
    const job = await api("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: videoId, mode: "best" }),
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
        progressText.textContent = "Waiting for a free download slot";
      } else if (job.status === "downloading") {
        progressTitle.textContent = "Downloading…";
        progressText.textContent = [`${job.progress}%`, job.speed, job.eta != null ? `ETA ${job.eta}s` : null]
          .filter(Boolean)
          .join(" · ");
      } else if (job.status === "processing") {
        progressTitle.textContent = "Processing…";
        progressText.textContent = "Merging or converting with ffmpeg";
      } else if (job.status === "finished") {
        clearInterval(pollTimer);
        setProgress(100);
        progressTitle.textContent = "Ready";
        progressText.textContent = job.filename || "Download finished";
        saveLink.href = `/api/jobs/${jobId}/file`;
        saveLink.download = job.filename || "download";
        saveLink.classList.remove("hidden");
        refreshDownloadedIds().then(() => {
          if (activeQuery) runSearch(false);
        });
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

function hideSuggestions() {
  suggestionsBox.innerHTML = "";
  suggestionsBox.classList.add("hidden");
  queryInput.setAttribute("aria-expanded", "false");
}

async function loadSuggestions() {
  const query = queryInput.value.trim();
  if (query.length < 2) {
    hideSuggestions();
    return;
  }
  try {
    const data = await api(`/api/youtube/suggestions?q=${encodeURIComponent(query)}`);
    const suggestions = data.suggestions || [];
    if (!suggestions.length) {
      hideSuggestions();
      return;
    }
    suggestionsBox.innerHTML = suggestions
      .map((item) => `<li class="youtube-search-suggestion" role="option">${escapeHtml(item)}</li>`)
      .join("");
    suggestionsBox.classList.remove("hidden");
    queryInput.setAttribute("aria-expanded", "true");
    for (const row of suggestionsBox.querySelectorAll(".youtube-search-suggestion")) {
      row.addEventListener("mousedown", (event) => {
        event.preventDefault();
        queryInput.value = row.textContent;
        hideSuggestions();
        runSearch(false);
      });
    }
  } catch {
    hideSuggestions();
  }
}

searchForm.addEventListener("submit", (event) => {
  event.preventDefault();
  hideSuggestions();
  runSearch(false);
});

queryInput.addEventListener("input", () => {
  clearTimeout(suggestTimer);
  suggestTimer = setTimeout(loadSuggestions, 180);
});

queryInput.addEventListener("blur", () => {
  setTimeout(hideSuggestions, 120);
});

filterToggle.addEventListener("click", () => {
  const open = filtersBox.classList.toggle("hidden") === false;
  filterToggle.classList.toggle("active", open);
  filterToggle.setAttribute("aria-expanded", open ? "true" : "false");
});

for (const select of [typeSelect, durationSelect, uploadSelect]) {
  select.addEventListener("change", () => {
    if (queryInput.value.trim()) runSearch(false);
  });
}

moreBtn.addEventListener("click", () => runSearch(true));

async function boot() {
  await refreshDownloadedIds();
  const params = new URLSearchParams(window.location.search);
  queryInput.value = params.get("q") || "";
  typeSelect.value = params.get("type") || "all";
  durationSelect.value = params.get("duration") || "all";
  uploadSelect.value = params.get("uploadDate") || "all";
  if (params.get("channel")) {
    await loadChannel(params.get("channel"));
    return;
  }
  if (params.get("playlist")) {
    await loadPlaylist(params.get("playlist"));
    return;
  }
  if (queryInput.value.trim()) await runSearch(false);
}

boot();
