"""Motor de edición local de Nico: reels 9:16 con FFmpeg, sin APIs de pago.

Seguridad:
- FFmpeg se ejecuta con listas de argumentos (sin shell) y solo con valores validados
  (enums, números acotados y rutas generadas por el servidor). Ningún texto del usuario
  entra en los filtros: los subtítulos se dibujan como PNG con Pillow.
- Las subidas se validan por extensión, tamaño y contenido real (Pillow / ffprobe).

Progreso: se lee `out_time_us` de `ffmpeg -progress`, es decir, el avance real del render.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H, FPS = 1080, 1920, 30
ZW, ZH = W * 2, H * 2  # resolución intermedia para un Ken Burns suave

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm"}
AUDIO_EXT = {".mp3", ".m4a", ".wav", ".ogg", ".aac"}
LIMITS = {  # bytes y duración máxima
    "image": {"bytes": 25 * 1024**2},
    "video": {"bytes": 500 * 1024**2, "seconds": 600},
    "audio": {"bytes": 50 * 1024**2, "seconds": 900},
}
MOVES = ("auto", "zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "none")
AUTO_CYCLE = ("zoom_in", "pan_right", "zoom_out", "pan_left", "pan_up", "zoom_in", "pan_down")
TRANSITIONS = ("fade", "dissolve", "slideleft", "slideup", "smoothleft", "circleopen", "none")
TRANSITION_SECONDS = 0.5
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

_procs: set[subprocess.Popen] = set()


class RenderError(Exception):
    """Error de validación o de FFmpeg con mensaje apto para la oficina."""


# ---------------------------------------------------------------- FFmpeg
def find_ffmpeg() -> tuple[str | None, str]:
    env = os.getenv("FFMPEG_PATH", "").strip()
    if env and Path(env).exists():
        return env, "FFMPEG_PATH"
    path = shutil.which("ffmpeg")
    if path:
        return path, "sistema"
    try:
        import imageio_ffmpeg  # binario empaquetado por pip (sin ffprobe)

        return imageio_ffmpeg.get_ffmpeg_exe(), "imageio-ffmpeg"
    except Exception:
        return None, "no encontrado"


def find_ffprobe() -> str | None:
    env = os.getenv("FFPROBE_PATH", "").strip()
    if env and Path(env).exists():
        return env
    return shutil.which("ffprobe")


def ffmpeg_info() -> dict:
    exe, source = find_ffmpeg()
    info = {"ok": False, "source": source, "version": None, "ffprobe": bool(find_ffprobe()), "font": find_font() is not None}
    if not exe:
        return info
    try:
        out = subprocess.run([exe, "-hide_banner", "-version"], capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
        first = (out.stdout or "").splitlines()[0] if out.stdout else ""
        info["version"] = first.replace("ffmpeg version ", "").split(" Copyright")[0]
        info["ok"] = out.returncode == 0
    except Exception as exc:  # pragma: no cover
        info["error"] = str(exc)
    return info


def kill_all() -> None:
    for p in list(_procs):
        try:
            p.kill()
        except Exception:
            pass


def run_ffmpeg(args: list[str], duration: float, on_progress: Callable[[float], None] | None = None) -> None:
    exe, _ = find_ffmpeg()
    if not exe:
        raise RenderError("FFmpeg no está instalado. Instálalo o ejecuta: pip install imageio-ffmpeg")
    cmd = [exe, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats", *args]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    _procs.add(proc)
    err_lines: list[str] = []
    t = threading.Thread(target=lambda: err_lines.extend(proc.stderr), daemon=True)
    t.start()
    try:
        for line in proc.stdout:
            if line.startswith("out_time_us=") and on_progress and duration > 0:
                try:
                    us = int(line.split("=", 1)[1])
                except ValueError:
                    continue
                on_progress(max(0.0, min(1.0, us / 1e6 / duration)))
        proc.wait()
        t.join(timeout=5)
    finally:
        _procs.discard(proc)
    if proc.returncode != 0:
        tail = " ".join(l.strip() for l in err_lines[-4:])[:400]
        raise RenderError(f"FFmpeg falló ({proc.returncode}): {tail or 'sin detalle'}")


def run_quick(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    exe, _ = find_ffmpeg()
    if not exe:
        raise RenderError("FFmpeg no está instalado.")
    return subprocess.run([exe, "-hide_banner", "-nostdin", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW)


# ---------------------------------------------------------------- análisis de archivos
def probe(path: Path) -> dict:
    """Duración y streams reales del archivo (ffprobe o, si falta, la salida de ffmpeg -i)."""
    fp = find_ffprobe()
    if fp:
        out = subprocess.run([fp, "-v", "error", "-show_entries", "format=duration:stream=codec_type,codec_name,width,height",
                              "-of", "json", str(path)], capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        if out.returncode != 0:
            raise RenderError("El archivo no se pudo leer como audio o video.")
        data = json.loads(out.stdout or "{}")
        streams = data.get("streams", [])
        v = next((s for s in streams if s.get("codec_type") == "video"), None)
        dur = data.get("format", {}).get("duration")
        return {"duration": float(dur) if dur not in (None, "N/A") else None,
                "video": {"w": v.get("width"), "h": v.get("height"), "codec": v.get("codec_name")} if v else None,
                "audio": any(s.get("codec_type") == "audio" for s in streams)}
    res = run_quick(["-i", str(path)], timeout=60)
    text = res.stderr or ""
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None
    vm = re.search(r"Stream #\S+.*?Video:\s*(\w+).*?(\d{2,5})x(\d{2,5})", text)
    if "Invalid data" in text or (not vm and "Audio:" not in text):
        raise RenderError("El archivo no se pudo leer como audio o video.")
    return {"duration": dur,
            "video": {"w": int(vm.group(2)), "h": int(vm.group(3)), "codec": vm.group(1)} if vm else None,
            "audio": "Audio:" in text}


def kind_for(filename: str) -> str | None:
    ext = Path(filename).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    return None


def ingest(tmp: Path, kind: str, dest_dir: Path, thumbs_dir: Path) -> dict:
    """Valida un archivo subido y lo guarda normalizado. Devuelve sus metadatos."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    aid = uuid.uuid4().hex
    size = tmp.stat().st_size
    if size > LIMITS[kind]["bytes"]:
        raise RenderError(f"Archivo demasiado grande (máx. {LIMITS[kind]['bytes'] // 1024**2} MB).")
    if kind == "image":
        Image.MAX_IMAGE_PIXELS = 60_000_000
        try:
            with Image.open(tmp) as im:
                im.verify()
            with Image.open(tmp) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((4000, 4000))
                path = dest_dir / f"{aid}.jpg"
                im.save(path, "JPEG", quality=93)
                w, h = im.size
                th = im.copy()
                th.thumbnail((320, 320))
                thumb = thumbs_dir / f"{aid}.jpg"
                th.save(thumb, "JPEG", quality=82)
        except RenderError:
            raise
        except Exception:
            raise RenderError("La imagen no es válida o está dañada.")
        return {"id": aid, "kind": kind, "path": path, "thumb": thumb, "width": w, "height": h, "duration": None}
    info = probe(tmp)
    if kind == "video":
        if not info["video"]:
            raise RenderError("El archivo no contiene video.")
        if not info["duration"] or info["duration"] > LIMITS["video"]["seconds"]:
            raise RenderError("El video debe durar como máximo 10 minutos.")
        if max(info["video"]["w"] or 0, info["video"]["h"] or 0) > 4096:
            raise RenderError("El video supera 4096 px por lado.")
    else:
        if not info["audio"]:
            raise RenderError("El archivo no contiene audio.")
        if not info["duration"] or info["duration"] > LIMITS["audio"]["seconds"]:
            raise RenderError("El audio debe durar como máximo 15 minutos.")
    path = dest_dir / f"{aid}{tmp.suffix.lower()}"
    shutil.move(str(tmp), path)
    thumb = None
    if kind == "video":
        thumb = thumbs_dir / f"{aid}.jpg"
        res = run_quick(["-y", "-ss", f"{min(1.0, info['duration'] / 2):.2f}", "-i", str(path), "-frames:v", "1",
                         "-vf", "scale=320:-2", str(thumb)])
        if res.returncode != 0:
            thumb = None
    v = info["video"] or {}
    return {"id": aid, "kind": kind, "path": path, "thumb": thumb, "width": v.get("w"), "height": v.get("h"), "duration": info["duration"]}


# ---------------------------------------------------------------- subtítulos
FONT_CANDIDATES = [
    "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/verdanab.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
]


def find_font() -> str | None:
    env = os.getenv("CAPTION_FONT", "").strip()
    for f in ([env] if env else []) + FONT_CANDIDATES:
        if f and Path(f).exists():
            return f
    return None


def split_phrases(text: str, max_chars: int = 30) -> list[str]:
    words = re.sub(r"\s+", " ", (text or "").replace("*", "").replace("#", "")).strip().split(" ")
    out, cur = [], ""
    for wd in words:
        if not wd:
            continue
        cand = f"{cur} {wd}".strip()
        if cur and len(cand) > max_chars:
            out.append(cur)
            cur = wd
        else:
            cur = cand
        if re.search(r"[.!?;:]$", cur) or (re.search(r",$", cur) and len(cur) >= 14):
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    def ts(s):
        h, m, rest = s.strip().replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(rest)
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        lines = [l for l in block.split("\n") if l.strip()]
        for i, l in enumerate(lines):
            if "-->" in l:
                a, b = l.split("-->")
                body = " ".join(lines[i + 1:]).strip()
                if body:
                    cues.append((ts(a), ts(b.split()[0]), re.sub(r"<[^>]+>", "", body)))
                break
    return cues


def captions_from_srt(cues: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    """Usa las marcas de tiempo reales del SRT; si un bloque es largo, lo divide dentro de su propio intervalo."""
    out = []
    for a, b, body in cues:
        parts = split_phrases(body)
        total = sum(len(p) for p in parts) or 1
        t = a
        for p in parts:
            d = (b - a) * len(p) / total
            out.append((t, t + d, p))
            t += d
    return out


def speech_segments(audio: Path, duration: float) -> list[tuple[float, float]]:
    """Intervalos con voz según las pausas reales detectadas por FFmpeg (silencedetect)."""
    res = run_quick(["-i", str(audio), "-af", "silencedetect=noise=-35dB:d=0.18", "-f", "null", "-"], timeout=180)
    text = res.stderr or ""
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", text)]
    silences = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else duration
        silences.append((max(0.0, s), min(duration, e)))
    segs, t = [], 0.0
    for s, e in silences:
        if s - t > 0.05:
            segs.append((t, s))
        t = max(t, e)
    if duration - t > 0.05:
        segs.append((t, duration))
    return segs or [(0.0, duration)]


def captions_from_pauses(text: str, audio: Path, duration: float) -> list[tuple[float, float, str]]:
    """Alinea el texto conocido con los tramos de voz reales: el tiempo de habla se reparte por caracteres
    y las pausas detectadas se saltan, así cada frase cae dentro de un tramo con voz."""
    phrases = split_phrases(text)
    if not phrases:
        return []
    segs = speech_segments(audio, duration)
    speech_total = sum(b - a for a, b in segs) or duration
    chars_total = sum(len(p) for p in phrases) or 1

    def at(frac: float) -> float:
        target = frac * speech_total
        acc = 0.0
        for a, b in segs:
            if acc + (b - a) >= target:
                return a + (target - acc)
            acc += b - a
        return segs[-1][1]

    bounds, c = [at(0.0)], 0
    for p in phrases:
        c += len(p)
        bounds.append(at(c / chars_total))
    # Los finales de oración se ajustan a la pausa real más cercana (si está a menos de 0,8 s)
    gaps = [(segs[i][1], segs[i + 1][0]) for i in range(len(segs) - 1)]
    starts = bounds[:-1]
    ends = bounds[1:]
    for k, p in enumerate(phrases[:-1]):
        if not re.search(r"[.!?;:,]$", p) or not gaps:
            continue
        g = min(gaps, key=lambda g: abs((g[0] + g[1]) / 2 - ends[k]))
        if abs((g[0] + g[1]) / 2 - ends[k]) < 0.8:
            ends[k], starts[k + 1] = g[0], g[1]
    out = []
    for k, p in enumerate(phrases):
        a = max(starts[k], out[-1][1] if out else 0.0)
        out.append((a, max(ends[k], a + 0.4), p))
    return out


def render_caption(text: str, path: Path, font_path: str | None) -> None:
    size = 70
    font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default(size=size)
    maxw = 900
    words, lines, cur = text.split(), [], ""
    draw = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    for wd in words:
        cand = f"{cur} {wd}".strip()
        if draw.textlength(cand, font=font) > maxw and cur:
            lines.append(cur)
            cur = wd
        else:
            cur = cand
    lines.append(cur)
    lh = size + 14
    tw = int(max(draw.textlength(l, font=font) for l in lines))
    bw, bh = tw + 64, lh * len(lines) + 34
    img = Image.new("RGBA", (bw, bh + 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, bw - 1, bh - 1), radius=26, fill=(43, 24, 64, 225))
    d.rounded_rectangle((24, bh - 8, bw - 25, bh - 2), radius=3, fill=(244, 195, 77, 255))
    y = 14
    for l in lines:
        lw = draw.textlength(l, font=font)
        d.text(((bw - lw) / 2, y), l, font=font, fill=(255, 247, 223, 255), stroke_width=3, stroke_fill=(20, 10, 30, 255))
        y += lh
    img.save(path)


# ---------------------------------------------------------------- render
def _ease(n: int) -> str:
    return f"(1-cos(PI*on/{max(1, n - 1)}))/2"


def zoompan(move: str, frames: int, gentle: bool) -> str:
    e = _ease(frames)
    a = 0.08 if gentle else 0.18
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if move == "zoom_in":
        z, x, y = f"1+{a}*{e}", cx, cy
    elif move == "zoom_out":
        z, x, y = f"{1 + a}-{a}*{e}", cx, cy
    elif move in ("pan_left", "pan_right", "pan_up", "pan_down"):
        z = f"{1 + a * 0.8:.3f}"
        x = {"pan_right": f"(iw-iw/zoom)*{e}", "pan_left": f"(iw-iw/zoom)*(1-{e})"}.get(move, "(iw-iw/zoom)/2")
        y = {"pan_down": f"(ih-ih/zoom)*{e}", "pan_up": f"(ih-ih/zoom)*(1-{e})"}.get(move, "(ih-ih/zoom)/2")
    else:
        z, x, y = "1", "0", "0"
    return f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={FPS}"


def resolve_fit(fit: str, w: int | None, h: int | None) -> str:
    if fit in ("cover", "contain"):
        return fit
    if not w or not h:
        return "cover"
    return "cover" if w / h <= 0.8 else "contain"


def scene_args(asset: dict, scene: dict, index: int, length: float, out: Path) -> list[str]:
    frames = round(length * FPS)
    fit = resolve_fit(scene.get("fit", "auto"), asset.get("width"), asset.get("height"))
    if asset["kind"] == "image":
        move = scene.get("move", "auto")
        if move == "auto":
            move = AUTO_CYCLE[index % len(AUTO_CYCLE)]
        zp = zoompan(move, frames, gentle=fit == "contain")
        if fit == "cover":
            fc = f"[0:v]scale={ZW}:{ZH}:force_original_aspect_ratio=increase,crop={ZW}:{ZH},setsar=1,{zp},format=yuv420p[v]"
        else:
            fc = (f"[0:v]split=2[a][b];[a]scale={ZW // 4}:{ZH // 4}:force_original_aspect_ratio=increase,crop={ZW // 4}:{ZH // 4},"
                  f"boxblur=20:2,scale={ZW}:{ZH},eq=brightness=-0.08[bg];[b]scale={ZW}:{ZH}:force_original_aspect_ratio=decrease[fg];"
                  f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,{zp},format=yuv420p[v]")
        inputs = ["-i", str(asset["path"])]
    else:
        start = max(0.0, min(float(scene.get("start") or 0), max(0.0, (asset.get("duration") or 0) - 0.5)))
        if fit == "cover":
            fitf = f"[0:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}[f]"
        else:
            fitf = (f"[0:v]fps={FPS},split=2[a][b];[a]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,crop={W // 4}:{H // 4},"
                    f"boxblur=10:2,scale={W}:{H},eq=brightness=-0.08[bg];[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
                    f"[bg][fg]overlay=(W-w)/2:(H-h)/2[f]")
        fc = f"{fitf};[f]setsar=1,tpad=stop_mode=clone:stop_duration={length:.3f},trim=duration={length:.3f},setpts=PTS-STARTPTS,format=yuv420p[v]"
        inputs = ["-ss", f"{start:.3f}", "-t", f"{length + 1:.3f}", "-i", str(asset["path"])]
    return [*inputs, "-filter_complex", fc, "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-r", str(FPS), "-frames:v", str(frames), str(out)]


def plan(duration: int, n: int, transition: str) -> tuple[float, float]:
    t = 0.0 if transition == "none" or n < 2 else TRANSITION_SECONDS
    length = (duration + (n - 1) * t) / n
    if length < 1.5:
        raise RenderError(f"Demasiadas escenas para {duration} s: cada una duraría {length:.1f} s (mínimo 1,5 s).")
    return length, t


def render_reel(spec: dict, assets: dict[str, dict], narration: dict | None, music: dict | None,
                video_dir: Path, work_dir: Path, job_id: str,
                on_progress: Callable[[str, float], None]) -> dict:
    """Renderiza el reel. `assets` mapea asset_id -> {kind, path, width, height, duration}."""
    t0 = time.time()
    D = int(spec["duration"])
    scenes = spec["scenes"]
    n = len(scenes)
    L, T = plan(D, n, spec["transition"])
    work = work_dir / job_id
    work.mkdir(parents=True, exist_ok=True)
    video_dir.mkdir(parents=True, exist_ok=True)
    try:
        segs = []
        for i, sc in enumerate(scenes):
            seg = work / f"seg_{i:02d}.mp4"
            on_progress(f"escena {i + 1} de {n}", 0.6 * i / n)
            run_ffmpeg(scene_args(assets[sc["asset_id"]], sc, i, L, seg), L,
                       lambda p, i=i: on_progress(f"escena {i + 1} de {n}", 0.6 * (i + p) / n))
            segs.append(seg)

        # Subtítulos sincronizados con la narración
        captions, method = [], None
        offset = 0.0
        if narration:
            nd = narration["duration"]
            offset = 0.4 if nd + 0.6 <= D else 0.0
            if spec.get("subtitles", True) and narration.get("text"):
                on_progress("sincronizando subtítulos", 0.6)
                if narration.get("srt"):
                    captions = captions_from_srt(parse_srt(Path(narration["srt"]).read_text(encoding="utf-8", errors="replace")))
                    method = "SRT de Voznelya (marcas de tiempo reales)"
                else:
                    captions = captions_from_pauses(narration["text"], Path(narration["path"]), nd)
                    method = "texto alineado con las pausas reales del audio"
        font = find_font()
        pngs = []
        for j, (a, b, text) in enumerate(captions):
            p = work / f"cap_{j:03d}.png"
            render_caption(text, p, font)
            pngs.append((a + offset, min(D, b + offset), p))

        # Ensamblado: transiciones, subtítulos, audio
        args: list[str] = []
        for s in segs:
            args += ["-i", str(s)]
        idx = n
        nar_i = mus_i = None
        if narration:
            args += ["-i", str(narration["path"])]
            nar_i, idx = idx, idx + 1
        if music:
            args += ["-stream_loop", "-1", "-i", str(music["path"])]
            mus_i, idx = idx, idx + 1
        if not narration and not music:
            args += ["-f", "lavfi", "-t", str(D), "-i", "anullsrc=r=48000:cl=stereo"]
            mus_i, idx = idx, idx + 1
        cap_start = idx
        for _, _, p in pngs:
            args += ["-i", str(p)]

        parts = []
        if T > 0:
            prev = "[0:v]"
            for k in range(1, n):
                parts.append(f"{prev}[{k}:v]xfade=transition={spec['transition']}:duration={T}:offset={k * (L - T):.3f}[x{k}]")
                prev = f"[x{k}]"
        else:
            parts.append("".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[x0]")
            prev = "[x0]"
        for j, (a, b, _) in enumerate(pngs):
            parts.append(f"{prev}[{cap_start + j}:v]overlay=x=(W-w)/2:y={int(H * 0.70)}-h/2:enable='between(t,{a:.3f},{b:.3f})'[c{j}]")
            prev = f"[c{j}]"
        parts.append(f"{prev}fade=t=in:st=0:d=0.35,fade=t=out:st={D - 0.6:.2f}:d=0.6,format=yuv420p[vout]")

        fmt = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
        vol = max(0.0, min(1.0, float(spec.get("music_volume", 0.25))))
        if narration:
            ms = int(offset * 1000)
            parts.append(f"[{nar_i}:a]{fmt},adelay={ms}|{ms},apad,atrim=0:{D}[nar]")
        if music and narration:
            parts.append(f"[{mus_i}:a]{fmt},atrim=0:{D},volume={vol:.3f},afade=t=out:st={max(0, D - 1.5):.2f}:d=1.5[mus]")
            parts.append("[nar]asplit=2[n1][n2]")
            parts.append("[mus][n2]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=350[duck]")
            parts.append("[n1][duck]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")
        elif narration:
            parts.append("[nar]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")
        elif music:
            parts.append(f"[{mus_i}:a]{fmt},atrim=0:{D},volume={vol:.3f},afade=t=out:st={max(0, D - 1.5):.2f}:d=1.5[aout]")
        else:
            parts.append(f"[{mus_i}:a]{fmt}[aout]")

        out = video_dir / f"{job_id}.mp4"
        args += ["-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[aout]",
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
                 "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "-t", str(D), str(out)]
        on_progress("uniendo escenas, subtítulos y audio", 0.62)
        run_ffmpeg(args, D, lambda p: on_progress("uniendo escenas, subtítulos y audio", 0.62 + 0.36 * p))

        poster = video_dir / f"{job_id}.jpg"
        run_quick(["-y", "-ss", f"{min(1.5, D / 2):.2f}", "-i", str(out), "-frames:v", "1", "-vf", "scale=360:-2", str(poster)])
        info = probe(out)
        on_progress("listo", 1.0)
        return {"video": out, "poster": poster if poster.exists() else None, "duration": info.get("duration"),
                "subtitle_method": method, "captions": len(pngs), "scene_seconds": round(L, 2),
                "render_seconds": round(time.time() - t0, 1)}
    finally:
        shutil.rmtree(work, ignore_errors=True)
