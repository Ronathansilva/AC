#!/usr/bin/env python3
"""
Gerador do mapa ftb_poolday (AssaultCube, formato .cgz versao 10).

Clube de natacao azulejado, feito para CTF 8v8: um salao de piscina a ceu aberto no meio
(piscina central com escada, dois trampolins elevados, duas hidromassagens, galerias cobertas
com pilares e divisorias), o vestiario vermelho do time CLA ao sul e o vestiario azul do
time RVSF ao norte. Cada vestiario tem uma sala de armarios na frente (spawns), uma sala de
chuveiros nos fundos (bandeira) e um corredor de servico que liga os fundos ao salao.
O mapa tem simetria de rotacao de 180 graus: os dois times tem exatamente o mesmo caminho.
Usa apenas texturas, modelos e sons nativos do jogo.

Gera, a partir da raiz do repositorio:
  packages/maps/ftb_poolday.cgz   geometria + entidades (gzip)
  packages/maps/ftb_poolday.cfg   texturas, modelos, skybox, neblina e som

Uso:  python3 source/dev_tools/mapgen/gen_ftb_poolday.py           gera e valida
      python3 source/dev_tools/mapgen/gen_ftb_poolday.py --check   so valida o .cgz existente
Somente biblioteca padrao do Python 3. O formato esta descrito em gen_ftb_snow.py.
"""

import gzip
import io
import math
import os
import re
import struct
import sys
from collections import Counter, deque

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
MAPNAME = "ftb_poolday"
MAPTITLE = "FTB Pool Day - Clan Furia Tatica Brasil (CTF 8v8)"
SKYBOX = "steini/steini4"        # fim de tarde sobre a agua

# ---------------------------------------------------------------- constantes do jogo
SOLID, CORNER, FHF, CHF, SPACE = 0, 1, 2, 3, 4
NOTUSED, LIGHT, PLAYERSTART, I_CLIPS, I_AMMO, I_GRENADE, I_HEALTH, I_HELMET, I_ARMOUR, I_AKIMBO, \
    MAPMODEL, CARROT, LADDER, CTF_FLAG, SOUND = range(15)
TEAM_CLA, TEAM_RVSF, TEAM_FFA = 0, 1, 100
MAPVERSION = 10
HEADER_FMT = "<4s4i128s768si4s4i40s"
HEADERSIZE = struct.calcsize(HEADER_FMT)
ENT_FMT = "<4hB3BhbB"
assert HEADERSIZE == 980 and struct.calcsize(ENT_FMT) == 16
WATERLEVELSCALING = 10
PLAYERHEIGHT = 5                 # espaco livre minimo para o jogador (olhos a 4.5 cubos)

# ---------------------------------------------------------------- dimensoes
SFACTOR = 7                      # grade de 128 x 128 cubos
SSIZE = 1 << SFACTOR
X0, X1 = 18, 110                 # area util (o resto e solido)
Y0, Y1 = 8, 120
R = 127                          # rotacao de 180 graus: celula (x,y) -> (127-x, 127-y)
RP = 128                         #                       ponto (entidade) -> (128-x, 128-y)
WATER = -1                       # nivel da agua (o chao das piscinas fica abaixo dele)
HALLH = 18                       # altura do salao (ceu aberto)

# ---------------------------------------------------------------- texturas nativas (ordem = slots do .cfg)
TEXTURES = [
    ("SKY",     "noctua/tiles/16tile12.jpg"),   # 0: slot reservado ao ceu
    ("POOL",    "noctua/tiles/16tile11.jpg"),   # 1: slot da agua; azulejo azul da piscina
    ("TILE_W",  "noctua/tiles/16tile12.jpg"),   # 2: azulejo claro (deck da piscina, faixas)
    ("TILE_R",  "noctua/tiles/16tile07.jpg"),   # 3: azulejo vermelho (vestiario CLA)
    ("TILE_B",  "noctua/tiles/16tile11.jpg"),   # 4: azulejo azul (vestiario RVSF)
    ("TILE_G",  "noctua/tiles/16tile10.jpg"),   # 5: azulejo cinza (corredores de servico)
    ("PLASTER", "noctua/wall/plast01.jpg"),     # 6: parede lisa acima das faixas
    ("GLASS",   "arcitool/Glasbausteine.jpg"),  # 7: tijolo de vidro no alto do salao
    ("CEIL",    "toca/droppedceiling.jpg"),     # 8: forro dos ambientes cobertos
    ("WOOD",    "makke/wood_01.jpg"),           # 9: bancos, arquibancada, espreguicadeiras
    ("GRASS",   "arcitool/Wiese3.jpg"),         # 10: terra dos canteiros
]
T = {name: i for i, (name, _) in enumerate(TEXTURES)}

MAPMODELS = [  # (rad, h, zoff, snap, caminho) como em config/default_map_settings.cfg
    ("LOCKER", 1, 6, 0, 0, "makke/locker"),
    ("LAMP", 0, 0, 0, 0, "makke/fluorescent_lamp"),
    ("PALM", 0, 17, 0, 0, "toca/palmtree1"),
]
M = {m[0]: i for i, m in enumerate(MAPMODELS)}
SOUNDS = ["ambience/water.ogg"]
LOCKER_N, LOCKER_S = 0, 180      # angulo do armario encostado na parede norte / sul da sala


# ---------------------------------------------------------------- temas dos ambientes
class Theme:
    """Acabamento de um ambiente: piso, forro, altura e a faixa decorativa das paredes
    (azulejo embaixo, um friso rebaixado de 1 cubo e outro revestimento em cima)."""

    def __init__(self, name, floor, lower, stripe, upper, ceil, ctex, band):
        self.name, self.floor, self.lower, self.stripe, self.upper = name, floor, lower, stripe, upper
        self.ceil, self.ctex, self.band = ceil, ctex, band


THEMES = {
    "hall":  Theme("hall", T["TILE_W"], T["TILE_W"], T["POOL"], T["GLASS"], HALLH, T["SKY"], 7),
    "red":   Theme("red", T["TILE_R"], T["TILE_R"], T["TILE_W"], T["PLASTER"], 11, T["CEIL"], 5),
    "blue":  Theme("blue", T["TILE_B"], T["TILE_B"], T["TILE_W"], T["PLASTER"], 11, T["CEIL"], 5),
    "serv":  Theme("serv", T["TILE_G"], T["TILE_G"], T["POOL"], T["PLASTER"], 9, T["CEIL"], 4),
}
OTHER_SIDE = {"red": "blue", "blue": "red"}   # o vestiario do outro lado do mapa troca de cor


# ================================================================ geometria
class Sqr:
    __slots__ = ("type", "floor", "ceil", "wtex", "ftex", "ctex", "vdelta", "utex", "tag")

    def __init__(self):
        self.type, self.floor, self.ceil = SOLID, 0, HALLH
        self.wtex = self.utex = T["TILE_W"]
        self.ftex, self.ctex = T["TILE_W"], T["SKY"]
        self.vdelta = self.tag = 0

    def key(self):
        return tuple(getattr(self, k) for k in self.__slots__)


world = [Sqr() for _ in range(SSIZE * SSIZE)]
room = [None] * (SSIZE * SSIZE)      # tema de cada celula aberta (so para o gerador)


def S(x, y):
    return world[y * SSIZE + x]


def rects(x0, y0, x1, y1):
    """Retangulo [x0,x1)x[y0,y1) e sua copia girada 180 graus (uma so se coincidirem)."""
    a = (x0, y0, x1, y1)
    b = (R + 1 - x1, R + 1 - y1, R + 1 - x0, R + 1 - y0)
    return [(a, False)] if a == b else [(a, False), (b, True)]


def themed(name, rotated):
    return OTHER_SIDE.get(name, name) if rotated else name


def area(x0, y0, x1, y1, theme, ceil=None, floor=0, ftex=None, wtex=None, utex=None, ctex=None):
    """Abre um ambiente (e o seu gemeo girado) com o acabamento do tema."""
    for (rx0, ry0, rx1, ry1), rot in rects(x0, y0, x1, y1):
        th = THEMES[themed(theme, rot)]
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                s = S(x, y)
                s.type, s.floor = SPACE, floor
                s.ceil = th.ceil if ceil is None else ceil
                s.ftex = th.floor if ftex is None else ftex
                s.ctex = th.ctex if ctex is None else ctex
                s.wtex = th.lower if wtex is None else wtex
                s.utex = th.upper if utex is None else utex
                room[y * SSIZE + x] = th.name


def door(x0, y0, x1, y1, theme, height=8):
    """Passagem com verga: o trecho de parede acima dela usa o azulejo claro."""
    area(x0, y0, x1, y1, theme, ceil=height, utex=T["TILE_W"], wtex=T["TILE_W"])
    for (rx0, ry0, rx1, ry1), _ in rects(x0, y0, x1, y1):
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                room[y * SSIZE + x] = "door"


def raise_(x0, y0, x1, y1, height, tex, toptex=None):
    """Bloco elevado dentro de um ambiente ja aberto (mureta, plataforma, armario, banco)."""
    for (rx0, ry0, rx1, ry1), _ in rects(x0, y0, x1, y1):
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                s = S(x, y)
                assert s.type == SPACE, (x, y)
                s.floor, s.wtex, s.ftex = height, tex, tex if toptex is None else toptex


def sink(x0, y0, x1, y1, depth, tex=T["POOL"]):
    """Rebaixa o piso (piscina): as paredes do tanque sao as faces dos vizinhos, entao o
    deck em volta tambem recebe o azulejo da piscina como wtex."""
    for (rx0, ry0, rx1, ry1), _ in rects(x0, y0, x1, y1):
        for y in range(ry0 - 1, ry1 + 1):
            for x in range(rx0 - 1, rx1 + 1):
                s = S(x, y)
                if s.type == SPACE and s.floor >= 0 and not (rx0 <= x < rx1 and ry0 <= y < ry1):
                    s.wtex = tex
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                s = S(x, y)
                assert s.type == SPACE, (x, y)
                s.floor, s.ftex, s.wtex = depth, tex, tex


def pillar(x0, y0, x1, y1):
    for (rx0, ry0, rx1, ry1), _ in rects(x0, y0, x1, y1):
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                S(x, y).type = SOLID
                room[y * SSIZE + x] = None


DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))


def finish_walls():
    """Acabamento das paredes. Cada parede de 2+ cubos de espessura voltada para um ambiente
    ganha, na camada da frente, uma celula 'friso' (chao e teto a 1 cubo de distancia, onde
    o jogador nao cabe): a face de baixo usa o azulejo do ambiente, o rebaixo de 1 cubo usa a
    cor do friso e a face de cima o revestimento superior. A camada de tras continua SOLID e
    bloqueia luz, tiros e visao. As demais paredes recebem o azulejo do ambiente vizinho."""
    grooves = []
    for y in range(1, SSIZE - 1):
        for x in range(1, SSIZE - 1):
            s = S(x, y)
            if s.type != SOLID:
                continue
            opens = [(dx, dy) for dx, dy in DIRS if S(x + dx, y + dy).type != SOLID]
            if not opens:
                continue
            dx, dy = opens[0]
            nb = S(x + dx, y + dy)
            th = room[(y + dy) * SSIZE + x + dx]
            th = THEMES.get(th) if th else None
            if th:
                s.wtex = th.lower
            if (len(opens) == 1 and th and nb.floor == 0 and nb.ceil >= th.band + 2
                    and S(x - dx, y - dy).type == SOLID):
                grooves.append((x, y, th))
    for x, y, th in grooves:
        s = S(x, y)
        s.type, s.floor, s.ceil = SPACE, th.band, th.band + 1
        s.wtex, s.utex, s.ftex, s.ctex = th.lower, th.upper, th.stripe, th.stripe
        room[y * SSIZE + x] = "groove"
    # o fundo do friso (face da camada solida de tras) tambem fica com a cor do friso
    for x, y, th in grooves:
        for dx, dy in DIRS:
            b = S(x + dx, y + dy)
            if b.type == SOLID:
                b.wtex = th.stripe if all(
                    S(x + dx + ex, y + dy + ey).type == SOLID or room[(y + dy + ey) * SSIZE + x + dx + ex] == "groove"
                    for ex, ey in DIRS) else b.wtex


def build_geometry():
    # ---------------- salao da piscina (ceu aberto), x 32..96, y 38..90
    area(32, 38, 96, 90, "hall")
    # galerias cobertas dos dois lados (forro a 10), com pilares na borda
    area(32, 38, 38, 90, "hall", ceil=10, ctex=T["CEIL"], utex=T["PLASTER"])
    for y in (44, 56, 68, 80):
        pillar(38, y, 40, y + 2)

    # piscina central 24 x 16, 6 de profundidade; escada nos cantos sudoeste e nordeste
    sink(52, 56, 76, 72, -6)
    for i in range(5):
        sink(52 + i, 67, 53 + i, 72, -1 - i)
    # torre de salto na borda oeste da piscina (4 cubos), com escada de 1 cubo por degrau
    for i in range(4):
        raise_(42 + i, 61, 43 + i, 67, i + 1, T["TILE_W"])
    raise_(46, 61, 52, 67, 4, T["TILE_W"])
    # hidromassagem em degraus de 1 cubo: borda a -1, banco a -2, fundo a -3
    sink(41, 74, 49, 82, -1)
    sink(42, 75, 48, 81, -2)
    sink(43, 76, 47, 80, -3)
    # arquibancada de 3 degraus encostada na parede do vestiario, de frente para a piscina
    for i, y in enumerate((84, 86, 88)):
        raise_(70, y, 86, y + 2, i + 1, T["TILE_W"], T["WOOD"])
    # canteiros com palmeira (cobertura baixa) e espreguicadeiras na beira da piscina
    raise_(53, 82, 57, 86, 2, T["TILE_W"], T["GRASS"])
    raise_(74, 75, 78, 79, 2, T["TILE_W"], T["GRASS"])
    for x in (58, 62, 66):
        raise_(x, 75, x + 2, 79, 1, T["WOOD"])

    # ---------------- vestiario CLA (sul, vermelho); o RVSF e o mesmo girado (azul)
    # parede salao/vestiario y 90..93 com tres portas
    door(36, 90, 41, 93, "red")
    door(61, 90, 67, 93, "red")
    door(87, 90, 92, 93, "red")
    # sala dos armarios (spawns): armarios nas paredes (modelos) e bancos no meio
    area(28, 93, 98, 105, "red")
    raise_(53, 99, 59, 100, 2, T["WOOD"])         # bancos fora da frente das portas
    raise_(81, 99, 89, 100, 2, T["WOOD"])
    # sala dos fundos (bandeira no meio), atras de uma parede com duas portas
    door(44, 105, 50, 108, "red")
    door(72, 105, 78, 108, "red")
    area(28, 108, 98, 118, "red")
    raise_(38, 112, 54, 113, 2, T["WOOD"])        # banco na frente dos armarios do fundo
    for x in (80, 84, 88, 92):                    # boxes de chuveiro encostados na parede do fundo
        raise_(x, 113, x + 1, 118, 7, T["TILE_W"])

    # ---------------- corredor de servico: fundo do vestiario -> galeria do salao
    area(101, 72, 106, 115, "serv")
    door(96, 74, 101, 80, "serv")                 # porta para a galeria
    door(98, 108, 101, 115, "serv")               # porta para os chuveiros
    pillar(101, 92, 106, 95)                      # porta corta-fogo no meio do corredor
    door(102, 92, 105, 95, "serv", 7)

    finish_walls()


# ================================================================ entidades
ents = []
# (x inicial, x final, y, angulo): armarios a cada 2 cubos, de costas para a parede
LOCKER_ROWS = [(43, 59, 94, LOCKER_N), (69, 85, 94, LOCKER_N),            # parede do salao
               (30, 42, 104, LOCKER_S), (52, 70, 104, LOCKER_S), (80, 96, 104, LOCKER_S),
               (38, 54, 117, LOCKER_S)]                                    # fundo, atras do banco


def ent(x, y, z, etype, a1=0, a2=0, a3=0, a4=0):
    ents.append((x, y, z, a1, etype, a2, a3, a4, 0, 0, 0))


def points(x, y):
    a, b = (x, y), (RP - x, RP - y)
    return [a] if a == b else [a, b]


def item(etype, x, y):
    for px, py in points(x, y):
        ent(px, py, S(px, py).floor, etype)


def mapmodel(idx, x, y, angle=0, elev=0):
    """attr1 = angulo x10, attr3 = elevacao x5 (entscale de MAPMODEL)."""
    for k, (px, py) in enumerate(points(x, y)):
        ent(px, py, S(px, py).floor, MAPMODEL, ((angle + 180 * k) % 360) * 10, idx, int(elev * 5))


def light(x, y, radius, r, g=0, b=0):
    for px, py in points(x, y):
        ent(px, py, max(S(px, py).floor, 0) + 6, LIGHT, radius, r, g, b)


def build_entities():
    # bandeiras dentro de cada base, no meio da sala dos fundos do vestiario:
    # para capturar e preciso atravessar o vestiario inimigo inteiro.
    # attr1 = angulo x10; yaw 0 olha para -y (norte), 180 para +y (sul).
    ent(63, 114, 0, CTF_FLAG, 0, TEAM_CLA)
    ent(RP - 63, RP - 114, 0, CTF_FLAG, 1800, TEAM_RVSF)

    # 8 spawns por time na sala dos armarios, olhando para o salao
    for x, y in [(33, 97), (38, 98), (47, 97), (55, 97), (73, 97), (81, 97), (90, 98), (95, 97)]:
        ent(x, y, 0, PLAYERSTART, 0, TEAM_CLA)
        ent(RP - x, RP - y, 0, PLAYERSTART, 1800, TEAM_RVSF)

    # spawns FFA (DM, LSS, OSOK...) espalhados pelo mapa
    for x, y in [(46, 86), (70, 74), (92, 82), (35, 70), (104, 88), (88, 110)]:
        for k, (px, py) in enumerate(points(x, y)):
            ent(px, py, S(px, py).floor, PLAYERSTART, 1800 * k, TEAM_FFA)

    # Itens (nao existem armas no chao no AssaultCube: a arma primaria e escolhida no spawn)
    item(I_AMMO, 40, 96)          # sala dos armarios
    item(I_AMMO, 88, 96)
    item(I_GRENADE, 64, 96)
    item(I_HEALTH, 64, 101)
    item(I_HELMET, 34, 110)       # sala dos fundos
    item(I_CLIPS, 76, 116)
    item(I_HEALTH, 96, 116)
    item(I_HEALTH, 35, 76)        # salao
    item(I_AMMO, 80, 80)
    item(I_GRENADE, 49, 64)       # em cima da torre de salto
    item(I_AKIMBO, 103, 98)       # corredor de servico
    item(I_ARMOUR, 64, 64)        # colete unico no fundo da piscina (centro exato do mapa)

    # luzes: salao claro + luz azulada saindo da piscina e das hidromassagens
    for y in range(42, 90, 12):
        for x in range(36, 96, 14):
            if y < 64 or (y == 64 and x < 64):
                light(x, y, 22, 70)
    light(58, 60, 16, 40, 110, 140)
    light(70, 68, 16, 40, 110, 140)
    light(45, 78, 10, 40, 110, 140)
    # vestiarios: luz um pouco quente, e o corredor mais fraco
    for x in range(34, 98, 12):
        light(x, 99, 16, 80, 72, 68)
        light(x, 113, 16, 80, 72, 68)
    for y in (78, 92, 106):
        light(103, y, 14, 60)

    # decoracao (modelos nativos)
    # fileiras continuas de armarios encostadas nas paredes, entre as portas
    for x0, x1, y, ang in LOCKER_ROWS:
        for x in range(x0, x1 + 1, 2):
            mapmodel(M["LOCKER"], x, y, ang)
    for x in range(36, 96, 12):                   # luminarias no forro dos vestiarios
        mapmodel(M["LAMP"], x, 99, 0, 9.4)
        mapmodel(M["LAMP"], x, 113, 0, 9.4)
    mapmodel(M["PALM"], 55, 84)                   # palmeiras nos canteiros
    mapmodel(M["PALM"], 76, 77)

    # som ambiente de agua no centro (attr1 = slot, attr2 = raio, attr4 = volume)
    ent(64, 64, 0, SOUND, 0, 40, 0, 100)


# ================================================================ escrita
def rlencode(cells_):
    """Mesmo algoritmo de rlencodecubes() em worldio.cpp (preservesolids = false)."""
    out = bytearray()
    prev, run = None, 0

    def purge():
        nonlocal run
        while run:
            out.append(255)
            if run > 255:
                out.append(255)
                run -= 255
            else:
                out.append(run)
                run = 0

    for s in cells_:
        if s.type == SOLID:
            if prev is not None and prev.type == SOLID and prev.wtex == s.wtex and prev.vdelta == s.vdelta:
                run += 1
            else:
                purge()
                out += bytes((SOLID, s.wtex, s.vdelta))
        else:
            if prev is not None and prev.key() == s.key():
                run += 1
            else:
                purge()
                out += struct.pack("<Bbb6B", s.type, s.floor, s.ceil, s.wtex, s.ftex, s.ctex, s.vdelta, s.utex, s.tag)
        prev = s
    purge()
    return bytes(out)


def write_cgz(path):
    texlists = bytes(range(256)) * 3
    ambient = (84 << 16) | (88 << 8) | 94          # luz ambiente clara (0xRRGGBB)
    watercolor = bytes((40, 190, 220, 150))           # agua azul-piscina (r, g, b, alfa)
    hdr = struct.pack(HEADER_FMT, b"ACMP", MAPVERSION, HEADERSIZE, SFACTOR, len(ents),
                      MAPTITLE.encode("ascii").ljust(128, b"\0"), texlists,
                      WATER * WATERLEVELSCALING, watercolor, 1, ambient, 0, 0, bytes(40))
    body = io.BytesIO()
    body.write(hdr)
    for e in ents:
        body.write(struct.pack(ENT_FMT, *e))
    body.write(rlencode(world))
    with gzip.GzipFile(path, "wb", mtime=0) as f:
        f.write(body.getvalue())


def write_cfg(path):
    lines = [
        f"// {MAPNAME}.cfg",
        f"// {MAPTITLE}",
        "// Mapa do clan Furia Tatica Brasil (FTB). Gerado por source/dev_tools/mapgen/gen_ftb_poolday.py",
        "// O titulo, o nivel e a cor da agua ficam no cabecalho do .cgz: a config de mapa so aceita",
        "// loadsky, fog, fogcolour, shadowyaw, texture*, mapmodel* e mapsound* (config/scontext.cfg).",
        "// Apenas texturas, modelos e sons nativos do AssaultCube.",
        "",
        f"loadsky \"{SKYBOX}\"",
        "fog 320",
        "fogcolour 0xC8D8E0",
        "shadowyaw 45",
        "",
        "mapmodelreset",
    ]
    for i, (name, rad, h, zoff, snap, mdl) in enumerate(MAPMODELS):
        lines.append(f"mapmodel {rad} {h} {zoff} {snap} \"{mdl}\"    // {i} {name.lower()}")
    lines += ["", "texturereset"]
    for i, (name, tex) in enumerate(TEXTURES):
        lines.append(f"texture 0 \"{tex}\"    // {i} {name.lower()}")
    lines += ["", "mapsoundreset"]
    for snd in SOUNDS:
        lines.append(f"mapsound \"{snd}\" -1")
    lines.append("")
    with open(path, "w", newline="\n") as f:
        f.write("\n".join(lines))


# ================================================================ validacao
def validate_cfg(path):
    """Confere que toda textura, modelo, skybox e som do .cfg existe no repositorio."""
    errors, slots = [], 0
    pk = os.path.join(ROOT, "packages")
    for line in open(path):
        line = line.split("//")[0].strip()
        m = re.match(r'texture\s+\S+\s+"([^"]+)"', line)
        if m:
            slots += 1
            if not os.path.isfile(os.path.join(pk, "textures", m.group(1))):
                errors.append(f"textura inexistente: {m.group(1)}")
        m = re.match(r'mapmodel(?:\s+\S+){4}\s+"([^"]+)"', line)
        if m and not os.path.isfile(os.path.join(pk, "models", "mapmodels", m.group(1), "tris.md3")):
            errors.append(f"modelo inexistente: {m.group(1)}")
        m = re.match(r'loadsky\s+"([^"]+)"', line)
        if m:
            for side in ("lf", "rt", "ft", "bk", "dn", "up"):
                f = os.path.join(pk, "textures", "skymaps", f"{m.group(1)}_{side}.jpg")
                if not os.path.isfile(f):
                    errors.append(f"skybox inexistente: {f}")
        m = re.match(r'mapsound\s+"([^"]+)"', line)
        if m and not os.path.isfile(os.path.join(pk, "audio", m.group(1))):
            errors.append(f"som inexistente: {m.group(1)}")
    return slots, errors


def read_and_validate(path, nslots):
    """Le o .cgz como load_world() le e confere estrutura, regras de CTF, simetria e acesso."""
    raw = gzip.open(path, "rb").read()
    errors = []
    h = struct.unpack_from(HEADER_FMT, raw, 0)
    head, version, headersize, sfactor, numents, title, texlists, waterlevel, watercolor, _, ambient = h[:11]
    if head != b"ACMP" or version != MAPVERSION or headersize != HEADERSIZE:
        errors.append("cabecalho invalido")
    if not 6 <= sfactor <= 10:
        errors.append("sfactor fora dos limites")
    for k in range(3):
        if sorted(texlists[k * 256:(k + 1) * 256]) != list(range(256)):
            errors.append("texlist nao e uma permutacao")
    wl = waterlevel / WATERLEVELSCALING
    p = headersize
    entities = []
    for _ in range(numents):
        entities.append(struct.unpack_from(ENT_FMT, raw, p))
        p += 16
    ssize = 1 << sfactor
    n = ssize * ssize
    grid = []
    while len(grid) < n and p < len(raw):
        t = raw[p]
        if t == 255:
            grid += [grid[-1]] * raw[p + 1]
            p += 2
        elif t == SOLID:
            grid.append((SOLID, 0, 0, raw[p + 1], raw[p + 1], raw[p + 1], raw[p + 1]))
            p += 3
        elif t < 5:
            ty, fl, ce, w, f, c, vd, u, tg = struct.unpack_from("<Bbb6B", raw, p)
            if fl >= ce:
                errors.append("floor >= ceil")
            grid.append((ty, fl, ce, w, f, c, u))
            p += 9
        else:
            errors.append(f"tipo de celula invalido {t}")
            break
    if len(grid) != n or p != len(raw):
        errors.append(f"celulas {len(grid)}/{n}, {len(raw) - p} bytes sobrando")
        return errors
    G = lambda x, y: grid[y * ssize + x]
    for y in range(ssize):
        for x in range(ssize):
            if (x < 2 or y < 2 or x >= ssize - 2 or y >= ssize - 2) and G(x, y)[0] != SOLID:
                errors.append(f"borda nao solida em {x},{y}")
    used = {v for c in grid for v in c[3:]}
    if max(used) >= nslots:
        errors.append(f"slot de textura {max(used)} sem 'texture' no cfg ({nslots} slots)")
    # simetria de rotacao de 180 graus (tipo, chao e teto)
    for y in range(ssize):
        for x in range(ssize):
            if G(x, y)[:3] != G(R - x, R - y)[:3]:
                errors.append(f"geometria assimetrica em {x},{y}")
                break

    open_ = lambda c: c[0] != SOLID and c[2] - c[1] >= PLAYERHEIGHT

    # frisos (celulas abertas baixas): cada um encosta em exatamente um ambiente, e frisos
    # vizinhos olham para o mesmo lado; assim nenhum friso vira uma fresta atraves da parede
    facing = {}
    for y in range(1, ssize - 1):
        for x in range(1, ssize - 1):
            c = G(x, y)
            if c[0] == SOLID or c[2] - c[1] != 1:
                continue
            outs = [(dx, dy) for dx, dy in DIRS if open_(G(x + dx, y + dy))]
            if len(outs) != 1:
                errors.append(f"friso em {x},{y} encosta em {len(outs)} ambientes")
            facing[(x, y)] = outs[0] if outs else None
    for (x, y), f in facing.items():
        for dx, dy in DIRS:
            g = facing.get((x + dx, y + dy), f)
            if g != f:
                errors.append(f"frisos com direcoes diferentes em {x},{y}")

    # acesso: a partir dos spawns de cada time, andando (degrau de ate 1 cubo, que o jogo
    # sobe sozinho, sem contar pulos) ou nadando ate a borda, todos os spawns, itens e bandeiras precisam ser alcancaveis
    # caixas de colisao dos modelos (armarios, palmeiras): bloqueiam a passagem e nao podem
    # cobrir spawns, itens ou bandeiras (raio do jogador ~1.1 cubo)
    boxes = []
    for e in entities:
        if e[4] == MAPMODEL and e[5] < len(MAPMODELS) and MAPMODELS[e[5]][2] > 0:
            boxes.append((e[0], e[1], MAPMODELS[e[5]][1], e[2], MAPMODELS[e[5]][2]))
    blocked = set()
    for bx, by, rad, bz, bh in boxes:
        if bh < PLAYERHEIGHT:
            continue
        for cy in range(int(by - rad - 3), int(by + rad + 3)):
            for cx in range(int(bx - rad - 3), int(bx + rad + 3)):
                if abs(cx + 0.5 - bx) < rad + 1.1 and abs(cy + 0.5 - by) < rad + 1.1:
                    blocked.add((cx, cy))
    for e in entities:
        if e[4] in (PLAYERSTART, CTF_FLAG) or I_CLIPS <= e[4] <= I_AKIMBO:
            for bx, by, rad, bz, bh in boxes:
                if abs(e[0] - bx) < rad + 1.2 and abs(e[1] - by) < rad + 1.2 and bz <= G(e[0], e[1])[1] + 2:
                    errors.append(f"entidade {e[4]} em {e[0]},{e[1]} dentro da colisao de um modelo")

    def step_ok(p, q):
        a, b = G(*p), G(*q)
        if q in blocked or not open_(b):
            return False
        up = b[1] - a[1]
        lim = (wl + 1 - a[1]) if a[1] < wl else 1     # na agua da para subir nadando ate a borda
        return up <= max(lim, 1) and min(a[2], b[2]) - max(a[1], b[1]) >= PLAYERHEIGHT

    def walk(start):
        """Passos de 1 celula, mas o jogador (~2.2 cubos de largura) so passa se a faixa
        vizinha, de um dos lados, tambem estiver livre: passagens de 1 cubo nao contam."""
        reach, q = {start}, deque([start])
        while q:
            cx, cy = q.popleft()
            for dx, dy in DIRS:
                nb = (cx + dx, cy + dy)
                if nb in reach or not step_ok((cx, cy), nb):
                    continue
                if not any(step_ok((cx, cy), (cx + sx, cy + sy)) and step_ok(nb, (nb[0] + sx, nb[1] + sy))
                           for sx, sy in ((dy, dx), (-dy, -dx))):
                    continue
                reach.add(nb)
                q.append(nb)
        return reach

    # cada porta (celulas abertas com verga baixa: teto <= 8, chao 0) precisa ter, dos dois
    # lados, acesso ao resto do ambiente sem passar por outra porta: nada de bancos ou
    # armarios fechando a frente de uma porta num bolsao
    doorcells = {(x, y) for y in range(ssize) for x in range(ssize)
                 if open_(G(x, y)) and G(x, y)[2] <= 8 and G(x, y)[1] == 0}
    comps, seen = [], set()
    for d in sorted(doorcells):
        if d in seen:
            continue
        comp, q = {d}, deque([d])
        seen.add(d)
        while q:
            cx, cy = q.popleft()
            for dx, dy in DIRS:
                nb = (cx + dx, cy + dy)
                if nb in doorcells and nb not in seen:
                    seen.add(nb)
                    comp.add(nb)
                    q.append(nb)
        comps.append(comp)

    def region(start, wall):
        reach, q = {start}, deque([start])
        while q and len(reach) < 60:
            cx, cy = q.popleft()
            for dx, dy in DIRS:
                nb = (cx + dx, cy + dy)
                if nb in reach or nb in wall or not step_ok((cx, cy), nb):
                    continue
                if not any(step_ok((cx, cy), (cx + sx, cy + sy)) and step_ok(nb, (nb[0] + sx, nb[1] + sy))
                           for sx, sy in ((dy, dx), (-dy, -dx))):
                    continue
                reach.add(nb)
                q.append(nb)
        return reach

    for comp in comps:
        sides = {(cx + dx, cy + dy) for cx, cy in comp for dx, dy in DIRS} - doorcells
        sides = {c for c in sides if open_(G(*c)) and c not in blocked}
        for c in sides:
            if len(region(c, doorcells)) < 60:
                errors.append(f"porta perto de {min(comp)} sem acesso livre pelo lado {c}")
                break

    spawns, flagpos = Counter(), {}
    for e in entities:
        x, y, z, a1, ty, a2 = e[:6]
        if not (X0 <= x < X1 and Y0 <= y < Y1):
            errors.append(f"entidade {ty} fora da area util em {x},{y}")
            continue
        if ty in (PLAYERSTART, CTF_FLAG) or I_CLIPS <= ty <= I_AKIMBO:
            # o ponto fica na quina de 4 celulas: todas abertas e na mesma altura
            around = [G(x - i, y - j) for i in (0, 1) for j in (0, 1)]
            if not all(open_(c) for c in around) or len({c[1] for c in around}) != 1:
                errors.append(f"entidade {ty} em {x},{y} sem espaco para o jogador")
        if ty == PLAYERSTART:
            spawns[a2] += 1
        if ty == CTF_FLAG:
            if a2 in flagpos:
                errors.append("bandeira duplicada")
            flagpos[a2] = (x, y)
    if spawns[TEAM_CLA] != 8 or spawns[TEAM_RVSF] != 8:
        errors.append(f"esperado 8 spawns por time: {dict(spawns)}")
    if spawns[TEAM_FFA] < 5:
        errors.append("menos de 5 spawns FFA")
    if set(flagpos) != {TEAM_CLA, TEAM_RVSF}:
        errors.append("precisa de exatamente uma bandeira CLA e uma RVSF")
    elif math.dist(flagpos[0], flagpos[1]) < 24:
        errors.append("bandeiras muito proximas")
    for team in (TEAM_CLA, TEAM_RVSF):
        st = next((e[0], e[1]) for e in entities if e[4] == PLAYERSTART and e[5] == team)
        reach = walk(st)
        for e in entities:
            if (e[4] in (PLAYERSTART, CTF_FLAG) or I_CLIPS <= e[4] <= I_AKIMBO) and (e[0], e[1]) not in reach:
                errors.append(f"time {team} nao alcanca entidade {e[4]} em {e[0]},{e[1]}")
    rot = lambda pts: sorted((t, RP - x, RP - y) for t, x, y in pts)
    items = sorted((e[4], e[0], e[1]) for e in entities if I_CLIPS <= e[4] <= I_AKIMBO)
    if items != rot(items):
        errors.append("itens nao simetricos")
    cla = sorted((0, e[0], e[1]) for e in entities if e[4] == PLAYERSTART and e[5] == TEAM_CLA)
    rvsf = sorted((0, e[0], e[1]) for e in entities if e[4] == PLAYERSTART and e[5] == TEAM_RVSF)
    if rot(cla) != rvsf:
        errors.append("spawns CLA/RVSF nao simetricos")
    names = {LIGHT: "luzes", PLAYERSTART: "spawns", I_CLIPS: "pentes", I_AMMO: "municao", I_GRENADE: "granadas",
             I_HEALTH: "vida", I_HELMET: "capacete", I_ARMOUR: "colete", I_AKIMBO: "akimbo", MAPMODEL: "modelos",
             CTF_FLAG: "bandeiras", SOUND: "sons"}
    stats = Counter(e[4] for e in entities)
    water = sum(1 for c in grid if c[0] != SOLID and c[1] < wl)
    grooves = sum(1 for c in grid if c[0] != SOLID and c[2] - c[1] == 1)
    print(f"{os.path.relpath(path, ROOT)}: \"{title.rstrip(bytes(1)).decode()}\"")
    print(f"  versao {version}, {ssize}x{ssize} cubos, {numents} entidades, ambiente 0x{ambient:06X}, "
          f"agua em {wl} cor {tuple(watercolor)}, {water} celulas com agua, {grooves} celulas de friso")
    print("  " + ", ".join(f"{names.get(k, k)}={v}" for k, v in sorted(stats.items())))
    print(f"  spawns CLA={spawns[TEAM_CLA]} RVSF={spawns[TEAM_RVSF]} FFA={spawns[TEAM_FFA]}; bandeiras {flagpos}"
          f" ({math.dist(flagpos.get(0, (0, 0)), flagpos.get(1, (0, 0))):.0f} cubos)")
    return errors


# ================================================================ main
def main():
    mapdir = os.path.join(ROOT, "packages", "maps")
    cgz = os.path.join(mapdir, MAPNAME + ".cgz")
    cfg = os.path.join(mapdir, MAPNAME + ".cfg")
    if "--check" not in sys.argv:
        build_geometry()
        build_entities()
        write_cgz(cgz)
        write_cfg(cfg)
    nslots, errors = validate_cfg(cfg)
    errors += read_and_validate(cgz, nslots)
    if errors:
        print("ERROS:")
        for e in errors[:50]:
            print("  -", e)
        sys.exit(1)
    print("OK: estrutura binaria, texturas, modelos, simetria, acesso e regras de CTF validados")


if __name__ == "__main__":
    main()
