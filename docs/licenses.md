# Licenças e redistribuição

O que o Ombro redistribui e sob quais licenças.

## O Ombro

O Ombro é distribuído sob a **licença MIT** ([LICENSE](../LICENSE), © 2026 Ombro Screen contributors). O texto vai
também dentro do app (`Contents/Resources/licenses/OMBRO-LICENSE.txt`), junto dos avisos de terceiros.

Com uma licença permissiva, o Ombro.app não embarca a biblioteca GPL da tela (abaixo).

## A biblioteca da tela (turing-smart-screen-python, GPL-3.0)

Não vai no Ombro.app. No Mac, a revisão A (a Turing de 3,5") é atendida pelo `usb_direto.py`, que é código do
próprio Ombro e fala com o endpoint USB sem a biblioteca. As outras revisões continuam funcionando pelo Ombro do
repositório, com a biblioteca clonada à parte, como antes (README, seção 1). Rodar a biblioteca em outro processo não
foi usado como justificativa para embarcá-la: ela simplesmente não é distribuída.

O `usb_direto.py` foi escrito do zero: ele repete os nomes dos métodos que a `saida.TelaUSB` chama (para trocar uma
classe pela outra) e os valores do protocolo da tela (comandos e orientações), mas não copia código da
`lcd_comm_rev_a.py`. O `saida.py` só importa a biblioteca quando ela foi clonada à parte, no uso pelo repositório; no
app ela não existe e esse caminho não roda.

## A TURZX 5,2" (`tur_usb.py`)

Também é código do próprio Ombro. Ele usa **fatos** do protocolo publicados num documento de um repositório GPL-3.0 e
no README de um repositório MIT, sem copiar texto ou código deles e sem executar nada de lá; as fontes, os commits e
os limites estão em [protocolo-tur-usb.md](protocolo-tur-usb.md). Não houve avaliação jurídica formal.

## O desenho do mascote

O contorno antigo do cloud (`dados_cloud.py`) tinha sido medido num desenho de terceiros (a "KEY de formas dos
avatares do Grok Bot"). Ele **saiu do projeto**, e com ele o ícone do app e o da Menu Bar que vinham dele. O
mascote agora é um avatar, e o padrão é o **Ombro Cloud**, desenhado do zero para o Ombro, como os outros oito
da coleção ([avatars.md](avatars.md)). O ícone do app, o da Menu Bar e a marca da barra lateral são gerados dele
(`app/scripts/gen_tray_icon.py`).

Na **telinha**, o movimento e o desenho do mascote vêm da biblioteca
[mascotinhos](https://github.com/GilsonB12/mascotinhos) (MIT, © 2026 Jonas Timbaúba, João Vitor Lima e Gilson
Bezerra), que nasceu do `mascote.py` do Ombro. O `NOTICE` dela lista as partes derivadas do Ombro Screen, com o aviso
dele, e ela traz a JetBrains Mono Bold (OFL-1.1, com o texto da licença). O wheel vai no Ombro.app com a versão e o
hash fixados em `app/backend/requirements.lock`, e o build copia `LICENSE`, `NOTICE` e `OFL.txt` dele para os avisos
de terceiros (e falha se faltar algum).

No **Ombro.app**, o desenho e o movimento dos avatares também vêm do mascotinhos, pelo pacote npm `mascotinhos`
(a mesma biblioteca para JavaScript, versão fixada no `app/package-lock.json`); o build copia o `LICENSE` e o `NOTICE`
dele para os avisos de terceiros. As formas Bolota, Broto e Fantasma (`avatars/defs/`) vêm das formas de exemplo dele.

O **formato** dos avatares é o do [open-bot-avatar](https://github.com/DominikScholz/open-bot-avatar) (MIT, © 2026
Dominik Scholz), o contrato v1. O motor dele foi o do app até a troca pelo mascotinhos e não vai mais no Ombro.app.
Da galeria do projeto, nada foi usado: os avatares são próprios.

## O que vai dentro do Ombro.app

A cada build, `app/scripts/build_backend.py` monta `Contents/Resources/licenses/` com o `THIRD_PARTY_NOTICES.md`
(cada componente, a versão e a licença) e o texto da licença de cada um, tirado do próprio pacote. O build falha se
um componente não tiver texto. No app: Ajustes > Sobre > Avisos de terceiros.

| Grupo | Licenças | Observações |
| --- | --- | --- |
| CPython 3.14 (python-build-standalone) | PSF-2.0 | |
| O que o python-build-standalone liga no CPython | OpenSSL 3 (Apache-2.0), SQLite (domínio público), expat, libffi (MIT), mpdecimal (BSD-2), liblzma (0BSD), bzip2, ncurses (X11), libedit, libuuid, zstd (BSD-3), zlib e zlib-ng (Zlib) | o `LICENSE.txt` do CPython não traz esses avisos: os textos vêm da distribuição "full" da mesma release e ficam em `app/backend/licenses/python-build-standalone/` (origem e hash em `ORIGEM.txt`). Os do tkinter (Tcl, Tix, X11) ficam de fora, porque o build remove o tkinter |
| Pillow | MIT-CMU | o arquivo de licença dele cobre as bibliotecas de imagem que o wheel embute (FreeType, libjpeg-turbo, libpng, libtiff, libwebp, HarfBuzz, OpenJPEG, LittleCMS, Brotli, libavif, zlib-ng, libxcb…) |
| numpy | BSD-3-Clause e outras permissivas | o wheel traz OpenBLAS (BSD-3), libgfortran e libgcc_s (GPL-3.0 com a exceção de runtime do GCC, que permite a redistribuição) e libquadmath (LGPL-2.1-or-later) |
| libusb 1.0.30 (via libusb-package) | LGPL-2.1-or-later | biblioteca dinâmica, sem modificação; o texto completo da LGPL-2.1 vai junto (`app/backend/licenses/LGPL-2.1.txt`, da gnu.org) e o código-fonte está em <https://github.com/libusb/libusb> |
| mascotinhos (o desenho do mascote da telinha) | MIT; a JetBrains Mono Bold que vem nele, OFL-1.1 | `LICENSE`, `NOTICE` (as partes derivadas do Ombro Screen) e `OFL.txt` vão em `python/mascotinhos/licenses/` |
| PyCryptodome 3.24.1 (só o DES do formato de pacote da TURZX 5,2") | BSD-2-Clause em parte, domínio público em parte | wheel `abi3 universal2` com hash fixado; o `LICENSE.rst` e o `AUTHORS.rst` dele vão em `python/pycryptodome/`; os testes internos (`Crypto/SelfTest`) não vão |
| psutil, pyusb, pyserial | BSD-3-Clause | o wheel do pyserial não traz o texto: o build gera o BSD-3 padrão com o copyright do próprio pyserial |
| importlib_resources, libusb-package | Apache-2.0 | |
| 249 crates Rust do app | MIT, Apache-2.0, BSD, Zlib, Unicode-3.0, MPL-2.0 (5 crates do Servo) | nenhum GPL/LGPL/AGPL; os 18 que não publicam o arquivo de licença recebem o texto padrão da licença declarada, com os autores do Cargo.toml |
| React, React DOM, scheduler, @tauri-apps/api | MIT; Apache-2.0 ou MIT | |
| mascotinhos (npm, o desenho e o movimento dos avatares no app) | MIT | `LICENSE` e `NOTICE` do pacote; o formato dos avatares (`avatars/`) é o do open-bot-avatar (MIT), que não vai mais no app |
| Lucide (ícones da interface) | ISC | |
| JetBrains Mono (fonte da telinha e dos extras de texto do mascote no app) | OFL-1.1 | a de `fontes/` (Regular, Medium e Bold), a Bold na interface do app (o mesmo arquivo de `fontes/`, sem modificação, por `@font-face` local em `app/src/styles/base.css`) e a Bold dentro do mascotinhos (o mesmo arquivo da Bold de `fontes/`, versão 2.304; um teste confere) |

Conferir de novo depois de mudar dependências: rodar o build (ele refaz a lista) e, para os crates,
`cargo tree -e normal --target aarch64-apple-darwin` dentro de `app/src-tauri`.

## O que não vai

O `macmon` (opcional, do Homebrew) não é redistribuído: se estiver instalado, o Ombro o usa. O Homebrew, o Xcode e as
ferramentas de build também não.
