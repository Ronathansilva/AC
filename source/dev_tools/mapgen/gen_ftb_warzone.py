#!/usr/bin/env python3
"""
Gerador do mapa ftb_warzone (AssaultCube, formato .cgz versao 10).

"Frente de inverno": um vale nevado entre dois complexos de bunkers de concreto. Mapa de CTF 8v8
do clan Furia Tatica Brasil (FTB), com simetria de espelho leste-oeste (CLA/vermelho a oeste,
RVSF/azul a leste) e o esquema BASE | MEIO | BASE, sem sala atras da base.

  - Base (cada time): sala da bandeira em bunker de concreto com 3 entradas (leste para o patio,
    norte para o alojamento, sul para a garagem), patio fortificado a ceu aberto com muro de
    protecao diante da porta e muralha frontal com 3 portoes.
  - Rota norte: linha de trincheira rebaixada (-5) em zigue-zague, com degraus de tiro/saidas
    para a borda (nivel 0), que corre ao lado de uma faixa de ruinas de casas sem telhado.
  - Rota central: terra de ninguem com o posto de comando destruido no centro exato do mapa,
    uma plataforma de concreto a +6 com escadas iguais pelo norte e pelo sul, cobertura de
    casamatas, blocos antitanque e sacos de areia.
  - Rota sul: rua de deposito (asfalto com neve) com nichos de ruinas, que no meio do mapa passa
    por dentro de um galpao coberto (deposito) cheio de caixas.
  - Ligacoes: as ruinas do norte (casa e beco) e o galpao/beco do sul ligam as laterais ao meio.

Uso:  python3 gen_ftb_warzone.py                gera em OUTDIR e valida
      python3 gen_ftb_warzone.py --check        so valida os arquivos existentes em OUTDIR
      python3 gen_ftb_warzone.py --out DIR      grava/valida em outro diretorio
Variaveis de ambiente: FTB_OUTDIR (diretorio de saida), AC_ROOT (raiz do repositorio, para achar
texturas, modelos e sons em packages/). Somente biblioteca padrao do Python 3.
O formato esta descrito em source/dev_tools/mapgen/gen_ftb_snow.py.
"""

import gzip
import io
import math
import os
import re
import struct
import sys
from collections import Counter, deque

ROOT = os.environ.get("AC_ROOT", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
OUTDIR = os.environ.get("FTB_OUTDIR", os.path.join(ROOT, "packages", "maps"))
MAPNAME = "ftb_warzone"
MAPTITLE = "FTB Warzone - Clan Furia Tatica Brasil (CTF 8v8)"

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
TAGPLCLIP = 0x80                 # tag de celula: coluna solida so para jogadores (balas e granadas passam)
TAGCLIP = 0x40                   # [r8] coluna solida para jogadores, granadas e bandeira (so as balas passam)
TAGANY = TAGPLCLIP | TAGCLIP
PLAYERHEIGHT = 5                 # espaco livre minimo para o jogador (olhos a 4.5 cubos)
STEP = 1                         # degrau que o jogo sobe sozinho (limite real ~1.26)
EYE = 4.5

# ---------------------------------------------------------------- dimensoes
SFACTOR = 8                      # grade de 256 x 256 cubos
SSIZE = 1 << SFACTOR
X0, X1 = 40, 216                 # area util (o resto e solido): 176 x 144
Y0, Y1 = 56, 200
R = 255                          # espelho leste-oeste: celula (x,y) -> (255-x, y)
RP = 256                         #                      ponto (entidade) -> (256-x, y)
MIDX = 128                       # linha do meio (entre as celulas 127 e 128)
SKYCEIL = 20                     # teto de todas as celulas a ceu aberto (constante: sem degraus no ceu)
DOORH = 9                        # altura livre das portas (verga)
WATER = -20                      # sem agua: nivel abaixo de todo piso

# =====================================================================================
# IDENTIDADE VISUAL "Frente de Inverno" (definida pelo diretor de arte). O resto do gerador so
# usa os NOMES de texturas, temas, materiais e papeis de modelos.
# =====================================================================================
SKYBOX = "steini/steini2"        # ceu nublado sobre colinas nevadas (o mesmo de ac_snow e ac_werk)
FOG, FOGCOLOUR, SHADOWYAW = 300, "0x7C88AA", 180   # neblina na cor do horizonte do steini2
AMBIENT = (80, 84, 96)           # cinza-azulado frio (0x505460)

TEXTURES = [  # (nome, caminho em packages/textures) -- a ordem define os slots do .cfg
    ("SKY",         "kurt/klite1.jpg"),                           # 0: slot reservado ao ceu
    ("LIQUID",      "toca/ice1.jpg"),                             # 1: slot reservado a agua (nao usada)
    ("SNOW",        "noctua/ground/snowy02.jpg"),                 # 2: neve lisa dos patios
    ("SNOW_TRACK",  "noctua/ground/snowy04.jpg"),                 # 3: neve pisada com cascalho
    ("FROST",       "toca/frozenground2.jpg"),                    # 4: neve sobre topos de cobertura
    ("ROAD",        "noctua/ground/asph01.jpg"),                  # 5: asfalto da rua
    ("MUD",         "craig_fortune/terrain/Mud_thick.jpg"),       # 6: lama congelada da trincheira
    ("RUBBLE",      "craig_fortune/terrain/rubble.jpg"),          # 7: entulho no chao das ruinas
    ("FLOOR_CONC",  "noctua/stone/stone16.jpg"),                  # 8: piso de concreto dos bunkers
    ("FLOOR_DEPOT", "noctua/ground/asph03.jpg"),                  # 9: piso oleoso do deposito
    ("CONC",        "noctua/wall/conc02.jpg"),                    # 10: concreto claro
    ("CONC_STAIN",  "noctua/wall/conc05.jpg"),                    # 11: concreto manchado
    ("CONC_DARK",   "makke/concrete.jpg"),                        # 12: concreto escuro
    ("FORMWORK",    "arcitool/sichtbeton1.jpg"),                  # 13: teto de concreto aparente
    ("CINDER",      "arcitool/rohbaubims.jpg"),                   # 14: bloco de cimento
    ("BRICK",       "noctua/wall/brick02.jpg"),                   # 15: tijolo cinza sujo (ruinas)
    ("BRICK_BASE",  "noctua/wall/wall01.jpg"),                    # 16: tijolo escuro desgastado
    ("PLANKS_OLD",  "nieb/planksold0002.jpg"),                    # 17: tabuas da trincheira
    ("PLANK_TRIM",  "noctua/wood/planks02_trim.jpg"),             # 18: viga de tabua
    ("BURLAP",      "noctua/textile/burlap01.jpg"),               # 19: sacos de areia
    ("CRATE",       "craig_fortune/crates/light_weathered.jpg"),  # 20: caixas militares
    ("CORRUGATED",  "zastrow/metal_siding_kinks.jpg"),            # 21: chapa ondulada do deposito
    ("ROOF",        "golgotha/hhroofgray.jpg"),                   # 22: telhado ondulado
    ("STEEL",       "noctua/metal/iron02.jpg"),                   # 23: aco com ferrugem
    ("ROCK",        "makke/rock.jpg"),                            # 24: rocha do limite do mapa
    ("TEAM_RED",    "nieb/metalcontainers0099.jpg"),              # 25: aco vermelho (CLA, oeste)
    ("TEAM_BLUE",   "lemog/027metal.jpg"),                        # 26: aco azul-acinzentado (RVSF, leste)
]
T = {name: i for i, (name, _) in enumerate(TEXTURES)}
REVET = T["PLANKS_OLD"]          # revestimento da borda acima da trincheira


class Theme:
    """Acabamento de um ambiente: piso, parede (wtex), parede de cima (utex, face do degrau do
    teto), forro e altura livre (None = ceu aberto, teto em SKYCEIL)."""

    def __init__(self, name, floor, wall, upper, ctex, height):
        self.name, self.floor, self.wall, self.upper, self.ctex, self.height = name, floor, wall, upper, ctex, height

    @property
    def sky(self):
        return self.height is None


THEMES = {
    "bunker":      Theme("bunker", T["FLOOR_CONC"], T["CONC_STAIN"], T["CONC"], T["FORMWORK"], 14),
    "bunker_hall": Theme("bunker_hall", T["FLOOR_CONC"], T["CONC_STAIN"], T["CINDER"], T["ROOF"], 16),
    "yard":        Theme("yard", T["SNOW"], T["CONC_STAIN"], T["CONC"], T["SKY"], None),
    "road":        Theme("road", T["ROAD"], T["CONC_STAIN"], T["CONC"], T["SKY"], None),
    "trench":      Theme("trench", T["MUD"], T["PLANKS_OLD"], T["PLANKS_OLD"], T["SKY"], None),
    "ruin":        Theme("ruin", T["RUBBLE"], T["BRICK"], T["BRICK"], T["SKY"], None),
    "depot":       Theme("depot", T["FLOOR_DEPOT"], T["CORRUGATED"], T["CORRUGATED"], T["ROOF"], 13),
    "cliff":       Theme("cliff", T["SNOW_TRACK"], T["ROCK"], T["ROCK"], T["SKY"], None),
}
INTERIOR = ("bunker", "bunker_hall", "depot")
BASE_X = 70                      # x < 70 (e o espelho) e o complexo de bunkers de cada base

MATERIALS = {  # material de bloco de cobertura: (lateral, topo)
    "sandbag":        (T["BURLAP"], T["FROST"]),
    "concrete_block": (T["CONC_STAIN"], T["FLOOR_CONC"]),
    "crate":          (T["CRATE"], T["CRATE"]),
    "rubble":         (T["BRICK_BASE"], T["RUBBLE"]),
}

MAPMODELS = [  # (papel, rad, h, zoff, escala, caminho em packages/models/mapmodels); escala "0" = 1.0
    ("hedgehog",        1, 3, 0, 0, "cleaner/anti_tank"),
    ("dragon_tooth",    1, 3, 0, 0, "cleaner/at_blocks/at_block_up"),
    ("razorwire",       2, 3, 0, 0, "toca/razorwire"),
    ("barrel",          1, 3, 0, 0, "makke/barrel"),
    ("barrel_fallen",   1, 2, 0, 0, "makke/barrel_fallen"),
    ("oil_drum",        1, 3, 0, 0, "cleaner/oil_drums/up"),
    ("pallet",          3, 1, 0, 0, "makke/pallet"),
    ("tyre",            2, 1, 0, 0, "toca/tyre"),
    ("roadblock",       1, 3, 0, 0, "makke/roadblock"),
    ("radar_console",   2, 8, 0, 0, "toca/radarconsole"),
    ("antenna",         0, 31, 0, 0, "toca/antenna"),
    ("lamp_wall",       0, 0, 0, 0, "makke/wall_spotlight"),
    ("street_light",    0, 12, 0, 0, "makke/street_light"),
    ("camo_net",        0, 0, 0, 0, "makke/sail_snow"),
    ("pine",            0, 18, 0, 0, "toca/pine"),
    ("sign_restricted", 0, 0, 0, 0, "toca/signs/restricted"),
    ("sign_explosives", 0, 0, 0, 0, "toca/signs/explosives"),
]
M = {m[0]: i for i, m in enumerate(MAPMODELS)}
SOUNDS = ["ambience/wind.ogg", "ambience/t_radio_comms.ogg", "ambience/t_generator.ogg", "ambience/t_crow.ogg"]
SND = {"wind": 0, "radio": 1, "generator": 2, "crow": 3}
TEAM_LIGHT = {"cla": (130, 70, 60), "rvsf": (65, 85, 140)}   # mesma luminancia (~86), sem tingir a neve
# =====================================================================================


# ================================================================ geometria
class Sqr:
    __slots__ = ("type", "floor", "ceil", "wtex", "ftex", "ctex", "vdelta", "utex", "tag")

    def __init__(self):
        self.type, self.floor, self.ceil = SOLID, 0, SKYCEIL
        self.wtex = self.utex = T["ROCK"]
        self.ftex, self.ctex = T["SNOW"], T["SKY"]
        self.vdelta = self.tag = 0

    def key(self):
        return tuple(getattr(self, k) for k in self.__slots__)


world = [Sqr() for _ in range(SSIZE * SSIZE)]
room = [None] * (SSIZE * SSIZE)      # tema de cada celula aberta (so para o gerador e a planta)
mat = [None] * (SSIZE * SSIZE)       # material de paredes solidas e blocos elevados
kind = [None] * (SSIZE * SSIZE)      # 'door', 'stair', 'cover' (so para o gerador e a planta)


def S(x, y):
    return world[y * SSIZE + x]


def rects(x0, y0, x1, y1):
    """Retangulo [x0,x1)x[y0,y1) e sua copia espelhada leste-oeste (uma so se coincidirem)."""
    a = (x0, y0, x1, y1)
    b = (R + 1 - x1, y0, R + 1 - x0, y1)
    return [a] if a == b else [a, b]


def cells(x0, y0, x1, y1):
    for rx0, ry0, rx1, ry1 in rects(x0, y0, x1, y1):
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                yield x, y


def area(x0, y0, x1, y1, theme, floor=0, height=None):
    """Abre um ambiente (e o seu gemeo espelhado) com o acabamento do tema."""
    th = THEMES[theme]
    for x, y in cells(x0, y0, x1, y1):
        s = S(x, y)
        s.type, s.floor, s.tag = SPACE, floor, 0
        if th.sky:
            s.ceil = SKYCEIL
        else:
            s.ceil = floor + (th.height if height is None else height)
        s.ftex, s.ctex, s.wtex, s.utex = th.floor, th.ctex, th.wall, th.upper
        i = y * SSIZE + x
        room[i], mat[i], kind[i] = theme, None, None


def door(x0, y0, x1, y1, theme, floor=0):
    """Passagem com verga (DOORH de altura livre) atraves de uma parede."""
    area(x0, y0, x1, y1, theme, floor, DOORH)
    for x, y in cells(x0, y0, x1, y1):
        kind[y * SSIZE + x] = "door"


def gate(x0, y0, x1, y1, theme="yard", floor=0):
    """Portao sem verga (ceu aberto) atraves de uma muralha."""
    area(x0, y0, x1, y1, theme, floor)


# Altura (absoluta) do topo de um bloco de cobertura total a ceu aberto: acima dos olhos (4.5),
# mas sem virar um monolito ate o ceu. None = terra (travessa da trincheira / monte).
BLOCK_TOP = {"concrete_block": 6, "crate": 7, "rubble": 8, None: 6}
BLOCK_TOP_SUNK = 5               # travessa de terra dentro da trincheira (-5): topo a +5 (acima dos olhos de quem esta na borda)


def wall(x0, y0, x1, y1, material):
    """Parede/bloco de cobertura total com o material dado. Em ambiente coberto (ou fora de
    qualquer ambiente) e uma coluna solida; a ceu aberto vira um bloco alto (BLOCK_TOP), para a
    cobertura nao virar uma torre ate o ceu."""
    for x, y in cells(x0, y0, x1, y1):
        s = S(x, y)
        i = y * SSIZE + x
        if s.type != SOLID and s.ceil == SKYCEIL and material in BLOCK_TOP:
            top = BLOCK_TOP_SUNK if s.floor < 0 else BLOCK_TOP[material] + max(s.floor, 0)
            assert top > s.floor + 2, (x, y)
            s.floor = top
            side, tp = MATERIALS.get(material, (THEMES[room[i]].wall, T["FROST"]))
            s.wtex, s.ftex = side, tp
            mat[i], kind[i] = material, "cover"
            s.tag = TAGPLCLIP          # ninguem sobe no topo (nem a bandeira cai la)
            continue
        s.type = SOLID
        room[i], mat[i], kind[i] = None, material, None


def raise_(x0, y0, x1, y1, h, material):
    """Bloco elevado h cubos acima do piso atual (saco de areia, caixa, plataforma)."""
    for x, y in cells(x0, y0, x1, y1):
        s = S(x, y)
        assert s.type == SPACE, (x, y)
        s.floor += h
        assert s.ceil - s.floor >= PLAYERHEIGHT, (x, y)
        side, top = MATERIALS[material]
        s.wtex, s.ftex = side, top
        i = y * SSIZE + x
        mat[i], kind[i] = material, "cover"


def stairs(x0, y0, x1, y1, f0, f1, axis):
    """Escada de degraus de 1 cubo: as fileiras ao longo de 'axis' vao do piso f0 ao f1."""
    n = (x1 - x0) if axis == "x" else (y1 - y0)
    assert n == abs(f1 - f0) + 1, (x0, y0, x1, y1, f0, f1)
    d = 1 if f1 > f0 else -1
    for rx0, ry0, rx1, ry1 in rects(x0, y0, x1, y1):
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                s = S(x, y)
                assert s.type == SPACE, (x, y)
                k = (x - rx0 if (rx0, rx1) == (x0, x1) else rx1 - 1 - x) if axis == "x" else y - ry0
                s.floor = f0 + d * k
                assert s.ceil - s.floor >= PLAYERHEIGHT, (x, y)
                kind[y * SSIZE + x] = "stair"


DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))


def finish_walls():
    """Texturas das faces. Parede solida: material proprio ou, sem material, a parede do ambiente
    vizinho mais 'construido' (interior > ruina > trincheira > rocha do limite). Degrau de piso:
    a face e a wtex da celula mais alta; a borda acima da trincheira recebe o revestimento."""
    prio = {"bunker": 5, "bunker_hall": 5, "depot": 5, "ruin": 3, "trench": 2, "road": 1, "yard": 1}
    for y in range(1, SSIZE - 1):
        for x in range(1, SSIZE - 1):
            s = S(x, y)
            i = y * SSIZE + x
            if s.type == SOLID:
                ths = [room[(y + dy) * SSIZE + x + dx] for dx, dy in DIRS if S(x + dx, y + dy).type != SOLID]
                if not ths and mat[i] is None:
                    continue
                m = mat[i]
                if m in MATERIALS:
                    s.wtex = MATERIALS[m][0]
                elif m in THEMES:
                    s.wtex = THEMES[m].wall
                else:
                    best = max(ths, key=lambda t: prio.get(t, 0))
                    s.wtex = THEMES[best].wall if prio.get(best, 0) >= 2 else T["ROCK"]
                continue
            if mat[i] in MATERIALS:
                continue
            lower = [room[(y + dy) * SSIZE + x + dx] for dx, dy in DIRS
                     if S(x + dx, y + dy).type != SOLID and S(x + dx, y + dy).floor < s.floor]
            if "trench" in lower and room[i] != "trench":
                s.wtex = REVET
    # identidade dos times: os batentes das portas dos bunkers da base (paredes solidas ao lado
    # das portas) sao de aco pintado, vermelho no lado CLA e azul no lado RVSF
    for y in range(1, SSIZE - 1):
        for x in range(1, SSIZE - 1):
            if S(x, y).type != SOLID or not (x < BASE_X or x > R - BASE_X):
                continue
            if any(kind[(y + dy) * SSIZE + x + dx] == "door" for dx, dy in DIRS):
                S(x, y).wtex = T["TEAM_RED"] if x < SSIZE // 2 else T["TEAM_BLUE"]


# Terreno: o enchimento solido entre as rotas (sem material, fora das construcoes) vira encosta
# de neve a ceu aberto, com relevo suave (celulas FHF: cada vertice tem a sua altura via vdelta).
# A encosta nasce na altura do chao vizinho e sobe TERRAIN_SLOPE cubos por cubo ate TERRAIN_TOP.
# TAGPLCLIP: ninguem entra na encosta (e uma parede invisivel so para jogadores), entao as rotas
# continuam as mesmas; o validador confere que as visadas aprovadas nao mudam.
TERRAIN_TOP = 19
TERRAIN_SLOPE = 3                # encosta: sobe 3 cubos por cubo
TERRAIN_LATERAL = 1.5            # ao longo da encosta a altura varia no maximo 1.5 por cubo (sem dentes)
STEEP_H = 14                     # barranco ingreme onde a encosta suave abriria uma visada nova
STEEP_CLOSE = 8                  # [r8] raio (cubos) para unir trechos ingremes vizinhos
TRENCH_LIP = 5                   # a encosta comeca 5 acima da borda da vala (parede de tabuas de 10)
EDGE_LIP = 5                     # a encosta comeca com um barranco da altura do jogador: sem "rampa" que
#                                  parece subivel e esbarra numa parede invisivel


STEEP_LOG = []


def open_terrain():
    INF = 999
    n = SSIZE * SSIZE
    dist, base = [INF] * n, [0] * n
    frontier = []
    for y in range(SSIZE):
        for x in range(SSIZE):
            j = y * SSIZE + x            # [r8] interiores e portas nao contam: a encosta sobe ate o telhado
            if S(x, y).type != SOLID and room[j] not in INTERIOR and kind[j] != "door":
                dist[j], base[j] = 0, S(x, y).floor
                frontier.append((x, y))
    d = 0
    while frontier:                     # distancia de Chebyshev (e o piso) da celula aberta mais proxima
        d += 1
        nxt = []
        for x, y in frontier:
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    u, v = x + dx, y + dy
                    if not (0 <= u < SSIZE and 0 <= v < SSIZE):
                        continue
                    j = v * SSIZE + u
                    if dist[j] == INF:
                        dist[j], base[j] = d, base[y * SSIZE + x]
                        nxt.append((u, v))
                    elif dist[j] == d:
                        base[j] = max(base[j], base[y * SSIZE + x])
        frontier = nxt

    def near_building(x, y):
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                j = (y + dy) * SSIZE + x + dx
                if room[j] in INTERIOR or kind[j] == "door":
                    return True
        return False

    terr = set()
    for y in range(Y0, Y1):
        for x in range(X0, X1):
            i = y * SSIZE + x
            if S(x, y).type == SOLID and mat[i] is None and not near_building(x, y):
                terr.add((x, y))

    def vheight(vx, vy):
        """Altura do vertice (vx,vy), canto comum das celulas (vx-1..vx, vy-1..vy)."""
        touch = [(vx - 1 + a, vy - 1 + b) for a in (0, 1) for b in (0, 1)]
        dv = min(dist[cy * SSIZE + cx] for cx, cy in touch)
        bs = max(base[cy * SSIZE + cx] for cx, cy in touch if dist[cy * SSIZE + cx] == dv)
        if dv == 0:
            fl = [S(cx, cy).floor for cx, cy in touch if S(cx, cy).type != SOLID and (cx, cy) not in terr]
            if min(fl) < 0:
                return TRENCH_LIP           # a vala tem parede vertical de tabuas ate a borda da encosta
            return max(fl) + EDGE_LIP       # degrau visivel na beira: ninguem acha que da para subir
        if bs < 0:
            bs = TRENCH_LIP - EDGE_LIP
        return min(TERRAIN_TOP, bs + EDGE_LIP + TERRAIN_SLOPE * dv)   # [r8] sem ruido por vertice (fazia dentes)

    def vdist(vx, vy):
        return min(dist[(vy - 1 + b) * SSIZE + vx - 1 + a] for a in (0, 1) for b in (0, 1))

    def vheight_dv0(v):
        return vdist(*v) == 0

    verts = {}
    for x, y in terr:
        for vx, vy in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)):
            if (vx, vy) not in verts:
                verts[(vx, vy)] = vheight(vx, vy)

    # As encostas nao podem abrir visadas novas: compara cada raio (olhos, a cada 3 cubos, 32
    # direcoes) com o mapa de enchimento solido aprovado; onde um raio passa a ir mais longe, as
    # celulas de encosta que ele cruzou viram barranco ingreme (cantos a STEEP_H) e repete.
    def cast(floor_at, x, y, a, z):
        dx, dy = math.cos(a) * 0.5, math.sin(a) * 0.5
        px, py, n, path, last = x + 0.5, y + 0.5, 0, [], 0
        while True:
            px += dx
            py += dy
            cx, cy = int(px), int(py)
            c = S(cx, cy)
            f = floor_at(cx, cy, px, py)
            if f is None or f > z - 0.3 or c.ceil < z:
                return last * 0.5, path
            if (cx, cy) in terr:
                path.append((cx, cy))
            else:
                last = n + 1            # so conta ate onde ainda se ve chao de jogador (nao encosta)
            n += 1

    def old_floor(cx, cy, px, py):
        return None if S(cx, cy).type == SOLID or (cx, cy) in terr else S(cx, cy).floor

    def new_floor(cx, cy, px, py):
        if (cx, cy) in terr:
            fx, fy = px - cx, py - cy
            h = lambda u, v: verts[(cx + u, cy + v)]
            return (h(0, 0) * (1 - fx) + h(1, 0) * fx) * (1 - fy) + (h(0, 1) * (1 - fx) + h(1, 1) * fx) * fy
        return None if S(cx, cy).type == SOLID else S(cx, cy).floor

    origins = [(x, y) for y in range(Y0, Y1, 3) for x in range(X0, X1, 3)
               if S(x, y).type != SOLID and not S(x, y).tag & TAGANY and (x, y) not in terr
               and S(x, y).ceil - S(x, y).floor >= PLAYERHEIGHT]
    dirs = [2 * math.pi * k / 32 for k in range(32)]
    base_len = {(o, k): cast(old_floor, o[0], o[1], a, S(*o).floor + EYE)[0]
                for o in origins for k, a in enumerate(dirs)}
    steep_all = set()
    for _ in range(8):
        steep = set()
        for o in origins:
            z = S(*o).floor + EYE
            for k, a in enumerate(dirs):
                ln, path = cast(new_floor, o[0], o[1], a, z)
                if ln > base_len[(o, k)] + 1:
                    steep.update(path)
        if not steep:
            break
        STEEP_LOG.append(len(steep))
        steep_all.update(steep)
        for x, y in steep:
            for vx, vy in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)):
                for v in ((vx, vy), (RP - vx, vy)):          # o espelho tambem (simetria exata)
                    verts[v] = max(verts[v], STEEP_H)
    else:
        raise SystemExit("encostas: visadas novas nao resolvidas")
    # [r8] fecha os entalhes em V entre trechos ingremes vizinhos (ate STEEP_CLOSE cubos), inclusive a
    # beira: a crista fica reta em vez de serrilhada. So sobe vertices: nenhuma visada nova.
    sv = {v for (x, y) in steep_all for v in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1))}
    sv |= {(RP - vx, vy) for vx, vy in sv}
    for vx, vy in list(verts):
        if verts[(vx, vy)] < STEEP_H and any((vx + a, vy + b) in sv for a in range(-STEEP_CLOSE, STEEP_CLOSE + 1)
                                             for b in range(-STEEP_CLOSE, STEEP_CLOSE + 1)):
            verts[(vx, vy)] = STEEP_H
    # suaviza: nenhum vertice fica mais de TERRAIN_SLOPE abaixo de um vizinho (os barrancos viram
    # morros, sem dentes soltos); ao longo da encosta a altura muda no maximo TERRAIN_LATERAL por cubo.
    # So sobe vertices, entao nenhuma visada nova aparece.
    fixed = set()                       # a beira tambem sobe aos poucos ao lado de um barranco
    changed = True
    while changed:
        changed = False
        for (vx, vy), h in verts.items():
            if (vx, vy) in fixed:
                continue
            dv = vdist(vx, vy)
            m = max(verts[(vx + a, vy + b)] - (TERRAIN_LATERAL if vdist(vx + a, vy + b) == dv else TERRAIN_SLOPE)
                    for a in (-1, 0, 1) for b in (-1, 0, 1) if (vx + a, vy + b) in verts)
            m = min(TERRAIN_TOP, math.ceil(m * 4) / 4)
            if m > h:
                verts[(vx, vy)] = m
                changed = True
    for x, y in terr:
        s = S(x, y)
        edge = dist[y * SSIZE + x] == 1
        wt = s.wtex if edge and s.wtex != T["ROCK"] else T["ROCK"]
        s.type, s.floor, s.ceil, s.tag = FHF, TERRAIN_TOP, SKYCEIL, TAGCLIP   # [r8] granadas tambem nao atravessam
        s.ftex, s.ctex, s.wtex, s.utex = T["SNOW"], T["SKY"], wt, T["ROCK"]
        i = y * SSIZE + x
        room[i], mat[i], kind[i] = "cliff", None, "terrain"
    # vdelta mora na celula cujo canto superior esquerdo e o vertice
    for (vx, vy), h in verts.items():
        S(vx, vy).vdelta = round((TERRAIN_TOP - h) * 4)
        assert 0 <= S(vx, vy).vdelta <= 255, (vx, vy, h)


# Paredes de construcao (em volta dos bunkers e galpoes) e as muralhas de concreto deixam de subir
# ate o ceu: viram a borda do telhado / o topo da muralha, um cubo acima do forro do ambiente
# vizinho (minimo ROOF_MIN, acima dos olhos de quem esta no parapeito da plataforma, 12.5).
ROOF_MIN = 14


def roofs():
    for y in range(Y0, Y1):
        for x in range(X0, X1):
            s = S(x, y)
            i = y * SSIZE + x
            if s.type != SOLID or not (mat[i] is None or mat[i] == "bunker"):
                continue
            ceils = [S(x + dx, y + dy).ceil for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                     if S(x + dx, y + dy).type != SOLID and (room[(y + dy) * SSIZE + x + dx] in INTERIOR
                                                         or kind[(y + dy) * SSIZE + x + dx] == "door")]
            if not ceils and mat[i] != "bunker":
                continue
            s.type, s.floor, s.ceil, s.tag = SPACE, max([ROOF_MIN] + [c + 1 for c in ceils]), SKYCEIL, TAGCLIP  # [r8] sem morteiro por cima
            assert s.floor <= SKYCEIL - 2, (x, y)
            s.ftex, s.ctex, s.utex = T["FLOOR_CONC"], T["SKY"], s.wtex
            kind[i] = "roof"


def build_geometry():
    # Tudo e descrito na metade oeste (CLA); rects() cria a copia espelhada (RVSF). O espelho e
    # leste-oeste, entao o norte (trincheira) e o sul (rua do deposito) sao diferentes entre si e
    # cada time continua com exatamente a mesma metade de cada lateral.

    # ================= BASE (x 42..88)
    # sala da bandeira: bunker 22 x 32, teto 14; bandeira em (50,128), 8 cubos da parede do fundo
    area(42, 112, 64, 144, "bunker")
    wall(54, 117, 57, 120, "concrete_block")          # dois pilares de concreto (cobertura interna)
    wall(54, 136, 57, 139, "concrete_block")
    door(64, 122, 68, 134, "bunker")                  # E1: porta principal para o patio (12 de largura)
    door(44, 108, 52, 112, "bunker")                  # E2: porta norte para o alojamento
    door(54, 144, 62, 148, "bunker")                  # E3: porta sul para a garagem (desalinhada da
    #                                                   norte: sem linha de tiro alojamento -> garagem)

    # patio fortificado (ceu aberto) diante da sala da bandeira
    area(68, 96, 86, 160, "yard")
    wall(74, 119, 76, 137, "bunker")                  # muro de protecao inteiro: nada do meio ve a sala da bandeira
    raise_(80, 100, 82, 110, 3, "sandbag")            # sacos de areia voltados para os portoes
    raise_(80, 146, 82, 156, 3, "sandbag")
    # muralha frontal (concreto) com 3 portoes de 8
    wall(86, 92, 88, 164, "bunker")
    gate(86, 100, 88, 108)
    gate(86, 124, 88, 132)
    gate(86, 148, 88, 156)

    # alojamento (bunker) ao norte da sala da bandeira: liga bandeira, patio e trincheira
    area(42, 86, 66, 108, "bunker", height=12)
    wall(50, 94, 54, 98, "concrete_block")            # pilar central (corta a visada trincheira -> bandeira)
    door(66, 98, 68, 106, "bunker")                   # para o patio
    door(50, 84, 58, 86, "bunker")                    # para a cabeceira da trincheira
    # garagem (galpao) ao sul: liga bandeira, patio e rua
    area(42, 148, 66, 170, "depot")
    wall(52, 158, 56, 162, "concrete_block")
    door(66, 150, 68, 158, "depot")                   # para o patio
    door(50, 170, 58, 172, "depot")                   # para a rua

    # rampa norte do patio para a borda da trincheira (8 de largura, junto do alojamento); o resto
    # (x 76..86, y 84..96) e uma casamata macica que corta a visada borda -> patio
    area(68, 84, 76, 96, "yard")
    # a rampa sobe a +5 e desce (degraus de 1): a lombada corta a visada borda -> patio e o topo
    # serve de posto de vigia da propria base
    stairs(68, 84, 76, 89, 1, 5, "y")
    raise_(68, 89, 76, 91, 5, "concrete_block")
    stairs(68, 91, 76, 96, 4, 0, "y")

    # ================= ROTA NORTE: trincheira (-5) com travessas + borda (nivel 0)
    # A trincheira e uma vala reta de 12 (y 62..74) de base a base. Travessas de terra (blocos
    # solidos de 4 x 6) saem alternadamente da parede norte e da sul: o caminho serpenteia (6 de
    # largura livre ao lado de cada travessa) e nenhuma linha de tiro corre a trincheira inteira.
    area(58, 74, 68, 84, "yard")                      # borda/berma ao sul da trincheira
    area(68, 74, 76, 84, "yard")                      # x 68..76, y 84..86 e o pe da rampa: nao sobrescrever os degraus
    area(76, 74, 122, 86, "yard")
    area(50, 74, 58, 84, "trench", -5)                # cabeceira: escada do alojamento descendo
    stairs(50, 80, 58, 84, -4, -1, "y")
    area(50, 62, 128, 74, "trench", -5)               # a vala
    wall(74, 62, 78, 68, None)                        # travessas norte
    wall(110, 62, 114, 68, None)
    wall(90, 68, 94, 74, None)                        # travessas sul
    wall(118, 68, 122, 74, None)
    # monte de terra do abrigo destruido no meio (x 122..134): a borda nao atravessa o meio,
    # cada time tem a sua borda; no centro so se passa pela vala ou pelas ruinas
    # (x 122..134, y 74..88 continua solido)
    # saidas da vala para a borda (degraus de 1): servem tambem de degraus de tiro
    stairs(80, 74, 86, 78, -4, -1, "y")
    stairs(100, 74, 106, 78, -4, -1, "y")
    stairs(110, 74, 116, 78, -4, -1, "y")
    # parapeito de sacos de areia na borda da vala e entulho que corta a linha da borda
    raise_(68, 74, 78, 76, 3, "sandbag")
    raise_(94, 74, 98, 76, 3, "sandbag")
    wall(94, 79, 97, 84, "rubble")

    # ================= RUINAS DO NORTE (y 86..104): casas bombardeadas entre a borda e o meio
    area(88, 86, 128, 104, "ruin")
    # casa H1 (x 90..108): paredes de tijolo com porta norte, porta sul e brecha leste
    wall(88, 88, 108, 90, "rubble"); wall(88, 100, 108, 102, "rubble")
    wall(88, 90, 90, 100, "rubble"); wall(106, 90, 108, 100, "rubble")
    area(96, 88, 102, 90, "ruin"); area(94, 100, 100, 102, "ruin"); area(106, 92, 108, 98, "ruin")
    raise_(98, 94, 102, 96, 3, "rubble")              # entulho no meio da casa
    # casa H2 no centro (x 114..142, simetrica): sala do radio, portas so para os becos
    wall(114, 88, 128, 90, "rubble"); wall(114, 100, 128, 102, "rubble")
    wall(114, 90, 116, 100, "rubble")
    area(114, 92, 116, 98, "ruin")                    # porta oeste (a leste e o espelho)
    wall(122, 86, 128, 88, None)                      # o monte do meio fecha a faixa ao norte da casa
    raise_(120, 90, 124, 92, 3, "rubble")             # entulho junto a parede
    wall(126, 90, 128, 100, "rubble")                 # [r10] divisoria no eixo: cada time tem a sua sala do radio (sem tunel coberto de base a base)
    area(114, 88, 122, 90, "ruin")                    # [r10] porta norte de cada metade, para a faixa da borda

    # ================= TERRA DE NINGUEM (centro): x 88..168, y 104..154
    area(88, 102, 128, 154, "yard")
    # posto de comando destruido: plataforma +6 de 24 x 20 no centro exato
    raise_(116, 118, 128, 138, 6, "concrete_block")
    stairs(124, 113, 128, 118, 1, 5, "y")             # escada norte (8 de largura com o espelho)
    stairs(124, 138, 128, 143, 5, 1, "y")             # escada sul
    wall(126, 124, 128, 132, "concrete_block")        # abrigo do radar no topo (corta a visao O-L)
    raise_(116, 121, 118, 126, 2, "sandbag")          # parapeitos no topo, voltados para as bases
    raise_(116, 130, 118, 135, 2, "sandbag")
    # casamata em ruinas diante do portao central (bloqueia a linha portao->plataforma)
    wall(98, 122, 104, 134, "concrete_block")
    wall(96, 104, 98, 112, "rubble")                  # restos de muro diante dos portoes norte e sul
    wall(96, 144, 98, 152, "rubble")
    # blocos antitanque de concreto (cobertura total) e sacos de areia
    wall(106, 106, 110, 110, "concrete_block")
    wall(106, 146, 110, 150, "concrete_block")
    wall(116, 108, 121, 113, "concrete_block")
    wall(116, 143, 121, 148, "concrete_block")
    raise_(94, 114, 100, 116, 3, "sandbag")
    raise_(94, 140, 100, 142, 3, "sandbag")
    raise_(108, 126, 110, 130, 3, "sandbag")          # trincheirinha diante da plataforma
    raise_(98, 122, 104, 134, 2, "sandbag")           # sacos de areia sobre a casamata: plataforma nao ve o portao central
    wall(120, 102, 124, 105, "concrete_block")        # blocos ao norte e ao sul da plataforma
    wall(124, 150, 128, 154, "concrete_block")
    wall(112, 113, 116, 117, "rubble")                # restos de parede (em L com os blocos)
    wall(112, 139, 116, 143, "rubble")
    # cratera de granada (-2) a noroeste e a sudoeste da plataforma, com borda em degrau
    area(100, 136, 108, 144, "yard", -1)
    area(101, 137, 107, 143, "yard", -2)

    # ================= GALPOES DO SUL (y 154..172) e ROTA SUL
    # galpao D1 (x 88..106): liga o meio a rua, portas norte e sul
    area(90, 156, 104, 170, "depot")
    door(94, 154, 100, 156, "depot")
    door(94, 170, 100, 172, "depot")
    wall(94, 160, 100, 165, "crate")                  # pilha de caixas entre as portas
    # rua do deposito (asfalto com neve), y 172..186
    area(48, 172, 108, 186, "road")
    # nichos de ruinas no lado sul da rua (sem becos sem saida: abertos para a rua)
    area(62, 186, 74, 192, "ruin"); raise_(64, 186, 68, 187, 3, "rubble")
    area(80, 186, 94, 192, "ruin"); raise_(88, 186, 92, 187, 3, "rubble")
    raise_(58, 176, 60, 182, 3, "concrete_block")     # barreiras na rua
    raise_(76, 174, 78, 179, 3, "concrete_block")
    raise_(96, 179, 98, 184, 3, "concrete_block")
    wall(84, 177, 86, 181, "concrete_block")          # barreiras empilhadas (cobertura total)
    # deposito central (galpao coberto) x 112..144, y 166..192
    area(112, 166, 128, 192, "depot", height=14)
    door(108, 174, 112, 184, "depot")                 # entrada oeste (a rua entra no galpao)
    wall(116, 174, 120, 184, "crate")                 # pilha de caixas cobrindo a porta (chicana, sem visada longa)
    wall(122, 168, 126, 171, "crate")                 # pilhas de caixas nos cantos
    wall(122, 187, 126, 190, "crate")
    raise_(124, 177, 128, 181, 3, "crate")            # caixas baixas no centro do galpao
    # passagem do meio para o galpao (porta norte), perto do eixo central
    area(116, 154, 122, 162, "road")
    door(116, 162, 122, 166, "depot")

    # ---- [r4] anteparos contra visadas de fora para dentro das salas de spawn
    wall(48, 89, 60, 91, "concrete_block")            # alojamento: anteparo da porta norte (trincheira)
    wall(60, 98, 62, 108, "concrete_block")           # alojamento: anteparo da porta leste (portao norte)
    wall(48, 165, 60, 167, "concrete_block")          # garagem: anteparo da porta sul (rua)
    wall(60, 148, 62, 158, "concrete_block")          # garagem: anteparo da porta leste (portao sul)
    finish_walls()
    open_terrain()
    roofs()
    if STEEP_LOG:
        print(f"  encostas: {sum(STEEP_LOG)} celulas viraram barranco ingreme (rodadas {STEEP_LOG})")


# ================================================================ entidades
ents = []


def ent(x, y, z, etype, a1=0, a2=0, a3=0, a4=0):
    ents.append((x, y, z, a1, etype, a2, a3, a4, 0, 0, 0))


def points(x, y):
    a, b = (x, y), (RP - x, y)
    return [a] if a == b else [a, b]


def floor_at(px, py):
    fl = [S(px - i, py - j).floor for i in (0, 1) for j in (0, 1) if S(px - i, py - j).type != SOLID]
    return max(fl) if fl else 0


def item(etype, x, y):
    for px, py in points(x, y):
        ent(px, py, floor_at(px, py), etype)


def prop(role, x, y, angle=0, elev=0):
    """Modelo pelo papel. attr1 = angulo x10, attr3 = elevacao x5 (entscale de MAPMODEL)."""
    for k, (px, py) in enumerate(points(x, y)):
        a = (360 - angle) % 360 if k else angle % 360
        ent(px, py, floor_at(px, py), MAPMODEL, a * 10, M[role], int(elev * 5))


def light(x, y, radius, r, g=0, b=0):
    for px, py in points(x, y):
        ent(px, py, floor_at(px, py) + 6, LIGHT, radius, r, g, b)


def team_light(x, y, radius):
    """Luz na cor do time: vermelha no lado CLA (oeste), azul no espelho (RVSF)."""
    for k, (px, py) in enumerate(points(x, y)):
        ent(px, py, floor_at(px, py) + 6, LIGHT, radius, *TEAM_LIGHT["rvsf" if k else "cla"])


# spawns da metade oeste (CLA); RVSF = espelho. (x, y, yaw) com yaw 90 = olhando para +x
SPAWNS = [
    (51, 115, 90), (50, 141, 90),                                 # sala da bandeira: cantos do fundo
    (62, 115, 180), (62, 141, 0),                                 # sala da bandeira: atras dos batentes da E1
    (45, 100, 180), (56, 100, 0), (51, 106, 180),                 # alojamento: bolsao atras do anteparo leste
    (45, 151, 180), (45, 156, 90), (58, 154, 180),                # garagem: bolsao atras do anteparo leste
]


def build_entities():
    # bandeiras (attr1 = angulo x10, attr2 = time)
    ent(50, 128, 0, CTF_FLAG, 900, TEAM_CLA)
    ent(RP - 50, 128, 0, CTF_FLAG, 2700, TEAM_RVSF)
    for x, y, yaw in SPAWNS:
        ent(x, y, floor_at(x, y), PLAYERSTART, yaw * 10, TEAM_CLA)
        ent(RP - x, y, floor_at(RP - x, y), PLAYERSTART, ((360 - yaw) % 360) * 10, TEAM_RVSF)
    # spawns FFA (DM, LSS, OSOK...)
    # 8 por lado (16): um por setor (trincheira, alojamento, garagem, galpao D1, nicho da rua,
    # deposito central, terra de ninguem, ruina H1); nenhum ve outro a altura dos olhos
    for x, y, yaw in [(66, 70, 90), (46, 92, 90), (62, 166, 0), (92, 158, 180), (72, 190, 0),
                      (114, 179, 270), (104, 118, 90), (93, 99, 90)]:
        for k, (px, py) in enumerate(points(x, y)):
            ent(px, py, floor_at(px, py), PLAYERSTART, ((360 - yaw) % 360 if k else yaw) * 10, TEAM_FFA)

    # ---- itens: 13 por lado + 3 no eixo central = 29 (vida 8, municao 8, pentes 4, granadas 4,
    # capacete 3, colete 1, akimbo 1). Nada de colete na base; os itens fortes ficam no eixo central,
    # um em cada rota: capacete na trincheira, colete no topo do posto de comando, akimbo no deposito.
    item(I_AMMO, 45, 128)         # base: atras da bandeira
    item(I_HEALTH, 60, 92)        # base: alojamento
    item(I_CLIPS, 60, 164)        # base: garagem
    item(I_CLIPS, 70, 98)         # base: patio norte, pe da rampa
    item(I_GRENADE, 70, 157)      # base: patio sul
    item(I_AMMO, 84, 67)          # norte: trincheira (municao primaria na rota norte)
    item(I_HEALTH, 102, 73)       # norte: trincheira, junto da saida E2
    item(I_GRENADE, 99, 97)       # norte: dentro da ruina H1 (ligacao)
    item(I_AMMO, 104, 112)        # centro: terra de ninguem norte
    item(I_HEALTH, 103, 140)      # centro: fundo da cratera
    item(I_AMMO, 92, 168)         # sul: galpao D1 (municao primaria na rota sul)
    item(I_HEALTH, 70, 182)       # sul: rua
    item(I_HELMET, 87, 189)       # sul: nicho de ruina da rua
    item(I_HELMET, 128, 67)       # eixo: meio da trincheira
    item(I_ARMOUR, 128, 121)      # eixo: topo do posto de comando (+6, exposto)
    item(I_AKIMBO, 128, 174)      # eixo: deposito central

    # ---- luzes (interiores claras, exteriores mais esparsas; o ambiente ja clareia tudo)
    for x, y in [(48, 118), (48, 138), (60, 128), (58, 118), (58, 138)]:
        light(x, y, 14, 120, 115, 105)                 # sala da bandeira
    for x, y in [(48, 92), (56, 104), (48, 162), (56, 152)]:
        light(x, y, 14, 110, 105, 95)                  # alojamento e garagem
    for x, y in [(77, 104), (77, 128), (77, 152), (72, 86)]:
        light(x, y, 22, 90, 95, 110)                   # patio
    for x, y in [(56, 70), (70, 66), (96, 70), (116, 66), (124, 66)]:
        light(x, y, 18, 80, 85, 100)                   # trincheira
    for x, y in [(72, 80), (100, 84), (116, 82), (99, 95), (121, 95)]:
        light(x, y, 20, 85, 90, 105)                   # borda e ruinas
    for x, y in [(96, 120), (96, 136), (110, 104), (110, 152), (122, 128), (112, 116), (112, 140)]:
        light(x, y, 24, 90, 95, 110)                   # terra de ninguem
    for x, y in [(56, 179), (74, 179), (92, 179), (96, 158), (119, 158)]:
        light(x, y, 20, 90, 90, 100)                   # rua, galpao D1, beco
    for x, y in [(116, 172), (116, 186), (124, 179)]:
        light(x, y, 16, 120, 110, 90)                  # deposito central

    team_light(50, 128, 10)                            # sobre a bandeira
    for y in (104, 128, 152):
        team_light(84, y, 10)                          # portoes da muralha da base

    # ---- modelos (decoracao e cobertura leve)
    prop("radar_console", 120, 128, 90)                # um console de cada lado do abrigo do radar
    prop("antenna", 125, 123)
    prop("hedgehog", 112, 106); prop("hedgehog", 100, 148)
    prop("dragon_tooth", 92, 120); prop("dragon_tooth", 92, 136)
    prop("razorwire", 109, 121, 90); prop("razorwire", 109, 135, 90)
    prop("barrel", 65, 168); prop("oil_drum", 44, 168)
    prop("pallet", 44, 163, 0)
    prop("tyre", 102, 168); prop("barrel", 103, 158)
    prop("roadblock", 68, 176, 90); prop("street_light", 85, 173, 180)
    prop("tyre", 66, 190); prop("barrel_fallen", 82, 190, 120)
    prop("camo_net", 77, 128, 90, 3)                   # rede de camuflagem sobre o muro do patio
    prop("pine", 62, 78)                           # pinheiro e caro: um por lado
    prop("sign_restricted", 68, 120, 270, 3)
    prop("sign_explosives", 116, 179, 90, 3)
    prop("lamp_wall", 43, 128, 90, 3)
    prop("oil_drum", 113, 170); prop("pallet", 114, 170, 90)

    # ---- sons ambiente (attr1 = slot, attr2 = raio, attr4 = volume)
    ent(128, 104, 0, SOUND, SND["wind"], 120, 0, 60)
    for px, py in points(52, 128):
        ent(px, py, 4, SOUND, SND["radio"], 14, 0, 50)
    for px, py in points(54, 164):
        ent(px, py, 4, SOUND, SND["generator"], 14, 0, 70)   # gerador na garagem
    for px, py in points(99, 95):
        ent(px, py, 4, SOUND, SND["crow"], 18, 0, 60)        # corvos nas ruinas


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
    ambient = (AMBIENT[0] << 16) | (AMBIENT[1] << 8) | AMBIENT[2]
    watercolor = bytes((80, 100, 110, 128))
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
        "// Mapa do clan Furia Tatica Brasil (FTB). Gerado por gen_ftb_warzone.py",
        "// O titulo fica no cabecalho do .cgz: a config de mapa so aceita loadsky, fog, fogcolour,",
        "// shadowyaw, texture*, mapmodel* e mapsound* (config/scontext.cfg).",
        "",
        f"loadsky \"{SKYBOX}\"",
        f"fog {FOG}",
        f"fogcolour {FOGCOLOUR}",
        f"shadowyaw {SHADOWYAW}",
        "",
        "mapmodelreset",
    ]
    for i, (name, rad, h, zoff, scale, mdl) in enumerate(MAPMODELS):
        lines.append(f"mapmodel {rad} {h} {zoff} {scale} \"{mdl}\"    // {i} {name}")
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
        if m:
            d = os.path.join(pk, "models", "mapmodels", m.group(1))
            if not any(os.path.isfile(os.path.join(d, f)) for f in ("tris.md3", "tris.md2", "md3.cfg", "md2.cfg")):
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


def read_and_validate(path, nslots, verbose=True):
    """Le o .cgz como load_world() le e confere estrutura, regras de CTF, simetria e acesso.
    Devolve (erros, metricas)."""
    raw = gzip.open(path, "rb").read()
    errors, info = [], {}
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
    grid, vds = [], []
    while len(grid) < n and p < len(raw):
        t = raw[p]
        if t == 255:
            grid += [grid[-1]] * raw[p + 1]
            vds += [vds[-1]] * raw[p + 1]
            p += 2
        elif t == SOLID:
            grid.append((SOLID, 0, 0, raw[p + 1], raw[p + 1], raw[p + 1], raw[p + 1], 0))
            vds.append(raw[p + 2])
            p += 3
        elif t < 5:
            ty, fl, ce, w, f, c, vd, u, tg = struct.unpack_from("<Bbb6B", raw, p)
            if fl >= ce:
                errors.append("floor >= ceil")
            if ty != SPACE and not (ty == FHF and tg & TAGANY):
                errors.append(f"tipo de celula inesperado {ty} (so SPACE, e FHF no terreno com clip)")
            grid.append((ty, fl, ce, w, f, c, u, tg))
            vds.append(vd)
            p += 9
        else:
            errors.append(f"tipo de celula invalido {t}")
            break
    if len(grid) != n or p != len(raw):
        errors.append(f"celulas {len(grid)}/{n}, {len(raw) - p} bytes sobrando")
        return errors, info
    FHF_CORNERS.clear()
    # terreno FHF: o piso efetivo (para visadas e alcance) e o canto mais baixo da celula
    for i, c in enumerate(grid):
        if c[0] == FHF:
            x, y = i % ssize, i // ssize
            low = c[1] - max(vds[y * ssize + x], vds[y * ssize + x + 1], vds[(y + 1) * ssize + x],
                             vds[(y + 1) * ssize + x + 1]) / 4
            grid[i] = (c[0], math.floor(low)) + c[2:]
            FHF_CORNERS[(x, y)] = tuple(c[1] - vds[(y + b) * ssize + x + a] / 4 for b in (0, 1) for a in (0, 1))
    G = lambda x, y: grid[y * ssize + x]
    for y in range(ssize):
        for x in range(ssize):
            if (x < 2 or y < 2 or x >= ssize - 2 or y >= ssize - 2) and G(x, y)[0] != SOLID:
                errors.append(f"borda nao solida em {x},{y}")
            if G(x, y)[0] != SOLID and not (X0 <= x < X1 and Y0 <= y < Y1):
                errors.append(f"celula aberta fora da area util em {x},{y}")
    used = {v for c in grid for v in c[3:7]}
    if max(used) >= nslots:
        errors.append(f"slot de textura {max(used)} sem 'texture' no cfg ({nslots} slots)")
    # simetria de espelho leste-oeste (tipo, chao e teto)
    for y in range(ssize):
        for x in range(ssize):
            if G(x, y)[:3] != G(R - x, y)[:3]:
                errors.append(f"geometria assimetrica em {x},{y}")
                break

    open_ = lambda c: c[0] != SOLID and c[2] - c[1] >= PLAYERHEIGHT and not c[7] & TAGANY
    sky = T["SKY"]
    # ceu aberto e tetos: toda celula com forro de ceu tem o teto em SKYCEIL (sem degraus no ceu,
    # que apareceriam como faces soltas) e nenhuma celula coberta passa de 16 de altura livre;
    # nenhuma celula aberta fica com menos que a altura do jogador (sem frestas inuteis)
    for y in range(ssize):
        for x in range(ssize):
            c = G(x, y)
            if c[0] == SOLID:
                continue
            if c[2] - c[1] < PLAYERHEIGHT and not c[7] & TAGANY:
                errors.append(f"celula aberta baixa demais em {x},{y} ({c[2] - c[1]})")
            if c[5] == sky and c[2] != SKYCEIL:
                errors.append(f"ceu com teto {c[2]} em {x},{y}")
            if c[5] != sky and c[2] - c[1] > 16:
                errors.append(f"interior com altura livre {c[2] - c[1]} em {x},{y}")
            if c[5] == sky and c[2] - c[1] < 8 and not c[7] & TAGANY:
                errors.append(f"ceu aberto baixo demais em {x},{y}")

    # caixas de colisao dos modelos: as que o jogador nao sobe andando (h > 1.26) bloqueiam a
    # passagem; nenhuma pode cobrir spawns, itens ou bandeiras (raio do jogador ~1.1 cubo)
    boxes = []
    for e in entities:
        if e[4] == MAPMODEL and e[5] < len(MAPMODELS) and MAPMODELS[e[5]][2] > 0:
            boxes.append((e[0], e[1], MAPMODELS[e[5]][1], e[2] + MAPMODELS[e[5]][3] + e[6] / 5, MAPMODELS[e[5]][2]))
    blocked = set()
    for bx, by, rad, bz, bh in boxes:
        if bh <= 1.26:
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
    for e in entities:
        if e[4] == MAPMODEL and G(e[0], e[1])[0] == SOLID and G(e[0] - 1, e[1] - 1)[0] == SOLID:
            errors.append(f"modelo {MAPMODELS[e[5]][0]} dentro de parede em {e[0]},{e[1]}")

    def stand(p):
        return open_(G(*p)) and p not in blocked

    def step_ok(p, q):
        a, b = G(*p), G(*q)
        if not stand(q):
            return False
        return b[1] - a[1] <= STEP and min(a[2], b[2]) - max(a[1], b[1]) >= PLAYERHEIGHT

    def walk(start, wide=True):
        """BFS de passos de 1 celula (sobe degraus de ate 1 cubo, desce qualquer altura, sem
        pulos). Com wide=True o jogador (~2.2 cubos) so passa se a faixa vizinha, de um dos
        lados, tambem estiver livre: passagens de 1 cubo nao contam. Devolve as distancias."""
        dist, q = {start: 0}, deque([start])
        while q:
            cx, cy = c = q.popleft()
            for dx, dy in DIRS:
                nb = (cx + dx, cy + dy)
                if nb in dist or not step_ok(c, nb):
                    continue
                if wide and not any(step_ok(c, (cx + sx, cy + sy)) and step_ok(nb, (nb[0] + sx, nb[1] + sy))
                                    for sx, sy in ((dy, dx), (-dy, -dx))):
                    continue
                dist[nb] = dist[c] + 1
                q.append(nb)
        return dist

    # frestas de 1 cubo: celula de pe entre dois bloqueios opostos (parede, bloco alto ou modelo)
    def wallish(p, base):
        c = G(*p)
        return not open_(c) or p in blocked or c[1] - base > STEP or c[2] - base < PLAYERHEIGHT
    for y in range(Y0, Y1):
        for x in range(X0, X1):
            c = G(x, y)
            if not open_(c) or (x, y) in blocked:
                continue
            if (wallish((x - 1, y), c[1]) and wallish((x + 1, y), c[1])) or \
                    (wallish((x, y - 1), c[1]) and wallish((x, y + 1), c[1])):
                errors.append(f"fresta de 1 cubo em {x},{y}")

    # portas (celulas com verga: altura livre <= DOORH): dos dois lados precisa haver acesso ao
    # resto do ambiente sem passar por outra porta (nada fechando a frente de uma porta)
    doorcells = {(x, y) for y in range(ssize) for x in range(ssize)
                 if open_(G(x, y)) and G(x, y)[2] - G(x, y)[1] <= DOORH}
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

    def region(start, wall_):
        reach, q = {start}, deque([start])
        while q and len(reach) < 60:
            cx, cy = c = q.popleft()
            for dx, dy in DIRS:
                nb = (cx + dx, cy + dy)
                if nb in reach or nb in wall_ or not step_ok(c, nb):
                    continue
                reach.add(nb)
                q.append(nb)
        return reach

    for comp in comps:
        sides = {(cx + dx, cy + dy) for cx, cy in comp for dx, dy in DIRS} - doorcells
        sides = {c for c in sides if stand(c)}
        if len(comp) < 8:
            errors.append(f"porta estreita perto de {min(comp)}")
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
            elif z != around[0][1]:
                errors.append(f"entidade {ty} em {x},{y} com z {z} fora do piso {around[0][1]}")
        if ty == PLAYERSTART:
            spawns[a2] += 1
        if ty == CTF_FLAG:
            if a2 in flagpos:
                errors.append("bandeira duplicada")
            flagpos[a2] = (x, y)
    if spawns[TEAM_CLA] != 10 or spawns[TEAM_RVSF] != 10:
        errors.append(f"esperado 10 spawns por time: {dict(spawns)}")
    if spawns[TEAM_FFA] < 8:
        errors.append("menos de 8 spawns FFA")
    if set(flagpos) != {TEAM_CLA, TEAM_RVSF}:
        errors.append("precisa de exatamente uma bandeira CLA e uma RVSF")
        return errors, info
    # spawns: 6 a 30 cubos da propria bandeira
    for e in entities:
        if e[4] == PLAYERSTART and e[5] in (TEAM_CLA, TEAM_RVSF):
            d = math.dist((e[0], e[1]), flagpos[e[5]])
            if not 6 <= d <= 30:
                errors.append(f"spawn {e[0]},{e[1]} a {d:.1f} da bandeira (fora de 6..30)")

    cell_of = lambda e: (e[0], e[1])          # celula a sudeste da quina (todas tem o mesmo piso)
    dists = {}
    for team in (TEAM_CLA, TEAM_RVSF):
        dists[team] = walk(cell_of(next(e for e in entities if e[4] == CTF_FLAG and e[5] == team)))
        reach = dists[team]
        for e in entities:
            if (e[4] in (PLAYERSTART, CTF_FLAG) or I_CLIPS <= e[4] <= I_AKIMBO) and cell_of(e) not in reach:
                errors.append(f"time {team} nao alcanca entidade {e[4]} em {e[0]},{e[1]}")
    # bolsoes e armadilhas (passos de 1 cubo, quedas livres, sem pulos):
    #  - celula alcancavel de onde nao se volta a bandeira = armadilha (erro);
    #  - celula de pe inalcancavel so pode ser topo de cobertura (mais alta que um vizinho
    #    alcancavel por mais de 1 cubo), nunca um buraco ou sala isolada
    fcell = cell_of(next(e for e in entities if e[4] == CTF_FLAG))
    loose = walk(fcell, wide=False)
    back, q = {fcell}, deque([fcell])
    while q:
        cx, cy = c = q.popleft()
        for dx, dy in DIRS:
            pv = (cx + dx, cy + dy)
            if pv not in back and stand(pv) and step_ok(pv, c):
                back.add(pv)
                q.append(pv)
    traps = [c for c in loose if c not in back]
    if traps:
        errors.append(f"{len(traps)} celulas sem saida (armadilha), ex.: {traps[:6]}")
    standing = [(x, y) for y in range(Y0, Y1) for x in range(X0, X1) if stand((x, y))]
    dead = [c for c in standing if c not in loose]
    for c in dead:
        if not any((c[0] + dx, c[1] + dy) in loose and G(*c)[1] - G(c[0] + dx, c[1] + dy)[1] > STEP
                   for dx, dy in DIRS) and not any((c[0] + dx, c[1] + dy) in dead for dx, dy in DIRS):
            errors.append(f"celula isolada em {c}")
    deadcomp = set(dead)
    seen_d = set()
    for c in dead:
        if c in seen_d:
            continue
        comp, q = [c], deque([c])
        seen_d.add(c)
        while q:
            k = q.popleft()
            for dx, dy in DIRS:
                j = (k[0] + dx, k[1] + dy)
                if j in deadcomp and j not in seen_d and abs(G(*j)[1] - G(*k)[1]) <= STEP:
                    seen_d.add(j)
                    comp.append(j)
                    q.append(j)
        lo = min(G(*k)[1] for k in comp)
        rim = [G(k[0] + dx, k[1] + dy)[1] for k in comp for dx, dy in DIRS if (k[0] + dx, k[1] + dy) in loose]
        if not rim or lo <= max(rim):
            errors.append(f"bolsao inalcancavel ({len(comp)} celulas) em {comp[0]}")
    info["cover_top_cells"] = len(dead)
    # caminho entre as bandeiras (com a regra de 2 cubos) e simetria por time
    fc, fr = cell_of(next(e for e in entities if e[4] == CTF_FLAG and e[5] == 0)), \
        cell_of(next(e for e in entities if e[4] == CTF_FLAG and e[5] == 1))
    p_cr, p_rc = dists[0].get(fr), dists[1].get(fc)
    if p_cr is None or p_cr != p_rc:
        errors.append(f"caminho entre bandeiras diferente por time: {p_cr} / {p_rc}")
    sp = {}
    for team in (TEAM_CLA, TEAM_RVSF):
        enemy = dists[1 - team]
        ds = [enemy.get(cell_of(e)) for e in entities if e[4] == PLAYERSTART and e[5] == team]
        sp[team] = (min(ds), sum(ds) / len(ds), max(ds)) if None not in ds else None
    if sp[0] is None or sp[0] != sp[1]:
        errors.append(f"spawn -> bandeira inimiga diferente por time: {sp}")
    rot = lambda pts: sorted((t, RP - x, y) for t, x, y in pts)
    items = sorted((e[4], e[0], e[1]) for e in entities if I_CLIPS <= e[4] <= I_AKIMBO)
    if items != rot(items):
        errors.append("itens nao simetricos")
    cla = sorted((0, e[0], e[1]) for e in entities if e[4] == PLAYERSTART and e[5] == TEAM_CLA)
    rvsf = sorted((0, e[0], e[1]) for e in entities if e[4] == PLAYERSTART and e[5] == TEAM_RVSF)
    if rot(cla) != rvsf:
        errors.append("spawns CLA/RVSF nao simetricos")
    mm = sorted((e[5], e[0], e[1]) for e in entities if e[4] == MAPMODEL)
    if mm != sorted((t, RP - x, y) for t, x, y in mm):
        errors.append("modelos nao simetricos")

    # ---------------- metricas (comparaveis ao relatorio dos mapas oficiais)
    opencells = [(x, y) for y in range(ssize) for x in range(ssize) if G(x, y)[0] != SOLID]
    xs, ys = [c[0] for c in opencells], [c[1] for c in opencells]
    walkF = {c: G(*c)[1] for c in dists[0]}

    def lanes_at(xline):
        band = {c for c in dists[0] if abs(c[0] + 0.5 - xline) <= 1.0}
        out, seen_ = [], set()
        for c in sorted(band):
            if c in seen_:
                continue
            comp, q = [c], [c]
            seen_.add(c)
            while q:
                k = q.pop()
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        j = (k[0] + dx, k[1] + dy)
                        if j in band and j not in seen_ and abs(walkF[j] - walkF[k]) <= 3.3:
                            seen_.add(j)
                            comp.append(j)
                            q.append(j)
            if len(comp) >= 4:
                yy = [k[1] for k in comp]
                out.append((min(yy), max(yy) + 1, len(comp) / 2, round(sum(walkF[k] for k in comp) / len(comp), 1)))
        return sorted(out)

    L = flagpos[1][0] - flagpos[0][0]
    info["sight"] = sightlines(G, lambda c: c in dists[0])
    info.update(open=len(opencells), bbox=(min(xs), min(ys), max(xs) + 1, max(ys) + 1),
                flagdist=math.dist(flagpos[0], flagpos[1]), path=(p_cr, p_rc), spawn_enemyflag=sp,
                lanes_mid=lanes_at(MIDX), lanes_q1=lanes_at(flagpos[0][0] + L / 4),
                lanes_q3=lanes_at(flagpos[0][0] + 3 * L / 4),
                floors=sorted(Counter(G(*c)[1] for c in opencells).items()),
                reach=len(dists[0]) / max(1, len(standing)))
    names = {LIGHT: "luzes", PLAYERSTART: "spawns", I_CLIPS: "pentes", I_AMMO: "municao", I_GRENADE: "granadas",
             I_HEALTH: "vida", I_HELMET: "capacete", I_ARMOUR: "colete", I_AKIMBO: "akimbo", MAPMODEL: "modelos",
             CTF_FLAG: "bandeiras", SOUND: "sons"}
    stats = Counter(e[4] for e in entities)
    if verbose:
        print(f"{path}: \"{title.rstrip(bytes(1)).decode()}\"")
        print(f"  versao {version}, {ssize}x{ssize} cubos, {numents} entidades, ambiente 0x{ambient:06X}")
        print("  " + ", ".join(f"{names.get(k, k)}={v}" for k, v in sorted(stats.items())))
        print(f"  spawns CLA={spawns[TEAM_CLA]} RVSF={spawns[TEAM_RVSF]} FFA={spawns[TEAM_FFA]}; bandeiras {flagpos}"
              f" ({info['flagdist']:.0f} cubos em linha reta)")
        bx = info["bbox"]
        print(f"  celulas abertas {info['open']}, area jogavel {bx[2] - bx[0]}x{bx[3] - bx[1]} {bx}, "
              f"alcance (regra de 2 cubos) {info['reach']:.0%}")
        print(f"  caminho a pe bandeira->bandeira CLA {p_cr} / RVSF {p_rc} "
              f"({p_cr / info['flagdist']:.2f}x a reta, {p_cr / 16:.1f} s a 16 cubos/s)")
        print(f"  spawn->bandeira inimiga (min/media/max) CLA {sp[0]} RVSF {sp[1]}")
        for k in ("lanes_q1", "lanes_mid", "lanes_q3"):
            print(f"  passagens em {k}: {len(info[k])} -> " +
                  ", ".join(f"y{a}..{b} larg {w:g} piso {f:g}" for a, b, w, f in info[k]))
        print("  pisos: " + ", ".join(f"{f}:{c}" for f, c in info["floors"]))
        sl = info["sight"]
        ground = [r for r in sl if r[3] <= 0]
        print(f"  visada mais longa (olhos, raios a cada 3 cubos): {sl[0][0]:.0f} de {sl[0][1]} a {sl[0][2]} graus "
              f"(piso {sl[0][3]}); no chao/trincheira {ground[0][0]:.0f} de {ground[0][1]} a {ground[0][2]} graus; "
              f"raios > 80: {sum(1 for r in sl if r[0] > 80)}, > 60: {sum(1 for r in sl if r[0] > 60)} de {len(sl)}")
    return errors, info


FHF_CORNERS = {}                 # (x, y) -> alturas dos cantos (00, 10, 01, 11) das celulas de terreno


def surface(G, px, py):
    """Altura do piso no ponto (px, py): bilinear nos cantos para o terreno FHF."""
    x, y = int(px), int(py)
    k = FHF_CORNERS.get((x, y))
    if k is None:
        return G(x, y)[1]
    fx, fy = px - x, py - y
    return (k[0] * (1 - fx) + k[1] * fx) * (1 - fy) + (k[2] * (1 - fx) + k[3] * fx) * fy


def sightlines(G, stand, spacing=3, ndir=32):
    """Linhas de visada a altura dos olhos: de celulas de pe amostradas a cada 'spacing' cubos,
    raios horizontais em 'ndir' direcoes ate bater num solido, num piso acima dos olhos ou num
    teto abaixo deles. Devolve as mais longas (comprimento, origem, direcao em graus, altura do piso)."""
    res = []
    for y in range(Y0, Y1, spacing):
        for x in range(X0, X1, spacing):
            if not stand((x, y)):
                continue
            z = G(x, y)[1] + EYE
            for k in range(ndir):
                a = 2 * math.pi * k / ndir
                dx, dy = math.cos(a) * 0.5, math.sin(a) * 0.5
                px, py, n, last = x + 0.5, y + 0.5, 0, 0
                while True:
                    px += dx
                    py += dy
                    c = G(int(px), int(py))
                    if c[0] == SOLID or surface(G, px, py) > z - 0.3 or c[2] < z:
                        break
                    n += 1
                    if c[0] != FHF:
                        last = n          # a visada so vale ate o ultimo chao de jogador (encosta nao conta)
                res.append((last * 0.5, (x, y), round(math.degrees(a)), G(x, y)[1]))
    res.sort(reverse=True)
    return res


# ================================================================ main
def main():
    outdir = OUTDIR
    if "--out" in sys.argv:
        outdir = sys.argv[sys.argv.index("--out") + 1]
    os.makedirs(outdir, exist_ok=True)
    cgz = os.path.join(outdir, MAPNAME + ".cgz")
    cfg = os.path.join(outdir, MAPNAME + ".cfg")
    if "--check" not in sys.argv:
        build_geometry()
        build_entities()
        write_cgz(cgz)
        write_cfg(cfg)
    nslots, errors = validate_cfg(cfg)
    e2, _ = read_and_validate(cgz, nslots)
    errors += e2
    if errors:
        print("ERROS:")
        for e in errors[:60]:
            print("  -", e)
        if len(errors) > 60:
            print(f"  ... e mais {len(errors) - 60}")
        sys.exit(1)
    print("OK: estrutura binaria, texturas, modelos, ceu, simetria, acesso, caminhos e regras de CTF validados")


if __name__ == "__main__":
    main()
