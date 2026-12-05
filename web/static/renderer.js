import { BasicMIDI } from "spessasynth_core";
import { WorkletSynthesizer } from "spessasynth_lib";
import {
  AudioBufferSource,
  BufferTarget,
  CanvasSource,
  Mp4OutputFormat,
  Output,
  Quality,
  getFirstEncodableVideoCodec,
} from "mediabunny";

const MAX_NOTES = 100_000;
const BLACK_PITCHES = new Set([1, 3, 6, 8, 10]);
const BASE_HUES = [0.55, 0.08, 0.33, 0.88, 0.15, 0.72, 0.45, 0.01, 0.62, 0.25, 0.95, 0.4, 0.12, 0.78, 0.5, 0.3];

function transposeMidi(midi, semitones) {
  if (!semitones) return;
  for (const track of midi.tracks) {
    if (track.channel === 9) continue;
    for (const note of track.notes) note.midi = Math.max(0, Math.min(127, note.midi + semitones));
  }
}

function getNotes(midi) {
  return midi.tracks.flatMap((track, trackIndex) => track.notes.map((note) => ({
    start: note.time,
    end: note.time + Math.max(0.02, note.duration),
    pitch: note.midi,
    track: trackIndex,
    channel: track.channel ?? 0,
  }))).sort((a, b) => a.start - b.start);
}

function noteBounds(notes, mode) {
  if (mode.includes("128")) return [0, 127];
  if (!mode.includes("自動")) return [21, 108];
  let low = Math.min(...notes.map((note) => note.pitch));
  let high = Math.max(...notes.map((note) => note.pitch));
  while (low > 0 && BLACK_PITCHES.has(low % 12)) low--;
  while (high < 127 && BLACK_PITCHES.has(high % 12)) high++;
  if (high - low < 24) {
    const middle = Math.floor((low + high) / 2);
    low = Math.max(0, middle - 12);
    high = Math.min(127, middle + 12);
  }
  return [low, high];
}

function buildKeyboard(width, keyHeight, top, low, high) {
  const whiteCount = Array.from({ length: high - low + 1 }, (_, index) => low + index).filter((note) => !BLACK_PITCHES.has(note % 12)).length;
  const whiteWidth = width / Math.max(1, whiteCount);
  const blackWidth = whiteWidth * 0.62;
  const keys = new Map();
  let whiteIndex = 0;
  for (let note = low; note <= high; note++) {
    if (BLACK_PITCHES.has(note % 12)) {
      const x = whiteIndex * whiteWidth - blackWidth / 2;
      keys.set(note, { x, width: blackWidth, y: top, height: keyHeight * 0.62, black: true });
    } else {
      const x = whiteIndex * whiteWidth;
      keys.set(note, { x, width: whiteWidth, y: top, height: keyHeight, black: false });
      whiteIndex++;
    }
  }
  return keys;
}

function buildPalette(track, channel, black) {
  const hue = (BASE_HUES[channel & 15] + (track >> 4) * 0.137) % 1;
  return `hsl(${Math.round(hue * 360)} 86% ${black ? 55 : 62}%)`;
}

function buildWaveLevels(audio, fps, frameCount, bars = 24) {
  const levels = new Float32Array(frameCount * bars);
  const left = audio.getChannelData(0);
  const right = audio.numberOfChannels > 1 ? audio.getChannelData(1) : left;
  const samplesPerFrame = audio.sampleRate / fps;
  for (let frame = 0; frame < frameCount; frame++) {
    const frameStart = Math.floor(frame * samplesPerFrame);
    for (let bar = 0; bar < bars; bar++) {
      const start = frameStart + Math.floor(bar * samplesPerFrame / bars);
      const end = Math.min(left.length, frameStart + Math.floor((bar + 1) * samplesPerFrame / bars));
      let sum = 0;
      for (let sample = start; sample < end; sample++) {
        const mono = (left[sample] + right[sample]) * 0.5;
        sum += mono * mono;
      }
      levels[frame * bars + bar] = Math.min(1, Math.sqrt(sum / Math.max(1, end - start)) * 5.2);
    }
  }
  return { levels, bars };
}

function formatTime(seconds) {
  const whole = Math.floor(Math.max(0, seconds));
  return `${String(Math.floor(whole / 60)).padStart(2, "0")}:${String(whole % 60).padStart(2, "0")}`;
}

function tempoAt(tempos, time) {
  let bpm = 120;
  for (const tempo of tempos) {
    if (tempo.time > time) break;
    bpm = tempo.bpm;
  }
  return bpm;
}

function drawBackground(ctx, width, height, image, brightness) {
  ctx.fillStyle = "#12171c";
  ctx.fillRect(0, 0, width, height);
  if (image) {
    const coverScale = Math.max(width / image.width, height / image.height);
    const sourceWidth = width / coverScale;
    const sourceHeight = height / coverScale;
    ctx.save();
    ctx.filter = `brightness(${brightness})`;
    ctx.drawImage(image, (image.width - sourceWidth) / 2, (image.height - sourceHeight) / 2, sourceWidth, sourceHeight, 0, 0, width, height);
    ctx.restore();
  } else {
    for (let y = 0; y < height; y += 35) {
      ctx.fillStyle = "rgba(148, 166, 175, 0.045)";
      ctx.fillRect(0, y, width, 1);
    }
  }
}

function drawWaveform(ctx, data, frame, width, keyboardTop, scale) {
  if (!data) return;
  const barWidth = width / data.bars;
  for (let bar = 0; bar < data.bars; bar++) {
    const level = data.levels[frame * data.bars + bar] ?? 0;
    const barHeight = Math.round(level * 48 * scale);
    if (barHeight < 1) continue;
    const hue = (195 - level * 155 + 360) % 360;
    ctx.fillStyle = `hsla(${hue}, 88%, 58%, 0.78)`;
    ctx.fillRect(bar * barWidth + 2, keyboardTop - barHeight, Math.max(1, barWidth - 4), barHeight);
  }
}

function drawKeyboard(ctx, keys, low, high, pressed) {
  for (let note = low; note <= high; note++) {
    const key = keys.get(note);
    if (!key || key.black) continue;
    ctx.fillStyle = pressed.get(note) || "#edf1ee";
    ctx.fillRect(key.x, key.y, key.width, key.height);
    ctx.strokeStyle = "rgba(24, 35, 29, 0.45)";
    ctx.lineWidth = 1;
    ctx.strokeRect(key.x, key.y, key.width, key.height);
  }
  for (let note = low; note <= high; note++) {
    const key = keys.get(note);
    if (!key || !key.black) continue;
    ctx.fillStyle = pressed.get(note) || "#111518";
    ctx.fillRect(key.x, key.y, key.width, key.height);
    ctx.strokeStyle = "#080a0b";
    ctx.strokeRect(key.x, key.y, key.width, key.height);
  }
}

function drawOverlay(ctx, settings, noteCount, played, nps, polyphony, bpm, time, total, width, scale, keyboardTop) {
  const lines = [];
  if (settings.osd_time) lines.push(`TIME ${formatTime(time)} / ${formatTime(total)}`);
  if (settings.osd_notes) lines.push(`NOTES ${played.toLocaleString()} / ${noteCount.toLocaleString()}`);
  if (settings.osd_nps) lines.push(`NPS ${nps}`);
  if (settings.osd_poly) lines.push(`POLY ${polyphony}`);
  if (settings.osd_bpm) lines.push(`BPM ${bpm.toFixed(1)}`);
  if (!lines.length) return;
  const fontSize = Math.max(12, Math.round(14 * scale));
  const padding = Math.round(12 * scale);
  const lineHeight = Math.round(21 * scale);
  ctx.font = `500 ${fontSize}px "DM Mono", monospace`;
  const textWidth = Math.max(...lines.map((line) => ctx.measureText(line).width));
  const boxWidth = Math.ceil(textWidth + padding * 2);
  const boxHeight = lines.length * lineHeight + padding;
  const x = settings.osd_position.includes("右") ? width - boxWidth - padding : padding;
  const y = settings.osd_position.includes("下") ? keyboardTop - boxHeight - padding : padding;
  ctx.fillStyle = "rgba(9, 14, 17, 0.62)";
  ctx.fillRect(x, y, boxWidth, boxHeight);
  ctx.fillStyle = "#f4f7f5";
  lines.forEach((line, index) => ctx.fillText(line, x + padding, y + padding + fontSize + index * lineHeight));
}

function drawTitle(ctx, settings, time, width, height, scale) {
  if (!settings.use_title || time > 3) return;
  const title = settings.title.trim();
  const credit = settings.credit.trim();
  if (!title && !credit) return;
  const fade = Math.max(0, Math.min(1, (3 - time) / 0.5, time / 0.35));
  ctx.save();
  ctx.globalAlpha = fade;
  ctx.fillStyle = "rgba(7, 11, 13, 0.46)";
  ctx.fillRect(0, height * 0.37, width, height * 0.2);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `700 ${Math.round(46 * scale)}px "Noto Sans JP", sans-serif`;
  ctx.fillStyle = "#ffffff";
  if (title) ctx.fillText(title, width / 2, height * (credit ? 0.45 : 0.48), width * 0.9);
  if (credit) {
    ctx.font = `500 ${Math.round(26 * scale)}px "Noto Sans JP", sans-serif`;
    ctx.fillStyle = "#b8e2ff";
    ctx.fillText(credit, width / 2, height * (title ? 0.51 : 0.48), width * 0.9);
  }
  ctx.restore();
}

function drawFrame(ctx, state, frame, time) {
  const { width, height, settings, image, notes, keys, low, high, keyboardTop, scale, wave, duration, midi } = state;
  drawBackground(ctx, width, height, image, Number(settings.brightness));
  drawWaveform(ctx, wave, frame, width, keyboardTop, scale);
  const lookahead = keyboardTop / (220 * scale * Number(settings.speed));
  while (state.right < notes.length && notes[state.right].start <= time + lookahead) state.right++;
  while (state.left < state.right && notes[state.left].end < time) state.left++;
  while (state.played < notes.length && notes[state.played].start <= time) state.played++;
  while (state.npsIndex < state.played && notes[state.npsIndex].start < time - 1) state.npsIndex++;
  const pressed = new Map();
  let polyphony = 0;
  const pixelsPerSecond = 220 * scale * Number(settings.speed);

  for (let index = state.left; index < state.right; index++) {
    const note = notes[index];
    const key = keys.get(note.pitch);
    const noteBottom = Math.min(keyboardTop, keyboardTop - (note.start - time) * pixelsPerSecond);
    const noteTop = Math.max(0, keyboardTop - (note.end - time) * pixelsPerSecond);
    if (note.start <= time && note.end >= time) {
      polyphony++;
      if (key) pressed.set(note.pitch, buildPalette(note.track, note.channel, key.black));
    }
    if (!key || noteBottom <= noteTop) continue;
    const color = buildPalette(note.track, note.channel, key.black);
    ctx.fillStyle = "rgba(5, 8, 10, 0.7)";
    ctx.fillRect(key.x + 1, noteTop, Math.max(1, key.width - 2), noteBottom - noteTop);
    ctx.fillStyle = color;
    ctx.fillRect(key.x + 3, noteTop + 1, Math.max(1, key.width - 6), Math.max(1, noteBottom - noteTop - 2));
    if (note.start <= time) {
      const headHeight = Math.min(5 * scale, noteBottom - noteTop);
      ctx.fillStyle = "rgba(255,255,255,0.82)";
      ctx.fillRect(key.x + 3, noteBottom - headHeight, Math.max(1, key.width - 6), headHeight);
    }
  }

  if (settings.aura && pressed.size) {
    for (const [pitch, color] of pressed) {
      const key = keys.get(pitch);
      const gradient = ctx.createLinearGradient(0, keyboardTop - 62 * scale, 0, keyboardTop);
      gradient.addColorStop(0, "rgba(255,255,255,0)");
      gradient.addColorStop(1, color);
      ctx.globalAlpha = 0.32;
      ctx.fillStyle = gradient;
      ctx.fillRect(key.x, keyboardTop - 62 * scale, key.width, 62 * scale);
      ctx.globalAlpha = 1;
    }
  }
  drawKeyboard(ctx, keys, low, high, pressed);
  if (settings.seekbar) {
    ctx.fillStyle = "rgba(210, 220, 220, 0.32)";
    ctx.fillRect(0, keyboardTop - 4 * scale, width, 4 * scale);
    ctx.fillStyle = "#00d2ff";
    ctx.fillRect(0, keyboardTop - 4 * scale, width * Math.min(1, time / Math.max(1, midi.duration)), 4 * scale);
  }
  drawOverlay(ctx, settings, notes.length, state.played, state.played - state.npsIndex, polyphony, tempoAt(midi.header.tempos, time), time, duration, width, scale, keyboardTop);
  drawTitle(ctx, settings, time, width, height, scale);
}

async function findAudioCodec(supportedCodecs, sampleRate) {
  const candidates = [
    {
      codec: "opus",
      config: { codec: "opus", sampleRate: 48_000, numberOfChannels: 2, bitrate: 192_000 },
    },
    {
      codec: "aac",
      config: { codec: "mp4a.40.2", sampleRate, numberOfChannels: 2, bitrate: 192_000 },
    },
  ];

  for (const candidate of candidates) {
    if (!supportedCodecs.includes(candidate.codec)) continue;
    try {
      const result = await AudioEncoder.isConfigSupported(candidate.config);
      if (!result.supported) continue;
      let encodeError = null;
      const encoder = new AudioEncoder({
        output: () => {},
        error: (error) => { encodeError = error; },
      });
      encoder.configure(result.config);
      const frames = candidate.codec === "opus" ? 192 : 441;
      const data = new Float32Array(frames * 2);
      const audioData = new AudioData({
        format: "f32",
        sampleRate: result.config.sampleRate,
        numberOfFrames: frames,
        numberOfChannels: 2,
        timestamp: 0,
        data,
      });
      encoder.encode(audioData);
      await encoder.flush();
      audioData.close();
      encoder.close();
      if (encodeError) continue;
      return candidate.codec;
    } catch {
      continue;
    }
  }
  return null;
}

async function synthesize(midi, file, soundfontBuffer, sampleRate, duration) {
  const midiBytes = midi.toArray();
  const midiBuffer = midiBytes.buffer.slice(midiBytes.byteOffset, midiBytes.byteOffset + midiBytes.byteLength);
  const basicMidi = BasicMIDI.fromArrayBuffer(midiBuffer, file.name);
  const context = new OfflineAudioContext(2, Math.ceil(sampleRate * duration), sampleRate);
  const workletUrl = new URL(`${import.meta.env.BASE_URL}spessasynth_processor.min.js`, window.location.href);
  await context.audioWorklet.addModule(workletUrl);
  const synth = new WorkletSynthesizer(context, { eventsEnabled: false });
  try {
    synth.connect(context.destination);
    await synth.startOfflineRender({
      soundBankList: [{ bankOffset: 0, soundBankBuffer: soundfontBuffer.slice(0) }],
      midiSequence: basicMidi,
      loopCount: 0,
    });
    await synth.isReady;
    return await context.startRendering();
  } finally {
    synth.destroy();
  }
}

export async function renderMidiVideo({ file, midi, soundfontBuffer, settings, backgroundBitmap, onProgress }) {
  transposeMidi(midi, Number(settings.transpose));
  const notes = getNotes(midi);
  if (!notes.length) throw new Error(`${file.name}: ノートが見つかりません。`);
  if (notes.length > MAX_NOTES) throw new Error(`${file.name}: ノート数が${MAX_NOTES.toLocaleString()}を超えています。`);
  const midiDuration = Math.max(midi.duration, ...notes.map((note) => note.end));
  const duration = midiDuration + 2;
  const [width, height] = settings.resolution.split("x").map(Number);
  const fps = Number(settings.fps);
  const frameCount = Math.ceil(duration * fps);
  const sampleRate = 44100;

  onProgress({ stage: "SoundFontで音声を合成しています…", progress: 0.02 });
  const audioBuffer = await synthesize(midi, file, soundfontBuffer, sampleRate, duration);
  const outputFormat = new Mp4OutputFormat();
  const videoCodec = await getFirstEncodableVideoCodec(outputFormat.getSupportedVideoCodecs(), { width, height });
  let audioCodec = null;
  try {
    audioCodec = await findAudioCodec(outputFormat.getSupportedAudioCodecs(), sampleRate);
  } catch {
    audioCodec = null;
  }
  if (!videoCodec) {
    throw new Error("このブラウザーはMP4動画エンコードに対応していません。ChromeまたはEdgeをお試しください。");
  }

  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d", { alpha: false });
  if (!ctx) throw new Error("映像キャンバスを作成できませんでした。");
  const output = new Output({ format: outputFormat, target: new BufferTarget() });
  const quality = new Quality(settings.quality);
  const videoSource = new CanvasSource(canvas, { codec: videoCodec, quality });
  output.addVideoTrack(videoSource, { frameRate: fps });
  let audioSource = null;
  if (audioCodec) {
    audioSource = new AudioBufferSource({ codec: audioCodec, quality });
    output.addAudioTrack(audioSource);
  }
  output.setMetadataTags({ title: settings.title.trim() || file.name.replace(/\.midi?$/i, ""), artist: settings.credit.trim() });
  await output.start();
  if (audioSource) {
    try {
      await audioSource.add(audioBuffer);
    } catch (error) {
      throw new Error(`音声エンコードを開始できませんでした: ${error instanceof Error ? error.message : String(error)}`);
    }
  }

  const scale = height / 540;
  const keyboardHeight = Math.round(85 * scale);
  const keyboardTop = height - keyboardHeight;
  const [low, high] = noteBounds(notes, settings.note_range);
  const state = {
    width,
    height,
    settings,
    image: backgroundBitmap,
    notes,
    keys: buildKeyboard(width, keyboardHeight, keyboardTop, low, high),
    low,
    high,
    keyboardTop,
    scale,
    wave: settings.spectrum ? buildWaveLevels(audioBuffer, fps, frameCount) : null,
    duration,
    midi,
    left: 0,
    right: 0,
    played: 0,
    npsIndex: 0,
  };

  for (let frame = 0; frame < frameCount; frame++) {
    const time = frame / fps;
    drawFrame(ctx, state, frame, time);
    await videoSource.add(time, 1 / fps);
    if (frame % 6 === 0) {
      onProgress({ stage: `MP4を書き出しています… ${Math.floor((frame / frameCount) * 100)}%`, progress: 0.08 + 0.9 * frame / frameCount });
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }
  }
  onProgress({ stage: "MP4を確定しています…", progress: 0.99 });
  await output.finalize();
  const buffer = output.target.buffer;
  if (!buffer) throw new Error("MP4出力が空でした。");
  return new Blob([buffer], { type: "video/mp4" });
}