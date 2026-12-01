"""Provider do OpenAI Codex, pelos hooks oficiais (~/.codex/hooks.json).

Eventos usados (https://learn.chatgpt.com/docs/hooks): SessionStart, UserPromptSubmit,
PermissionRequest, PostToolUse, PostModelRequest, Stop, Interrupt e SessionEnd. O id da sessão é o
`session_id` que o Codex manda (o mesmo em todos os eventos da sessão; subagentes usam o do pai).

Não usa o App Server: ele exige que o Ombro abra o seu próprio processo do Codex, só observa as
threads que esse processo abrir (não as do seu terminal ou do app) e a documentação não garante
que ler limites não tenha efeito. Por isso tokens e limites do Codex ficam indisponíveis. Também não
lê os arquivos internos de sessão (~/.codex/sessions), que a própria OpenAI diz não serem estáveis.

A integração só é "ok" se o hooks.json estiver como o instalador do Ombro o deixa (a mesma análise de
ombro/integracoes.py, refeita a cada coleta). Incompleto, em conflito ou inválido nunca é "ok", mesmo que
eventos já tenham chegado. Sem nenhuma entrada global, eventos que chegam (hooks de um projeto) valem. O Ombro
não sabe se o Codex confia nos hooks: sem evento observado, só orienta a conferir em /hooks.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from core.caixa import EventoLocal
from core.models import Activity, AgentSession, Attention, ProviderSnapshot
from core.providers import ProviderCapabilities
from core.rastreador import Transicao

from . import codex_cli
from .hooks import CACHE_DETECCAO_S, ProviderPorHooks

PROVIDER_ID = "codex"
NORMAL = Transicao(Activity.IDLE, Attention.NONE)
TRABALHANDO = Transicao(Activity.WORKING, Attention.NONE)
_REPARE = "Confira em Agentes."
PROBLEMAS = {  # estado dos hooks -> o que dizer
    "partial": f"Os hooks do Ombro no Codex estão incompletos ou desatualizados. {_REPARE}",
    "imported": f"O arquivo do Codex tem hooks importados do Cursor, que não informam o Codex. {_REPARE}",
    "conflict": f"Os hooks do Ombro no Codex estão em conflito com entradas que ele não reconhece. {_REPARE}",
    "invalid": f"Os hooks do Codex estão num arquivo inválido. {_REPARE}",
}
SEM_EVENTO = ("Hooks configurados; nenhum evento do Codex observado desde que o monitoramento iniciou. "
              "Confira os hooks no Codex (/hooks).")


class CodexProvider(ProviderPorHooks):
    provider_id = PROVIDER_ID
    display_name = "Codex"
    capabilities = ProviderCapabilities(sessions=True, attention=True, events=True)
    executaveis = ("codex",)
    apps = ("/Applications/Codex.app",)

    def instalado(self) -> bool:
        """A CLI (também fora do PATH do app: providers/codex_cli.py) ou o app. Só localiza, não executa."""
        return codex_cli.localizar() is not None or any(Path(a).exists() for a in self.apps)

    def estado_dos_hooks(self) -> str:
        """configured, partial, imported, conflict, invalid ou not_configured: o que o instalador diria ($CODEX_HOME)."""
        from ombro import integracoes  # aqui dentro: o instalador também usa este pacote

        try:
            a = integracoes.analisar(integracoes.ALVOS[PROVIDER_ID], instalado=False)
        except OSError:
            return "invalid"  # não dá para ler: não se afirma que está tudo bem
        return "imported" if a.estado == "partial" and a.importadas else a.estado

    def configurado(self) -> bool:
        return self.estado_dos_hooks() == "configured"

    def integracao(self) -> str:
        return self._integracao(self.estado_dos_hooks())

    def _integracao(self, hooks: str) -> str:
        if hooks == "configured":
            return "ok"
        if hooks in PROBLEMAS:
            return "not_configured"
        if self.rastreador.ultimo_evento is not None:
            return "ok"  # sem hooks globais e com eventos chegando: hooks de um projeto
        agora = self._monotonic()
        if self._deteccao is None or agora - self._deteccao[0] > CACHE_DETECCAO_S:
            self._deteccao = (agora, self.instalado(), False)  # só a procura pela ferramenta é guardada
        return "not_configured" if self._deteccao[1] else "not_installed"

    def collect(self) -> ProviderSnapshot:
        agora = self._relogio()
        hooks = self.estado_dos_hooks()
        detalhe = PROBLEMAS.get(hooks)
        if hooks == "configured" and self.rastreador.ultimo_evento is None:
            detalhe = SEM_EVENTO
        return ProviderSnapshot(self.provider_id, agora, sessions=self.rastreador.sessoes(agora),
                                integration=self._integracao(hooks), condition_detail=detalhe)

    def mapear(self, ev: EventoLocal, atual: Optional[AgentSession]) -> Optional[Transicao]:
        nome = ev.event
        if nome == "SessionEnd":
            return Transicao(fim=True)
        if nome == "SessionStart":
            return NORMAL if atual is None else None  # retomar uma sessão não diz o que ela está fazendo
        if nome in ("UserPromptSubmit", "PostToolUse"):
            return TRABALHANDO  # PostToolUse depois de uma aprovação: voltou a trabalhar
        if nome == "PermissionRequest":
            return Transicao(Activity.WORKING, Attention.WAITING_APPROVAL)  # o turno segue aberto, parado em você
        if nome == "PostModelRequest":
            return Transicao(attention=Attention.ERROR) if ev.detail == "failed" else None
        if nome in ("Stop", "Interrupt"):
            erro = atual is not None and atual.attention is Attention.ERROR and nome == "Stop"
            return Transicao(Activity.IDLE, Attention.ERROR if erro else Attention.NONE)  # o erro fica até o próximo prompt
        return None
