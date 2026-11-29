"""O Multiagente: quem aparece, qual visão vale agora, quem o mascote representa e quando um trabalho terminou.

Uma só resolução, usada pelo desenho, pelo mascote, pelo avatar e pela IPC. Entram o resumo dos agentes visíveis, a
preferência (visão, foco, alternância) e o relógio; a preferência nunca é reescrita.

  - elegível (foco automático e alternância): visível, monitorado, com uma fonte que confirma o que diz e pelo menos
    uma sessão de agora. "Sem notícias" continua elegível, com o rótulo dele;
  - urgência confirmada de um visível: a visão "attention", enquanto durar; depois, o que valia;
  - alternância: a visão geral e cada elegível; a urgência suspende e depois retoma o mesmo passo, com o tempo que
    faltava.

Fins (de qualquer agente): "concluído" só com um fim confirmado. Uma sessão que trabalhava e ficou sem notícias,
sumiu, perdeu a fonte ou ficou numa coleta que falhou é uma perda: o trabalho em andamento (daquele agente, e do
conjunto de que ele faz parte) termina sem comemoração. O próximo trabalho confirmado volta a contar.

Só biblioteca padrão e o core; sem relógio escondido.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Dict, Iterable, Optional, Sequence, Tuple

from .models import Activity, ProviderSnapshot, SnapshotStatus
from .resumo import URGENCIA, ResumoGlobal, ResumoProvider, Urgente, mais_urgente, resumir_provider

# estados em que o que se sabe do agente não é de agora (ou não há o que saber)
INUTILIZAVEIS = ("desligado", "nao_instalado", "nao_configurado", "indisponivel", "incompativel", "conflito",
                 "nao_verificado", "coletando", "sem_plugin", "desconectado")


def fonte_confirma(snap: Optional[ProviderSnapshot]) -> bool:
    """A última coleta das sessões deu certo? Durante a tolerância de uma falha o estado antigo segue na tela, mas não
    confirma nada."""
    return snap is not None and snap.status is not SnapshotStatus.ERROR and "sessions" not in snap.failed


def utilizavel(p: ResumoProvider) -> bool:
    return p.estado not in INUTILIZAVEIS and fonte_confirma(p.snapshot)


def elegivel(p: ResumoProvider) -> bool:
    return utilizavel(p) and p.sessoes > 0


def _sem_noticias(p: ResumoProvider) -> bool:
    return p.snapshot is not None and any(
        s.activity is Activity.UNKNOWN and s.attention not in URGENCIA and not s.disconnected for s in p.snapshot.sessions)


def resumo_do_conjunto(store, visiveis: Sequence[str], monitorados: Dict[str, str], escolhido: bool,
                       nomes: Optional[Dict[str, str]] = None) -> ResumoGlobal:
    """O resumo só dos agentes visíveis, na ordem deles. Um visível que não é monitorado continua com a linha
    ("desligado"). A urgência é só a confirmada: de uma fonte que respondeu agora, e nunca um limite com número velho.
    `escolhido`: o conjunto foi escolhido por você (então quem não está instalado também aparece)."""
    provs, sessoes = [], {}
    for pid in visiveis:
        if pid not in monitorados:
            provs.append(ResumoProvider(pid, (nomes or {}).get(pid, pid), "desligado"))
            continue
        sessoes[pid] = store.sessions(pid)
        p = resumir_provider(pid, monitorados[pid], store.snapshot(pid), sessoes[pid])
        if p.estado == "ocioso" and _sem_noticias(p):
            p = replace(p, estado="desconhecido")  # com uma sessão sem notícias, ninguém afirma que está ocioso
        provs.append(p)
    confirmam = [p for p in provs if utilizavel(p)
                 and not (p.estado == "alerta" and p.snapshot.quotas is not None and p.snapshot.quotas.stale)]
    return ResumoGlobal(
        providers=tuple(provs),
        total_sessoes=sum(p.sessoes for p in provs),
        trabalhando=sum(p.trabalhando for p in provs),
        aguardando=sum(p.aguardando for p in provs),
        erros=sum(p.erros for p in provs),
        mais_urgente=mais_urgente(confirmam, sessoes),
        escolhido=escolhido,
    )


@dataclass(frozen=True)
class Efetivo:
    """O que vale agora no Multiagente."""
    resumo: ResumoGlobal  # só os visíveis
    vista: str  # "overview", "focus" ou "attention"
    foco: Optional[str]  # o agente da visão focus
    sujeito: Optional[str]  # quem o mascote representa (None: ninguém em especial)
    motivo: str  # "configurada", "urgencia" ou "rotacao"
    origem: Optional[str] = None  # de onde veio o foco: "manual", "automatico" ou "rotacao"
    aviso: Optional[str] = None  # na visão focus sem o que mostrar: "fora_da_selecao" ou "sem_elegivel"

    @property
    def elegiveis(self) -> Tuple[str, ...]:
        return tuple(p.provider_id for p in self.resumo.providers if elegivel(p))

    @property
    def sessao(self) -> Optional[str]:
        """A sessão urgente do sujeito, quando é ela que está em destaque."""
        u = self.resumo.mais_urgente
        if self.motivo == "urgencia" and u is not None and u.sessao is not None:
            return u.sessao.session_id
        return None


Automatico = Callable[[Iterable[tuple]], Optional[str]]


class SeletorDeVista:
    """A preferência do Multiagente e o passo da alternância. Determinístico: o mesmo resumo e os mesmos relógios dão a
    mesma sequência."""

    def __init__(self, vista: str = "overview", foco: Optional[str] = None, rotacao: bool = False, intervalo: float = 15.0,
                 automatico: Optional[Automatico] = None):
        self.vista, self.foco, self.rotacao, self.intervalo = vista, foco, rotacao, max(5.0, intervalo)
        self._automatico = automatico
        self._passo: Optional[str] = None  # "overview" ou o agente mostrado
        self._desde = 0.0
        self._parado_em: Optional[float] = None  # quando uma urgência suspendeu a alternância

    def com(self, vista: str, foco: Optional[str], rotacao: bool, intervalo: float) -> "SeletorDeVista":
        """Um seletor com a preferência nova. A alternância que segue igual não recomeça."""
        novo = SeletorDeVista(vista, foco, rotacao, intervalo, self._automatico)
        if self.rotacao and rotacao and novo.intervalo == self.intervalo:
            novo._passo, novo._desde, novo._parado_em = self._passo, self._desde, self._parado_em
        return novo

    def escolher(self, resumo: ResumoGlobal, agora: Optional[float]) -> Efetivo:
        """`agora` (relógio monotônico) None: só consulta, sem andar a alternância."""
        urgente: Optional[Urgente] = resumo.mais_urgente
        if urgente is not None:
            if self.rotacao and agora is not None and self._parado_em is None:
                self._andar(resumo, agora)
                self._parado_em = agora
            return Efetivo(resumo, "attention", None, urgente.provider_id, "urgencia")
        if self.rotacao:
            if agora is not None:
                if self._parado_em is not None:  # o tempo parado não conta
                    self._desde += agora - self._parado_em
                    self._parado_em = None
                self._andar(resumo, agora)
            passo = self._passo if self._passo in self._ciclo(resumo) else "overview"
            if passo == "overview":
                return Efetivo(resumo, "overview", None, self._da_visao_geral(resumo), "rotacao")
            return Efetivo(resumo, "focus", passo, passo, "rotacao", origem="rotacao")
        if self.vista == "attention":
            return Efetivo(resumo, "attention", None, None, "configurada")
        if self.vista == "focus":
            return self._focado(resumo)
        return Efetivo(resumo, "overview", None, self._da_visao_geral(resumo), "configurada")

    def _focado(self, resumo: ResumoGlobal) -> Efetivo:
        if self.foco:  # o escolhido fica, indisponível ou não: a tela diz a condição, sem trocar por outro
            if resumo.provider(self.foco) is None:
                return Efetivo(resumo, "focus", self.foco, None, "configurada", "manual", "fora_da_selecao")
            return Efetivo(resumo, "focus", self.foco, self.foco, "configurada", "manual")
        candidatos = [p for p in resumo.providers if elegivel(p)]
        if not candidatos:
            return Efetivo(resumo, "focus", None, None, "configurada", "automatico", "sem_elegivel")
        escolha = (self._automatico((p.provider_id, p.snapshot.sessions) for p in candidatos) if self._automatico
                   else candidatos[0].provider_id)
        return Efetivo(resumo, "focus", escolha, escolha, "configurada", "automatico")

    @staticmethod
    def _da_visao_geral(resumo: ResumoGlobal) -> Optional[str]:
        """O único que trabalha; senão o único com sessões; senão ninguém."""
        candidatos = [p for p in resumo.providers if elegivel(p)]
        for grupo in ([p for p in candidatos if p.trabalhando], candidatos):
            if len(grupo) == 1:
                return grupo[0].provider_id
        return None

    @staticmethod
    def _ciclo(resumo: ResumoGlobal) -> list:
        return ["overview"] + [p.provider_id for p in resumo.providers if elegivel(p)]

    def _andar(self, resumo: ResumoGlobal, agora: float) -> None:
        ciclo = self._ciclo(resumo)
        if self._passo is None:
            self._passo, self._desde = "overview", agora
        elif self._passo not in ciclo:  # saiu da lista: o seguinte na ordem da tela, com o tempo cheio
            ordem = ["overview"] + [p.provider_id for p in resumo.providers]
            depois = ordem[ordem.index(self._passo) + 1:] if self._passo in ordem else []
            self._passo, self._desde = next((x for x in depois if x in ciclo), "overview"), agora
        else:
            passos = int((agora - self._desde) // self.intervalo)
            if passos > 0:
                self._passo = ciclo[(ciclo.index(self._passo) + passos) % len(ciclo)]
                self._desde += passos * self.intervalo


# ---------- fins ----------
@dataclass(frozen=True)
class Fato:
    """O que uma coleta diz do trabalho de um agente."""
    trabalhando: bool = False
    esperando: bool = False
    perdeu: bool = False


class _Ciclo:
    """Um período de trabalho de um escopo (um agente, ou o conjunto) e como ele terminou."""

    def __init__(self):
        self.ativo = self.sujo = self.pendente = False
        self.fim: Optional[float] = None  # quando terminou com tudo confirmado (relógio monotônico do desenho)

    def andar(self, f: Fato) -> None:
        if f.trabalhando:
            self.sujo = f.perdeu or (self.ativo and self.sujo)
            self.ativo, self.pendente, self.fim = True, False, None
            return
        if self.ativo and not (self.sujo or f.perdeu or f.esperando):
            self.pendente = True
        elif f.esperando or f.perdeu:
            self.pendente, self.fim = False, None
        self.ativo = self.sujo = False


class Fins:
    """Acompanha, coleta a coleta, quem trabalhava e como deixou de trabalhar."""

    def __init__(self):
        self.perdas: Dict[str, int] = {}  # por agente; só sobe (a IPC publica, para o app não comemorar uma perda)
        self._trabalhando: Dict[str, set] = {}
        self._contador: Dict[str, int] = {}
        self._ciclos: Dict[object, _Ciclo] = {}

    def observar(self, store, agentes: Iterable[str]) -> Dict[str, Fato]:
        fatos = {}
        for pid in agentes:
            snap = store.snapshot(pid)
            confirma = fonte_confirma(snap)
            sessoes = {s.session_id: s for s in store.sessions(pid)}
            antes = self._trabalhando.get(pid, set())
            perdeu = any(not confirma or s is None or s.disconnected
                         or s.activity not in (Activity.WORKING, Activity.IDLE) for s in map(sessoes.get, antes))
            if snap is not None:  # quem conta as próprias perdas (o OpenCode)
                perdeu = perdeu or snap.unconfirmed != self._contador.get(pid, snap.unconfirmed)
                self._contador[pid] = snap.unconfirmed
            atuais = [s for s in sessoes.values() if confirma and not s.disconnected]
            self._trabalhando[pid] = {s.session_id for s in atuais if s.activity is Activity.WORKING}
            if perdeu:
                self.perdas[pid] = self.perdas.get(pid, 0) + 1
            fatos[pid] = Fato(bool(self._trabalhando[pid]), any(s.attention in URGENCIA for s in atuais), perdeu)
        return fatos

    def andar(self, fatos: Dict[str, Fato], visiveis: Sequence[str]) -> None:
        """Os ciclos do Multiagente: um por agente visível e um do conjunto. Um conjunto novo começa sem passado."""
        todos = tuple(visiveis)
        escopos = {pid: fatos.get(pid, Fato()) for pid in todos}
        escopos[todos] = Fato(*(any(getattr(f, c) for f in escopos.values())
                                for c in ("trabalhando", "esperando", "perdeu")))
        self._ciclos = {k: self._ciclos.get(k) or _Ciclo() for k in escopos}
        for k, f in escopos.items():
            self._ciclos[k].andar(f)

    def esquecer_ciclos(self) -> None:
        self._ciclos = {}

    def terminou_em(self, escopo, agora: float) -> Optional[float]:
        """Quando o escopo (um agente, ou a tupla dos visíveis) terminou com tudo confirmado; None se não terminou. O fim
        visto numa coleta ganha o horário do primeiro desenho depois dela."""
        for c in self._ciclos.values():
            if c.pendente:
                c.pendente, c.fim = False, agora
        c = self._ciclos.get(escopo)
        return c.fim if c else None
