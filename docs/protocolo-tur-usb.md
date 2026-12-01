# TURZX 5,2" (TUR_USB): protocolo, fontes e o que falta comprovar

**Estado: suporte experimental, com observações em tela física e pendências.** Foram
[observados numa tela física](#confirmado-pelo-tech-lead-uso-integrado) a exibição do JPEG enviado pelo comando 101, os
quatro layouts, os Mascotinhos com os estados e as animações, a reconexão e a troca entre a 5,2" e a 3,5". Há também um
aceite do [app 0.9.0-beta.4 instalado](#confirmado-pelo-tech-lead-app-090-beta4-instalado) numa TURZX, sem modelo nem
revisão física registrados. O que falta está em [o que continua pendente](#o-que-continua-pendente). Os testes
automatizados usam um transporte falso.

Três coisas diferentes, que não se confundem aqui:

| | O que se sabe |
| --- | --- |
| **Recebimento (ACK)** | a tela respondeu 512 bytes com o eco do comando. É só isto que o driver verifica |
| **Decodificação** | a tela entendeu os bytes da imagem. Nenhuma resposta conhecida diz isso |
| **Exibição** | a imagem apareceu. Só alguém olhando a tela sabe |

Na interface e no `display.status`, "conectada" quer dizer que a tela responde, não que a imagem foi vista.

## O aparelho

| Dado | Valor | De onde vem |
| --- | --- | --- |
| VID:PID | `1cbe:0050` | lido dos descritores USB da tela, nesta investigação (leitura do registro do macOS) |
| Interface 0 | do fabricante (classe `0xFF`) | idem |
| Endpoints | bulk OUT `0x01` e IN `0x81` (512 bytes) | idem |
| `bcdDevice` | `0000` (a revisão e o firmware não aparecem) | idem |
| Resolução | 720×1280 em pé (1280×720 deitada) | página do fabricante e a tabela da fonte A; **a tela não informa** |

O Ombro só escolhe a tela se o VID:PID, a classe da interface 0 e os dois endpoints bulk conferirem. A leitura dos
descritores não abre o aparelho nem transmite nada.

## Fontes

Consultadas em 2026-11-29. Só documentos, metadados e comentários públicos: **nenhum código de terceiros foi aberto,
copiado, portado, embutido ou executado**.

| | Fonte | Licença do repositório | Como foi usada |
| --- | --- | --- | --- |
| A | <https://github.com/slipalison/bezel>, commit `3f6144f`, `docs/reverse-engineering/protocol-turing-usb.md` | GPL-3.0 | só fatos (campos, comandos, valores cifrados de referência). O documento se declara de confiança estática, sem captura de um aparelho, e cita como origem código GPL e o app do fabricante |
| B | <https://github.com/phstudy/turing-smart-screen-cli>, commit `d961aa4`, `README.md` | MIT | confirmação do pacote e da cifra. Relata pacotes iguais byte a byte aos do app do fabricante e medições numa tela de 8,8" (`1cbe:0088`, firmwares 0008 e 0015) |
| C | Vetores de teste do DES (FIPS 46 e FIPS 81) | públicos | conferem a cifra usada |
| D | <https://github.com/jijiechen/turing-monitor>, commit `f1b1380`, `README.md` e `docs/PROTOCOL.md` | MIT | **declara teste numa tela de 5,2" real** (macOS em Apple Silicon): relata que o 102 é confirmado "sem efeito visível" nela e recomenda o 101; cerca de 8 quadros por segundo com JPEG de ~30 KB. Dá o vetor do pacote do 101 usado nos testes |
| E | <https://github.com/xushouzun/TurzxOpenSource>, commit `3268dc3`, `docs/win207-protocol.md` e `docs/compatibility.md` | MIT | especifica o 102 como PNG **RGBA** numa camada sobreposta e diz que o status da resposta ao 101 **não é definido de forma uniforme**; lista o `1cbe:0050` como 720×1280. Não encontrei nele declaração de teste na 5,2" |
| F | <https://github.com/sjcsoftware/turzx-linux>, commit `c3a1131`, `docs/protocol.md` | GPL-3.0 | só referência factual. Verificado numa 9,2" (firmware `turzx_0001_0015`): PNG precisa ser RGBA; o 101 vai para a camada base; um pacote vazio segue cada resposta |
| G | <https://github.com/syntensa/libre-panel>, commit `cb90216`, `docs/protocol/turzx-usb.md` | GPL-3.0 | só referência factual. Usa JPEG na 5,2" com base na fonte D e marca a 5,2" como **não verificada**: não é uma confirmação independente |

Entre as fontes, só a D relata teste na 5,2" (`1cbe:0050`). Limites dela: um único autor, os commits são todos de um dia, não há
fotos nem registros, ela diz ter conferido o protocolo contra um projeto GPL, e o histórico tem um commit que remove
descrições de como o protocolo foi obtido. Do que ela relata, um JPEG pelo 101 apareceu numa tela
física; que o 102 não tenha efeito visível não foi confirmado (ver os testes físicos).

**Origem independente.** O texto do driver, a estrutura, os nomes, o tratamento de erros e os testes são do Ombro; do
que vem de fora ficam apenas valores que a tela exige (números de comando, posições de campos, a chave fixa). Isto
descreve o procedimento; **não é uma avaliação jurídica**, que não foi feita.

## Pacote

Cada comando é um envio bulk de um pacote de 512 bytes, seguido (quando há imagem) dos bytes dela **em claro**.

Cabeçalho em claro, 500 bytes:

| Bytes | Conteúdo |
| --- | --- |
| 0 | comando |
| 1–3 | `00 1a 6d` |
| 4–7 | milissegundos desde a meia-noite local, little-endian |
| 8–495 | argumentos (inteiros big-endian); o resto, zero |

Pacote: o cabeçalho com preenchimento PKCS#7 até 504 bytes (`04 04 04 04`), cifrado em **DES-CBC com chave e IV
iguais a `slv3tuzx`** (PyCryptodome); depois seis zeros e `a1 1a`. A cifra não protege nada: é o formato esperado.

Resposta: 512 bytes sem cifra, com o comando repetido no byte 0. Depois dela, o Ombro lê e descarta até 5 respostas
sobrando (100 ms de espera cada).

## Comandos usados

| Comando | Para quê | Argumentos | Resposta exigida |
| --- | --- | --- | --- |
| 10 | sincronizar (ao abrir); o texto em `[8..39]` é guardado como versão | — | 512 bytes, byte 0 = 10 |
| 101 | enviar um quadro em JPEG | `[8..11]` tamanho | 512 bytes, byte 0 = 101; **o status não é exigido** |
| 14 | brilho, 0–100 | `[8]` valor | **desligado**: ver abaixo |

O comando 102 (PNG) **não é usado no envio de imagem**; o código só o mantém para os vetores de teste da cifra. Nunca
são montados (o módulo recusa): reiniciar (11), desligar (12), girar pela tela (13), parar a reprodução (111, 112),
gravar ajustes (125), modo monitor (150), armazenamento, vídeo e firmware.

### Por que JPEG pelo 101

- No primeiro teste físico, um PNG pelo 102 foi confirmado (eco e 200) e não foi visualmente percebido.
- A fonte D relata, numa 5,2", que o 102 não tem efeito visível, e recomenda o 101.
- No segundo teste, um JPEG pelo 101 apareceu.
- Pelas fontes E e F, o 102 é uma camada sobreposta que pede PNG RGBA; o PNG enviado era RGB. **O motivo da falha não
  está determinado** (o comando, o formato do PNG ou outro); ver a hipótese nos testes físicos.
- A fonte A relata, por análise estática, que o app do fabricante envia tema parado em JPEG pelo 101.

### O JPEG

Baseline (SOF0, nunca progressivo), 8 bits, 3 componentes, 4:2:0, 720×1280, sem redimensionar. Qualidade 90; se passar
de 512 KiB, 85, 75, 65 e 50, a primeira que couber; senão o quadro é recusado e nada é enviado. Cada quadro é **um**
envio: o pacote cifrado seguido dos bytes do JPEG.

### A resposta ao 101

Exigidos: 512 bytes e o eco do 101. Sem resposta, resposta de outro tamanho ou eco de outro comando é erro, e o Ombro
reconecta. **O 200 não é exigido** nesse comando: pela fonte E o status não é uniforme, e recusar uma resposta sem ele
poderia derrubar uma tela que está mostrando a imagem. O custo: uma recusa informada só pelo status passa
despercebida. Por isso os 16 primeiros bytes ficam em `TelaTurUsb.ultima_resposta`, vão no texto dos erros e aparecem
no log de depuração (`ombro.usb`) na primeira vez e quando o status muda.

Os limites de tempo continuam em 2 s (a fonte E usa 10 s na escrita e 5 s na leitura). Nos testes físicos as respostas
chegaram dentro deles; um quadro que a tela demore mais para aceitar vira erro e reconexão.

## Escolhas conservadoras e divergências

| Assunto | Fontes | O Ombro |
| --- | --- | --- |
| Onde vem o 200 | A: byte 8 (113: byte 1); B e F: byte 1 | no 101, não exigido; no 14, no 1 ou no 8 |
| Preenchimento | A: o app do fabricante usa PKCS#7, outro programa usa zeros; B e D: PKCS#7 | PKCS#7 |
| Brilho | A, D e F: 0–102; B: 0–100 | 0–100, e **não transmitido** |
| Tamanho da imagem | A, D e F: até 1 MiB; B: acima de 512 KB o programa divide | JPEG até 512 KiB |
| Rotação | A: o comando 13 talvez seja gravado na tela; D: sem efeito visível | o Ombro gira o quadro no computador |
| Deitada | F: 90° horário numa 9,2"; sem registro específico do sentido nesta tela | quadro 1280×720 girado 90° no sentido horário; "Girar 180°" usa o anti-horário |
| `set_configuration` | A: o app do fabricante não usa; outro programa usa | não é chamado; sem reset e sem transferências de controle próprias (o pyusb pode consultar a configuração ativa) |

**Brilho:** `tur_usb.BRILHO_COMPROVADO = False`. Enquanto for assim, o comando 14 não sai, um pedido de brilho é
recusado e a página Tela diz que o brilho não pode ser ajustado nesta tela. Ligar isso depende de um teste físico.

## Comportamento com as telas (`telas.py`)

1. Havendo um `1cbe:0050` com os descritores esperados, é ele, mesmo com a 3,5" plugada. Dois iguais: o de menor
   barramento e endereço.
2. Senão, a tela de sempre (revisão A pelo USB direto, ou a revisão configurada).
3. Senão, nenhuma: o monitoramento e a prévia continuam.

- Falha ao abrir ou enviar à 5,2": o erro aparece no status e o Ombro tenta **a mesma** a cada 3 s. A 3,5" só assume
  quando a 5,2" sai do USB. Descritores inesperados: o aparelho não é escolhido, a 3,5" pode ser usada e o status traz
  o aviso. Falta de uma dependência: erro na 5,2", sem troca.
- Trocar de tela não reinicia nada: só a saída muda; preferências, histórico e sessões ficam.
- `--transporte serial` (ou `transporte: serial` no arquivo) usa só a tela de sempre, sem procurar a 5,2".
- Cada envio e resposta tem limite de 2 s. Um quadro é um envio inteiro: ele não é interrompido no meio.
- Quadro igual ao anterior não é reenviado.

## Diagnóstico de tempos (desenvolvimento)

Instrumentação **temporária**, para medir a estabilidade numa sessão física. **Desligada por padrão**: sem a variável
abaixo, nada é medido nem guardado. A distribuição não a define (nem o LaunchAgent, nem o app).

```bash
OMBRO_DIAGNOSTICO_TEMPOS=1 .venv/bin/python3 tela.py --usb
```

Só o valor `1` liga. Vale para o processo iniciado assim, a partir do checkout; o serviço instalado precisa estar parado
(uma instância só), e parar ou iniciar o serviço pede autorização. A cada 60 s, e uma última vez ao encerrar com
`Ctrl+C`, sai um resumo no log (`ombro.diagnostico`, no terminal) com:

| Linha | O que é |
| --- | --- |
| cabeçalho | voltas/s com a tela pronta; quadros/s **confirmados** pela 5,2" (o FPS efetivo: ACK, não exibição); enviados, iguais ao anterior (não reenviados), erros de envio e voltas sem tela |
| `desenho_ms` | desenhar um quadro |
| `jpeg_ms`, `jpeg_bytes` | converter e codificar o JPEG (as tentativas de qualidade incluídas) e o tamanho |
| `usb_escrita_ms`, `usb_resposta_ms` | a escrita do pacote com o JPEG e a leitura da resposta |
| `usb_dreno_ms` | as leituras do que sobra, incluído o limite de 100 ms quando a leitura volta vazia |
| `trabalho_ms` | a volta do laço sem a espera (coleta, hardware, desenho, rotação e envio) |
| `ciclo_ms` | do começo de uma volta ao da seguinte, as duas com a tela pronta (a espera incluída) |

- Cada linha traz `n`, `p50` e `p95` das amostras da janela, pelo posto mais próximo (sempre um valor medido). Guardam-se
  na memória as últimas 2048 por etapa; se passar, a linha diz de quantas são os percentis.
- Os percentis valem **por janela**; não há um p50 ou p95 dos 15 minutos inteiros.
- `jpeg_*`, `usb_*` e os contadores de quadros são só da 5,2" e do comando 101 (o sync não entra). Com a 3,5", só as
  linhas do laço têm amostras; para comparar, medir com uma tela só.
- Um envio que falha não gera amostra das etapas que não terminaram; ele conta em "erros de envio".
- O log leva só nomes fixos e números: nenhuma imagem, texto ou identificador de sessão, ou bytes enviados.
- Não muda a cadência configurada, os bytes, os limites de tempo nem o tratamento de erros, e não transmite nada. O custo
  é o de ler o relógio algumas vezes por quadro e ordenar as amostras uma vez por minuto.
- A cadência é a de sempre: `--intervalo` continua valendo (com `--intervalo 1`, no máximo 1 volta por segundo).

## Testes sem hardware

`OMBRO_SEM_USB=1` (ligada por `tests/__init__.py` e pela conferência do build) faz a descoberta não enxergar nenhuma
tela e o transporte real se recusar a existir. Os testes estão em `tests/test_tur_usb.py`, `tests/test_telas.py` e
`tests/test_app_telas.py`.

## Testes físicos já feitos

Feitos pelo responsável pelo projeto; os dados abaixo são os informados por ele.

### Confirmado pelo Tech Lead: app 0.9.0-beta.4 instalado

Aceite informado em 2026-11-30, com o app instalado e uma tela TURZX. O registro **não diz o modelo nem a revisão
física** da tela: ele não é atribuído à 5,2" nem substitui os testes da 5,2" abaixo.

| Aprovado no app instalado | Alcance |
| --- | --- |
| Interface, Menu Bar, páginas Aparência e Tela | aprovados |
| Os quatro layouts e os 12 Mascotinhos | aprovados |
| Prévia no app | aprovada como função do app; **não é** uma comparação direta entre a prévia e a tela |
| Troca de layout e de mascote | observada na TURZX |
| Pacotes de animações Vivo e Clássico | aprovados |
| Preferências ao reabrir o app | persistiram |
| Claude Code e Codex com sessões reais | confirmados |

Cursor e OpenCode com sessões reais não fazem parte deste aceite.

As seções seguintes são evidências anteriores, do desenvolvimento do suporte à 5,2" (PR5). A sessão de estabilidade
usou **dados demonstrativos**.

### Confirmado pelo Tech Lead: uso integrado

| Observado numa tela física | Resultado |
| --- | --- |
| JPEG pelo 101 na TURZX 5,2" | exibido |
| Os quatro layouts | observados |
| Mascotinhos, estados e animações | observados |
| Reconexão e troca em sequência, ida e volta, entre a 5,2" e a 3,5" (revisão A) | um mesmo daemon, sem reiniciar; **houve erros de desconexão transitórios, e ele se recuperou** |

São relatos de observação visual e de comportamento. **Não há** neste registro medidas de tempo, p50, taxa de quadros ou
duração, nem os bytes das respostas dessas sessões. O relato não detalha cada orientação (Clássico em pé, "Girar 180°"):
elas não ficam registradas como conferidas.

### Confirmado pelo Tech Lead: estabilidade

| Item | Resultado informado |
| --- | --- |
| Duração | 15 min 26 s, layout Automático, cadência padrão, dados demonstrativos |
| Dispositivo | somente a TURZX 5,2" (`1cbe:0050`), 1280×720 |
| Quadros confirmados por segundo | 4,88–4,90 em cada uma das 15 janelas completas de 60 s (ACK/s; não significa que cada quadro foi observado individualmente) |
| Ciclo do daemon | p95 de 205,0–205,1 ms por janela; os percentis são por janela, não agregados nos 15 minutos |
| Renderização | p95 de 47,5–59,8 ms por janela |
| JPEG | p95 de 2,1–2,4 ms; tamanho p50 de cerca de 104–105 KiB e p95 de 105–106 KiB por janela |
| USB | escrita p95 de 3,5–3,7 ms; resposta p95 de 8,3–9,2 ms; drenagem p95 de 0,1–0,2 ms |
| Processo de teste | CPU amostrada de 16,7–22,1% de um núcleo; RSS de 98–123 MB |
| Erros e reconexões | nenhum erro ou timeout USB; nenhuma reconexão inesperada |
| Observação visual | Tech Lead confirmou funcionamento normal no início, aos 7 e 13 minutos e no encerramento |

Os números foram informados a partir da instrumentação temporária de desenvolvimento. ACK/s mede quadros com resposta do
dispositivo, não a decodificação ou exibição de cada quadro. A comparação direta entre `display.preview` e a tela física
continua pendente.

### O que continua pendente

- **Duas telas ao mesmo tempo:** fora do escopo (uma só fica ativa).
- **Brilho na 5,2":** indisponível.
- **Providers reais:** Claude Code e Codex foram confirmados no aceite do app beta.4, numa TURZX de modelo não
  registrado; Cursor e OpenCode continuam pendentes.
- **App empacotado na 5,2":** o app beta.4 instalado foi aceito numa TURZX, mas sem registro de que era a 5,2". O DMG do
  workflow oficial de release não foi testado.
- **Prévia:** ainda não comparada diretamente com a tela física.
- **CI remota e confirmação de Python 3.9:** pendentes.

### Primeiro: PNG pelo 102 (versão anterior do envio)

| Item | Resultado |
| --- | --- |
| Aparelho | `1cbe:0050`, interface 0 do fabricante, bulk OUT `0x01` e IN `0x81` |
| Comando 10 | resposta válida; firmware `turzx_0001_0015` |
| Comando 102, um envio, PNG de 5.554 bytes | resposta de 512 bytes, eco 102, status 200 no byte 1 |
| Tela | continuou no splash "TURZX V2"; **o envio não foi visualmente percebido** |
| Depois | o processo fechou e o serviço instalado foi restaurado |

### Segundo: JPEG pelo 101

| Item | Resultado |
| --- | --- |
| Comando 10 | `turzx_0001_0015`, em 3 ms |
| Comando 101, um envio, JPEG baseline 720×1280 | payload de 19.569 bytes; escrita de 20.081 bytes (pacote de 512 mais o payload) |
| Resposta ao 101 | 512 bytes, eco 101, status 200 |
| Tempo do envio | 20 ms |
| Interface aberta | 45 s |
| Repetições | nenhuma |
| Tela | **a imagem apareceu**, depois de sair do splash |

Relato visual, como informado: **três quadrados azuis à esquerda, quadrado vermelho maior inferior esquerdo, verde
superior direito.**

O segundo teste revelou o quadro enviado e elementos que o roteiro dele não previa (os quadrados azuis). A resposta
com eco e 200 apareceu nos dois testes: **ela não valida que a imagem foi exibida**. O que se sabe da exibição vem de
quem olhou a tela.

### Fatos calculados e hipóteses

| | |
| --- | --- |
| Fato (calculado fora da tela) | o PNG RGB previsto no roteiro do primeiro teste (fundo escuro e um quadrado vermelho) tem exatamente 5.554 bytes, o tamanho informado |
| **Hipótese forte, não provada** | os três quadrados azuis são compatíveis com uma sobreposição do comando 102 que interpreta aquele PNG RGB como RGBA: o modelo gera quatro cópias do quadrado; supondo canais lidos como BGRA, elas ficam azuis, e uma ficaria sob o vermelho do segundo teste |
| Não determinado | se essa sobreposição existe e persiste; se o cabo foi desligado e religado entre os testes (não há registro); por que nada foi percebido no primeiro |
| **Orientação: inconclusiva** | sem saber a posição física da tela durante a observação, o relato não diz se há rotação, espelhamento ou nenhum dos dois. **Não há base para mudar o desenho nem a geometria** |

Se a hipótese se confirmar, um resíduo na sobreposição poderia cobrir o que o Ombro envia pelo 101. Nada foi mudado
no código por causa disso.

## Roteiro do segundo teste (registro; não autoriza repetir)

Este roteiro foi preparado para o segundo teste, **já feito**. Qualquer nova tentativa pede uma autorização específica.
Era **uma única tentativa**: assumir a interface 0, **um** comando 10, **um** comando 101 com o padrão de teste e
observar, com o processo e a interface abertos, sem reenvio e sem outros comandos. O padrão não separa a orientação de
um eventual resíduo na sobreposição.

**Critério usado para a exibição:** ver o padrão na tela (em retrato, um quadrado vermelho em um canto e um verde no
canto oposto). Uma resposta recebida, mesmo com 200, não conta.

**Antes** (na raiz do checkout, num terminal próprio, **sem** `OMBRO_SEM_USB`):
- Fechar o app do fabricante. Parar o Ombro instalado (`.venv/bin/python3 -m ombro service stop`, com autorização) e
  conferir que nenhum `ombrod` ou `tela.py` roda.
- Verificar os pré-requisitos **já presentes**, sem instalar nada. O comando abaixo deve imprimir `None`; ele carrega
  a libusb, sem abrir a tela nem transmitir. Se imprimir qualquer outra coisa ou falhar (o `.venv` não existe, falta um
  módulo ou a libusb), **parar** e não fazer a tentativa:

  ```bash
  .venv/bin/python3 -c "import tur_usb; falta = tur_usb.problema(); print(falta); raise SystemExit(falta is not None)"
  ```

- Desligar e religar o cabo da tela (com a intenção de limpar o que ela guarde da tentativa anterior; não está
  comprovado que baste) e confirmar o splash.
- Anotar o que a tela mostra; ter o cabo e uma câmera à mão.

**A tentativa.** O trecho confere os descritores (leitura, sem transmitir), envia o comando 10 no `abrir`, envia o 101
uma vez e espera `ESPERA_S` segundos (de 30 a 60) antes de liberar a interface. Executar uma só vez:

```bash
.venv/bin/python3 - <<'PY'
import time

import tur_usb as t
from PIL import Image, ImageDraw

ESPERA_S = 45  # tempo de observação, de 30 a 60 s; nada é reenviado durante a espera
assert 30 <= ESPERA_S <= 60, "ESPERA_S deve ficar entre 30 e 60"

img = Image.new("RGB", (720, 1280), (18, 17, 16))
desenho = ImageDraw.Draw(img)
desenho.rectangle((20, 20, 180, 180), fill=(255, 0, 0))
desenho.rectangle((540, 1100, 700, 1260), fill=(0, 255, 0))
aparelhos = t.procurar()
assert len(aparelhos) == 1 and t.problema_nos_descritores(aparelhos[0]) is None
tela = t.TelaTurUsb(t.TransporteUsb(aparelhos[0]))
tela.abrir()
print("sync :", tela.ultima_resposta.hex(), repr(tela.versao))
try:
    print("bytes:", tela.enviar_imagem(img), flush=True)
    print(f"observe a tela por {ESPERA_S} s (processo e interface abertos)", flush=True)
    time.sleep(ESPERA_S)
finally:
    print("101  :", tela.ultima_resposta.hex())
    tela.fechar()
PY
```

**Observar:** a própria tela durante toda a espera (com uma foto), a saída do terminal, o horário e os bytes das
respostas (sem dados pessoais). Se o `abrir` falhar, os bytes vêm no texto do erro; se o envio do 101 falhar, o trecho
imprime o que chegou.

**Parar na primeira anomalia** (sem resposta, eco errado, imagem corrompida, tela travada, aquecimento): `Ctrl+C`,
tirar o cabo, esperar uns segundos e plugar de novo. Não repetir. Se o padrão não aparecer até o fim da espera, a
tentativa falhou; qualquer outra coisa é uma nova tentativa e pede outra autorização.

**Riscos** (como avaliados antes daquela tentativa): o protocolo vem de fontes sem garantia; um comando mal
interpretado pode travar a tela até ser religada, e não há garantia contra um efeito pior. Nenhum comando que grava na
tela é enviado.

**Voltar:** conferir que o processo terminou (ele libera a interface), religar o cabo se necessário e, com autorização,
ligar de novo o Ombro instalado (`.venv/bin/python3 -m ombro service start`).
