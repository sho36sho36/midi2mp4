import { Midi } from "@tonejs/midi";
import { renderMidiVideo } from "./renderer.js";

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
let midiFiles = [];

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
  let overflow = false;
  valid.forEach((file) => {
    const key = `${file.name}:${file.size}:${file.lastModified}`;
    if (existing.has(key)) return;
    if (midiFiles.length < 5) midiFiles.push(file);
    else overflow = true;
    existing.add(key);
  });
  if (overflow) statusMessage.textContent = "MIDIは一度に5曲まで追加できます。";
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
  document.querySelector("#soundfont-name").textContent = event.target.files[0]?.name || "必須 · SF2 / SF3";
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

function safeStem(value) {
  return value.replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").trim().replace(/[. ]+$/g, "") || "midi-video";
}

function addDownload(blob, filename) {
  const link = document.createElement("a");
  link.className = "download-link";
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  link.textContent = `↓ ${filename} を保存`;
  downloads.append(link);
}

function readSettings() {
  const values = Object.fromEntries(new FormData(form));
  for (const name of ["use_title", "aura", "seekbar", "spectrum", "osd_time", "osd_notes", "osd_nps", "osd_poly", "osd_bpm"]) {
    values[name] = form.elements.namedItem(name).checked;
  }
  return values;
}

function browserReady() {
  const panel = document.querySelector("#system-status");
  const supported = "OfflineAudioContext" in window && "AudioWorkletNode" in window && "VideoEncoder" in window;
  const secure = location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1";
  panel.classList.toggle("ready", supported && secure);
  panel.classList.toggle("warning", !supported || !secure);
  panel.querySelector(".status-icon").textContent = supported && secure ? "✓" : "!";
  panel.lastElementChild.textContent = !secure ? "HTTPS接続が必要です" : supported ? "この端末で変換できます" : "Chrome / Edge の最新版が必要です";
  return supported && secure;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!midiFiles.length) {
    statusMessage.textContent = "変換するMIDIファイルを追加してください。";
    return;
  }
  const soundfontFile = document.querySelector("#soundfont-file").files[0];
  if (!soundfontFile) {
    statusMessage.textContent = "SoundFont（SF2 / SF3）を選択してください。";
    return;
  }
  if (!browserReady()) {
    statusMessage.textContent = "このブラウザーではMP4変換を利用できません。ChromeまたはEdgeで開いてください。";
    return;
  }

  renderButton.disabled = true;
  renderButton.querySelector("span:nth-child(2)").textContent = "端末内で変換中…";
  progressBar.style.width = "0%";
  progressLabel.textContent = "準備中";
  downloads.replaceChildren();
  let backgroundBitmap;

  try {
    const settings = readSettings();
    const backgroundFile = document.querySelector("#background-file").files[0];
    backgroundBitmap = backgroundFile ? await createImageBitmap(backgroundFile) : null;
    const parsedFiles = await Promise.all(midiFiles.map(async (file) => ({ file, midi: new Midi(await file.arrayBuffer()) })));
    const totalDuration = parsedFiles.reduce((sum, item) => sum + item.midi.duration, 0);
    let completedDuration = 0;
    const soundfontBuffer = await soundfontFile.arrayBuffer();

    for (let index = 0; index < parsedFiles.length; index++) {
      const { file, midi } = parsedFiles[index];
      const stem = file.name.replace(/\.midi?$/i, "");
      const title = settings.title.trim() || (parsedFiles.length > 1 ? stem : "");
      const outputName = safeStem(settings.output_name || stem);
      const filename = parsedFiles.length > 1 ? `${outputName}-${safeStem(stem)}.mp4` : `${outputName}.mp4`;
      statusMessage.textContent = `${file.name} · 音声を合成しています (${index + 1}/${parsedFiles.length})`;
      const blob = await renderMidiVideo({
        file,
        midi,
        soundfontBuffer,
        settings: { ...settings, title },
        backgroundBitmap,
        onProgress: ({ stage, progress }) => {
          statusMessage.textContent = `${file.name} · ${stage}`;
          const overall = (completedDuration + midi.duration * progress) / Math.max(1, totalDuration);
          progressBar.style.width = `${Math.round(overall * 100)}%`;
          progressLabel.textContent = `${Math.round(overall * 100)}%`;
        },
      });
      addDownload(blob, filename);
      completedDuration += midi.duration;
    }
    progressBar.style.width = "100%";
    progressLabel.textContent = "完了";
    statusMessage.textContent = `${parsedFiles.length}本のMP4を作成しました。各リンクから保存できます。`;
    renderButton.querySelector("span:nth-child(2)").textContent = "変換完了";
  } catch (error) {
    statusMessage.textContent = error instanceof Error ? error.message : String(error);
    progressLabel.textContent = "エラー";
    renderButton.querySelector("span:nth-child(2)").textContent = "再度変換する";
  } finally {
    backgroundBitmap?.close();
    renderButton.disabled = false;
  }
});

browserReady();
renderQueue();