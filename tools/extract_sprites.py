"""Extrae spritesheets con fondo transparente desde la hoja de referencia de EL PARRALITO AI.

Uso: python extract_sprites.py <hoja_referencia.png> <carpeta_salida>

Genera, por personaje, <id>.png (19 frames en una fila, FW x FH cada uno) y
props/*.png con los objetos de la oficina. El orden de frames está en FRAMES.
"""
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

FRAMES = [
    "walk_down_0", "walk_down_1", "walk_down_2",
    "walk_left_0", "walk_left_1", "walk_left_2",
    "walk_right_0", "walk_right_1", "walk_right_2",
    "walk_up_0", "walk_up_1", "walk_up_2",
    "sit", "work", "talk", "think", "celebrate", "error", "rest",
]
AGENTS = ["parri", "luna", "tefi", "nico", "voz", "mia"]
# Bandas interiores de cada fila (y0, y1) medidas sobre la hoja 1536x1024
ROWS = [(140, 244), (266, 366), (390, 490), (514, 610), (634, 722), (746, 842)]
LABEL_H = 26          # alto de la etiqueta "Caminar (↓)" que se descarta
FW, FH = 96, 96       # tamaño final de cada frame
BG_TOL = 44           # distancia RGB máxima para considerar un píxel como fondo


def separators(img, y0, y1):
    band = img[y0 + 30:y1 - 4, 240:1536]
    light = ((band[:, :, 0] > 165) & (band[:, :, 2] > 190) & (band[:, :, 1] > 80)).sum(0)
    h = band.shape[0]
    xs = [i + 240 for i, v in enumerate(light) if v > 0.6 * h]
    groups = []
    for x in xs:
        if groups and x - groups[-1][-1] <= 4:
            groups[-1].append(x)
        else:
            groups.append([x])
    return [int(np.mean(g)) for g in groups if np.mean(g) > 244]


def cut_alpha(cell):
    """Devuelve RGBA con el fondo morado conectado al borde vuelto transparente."""
    h, w, _ = cell.shape
    border = np.concatenate([cell[0], cell[-1], cell[:, 0], cell[:, -1]])
    ref = np.median(border, axis=0)
    dist = np.sqrt(((cell - ref) ** 2).sum(-1))
    cand = dist < BG_TOL
    lab, _ = ndimage.label(cand)
    edge_labels = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    bg = np.isin(lab, list(edge_labels))
    fg = ~bg
    # quitar motas pequeñas
    lab2, n = ndimage.label(fg)
    if n:
        sizes = ndimage.sum(fg, lab2, range(1, n + 1))
        objs = ndimage.find_objects(lab2)
        good = []
        for i, (sz, sl) in enumerate(zip(sizes, objs)):
            bw, bh = sl[1].stop - sl[1].start, sl[0].stop - sl[0].start
            if sz >= 18 and not (bw <= 5 and bh >= 12):  # descarta motas y líneas separadoras
                good.append(i + 1)
        fg = np.isin(lab2, good)
    fg = ndimage.binary_fill_holes(fg) & ~(bg & ~ndimage.binary_fill_holes(fg)) | (fg)
    # suavizar halo: píxeles de borde muy parecidos al fondo
    edge = fg & ~ndimage.binary_erosion(fg)
    fg[edge & (dist < BG_TOL + 22)] = False
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = cell.clip(0, 255).astype(np.uint8)
    rgba[:, :, 3] = fg.astype(np.uint8) * 255
    return rgba


def bbox(alpha):
    ys, xs = np.nonzero(alpha)
    if not len(xs):
        return None
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def split_group(img, x0, x1, y0, y1, parts=3):
    """Divide un grupo de caminata en 3 frames buscando los huecos verticales."""
    cell = img[y0:y1, x0:x1].astype(float)
    rgba = cut_alpha(cell)
    prof = (rgba[:, :, 3] > 0).sum(0).astype(float)
    w = x1 - x0
    cuts = [0]
    for k in range(1, parts):
        c = int(w * k / parts)
        lo, hi = max(1, c - 12), min(w - 1, c + 12)
        window = prof[lo:hi]
        cuts.append(lo + int(np.argmin(window)))
    cuts.append(w)
    return [(x0 + cuts[i], x0 + cuts[i + 1]) for i in range(parts)]


def place(rgba, out_w=FW, out_h=FH):
    b = bbox(rgba[:, :, 3])
    canvas = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
    if b is None:
        return canvas, None
    x0, y0, x1, y1 = b
    crop = Image.fromarray(rgba[y0:y1, x0:x1])
    if crop.width > out_w or crop.height > out_h:
        s = min(out_w / crop.width, out_h / crop.height)
        crop = crop.resize((max(1, int(crop.width * s)), max(1, int(crop.height * s))), Image.NEAREST)
    px = (out_w - crop.width) // 2
    py = out_h - crop.height - 1
    canvas.paste(crop, (px, py), crop)
    return canvas, (x1 - x0, y1 - y0)


def main(src, out):
    out = Path(out)
    (out / "props").mkdir(parents=True, exist_ok=True)
    img = np.array(Image.open(src).convert("RGB")).astype(float)
    ref_seps = separators(img, *ROWS[0])
    meta = {"frameWidth": FW, "frameHeight": FH, "frames": FRAMES, "agents": {}}
    for agent, (y0, y1) in zip(AGENTS, ROWS):
        seps = separators(img, y0, y1)
        if len(seps) != len(ref_seps):
            seps = ref_seps
        top = y0 + LABEL_H
        cells = []
        # 4 grupos de caminata (entre seps[0..4]) -> 3 frames cada uno
        for g in range(4):
            cells += split_group(img, seps[g] + 3, seps[g + 1] - 2, top, y1)
        # 7 celdas de estado (entre seps[5..12])
        st = seps[4:]
        for i in range(7):
            cells.append((st[i] + 3, st[i + 1] - 2))
        sheet = Image.new("RGBA", (FW * len(FRAMES), FH), (0, 0, 0, 0))
        sizes = []
        for i, (cx0, cx1) in enumerate(cells):
            rgba = cut_alpha(img[top:y1, cx0:cx1])
            frame, size = place(rgba)
            sizes.append([int(v) for v in size] if size else None)
            sheet.paste(frame, (i * FW, 0))
        sheet.save(out / f"{agent}.png")
        meta["agents"][agent] = {"sizes": sizes}
        print(agent, "ok", sizes[:3], sizes[12:])
    # Props de la oficina (panel inferior "Elementos de la oficina"), rangos x medidos a mano
    props = {"desk": (836, 934), "chair": (946, 1004), "lamp": (1009, 1047), "plant": (1049, 1092),
             "bookshelf": (1094, 1147), "whiteboard": (1148, 1212), "grape_sign": (1215, 1262)}
    for name, (x0, x1) in props.items():
        rgba = cut_alpha(img[902:994, x0:x1])
        b = bbox(rgba[:, :, 3])
        Image.fromarray(rgba[b[1]:b[3], b[0]:b[2]]).save(out / "props" / f"{name}.png")
    (out / "sprites.json").write_text(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
