import os
import wave
import struct
import ctypes
import shutil
import threading
import subprocess
import colorsys
try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    tk = None
    filedialog = messagebox = ttk = None
import numpy as np
from numba import njit

class OmniMidiConfigLoader:
    @staticmethod
    def get_active_soundfonts():
        appdata = os.environ.get("APPDATA", "")
        list_dir = os.path.join(appdata, "OmniMIDI", "lists")
        found_sf2 = []
        for name in ["OmniMIDI_A.omlist", "OmniMIDI_B.omlist", "OmniMIDI_C.omlist", "OmniMIDI_D.omlist"]:
            p = os.path.join(list_dir, name)
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith("#") or line.startswith(";"):
                            continue
                        sf_raw, *_ = line.split("|")
                        sf_path = sf_raw.strip().strip('"')
                        if os.path.exists(sf_path) and sf_path.lower().endswith((".sf2", ".sfz")):
                            found_sf2.append(sf_path)
                if found_sf2:
                    break
        return found_sf2

class BassMidiOfflineRenderer:
    @staticmethod
    def find_dlls():
        search_dirs = [
            r"C:\Windows\System32\OmniMIDI",
            r"C:\Windows\System32",
            r"C:\Program Files\OmniMIDI",
            r"C:\Program Files (x86)\OmniMIDI",
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "OmniMIDI"),
        ]
        for d in search_dirs:
            b = os.path.join(d, "bass.dll")
            bm = os.path.join(d, "bassmidi.dll")
            if os.path.exists(b) and os.path.exists(bm):
                return b, bm
        return None, None

    @staticmethod
    def render(midi_file, sf2_list, wav_out, lead_in_sec=0.0):
        if os.name != "nt":
            if not sf2_list:
                raise RuntimeError("SoundFont(.sf2)を指定してください。")
            fluidsynth = shutil.which("fluidsynth")
            if fluidsynth is None:
                raise RuntimeError("FluidSynthが見つかりません。")
            cmd = [
                fluidsynth, "-ni", "-g", "0.8", "-r", "44100", "-T", "wav", "-O", "s16", "-F", wav_out,
                sf2_list[0], midi_file,
            ]
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if result.returncode != 0 or not os.path.exists(wav_out):
                detail = result.stderr.decode("utf-8", errors="replace")[-800:]
                raise RuntimeError(f"FluidSynthでの音声合成に失敗しました:\n{detail}")
            if lead_in_sec > 0.0:
                temp_wav = wav_out + ".tmp"
                with wave.open(wav_out, "rb") as source:
                    params = source.getparams()
                    pcm = source.readframes(source.getnframes())
                silence_size = int(round(params.framerate * lead_in_sec)) * params.nchannels * params.sampwidth
                with wave.open(temp_wav, "wb") as output:
                    output.setnchannels(params.nchannels)
                    output.setsampwidth(params.sampwidth)
                    output.setframerate(params.framerate)
                    output.writeframes(b"\x00" * silence_size + pcm)
                os.replace(temp_wav, wav_out)
            return

        bass_path, bassmidi_path = BassMidiOfflineRenderer.find_dlls()
        if not bass_path:
            raise RuntimeError("OmniMIDIの bass.dll / bassmidi.dll が見つかりません。")
        if not sf2_list:
            raise RuntimeError("有効なSoundFontが見つかりません。OmniMIDIでSF2を設定してください。")

        os.add_dll_directory(os.path.dirname(bass_path))
        bass = ctypes.WinDLL(bass_path)
        bassmidi = ctypes.WinDLL(bassmidi_path)

        bass.BASS_Init.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
        bass.BASS_Init.restype = ctypes.c_bool
        bass.BASS_Init(0, 44100, 0, None, None)

        bassmidi.BASS_MIDI_FontInit.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
        bassmidi.BASS_MIDI_FontInit.restype = ctypes.c_uint32

        class BASS_MIDI_FONT(ctypes.Structure):
            _fields_ = [("font", ctypes.c_uint32), ("preset", ctypes.c_int), ("bank", ctypes.c_int)]

        loaded_fonts = []
        font_structs = []
        for sf_path in sf2_list:
            hfont = bassmidi.BASS_MIDI_FontInit(sf_path, 0x80000000)
            if hfont:
                loaded_fonts.append(hfont)
                font_structs.append(BASS_MIDI_FONT(hfont, -1, 0))

        if not loaded_fonts:
            bass.BASS_Free()
            raise RuntimeError("SoundFontのロードに失敗しました。")

        bassmidi.BASS_MIDI_StreamCreateFile.argtypes = [
            ctypes.c_bool, ctypes.c_wchar_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint32, ctypes.c_uint32
        ]
        bassmidi.BASS_MIDI_StreamCreateFile.restype = ctypes.c_uint32
        stream = bassmidi.BASS_MIDI_StreamCreateFile(False, midi_file, 0, 0, 0x200000 | 0x80000000, 44100)
        if not stream:
            for hf in loaded_fonts:
                bassmidi.BASS_MIDI_FontFree(hf)
            bass.BASS_Free()
            raise RuntimeError("MIDIストリームの作成に失敗しました。")

        f_arr = (BASS_MIDI_FONT * len(font_structs))(*font_structs)
        bassmidi.BASS_MIDI_StreamSetFonts.argtypes = [ctypes.c_uint32, ctypes.POINTER(BASS_MIDI_FONT), ctypes.c_uint32]
        bassmidi.BASS_MIDI_StreamSetFonts(stream, f_arr, len(font_structs))

        bass.BASS_ChannelSetAttribute.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_float]
        bass.BASS_ChannelSetAttribute(stream, 0x12003, ctypes.c_float(1000.0))

        bass.BASS_ChannelGetData.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        bass.BASS_ChannelGetData.restype = ctypes.c_uint32

        buf_size = 131072
        buf = ctypes.create_string_buffer(buf_size)
        with wave.open(wav_out, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(44100)
            if lead_in_sec > 0.0:
                silence_frames = int(round(44100 * lead_in_sec))
                wf.writeframes(b"\x00" * (silence_frames * 4))
            while True:
                got = bass.BASS_ChannelGetData(stream, buf, buf_size)
                if got == 0 or got == 0xFFFFFFFF:
                    break
                wf.writeframes(buf.raw[:got])

        bass.BASS_StreamFree(stream)
        for hf in loaded_fonts:
            bassmidi.BASS_MIDI_FontFree(hf)
        bass.BASS_Free()

@njit(cache=True)
def _parse_tracks_jit(data, track_starts, track_ends):
    total_notes = 0
    num_tracks = len(track_starts)
    for t_idx in range(num_tracks):
        pos = track_starts[t_idx]
        end_pos = track_ends[t_idx]
        running_status = 0
        while pos < end_pos:
            while pos < end_pos:
                b = data[pos]
                pos += 1
                if not (b & 0x80):
                    break
            if pos >= end_pos:
                break
            status = data[pos]
            if status & 0x80:
                pos += 1
                if status < 0xF0:
                    running_status = status
            else:
                status = running_status
            msg_type = status & 0xF0
            if msg_type == 0x90:
                if data[pos + 1] > 0:
                    total_notes += 1
                pos += 2
            elif msg_type in (0x80, 0xA0, 0xB0, 0xE0):
                pos += 2
            elif msg_type in (0xC0, 0xD0):
                pos += 1
            elif status == 0xFF:
                pos += 1
                mlen = 0
                while pos < end_pos:
                    b = data[pos]
                    pos += 1
                    mlen = (mlen << 7) | (b & 0x7F)
                    if not (b & 0x80):
                        break
                pos += mlen
            elif status in (0xF0, 0xF7):
                slen = 0
                while pos < end_pos:
                    b = data[pos]
                    pos += 1
                    slen = (slen << 7) | (b & 0x7F)
                    if not (b & 0x80):
                        break
                pos += slen

    out_start = np.empty(total_notes, dtype=np.int64)
    out_end = np.empty(total_notes, dtype=np.int64)
    out_pitch = np.empty(total_notes, dtype=np.int32)
    out_color_id = np.empty(total_notes, dtype=np.int32)

    tempo_ticks = np.empty(65536, dtype=np.int64)
    tempo_vals = np.empty(65536, dtype=np.int64)
    tempo_ticks[0] = 0
    tempo_vals[0] = 500000
    tempo_count = 1

    write_idx = 0
    max_tick = 0
    active_tick = np.full((16, 128), -1, dtype=np.int64)
    active_idx = np.full((16, 128), -1, dtype=np.int64)

    for t_idx in range(num_tracks):
        pos = track_starts[t_idx]
        end_pos = track_ends[t_idx]
        tick = 0
        running_status = 0
        active_tick.fill(-1)
        active_idx.fill(-1)

        while pos < end_pos:
            delta = 0
            while pos < end_pos:
                b = data[pos]
                pos += 1
                delta = (delta << 7) | (b & 0x7F)
                if not (b & 0x80):
                    break
            tick += delta
            if pos >= end_pos:
                break
            status = data[pos]
            if status & 0x80:
                pos += 1
                if status < 0xF0:
                    running_status = status
            else:
                status = running_status

            msg_type = status & 0xF0
            if msg_type == 0x90:
                note = data[pos]
                vel = data[pos + 1]
                pos += 2
                ch = status & 0x0F
                if vel > 0:
                    if active_tick[ch, note] == -1 and write_idx < total_notes:
                        active_tick[ch, note] = tick
                        active_idx[ch, note] = write_idx
                        out_start[write_idx] = tick
                        out_end[write_idx] = tick + 1
                        out_pitch[write_idx] = note
                        out_color_id[write_idx] = (t_idx * 16 + ch) & 255
                        write_idx += 1
                else:
                    idx = active_idx[ch, note]
                    if idx != -1:
                        if tick > active_tick[ch, note]:
                            out_end[idx] = tick
                        active_tick[ch, note] = -1
                        active_idx[ch, note] = -1
            elif msg_type == 0x80:
                note = data[pos]
                pos += 2
                ch = status & 0x0F
                idx = active_idx[ch, note]
                if idx != -1:
                    if tick > active_tick[ch, note]:
                        out_end[idx] = tick
                    active_tick[ch, note] = -1
                    active_idx[ch, note] = -1
            elif msg_type in (0xA0, 0xB0, 0xE0):
                pos += 2
            elif msg_type in (0xC0, 0xD0):
                pos += 1
            elif status == 0xFF:
                meta_type = data[pos]
                pos += 1
                mlen = 0
                while pos < end_pos:
                    b = data[pos]
                    pos += 1
                    mlen = (mlen << 7) | (b & 0x7F)
                    if not (b & 0x80):
                        break
                if meta_type == 0x51 and mlen == 3 and tempo_count < 65536:
                    t_val = (np.int64(data[pos]) << 16) | (np.int64(data[pos + 1]) << 8) | np.int64(data[pos + 2])
                    tempo_ticks[tempo_count] = tick
                    tempo_vals[tempo_count] = t_val
                    tempo_count += 1
                pos += mlen
            elif status in (0xF0, 0xF7):
                slen = 0
                while pos < end_pos:
                    b = data[pos]
                    pos += 1
                    slen = (slen << 7) | (b & 0x7F)
                    if not (b & 0x80):
                        break
                pos += slen

        if tick > max_tick:
            max_tick = tick

    return out_start[:write_idx], out_end[:write_idx], out_pitch[:write_idx], out_color_id[:write_idx], tempo_ticks[:tempo_count], tempo_vals[:tempo_count], max_tick

class UltraFastMidiParser:
    @staticmethod
    def parse(midi_file):
        data = np.fromfile(midi_file, dtype=np.uint8)
        if len(data) < 14 or bytes(data[:4].tolist()) != b"MThd":
            raise RuntimeError("有効なMIDIヘッダが見つかりません。")

        hdr_len, fmt, num_tracks, division = struct.unpack(">IHHH", bytes(data[4:14].tolist()))
        pos = 8 + hdr_len
        t_starts = []
        t_ends = []

        while pos + 8 <= len(data):
            cid = bytes(data[pos:pos+4].tolist())
            clen, = struct.unpack(">I", bytes(data[pos+4:pos+8].tolist()))
            pos += 8
            if cid == b"MTrk":
                t_starts.append(pos)
                t_ends.append(pos + clen)
            pos += clen

        s_tk, e_tk, pitch, color_id, tmp_tk, tmp_val, max_tick = _parse_tracks_jit(
            data, np.array(t_starts, dtype=np.int64), np.array(t_ends, dtype=np.int64)
        )

        if len(s_tk) == 0:
            return np.empty(0), np.empty(0), np.empty(0, dtype=np.int32), np.empty(0, dtype=np.int32), 2.0, np.array([0.0]), np.array([120.0])

        t_order = np.argsort(tmp_tk, kind="mergesort")
        tmp_tk = tmp_tk[t_order]
        tmp_val = tmp_val[t_order]

        t_secs = np.zeros(len(tmp_tk), dtype=np.float64)
        if len(tmp_tk) > 1:
            dt = np.diff(tmp_tk).astype(np.float64)
            t_secs[1:] = np.cumsum((dt / division) * (tmp_val[:-1] / 1_000_000.0))

        def ticks_to_secs(tk_arr):
            idx = np.searchsorted(tmp_tk, tk_arr, side="right") - 1
            idx = np.clip(idx, 0, len(tmp_tk) - 1)
            return t_secs[idx] + ((tk_arr - tmp_tk[idx]) / division) * (tmp_val[idx] / 1_000_000.0)

        order = np.argsort(s_tk)
        s_sec = ticks_to_secs(s_tk[order])
        e_sec = ticks_to_secs(e_tk[order])
        p_sorted = pitch[order]
        c_sorted = color_id[order]

        bpms = 60_000_000.0 / np.maximum(1, tmp_val)
        total_sec = float(ticks_to_secs(np.array([max_tick], dtype=np.int64)).item()) + 2.0
        return s_sec, e_sec, p_sorted, c_sorted, total_sec, t_secs, bpms

def build_color_palettes():
    white_pal = np.zeros((256, 3), dtype=np.uint8)
    black_pal = np.zeros((256, 3), dtype=np.uint8)
    white_border = np.zeros((256, 3), dtype=np.uint8)
    black_border = np.zeros((256, 3), dtype=np.uint8)

    base_hues = [
        0.55, 0.08, 0.33, 0.88, 0.15, 0.72, 0.45, 0.01,
        0.62, 0.25, 0.95, 0.40, 0.12, 0.78, 0.50, 0.30
    ]
    for i in range(256):
        ch = i & 15
        trk = i >> 4
        hue = (base_hues[ch] + trk * 0.137) % 1.0

        rw, gw, bw = colorsys.hsv_to_rgb(hue, 0.85, 1.0)
        rb, gb, bb = colorsys.hsv_to_rgb(hue, 0.92, 0.74)
        white_pal[i] = (int(rw * 255), int(gw * 255), int(bw * 255))
        black_pal[i] = (int(rb * 255), int(gb * 255), int(bb * 255))

        rwb, gwb, bwb = colorsys.hsv_to_rgb(hue, 0.95, 0.38)
        rbb, gbb, bbb = colorsys.hsv_to_rgb(hue, 0.98, 0.25)
        white_border[i] = (int(rwb * 255), int(gwb * 255), int(bwb * 255))
        black_border[i] = (int(rbb * 255), int(gbb * 255), int(bbb * 255))

    return white_pal, black_pal, white_border, black_border

def load_custom_background(img_path, w, h, brightness):
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", img_path,
        "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0 or len(res.stdout) < w * h * 3:
        raise RuntimeError("背景画像の読み込みに失敗しました。対応形式か確認してください。")
    arr = np.frombuffer(res.stdout[:w * h * 3], dtype=np.uint8).reshape((h, w, 3)).copy()
    arr = np.clip(arr.astype(np.float32) * brightness, 0, 255).astype(np.uint8)
    return arr

def build_title_overlay_rgba(title_text, credit_text, w, h, scale):
    font_candidates = [
        r"C:\Windows\Fonts\meiryob.ttc",
        r"C:\Windows\Fonts\YuGothB.ttc",
        r"C:\Windows\Fonts\msgothic.ttc",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    ]
    font_file = None
    for f in font_candidates:
        if os.path.exists(f):
            font_file = f.replace("\\", "/").replace(":", "\\:")
            break
    if not font_file:
        return None

    t_size = max(24, int(round(46 * scale)))
    c_size = max(16, int(round(26 * scale)))
    filters = []

    if title_text.strip():
        with open("temp_title.txt", "w", encoding="utf-8") as tf:
            tf.write(title_text.strip())
        y_expr = f"(h-text_h)/2-{int(round(28 * scale))}" if credit_text.strip() else "(h-text_h)/2"
        filters.append(
            f"drawtext=fontfile='{font_file}':textfile='temp_title.txt':fontcolor=white:fontsize={t_size}:"
            f"shadowcolor=black@0.85:shadowx=3:shadowy=3:x=(w-text_w)/2:y={y_expr}"
        )

    if credit_text.strip():
        with open("temp_credit.txt", "w", encoding="utf-8") as cf:
            cf.write(credit_text.strip())
        y_expr = f"(h-text_h)/2+{int(round(34 * scale))}" if title_text.strip() else "(h-text_h)/2"
        filters.append(
            f"drawtext=fontfile='{font_file}':textfile='temp_credit.txt':fontcolor=0xB8E2FF:fontsize={c_size}:"
            f"shadowcolor=black@0.85:shadowx=2:shadowy=2:x=(w-text_w)/2:y={y_expr}"
        )

    if not filters:
        return None

    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=black@0.0:s={w}x{h}:d=0.1,format=rgba",
        "-vf", ",".join(filters),
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "-"
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for tmp in ("temp_title.txt", "temp_credit.txt"):
        if os.path.exists(tmp):
            os.remove(tmp)
    if res.returncode != 0 or len(res.stdout) < w * h * 4:
        return None
    return np.frombuffer(res.stdout[:w * h * 4], dtype=np.uint8).reshape((h, w, 4)).copy()

FONT_5X7 = {
    "0": [0x1E,0x21,0x23,0x25,0x29,0x31,0x1E], "1": [0x08,0x18,0x08,0x08,0x08,0x08,0x1C],
    "2": [0x1E,0x21,0x01,0x06,0x18,0x20,0x3F], "3": [0x3F,0x02,0x04,0x0E,0x01,0x21,0x1E],
    "4": [0x02,0x06,0x0A,0x12,0x3F,0x02,0x02], "5": [0x3F,0x20,0x3E,0x01,0x01,0x21,0x1E],
    "6": [0x0E,0x10,0x20,0x3E,0x21,0x21,0x1E], "7": [0x3F,0x01,0x02,0x04,0x08,0x08,0x08],
    "8": [0x1E,0x21,0x21,0x1E,0x21,0x21,0x1E], "9": [0x1E,0x21,0x21,0x1F,0x01,0x02,0x1C],
    "A": [0x0C,0x12,0x21,0x21,0x3F,0x21,0x21], "B": [0x3E,0x21,0x21,0x3E,0x21,0x21,0x3E],
    "C": [0x1E,0x21,0x20,0x20,0x20,0x21,0x1E], "E": [0x3F,0x20,0x20,0x3E,0x20,0x20,0x3F],
    "I": [0x1C,0x08,0x08,0x08,0x08,0x08,0x1C], "L": [0x20,0x20,0x20,0x20,0x20,0x20,0x3F],
    "M": [0x21,0x33,0x2D,0x21,0x21,0x21,0x21], "N": [0x21,0x31,0x29,0x25,0x23,0x21,0x21],
    "O": [0x1E,0x21,0x21,0x21,0x21,0x21,0x1E], "P": [0x3E,0x21,0x21,0x3E,0x20,0x20,0x20],
    "S": [0x1F,0x20,0x20,0x1E,0x01,0x01,0x3E], "T": [0x3E,0x08,0x08,0x08,0x08,0x08,0x08],
    "V": [0x21,0x21,0x21,0x21,0x12,0x0C,0x0C], "Y": [0x21,0x21,0x12,0x0C,0x08,0x08,0x08],
    ":": [0x00,0x0C,0x0C,0x00,0x0C,0x0C,0x00], "/": [0x01,0x02,0x04,0x08,0x10,0x20,0x00],
    ",": [0x00,0x00,0x00,0x00,0x0C,0x0C,0x18], ".": [0x00,0x00,0x00,0x00,0x00,0x0C,0x0C],
    "-": [0x00,0x00,0x00,0x3F,0x00,0x00,0x00], " ": [0x00,0x00,0x00,0x00,0x00,0x00,0x00]
}

def draw_osd_lines(canvas, lines, scale, pos_mode="左上", y_kb=0):
    if not lines:
        return
    px = max(2, int(round(2 * scale)))
    char_w = 6 * px
    line_h = 10 * px
    pad = int(round(10 * scale))
    max_chars = max(len(s) for s in lines)
    H, W = canvas.shape[0], canvas.shape[1]
    box_w = min(W - pad * 2, pad * 2 + max_chars * char_w)
    box_h = min(H - pad * 2, pad * 2 + len(lines) * line_h)

    bx = (W - pad - box_w) if ("右" in pos_mode) else pad
    by = max(pad, (y_kb - pad - box_h)) if ("下" in pos_mode and y_kb > 0) else pad

    region = canvas[by:by + box_h, bx:bx + box_w]
    canvas[by:by + box_h, bx:bx + box_w] = (region.astype(np.uint16) * 45 // 100).astype(np.uint8)

    for li, text in enumerate(lines):
        cy = by + pad + li * line_h
        for ci, ch in enumerate(text.upper()):
            glyph = FONT_5X7.get(ch, FONT_5X7[" "])
            cx = bx + pad + ci * char_w
            if cx + 5 * px >= bx + box_w:
                break
            for r in range(7):
                row_bits = glyph[r]
                if row_bits == 0:
                    continue
                for c in range(5):
                    if row_bits & (1 << (4 - c)):
                        y0 = cy + r * px
                        x0 = cx + c * px
                        canvas[y0:y0 + px, x0:x0 + px] = (245, 250, 255)

def draw_key_aura(canvas, min_note, max_note, pressed_color, kx0, kx1, kblk, white_pal, black_pal, y_kb, scale):
    aura_h = max(12, int(round(65 * scale)))
    y0 = max(0, y_kb - aura_h)
    h = y_kb - y0
    if h <= 1:
        return
    grad = np.linspace(0.0, 0.55, h, dtype=np.float32)[:, None, None]
    inv = 1.0 - grad
    for n in range(min_note, max_note + 1):
        cid = pressed_color[n]
        if cid < 0:
            continue
        x0, x1 = kx0[n], kx1[n]
        if x1 <= x0:
            continue
        col = white_pal[cid] if kblk[n] == 0 else black_pal[cid]
        reg = canvas[y0:y_kb, x0:x1].astype(np.float32)
        canvas[y0:y_kb, x0:x1] = np.clip(reg * inv + col.astype(np.float32) * grad, 0, 255).astype(np.uint8)

def draw_seek_bar(canvas, progress_ratio, y_kb, scale):
    bar_h = max(3, int(round(4 * scale)))
    y0 = max(0, y_kb - bar_h)
    w = canvas.shape[1]
    fill_w = max(0, min(w, int(round(w * progress_ratio))))
    canvas[y0:y_kb, 0:w] = (35, 40, 52)
    if fill_w > 0:
        canvas[y0:y_kb, 0:fill_w] = (0, 210, 255)

class AudioSpectrumAnalyzer:
    def __init__(self, wav_path, fps, total_frames, num_bars=24):
        self.num_bars = num_bars
        self.levels = np.zeros((total_frames, num_bars), dtype=np.float32)
        with wave.open(wav_path, "rb") as wf:
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size >= 2:
            mono = 0.5 * (samples[0::2] + samples[1::2])
        else:
            mono = np.zeros(1, dtype=np.float32)

        win_size = 2048
        window = np.hanning(win_size).astype(np.float32)
        freqs = np.fft.rfftfreq(win_size, 1.0 / sr)
        edges = np.geomspace(40.0, 12000.0, num_bars + 1)
        band_slices = []
        for b in range(num_bars):
            idx = np.where((freqs >= edges[b]) & (freqs < edges[b + 1]))[0]
            if len(idx) == 0:
                band_slices.append((1, 2))
            else:
                band_slices.append((int(idx[0]), int(idx[-1]) + 1))

        prev = np.zeros(num_bars, dtype=np.float32)
        for f in range(total_frames):
            center = int((f / fps) * sr)
            s0 = max(0, center - win_size // 2)
            chunk = mono[s0:s0 + win_size]
            if len(chunk) < win_size:
                chunk = np.pad(chunk, (0, win_size - len(chunk)))
            mag = np.abs(np.fft.rfft(chunk * window))
            cur = np.zeros(num_bars, dtype=np.float32)
            for b, (i0, i1) in enumerate(band_slices):
                val = float(np.mean(mag[i0:i1]))
                cur[b] = min(1.0, np.log1p(val * 3.2) / 4.2)
            prev = np.maximum(cur, prev * 0.78)
            self.levels[f] = prev

    def draw(self, canvas, frame_idx, y_kb, scale):
        if frame_idx >= len(self.levels):
            return
        lv = self.levels[frame_idx]
        w = canvas.shape[1]
        max_h = int(round(75 * scale))
        bar_w = w / self.num_bars
        gap = max(2, int(round(3 * scale)))
        for b in range(self.num_bars):
            bh = int(lv[b] * max_h)
            if bh <= 1:
                continue
            x0 = int(b * bar_w) + gap
            x1 = int((b + 1) * bar_w) - gap
            if x1 <= x0:
                x1 = x0 + 1
            y0 = max(0, y_kb - bh)
            hue = (0.52 - 0.45 * lv[b]) % 1.0
            r, g, bl = colorsys.hsv_to_rgb(hue, 0.85, 1.0)
            col = np.array([int(r * 255), int(g * 255), int(bl * 255)], dtype=np.uint16)
            region = canvas[y0:y_kb, x0:x1].astype(np.uint16)
            canvas[y0:y_kb, x0:x1] = ((region * 35 + col * 65) // 100).astype(np.uint8)

class WinDropHook:
    def __init__(self, widget, callback):
        self.widget = widget
        self.callback = callback
        self.widget.update_idletasks()
        hwnd = widget.winfo_id()
        self.user32 = ctypes.windll.user32
        self.shell32 = ctypes.windll.shell32

        self.user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        self.user32.SetWindowLongPtrW.restype = ctypes.c_void_p
        self.user32.CallWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        self.user32.CallWindowProcW.restype = ctypes.c_ssize_t
        self.shell32.DragAcceptFiles.argtypes = [ctypes.c_void_p, ctypes.c_bool]
        self.shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint]
        self.shell32.DragQueryFileW.restype = ctypes.c_uint
        self.shell32.DragFinish.argtypes = [ctypes.c_void_p]

        self.shell32.DragAcceptFiles(hwnd, True)
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)
        self._proc = WNDPROC(self._wnd_proc)
        self._old_proc = self.user32.SetWindowLongPtrW(hwnd, -4, self._proc)

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        if msg == 0x0233:
            count = self.shell32.DragQueryFileW(wparam, 0xFFFFFFFF, None, 0)
            files = []
            for i in range(count):
                ln = self.shell32.DragQueryFileW(wparam, i, None, 0) + 1
                buf = ctypes.create_unicode_buffer(ln)
                self.shell32.DragQueryFileW(wparam, i, buf, ln)
                files.append(buf.value)
            self.shell32.DragFinish(wparam)
            self.widget.after(10, lambda f=files: self.callback(f))
            return 0
        return self.user32.CallWindowProcW(self._old_proc, hwnd, msg, wparam, lparam)
def create_transposed_midi(src_path, dst_path, semitones):
    if semitones == 0:
        shutil.copyfile(src_path, dst_path)
        return
    raw = bytearray(np.fromfile(src_path, dtype=np.uint8).tobytes())
    hdr_len = struct.unpack(">I", raw[4:8])[0]
    pos = 8 + hdr_len
    while pos + 8 <= len(raw):
        cid = bytes(raw[pos:pos+4])
        clen = struct.unpack(">I", raw[pos+4:pos+8])[0]
        pos += 8
        end_pos = min(len(raw), pos + clen)
        if cid == b"MTrk":
            p = pos
            rs = 0
            while p < end_pos:
                while p < end_pos:
                    b = raw[p]; p += 1
                    if not (b & 0x80): break
                if p >= end_pos: break
                st = raw[p]
                if st & 0x80:
                    p += 1
                    if st < 0xF0: rs = st
                else:
                    st = rs
                mt = st & 0xF0
                ch = st & 0x0F
                if mt in (0x80, 0x90, 0xA0):
                    if ch != 9 and p < end_pos:
                        raw[p] = max(0, min(127, raw[p] + semitones))
                    p += 2
                elif mt in (0xB0, 0xE0):
                    p += 2
                elif mt in (0xC0, 0xD0):
                    p += 1
                elif st == 0xFF:
                    p += 1
                    ml = 0
                    while p < end_pos:
                        b = raw[p]; p += 1
                        ml = (ml << 7) | (b & 0x7F)
                        if not (b & 0x80): break
                    p += ml
                elif st in (0xF0, 0xF7):
                    sl = 0
                    while p < end_pos:
                        b = raw[p]; p += 1
                        sl = (sl << 7) | (b & 0x7F)
                        if not (b & 0x80): break
                    p += sl
        pos = end_pos
    with open(dst_path, "wb") as f:
        f.write(raw)

class MidiToMp4App:
    def __init__(self, root):
        self.root = root
        self.root.title("OmniMIDI連動 3000万ノーツ対応 超爆速 MP4 ツール Master")
        self.root.geometry("680x895")
        self.root.resizable(False, False)

        self.midi_path = tk.StringVar()
        self.out_path = tk.StringVar(value="output.mp4")
        self.bg_path = tk.StringVar(value="")
        self.bg_dim = tk.DoubleVar(value=0.45)
        self.sf_info = tk.StringVar(value="OmniMIDI設定を自動検出中...")
        self.res_var = tk.StringVar(value="1280x720 (HD)")
        self.fps_var = tk.StringVar(value="60")
        self.gpu_var = tk.StringVar(value="CPU (libx264)")
        self.range_var = tk.StringVar(value="標準 88鍵 (A0-C8)")
        self.speed_var = tk.DoubleVar(value=1.0)
        self.transpose_var = tk.IntVar(value=0)

        self.use_title = tk.BooleanVar(value=False)
        self.title_text = tk.StringVar(value="")
        self.credit_text = tk.StringVar(value="")
        self.batch_out_type = tk.StringVar(value="1本のMP4へ連結")
        self.batch_mode_var = tk.StringVar(value="2秒空け→3秒タイトル→2秒後再生")
        self.batch_gap_var = tk.DoubleVar(value=2.0)

        self.use_aura = tk.BooleanVar(value=True)
        self.use_seekbar = tk.BooleanVar(value=True)
        self.use_spectrum = tk.BooleanVar(value=True)
        self.osd_pos_var = tk.StringVar(value="左上")

        self.osd_time = tk.BooleanVar(value=True)
        self.osd_notes = tk.BooleanVar(value=True)
        self.osd_nps = tk.BooleanVar(value=True)
        self.osd_poly = tk.BooleanVar(value=True)
        self.osd_bpm = tk.BooleanVar(value=True)

        self.status_text = tk.StringVar(value="準備完了（MIDI・画像のドラッグ＆ドロップ対応）")
        self.sf_list = []
        self.batch_files = []

        self.create_widgets()
        self.refresh_omnimidi_sf()
        self.drop_hook = WinDropHook(self.root, self.on_files_dropped)

    def create_widgets(self):
        pad = {"padx": 10, "pady": 3}

        tk.Label(self.root, text="単一MIDI (.mid):").grid(row=0, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.midi_path, width=56).grid(row=0, column=1, **pad)
        tk.Button(self.root, text="選択", width=7, command=self.select_midi).grid(row=0, column=2, **pad)

        b_box = tk.LabelFrame(self.root, text="複数MIDI 一括連続変換キュー（D&D追加可・上/下/削除で並び替え）", padx=8, pady=4)
        b_box.grid(row=1, column=0, columnspan=3, sticky="ew", padx=12, pady=4)
        self.batch_listbox = tk.Listbox(b_box, height=4, width=62, selectmode=tk.SINGLE)
        self.batch_listbox.grid(row=0, column=0, rowspan=2, padx=(0, 6))

        btn_col1 = tk.Frame(b_box)
        btn_col1.grid(row=0, column=1, sticky="n")
        tk.Button(btn_col1, text="MIDI追加", width=8, command=self.add_batch_files).pack(side="left", padx=1)
        tk.Button(btn_col1, text="上へ ↑", width=7, command=self.move_batch_up).pack(side="left", padx=1)
        tk.Button(btn_col1, text="下へ ↓", width=7, command=self.move_batch_down).pack(side="left", padx=1)

        btn_col2 = tk.Frame(b_box)
        btn_col2.grid(row=1, column=1, sticky="s")
        tk.Button(btn_col2, text="選択削除", width=8, command=self.remove_batch_selected).pack(side="left", padx=1)
        tk.Button(btn_col2, text="全クリア", width=15, command=self.clear_batch_files).pack(side="left", padx=1)

        b_opt = tk.Frame(b_box)
        b_opt.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Combobox(b_opt, textvariable=self.batch_out_type, state="readonly", width=18,
                     values=["1本のMP4へ連結", "連番MP4（個別出力）"]).pack(side="left", padx=(0, 6))
        ttk.Combobox(b_opt, textvariable=self.batch_mode_var, state="readonly", width=31,
                     values=["2秒空け→3秒タイトル→2秒後再生", "タイトルなし（指定秒数空ける/連結）"]).pack(side="left", padx=(0, 6))
        tk.Label(b_opt, text="間隔:").pack(side="left")
        tk.Spinbox(b_opt, from_=0.0, to=30.0, increment=0.5, textvariable=self.batch_gap_var, width=4).pack(side="left", padx=2)

        tk.Label(self.root, text="使用SoundFont:").grid(row=2, column=0, sticky="w", **pad)
        tk.Label(self.root, textvariable=self.sf_info, fg="#005A9E", anchor="w", width=54).grid(row=2, column=1, sticky="w", **pad)
        tk.Button(self.root, text="再読込", width=7, command=self.refresh_omnimidi_sf).grid(row=2, column=2, **pad)

        tk.Label(self.root, text="出力先 (.mp4):").grid(row=3, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.out_path, width=56).grid(row=3, column=1, **pad)
        tk.Button(self.root, text="保存先", width=7, command=self.select_out).grid(row=3, column=2, **pad)

        tk.Label(self.root, text="背景画像 (D&D可):").grid(row=4, column=0, sticky="w", **pad)
        tk.Entry(self.root, textvariable=self.bg_path, width=56).grid(row=4, column=1, **pad)
        bg_btn_f = tk.Frame(self.root)
        bg_btn_f.grid(row=4, column=2, padx=5)
        tk.Button(bg_btn_f, text="画像", command=self.select_bg).pack(side="left")
        tk.Button(bg_btn_f, text="×", command=lambda: self.bg_path.set("")).pack(side="left", padx=2)

        tk.Label(self.root, text="背景明るさ/速度:").grid(row=5, column=0, sticky="w", **pad)
        sl_f = tk.Frame(self.root)
        sl_f.grid(row=5, column=1, columnspan=2, sticky="w", padx=10)
        tk.Scale(sl_f, from_=0.1, to=1.0, resolution=0.05, orient="horizontal", length=145, variable=self.bg_dim, showvalue=False).pack(side="left")
        self.lbl_dim = tk.Label(sl_f, text="45%", width=5)
        self.lbl_dim.pack(side="left")
        self.bg_dim.trace_add("write", lambda *_: self.lbl_dim.config(text=f"{int(round(self.bg_dim.get()*100))}%"))
        tk.Label(sl_f, text="落下速度:").pack(side="left", padx=(10, 2))
        tk.Scale(sl_f, from_=0.5, to=3.0, resolution=0.1, orient="horizontal", length=145, variable=self.speed_var, showvalue=False).pack(side="left")
        self.lbl_spd = tk.Label(sl_f, text="1.0x", width=5)
        self.lbl_spd.pack(side="left")
        self.speed_var.trace_add("write", lambda *_: self.lbl_spd.config(text=f"{self.speed_var.get():.1f}x"))

        tk.Label(self.root, text="移調 (キー変更):").grid(row=6, column=0, sticky="w", **pad)
        tr_f = tk.Frame(self.root)
        tr_f.grid(row=6, column=1, columnspan=2, sticky="w", padx=10)
        tk.Scale(tr_f, from_=-12, to=12, resolution=1, orient="horizontal", length=280, variable=self.transpose_var, showvalue=False).pack(side="left")
        self.lbl_tr = tk.Label(tr_f, text="0 半音 (原曲キー)", width=18, anchor="w", fg="#005A9E")
        self.lbl_tr.pack(side="left", padx=8)
        self.transpose_var.trace_add("write", lambda *_: self.lbl_tr.config(text=f"{self.transpose_var.get():+d} 半音" if self.transpose_var.get() != 0 else "0 半音 (原曲キー)"))
        tk.Button(tr_f, text="リセット", command=lambda: self.transpose_var.set(0)).pack(side="left")

        tk.Label(self.root, text="解像度/FPS/GPU:").grid(row=7, column=0, sticky="w", **pad)
        opt_f1 = tk.Frame(self.root)
        opt_f1.grid(row=7, column=1, columnspan=2, sticky="w", padx=10, pady=2)
        ttk.Combobox(opt_f1, textvariable=self.res_var, state="readonly", width=19,
                     values=["1920x1080 (Full HD)", "1280x720 (HD)", "960x540 (軽量)"]).pack(side="left", padx=(0, 6))
        ttk.Combobox(opt_f1, textvariable=self.fps_var, state="readonly", width=4,
                     values=["60", "30"]).pack(side="left", padx=(0, 6))
        ttk.Combobox(opt_f1, textvariable=self.gpu_var, state="readonly", width=21,
                     values=["CPU (libx264)", "NVIDIA GPU (h264_nvenc)", "AMD GPU (h264_amf)", "Intel GPU (h264_qsv)"]).pack(side="left")

        tk.Label(self.root, text="鍵盤/OSD位置:").grid(row=8, column=0, sticky="w", **pad)
        opt_f2 = tk.Frame(self.root)
        opt_f2.grid(row=8, column=1, columnspan=2, sticky="w", padx=10, pady=2)
        ttk.Combobox(opt_f2, textvariable=self.range_var, state="readonly", width=21,
                     values=["標準 88鍵 (A0-C8)", "フル 128鍵 (0-127)", "自動フィット (使用音域)"]).pack(side="left", padx=(0, 12))
        tk.Label(opt_f2, text="OSD配置:").pack(side="left", padx=(0, 4))
        ttk.Combobox(opt_f2, textvariable=self.osd_pos_var, state="readonly", width=16,
                     values=["左上", "右上", "左下 (鍵盤上)", "右下 (鍵盤上)"]).pack(side="left")

        title_box = tk.LabelFrame(self.root, text="単一MIDI用 タイトル・クレジット表示（5秒前開始・3秒間表示）", padx=8, pady=4)
        title_box.grid(row=9, column=0, columnspan=3, sticky="ew", padx=12, pady=4)
        tk.Checkbutton(title_box, text="単一MIDI時にタイトル表示を有効にする", variable=self.use_title).grid(row=0, column=0, columnspan=2, sticky="w")
        tk.Label(title_box, text="曲名:").grid(row=1, column=0, sticky="w")
        tk.Entry(title_box, textvariable=self.title_text, width=60).grid(row=1, column=1, sticky="w", padx=4)
        tk.Label(title_box, text="作者:").grid(row=2, column=0, sticky="w")
        tk.Entry(title_box, textvariable=self.credit_text, width=60).grid(row=2, column=1, sticky="w", padx=4)

        osd_box = tk.LabelFrame(self.root, text="演出エフェクト & OSDカウンター（複数選択可）", padx=8, pady=4)
        osd_box.grid(row=10, column=0, columnspan=3, sticky="ew", padx=12, pady=4)
        r1 = tk.Frame(osd_box)
        r1.pack(anchor="w")
        tk.Checkbutton(r1, text="光の柱オーラ", variable=self.use_aura, fg="#005A9E").pack(side="left", padx=5)
        tk.Checkbutton(r1, text="進行度シークバー", variable=self.use_seekbar, fg="#005A9E").pack(side="left", padx=5)
        tk.Checkbutton(r1, text="音量波形バー", variable=self.use_spectrum, fg="#005A9E").pack(side="left", padx=5)
        r2 = tk.Frame(osd_box)
        r2.pack(anchor="w")
        tk.Checkbutton(r2, text="経過時間", variable=self.osd_time).pack(side="left", padx=5)
        tk.Checkbutton(r2, text="ノーツ数", variable=self.osd_notes).pack(side="left", padx=5)
        tk.Checkbutton(r2, text="NPS", variable=self.osd_nps).pack(side="left", padx=5)
        tk.Checkbutton(r2, text="同時発音数", variable=self.osd_poly).pack(side="left", padx=5)
        tk.Checkbutton(r2, text="BPM", variable=self.osd_bpm).pack(side="left", padx=5)

        self.btn_run = tk.Button(
            self.root, text="超爆速 MP4 変換開始", bg="#0078D7", fg="white",
            font=("Meiryo", 11, "bold"), height=2, command=self.start_thread
        )
        self.btn_run.grid(row=11, column=0, columnspan=3, sticky="ew", padx=15, pady=6)

        self.progress = ttk.Progressbar(self.root, orient="horizontal", length=640, mode="determinate", maximum=100)
        self.progress.grid(row=12, column=0, columnspan=3, padx=15, pady=2)
        tk.Label(self.root, textvariable=self.status_text, fg="#333333").grid(row=13, column=0, columnspan=3, pady=2)

    def on_files_dropped(self, files):
        mids = [f for f in files if f.lower().endswith((".mid", ".midi"))]
        imgs = [f for f in files if f.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp"))]
        if imgs:
            self.bg_path.set(imgs[0])
            self.status_text.set(f"背景画像をセット: {os.path.basename(imgs[0])}")
        if len(mids) == 1 and not self.batch_files:
            self.midi_path.set(mids[0])
            base, _ = os.path.splitext(mids[0])
            self.out_path.set(base + ".mp4")
            if not self.title_text.get().strip():
                self.title_text.set(os.path.basename(base))
            self.status_text.set(f"MIDIをセット: {os.path.basename(mids[0])}")
        elif len(mids) >= 1:
            for m in mids:
                self.batch_files.append(m)
                self.batch_listbox.insert(tk.END, os.path.basename(m))
            if self.out_path.get() == "output.mp4":
                self.out_path.set(os.path.join(os.path.dirname(self.batch_files[0]), "batch_output.mp4"))
            self.status_text.set(f"バッチキューに {len(mids)} 曲追加しました")

    def add_batch_files(self):
        paths = filedialog.askopenfilenames(filetypes=[("MIDI files", "*.mid *.midi")])
        for p in paths:
            self.batch_files.append(p)
            self.batch_listbox.insert(tk.END, os.path.basename(p))
        if self.batch_files and self.out_path.get() == "output.mp4":
            self.out_path.set(os.path.join(os.path.dirname(self.batch_files[0]), "batch_output.mp4"))

    def move_batch_up(self):
        sel = self.batch_listbox.curselection()
        if not sel or sel[0] == 0:
            return
        i = sel[0]
        self.batch_files[i - 1], self.batch_files[i] = self.batch_files[i], self.batch_files[i - 1]
        txt = self.batch_listbox.get(i)
        self.batch_listbox.delete(i)
        self.batch_listbox.insert(i - 1, txt)
        self.batch_listbox.selection_set(i - 1)

    def move_batch_down(self):
        sel = self.batch_listbox.curselection()
        if not sel or sel[0] >= len(self.batch_files) - 1:
            return
        i = sel[0]
        self.batch_files[i + 1], self.batch_files[i] = self.batch_files[i], self.batch_files[i + 1]
        txt = self.batch_listbox.get(i)
        self.batch_listbox.delete(i)
        self.batch_listbox.insert(i + 1, txt)
        self.batch_listbox.selection_set(i + 1)

    def remove_batch_selected(self):
        sel = self.batch_listbox.curselection()
        if not sel:
            return
        i = sel[0]
        self.batch_files.pop(i)
        self.batch_listbox.delete(i)
        if self.batch_files:
            self.batch_listbox.selection_set(min(i, len(self.batch_files) - 1))

    def clear_batch_files(self):
        self.batch_files.clear()
        self.batch_listbox.delete(0, tk.END)

    def refresh_omnimidi_sf(self):
        self.sf_list = OmniMidiConfigLoader.get_active_soundfonts()
        if self.sf_list:
            names = [os.path.basename(p) for p in self.sf_list]
            self.sf_info.set(f"OmniMIDI設定 ({len(names)}個): " + ", ".join(names))
        else:
            self.sf_info.set("OmniMIDIのSF2が見つかりません（手動選択可）")

    def select_midi(self):
        path = filedialog.askopenfilename(filetypes=[("MIDI files", "*.mid *.midi")])
        if path:
            self.midi_path.set(path)
            base, _ = os.path.splitext(path)
            self.out_path.set(base + ".mp4")
            if not self.title_text.get().strip():
                self.title_text.set(os.path.basename(base))
            self.progress["value"] = 0
            self.status_text.set("準備完了")

    def select_out(self):
        path = filedialog.asksaveasfilename(defaultextension=".mp4", filetypes=[("MP4 files", "*.mp4")])
        if path:
            self.out_path.set(path)

    def select_bg(self):
        path = filedialog.askopenfilename(filetypes=[("Image files", "*.png *.jpg *.jpeg *.bmp *.webp")])
        if path:
            self.bg_path.set(path)

    def start_thread(self):
        if shutil.which("ffmpeg") is None:
            messagebox.showerror("ツール不足", "ffmpeg.exe が見つかりません。")
            return
        if not self.batch_files and not os.path.exists(self.midi_path.get()):
            messagebox.showerror("エラー", "MIDIファイルを選択するか、バッチリストに追加してください。")
            return
        if not self.sf_list:
            path = filedialog.askopenfilename(title="SoundFont(.sf2)を選択", filetypes=[("SoundFont files", "*.sf2")])
            if not path:
                return
            self.sf_list = [path]

        self.progress["value"] = 0
        self.status_text.set("初期化中...")
        self.root.update_idletasks()
        self.btn_run.config(state="disabled")
        threading.Thread(target=self.process_all, daemon=True).start()

@njit(cache=True)
def _render_frame_jit(
    canvas, starts, ends, pitches, color_ids, left_idx, right_idx, t, y_kb, pps,
    min_note, max_note, key_x0, key_x1, key_is_black,
    white_pal, black_pal, white_border, black_border, pressed_color
):
    pressed_color.fill(-1)
    polyphony = 0
    w = canvas.shape[1]
    for i in range(left_idx, right_idx):
        e = ends[i]
        if e < t:
            continue
        s = starts[i]
        n = pitches[i]
        is_hit = (s <= t)
        if is_hit:
            polyphony += 1
            if min_note <= n <= max_note:
                pressed_color[n] = color_ids[i]
        if n < min_note or n > max_note:
            continue
        cid = color_ids[i]
        yb = int(y_kb - (s - t) * pps)
        yt = int(y_kb - (e - t) * pps)
        if yb > y_kb:
            yb = y_kb
        if yt < 0:
            yt = 0
        nh = yb - yt
        if nh > 0:
            nx0 = key_x0[n]
            nx1 = key_x1[n]
            if nx0 < 0: nx0 = 0
            if nx1 > w: nx1 = w
            if nx1 <= nx0: nx1 = nx0 + 1
            nw = nx1 - nx0

            if key_is_black[n] == 0:
                fr, fg, fb = white_pal[cid, 0], white_pal[cid, 1], white_pal[cid, 2]
                br, bg, bb = white_border[cid, 0], white_border[cid, 1], white_border[cid, 2]
            else:
                fr, fg, fb = black_pal[cid, 0], black_pal[cid, 1], black_pal[cid, 2]
                br, bg, bb = black_border[cid, 0], black_border[cid, 1], black_border[cid, 2]

            if nw >= 6 and nh >= 6:
                canvas[yt:yb, nx0 + 2:nx1 - 2, 0] = br
                canvas[yt:yb, nx0 + 2:nx1 - 2, 1] = bg
                canvas[yt:yb, nx0 + 2:nx1 - 2, 2] = bb
                canvas[yt + 1:yb - 1, nx0 + 1:nx1 - 1, 0] = br
                canvas[yt + 1:yb - 1, nx0 + 1:nx1 - 1, 1] = bg
                canvas[yt + 1:yb - 1, nx0 + 1:nx1 - 1, 2] = bb
                canvas[yt + 2:yb - 2, nx0:nx1, 0] = br
                canvas[yt + 2:yb - 2, nx0:nx1, 1] = bg
                canvas[yt + 2:yb - 2, nx0:nx1, 2] = bb

                canvas[yt + 1:yb - 1, nx0 + 2:nx1 - 2, 0] = fr
                canvas[yt + 1:yb - 1, nx0 + 2:nx1 - 2, 1] = fg
                canvas[yt + 1:yb - 1, nx0 + 2:nx1 - 2, 2] = fb
                canvas[yt + 2:yb - 2, nx0 + 1:nx1 - 1, 0] = fr
                canvas[yt + 2:yb - 2, nx0 + 1:nx1 - 1, 1] = fg
                canvas[yt + 2:yb - 2, nx0 + 1:nx1 - 1, 2] = fb
            else:
                canvas[yt:yb, nx0:nx1, 0] = br
                canvas[yt:yb, nx0:nx1, 1] = bg
                canvas[yt:yb, nx0:nx1, 2] = bb
                if nh > 2 and nw > 2:
                    canvas[yt + 1:yb - 1, nx0 + 1:nx1 - 1, 0] = fr
                    canvas[yt + 1:yb - 1, nx0 + 1:nx1 - 1, 1] = fg
                    canvas[yt + 1:yb - 1, nx0 + 1:nx1 - 1, 2] = fb

            if is_hit and nh >= 3 and nw >= 3:
                head_h = min(5, max(2, nh // 4))
                hy0 = yb - head_h
                hr = min(255, int(fr) + 125)
                hg = min(255, int(fg) + 125)
                hb = min(255, int(fb) + 125)
                canvas[hy0:yb, nx0 + 1:nx1 - 1, 0] = hr
                canvas[hy0:yb, nx0 + 1:nx1 - 1, 1] = hg
                canvas[hy0:yb, nx0 + 1:nx1 - 1, 2] = hb
    return polyphony

class AppRunner(MidiToMp4App):
    @staticmethod
    def detect_working_encoder(preferred):
        candidates = []
        if "nvenc" in preferred:
            candidates = ["h264_nvenc", "h264_amf", "h264_qsv", "libx264"]
        elif "amf" in preferred:
            candidates = ["h264_amf", "h264_nvenc", "h264_qsv", "libx264"]
        elif "qsv" in preferred:
            candidates = ["h264_qsv", "h264_nvenc", "h264_amf", "libx264"]
        else:
            return "libx264"

        for enc in candidates:
            if enc == "libx264":
                return "libx264"
            test_cmd = [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "lavfi", "-i", "color=c=black:s=256x256:r=30:d=0.1",
                "-c:v", enc, "-f", "null", "-"
            ]
            res = subprocess.run(test_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if res.returncode == 0:
                return enc
        return "libx264"

    def resolve_note_range(self, pitches):
        mode = self.range_var.get()
        if "128" in mode:
            return 0, 127
        if "自動" in mode and len(pitches) > 0:
            lo = int(np.min(pitches))
            hi = int(np.max(pitches))
            while lo > 0 and (lo % 12) in (1, 3, 6, 8, 10): lo -= 1
            while hi < 127 and (hi % 12) in (1, 3, 6, 8, 10): hi += 1
            if hi - lo < 24:
                mid = (lo + hi) // 2
                lo = max(0, mid - 12)
                hi = min(127, mid + 12)
                while lo > 0 and (lo % 12) in (1, 3, 6, 8, 10): lo -= 1
                while hi < 127 and (hi % 12) in (1, 3, 6, 8, 10): hi += 1
            return lo, hi
        return 21, 108

    def build_keyboard_arrays(self, width, kb_height, y_top, min_note, max_note):
        white_notes = [n for n in range(min_note, max_note + 1) if (n % 12) not in (1, 3, 6, 8, 10)]
        w_width = width / max(1, len(white_notes))
        b_width = w_width * 0.62
        b_height = kb_height * 0.62

        kx0 = np.zeros(128, dtype=np.int32)
        ky0 = np.zeros(128, dtype=np.int32)
        kx1 = np.zeros(128, dtype=np.int32)
        ky1 = np.zeros(128, dtype=np.int32)
        kblk = np.zeros(128, dtype=np.int32)

        white_idx = 0
        for n in range(min_note, max_note + 1):
            is_black = (n % 12) in (1, 3, 6, 8, 10)
            if not is_black:
                x0 = int(round(white_idx * w_width))
                x1 = int(round((white_idx + 1) * w_width)) - 1
                kx0[n], ky0[n], kx1[n], ky1[n], kblk[n] = x0, y_top, max(x0 + 1, x1), y_top + kb_height, 0
                white_idx += 1
            else:
                x0 = int(round((white_idx * w_width) - (b_width / 2)))
                x1 = int(round(x0 + b_width))
                kx0[n], ky0[n], kx1[n], ky1[n], kblk[n] = x0, y_top, max(x0 + 1, x1), int(y_top + b_height), 1
        return kx0, ky0, kx1, ky1, kblk

    def build_ffmpeg_cmd(self, w, h, fps, temp_wav, out_file):
        enc = self.detect_working_encoder(self.gpu_var.get())
        if enc == "h264_nvenc":
            v_args = ["-c:v", "h264_nvenc", "-preset", "p1", "-cq", "22", "-pix_fmt", "yuv420p"]
        elif enc == "h264_amf":
            v_args = ["-c:v", "h264_amf", "-quality", "speed", "-qp_i", "22", "-qp_p", "22", "-pix_fmt", "yuv420p"]
        elif enc == "h264_qsv":
            v_args = ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "22", "-pix_fmt", "yuv420p"]
        else:
            v_args = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p"]

        return enc, [
            "ffmpeg", "-y", "-loglevel", "warning",
            "-f", "rawvideo", "-vcodec", "rawvideo",
            "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(fps),
            "-i", "-",
            "-i", temp_wav,
            *v_args,
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", out_file
        ]

    def prepare_timeline_and_audio(self, files, is_batch_item, item_idx, total_items, temp_wav, W, H, scale):
        all_s, all_e, all_p, all_c = [], [], [], []
        all_tsec, all_bpm = [], []
        title_events = []
        cursor = 0.0
        written_samples = 0
        SR = 44100
        semitones = int(self.transpose_var.get())

        with wave.open(temp_wav, "wb") as master_wf:
            master_wf.setnchannels(2)
            master_wf.setsampwidth(2)
            master_wf.setframerate(SR)

            for idx, fpath in enumerate(files):
                cur_num = item_idx + 1 if is_batch_item else idx + 1
                tot_num = total_items if is_batch_item else len(files)
                self.status_text.set(f"MIDI解析＆音声合成中 ({cur_num}/{tot_num}): {os.path.basename(fpath)}")

                tr_mid = f"temp_tr_{idx}.mid"
                create_transposed_midi(fpath, tr_mid, semitones)
                s, e, p, c, raw_dur, ts, bp = UltraFastMidiParser.parse(tr_mid)
                note_end_dur = float(np.max(e)) if len(e) > 0 else max(0.5, raw_dur - 2.0)

                if len(files) > 1:
                    use_t = ("タイトル" in self.batch_mode_var.get())
                    if use_t:
                        pre_gap = 2.0 if idx > 0 else 0.0
                        t_start = cursor + pre_gap
                        lead = pre_gap + 5.0
                        t_name = os.path.splitext(os.path.basename(fpath))[0]
                        rgba = build_title_overlay_rgba(t_name, f"Track {idx + 1} / {len(files)}", W, H, scale)
                        if rgba is not None:
                            title_events.append((t_start, t_start + 3.0, rgba))
                    else:
                        lead = max(0.0, float(self.batch_gap_var.get())) if idx > 0 else 0.0
                elif is_batch_item:
                    use_t = ("タイトル" in self.batch_mode_var.get())
                    lead = 5.0 if use_t else 0.0
                    if use_t:
                        t_name = os.path.splitext(os.path.basename(fpath))[0]
                        rgba = build_title_overlay_rgba(t_name, f"Track {cur_num} / {tot_num}", W, H, scale)
                        if rgba is not None:
                            title_events.append((0.0, 3.0, rgba))
                else:
                    use_t = self.use_title.get() and bool(self.title_text.get().strip() or self.credit_text.get().strip())
                    lead = 5.0 if use_t else 0.0
                    if use_t:
                        rgba = build_title_overlay_rgba(self.title_text.get(), self.credit_text.get(), W, H, scale)
                        if rgba is not None:
                            title_events.append((0.0, 3.0, rgba))

                play_start = cursor + lead
                target_sample = int(round(play_start * SR))
                if target_sample > written_samples:
                    pad_samples = target_sample - written_samples
                    master_wf.writeframes(b"\x00" * (pad_samples * 4))
                    written_samples += pad_samples

                sub_wav = f"temp_sub_{idx}.wav"
                BassMidiOfflineRenderer.render(tr_mid, self.sf_list, sub_wav, lead_in_sec=0.0)
                if os.path.exists(tr_mid):
                    os.remove(tr_mid)

                with wave.open(sub_wav, "rb") as swf:
                    n_frames = swf.getnframes()
                    pcm_data = swf.readframes(n_frames)
                if os.path.exists(sub_wav):
                    os.remove(sub_wav)

                max_keep_samples = int(round((note_end_dur + 1.8) * SR))
                if n_frames > max_keep_samples:
                    pcm_data = pcm_data[:max_keep_samples * 4]
                    n_frames = max_keep_samples

                master_wf.writeframes(pcm_data)
                written_samples += n_frames

                all_s.append(s + play_start)
                all_e.append(e + play_start)
                all_p.append(p)
                all_c.append(c)
                all_tsec.append(ts + play_start)
                all_bpm.append(bp)
                cursor = play_start + note_end_dur

        end_pad = int(round(SR * 2.0))
        with wave.open(temp_wav, "rb") as rwf:
            pcm = rwf.readframes(rwf.getnframes())
        with wave.open(temp_wav, "wb") as wwf:
            wwf.setnchannels(2)
            wwf.setsampwidth(2)
            wwf.setframerate(SR)
            wwf.writeframes(pcm + b"\x00" * (end_pad * 4))

        starts = np.concatenate(all_s) if all_s else np.empty(0)
        ends = np.concatenate(all_e) if all_e else np.empty(0)
        pitches = np.concatenate(all_p) if all_p else np.empty(0, dtype=np.int32)
        color_ids = np.concatenate(all_c) if all_c else np.empty(0, dtype=np.int32)
        t_secs = np.concatenate(all_tsec) if all_tsec else np.array([0.0])
        bpms = np.concatenate(all_bpm) if all_bpm else np.array([120.0])
        order = np.argsort(starts)
        return starts[order], ends[order], pitches[order], color_ids[order], cursor + 2.0, cursor, t_secs, bpms, title_events

    def render_single_job(self, files, out_file, is_batch_item, item_idx, total_items, W, H, FPS, SPEED_MULT):
        temp_wav = "temp_bass.wav"
        scale = H / 540.0
        proc = None
        try:
            starts, ends, pitches, color_ids, total_duration, song_len, t_secs, bpms, title_events = self.prepare_timeline_and_audio(
                files, is_batch_item, item_idx, total_items, temp_wav, W, H, scale
            )
            note_count = len(starts)
            total_frames = int(total_duration * FPS)

            spectrum = None
            if self.use_spectrum.get():
                self.status_text.set(f"[{item_idx + 1}/{total_items}] 音量波形スペクトラム解析中...")
                spectrum = AudioSpectrumAnalyzer(temp_wav, FPS, total_frames, num_bars=28)

            used_enc, ffmpeg_cmd = self.build_ffmpeg_cmd(W, H, FPS, temp_wav, out_file)
            KB_H = int(round(85 * scale))
            Y_KB = H - KB_H
            PIXELS_PER_SEC = 220.0 * scale * SPEED_MULT
            LOOKAHEAD = Y_KB / PIXELS_PER_SEC

            min_note, max_note = self.resolve_note_range(pitches)
            white_pal, black_pal, white_border, black_border = build_color_palettes()
            kx0, ky0, kx1, ky1, kblk = self.build_keyboard_arrays(W, KB_H, Y_KB, min_note, max_note)

            bg_file = self.bg_path.get().strip()
            if bg_file and os.path.exists(bg_file):
                base_arr = load_custom_background(bg_file, W, H, float(self.bg_dim.get()))
            else:
                base_arr = np.full((H, W, 3), (18, 20, 26), dtype=np.uint8)
                grid_step = max(20, int(round(35 * scale)))
                base_arr[0:Y_KB:grid_step, :] = (28, 32, 42)

            for n in range(min_note, max_note + 1):
                if kblk[n] == 0: base_arr[ky0[n]:ky1[n], kx0[n]:kx1[n]] = (240, 240, 245)
            for n in range(min_note, max_note + 1):
                if kblk[n] == 1: base_arr[ky0[n]:ky1[n], kx0[n]:kx1[n]] = (25, 25, 30)

            proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
            any_osd = self.osd_time.get() or self.osd_notes.get() or self.osd_nps.get() or self.osd_poly.get() or self.osd_bpm.get()
            osd_pos = self.osd_pos_var.get()
            aura_on = self.use_aura.get()
            seek_on = self.use_seekbar.get()

            left_idx, right_idx, played_idx, nps_idx = 0, 0, 0, 0
            pressed_color = np.full(128, -1, dtype=np.int32)

            for frame in range(total_frames):
                t = frame / FPS
                while right_idx < note_count and starts[right_idx] <= t + LOOKAHEAD: right_idx += 1
                while left_idx < right_idx and ends[left_idx] < t:
                    step = min(right_idx - left_idx, 1024)
                    left_idx += step if np.all(ends[left_idx:left_idx + step] < t) else 1
                while played_idx < note_count and starts[played_idx] <= t: played_idx += 1
                while nps_idx < played_idx and starts[nps_idx] < t - 1.0: nps_idx += 1

                canvas = base_arr.copy()
                if spectrum is not None:
                    spectrum.draw(canvas, frame, Y_KB, scale)

                polyphony = 0
                if left_idx < right_idx:
                    polyphony = _render_frame_jit(
                        canvas, starts, ends, pitches, color_ids, left_idx, right_idx,
                        t, Y_KB, PIXELS_PER_SEC, min_note, max_note, kx0, kx1, kblk,
                        white_pal, black_pal, white_border, black_border, pressed_color
                    )
                    if aura_on:
                        draw_key_aura(canvas, min_note, max_note, pressed_color, kx0, kx1, kblk, white_pal, black_pal, Y_KB, scale)
                    for n in range(min_note, max_note + 1):
                        cid = pressed_color[n]
                        if kblk[n] == 0 and cid >= 0: canvas[ky0[n]:ky1[n], kx0[n]:kx1[n]] = white_pal[cid]
                    for n in range(min_note, max_note + 1):
                        if kblk[n] == 1:
                            cid = pressed_color[n]
                            canvas[ky0[n]:ky1[n], kx0[n]:kx1[n]] = black_pal[cid] if cid >= 0 else (25, 25, 30)

                if seek_on and song_len > 0:
                    draw_seek_bar(canvas, min(1.0, t / song_len), Y_KB, scale)

                for ts0, ts1, rgba in title_events:
                    if ts0 <= t <= ts1:
                        fade = min(1.0, (t - ts0) / 0.5, (ts1 - t) / 0.5)
                        alpha = (rgba[:, :, 3:4].astype(np.float32) / 255.0) * max(0.0, fade)
                        canvas[:] = (canvas.astype(np.float32) * (1.0 - alpha) + rgba[:, :, :3].astype(np.float32) * alpha).astype(np.uint8)
                        break

                if any_osd:
                    osd_lines = []
                    if self.osd_time.get():
                        cm, cs = divmod(int(min(t, song_len)), 60)
                        tm, ts = divmod(int(song_len), 60)
                        osd_lines.append(f"TIME: {cm:02d}:{cs:02d} / {tm:02d}:{ts:02d}")
                    if self.osd_notes.get(): osd_lines.append(f"NOTES: {played_idx:,} / {note_count:,}")
                    if self.osd_nps.get(): osd_lines.append(f"NPS: {played_idx - nps_idx:,}")
                    if self.osd_poly.get(): osd_lines.append(f"POLY: {polyphony:,}")
                    if self.osd_bpm.get():
                        bi = max(0, int(np.searchsorted(t_secs, t, side="right")) - 1)
                        osd_lines.append(f"BPM: {bpms[bi]:.1f}")
                    draw_osd_lines(canvas, osd_lines, scale, pos_mode=osd_pos, y_kb=Y_KB)

                try:
                    proc.stdin.write(canvas.tobytes())
                except BrokenPipeError:
                    ret = proc.wait()
                    if ret == 0: break
                    raise RuntimeError(f"FFmpegエラー(code={ret}):\n{proc.stderr.read().decode('utf-8', errors='ignore')[-600:]}")

                if frame % max(1, FPS // 2) == 0:
                    job_pct = frame / max(1, total_frames)
                    overall_pct = int(((item_idx + job_pct) / max(1, total_items)) * 100)
                    self.progress["value"] = overall_pct
                    self.status_text.set(f"[{item_idx + 1}/{total_items}] エンコード中 [{used_enc}]... {int(job_pct*100)}%")

            proc.stdin.close()
            proc.wait()
            proc = None
            return note_count, used_enc
        finally:
            if proc is not None:
                try: proc.kill(); proc.wait()
                except Exception: pass
            if os.path.exists(temp_wav):
                try: os.remove(temp_wav)
                except Exception: pass

    def process_all(self):
        try:
            res_str = self.res_var.get().split(" ")
            W, H = map(int, res_str[0].split("x"))
            FPS = int(self.fps_var.get())
            SPEED_MULT = float(self.speed_var.get())

            is_batch = len(self.batch_files) > 0
            is_individual = is_batch and ("連番" in self.batch_out_type.get())

            if is_individual:
                out_base = self.out_path.get().strip()
                out_dir = os.path.dirname(out_base) if os.path.dirname(out_base) else os.getcwd()
                os.makedirs(out_dir, exist_ok=True)
                total_notes = 0
                used_enc = ""
                for idx, fpath in enumerate(self.batch_files):
                    stem = os.path.splitext(os.path.basename(fpath))[0]
                    ind_out = os.path.join(out_dir, f"{idx + 1:02d}_{stem}.mp4")
                    nc, used_enc = self.render_single_job([fpath], ind_out, True, idx, len(self.batch_files), W, H, FPS, SPEED_MULT)
                    total_notes += nc
                self.progress["value"] = 100
                self.status_text.set("全ファイルの個別出力が完了しました！")
                messagebox.showinfo("完了", f"連番MP4の出力が完了しました ({len(self.batch_files)}曲 / 計 {total_notes:,} ノーツ):\n保存先: {out_dir}")
            else:
                files = list(self.batch_files) if is_batch else [self.midi_path.get()]
                nc, used_enc = self.render_single_job(files, self.out_path.get(), False, 0, 1, W, H, FPS, SPEED_MULT)
                self.progress["value"] = 100
                self.status_text.set("完了しました！")
                messagebox.showinfo("完了", f"MP4の出力が完了しました ({nc:,} ノーツ / {used_enc}):\n{self.out_path.get()}")
        except Exception as e:
            self.status_text.set("エラーが発生しました")
            messagebox.showerror("エラー", str(e))
        finally:
            self.btn_run.config(state="normal")

if __name__ == "__main__":
    if tk is None:
        raise SystemExit("The desktop interface requires Tkinter. Run the web server with: python -m uvicorn server:app")
    root = tk.Tk()
    app = AppRunner(root)
    root.mainloop()
