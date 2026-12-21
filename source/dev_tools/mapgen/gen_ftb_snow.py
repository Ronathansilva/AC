#!/usr/bin/env python3
"""
Gerador do mapa ftb_snow (AssaultCube, formato .cgz versao 10).

Homenagem ao clan Furia Tatica Brasil (FTB). Arena de neve aberta e simetrica,
no estilo fy_snow, feita para CTF 8v8. Usa apenas texturas nativas do jogo; a sigla
FTB e esculpida em pixel-art nos proprios cubos do chao: em relevo no centro e
rebaixada atras de cada bandeira.

Gera, a partir da raiz do repositorio:
  packages/maps/ftb_snow.cgz   geometria + entidades (gzip)
  packages/maps/ftb_snow.cfg   texturas, skybox, neblina e som ambiente

Uso:  python3 source/dev_tools/mapgen/gen_ftb_snow.py           gera e valida
      python3 source/dev_tools/mapgen/gen_ftb_snow.py --check   so valida o .cgz existente
Somente biblioteca padrao do Python 3.

Formato (ver source/src/world.h, entity.h e worldio.cpp):
  arquivo = gzip( header | entidades | celulas RLE )
  header (980 bytes, little endian):
    char head[4] "ACMP"; int version(10), headersize(980), sfactor, numents;
    char maptitle[128]; uchar texlists[3][256]; int waterlevel;
    uchar watercolor[4]; int maprevision, ambient, flags, timestamp; int reserved[10]
  persistent_entity (16 bytes):
    short x, y, z, attr1; uchar type, attr2, attr3, attr4; short attr5; char attr6; uchar attr7
    (attr1 de PLAYERSTART/CTF_FLAG/itens e gravado x10: angulo ou elevacao em decimos)
  celulas: (1 << sfactor)^2 sqr, linha a linha (indice = y * tamanho + x), em RLE:
    255 n          repete a celula anterior n vezes (n <= 255)
    0 wtex vdelta  SOLID
    t floor ceil wtex ftex ctex vdelta utex tag   (t = CORNER/FHF/CHF/SPACE)
  Os indices de textura sao os slots definidos pelos comandos "texture" do .cfg.
"""

import gzip
import io
import math
import os
import re
import struct
import sys
import time
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
MAPNAME = "ftb_snow"
MAPTITLE = "FTB Snow - Clan Furia Tatica Brasil (CTF 8v8)"
SKYBOX = "iceflow/iceflow"         # packages/textures/skymaps/iceflow/iceflow_*.jpg

# ---------------------------------------------------------------- constantes do jogo
SOLID, CORNER, FHF, CHF, SPACE = 0, 1, 2, 3, 4
NOTUSED, LIGHT, PLAYERSTART, I_CLIPS, I_AMMO, I_GRENADE, I_HEALTH, I_HELMET, I_ARMOUR, I_AKIMBO, \
    MAPMODEL, CARROT, LADDER, CTF_FLAG = range(14)
TEAM_CLA, TEAM_RVSF, TEAM_FFA = 0, 1, 100
MAPVERSION = 10
HEADER_FMT = "<4s4i128s768si4s4i40s"
HEADERSIZE = struct.calcsize(HEADER_FMT)
ENT_FMT = "<4hB3BhbB"
assert HEADERSIZE == 980 and struct.calcsize(ENT_FMT) == 16

# ---------------------------------------------------------------- dimensoes
SFACTOR = 7                      # 128 x 128 cubos
SSIZE = 1 << SFACTOR
X0, X1 = 24, 120                 # area jogavel em x: [24, 120) -> 96 cubos
Y0, Y1 = 16, 112                 # area jogavel em y: [16, 112) -> 96 cubos
MX, MY = X0 + X1, Y0 + Y1        # espelho de celula: x -> MX-1-x ; de ponto (entidade): x -> MX-x
SKYH = 16                        # altura do ceu e dos muros externos (cubos; jogador ~4.5)

# ---------------------------------------------------------------- texturas nativas (ordem = slots do .cfg)
TEXTURES = [
    ("SKY",     "toca/snow1.jpg"),                           # 0: slot reservado ao ceu
    ("LIQUID",  "toca/ice1.jpg"),                            # 1: slot reservado a agua (nao usada)
    ("SNOW",    "makke/snow.jpg"),                           # 2: chao de neve
    ("PACKED",  "toca/snow1.jpg"),                           # 3: neve batida no patio central
    ("ROCK",    "noctua/stone/stone07.jpg"),                 # 4: muros externos
    ("BRICK",   "noctua/wall/brick02.jpg"),                  # 5: pilares e muretas
    ("CRATE_L", "craig_fortune/crates/light_weathered.jpg"), # 6: caixa grande (128px = 4 cubos)
    ("CRATE_S", "zastrow/2wood_crate_02.jpg"),               # 7: caixa pequena (64px = 2 cubos)
    ("LETTER",  "toca/ice1.jpg"),                            # 8: gelo escuro das letras FTB (contraste)
]
T = {name: i for i, (name, _) in enumerate(TEXTURES)}

# ---------------------------------------------------------------- pixel-art 5x7
FONT = {
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
}


def text_pixels(text):
    """Lista de (coluna, linha) acesas, letras de 5 colunas separadas por 1 coluna."""
    px = []
    for i, ch in enumerate(text):
        for r, row in enumerate(FONT[ch]):
            for c, v in enumerate(row):
                if v == "#":
                    px.append((i * 6 + c, r))
    return px


# ================================================================ geometria
class Sqr:
    __slots__ = ("type", "floor", "ceil", "wtex", "ftex", "ctex", "vdelta", "utex", "tag")

    def __init__(self):
        self.type, self.floor, self.ceil = SOLID, 0, SKYH
        self.wtex = self.utex = T["ROCK"]
        self.ftex, self.ctex = T["SNOW"], T["SKY"]
        self.vdelta = self.tag = 0

    def key(self):
        return tuple(getattr(self, k) for k in self.__slots__)


world = [Sqr() for _ in range(SSIZE * SSIZE)]


def S(x, y):
    return world[y * SSIZE + x]


def mirror_rects(x0, y0, x1, y1):
    """Retangulo [x0,x1)x[y0,y1) e suas copias espelhadas em x, em y e em ambos."""
    out = []
    for ax in ((x0, x1), (MX - x1, MX - x0)):
        for ay in ((y0, y1), (MY - y1, MY - y0)):
            r = (ax[0], ay[0], ax[1], ay[1])
            if r not in out:
                out.append(r)
    return out


def cells(x0, y0, x1, y1, sym):
    for rx0, ry0, rx1, ry1 in (mirror_rects(x0, y0, x1, y1) if sym else [(x0, y0, x1, y1)]):
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                yield S(x, y)


def space(x0, y0, x1, y1, floor=0, ftex=None, wtex=None, sym=True):
    for s in cells(x0, y0, x1, y1, sym):
        s.type, s.floor, s.ceil, s.ctex = SPACE, floor, SKYH, T["SKY"]
        if ftex is not None:
            s.ftex = ftex
        if wtex is not None:
            s.wtex = s.utex = wtex


def solid(x0, y0, x1, y1, wtex, sym=True):
    for s in cells(x0, y0, x1, y1, sym):
        s.type = SOLID
        s.wtex = s.utex = wtex


def block(x0, y0, x1, y1, height, tex, toptex=None):
    """Bloco elevado (caixa/mureta): celula SPACE com chao alto; as faces laterais usam wtex."""
    space(x0, y0, x1, y1, floor=height, ftex=tex if toptex is None else toptex, wtex=tex)


def carve_text(text, ox, oy, right, down, scale, floor):
    """Esculpe o texto no chao. (ox,oy) = celula do canto superior esquerdo da 1a letra;
    right/down = direcoes (dx,dy) de leitura. Cria tambem a copia girada 180 graus,
    voltada para o time adversario (o mapa fica simetrico por rotacao)."""
    for c, r in text_pixels(text):
        for i in range(scale):
            for j in range(scale):
                x = ox + (c * scale + i) * right[0] + (r * scale + j) * down[0]
                y = oy + (c * scale + i) * right[1] + (r * scale + j) * down[1]
                for cx, cy in ((x, y), (MX - 1 - x, MY - 1 - y)):
                    s = S(cx, cy)
                    assert s.type == SPACE and s.floor == 0, f"letra sobre obstaculo em {cx},{cy}"
                    s.floor, s.ftex, s.wtex, s.utex = floor, T["LETTER"], T["LETTER"], T["LETTER"]


def build_geometry():
    # arena aberta: chao de neve, ceu a 16 cubos, muros externos de rocha
    space(X0, Y0, X1, Y1, ftex=T["SNOW"], wtex=T["ROCK"], sym=False)
    for y in range(48, 80):                              # patio central de neve batida
        for x in range(48, 96):
            S(x, y).ftex = T["PACKED"]

    # Tudo abaixo e descrito no quadrante CLA-oeste e espelhado em x e em y.
    # ---- base (y 16..38)
    block(64, 28, 66, 30, 2, T["CRATE_S"])               # ninho da bandeira
    block(60, 30, 62, 32, 2, T["CRATE_S"])
    block(28, 20, 32, 24, 4, T["CRATE_L"])               # caixas grandes nos cantos da base
    block(28, 24, 30, 26, 2, T["CRATE_S"])               # degrau para subir na caixa grande
    block(44, 18, 48, 22, 4, T["CRATE_L"])
    block(46, 22, 48, 24, 2, T["CRATE_S"])
    solid(36, 30, 38, 32, T["BRICK"])                    # pilar
    block(24, 38, 44, 39, 3, T["BRICK"], T["SNOW"])      # mureta da base com passagens
    block(52, 38, 60, 39, 3, T["BRICK"], T["SNOW"])

    # ---- meio (y 39..63)
    solid(24, 56, 32, 64, T["ROCK"])                     # bloco lateral -> corredores laterais
    solid(36, 46, 38, 48, T["BRICK"])                    # pilares
    solid(52, 42, 54, 44, T["BRICK"])
    block(44, 52, 48, 56, 4, T["CRATE_L"])               # caixa grande com caixa pequena em cima
    block(44, 52, 46, 54, 6, T["CRATE_S"])
    block(32, 40, 34, 42, 2, T["CRATE_S"])
    block(40, 60, 44, 64, 4, T["CRATE_L"])               # caixa sobre o eixo central (8x4 apos espelhar)
    solid(70, 63, 72, 64, T["BRICK"])                    # pilar central 4x2

    # ---- FTB em pixel-art (texto de 17x7 pixels)
    # Centro, em relevo (+1 cubo, da para andar por cima), pixel de 2x2 cubos.
    # Quem vem do lado CLA olha para +y: a direita da tela e -x e o "alto" das letras fica em +y.
    carve_text("FTB", 88, 61, (-1, 0), (0, -1), 2, +1)   # ocupa x 55..88, y 48..61
    # Atras de cada bandeira, rebaixado (-1 cubo), pixel de 1 cubo, legivel por quem
    # defende a bandeira olhando para o muro do fundo (-y: direita da tela = +x).
    carve_text("FTB", 64, 16, (1, 0), (0, 1), 1, -1)     # ocupa x 64..80, y 16..22


# ================================================================ entidades
ents = []


def ent(x, y, z, etype, a1=0, a2=0, a3=0, a4=0):
    ents.append((x, y, z, a1, etype, a2, a3, a4, 0, 0, 0))


def mirrored_points(x, y):
    pts = []
    for px in (x, MX - x):
        for py in (y, MY - y):
            if (px, py) not in pts:
                pts.append((px, py))
    return pts


def item(etype, x, y):
    for px, py in mirrored_points(x, y):
        ent(px, py, S(px, py).floor, etype)


def build_entities():
    # bandeiras (attr1 = angulo x10; attr2 = time). yaw 0 olha para -y, 180 para +y
    ent(72, 24, 0, CTF_FLAG, 1800, TEAM_CLA)
    ent(72, MY - 24, 0, CTF_FLAG, 0, TEAM_RVSF)

    # 8 spawns por time na base, olhando para o centro
    for x, y in [(30, 18), (40, 26), (54, 22), (42, 34)]:
        for px in (x, MX - x):
            ent(px, y, 0, PLAYERSTART, 1800, TEAM_CLA)
            ent(px, MY - y, 0, PLAYERSTART, 0, TEAM_RVSF)

    # spawns FFA para os modos sem time (DM, LSS, OSOK...)
    for x, y in [(40, 50), (58, 44), (72, 40), (34, 66)]:
        for px, py in mirrored_points(x, y):
            ent(px, py, 0, PLAYERSTART, 1800 if py < MY / 2 else 0, TEAM_FFA)

    # Itens. O AssaultCube nao tem armas no chao: a arma primaria (sniper, AR, SMG,
    # shotgun, carabina) e escolhida no spawn. O mapa oferece municao (I_AMMO recarrega
    # a arma primaria), pentes de pistola, granadas, vida, capacete, colete e akimbo.
    item(I_AMMO, 34, 26)          # bases
    item(I_CLIPS, 60, 20)
    item(I_GRENADE, 50, 28)
    item(I_HEALTH, 40, 20)
    item(I_HELMET, 64, 34)
    item(I_AMMO, 36, 52)          # meio
    item(I_GRENADE, 60, 46)
    item(I_HEALTH, 50, 58)
    item(I_HEALTH, 34, 44)
    item(I_AKIMBO, 52, 64)
    item(I_ARMOUR, 66, 64)        # colete no centro, um de cada lado do pilar central
    item(I_AMMO, 60, 64)

    # luzes: grade regular, raio 24 -> mapa bem claro
    for y in range(Y0 + 8, Y1, 16):
        for x in range(X0 + 8, X1, 16):
            ent(x, y, SKYH - 2, LIGHT, 24, 110)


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
    texlists = bytes(range(256)) * 3                # ordem dos slots no editor (permutacao identidade)
    ambient = (105 << 16) | (110 << 8) | 120        # luz ambiente clara, levemente azulada (0xRRGGBB)
    hdr = struct.pack(HEADER_FMT, b"ACMP", MAPVERSION, HEADERSIZE, SFACTOR, len(ents),
                      MAPTITLE.encode("ascii").ljust(128, b"\0"), texlists,
                      -100000, bytes(4), 1, ambient, 0, int(time.time()), bytes(40))
    body = io.BytesIO()
    body.write(hdr)
    for e in ents:
        body.write(struct.pack(ENT_FMT, *e))
    body.write(rlencode(world))
    with gzip.GzipFile(path, "wb", mtime=0) as f:
        f.write(body.getvalue())


def write_cfg(path):
    lines = [
        "// ftb_snow.cfg",
        f"// {MAPTITLE}",
        "// Homenagem ao clan Furia Tatica Brasil (FTB). Gerado por source/dev_tools/mapgen/gen_ftb_snow.py",
        "// O titulo exibido no jogo fica no cabecalho do .cgz: a config de mapa so aceita os comandos",
        "// loadsky, fog, fogcolour, shadowyaw, watercolour, texture*, mapmodel* e mapsound* (config/scontext.cfg).",
        "// Apenas texturas e sons nativos do AssaultCube.",
        "",
        f"loadsky \"{SKYBOX}\"",
        "fog 260",
        "fogcolour 0xD8E4F0",
        "shadowyaw 45",
        "",
        "mapmodelreset",
        "",
        "texturereset",
    ]
    for i, (name, tex) in enumerate(TEXTURES):
        lines.append(f"texture 0 \"{tex}\"    // {i} {name.lower()}")
    lines += ["", "mapsoundreset", "mapsound \"ambience/wind.ogg\" -1", ""]
    with open(path, "w", newline="\n") as f:
        f.write("\n".join(lines))


# ================================================================ validacao
def validate_cfg(path):
    """Confere que toda textura, skybox e som do .cfg existe no repositorio."""
    errors, slots = [], 0
    for line in open(path):
        line = line.split("//")[0].strip()
        m = re.match(r'texture\s+\S+\s+"([^"]+)"', line)
        if m:
            slots += 1
            if not os.path.isfile(os.path.join(ROOT, "packages", "textures", m.group(1))):
                errors.append(f"textura inexistente: {m.group(1)}")
        m = re.match(r'loadsky\s+"([^"]+)"', line)
        if m:
            for side in ("lf", "rt", "ft", "bk", "dn", "up"):
                f = os.path.join(ROOT, "packages", "textures", "skymaps", f"{m.group(1)}_{side}.jpg")
                if not os.path.isfile(f):
                    errors.append(f"skybox inexistente: {f}")
        m = re.match(r'mapsound\s+"([^"]+)"', line)
        if m and not os.path.isfile(os.path.join(ROOT, "packages", "audio", m.group(1))):
            errors.append(f"som inexistente: {m.group(1)}")
    return slots, errors


def read_and_validate(path, nslots):
    """Le o .cgz do jeito que load_world() le e confere estrutura e regras de calcentitystats()."""
    raw = gzip.open(path, "rb").read()
    errors = []
    h = struct.unpack_from(HEADER_FMT, raw, 0)
    head, version, headersize, sfactor, numents, title, texlists = h[:7]
    ambient, flags = h[10], h[11]
    if head not in (b"ACMP", b"CUBE"):
        errors.append("cabecalho invalido")
    if version != MAPVERSION or headersize != HEADERSIZE:
        errors.append(f"versao/headersize inesperados {version}/{headersize}")
    if not 6 <= sfactor <= 10 or numents > 65535:
        errors.append("sfactor/numents fora dos limites")
    for k in range(3):
        if sorted(texlists[k * 256:(k + 1) * 256]) != list(range(256)):
            errors.append("texlist nao e uma permutacao")
    p = headersize
    entities = []
    for _ in range(numents):
        entities.append(struct.unpack_from(ENT_FMT, raw, p))
        p += 16
    ssize = 1 << sfactor
    n = ssize * ssize
    grid = []
    while len(grid) < n:
        if p >= len(raw):
            errors.append("fim de arquivo inesperado nas celulas")
            break
        t = raw[p]
        if t == 255:
            if not grid:
                errors.append("repeticao antes da primeira celula")
                break
            grid += [grid[-1]] * raw[p + 1]
            p += 2
        elif t == SOLID:
            grid.append((SOLID, 0, 0, raw[p + 1], raw[p + 1], 0))
            p += 3
        elif t < 5:
            ty, fl, ce, w, f, c, vd, u, tg = struct.unpack_from("<Bbb6B", raw, p)
            if fl >= ce:
                errors.append("floor >= ceil")
            grid.append((ty, fl, ce, w, f, c))
            p += 9
        else:
            errors.append(f"tipo de celula invalido {t}")
            break
    if len(grid) != n:
        errors.append(f"numero de celulas {len(grid)} != {n}")
    if p != len(raw):
        errors.append(f"{len(raw) - p} bytes sobrando no fim do arquivo")
    if errors:
        return errors
    G = lambda x, y: grid[y * ssize + x]
    # borda do mundo (MINBORD = 2) solida, senao calcmapdims() rejeita o mapa no servidor
    for y in range(ssize):
        for x in range(ssize):
            if (x < 2 or y < 2 or x >= ssize - 2 or y >= ssize - 2) and G(x, y)[0] != SOLID:
                errors.append(f"borda nao solida em {x},{y}")
    # todo slot de textura usado precisa existir no .cfg
    used = {c[3] for c in grid} | {c[4] for c in grid if c[0] != SOLID} | {c[5] for c in grid if c[0] != SOLID}
    if max(used) >= nslots:
        errors.append(f"slot de textura {max(used)} sem 'texture' correspondente no cfg ({nslots} slots)")
    # entidades
    spawns = Counter()
    flagpos = {}
    for e in entities:
        x, y, z, a1, ty, a2 = e[:6]
        if not (X0 <= x < X1 and Y0 <= y < Y1):
            errors.append(f"entidade {ty} fora da arena em {x},{y}")
            continue
        if ty in (PLAYERSTART, CTF_FLAG) or I_CLIPS <= ty <= I_AKIMBO:
            c = G(x, y)
            if c[0] == SOLID or c[1] != 0:
                errors.append(f"entidade {ty} em {x},{y} dentro de solido/caixa/letra")
        if ty == PLAYERSTART:
            spawns[a2] += 1
        if ty == CTF_FLAG:
            if a2 in flagpos:
                errors.append("bandeira duplicada")
            flagpos[a2] = (x, y)
    if spawns[TEAM_CLA] != 8 or spawns[TEAM_RVSF] != 8:
        errors.append(f"esperado 8 spawns por time: {dict(spawns)}")
    if spawns[TEAM_FFA] < 5:
        errors.append("menos de 5 spawns FFA (MINSPAWNS)")
    if set(flagpos) != {TEAM_CLA, TEAM_RVSF}:
        errors.append("precisa de exatamente uma bandeira CLA e uma RVSF")
    elif math.dist(flagpos[0], flagpos[1]) < 24:
        errors.append("bandeiras muito proximas (MINFLAGDISTANCE 24)")
    # simetria: tudo simetrico por rotacao de 180 graus; fora das letras FTB, tambem por espelho
    for y in range(Y0, Y1):
        for x in range(X0, X1):
            a = G(x, y)
            if a[:3] != G(MX - 1 - x, MY - 1 - y)[:3]:
                errors.append(f"geometria sem simetria de rotacao em {x},{y}")
            letter = T["LETTER"] in (a[4], G(MX - 1 - x, y)[4], G(x, MY - 1 - y)[4])
            if not letter and (a[:3] != G(MX - 1 - x, y)[:3] or a[:3] != G(x, MY - 1 - y)[:3]):
                errors.append(f"geometria sem simetria de espelho em {x},{y}")
    items = sorted((e[4], e[0], e[1]) for e in entities if I_CLIPS <= e[4] <= I_AKIMBO)
    if items != sorted((t, MX - x, y) for t, x, y in items) or items != sorted((t, x, MY - y) for t, x, y in items):
        errors.append("itens nao simetricos")
    cla = sorted((e[0], e[1]) for e in entities if e[4] == PLAYERSTART and e[5] == TEAM_CLA)
    rvsf = sorted((e[0], MY - e[1]) for e in entities if e[4] == PLAYERSTART and e[5] == TEAM_RVSF)
    if cla != rvsf:
        errors.append("spawns CLA/RVSF nao simetricos")
    letters = sum(1 for c in grid if c[0] != SOLID and c[4] == T["LETTER"])
    names = {LIGHT: "luzes", PLAYERSTART: "spawns", I_CLIPS: "pentes", I_AMMO: "municao", I_GRENADE: "granadas",
             I_HEALTH: "vida", I_HELMET: "capacete", I_ARMOUR: "colete", I_AKIMBO: "akimbo", CTF_FLAG: "bandeiras"}
    stats = Counter(e[4] for e in entities)
    print(f"{os.path.relpath(path, ROOT)}: \"{title.rstrip(bytes(1)).decode()}\"")
    print(f"  versao {version}, {ssize}x{ssize} cubos, {numents} entidades, ambiente 0x{ambient:06X}, "
          f"{len(raw)} bytes descompactados, {letters} cubos de letra FTB")
    print("  " + ", ".join(f"{names.get(k, k)}={v}" for k, v in sorted(stats.items())))
    print(f"  spawns CLA={spawns[TEAM_CLA]} RVSF={spawns[TEAM_RVSF]} FFA={spawns[TEAM_FFA]}; bandeiras {flagpos}")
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
    print("OK: estrutura binaria, texturas e regras de CTF validadas")


if __name__ == "__main__":
    main()
