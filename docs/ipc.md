# Protocolo local do Ombro (IPC v1)

O `ombrod` responde num **Unix Domain Socket** local. É por ele que a CLI (`python3 -m ombro`) e, no futuro,
o Ombro.app consultam e ajustam o Ombro, sem tocar nos objetos internos do processo. Código: `ombro/ipc.py`
(servidor e cliente) e `ombro/daemon.py` (os métodos).

## Transporte

| | |
| --- | --- |
| Socket | `~/.ombro-screen/run/ombro.sock` (segue `OMBRO_SCREEN_DIR`) |
| Formato | JSON Lines, UTF-8: uma mensagem JSON por linha, terminada em `\n` |
| Conexão | várias chamadas na mesma conexão, uma de cada vez (pedido, resposta, pedido...) |
| Versão | `"version": 1` em todo pedido e toda resposta |
| Rede | nenhuma: não há porta TCP, nem em `localhost` |

## Mensagens

Pedido:

```json
{"version": 1, "request_id": "req-001", "method": "status", "params": {}}
```

- `version` (obrigatório, inteiro): a versão do protocolo. Outra versão recebe `UNSUPPORTED_VERSION`.
- `method` (obrigatório, texto): um dos métodos abaixo.
- `params` (opcional, objeto): só as chaves que o método aceita, com os tipos e as faixas dele.
- `request_id` (opcional): de 1 a 64 caracteres `[A-Za-z0-9._:-]`, devolvido na resposta.
- Qualquer outro campo no topo é recusado (`INVALID_REQUEST`).

Resposta de sucesso e de erro:

```json
{"version": 1, "request_id": "req-001", "ok": true, "result": {"daemon": "running", "...": "..."}}
{"version": 1, "request_id": "req-001", "ok": false, "error": {"code": "UNKNOWN_METHOD", "message": "método desconhecido: x"}}
```

## Erros

| Código | Quando |
| --- | --- |
| `INVALID_REQUEST` | não é JSON, não é objeto, falta `version` ou `method`, campo desconhecido, mensagem grande demais |
| `UNKNOWN_METHOD` | o método não existe (não há `shell.execute`, `python.eval`, `agent.*`) |
| `UNSUPPORTED_VERSION` | `version` diferente de 1 |
| `VALIDATION_ERROR` | parâmetro desconhecido, de tipo errado, fora da faixa, preferência que não pode mudar, `config.json` inválido |
| `SERVICE_UNAVAILABLE` | clientes demais, o laço não respondeu a tempo, o ombrod está fechando (métodos que mudam algo) |
| `INTERNAL_ERROR` | erro inesperado; o detalhe fica só no log local do ombrod |
| `PERMISSION_DENIED` | o processo conectado é de outro usuário |

Mensagens de erro são curtas e não trazem traceback, caminhos pessoais nem conteúdo de arquivos.

## Limites

| Limite | Valor |
| --- | --- |
| Tamanho de um pedido | 64 KiB, com o `\n` |
| Clientes ao mesmo tempo | 8 (o nono recebe `SERVICE_UNAVAILABLE` e a conexão fecha) |
| Conexão parada | fecha depois de 5 s sem receber nada |
| Pedidos por conexão | 1000; depois o servidor fecha (o `ClienteIPC` reconecta sozinho) |
| Tempo de um método que muda algo | 2 s esperando o laço; depois, `SERVICE_UNAVAILABLE` |
| Resposta (no cliente) | até 4 MiB |

Clientes lentos não atrasam a tela: cada conexão tem a sua thread, e os métodos de leitura usam o que o laço
publicou a cada coleta (5 s), sem trava nenhuma no laço. Os métodos que mudam algo entram numa fila que o
laço atende entre dois quadros.

## Métodos de leitura

| Método | Params | Resultado |
| --- | --- | --- |
| `ping` | | `{pong, protocol, daemon}` |
| `status` | | `daemon` (estado do ciclo de vida), `version`, `protocol`, `pid`, `started_at`, `uptime_s`, `health`, `providers {configured, installed, operational}`, `sessions`, `waiting`, `errors`, `display {kind, connection, layout}`, `storage`, `demo`, `collected_at`, `conflicts`, `system` |
| `health` | | `{status, components}`; ver "Saúde" |
| `providers.list` | | `providers`: `id`, `name`, `enabled`, `capabilities`, `installed`, `integration` (`ok`, `not_installed`, `not_configured`), `collection` (`ok`, `partial`, `error`), `state`, `sessions`, `working`, `waiting`, `errors`, `quota_max_percent`, `stale_parts`, `recovered`, `last_collected_at`, `last_event_at`, `quotas`, `usage`, `condition` (`offline`, `never`, `collecting`, `incompatible`, `unverified`, `unregistered`, `conflict`, `partial` ou `null`), `condition_detail`, `version`, `unconfirmed` (de todo agente com coleta: sobe quando uma sessão deixa de trabalhar sem um fim confirmado), e, só no `opencode`, `unknown_sessions` e `disconnected_sessions` (sessões de uma origem fora do ar: ficam em `sessions.list`, mas fora de `sessions`, `working`, `waiting` e `errors`, aqui e em `status`). `state` também pode ser `incompativel`, `conflito`, `nao_verificado`, `coletando`, `sem_plugin` (nunca conectou) ou `desconectado` (já conectou e saiu do ar). Em `sessions.list`, `recovered: true` marca uma espera recuperada numa releitura (o app não notifica) e `disconnected: true` marca uma sessão cuja origem saiu do ar: `status`, `activity` e `attention` são o último estado conhecido (o app rotula como "último" e não notifica) |
| `sessions.list` | `provider`: `claude`, `codex`, `cursor`, `opencode` ou `null` | `sessions`: `provider`, `session_id`, `project` (nome curto da pasta, nunca o caminho), `status` (`working`, `idle`, `waiting`, `approval`, `error`, `unknown`), `activity`, `attention`, `started_at`, `status_since`, `updated_at` |
| `display.status` | | `kind` (`usb`, `simulator`, `none`), `connection` (`connected`, `disconnected`, `error`, `conflict`), `transport`, `revision`, `port` (só o nome), `brightness`, `orientation`, `width`, `height` (o quadro na resolução da tela escolhida e na orientação em uso), `device` (`1cbe:0050`, `1a86:5722` ou `null`), `model`, `capabilities` (`{brightness, rotate}`; `null` sem tela), `warning` (algo plugado que não foi usado; os quatro só com USB, fora da porta serial pedida), `layout`, `frames`, `last_frame_at`, `connected_since`, `last_error`, `url` (simulador), `agent` (`{selected, effective, condition}` do último quadro desenhado, o mesmo do `display.preview`; `null` no multiagente ou sem quadro: `selected` é a preferência do layout, `effective` o agente mostrado, ou `null` no `automatic` sem candidato, e `condition` um `state` do `providers.list`, `desligado` ou `sem_agente`), `multi` (no multiagente, o que o último quadro resolveu: `selected`, `providers` `[{id, state, eligible}]`, `configured` `{view, focus, rotate}`, `view`, `focus`, `focus_source` (`manual`, `automatic`, `rotation` ou `null`), `reason` (`configured`, `urgent`, `rotation`), `notice` (`outside_selection`, `no_eligible` ou `null`) e `subject` (quem o mascote representa); `null` nos outros layouts) |
| `display.preview` | `format`: `png` | `{available: false}` sem quadro ainda; senão `available`, `format`, `width`, `height`, `captured_at`, `data_base64` |
| `config.get` | | `file`, `file_exists`, `values` (a configuração **em uso**, caminhos com `~`), `providers_enabled` (`{id: bool}`), `pending` (`{chave: valor}`: gravado no arquivo, mas só entra em uso ao reiniciar), `revision`, `instance`, `editable`, `live`, `layouts_live`, `views` |
| `config.schema` | | `{version, options}`: cada preferência que a IPC aceita, com `key`, `group`, `type`, `description`, `live`, `nullable` e, quando há, `choices`, `min`, `max` |

Campos acrescentados para o Ombro.app (ainda v1; quem não os conhece os ignora):

- `providers.list[].quotas`: `null` quando o provider não tem fonte de limites (hoje, Codex e Cursor); senão
  `{source, fetched_at, stale, windows: [{id, label, used_percent, resets_at, expired}]}`, exatamente o que o
  provider entregou (`used_percent` e `resets_at` podem ser `null`; nada é recalculado nem inventado). O que mais
  vem, para a idade e a confiabilidade ficarem explícitas:
  - `observed_at` (igual a `fetched_at`): quando o dado foi **observado**, não quando o ombrod leu o arquivo de
    novo. Ler de novo um dado velho não o rejuvenesce; a última leitura é o `last_collected_at` do provider;
  - `age_seconds`: a idade na hora da resposta;
  - `state`: `fresh` (observado há menos de 15 min), `stale` (o último valor conhecido) ou `awaiting_update`
    (as janelas reiniciaram depois da última observação e ainda não há número novo);
  - `scope`: `account` (os limites da assinatura inteira, incluindo o app Claude e o claude.ai) ou `unknown`;
  - `auto_update`: `false` hoje em todas as fontes. Só há número novo quando o Claude Code no terminal recebe uma
    resposta (statusline) ou roda `/usage`; o app Claude Desktop não atualiza nenhuma. O ombrod não consulta nada
    pela rede e não lê credenciais;
  - `windows[].expired`: a janela reiniciou depois da última observação. Vem com `used_percent: null` (nunca 0%
    presumido) e `resets_at` com a hora em que reiniciou.
- `providers.list[].usage`: `null` quando o provider não informa uso; senão os totais de hoje
  `{scope, total_tokens, input_tokens, output_tokens, messages}`, só números.
- `providers.list[].avatar`: `{avatar, color, choice}`: o avatar que o ombrod usa para o agente agora (com o
  "aleatório ao iniciar" já sorteado), a cor dele e a preferência (`padrao`, `aleatorio` ou um id). No resultado
  também: `ombro_avatar` (o do Ombro, sem agente em foco), `random_mode` (`inicio` ou `sessao`) e `avatar_colors`
  (`{id: "default" | "rgb" | "#RRGGBB"}`, só os avatares com cor própria; vazio sem nenhuma, e ausente num ombrod de
  antes: o app trata como "ninguém muda de cor").
- `display.status.mascot`: `{avatar, provider, state, color, package}`: quem o mascote da telinha representa agora
  e o pacote de animações que ele está usando.
- `animation` (no `providers.list`, no `config.get` e na resposta do `config.update`): o pacote de animações do
  mascote, `{desired, applied, pending, waiting_for, busy_providers, failed, choices, unavailable}`. `desired` é a
  preferência `pacote_animacao`; `applied` é o que o app e a telinha mostram agora (o Ombro.app desenha os mascotes
  com ele); `pending` diz se a troca ainda espera, e `waiting_for` por quê: `starting` (o ombrod ainda não leu os
  agentes), `activity` (algum agente trabalhando, esperando você ou com erro; quais, em `busy_providers`),
  `settling` (a atividade acabou há menos de 2 s) ou `mascot` (o mascote da telinha termina a animação de agora).
  `failed` é um pacote que não carregou (fica o em uso). `unavailable`: `[{id, reason}]`, os pacotes que a
  biblioteca tem e o Ombro ainda não oferece (`3d`, `terminal`). Um ombrod de antes desta opção não manda `animation`.
- `status.system`: `null` até a primeira leitura boa; senão `{cpu_percent, ram_used_bytes, ram_total_bytes,
  memory_pressure}` (`normal`, `warning`, `critical` ou `null` fora do macOS), da mesma leitura que vai para a tela.

`display.preview` devolve o último quadro que foi para a tela: nada é desenhado de novo. São 50–120 KiB (perto de 200 KiB numa tela de 1280×720) em
base64, em ~2 ms (codificado uma vez por quadro: pedir de novo o mesmo quadro sai do cache). Não há streaming: quem
quer acompanhar pede de novo (o simulador atualiza 4 vezes por segundo; o Ombro.app, 5 vezes por segundo nas páginas
Tela e Aparência, e só com a janela à vista).

Horários em ISO 8601, hora local, sem fuso, como no resto do Ombro.

## Métodos que mudam algo

| Método | Params | O que faz |
| --- | --- | --- |
| `config.update` | `changes` (objeto, obrigatório), `persist` (padrão `true`) | valida, põe em uso o que vale na hora e, com `persist`, grava no `config.json` |
| `display.set_brightness` | `value` (0–100, obrigatório), `persist` (padrão `false`) | muda o brilho da tela USB na hora. Numa tela com `capabilities.brightness` falso, o pedido é recusado (`VALIDATION_ERROR`, "brilho não suportado"), também pelo `config.update`: nada é aplicado, gravado nem transmitido, e um pedido com outras chaves junto é recusado inteiro |
| `display.set_layout` | `layout` (obrigatório), `persist` (padrão `false`) | troca o layout na hora: `auto`, `classico`, `minimal-v2` (Minimal) ou `multiagente`. O nome antigo `ombro` ainda é aceito e vira `auto` (a resposta traz `auto`) |

Toda a configuração que não é caminho de pasta pode mudar por aqui. `config.schema` devolve a lista, que é a
fonte da verdade (`ombro/preferencias.py`); o Ombro.app monta a tela de ajustes a partir dela, sem lista própria.

| Grupo | Chaves | Vale |
| --- | --- | --- |
| `display` | `brilho`, `girar` (a tela física gira 180°), `paisagem` (o layout clássico deitado, 480×320, em vez de em pé, 320×480) | na hora |
| `display` | `usb`, `revisao`, `transporte`, `porta` (`AUTO` ou `/dev/cu.<nome>`), `porta_sim` (1024–65535) | ao reiniciar |
| `appearance` | `layout` (`auto`, `classico`, `minimal-v2`, `multiagente`; `ombro`, fora das `choices`, é aceito e vira `auto`; um `config.json` com ele abre sem ser reescrito), `cor_mascote`, `cor_modo` (`agente`, `sorteada`) | na hora |
| `avatars` | `avatares.claude`, `avatares.codex`, `avatares.cursor`, `avatares.padrao` (`padrao`, `aleatorio` ou o id de um avatar do catálogo), `avatar_sorteio` (`inicio`, `sessao`) | na hora |
| `avatars` | `cores_avatares.<id>` (um por avatar do catálogo): `"default"`, `"rgb"` ou `"#RRGGBB"` (normalizado); `null` remove a entrada e o avatar volta a herdar `cor_mascote`/`cor_modo`. Em `config.get`, `values.cores_avatares` é o mapa `{id: valor}` | na hora |
| `appearance` | `agente_auto` (layout `auto`), `agente_classico`, `agente_minimal` (`automatic`, `claude`, `codex`, `cursor`, `opencode`; padrão `claude`): o agente de cada layout de um agente, ver [multi-agent.md](multi-agent.md#o-agente-dos-layouts-de-um-agente-só) | na hora |
| `appearance` | `intervalo` (0,05–10 s, ou `null` para o padrão do layout) | na hora |
| `appearance` | `pacote_animacao` (`vivo`, o padrão, ou `classico`) | gravado na hora; entra em uso na hora sem atividade, ou quando a atividade terminar (ver `animation`) |
| `multi_agent` | `vista`, `foco`, `rotacao`, `intervalo_rotacao` | na hora |
| `multi_agent` | `multi_claude`, `multi_codex`, `multi_cursor`, `multi_opencode` (`true`/`false`): os agentes visíveis no multiagente, à parte dos monitorados. As quatro no mesmo `changes`, ao menos uma `true`. Em `config.get`, o valor em uso (sem a chave no arquivo, o que vem dos monitorados). No arquivo, no nível principal | na hora |
| `providers` | `providers.claude`, `providers.codex`, `providers.cursor` (`true`/`false`) | ao reiniciar |
| `hardware` | `sem_macmon` | ao reiniciar |
| `diagnostics` | `debug` | ao reiniciar |

Regras:

- Cada valor passa pela mesma validação do `config.json`; além disso, `porta` só aceita `AUTO` ou um dispositivo
  `/dev/cu.*`/`/dev/tty.*`, e pelo menos um agente precisa ficar ligado.
- Uma chave que só vale ao reiniciar precisa de `persist: true` (sem gravar, ela não mudaria nada): sem isso, o
  pedido é recusado com `VALIDATION_ERROR`.
- Ficam de fora, de propósito: `lib` e `claude_dir` (caminhos de pastas para ler: a IPC não aceita caminhos do
  cliente), `nao_abrir` (só faz sentido no terminal) e as ações de uma vez (`demo`, `demo_ciclo`, `png`).
- Vale na hora o que o laço consegue pôr em uso sem refazer o que abriu ao iniciar. Fica para o reinício o que
  escolhe a saída e as fontes: a tela (USB ou simulador, revisão, transporte, portas), os agentes ligados, o
  macmon e o nível de log.
- **Uma mudança é uma operação só**, e elas são atendidas uma de cada vez, na ordem em que chegam: validar, pôr em
  uso no laço (todas as chaves juntas, entre dois quadros), gravar, responder. Se pôr em uso falha, nada muda e
  nada é gravado. Se gravar falha, o que entrou em uso volta atrás e a resposta é um erro: sucesso só com as duas
  coisas feitas. Trocar de layout, girar ou deitar não reabre a tela USB nem mexe nos agentes, nas sessões e no
  banco: a orientação muda na conexão que já está aberta e o quadro seguinte vai inteiro.
- **Em uso e gravado nunca se confundem.** A resposta traz:
  - `applied`: as chaves que estão em uso agora;
  - `restart_required`: as gravadas que só entram em uso ao reiniciar o ombrod;
  - `deferred`: as que estão em uso, mas cujo efeito na tela física espera ela reconectar (`brilho`, `girar`,
    `paisagem` ou `layout` com a tela USB fora): o desenho e a prévia já mudaram, e a tela recebe ao voltar;
  - `values`: o valor em uso de cada chave pedida, depois da operação;
  - `pending`: tudo o que está gravado e ainda não em uso (`{chave: valor gravado}`), o mesmo do `config.get`.
    Gravar de novo o valor que já está em uso tira a chave daqui;
  - `revision` e `instance`: a revisão sobe a cada mudança; quem lê descarta uma resposta com revisão menor que a
    última vista (um `config.get` pedido antes de uma mudança e respondido depois). As revisões só se comparam
    dentro da mesma `instance` (o ombrod que respondeu): ao reiniciar, recomeçam;
  - `persisted` e `file`: se gravou, e onde.
- No arquivo, os agentes vão para o bloco `providers` (`{"codex": {"enabled": false}}`), as opções do
  multiagente, para o bloco `multi_agent`, e os avatares, para o bloco `avatars` (`{"codex": "nova", "default": ...,
  "random": "sessao"}`), no mesmo formato que o README ensina. Pela IPC só entram avatares que existem no
  catálogo; no arquivo, um id desconhecido vira aviso e vale o padrão do agente.

A gravação muda só essas chaves (as outras, a ordem e o `versao` ficam), é atômica e é recusada se o
`config.json` não for um JSON válido. Opções dadas na linha de comando do ombrod vencem o arquivo no próximo
início, como sempre.

Instalar ou remover integrações e mexer no LaunchAgent **não** passa pela IPC: são mudanças em arquivos fora
do Ombro e ficam na CLI, que roda com o seu consentimento explícito.

## Saúde

Cada componente tem `status` e `state`. `unavailable` quer dizer "não se aplica agora" e não piora o estado geral.

| Componente | `healthy` | `degraded` | `unavailable` |
| --- | --- | --- | --- |
| `daemon` | rodando | | (`unhealthy` ao fechar) |
| `ipc` | ouvindo | não abriu (o ombrod segue sem ela) | |
| `storage` | `persistent` | `memory_only` (banco com problema) | `disabled` (`--demo`) |
| `display` | `connected` | `error`, `conflict` | `disconnected` (sem a tela) |
| `provider.<id>` | coleta ok | `partial`, `error` | `not_installed`, `not_configured`, `disabled` |
| `instance` | | `legacy_conflict` | |

O geral é `healthy`, `degraded` (algum componente `degraded`) ou `unhealthy` (o daemon fechando). Tela
desconectada ou agente não instalado não são falhas.

## Ciclo de vida (`status.daemon`)

`starting` → `running` ⇄ `degraded` → `stopping` → `stopped`. `degraded` = o laço roda, mas a saúde geral não é
`healthy`, ou um Ombro antigo (sem lock) está com a tela e o ombrod espera ele sair.

## Segurança

- A pasta `run/` é criada com `0700` e conferida: link simbólico, outro dono ou outro tipo são recusados.
- O socket nasce `0600` (umask no `bind`), e é conferido depois.
- O servidor confere o usuário de quem conecta (`LOCAL_PEERCRED` no macOS, `SO_PEERCRED` no Linux).
- Um socket que sobrou só é trocado com o lock de instância na mão (então ele é de uma instância morta) e se for
  mesmo um socket do usuário; um arquivo comum nesse caminho nunca é apagado. Ao fechar, o ombrod apaga o
  socket só se ainda for o que ele criou.
- O cliente também confere que o caminho é um socket do usuário antes de conectar.
- Nenhum método executa comandos, lê ou grava caminhos vindos do cliente, ou fala com os agentes.

Permissões de arquivo e a checagem do usuário protegem contra outros usuários da mesma máquina. Não protegem
contra programas que já rodam como você: eles poderiam ler os mesmos arquivos que o Ombro lê.

## Compatibilidade

- Campos novos podem aparecer em resultados da versão 1; quem consome deve ignorar o que não conhece.
- Mudar o significado de um campo, tirar um campo ou um método, ou mudar o formato das mensagens é a
  versão 2 do protocolo.
- `status.protocol` e `ping.protocol` dizem a versão; a CLI recusa conversar com outra.

## Exemplo com `nc`

```bash
printf '{"version":1,"method":"status"}\n' | nc -U ~/.ombro-screen/run/ombro.sock
```
