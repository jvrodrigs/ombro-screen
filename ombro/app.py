"""O Ombro rodando: coleta, estado, desenho e saída num laço só. O mesmo para o tela.py e o ombrod.

  app = Aplicacao(cfg)
  app.salvar_png(Path("q.png"))          # um quadro e pronto (--png)
  app.abrir_saida()                       # tela USB ou simulador
  app.laco(parar=lambda: sinal_chegou)    # até `parar()` dizer que chega
  app.fechar()

Quem está fora do laço (a IPC do ombrod, numa outra thread) nunca mexe nos objetos vivos: lê o que o
laço publica (`publicado`, `ultimo_quadro`) e pede mudanças com `executar(fn)`, que roda `fn` aqui
dentro, entre dois quadros. A espera entre quadros é a própria fila desses pedidos, então um pedido é
atendido na hora, sem esperar o próximo quadro, e sem o laço precisar de nenhuma trava.
"""
from __future__ import annotations

import logging
import queue
import random
import threading
import time
import webbrowser
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Callable, Optional

import psutil

import avatares
from apresentacao import (claude_sem_dados, condicao_de_agora, escolher_automatico, marcar_sem_confirmacao, quadro_agente,
                          uso_claude, uso_do_agente, uso_mascote, visao_agente)
from coletores.claude import ColetorClaude
from coletores.demo import Demo
from coletores.hardware import ColetorHardware, Hardware
from config import NOMES_LAYOUT, OmbroConfig, pasta_ombro
from core.models import Activity, Attention, SnapshotStatus
from core.monitor import Monitor
from core.resumo import resumir_provider
from core.selecao import Fins, SeletorDeVista, fonte_confirma, resumo_do_conjunto
from geometria import Geometria
from layout_minimal_v2 import desenhar_minimal
from layout_multiagente import desenhar_multiagente
from layout_ombro import desenhar_ombro
from logging_config import SoQuandoMuda, curto, logger, sem_casa
from mascote import Mascote
from providers.claude import PROVIDER_ID as CLAUDE
from providers.claude import ClaudeProvider, FonteDemo
from providers.codex import CodexProvider
from providers.cursor import CursorProvider
from providers.demo import codex_demo, cursor_demo, opencode_demo
from providers.opencode import OpenCodeProvider
from render import desenhar
from telas import BrilhoNaoSuportado

from . import medicao
from .animacoes import Animacoes, Atividade, ler_aplicado
from .movimento import MovimentoReduzido

log = logger("main")
log_hw = logger("hardware")
log_render = logger("render")
log_usb = logger("usb")

INTERVALO_CLAUDE = 5.0  # segundos entre leituras dos arquivos do Claude Code (e dos eventos dos hooks)
ESTATISTICAS_S = 60.0  # com --debug, um resumo do laço a cada minuto
NOMES_AGENTE = {"claude": "Claude Code", "codex": "Codex", "cursor": "Cursor", "opencode": "OpenCode"}  # desligados
DO_CLAUDE = ("alerta", "reset")  # estados que vêm dos limites do Claude: na visão geral, o mascote é o dele
# core/selecao -> o que a IPC publica em display.status.multi
MOTIVOS_IPC = {"configurada": "configured", "urgencia": "urgent", "rotacao": "rotation"}
ORIGENS = {"manual": "manual", "automatico": "automatic", "rotacao": "rotation"}
AVISOS_IPC = {"fora_da_selecao": "outside_selection", "sem_elegivel": "no_eligible"}
ANIMADOS = ("auto", "ombro", "minimal-v2", "multiagente")  # os layouts com o mascote (sempre deitados)
SEM_TELA_S = 1.0  # com a tela USB fora, um quadro por segundo: a prévia do app segue viva sem gastar à toa
# o que muda a tela de quem olha (a orientação do quadro ou da tela física)
DA_ORIENTACAO = ("layout", "paisagem", "girar")


class Indisponivel(RuntimeError):
    """O laço não está atendendo pedidos (ainda não começou, ou está fechando)."""


class Estatisticas:
    """Contadores do laço, resumidos no log de depuração a cada minuto (nunca a cada quadro)."""

    def __init__(self, saida, agora: float):
        self.saida = saida
        self._zerar(agora)

    def _zerar(self, agora: float) -> None:
        self.inicio, self.quadros, self.pulados, self.ms_desenho = agora, 0, 0, 0.0
        self.bytes0 = getattr(self.saida, "bytes_enviados", 0)

    def contar(self, agora: float, ms_desenho: float | None) -> None:
        if ms_desenho is None:
            self.pulados += 1
        else:
            self.quadros += 1
            self.ms_desenho += ms_desenho
        dt = agora - self.inicio
        if dt < ESTATISTICAS_S:
            return
        if log.isEnabledFor(logging.DEBUG):
            enviados = getattr(self.saida, "bytes_enviados", 0) - self.bytes0
            log.debug("últimos %.0f s: %d quadros (%.1f/s), desenho %.1f ms em média, %d pulados com a tela fora, "
                      "%.0f KiB para a tela (%.1f KiB/s)", dt, self.quadros, self.quadros / dt,
                      self.ms_desenho / max(1, self.quadros), self.pulados, enviados / 1024, enviados / 1024 / dt)
        self._zerar(agora)


def montar_providers(cfg: OmbroConfig, demo) -> list:
    """Os agentes ligados na configuração (todos, por padrão). No --demo, com dados inventados."""
    feitos = {
        "claude": lambda: ClaudeProvider(FonteDemo(demo, cfg.demo_ciclo) if demo else ColetorClaude(cfg.claude_dir)),
        "codex": lambda: codex_demo(cfg.demo_ciclo) if demo else CodexProvider(),
        "cursor": lambda: cursor_demo(cfg.demo_ciclo) if demo else CursorProvider(),
        "opencode": lambda: opencode_demo(cfg.demo_ciclo) if demo else OpenCodeProvider(),
    }
    return [feitos[pid]() for pid in cfg.providers]


def pasta_de_eventos(cfg: OmbroConfig) -> Path | None:
    """Onde os hooks deixam os eventos. Dados inventados e quadros avulsos não leem (nem apagam) eventos."""
    if cfg.demo or cfg.png:
        return None
    return pasta_ombro() / "eventos"


def banco_de_estado(cfg: OmbroConfig) -> Path | None:
    """Onde gravar o estado (sessões conhecidas) entre execuções. Dados inventados e quadros avulsos não gravam."""
    if cfg.demo or cfg.png:
        return None
    return pasta_ombro() / "state.db"


def arquivo_da_animacao(cfg: OmbroConfig) -> Path | None:
    """Onde gravar o pacote de animações em uso entre execuções (o mesmo critério do banco de estado)."""
    if cfg.demo or cfg.png:
        return None
    return pasta_ombro() / "animacao.json"


def ao_vivo(cfg: OmbroConfig) -> bool:
    """Este Ombro lê eventos, grava o banco ou fala com a tela USB? Então precisa do lock de instância."""
    return not cfg.png and (not cfg.demo or cfg.usb)


class _Pedido:
    __slots__ = ("fn", "feito", "resultado", "erro", "cancelado", "iniciado", "_trava")

    def __init__(self, fn: Optional[Callable]):
        self.fn, self.feito, self.resultado, self.erro, self.cancelado = fn, threading.Event(), None, None, False
        self.iniciado, self._trava = False, threading.Lock()

    def cancelar(self) -> bool:
        """Desiste do pedido, se o laço ainda não começou a atendê-lo. Falso: já está rodando (vai terminar)."""
        with self._trava:
            if self.iniciado:
                return False
            self.cancelado = True
            return True

    def executar(self) -> None:
        with self._trava:
            if self.fn is None or self.cancelado:
                self.feito.set()
                return
            self.iniciado = True
        try:
            self.resultado = self.fn()
        except Exception as e:  # noqa: BLE001 - o erro volta para quem pediu; o laço segue
            self.erro = e
        finally:
            self.feito.set()


class Aplicacao:
    def __init__(self, cfg: OmbroConfig, saida=None):
        self.cfg = cfg
        self.demo = Demo() if cfg.demo else None
        self.hw = None if self.demo else ColetorHardware(usar_macmon=not cfg.sem_macmon)
        # agentes -> providers -> StateStore (e banco) -> apresentação (UsoClaude, ou o resumo de todos) -> tela
        self.monitor = Monitor.montar(montar_providers(cfg, self.demo), banco=banco_de_estado(cfg),
                                      eventos=pasta_de_eventos(cfg))
        self.nomes = [(p.provider_id, p.display_name) for p in self.monitor.registry]
        self.seletor = self._novo_seletor(cfg)
        # o Multiagente: o resumo dos visíveis, o que vale agora (core/selecao.Efetivo) e o publicado pela IPC
        self.resumo, self.uso_multi, self.efetivo = None, None, None
        self.multi_publicado: Optional[dict] = None
        self.fins = Fins()  # quem trabalhava e como deixou de trabalhar, em qualquer layout
        self._escopo = None  # de quem o mascote do Multiagente está falando: um agente, ou a tupla dos visíveis
        self._resets: dict = {}  # a última lembrança dos resets do Claude, para quando o escopo volta a incluí-lo
        self._avisos_hw = SoQuandoMuda(log_hw)
        self._ultimo_hw = Hardware(disponivel=False)  # até a primeira leitura boa
        self.semente = random.getrandbits(32)  # o "aleatório ao iniciar": sorteado agora, o mesmo até reiniciar
        self.mascote = Mascote(cor_fixa=cfg.cor_mascote_rgb, cor_modo=cfg.cor_modo)
        self.mascote.definir_entradas(self.entradas_de_cor())
        self.movimento = MovimentoReduzido()  # o "reduzir movimento" do macOS, lido só se algum avatar usa o ciclo "rgb"
        self.sujeito_atual: tuple = (None, None)  # (agente, sessão) de quem o mascote está falando agora
        # o agente do layout de um agente só: o efetivo (None: o automático sem candidato) e o que dele se sabe quando
        # não é o Claude de sempre (apresentacao.VisaoAgente; None: o caminho de sempre do Claude)
        self.agente_efetivo: Optional[str] = CLAUDE
        self.visao_do_agente = None
        self._info_agente: Optional[dict] = None
        self.agente_publicado: Optional[dict] = None  # o do último quadro desenhado, para a IPC
        self._fonte: Optional[str] = None  # de quem o mascote tem memória: um agente, "multi" ou "nenhum"
        self._trocou_fonte = False
        self._trabalhando_agente: set = set()  # sessões do agente efetivo trabalhando na última coleta
        self._perdas_agente: Optional[int] = None
        if self.demo and cfg.demo_ciclo > 0:  # no ciclo de demonstração, o "concluído" dura um cenário, não 5 min
            self.mascote.duracao_concluido = cfg.demo_ciclo
        self.mascote.inicio = time.monotonic()
        # o pacote de animações: o escolhido (cfg) e o que estava em uso quando o Ombro parou. Um reinício começa com o
        # de antes; o escolhido, se for outro, espera um momento seguro como qualquer troca (ombro/animacoes.py)
        arq_animacao = arquivo_da_animacao(cfg)
        aplicado = ler_aplicado(arq_animacao) if arq_animacao else cfg.pacote_animacao
        self.animacoes = Animacoes(cfg.pacote_animacao, aplicado, arq_animacao)
        try:
            self.mascote.usar_pacote(self.animacoes.aplicado, self.mascote.inicio, ja=True)
        except Exception as e:  # noqa: BLE001 - um pacote que não carrega não impede o Ombro de abrir: fica o padrão
            self.animacoes.recusar(self.animacoes.aplicado, e)
            self.animacoes.aplicado = self.mascote.pacote
        self.animacao_publicada = self.animacoes.como_dict()  # o que a IPC lê (trocado inteiro, nunca alterado)
        self.saida = saida
        self._uso, self._ultimo_uso = None, 0.0
        # pedidos de fora do laço; SimpleQueue.put pode ser chamado de um tratador de sinal
        self._pedidos: "queue.SimpleQueue[_Pedido]" = queue.SimpleQueue()
        self._atendendo = False
        # o que quem está fora do laço pode ler (trocados inteiros, nunca alterados no lugar)
        self.ultimo_quadro = None  # a última imagem mandada para a saída
        self.ultimo_quadro_em: Optional[datetime] = None
        self.quadros = 0
        self.coletado_em: Optional[datetime] = None
        self.ultimo_hw: Optional[Hardware] = None
        self.ao_coletar: Optional[Callable[[], None]] = None  # chamado no laço depois de cada coleta
        self._redesenhar = False  # uma preferência mudou: o próximo quadro sai já, sem esperar o intervalo
        self._ultimo_desenho = 0.0

    # ---------- leitura ----------
    @property
    def multi(self) -> bool:
        return self.cfg.layout == "multiagente"

    def ler_hw(self) -> Hardware:
        if self.demo:
            return self.demo.hardware()
        try:
            self._ultimo_hw = self.hw.ler()
        except (OSError, psutil.Error) as e:  # leitura do sistema que falhou: repete a anterior e segue
            if self._avisos_hw.registrar("ler", logging.WARNING,
                                         "não consegui ler o hardware (%s: %s); repetindo a última leitura",
                                         type(e).__name__, sem_casa(e)):
                log_hw.debug("detalhes da falha do hardware", exc_info=True)
        else:
            self._avisos_hw.resolver("ler", "leitura do hardware voltou ao normal")
        return self._ultimo_hw

    def ler_claude(self):
        """Coleta todos os agentes (e os eventos dos hooks); devolve o que o layout em uso lê (e o cloud)."""
        self.monitor.atualizar_todos()
        snap_claude = self.monitor.store.snapshot(CLAUDE)
        fatos = self.fins.observar(self.monitor.store, [pid for pid, _ in self.nomes])
        self.resolver_agente()
        if self.multi:
            self.fins.andar(fatos, self.cfg.visiveis)
            self._compor_multi()
            return uso_claude(snap_claude)
        if self.visao_do_agente is None:  # o Claude no desenho de sempre
            u = marcar_sem_confirmacao(uso_claude(snap_claude), snap_claude, self._info_agente["condition"])
        else:
            u = uso_do_agente(self.visao_do_agente)
        u.sem_confirmacao = self._sumiu_sem_fim()  # qualquer agente, o Claude inclusive
        return u

    # ---------- o Multiagente ----------
    @staticmethod
    def _novo_seletor(cfg: OmbroConfig) -> SeletorDeVista:
        return SeletorDeVista(cfg.vista, cfg.foco, cfg.rotacao, cfg.intervalo_rotacao, automatico=escolher_automatico)

    def _compor_multi(self) -> None:
        """O resumo dos visíveis e o que vale com ele, sem andar a alternância (isso é do desenho)."""
        self.resumo = resumo_do_conjunto(self.monitor.store, self.cfg.visiveis, dict(self.nomes),
                                         self.cfg.conjunto_escolhido, NOMES_AGENTE)
        self.efetivo = self.seletor.escolher(self.resumo, None)
        self.uso_multi = self._uso_do_escopo(self._escopo_de(self.efetivo))

    def _escopo_de(self, e):
        """Numa visão de um agente (foco ou atenção), só ele; na visão geral, o conjunto."""
        return e.sujeito if e.vista != "overview" and e.sujeito else self.cfg.visiveis

    def _uso_do_escopo(self, escopo):
        """O que o mascote lê: um agente visível, ou todos os visíveis. De uma fonte que não confirma, nada: nem
        trabalho, nem espera, nem limites. Os limites e o reset são os do Claude."""
        todos = [p for p in self.resumo.providers if not isinstance(escopo, str) or p.provider_id == escopo]
        confirmam = [p for p in todos if fonte_confirma(p.snapshot)]
        com_limites = next((p.snapshot for p in confirmam if p.provider_id == CLAUDE), None)
        urgente = self.resumo.mais_urgente
        if urgente is not None and urgente.provider_id not in {p.provider_id for p in confirmam}:
            urgente = None
        return uso_mascote(replace(self.resumo, total_sessoes=sum(p.sessoes for p in confirmam),
                                   trabalhando=sum(p.trabalhando for p in confirmam),
                                   aguardando=sum(p.aguardando for p in confirmam),
                                   erros=sum(p.erros for p in confirmam), mais_urgente=urgente), com_limites)

    def _quadro_multi(self, agora: float):
        """A resolução deste quadro: visão, foco, mascote, avatar e o que a IPC publica saem todos dela."""
        e = self.efetivo = self.seletor.escolher(self.resumo, agora)
        escopo = self._escopo_de(e)
        self.uso_multi = u = self._uso_do_escopo(escopo)
        u.fim_externo, u.terminou_em = True, self.fins.terminou_em(escopo, agora)
        claude = self.resumo.provider(CLAUDE)
        if claude is None or not fonte_confirma(claude.snapshot):
            self._resets = {}  # fora do conjunto, ou sem confirmação: a volta não é um reset
        if escopo != self._escopo:
            tem_claude = escopo == CLAUDE or (not isinstance(escopo, str) and CLAUDE in escopo)
            self.mascote.esquecer_fonte(self._resets if tem_claude else None)
            self._escopo = escopo
        self.mascote.ir_para(self.mascote.decidir(u, agora), agora)
        self._resets = self.mascote.lembranca_dos_resets() or self._resets
        if self.sujeito() != self.sujeito_atual:
            self.atualizar_avatar(agora)  # no mesmo quadro da seleção, com a transição de sempre
        return u

    def _publicar_multi(self) -> dict:
        e, c = self.efetivo, self.cfg
        return {"selected": list(c.visiveis),
                "providers": [{"id": p.provider_id, "state": p.estado, "eligible": p.provider_id in e.elegiveis}
                              for p in e.resumo.providers],
                "configured": {"view": c.vista, "focus": c.foco, "rotate": c.rotacao},
                "view": e.vista, "focus": e.foco, "focus_source": ORIGENS.get(e.origem), "reason": MOTIVOS_IPC[e.motivo],
                "notice": AVISOS_IPC.get(e.aviso), "subject": self.sujeito_atual[0]}

    # ---------- o agente do layout ----------
    def resolver_agente(self) -> bool:
        """Qual agente o layout em uso mostra agora, pelo que o StateStore sabe (sem coletar). Verdadeiro se a fonte do
        mascote mudou: aí a memória de atividade e de reset da anterior é esquecida. Sem troca para o Claude quando o
        escolhido está desligado, ausente ou fora do ar: a tela diz a condição dele."""
        if self.multi:
            fonte, self.visao_do_agente, self._info_agente = "multi", None, None
        else:
            escolha = self.cfg.agente_do_layout or CLAUDE  # o clássico, o Ombro e o Minimal sempre têm uma
            ligados = dict(self.nomes)
            store = self.monitor.store
            efetivo = (escolher_automatico((pid, store.sessions(pid)) for pid in ligados) if escolha == "automatic"
                       else escolha)
            visao, estado = None, "sem_agente"
            if efetivo is not None:
                nome = ligados.get(efetivo) or NOMES_AGENTE[efetivo]
                snap, sessoes = store.snapshot(efetivo), store.sessions(efetivo)
                if efetivo == CLAUDE and efetivo in ligados:
                    estado = condicao_de_agora(resumir_provider(efetivo, nome, snap, sessoes).estado, sessoes)
                # o Claude ligado com dados segue no desenho de sempre (com tudo confirmado, os mesmos quadros)
                if efetivo != CLAUDE or efetivo not in ligados or claude_sem_dados(estado, snap):
                    p = self.monitor.registry.get(efetivo) if efetivo in ligados else None
                    visao = visao_agente(efetivo, nome, efetivo in ligados, snap,
                                         sessoes, p is None or p.capabilities.attention,
                                         escolha == "automatic")
                    estado = visao.estado
            else:
                visao = visao_agente(None, "", False, None, ())
            self.agente_efetivo, self.visao_do_agente = efetivo, visao
            self._info_agente = {"selected": escolha, "effective": efetivo, "condition": estado}
            fonte = efetivo or "nenhum"
        mudou = self._fonte is not None and fonte != self._fonte
        # o avatar do agente novo entra já. Ao iniciar também, se o layout não é do Claude (o dele já é o inicial)
        if mudou or (self._fonte is None and fonte not in (CLAUDE, "multi")):
            self._trocou_fonte = True
        if mudou:
            self.mascote.esquecer_fonte()
            self._trabalhando_agente, self._perdas_agente = set(), None
            self._escopo, self._resets = None, {}
        self._fonte = fonte
        return mudou

    def _sumiu_sem_fim(self) -> bool:
        """Uma sessão do agente efetivo deixou de trabalhar sem um fim confirmado (sumiu, ficou desconhecida ou a
        origem saiu do ar), ou a coleta dele falhou: isso não é "concluído"."""
        pid = self.agente_efetivo
        sessoes = {s.session_id: s for s in self.monitor.store.sessions(pid)} if pid else {}
        snap = self.monitor.store.snapshot(pid) if pid else None
        sumiu = any(s is None or s.disconnected or s.activity not in (Activity.WORKING, Activity.IDLE)
                    for s in (sessoes.get(sid) for sid in self._trabalhando_agente))
        perdas = snap.unconfirmed if snap is not None else None
        perdeu = None not in (perdas, self._perdas_agente) and perdas != self._perdas_agente
        self._perdas_agente = perdas
        self._trabalhando_agente = {sid for sid, s in sessoes.items()
                                    if s.activity is Activity.WORKING and not s.disconnected}
        return sumiu or perdeu or snap is None or snap.status is SnapshotStatus.ERROR

    def _extra_do_agente(self) -> dict:
        """O argumento a mais dos desenhos quando o agente não é o Claude de sempre; senão nada."""
        if self.multi or self.visao_do_agente is None:
            return {}
        return {"visao": quadro_agente(self.visao_do_agente, datetime.now())}

    # ---------- desenho ----------
    def geometria(self) -> Geometria:
        """A resolução do quadro: a da tela escolhida agora (telas.py), ou a de sempre."""
        paisagem = self.cfg.paisagem_efetiva
        tamanho = getattr(self.saida, "tamanho_do_quadro", None)
        if tamanho is not None:
            return Geometria(*tamanho(paisagem))
        return Geometria(480, 320) if paisagem else Geometria(320, 480)

    def _na_geometria(self) -> dict:
        """O argumento a mais dos desenhos numa tela maior que a de sempre; senão nada."""
        g = self.geometria()
        return {"geometria": g} if g.k != 1 else {}

    def desenhar_animado(self, h, uso, agora_mono):
        if self.multi:
            e = self.efetivo
            return desenhar_multiagente(h, e.resumo, self.mascote, datetime.now(), agora_mono, e.vista, e.foco,
                                        aviso=e.aviso, **self._na_geometria())
        if self.cfg.layout == "minimal-v2":
            return desenhar_minimal(h, uso, self.mascote, datetime.now(), agora_mono,
                                    agente=self.agente_efetivo or "agentes", **self._extra_do_agente(),
                                    **self._na_geometria())
        return desenhar_ombro(h, uso, self.mascote, datetime.now(), agora_mono, **self._extra_do_agente(),
                              **self._na_geometria())

    def sincronizar_movimento(self) -> None:
        """Atualiza o "reduzir movimento" do mascote (a leitura do macOS, guardada por alguns segundos: nada de consulta
        por quadro) quando o avatar desenhado, ou o que entra numa troca, está no ciclo "rgb". Sem ciclo, nem consulta."""
        if self.mascote.usa_ciclo_rgb:
            self.mascote.movimento_reduzido = self.movimento.reduzido()

    def quadro(self, h, uso, agora_mono):
        self.agente_publicado = self._info_agente
        try:
            if self.cfg.animado:
                if self.multi:
                    self._quadro_multi(agora_mono)
                    self.multi_publicado = self._publicar_multi()
                else:
                    self.multi_publicado = None
                    self.mascote.ir_para(self.mascote.decidir(uso, agora_mono), agora_mono)
                self.trocar_pacote_se_seguro(agora_mono)
                self.sincronizar_movimento()
                return self.desenhar_animado(h, uso, agora_mono)
            self.multi_publicado = None
            self.trocar_pacote_se_seguro(agora_mono)  # sem o mascote na tela, os do app ainda trocam
            return desenhar(h, uso, paisagem_=self.cfg.paisagem_efetiva, **self._extra_do_agente(),
                            **self._na_geometria())
        except Exception:
            # Um erro no desenho é bug, não falha recuperável: registra com o contexto e fecha.
            log_render.critical("falha ao desenhar o quadro (layout %s, cloud %s); o Ombro vai fechar",
                                NOMES_LAYOUT[self.cfg.layout], self.mascote.estado, exc_info=True)
            raise SystemExit(1) from None

    def salvar_png(self, destino: Path) -> None:
        if self.hw and self.hw.macmon:
            time.sleep(1.5)  # espera a primeira amostra do macmon
        self.ler_hw()
        time.sleep(0.5)
        agora = time.monotonic()
        uso = self.ler_claude()
        self.atualizar_avatar(agora, ja=True)  # o avatar de quem o mascote representa, como no laço
        img = self.quadro(self.ler_hw(), uso, agora)
        if self.cfg.animado:  # sem mistura com o estado anterior, e já no meio do movimento
            self.mascote.anterior = None
            self.sincronizar_movimento()  # o "reduzir movimento" vale também no quadro final (o ciclo "rgb" fica parado)
            img = self.desenhar_animado(self.ler_hw(), self.ler_claude(), agora + 1.0)
        img.save(destino)
        log.info("quadro salvo em %s", curto(destino))

    # ---------- saída ----------
    def abrir_saida(self, abrir_navegador: Optional[bool] = None):
        """A tela USB (com --usb) ou o simulador. Um simulador sem a porta livre levanta OSError."""
        cfg = self.cfg
        if cfg.usb:
            from saida import TelaUSB, escolher_transporte

            transporte, aviso = escolher_transporte(cfg.transporte, cfg.revisao)
            if aviso:
                log_usb.warning(aviso)
            if cfg.transporte == "serial":  # a porta serial pedida às claras: só a tela de sempre, sem escolha
                self.saida = TelaUSB(cfg.revisao, cfg.porta, cfg.brilho, cfg.lib, paisagem=cfg.paisagem_efetiva,
                                     girar=cfg.girar, transporte=transporte)
                log.info("mandando para a tela (porta serial). Ctrl+C para sair.")
            else:
                import telas

                self.saida = telas.montar(brilho=cfg.brilho, paisagem=cfg.paisagem_efetiva, girar=cfg.girar,
                                          revisao=cfg.revisao, porta=cfg.porta, transporte=transporte, lib=cfg.lib)
                self.saida.atualizar()
                log.info("telas USB: a TURZX 5,2\" tem prioridade; senão, a revisão %s. Ctrl+C para sair.", cfg.revisao)
        else:
            from saida import Simulador

            self.saida = Simulador(cfg.porta_sim, paisagem=cfg.paisagem_efetiva)
            log.info("simulador em %s  (Ctrl+C para sair)", self.saida.url)
            abrir = (not cfg.nao_abrir) if abrir_navegador is None else abrir_navegador
            if abrir:
                webbrowser.open(self.saida.url)
        return self.saida

    # ---------- o laço ----------
    def laco(self, parar: Callable[[], bool]) -> None:
        demo_ciclo = bool(self.demo and self.cfg.demo_ciclo > 0)
        estat = Estatisticas(self.saida, time.monotonic())
        if hasattr(self.saida, "interromper"):  # a tela USB para de mandar um quadro quando chega um pedido
            self.saida.interromper = lambda: not self._pedidos.empty()
        diag = medicao.do_ambiente(time.monotonic())  # None, a não ser numa sessão de diagnóstico
        if diag is not None:
            log.info("diagnóstico de tempos ligado (%s): um resumo a cada %.0f s", medicao.VARIAVEL, medicao.JANELA_S)
            if hasattr(self.saida, "medir"):
                self.saida.medir = diag.medir
        volta_anterior = None  # o começo da volta anterior com a tela pronta
        self._atendendo = True
        try:
            while not parar():
                inicio = time.monotonic()
                volta = perf_counter() if diag else 0.0
                intervalo = self.cfg.intervalo_efetivo  # lido a cada volta: o layout (e o intervalo) mudam ao vivo
                # a tela é escolhida antes do desenho: o quadro (e a prévia) já saem na resolução dela
                atualizar = getattr(self.saida, "atualizar", None)
                if atualizar is not None and atualizar():
                    self._redesenhar = True
                pronta = self.saida.pronta()
                if diag:
                    if not pronta:
                        diag.medir("voltas_sem_tela")
                    elif volta_anterior is not None:
                        diag.medir("ciclo_ms", (volta - volta_anterior) * 1000)
                    volta_anterior = volta if pronta else None
                # tela USB fora e ainda não é hora de tentar de novo: nada a mandar. O quadro ainda é desenhado de
                # vez em quando (e logo depois de uma mudança de preferência), para a prévia não parar no passado
                if not pronta and not self._redesenhar and inicio - self._ultimo_desenho < SEM_TELA_S:
                    estat.contar(inicio, None)
                    if diag:
                        diag.publicar_se_hora(time.monotonic())
                    self.esperar(max(0.05, intervalo), parar)
                    continue
                self._redesenhar = False
                if self._uso is None or inicio - self._ultimo_uso >= INTERVALO_CLAUDE or demo_ciclo:
                    self._uso, self._ultimo_uso = self.ler_claude(), inicio  # problemas na leitura vão para o log
                    self.coletado_em = datetime.now()
                    self.atualizar_avatar(inicio, ja=self._trocou_fonte)
                    self._trocou_fonte = False
                    if self.ao_coletar is not None:
                        self.ao_coletar()
                self.ultimo_hw = self.ler_hw()  # o ombrod publica CPU e RAM a partir desta leitura
                antes_do_desenho = perf_counter() if diag else 0.0
                img = self.quadro(self.ultimo_hw, self._uso, inicio)
                if diag and pronta:
                    diag.medir("desenho_ms", (perf_counter() - antes_do_desenho) * 1000)
                if pronta:
                    self.saida.mostrar(img)
                self.ultimo_quadro, self.ultimo_quadro_em = img, datetime.now()
                self._ultimo_desenho = inicio
                self.quadros += 1
                estat.contar(time.monotonic(), (time.monotonic() - inicio) * 1000)
                if diag:
                    if pronta:
                        diag.medir("trabalho_ms", (perf_counter() - volta) * 1000)
                    diag.publicar_se_hora(time.monotonic())  # antes da espera, que desconta o tempo gasto
                self.esperar(max(0.05, intervalo - (time.monotonic() - inicio)), parar)
        finally:
            self._atendendo = False
            if diag is not None:
                diag.publicar(time.monotonic())  # o que sobrou da última janela
                if hasattr(self.saida, "medir"):
                    self.saida.medir = None

    def esperar(self, segundos: float, parar: Callable[[], bool] = lambda: False) -> None:
        """Dorme até `segundos`, atendendo os pedidos que chegarem nesse meio tempo."""
        fim = time.monotonic() + segundos
        while True:
            resta = fim - time.monotonic()
            if resta <= 0:
                return
            try:
                pedido = self._pedidos.get(timeout=resta)
            except queue.Empty:
                return
            pedido.executar()
            if parar() or self._redesenhar:  # fechando, ou uma preferência mudou: o quadro novo sai agora
                return

    def acordar(self) -> None:
        """Interrompe a espera entre quadros (para um sinal ser atendido na hora). Seguro num tratador de sinal."""
        self._pedidos.put(_Pedido(None))

    def executar(self, fn: Callable, timeout: float = 2.0):
        """Roda `fn()` no laço, entre dois quadros, e devolve o resultado. Chamado de outra thread."""
        if not self._atendendo:
            raise Indisponivel("o Ombro não está atendendo pedidos agora")
        pedido = _Pedido(fn)
        self._pedidos.put(pedido)
        if not pedido.feito.wait(timeout):
            if pedido.cancelar():
                raise TimeoutError("o laço do Ombro não respondeu a tempo")
            pedido.feito.wait()  # o laço já começou a atender: espera terminar, para não dizer "nada mudou" errado
        if pedido.erro is not None:
            raise pedido.erro
        return pedido.resultado

    def recusar_pedidos(self) -> None:
        """Para de aceitar pedidos e libera quem estava esperando um (fechando)."""
        self._atendendo = False
        while True:
            try:
                pedido = self._pedidos.get_nowait()
            except queue.Empty:
                return
            pedido.erro = Indisponivel("o Ombro está fechando")
            pedido.feito.set()

    # ---------- mudanças ao vivo (só dentro do laço, via executar) ----------
    def aplicar_cfg(self, novo: OmbroConfig) -> list:
        """O único caminho de uma mudança de preferência com o Ombro rodando: põe `novo` em uso e acerta tudo o
        que depende dele (brilho e orientação da tela, layout, cores, avatares, visão). Não reabre a tela nem mexe
        nos agentes, nas sessões ou no banco. Voltar atrás é chamar de novo com a configuração de antes.

        Devolve as chaves cujo efeito na tela física ficou para quando ela reconectar (a tela USB está fora): a
        configuração já vale, o desenho e a prévia já mudaram, e a tela recebe brilho e orientação ao voltar.

        Um brilho novo numa tela sem esse controle levanta BrilhoNaoSuportado, sem mudar nada."""
        if novo.brilho != self.cfg.brilho and not self.aceita_brilho():
            raise BrilhoNaoSuportado()
        antes, self.cfg = self.cfg, novo
        adiadas = []
        if novo.brilho != antes.brilho:
            definir = getattr(self.saida, "definir_brilho", None)
            if definir is not None and not definir(novo.brilho):
                adiadas.append("brilho")
        if (novo.paisagem_efetiva, novo.girar) != (antes.paisagem_efetiva, antes.girar):
            definir = getattr(self.saida, "definir_orientacao", None)
            if definir is not None and not definir(novo.paisagem_efetiva, novo.girar):
                adiadas += [k for k in DA_ORIENTACAO if getattr(novo, k) != getattr(antes, k)]
        if novo.layout != antes.layout:
            self._uso = None  # a próxima volta do laço coleta de novo (o multiagente precisa do resumo)
            log.info("layout: %s", NOMES_LAYOUT[novo.layout])
        if (novo.vista, novo.foco, novo.rotacao, novo.intervalo_rotacao) != (antes.vista, antes.foco, antes.rotacao,
                                                                              antes.intervalo_rotacao):
            self.seletor = self.seletor.com(novo.vista, novo.foco, novo.rotacao, novo.intervalo_rotacao)
        if novo.layout != antes.layout:  # entrar ou sair do Multiagente: a alternância e os fins começam sem passado
            self.seletor, self.efetivo, self.multi_publicado = self._novo_seletor(novo), None, None
            self.fins.esquecer_ciclos()
        trocou_agente = False
        if (novo.layout, novo.agente_auto, novo.agente_classico, novo.agente_minimal) != (
                antes.layout, antes.agente_auto, antes.agente_classico, antes.agente_minimal):
            self._uso = None  # o que o cloud lê é o do agente novo
            trocou_agente = self.resolver_agente()
        if novo.cor_mascote != antes.cor_mascote:
            self.mascote.cor_fixa = novo.cor_mascote_rgb
            self.mascote.cor = self.mascote._cor_do_estado()  # sem cor fixa, volta à do agente (ou a uma sorteada)
        if novo.cor_modo != antes.cor_modo:
            self.mascote.definir_cor_modo(novo.cor_modo)
        multi_mudou = self.multi and (novo.layout, novo.visiveis, novo.conjunto_escolhido, novo.vista, novo.foco,
                                      novo.rotacao, novo.intervalo_rotacao) != (
            antes.layout, antes.visiveis, antes.conjunto_escolhido, antes.vista, antes.foco, antes.rotacao,
            antes.intervalo_rotacao)
        if multi_mudou:
            if novo.visiveis != antes.visiveis:
                self._uso = None  # os ciclos do conjunto novo começam na próxima coleta
            self._compor_multi()  # a prévia e o avatar não esperam por ela
        if novo.pacote_animacao != antes.pacote_animacao:
            self.animacoes.pedir(novo.pacote_animacao)  # só a última escolha vale
            self.trocar_pacote_se_seguro(time.monotonic())  # nada em andamento: troca já (app e telinha)
        if novo.cores_avatares != antes.cores_avatares:
            # só as entradas de cor: nenhuma troca imediata de avatar (uma edição de outro id não corta a transição em
            # andamento); a do avatar desenhado e a do que entra no meio da troca são lidas na hora de desenhar
            self.mascote.definir_entradas(self.entradas_de_cor())
        if trocou_agente or multi_mudou or (novo.avatares, novo.avatar_sorteio, novo.cor_modo, novo.layout) != (
                antes.avatares, antes.avatar_sorteio, antes.cor_modo, antes.layout):
            self.atualizar_avatar(time.monotonic(), ja=True)  # o mascote troca sem esperar o estado mudar
        self._redesenhar = True
        return adiadas

    def aceita_brilho(self) -> bool:
        """Falso só numa tela USB escolhida que não tem o controle (telas.py)."""
        aceita = getattr(self.saida, "aceita_brilho", None)
        return aceita is None or aceita()

    def definir_brilho(self, valor: int) -> bool:
        """Muda o brilho. Verdadeiro se chegou a uma tela de verdade agora (no simulador, não há brilho). Numa tela
        sem o controle, levanta BrilhoNaoSuportado, mesmo com o valor que já está em uso."""
        if not self.aceita_brilho():
            raise BrilhoNaoSuportado()
        adiadas = self.aplicar_cfg(replace(self.cfg, brilho=valor))
        return hasattr(self.saida, "definir_brilho") and "brilho" not in adiadas

    def definir_layout(self, layout: str) -> None:
        self.aplicar_cfg(replace(self.cfg, layout=layout))

    def definir_cor(self, cor: Optional[str]) -> None:
        self.aplicar_cfg(replace(self.cfg, cor_mascote=cor))

    def definir_vista(self, **mudancas) -> None:
        self.aplicar_cfg(replace(self.cfg, **mudancas))

    # ---------- o pacote de animações (só dentro do laço) ----------
    def atividade(self) -> Atividade:
        """As sessões em andamento de todos os agentes ligados, seja qual for o layout ou a visão em foco."""
        store = self.monitor.store
        return Atividade.das_sessoes(self.coletado_em is not None,
                                     ((p.provider_id, store.sessions(p.provider_id)) for p in self.monitor.registry))

    def trocar_pacote_se_seguro(self, agora: float) -> bool:
        """Se há uma troca de pacote pendente e é um momento seguro (ombro/animacoes.py), troca agora: a telinha no
        próximo quadro e o app no próximo retrato. Num layout sem o mascote (o clássico), só a atividade dos agentes
        conta. Verdadeiro se trocou. Chamado a cada quadro, então também acompanha há quanto tempo está tudo quieto."""
        a = self.animacoes
        na_tela = self.cfg.animado
        trocou = False
        if a.pode_trocar(agora, self.atividade(), lambda: not na_tela or self.mascote.momento_seguro(agora)):
            try:
                self.mascote.usar_pacote(a.desejado, agora, ja=not na_tela)
            except Exception as e:  # noqa: BLE001 - o pacote não carregou: segue o que está em uso
                a.recusar(a.desejado, e)
            else:
                a.confirmar(a.desejado)
                self._redesenhar = trocou = True
        publicado = a.como_dict()
        if publicado != self.animacao_publicada:
            self.animacao_publicada = publicado
        return trocou

    # ---------- o avatar do mascote ----------
    def _sessao_relevante(self, provider: str) -> Optional[str]:
        """A sessão que o mascote representa num agente: a que espera você, senão a que trabalha, senão a mais recente."""
        lista = [s for s in self.monitor.store.sessions(provider) if not s.disconnected]
        if not lista:
            return None
        def peso(s):
            esperando = s.attention in (Attention.WAITING_USER, Attention.WAITING_APPROVAL, Attention.ERROR)
            return (esperando, s.activity is Activity.WORKING, s.updated_at or datetime.min)
        return max(lista, key=peso).session_id

    def sujeito(self) -> tuple:
        """(agente, sessão) de quem o mascote fala. Nos layouts de um agente, o agente do layout (None no automático sem
        candidato: o avatar do Ombro). No multiagente, o da resolução em uso (core/selecao); na visão geral em alerta ou
        reset, o Claude, que é de quem são os limites."""
        if not self.multi:
            pid = self.agente_efetivo
            return (pid, self._sessao_relevante(pid)) if pid else (None, None)
        e = self.efetivo
        if e is None:
            return None, None
        pid = e.sujeito
        claude = e.resumo.provider(CLAUDE)
        if (e.vista == "overview" and self.mascote.estado in DO_CLAUDE and claude is not None
                and fonte_confirma(claude.snapshot)):
            pid = CLAUDE
        if pid is None:
            return None, None
        return pid, e.sessao or self._sessao_relevante(pid)

    def avatar_de(self, provider: Optional[str], sessao: Optional[str] = None) -> "avatares.Avatar":
        pref = self.cfg.avatar(provider or "padrao")
        return avatares.escolher(pref, provider, self.cfg.avatar_sorteio, self.semente, sessao)

    def cor_de(self, provider: Optional[str], av: "avatares.Avatar") -> tuple:
        cat = avatares.catalogo()
        return avatares.cor_hex(cat.cor_agente.get(provider, av.cor) if provider else av.cor)

    def entradas_de_cor(self) -> dict:
        """As cores pedidas por id de avatar (config.cores_avatares) como o mascote as lê: "default" -> ("padrao",), a cor
        original (a do agente, por cima do cor_mascote/cor_modo); "rgb" -> ("rgb",), o ciclo; "#RRGGBB" -> ("fixa", rgb).
        Sem entrada, o avatar herda o que valia antes."""
        out = {}
        for aid, valor in self.cfg.cores_avatares:
            if valor == "default":
                out[aid] = ("padrao",)
            elif valor == "rgb":
                out[aid] = ("rgb",)
            else:
                out[aid] = ("fixa", avatares.cor_hex(valor))
        return out

    def atualizar_avatar(self, agora: float, ja: bool = False) -> None:
        """Pede ao mascote o avatar de quem ele representa agora (entra na próxima troca de estado)."""
        provider, sessao = self.sujeito_atual = self.sujeito()
        av = self.avatar_de(provider, sessao)  # a cor pedida é do avatar já resolvido (inclusive o aleatório por sessão)
        self.mascote.definir_entradas(self.entradas_de_cor())
        self.mascote.usar(av, self.cor_de(provider, av), agora, ja=ja)

    def avatares_resolvidos(self) -> dict:
        """O avatar e a cor de cada agente agora (o "aleatório ao iniciar" já sorteado), para a IPC."""
        out = {}
        for p in (*[pid for pid, _ in self.nomes], None):
            av = self.avatar_de(p)
            out[p or "padrao"] = {"avatar": av.id, "color": "#%02X%02X%02X" % self.cor_de(p, av),
                                  "choice": self.cfg.avatar(p or "padrao")}
        return out

    def definir_avatar(self, chave: str, valor) -> None:
        """Mudou uma preferência de avatar ou de cor: vale na hora (o mascote troca sem esperar o estado mudar)."""
        from .preferencias import aplicar_em

        self.aplicar_cfg(aplicar_em(self.cfg, {chave: valor}))

    # ---------- fim ----------
    def fechar(self) -> None:
        """Solta tudo, nesta ordem: pedidos pendentes, tela, banco (pelo monitor) e o leitor de hardware."""
        self.recusar_pedidos()
        if self.saida is not None:
            try:
                self.saida.fechar()
            except Exception:  # noqa: BLE001 - fechar é arrumação; o resto ainda precisa fechar
                log.debug("erro ao fechar a saída (ignorado)", exc_info=True)
        self.monitor.fechar()
        if self.hw:
            self.hw.parar()
