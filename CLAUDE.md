# CLAUDE.md

Guia rápido do repositório do AssaultCube (FPS em C++ baseado no Cube Engine).

## Estrutura geral

| Pasta | Conteúdo |
|---|---|
| `source/src/` | Todo o código C++ do cliente e do servidor |
| `source/src/bot/` | IA dos bots |
| `source/include/`, `source/lib/` | Headers e `.lib` pré-compilados para Windows (SDL2, OpenAL, ogg/vorbis, zlib, jpeg, enet) |
| `source/enet/` | Biblioteca de rede ENet |
| `source/vcpp/` | Projeto Visual Studio (`assaultcube.sln` / `assaultcube.vcxproj`) e scripts do instalador (`buildEnv/`) |
| `source/codeblocks/`, `source/xcode/` | Projetos para Code::Blocks e Xcode |
| `config/` | Scripts CubeScript (`.cfg`) do cliente e arquivos de configuração do servidor |
| `bot/` | Dados dos bots: nomes, times, nível de habilidade e waypoints |
| `packages/` | Mapas, modelos, texturas, sons |
| `bin_win32/`, `bin_unix/` | Saída dos binários e DLLs de runtime |
| `docs/` | Referência de comandos (`reference.xml`) e documentação dos bots |

## Armas

- **Status das armas**: tabela `guns[NUMGUNS]` em `source/src/server.h` (~linha 523): dano, tempo de recarga, `attackdelay`, spread, recoil, pente (`magsize`), modo automático etc. Fica no servidor para que o servidor seja a fonte da verdade.
- **Munição e itens**: `ammostats[]` e `powerupstats[]` (vida, capacete, colete) no mesmo arquivo, logo acima.
- **Definições**: `enum GUN_*` e `struct guninfo` / `itemstat` em `source/src/entity.h` (~linhas 59–90).
- **Comportamento no cliente** (tiro, recoil, zoom do sniper, granadas, faca): classes em `source/src/weapon.h` e implementação em `source/src/weapon.cpp`.
- **Validação de tiros/dano no servidor**: `source/src/serverevents.h` e `source/src/server.cpp`.
- **Modelos de HUD**: `source/src/hudgun.h`; arquivos em `packages/models/weapons/`.

Alterar `guns[]` muda o protocolo de jogo: cliente e servidor precisam ser recompilados juntos.

## Física de movimentação

- `source/src/physics.cpp`: colisão, `moveplayer()`, gravidade (`const float gravity = 20.0f` em `moveplayer`), pulo, água, escadas, agachar, voo no modo edição e `physicsframe()` (passo de tempo da física).
- Velocidade base do jogador: `maxspeed = 16.0f` no construtor de `playerent` em `source/src/entity.h` (~linha 462); raio e altura dos olhos ficam no mesmo lugar.
- **Atenção**: `physics.cpp` tem uma armadilha anti-speedhack (`if(pl->maxspeed-16.0f>0.5f) pl += 0xF0F0;`) que corrompe o ponteiro, e o jogo trava, se `maxspeed` passar de 16. Ao mudar a velocidade, ajuste os dois lugares.
- Estruturas `physent`/`dynent`: `source/src/entity.h`; geometria: `source/src/geom.h`.

## Bots

- Código: `source/src/bot/`
  - `botmanager.cpp`: criação e remoção de bots (`addbot`, `addnbot`, `kickbot`), carga de nomes, times e skills.
  - `bot_ai.cpp`, `ac_bot_ai.cpp`: tomada de decisão, mira e combate (`ac_*` = específico do AssaultCube).
  - `bot_waypoint.cpp`: navegação e A*; `bot_util.cpp`: utilitários.
- Dados: `bot/bot_skill.cfg` (tempo de reação, precisão e velocidade de mira por nível), `bot/bot_names.txt`, `bot/bot_teams.txt`, `bot/waypoints/*.wpt` (um por mapa).
- Menus: `config/menus_bot.cfg`. Documentação: `docs/cube_bot-readme.txt`.
- Bots rodam só no cliente (modos offline); o servidor dedicado não os executa.

## Regras do servidor

- Código: `source/src/server.cpp` (lógica principal), `server.h` (estruturas, tabelas de armas/itens), `serverchecks.h` (AFK, fogo amigo, anti-cheat), `serverevents.h`, `servercontroller.h`, `serverfiles.h` (leitura dos arquivos de config, blacklist, palavrões), `serveractions.h` e `vote.h` (votações), `serverms.cpp` (master server). Modos de jogo: `enum GMODE_*` em `source/src/protocol.h`.
- Configuração em `config/`:
  - `servercmdline.txt`: parâmetros de linha de comando (porta, máximo de clientes, senhas, permissões de voto `-P`/`-M`). Use `-Cconfig/servercmdline.txt`.
  - `serverparameters.cfg`: parâmetros relidos a cada minuto (autenticação, rotação de mapas etc.).
  - `maprot.cfg`: rotação de mapas e modos, tempo de partida, mínimo/máximo de jogadores.
  - `admin.cfg` / `serverpwd.cfg`: senhas de admin; `serverblacklist.cfg`: IPs banidos; `nicknameblacklist.cfg`, `forbidden.cfg`: filtros de nomes e de chat; `motd_en.txt`, `serverinfo_en.txt`: mensagens.
- Scripts de inicialização: `server.sh`, `server.bat`, `server_wizard.*`.

## Mapas (.cgz)

- Formato: `gzip(header 980 bytes | entidades 16 bytes cada | células sqr em RLE)`, versão 10. Leitura e escrita em `source/src/worldio.cpp` (`load_world`, `save_world`, `rlencodecubes`); structs em `world.h` (`header`, `sqr`) e `entity.h` (`persistent_entity`, tipos de entidade). O `attr1` de spawn, bandeira e itens é gravado ×10 (`entscale` em `server.h`).
- O `.cfg` de mapa só aceita `loadsky`, `fog`, `fogcolour`, `shadowyaw`, `watercolour`, `texture*`, `mapmodel*` e `mapsound*` (`config/scontext.cfg`); o título fica no cabeçalho do `.cgz`.
- Geradores em `source/dev_tools/mapgen/` (só biblioteca padrão; `--check` revalida o arquivo existente): `gen_ftb_snow.py` → `packages/maps/ftb_snow.{cgz,cfg}` `gen_ftb_poolday.py` → `packages/maps/ftb_poolday.{cgz,cfg}` e `gen_ftb_warzone.py` → `packages/maps/ftb_warzone.{cgz,cfg}` (CTF 8v8; encostas FHF com `TAGCLIP`; o gerador confere que as encostas não abrem visadas novas). Em servidor 8v8 use `-c16` e `maxteamsize:8` na `maprot.cfg`.
- Água: um único nível por mapa (`waterlevel` no cabeçalho, ×10 na versão 10); piscina = chão abaixo dele. A cor da água também fica no cabeçalho (`watercolor`), porque `watercolour` no `.cfg` só vale no modo edição.
- Mapas novos precisam de exceção no `.gitignore` (`packages/maps/*.cgz` e `*.cfg` são ignorados).
- Não existem armas no chão: a arma primária é escolhida no spawn; os mapas só têm itens (`I_AMMO`, `I_CLIPS`, `I_GRENADE`, `I_HEALTH`, `I_HELMET`, `I_ARMOUR`, `I_AKIMBO`).

## Build

- **Linux**: `cd source/src && make && make install` (binários em `bin_unix/`). CI: `.github/workflows/build-linux64.yml` (manual).
- **Windows**: `source/vcpp/assaultcube.sln`, configuração `Release|Win32` → `bin_win32/ac_client.exe`; `Standalone|Win32` → `ac_server.exe`. Veja `source/vcpp/README_VS_compiling.txt`. CI: `.github/workflows/build.yml` compila o cliente a cada push na `master` e publica o `.exe` em Artifacts.
- `#define PRODUCTION` em `source/src/cube.h` (comentado por padrão) liga o modo de release.
