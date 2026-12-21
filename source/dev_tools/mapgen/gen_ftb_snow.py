#!/usr/bin/env python3
"""
Gerador do mapa ftb_snow (AssaultCube, formato .cgz versao 10).

Mapa do clan Furia Tatica Brasil (FTB): arena de neve aberta e simetrica no estilo
dos mapas fy_ (quatro grandes blocos octogonais em volta de uma cruz central, muretas
de cobertura, plataformas laterais e fileiras de itens nos spawns), feita para CTF 8v8.
Usa apenas texturas e sons nativos do jogo.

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
SFACTOR = 7                      # grade de 128 x 128 cubos
SSIZE = 1 << SFACTOR
X0, X1 = 32, 112                 # area jogavel em x: [32, 112) -> 80 cubos
Y0, Y1 = 16, 112                 # area jogavel em y: [16, 112) -> 96 cubos
MX, MY = 144, 128                # espelho de celula: x -> MX-1-x ; de ponto (entidade): x -> MX-x
SKYH = 16                        # altura do ceu, dos muros externos e dos blocos (jogador ~4.5)

# ---------------------------------------------------------------- texturas nativas (ordem = slots do .cfg)
TEXTURES = [
    ("SKY",     "toca/snow1.jpg"),                           # 0: slot reservado ao ceu
    ("LIQUID",  "toca/ice1.jpg"),                            # 1: slot reservado a agua (nao usada)
    ("SNOW",    "makke/snow.jpg"),                           # 2: chao de neve
    ("PACKED",  "toca/snow1.jpg"),                           # 3: neve pisada na cruz central
    ("WALL",    "toca/greybricks.jpg"),                      # 4: muros externos
    ("BLOCK",   "noctua/wall/brick02.jpg"),                  # 5: blocos octogonais
    ("FROST",   "toca/frozenground2.jpg"),                   # 6: muretas e plataformas com neve
    ("CRATE_L", "craig_fortune/crates/light_weathered.jpg"), # 7: caixa grande (128px = 4 cubos)
    ("CRATE_S", "zastrow/2wood_crate_02.jpg"),               # 8: caixa pequena (64px = 2 cubos)
]
T = {name: i for i, (name, _) in enumerate(TEXTURES)}


# ================================================================ geometria
class Sqr:
    __slots__ = ("type", "floor", "ceil", "wtex", "ftex", "ctex", "vdelta", "utex", "tag")

    def __init__(self):
        self.type, self.floor, self.ceil = SOLID, 0, SKYH
        self.wtex = self.utex = T["WALL"]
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


def block(x0, y0, x1, y1, height, tex, toptex=None):
    """Bloco elevado (caixa, mureta, plataforma): celula SPACE com chao alto; as faces usam wtex."""
    space(x0, y0, x1, y1, floor=height, ftex=tex if toptex is None else toptex, wtex=tex)


def octagon(x0, y0, x1, y1, chamfer, tex):
    """Bloco solido octogonal: retangulo com os 4 cantos chanfrados a 45 graus.
    Na diagonal ficam cubos CORNER, cada um com dois vizinhos solidos (lado de dentro),
    que e o que o renderizador e a fisica esperam (worldrender.cpp, physics.cpp)."""
    for x0_, y0_, x1_, y1_ in mirror_rects(x0, y0, x1, y1):
        for y in range(y0_, y1_):
            for x in range(x0_, x1_):
                d = min(x - x0_, x1_ - 1 - x) + min(y - y0_, y1_ - 1 - y)
                s = S(x, y)
                if d < chamfer - 1:
                    continue
                s.wtex = s.utex = tex
                s.type = SOLID if d > chamfer - 1 else CORNER


def build_geometry():
    # arena aberta: chao de neve, ceu a 16 cubos, muro externo de pedra
    space(X0, Y0, X1, Y1, ftex=T["SNOW"], wtex=T["WALL"], sym=False)
    space(68, Y0, 76, Y1, ftex=T["PACKED"], sym=False)      # cruz central de neve pisada
    space(X0, 60, X1, 68, ftex=T["PACKED"], sym=False)

    # Tudo abaixo e descrito no quadrante sudoeste (lado CLA) e espelhado em x e em y.
    # ---- quatro grandes blocos octogonais em volta da cruz central (corredores de 8 cubos)
    octagon(42, 36, 68, 60, 6, T["BLOCK"])

    # ---- muretas de cobertura saindo dos blocos em direcao as bases
    block(60, 28, 62, 36, 3, T["FROST"])
    block(42, 32, 50, 34, 3, T["FROST"])

    # ---- plataformas junto aos muros laterais, com escada nas duas pontas
    block(X0, 44, X0 + 4, 64, 4, T["FROST"])
    for i in range(4):                                       # degraus de 1 cubo (sobe andando)
        block(X0, 40 + i, X0 + 4, 41 + i, i + 1, T["FROST"])

    # ---- caixas
    block(36, 22, 40, 26, 4, T["CRATE_L"])                   # canto da base
    block(40, 22, 42, 24, 2, T["CRATE_S"])                   # degrau para subir na caixa grande
    block(66, 26, 68, 28, 2, T["CRATE_S"])                   # cobertura no fundo da base
    block(38, 50, 40, 52, 2, T["CRATE_S"])                   # corredor lateral
    block(50, 62, 54, 66, 4, T["CRATE_L"])                   # cruz central (8x4 ao espelhar)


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
    # bandeiras em cantos opostos na diagonal (attr1 = angulo x10; attr2 = time):
    # CLA no canto sudoeste, RVSF no canto nordeste (rotacao de 180 graus, justo para os dois).
    # A captura cruza o mapa na diagonal, contornando os blocos. yaw 0 olha para -y, 90 para +x.
    ent(35, 18, 0, CTF_FLAG, 1350, TEAM_CLA)
    ent(MX - 35, MY - 18, 0, CTF_FLAG, 3150, TEAM_RVSF)

    # 8 spawns por time na base, olhando para o centro
    for x, y in [(44, 19), (54, 21), (48, 28), (38, 30)]:
        for px in (x, MX - x):
            ent(px, y, 0, PLAYERSTART, 1800, TEAM_CLA)
            ent(px, MY - y, 0, PLAYERSTART, 0, TEAM_RVSF)

    # spawns FFA para os modos sem time (DM, LSS, OSOK...)
    for x, y in [(38, 56), (72, 42), (56, 64), (38, 36)]:
        for px, py in mirrored_points(x, y):
            ent(px, py, 0, PLAYERSTART, 1800 if py < MY / 2 else 0, TEAM_FFA)

    # Itens. O AssaultCube nao tem armas no chao: a arma primaria (sniper, AR, SMG,
    # shotgun, carabina) e escolhida no spawn. Como as fileiras de armas do fy_snow,
    # cada base tem fileiras de itens: municao (recarrega a arma primaria), granadas,
    # capacete, vida e pentes de pistola.
    for etype, x in [(I_AMMO, 46), (I_AMMO, 50), (I_GRENADE, 54), (I_HELMET, 58)]:
        item(etype, x, 31)
    for etype, x in [(I_HEALTH, 50), (I_CLIPS, 56)]:
        item(etype, x, 25)
    item(I_GRENADE, 38, 40)       # corredores laterais
    item(I_HEALTH, 38, 58)
    item(I_AKIMBO, 39, 64)
    item(I_HEALTH, 72, 48)        # cruz central
    item(I_AMMO, 62, 64)
    item(I_ARMOUR, 72, 64)        # colete no centro exato (unico)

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
        "// Mapa do clan Furia Tatica Brasil (FTB). Gerado por source/dev_tools/mapgen/gen_ftb_snow.py",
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
            if c[0] in (SOLID, CORNER) or c[1] != 0:
                errors.append(f"entidade {ty} em {x},{y} dentro de bloco/caixa")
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
    # simetria de espelho em x e em y (tipo, chao e teto de cada celula)
    for y in range(Y0, Y1):
        for x in range(X0, X1):
            a = G(x, y)[:3]
            if a != G(MX - 1 - x, y)[:3] or a != G(x, MY - 1 - y)[:3]:
                errors.append(f"geometria assimetrica em {x},{y}")
    # cubos CORNER precisam de exatamente dois vizinhos solidos em L
    corners = 0
    for y in range(1, ssize - 1):
        for x in range(1, ssize - 1):
            if G(x, y)[0] == CORNER:
                corners += 1
                l, r, u, d = (G(x - 1, y)[0] == SOLID, G(x + 1, y)[0] == SOLID,
                              G(x, y - 1)[0] == SOLID, G(x, y + 1)[0] == SOLID)
                if not ((l != r) and (u != d)):
                    errors.append(f"CORNER mal apoiado em {x},{y}")
    items = sorted((e[4], e[0], e[1]) for e in entities if I_CLIPS <= e[4] <= I_AKIMBO)
    if items != sorted((t, MX - x, y) for t, x, y in items) or items != sorted((t, x, MY - y) for t, x, y in items):
        errors.append("itens nao simetricos")
    cla = sorted((e[0], e[1]) for e in entities if e[4] == PLAYERSTART and e[5] == TEAM_CLA)
    rvsf = sorted((e[0], MY - e[1]) for e in entities if e[4] == PLAYERSTART and e[5] == TEAM_RVSF)
    if cla != rvsf:
        errors.append("spawns CLA/RVSF nao simetricos")
    names = {LIGHT: "luzes", PLAYERSTART: "spawns", I_CLIPS: "pentes", I_AMMO: "municao", I_GRENADE: "granadas",
             I_HEALTH: "vida", I_HELMET: "capacete", I_ARMOUR: "colete", I_AKIMBO: "akimbo", CTF_FLAG: "bandeiras"}
    stats = Counter(e[4] for e in entities)
    print(f"{os.path.relpath(path, ROOT)}: \"{title.rstrip(bytes(1)).decode()}\"")
    print(f"  versao {version}, {ssize}x{ssize} cubos, {numents} entidades, ambiente 0x{ambient:06X}, "
          f"{len(raw)} bytes descompactados, {corners} cubos de canto chanfrado")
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
