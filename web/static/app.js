const form = document.querySelector("#convert-form");
const midiInput = document.querySelector("#midi-files");
const midiDrop = document.querySelector("#midi-drop");
const queueList = document.querySelector("#queue-list");
const queueCount = document.querySelector("#queue-count");
const statusMessage = document.querySelector("#status-message");
const renderButton = document.querySelector("#render-button");
const progressBar = document.querySelector("#progress-bar");
const progressLabel = document.querySelector("#progress-label");
const downloads = document.querySelector("#download-list");
const accessTokenInput = document.querySelector("#access-token");
let midiFiles = [];

function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  const accessToken = accessTokenInput.value.trim();
  if (accessToken) headers.set("X-App-Token", accessToken);
  return fetch(url, { ...options, headers });
}

function renderQueue() {
  queueCount.textContent = midiFiles.length;
  queueList.replaceChildren();
  if (!midiFiles.length) {
    const empty = document.createElement("li");
    empty.className = "queue-empty";
    empty.textContent = "MIDIファイルはまだありません";
    queueList.append(empty);
    return;
  }
  midiFiles.forEach((file, index) => {
    const row = document.createElement("li");
    row.className = "queue-item";
    const number = document.createElement("span");
    number.className = "queue-number";
    number.textContent = String(index + 1).padStart(2, "0");
    const name = document.createElement("span");
    name.className = "queue-name";
    name.title = file.name;
    name.textContent = file.name;
    const actions = document.createElement("span");
    actions.className = "queue-actions";
    [["↑", -1, "上へ"], ["↓", 1, "下へ"], ["×", 0, "削除"]].forEach(([label, direction, title]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.title = title;
      button.setAttribute("aria-label", `${file.name}を${title}`);
      button.disabled = direction < 0 && index === 0 || direction > 0 && index === midiFiles.length - 1;
      button.addEventListener("click", () => {
        if (direction === 0) midiFiles.splice(index, 1);
        else [midiFiles[index], midiFiles[index + direction]] = [midiFiles[index + direction], midiFiles[index]];
        renderQueue();
      });
      actions.append(button);
    });
    row.append(number, name, actions);
    queueList.append(row);
  });
}

function addMidiFiles(files) {
  const valid = [...files].filter((file) => /\.midi?$/i.test(file.name));
  const existing = new Set(midiFiles.map((file) => `${file.name}:${file.size}:${file.lastModified}`));
  valid.forEach((file) => {
    const key = `${file.name}:${file.size}:${file.lastModified}`;
    if (!existing.has(key) && midiFiles.length < 30) midiFiles.push(file);
    existing.add(key);
  });
  renderQueue();
}

document.querySelector("#choose-midi").addEventListener("click", () => midiInput.click());
midiInput.addEventListener("change", () => {
  addMidiFiles(midiInput.files);
  midiInput.value = "";
});
document.querySelector("#clear-queue").addEventListener("click", () => {
  midiFiles = [];
  renderQueue();
});
for (const eventName of ["dragenter", "dragover"]) {
  midiDrop.addEventListener(eventName, (event) => {
    event.preventDefault();
    midiDrop.classList.add("drag-over");
  });
}
for (const eventName of ["dragleave", "drop"]) {
  midiDrop.addEventListener(eventName, (event) => {
    event.preventDefault();
    midiDrop.classList.remove("drag-over");
  });
}
midiDrop.addEventListener("drop", (event) => addMidiFiles(event.dataTransfer.files));

document.querySelector("#background-file").addEventListener("change", (event) => {
  document.querySelector("#background-name").textContent = event.target.files[0]?.name || "任意 · PNG / JPG / WEBP";
});
document.querySelector("#soundfont-file").addEventListener("change", (event) => {
  document.querySelector("#soundfont-name").textContent = event.target.files[0]?.name || "OmniMIDI設定を使用";
});
document.querySelector('[name="speed"]').addEventListener("input", (event) => {
  document.querySelector("#speed-value").textContent = `${Number(event.target.value).toFixed(1)}×`;
});
document.querySelector('[name="brightness"]').addEventListener("input", (event) => {
  document.querySelector("#brightness-value").textContent = `${Math.round(Number(event.target.value) * 100)}%`;
});
document.querySelector('[name="transpose"]').addEventListener("input", (event) => {
  const value = Number(event.target.value);
  document.querySelector("#transpose-value").textContent = value === 0 ? "原曲キー" : `${value > 0 ? "+" : ""}${value} 半音`;
});

async function pollJob(jobId) {
  try {
    const response = await apiFetch(`/api/jobs/${jobId}`);
    const job = await response.json();
    if (!response.ok) throw new Error(job.detail || "ジョブ状態の取得に失敗しました。");
    progressBar.style.width = `${job.progress}%`;
    progressLabel.textContent = `${job.progress}%`;
    statusMessage.textContent = job.message;
    if (job.state === "completed") {
      renderButton.disabled = false;
      renderButton.querySelector("span:nth-child(2)").textContent = "変換完了";
      job.downloads.forEach((item) => {
        const link = document.createElement("a");
        link.className = "download-link";
        link.href = item.url;
        link.download = item.name;
        link.textContent = `↓ ${item.name} をダウンロード`;
        downloads.append(link);
      });
      return;
    }
    if (job.state === "failed") {
      renderButton.disabled = false;
      renderButton.querySelector("span:nth-child(2)").textContent = "再度変換する";
      progressLabel.textContent = "エラー";
      return;
    }
    window.setTimeout(() => pollJob(jobId), 900);
  } catch (error) {
    renderButton.disabled = false;
    statusMessage.textContent = error.message;
    progressLabel.textContent = "通信エラー";
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!midiFiles.length) {
    statusMessage.textContent = "変換するMIDIファイルを追加してください。";
    return;
  }
  const data = new FormData(form);
  data.delete("files");
  for (const name of ["use_title", "aura", "seekbar", "spectrum", "osd_time", "osd_notes", "osd_nps", "osd_poly", "osd_bpm"]) {
    data.set(name, String(form.elements.namedItem(name).checked));
  }
  midiFiles.forEach((file) => data.append("files", file, file.name));
  renderButton.disabled = true;
  renderButton.querySelector("span:nth-child(2)").textContent = "変換を準備中…";
  progressBar.style.width = "0%";
  progressLabel.textContent = "開始中";
  downloads.replaceChildren();
  try {
    const response = await apiFetch("/api/jobs", { method: "POST", body: data });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "変換を開始できませんでした。");
    renderButton.querySelector("span:nth-child(2)").textContent = "変換中…";
    pollJob(result.id);
  } catch (error) {
    renderButton.disabled = false;
    renderButton.querySelector("span:nth-child(2)").textContent = "再度変換する";
    statusMessage.textContent = error.message;
    progressLabel.textContent = "開始できません";
  }
});

fetch("/api/health").then((response) => response.json()).then((health) => {
  document.querySelector("#render-mode").textContent = health.hosted ? "CLOUD RENDER" : "LOCAL RENDER";
  document.querySelector("#audio-backend").textContent = `${health.audio_backend} · FFmpeg`;
  const panel = document.querySelector("#system-status");
  const missing = [];
  if (!health.ffmpeg) missing.push("FFmpeg");
  if (!health.soundfonts.length) missing.push("変換時にSF2を指定");
  panel.classList.toggle("ready", !missing.length);
  panel.classList.toggle("warning", missing.length > 0);
  panel.querySelector(".status-icon").textContent = missing.length ? "!" : "✓";
  panel.lastElementChild.textContent = missing.length ? `要確認: ${missing.join(" / ")}` : `準備完了 · ${health.soundfonts.length} SoundFont`;
}).catch(() => {
  const panel = document.querySelector("#system-status");
  panel.classList.add("warning");
  panel.lastElementChild.textContent = "変換サーバーに接続できません";
});

renderQueue();