"""Genera el spritesheet pixel art de Radar AI (robot flotante con antena parabólica).

Mismo formato que el resto del equipo: 19 cuadros de 96x96 en una fila
(walk_down×3, walk_left×3, walk_right×3, walk_up×3, sit, work, talk, think, celebrate, error, rest).
Uso:  python tools/make_radar_sprite.py   → frontend/public/sprites/radar.png y portraits/radar.png
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
F = 96
OUT = (27, 20, 48, 255)
BODY, BODY_D, BODY_L = (78, 205, 184, 255), (40, 146, 134, 255), (160, 242, 226, 255)
HEAD, HEAD_D, HEAD_L = (232, 228, 242, 255), (172, 162, 198, 255), (255, 255, 255, 255)
VISOR, EYE, EYE_D = (30, 24, 58, 255), (127, 247, 226, 255), (58, 178, 166, 255)
DISH, DISH_D = (244, 195, 77, 255), (190, 132, 38, 255)
THRUST = (92, 84, 124, 255)
FLAME = [(255, 226, 120, 255), (255, 160, 70, 255)]
RED, RED_D = (239, 91, 91, 255), (160, 40, 52, 255)
WHITE = (255, 247, 223, 255)
PURPLE = (181, 124, 240, 255)


def rr(d, box, r, fill, outline=OUT):
    d.rounded_rectangle(box, r, fill=fill, outline=outline, width=1)


def outline_pass(img):
    """Contorno oscuro de 1 px alrededor de toda la silueta (estilo del resto de sprites)."""
    px = img.load()
    w, h = img.size
    add = []
    for y in range(h):
        for x in range(w):
            if px[x, y][3] == 0 and any(0 <= x + dx < w and 0 <= y + dy < h and px[x + dx, y + dy][3] > 0 and px[x + dx, y + dy] != OUT
                                         for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                add.append((x, y))
    for p in add:
        px[p] = OUT


def dish(d, cx, top, side=0, back=False):
    """Antena parabólica: cuenco (media luna) sobre un mástil."""
    d.line([(cx, top + 8), (cx, top + 16)], fill=HEAD_D, width=2)
    x0 = cx - 7 + side * 2
    d.ellipse([x0, top, x0 + 14, top + 9], fill=DISH_D if back else DISH, outline=OUT)
    if not back:
        d.ellipse([x0 + 2, top - 2, x0 + 12, top + 5], fill=(0, 0, 0, 0))
        d.rectangle([x0 + 6, top + 1, x0 + 7, top + 2], fill=DISH)  # receptor
    d.point([(x0 + 3, top + 6), (x0 + 4, top + 7)], fill=(255, 236, 170, 255))


def flame(d, cx, y, f, small=False):
    if f < 0:
        return
    w = 3 if small else 4
    hgt = (2 if small else 3) + (f % 2)
    d.rectangle([cx - w, y, cx + w - 1, y + hgt], fill=FLAME[1])
    d.rectangle([cx - w + 2, y, cx + w - 3, y + hgt - 1], fill=FLAME[0])


def front(img, dy=0, f=0, arms='side', eyes='open', fl=True, visor=VISOR):
    d = ImageDraw.Draw(img)
    cx = 48
    dish(d, cx, 22 + dy)
    # cabeza
    rr(d, [30, 38 + dy, 66, 62 + dy], 7, HEAD)
    d.line([(33, 41 + dy), (40, 40 + dy)], fill=HEAD_L)
    d.rectangle([62, 44 + dy, 64, 58 + dy], fill=HEAD_D)
    d.line([(36, 61 + dy), (60, 61 + dy)], fill=HEAD_D)  # sombra inferior
    # orejas (receptores)
    rr(d, [26, 46 + dy, 30, 55 + dy], 1, BODY)
    rr(d, [66, 46 + dy, 70, 55 + dy], 1, BODY_D)
    # visor y ojos
    rr(d, [34, 44 + dy, 62, 57 + dy], 4, visor)
    eye_c = RED if visor != VISOR else EYE
    for ex in (39, 52):
        if eyes == 'open':
            d.rectangle([ex, 48 + dy, ex + 4, 52 + dy], fill=eye_c)
            d.point((ex + 1, 49 + dy), fill=HEAD_L)
        elif eyes == 'closed':
            d.line([(ex, 51 + dy), (ex + 4, 51 + dy)], fill=EYE_D, width=1)
        elif eyes == 'happy':
            d.line([(ex, 51 + dy), (ex + 2, 48 + dy), (ex + 4, 51 + dy)], fill=EYE, width=1)
        elif eyes == 'x':
            d.line([(ex, 48 + dy), (ex + 4, 52 + dy)], fill=RED, width=1)
            d.line([(ex, 52 + dy), (ex + 4, 48 + dy)], fill=RED, width=1)
    if eyes in ('open', 'happy'):
        d.line([(46, 54 + dy), (50, 54 + dy)], fill=EYE_D)
    # cuello y cuerpo
    d.rectangle([44, 62 + dy, 52, 64 + dy], fill=HEAD_D, outline=OUT)
    rr(d, [35, 64 + dy, 61, 82 + dy], 5, BODY)
    d.rectangle([57, 68 + dy, 59, 79 + dy], fill=BODY_D)
    d.line([(38, 67 + dy), (44, 66 + dy)], fill=BODY_L)
    d.line([(39, 81 + dy), (57, 81 + dy)], fill=BODY_D)
    # pantalla de radar en el pecho
    d.ellipse([43, 67 + dy, 53, 77 + dy], fill=VISOR, outline=OUT)
    d.ellipse([45, 69 + dy, 51, 75 + dy], outline=EYE_D)
    d.line([(48, 72 + dy), (51, 69 + dy)], fill=EYE)
    d.point((48, 72 + dy), fill=EYE)
    d.point((46, 74 + dy), fill=PURPLE)
    # brazos flotantes
    if arms == 'side':
        rr(d, [28, 68 + dy, 33, 76 + dy], 2, HEAD)
        rr(d, [63, 68 + dy, 68, 76 + dy], 2, HEAD_D)
    elif arms == 'up':
        rr(d, [24, 48 + dy, 29, 56 + dy], 2, HEAD)
        rr(d, [67, 48 + dy, 72, 56 + dy], 2, HEAD_D)
    elif arms == 'swing0':
        rr(d, [28, 67 + dy, 33, 75 + dy], 2, HEAD)
        rr(d, [63, 69 + dy, 68, 77 + dy], 2, HEAD_D)
    elif arms == 'swing1':
        rr(d, [28, 69 + dy, 33, 77 + dy], 2, HEAD)
        rr(d, [63, 67 + dy, 68, 75 + dy], 2, HEAD_D)
    # propulsor
    d.rectangle([42, 82 + dy, 54, 85 + dy], fill=THRUST, outline=OUT)
    if fl:
        flame(d, 48, 86 + dy, f)


def back(img, dy=0, f=0, arms='side'):
    d = ImageDraw.Draw(img)
    dish(d, 48, 22 + dy, back=True)
    rr(d, [30, 38 + dy, 66, 62 + dy], 7, HEAD)
    d.rectangle([62, 44 + dy, 64, 58 + dy], fill=HEAD_D)
    for y in (46, 50, 54):
        d.line([(39, y + dy), (57, y + dy)], fill=HEAD_D)
    rr(d, [26, 46 + dy, 30, 55 + dy], 1, BODY_D)
    rr(d, [66, 46 + dy, 70, 55 + dy], 1, BODY)
    d.rectangle([44, 62 + dy, 52, 64 + dy], fill=HEAD_D, outline=OUT)
    rr(d, [35, 64 + dy, 61, 82 + dy], 5, BODY)
    rr(d, [41, 68 + dy, 55, 78 + dy], 2, BODY_D)
    d.line([(44, 71 + dy), (52, 71 + dy)], fill=BODY_L)
    d.line([(44, 74 + dy), (52, 74 + dy)], fill=BODY_L)
    sl, sr = {'swing0': (-1, 1), 'swing1': (1, -1)}.get(arms, (0, 0))
    rr(d, [28, 68 + dy + sl, 33, 76 + dy + sl], 2, HEAD_D)
    rr(d, [63, 68 + dy + sr, 68, 76 + dy + sr], 2, HEAD)
    d.rectangle([42, 82 + dy, 54, 85 + dy], fill=THRUST, outline=OUT)
    flame(d, 48, 86 + dy, f)


def side(img, dy=0, f=0, arm=0, reach=False, signal=False, fl=True, small_flame=False):
    """Vista lateral mirando a la derecha (la izquierda se obtiene reflejando)."""
    d = ImageDraw.Draw(img)
    # brazo trasero
    rr(d, [36, 69 + dy - arm, 41, 77 + dy - arm], 2, HEAD_D)
    dish(d, 47, 22 + dy, side=1)
    rr(d, [33, 38 + dy, 63, 62 + dy], 7, HEAD)
    d.line([(36, 41 + dy), (42, 40 + dy)], fill=HEAD_L)
    rr(d, [31, 46 + dy, 36, 55 + dy], 1, BODY_D)  # receptor lateral
    rr(d, [47, 44 + dy, 65, 57 + dy], 4, VISOR)
    d.rectangle([57, 48 + dy, 61, 52 + dy], fill=EYE)
    d.point((58, 49 + dy), fill=HEAD_L)
    d.line([(55, 54 + dy), (58, 54 + dy)], fill=EYE_D)
    d.rectangle([44, 62 + dy, 52, 64 + dy], fill=HEAD_D, outline=OUT)
    rr(d, [37, 64 + dy, 59, 82 + dy], 5, BODY)
    d.rectangle([38, 68 + dy, 40, 79 + dy], fill=BODY_D)
    d.ellipse([49, 68 + dy, 57, 76 + dy], fill=VISOR, outline=OUT)
    d.line([(53, 72 + dy), (55, 70 + dy)], fill=EYE)
    # brazo delantero
    if reach:
        rr(d, [58, 66 + dy, 66, 72 + dy], 2, HEAD)
    else:
        rr(d, [53, 68 + dy + arm, 58, 76 + dy + arm], 2, HEAD)
    d.rectangle([41, 82 + dy, 53, 85 + dy], fill=THRUST, outline=OUT)
    if fl:
        flame(d, 47, 86 + dy, f, small=small_flame)
    if signal:  # ondas de señal saliendo de la antena (solo en el cuadro de trabajo)
        for r, col in ((5, EYE), (9, EYE_D)):
            d.arc([57 - r, 20 - r, 57 + r, 20 + r], 290, 30, fill=col, width=1)


def bubble(img, kind):
    d = ImageDraw.Draw(img)
    if kind == 'talk':
        rr(d, [66, 14, 88, 28], 4, WHITE)
        d.polygon([(70, 28), (74, 28), (68, 33)], fill=WHITE, outline=OUT)
        d.line([(70, 28), (74, 28)], fill=WHITE)
        for x in (71, 76, 81):
            d.rectangle([x, 20, x + 2, 22], fill=OUT)
    elif kind == 'think':
        d.ellipse([66, 10, 90, 28], fill=WHITE, outline=OUT)
        d.ellipse([63, 29, 68, 33], fill=WHITE, outline=OUT)
        d.ellipse([60, 34, 63, 37], fill=WHITE, outline=OUT)
        d.line([(72, 16), (76, 15), (80, 17), (84, 16)], fill=BODY_D)
        d.line([(72, 21), (82, 21)], fill=BODY_D)
    elif kind == 'error':
        rr(d, [66, 12, 84, 30], 5, WHITE)
        d.polygon([(70, 30), (74, 30), (68, 35)], fill=WHITE, outline=OUT)
        d.line([(70, 30), (74, 30)], fill=WHITE)
        d.rectangle([74, 15, 76, 23], fill=RED)
        d.rectangle([74, 25, 76, 27], fill=RED)
    elif kind == 'zzz':
        for (x, y, s) in ((66, 30, 4), (72, 22, 5), (80, 12, 6)):
            d.line([(x, y), (x + s, y), (x, y + s), (x + s, y + s)], fill=WHITE, width=1)
    elif kind == 'sparkles':
        for (x, y, c) in ((22, 34, DISH), (74, 30, DISH), (18, 62, EYE), (78, 60, EYE), (30, 22, WHITE), (68, 18, WHITE)):
            d.line([(x - 3, y), (x + 3, y)], fill=c)
            d.line([(x, y - 3), (x, y + 3)], fill=c)


def frame(fn):
    img = Image.new('RGBA', (F, F), (0, 0, 0, 0))
    fn(img)
    outline_pass(img)
    return img


def build():
    frames = []
    bob = [0, -1, -2]
    for i in range(3):  # walk_down
        frames.append(frame(lambda im, i=i: front(im, dy=bob[i], f=i, arms=['swing0', 'side', 'swing1'][i])))
    sides = [frame(lambda im, i=i: side(im, dy=bob[i], f=i, arm=[-1, 0, 1][i])) for i in range(3)]
    frames += [s.transpose(Image.FLIP_LEFT_RIGHT) for s in sides]  # walk_left
    frames += sides                                              # walk_right
    for i in range(3):  # walk_up
        frames.append(frame(lambda im, i=i: back(im, dy=bob[i], f=i, arms=['swing0', 'side', 'swing1'][i])))
    frames.append(frame(lambda im: side(im, dy=3, f=0, small_flame=True)))                          # sit
    frames.append(frame(lambda im: side(im, dy=1, f=1, reach=True, signal=True)))                   # work
    frames.append(frame(lambda im: (front(im, f=1), bubble(im, 'talk'))))                           # talk
    frames.append(frame(lambda im: (front(im, f=0), bubble(im, 'think'))))                          # think
    frames.append(frame(lambda im: (front(im, dy=-3, f=1, arms='up', eyes='happy'), bubble(im, 'sparkles'))))  # celebrate
    frames.append(frame(lambda im: (front(im, f=0, eyes='x'), bubble(im, 'error'))))                # error
    frames.append(frame(lambda im: (front(im, dy=4, eyes='closed', fl=False), bubble(im, 'zzz'))))  # rest
    sheet = Image.new('RGBA', (F * len(frames), F), (0, 0, 0, 0))
    for n, fr in enumerate(frames):
        sheet.alpha_composite(fr, (n * F, 0))
    out = ROOT / 'frontend' / 'public' / 'sprites' / 'radar.png'
    sheet.save(out)
    # Retrato 114x114 con fondo de color, como los demás
    head = frames[1].crop((20, 14, 76, 70)).resize((112, 112), Image.NEAREST)
    portrait = Image.new('RGBA', (114, 114), (63, 162, 150, 255))
    pd = ImageDraw.Draw(portrait)
    for r in range(4):  # anillos de radar de fondo
        pd.ellipse([57 - 18 * (r + 1), 57 - 18 * (r + 1), 57 + 18 * (r + 1), 57 + 18 * (r + 1)], outline=(82, 186, 172, 255), width=2)
    portrait.alpha_composite(head, (1, 6))
    portrait.save(ROOT / 'frontend' / 'public' / 'portraits' / 'radar.png')
    return out, len(frames)


if __name__ == '__main__':
    print(*build())
