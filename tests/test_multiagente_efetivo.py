"""O Multiagente com um conjunto de agentes visíveis e uma só resolução do que aparece: configuração, visão, foco,
rotação, atenção, mascote, conclusões e o que a IPC publica. Dados sintéticos; sem USB, sem rede, sem agentes."""
import base64
import io
import itertools
import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from PIL import Image

import avatares
import layout_multiagente as lm
from apresentacao import escolher_automatico
from config import PROVIDERS, ConfigInvalida, OmbroConfig, resolver
from core.models import Activity as A
from core.models import AgentSession, ProviderSnapshot, QuotaReport, QuotaWindow, SnapshotStatus
from core.models import Attention as T
from core.selecao import SeletorDeVista, resumo_do_conjunto
from core.state import StateStore
from coletores.hardware import Hardware
from ombro.app import Aplicacao
from ombro import preferencias
from ombro.ipc import ErroIPC
from tests.test_config_ao_vivo import Rodando

CHAVES = tuple(f"multi_{p}" for p in PROVIDERS)
AGORA = datetime.now()


def flags(*visiveis):
    return {f"multi_{p}": p in visiveis for p in PROVIDERS}


def arquivo(teste, dados):
    tmp = tempfile.TemporaryDirectory()
    teste.addCleanup(tmp.cleanup)
    arq = Path(tmp.name) / "config.json"
    arq.write_text(json.dumps(dados))
    return arq


# ---------- 1. o conjunto visível ----------
class ConjuntoNaConfiguracao(unittest.TestCase):
    def test_sem_as_chaves_segue_os_monitorados(self):
        self.assertEqual(OmbroConfig().visiveis, PROVIDERS)
        cfg, avisos = resolver({}, arquivo(self, {"versao": 1, "providers": {"cursor": {"enabled": False}}}))
        self.assertEqual((cfg.visiveis, cfg.conjunto_escolhido, avisos), (("claude", "codex", "opencode"), False, []))

    def test_de_um_a_quatro_em_qualquer_combinacao_sem_mudar_os_monitorados(self):
        for n in range(1, 5):
            for escolha in itertools.combinations(PROVIDERS, n):
                cfg, _ = resolver({}, arquivo(self, flags(*escolha)))
                self.assertEqual((cfg.visiveis, cfg.providers, cfg.conjunto_escolhido), (escolha, PROVIDERS, True))

    def test_visivel_nao_precisa_estar_monitorado(self):
        cfg, _ = resolver({}, arquivo(self, {**flags("codex", "cursor"), "providers": {"codex": {"enabled": False}}}))
        self.assertEqual(cfg.visiveis, ("codex", "cursor"))
        self.assertNotIn("codex", cfg.providers)

    def test_chave_que_falta_no_arquivo_segue_o_monitorado(self):
        cfg, _ = resolver({}, arquivo(self, {"multi_claude": False, "providers": {"cursor": {"enabled": False}}}))
        self.assertEqual(cfg.visiveis, ("codex", "opencode"))

    def test_conjunto_vazio_ou_valor_invalido_no_arquivo_e_recusado(self):
        for dados in (flags(), {"multi_claude": "sim"}, {"multi_codex": None}):
            with self.assertRaises(ConfigInvalida, msg=dados):
                resolver({}, arquivo(self, dados))

    def test_esquema_tem_quatro_booleanas_ao_vivo(self):
        op = {o["key"]: o for o in preferencias.esquema()["options"]}
        for chave in CHAVES:
            self.assertEqual((op[chave]["type"], op[chave]["live"], op[chave]["nullable"], op[chave]["group"]),
                             ("boolean", True, False, "multi_agent"))

    def test_so_as_quatro_juntas_e_nunca_vazio(self):
        self.assertEqual(preferencias.validar_mudancas(flags("codex")), flags("codex"))
        for ruim in ({"multi_codex": True}, {k: True for k in CHAVES[:3]}, flags(),
                     {**flags("codex"), "multi_claude": None}, {**flags("codex"), "multi_claude": 1}):
            with self.assertRaises(ConfigInvalida, msg=ruim):
                preferencias.validar_mudancas(ruim)

    def test_gravar_fica_no_nivel_principal_sem_mexer_no_resto(self):
        arq = arquivo(self, {"versao": 1, "multi_agent": {"view": "focus"}, "agente_auto": "codex"})
        preferencias.gravar(arq, preferencias.validar_mudancas(flags("claude", "cursor")))
        dados = json.loads(arq.read_text())
        self.assertEqual(dados["multi_agent"], {"view": "focus"})  # uma versão anterior não abriria com chave nova aqui
        self.assertEqual({k: dados[k] for k in CHAVES}, flags("claude", "cursor"))
        cfg, _ = resolver({}, arq)  # o reinício
        self.assertEqual((cfg.visiveis, cfg.agente_auto, cfg.vista), (("claude", "cursor"), "codex", "focus"))


class ConjuntoPelaIPC(Rodando):
    def test_ao_vivo_gravado_com_o_valor_confirmado(self):
        d, app = self.daemon(layout="multiagente")
        antes = d.m_config_get({})["values"]
        self.assertEqual({k: antes[k] for k in CHAVES}, {k: True for k in CHAVES})  # o efetivo, não null
        r = d.m_config_update({"changes": flags("codex", "cursor")})
        self.assertEqual((sorted(r["applied"]), r["restart_required"]), (sorted(CHAVES), []))
        self.assertEqual(r["values"], flags("codex", "cursor"))
        self.assertEqual(app.cfg.visiveis, ("codex", "cursor"))
        self.assertEqual(app.cfg.providers, PROVIDERS)  # o monitoramento não muda
        self.assertEqual({k: self.no_arquivo()[k] for k in CHAVES}, flags("codex", "cursor"))

    def test_recusado_nao_muda_nada(self):
        d, app = self.daemon(layout="multiagente")
        for ruim in (flags(), {"multi_codex": False}):
            with self.assertRaises(ErroIPC):
                d.m_config_update({"changes": ruim})
        self.assertEqual((app.cfg.visiveis, self.arquivo.exists()), (PROVIDERS, False))

    def test_falha_ao_gravar_desfaz_o_conjunto_inteiro(self):
        from unittest import mock

        d, app = self.daemon(layout="multiagente")
        with mock.patch.object(preferencias, "gravar", side_effect=OSError(28, "sem espaço")):
            with self.assertRaises(ErroIPC):
                d.m_config_update({"changes": flags("codex")})
        self.assertEqual((app.cfg.visiveis, app.cfg.conjunto_escolhido), (PROVIDERS, False))
        self.assertEqual({k: d.m_config_get({})["values"][k] for k in CHAVES}, {k: True for k in CHAVES})


# ---------- 2. uma só resolução do que aparece ----------
NOMES = {"claude": "Claude Code", "codex": "Codex", "cursor": "Cursor", "opencode": "OpenCode"}


def sessao(pid, atividade=A.WORKING, atencao=T.NONE, sid="1", minutos=1, fora=False):
    q = AGORA - timedelta(minutes=minutos)
    return AgentSession(pid, f"{pid}-{sid}", atividade, atencao, project=f"proj-{pid}", started_at=q, status_since=q,
                        updated_at=q, disconnected=fora)


def snap(pid, *sessoes, **kw):
    return ProviderSnapshot(pid, AGORA, sessions=sessoes, **kw)


def quota(pid_pct=95.0, velha=False):
    return QuotaReport("statusline", AGORA, velha, (QuotaWindow("5h", "sessão 5h", pid_pct, AGORA + timedelta(hours=1)),))


def conjunto(*snaps, visiveis=PROVIDERS, ligados=PROVIDERS, explicito=True):
    store = StateStore()
    dados = {s.provider_id: s for s in snaps}
    for pid in ligados:
        store.apply_snapshot(dados.get(pid) or snap(pid))
    return resumo_do_conjunto(store, visiveis, {p: NOMES[p] for p in ligados}, explicito)


def seletor(vista="overview", foco=None, rotacao=False, intervalo=10.0):
    return SeletorDeVista(vista, foco, rotacao, intervalo, automatico=escolher_automatico)


def visto(e):
    return e.vista, e.foco, e.sujeito, e.motivo


class ResumoDoConjunto(unittest.TestCase):
    def test_quem_esta_fora_nao_conta_em_nada(self):
        r = conjunto(snap("claude", sessao("claude", atencao=T.ERROR)), snap("codex", sessao("codex")),
                     snap("cursor", sessao("cursor", atencao=T.WAITING_USER)), visiveis=("codex",))
        self.assertEqual([p.provider_id for p in r.providers], ["codex"])
        self.assertEqual((r.total_sessoes, r.trabalhando, r.aguardando, r.erros, r.mais_urgente), (1, 1, 0, 0, None))

    def test_selecionado_nao_monitorado_continua_com_a_linha(self):
        r = conjunto(visiveis=("codex", "cursor"), ligados=("cursor",))
        self.assertEqual([(p.provider_id, p.estado) for p in r.providers],
                         [("codex", "desligado"), ("cursor", "sem_sessoes")])

    def test_desconhecido_nao_vira_ocioso(self):
        r = conjunto(snap("codex", sessao("codex", A.IDLE), sessao("codex", A.UNKNOWN, T.UNKNOWN, sid="2")))
        self.assertEqual(r.provider("codex").estado, "desconhecido")

    def test_urgencia_so_de_fonte_que_confirma(self):
        falha = snap("codex", sessao("codex", atencao=T.ERROR), status=SnapshotStatus.ERROR, errors=("x",))
        self.assertIsNone(conjunto(falha).mais_urgente)
        self.assertIsNone(conjunto(snap("codex", sessao("codex", atencao=T.ERROR, fora=True))).mais_urgente)
        self.assertIsNone(conjunto(snap("claude", quotas=quota(velha=True))).mais_urgente)  # número velho não interrompe
        self.assertEqual(conjunto(snap("claude", quotas=quota())).mais_urgente.motivo, "alerta")


class Visao(unittest.TestCase):
    TRES = (snap("claude", sessao("claude", A.IDLE)), snap("codex", sessao("codex")), snap("cursor"))

    def test_visao_configurada_sem_urgencia(self):
        r = conjunto(*self.TRES)
        self.assertEqual(visto(seletor().escolher(r, 0)), ("overview", None, "codex", "configurada"))  # o único trabalhando
        self.assertEqual(visto(seletor("attention").escolher(r, 0)), ("attention", None, None, "configurada"))
        self.assertEqual(visto(seletor("focus", "claude").escolher(r, 0)), ("focus", "claude", "claude", "configurada"))

    def test_visao_geral_quem_o_mascote_representa(self):
        so_um = conjunto(snap("cursor", sessao("cursor", A.IDLE)))
        self.assertEqual(seletor().escolher(so_um, 0).sujeito, "cursor")  # o único com sessão
        dois = conjunto(snap("codex", sessao("codex")), snap("cursor", sessao("cursor")))
        self.assertIsNone(seletor().escolher(dois, 0).sujeito)  # ninguém em especial: o padrão

    def test_urgencia_interrompe_qualquer_visao_e_depois_volta_a_configurada(self):
        calmo = conjunto(*self.TRES)
        urgente = conjunto(snap("cursor", sessao("cursor", atencao=T.WAITING_APPROVAL)), self.TRES[1])
        for args in (("overview",), ("focus", "codex"), ("attention",)):
            s = seletor(*args)
            antes = visto(s.escolher(calmo, 0))
            self.assertEqual(visto(s.escolher(urgente, 1)), ("attention", None, "cursor", "urgencia"), args)
            self.assertEqual(visto(s.escolher(calmo, 2)), antes, args)
            self.assertEqual((s.vista, s.foco), (args[0], args[1] if len(args) > 1 else None))  # a preferência fica

    def test_urgencia_de_quem_nao_esta_no_conjunto_nao_interrompe(self):
        r = conjunto(snap("cursor", sessao("cursor", atencao=T.ERROR)), self.TRES[1], visiveis=("claude", "codex"))
        self.assertEqual(seletor("focus", "codex").escolher(r, 0).vista, "focus")

    def test_foco_manual_fica_mesmo_indisponivel_e_nunca_troca(self):
        for snaps, ligados in (((snap("codex"),), PROVIDERS), ((), ("claude",)),
                               ((snap("codex", sessao("codex", fora=True), condition="offline"),), PROVIDERS)):
            r = conjunto(*snaps, snap("claude", sessao("claude")), ligados=ligados)
            e = seletor("focus", "codex").escolher(r, 0)
            self.assertEqual((e.vista, e.foco, e.sujeito, e.origem, e.aviso), ("focus", "codex", "codex", "manual", None))

    def test_foco_manual_fora_do_conjunto_diz_isso(self):
        r = conjunto(*self.TRES, visiveis=("claude", "cursor"))
        e = seletor("focus", "codex").escolher(r, 0)
        self.assertEqual((e.vista, e.foco, e.sujeito, e.aviso), ("focus", "codex", None, "fora_da_selecao"))

    def test_foco_automatico_so_entre_os_elegiveis_do_conjunto(self):
        r = conjunto(snap("claude", sessao("claude", atencao=T.NONE)),
                     snap("codex", sessao("codex", A.IDLE)),
                     snap("cursor", sessao("cursor"), status=SnapshotStatus.ERROR, errors=("x",)),
                     visiveis=("codex", "cursor", "opencode"))
        e = seletor("focus").escolher(r, 0)
        self.assertEqual((e.foco, e.sujeito, e.origem, e.elegiveis), ("codex", "codex", "automatico", ("codex",)))
        vazio = conjunto(snap("claude", sessao("claude")), visiveis=("codex", "cursor"))
        e = seletor("focus").escolher(vazio, 0)
        self.assertEqual((e.vista, e.foco, e.sujeito, e.aviso), ("focus", None, None, "sem_elegivel"))

    def test_desconhecido_e_elegivel(self):
        r = conjunto(snap("codex", sessao("codex", A.UNKNOWN, T.UNKNOWN)))
        self.assertEqual(seletor("focus").escolher(r, 0).foco, "codex")


class Rotacao(unittest.TestCase):
    DOIS = (snap("claude", sessao("claude")), snap("cursor", sessao("cursor", A.IDLE)), snap("codex"))

    def passos(self, s, r, tempos):
        return [(e.vista, e.foco) for e in (s.escolher(r, t) for t in tempos)]

    def test_geral_mais_os_elegiveis_ignorando_visao_e_foco(self):
        s = seletor("focus", "codex", rotacao=True)
        r = conjunto(*self.DOIS)
        self.assertEqual(self.passos(s, r, (100, 110, 120, 130)),
                         [("overview", None), ("focus", "claude"), ("focus", "cursor"), ("overview", None)])
        e = s.escolher(r, 141)
        self.assertEqual((e.foco, e.sujeito, e.origem, e.motivo), ("claude", "claude", "rotacao", "rotacao"))

    def test_comeca_sempre_pela_visao_geral_qualquer_que_seja_o_relogio(self):
        for inicio in (0, 7, 1234.5):
            self.assertEqual(self.passos(seletor(rotacao=True), conjunto(*self.DOIS), (inicio, inicio + 10)),
                             [("overview", None), ("focus", "claude")])

    def test_fora_do_conjunto_e_inelegivel_nao_entram(self):
        s = seletor(rotacao=True)
        r = conjunto(*self.DOIS, visiveis=("cursor", "codex"))
        self.assertEqual({p for _, p in self.passos(s, r, range(0, 100, 10))}, {None, "cursor"})
        ninguem = conjunto(visiveis=("codex",))
        self.assertEqual(set(self.passos(seletor(rotacao=True), ninguem, range(0, 60, 10))), {("overview", None)})

    def test_urgencia_suspende_e_retoma_o_mesmo_passo_com_o_tempo_que_faltava(self):
        s = seletor(rotacao=True)
        calmo = conjunto(*self.DOIS)
        urgente = conjunto(snap("claude", sessao("claude", atencao=T.WAITING_USER)), *self.DOIS[1:])
        self.assertEqual(self.passos(s, calmo, (0, 10, 14)), [("overview", None), ("focus", "claude"), ("focus", "claude")])
        self.assertEqual(self.passos(s, urgente, (15, 60, 300)), [("attention", None)] * 3)
        # faltavam 5 s para sair do Claude quando parou
        self.assertEqual(self.passos(s, calmo, (301, 305.9, 306.1)),
                         [("focus", "claude"), ("focus", "claude"), ("focus", "cursor")])

    def test_quem_sai_da_lista_passa_para_o_seguinte(self):
        s = seletor(rotacao=True)
        self.passos(s, conjunto(*self.DOIS), (0, 10))
        sem_claude = conjunto(self.DOIS[1])
        self.assertEqual(self.passos(s, sem_claude, (12, 21.9, 22.1)),
                         [("focus", "cursor"), ("focus", "cursor"), ("overview", None)])

    def test_desligar_volta_na_hora_ao_configurado_e_ligar_de_novo_recomeca(self):
        r = conjunto(*self.DOIS)
        s = seletor("focus", "cursor", rotacao=True)
        self.passos(s, r, (0, 10))
        s = s.com("focus", "cursor", False, 10.0)
        self.assertEqual(self.passos(s, r, (11,)), [("focus", "cursor")])
        s = s.com("focus", "cursor", True, 10.0)
        self.assertEqual(self.passos(s, r, (12,)), [("overview", None)])

    def test_mudar_so_a_visao_configurada_nao_recomeca_a_rotacao(self):
        r = conjunto(*self.DOIS)
        s = seletor(rotacao=True)
        self.passos(s, r, (0, 10))
        self.assertEqual(self.passos(s.com("attention", "codex", True, 10.0), r, (15,)), [("focus", "claude")])

    def test_consultar_sem_relogio_nao_anda(self):
        r = conjunto(*self.DOIS)
        s = seletor(rotacao=True)
        self.passos(s, r, (0, 10))
        self.assertEqual(self.passos(s, r, (None, None)), [("focus", "claude")] * 2)
        self.assertEqual(self.passos(s, r, (19,)), [("focus", "claude")])


# ---------- o desenho ----------
class Desenho(unittest.TestCase):
    def textos(self, e, resumo=None):
        return [i.s for i in lm.plano(e.resumo, e.vista, e.foco, Hardware(disponivel=False), AGORA, e.aviso)
                if isinstance(i, lm.Texto)]

    def test_atencao_sem_urgencia_e_uma_tela_propria(self):
        r = conjunto(snap("codex", sessao("codex")))
        atencao = self.textos(seletor("attention").escolher(r, 0))
        self.assertNotEqual(atencao, self.textos(seletor().escolher(r, 0)))
        self.assertIn("~ atenção", atencao)
        self.assertIn("Nenhum pedido de atenção confirmado", atencao)
        self.assertFalse([t for t in atencao if "PRECISA" in t])

    def test_o_conjunto_define_as_linhas_de_uma_a_quatro_sem_sobrepor(self):
        snaps = [snap(p, sessao(p)) for p in PROVIDERS]
        for n in range(1, 5):
            for escolha in itertools.combinations(PROVIDERS, n):
                e = seletor().escolher(conjunto(*snaps, visiveis=escolha), 0)
                itens = lm.plano(e.resumo, "overview", None, Hardware(disponivel=False), AGORA)
                linhas = [i for i in itens if isinstance(i, lm.Texto) and i.px == 13 and i.s.lower() in PROVIDERS]
                self.assertEqual([i.s.lower() for i in linhas], list(escolha))
                topo = sorted({i.y for i in itens if isinstance(i, lm.Texto) and 28 < i.y < 166})
                self.assertGreaterEqual(min((b - a for a, b in zip(topo, topo[1:])), default=11), 11)
                self.assertLessEqual(max(topo) + 5, 161)
                escritos = " ".join(i.s for i in itens if isinstance(i, lm.Texto)).lower()
                for fora in set(PROVIDERS) - set(escolha):
                    self.assertNotIn(fora, escritos, (escolha, fora))

    def test_quatro_indisponiveis_continuam_com_linha_e_condicao(self):
        r = conjunto(snap("codex", integration="not_installed"), snap("cursor", integration="not_configured"),
                     snap("opencode", condition="offline"), ligados=("codex", "cursor", "opencode"))
        t = self.textos(seletor().escolher(r, 0))
        for esperado in ("CLAUDE", "desligado", "ligue em Agentes e reinicie", "CODEX", "não instalado", "CURSOR",
                         "não configurado", "OPENCODE", "desconectado"):
            self.assertIn(esperado, t)

    def test_sem_escolha_propria_quem_nao_esta_instalado_segue_fora_da_tela(self):
        r = conjunto(snap("codex", integration="not_installed"), explicito=False)
        self.assertNotIn("CODEX", self.textos(seletor().escolher(r, 0)))

    def test_foco_indisponivel_diz_a_condicao_sem_inventar(self):
        for snaps, ligados, esperado in (((), ("claude",), ("DESLIGADO", "ligue em Agentes e reinicie")),
                                         ((snap("codex", integration="not_installed"),), PROVIDERS, ("NÃO INSTALADO",)),
                                         ((snap("codex"),), PROVIDERS, ("SEM SESSÕES",))):
            r = conjunto(*snaps, ligados=ligados)
            t = self.textos(seletor("focus", "codex").escolher(r, 0))
            for texto in ("CODEX@OMBRO",) + esperado:
                self.assertIn(texto, t)
            if esperado[0] != "SEM SESSÕES":
                self.assertFalse([x for x in t if "não informa" in x])

    def test_foco_fora_do_conjunto_e_sem_elegivel_tem_telas_proprias(self):
        r = conjunto(snap("claude", sessao("claude")), visiveis=("claude",))
        fora = self.textos(seletor("focus", "codex").escolher(r, 0))
        self.assertIn("FORA DA SELEÇÃO", fora)
        self.assertIn("Codex não está entre os agentes visíveis", fora)
        ninguem = self.textos(seletor("focus").escolher(conjunto(visiveis=("codex",)), 0))
        self.assertIn("Nenhum agente visível com sessão agora", ninguem)
        for t in (fora, ninguem):
            self.assertNotIn("~ agentes", t)  # não é a visão geral
            self.assertTrue(all(len(x) <= 64 for x in t))

    def test_foco_nao_inventa_zero_nem_afirma_ativas_sem_confirmacao(self):
        from core.models import UsageMetrics

        r = conjunto(snap("claude", sessao("claude", A.UNKNOWN, T.UNKNOWN), usage=UsageMetrics("today")))
        e = seletor("focus", "claude").escolher(r, 0)
        [dados] = [i.dados for i in lm.plano(e.resumo, e.vista, e.foco, Hardware(disponivel=False), AGORA, e.aviso)
                   if isinstance(i, lm.Bloco) and i.tipo == "estatisticas"]
        self.assertEqual(dados[:3], (None, None, 1))
        self.assertTrue(dados[3])  # há ressalva: o desenho não escreve "ativa"


# ---------- 3. o Ombro: mascote, avatar e fins ----------
class NoApp(unittest.TestCase):
    """A Aplicacao sem o laço: as coletas e o relógio são do teste."""

    def setUp(self):
        amb = mock.patch.dict(os.environ, {"OMBRO_SCREEN_DIR": tempfile.mkdtemp()})
        amb.start()
        self.addCleanup(amb.stop)
        self.dados, self.t = {}, 100.0

    def app(self, **cfg):
        app = Aplicacao(OmbroConfig(layout="multiagente", demo=True, sem_macmon=True, **cfg))
        self.addCleanup(app.fechar)
        app.mascote.inicio = 0.0
        app.monitor.atualizar_todos = lambda: [
            app.monitor.store.apply_snapshot(replace(s, collected_at=datetime.now())) for s in self.dados.values()]
        for pid in PROVIDERS:
            self.por(snap(pid))
        return app

    def por(self, *snaps):
        for s in snaps:
            self.dados[s.provider_id] = s

    def quadro(self, app, dt=0.0):
        self.t += dt
        return app.quadro(Hardware(disponivel=False), app.uso_multi, self.t)

    def volta(self, app):
        """Uma coleta e os quadros seguintes, até o mascote assentar. Devolve os estados vistos."""
        app.ler_claude()
        vistos = []
        for dt in (1.0, 4.0, 4.0):
            self.quadro(app, dt)
            vistos.append(app.mascote.estado)
        return vistos


PERDAS = {
    "fica desconhecida": lambda pid: snap(pid, sessao(pid, A.UNKNOWN, T.UNKNOWN)),
    "some": lambda pid: snap(pid),
    "a fonte desconecta": lambda pid: snap(pid, sessao(pid, A.IDLE, fora=True), condition="offline"),
    "a coleta falha": lambda pid: snap(pid, status=SnapshotStatus.ERROR, errors=("x",)),
    "as sessões não vêm": lambda pid: snap(pid, status=SnapshotStatus.PARTIAL, failed=("sessions",)),
}


class Fins(NoApp):
    def trabalhando(self, app, pid):
        self.por(snap(pid, sessao(pid)))
        self.assertEqual(self.volta(app)[-1], "trabalhando")

    def test_fim_confirmado_conclui_em_cada_agente(self):
        for pid in PROVIDERS:
            for cfg in ({}, {"vista": "focus", "foco": pid}):
                with self.subTest(pid=pid, cfg=cfg):
                    self.dados.clear()
                    app = self.app(**cfg)
                    self.trabalhando(app, pid)
                    self.por(snap(pid, sessao(pid, A.IDLE)))
                    self.assertEqual(self.volta(app)[-1], "concluido")

    def test_fim_sem_confirmacao_nunca_conclui(self):
        for pid in PROVIDERS:
            for nome, perda in PERDAS.items():
                for cfg in ({}, {"vista": "focus", "foco": pid}):
                    with self.subTest(pid=pid, perda=nome, cfg=cfg):
                        self.dados.clear()
                        app = self.app(**cfg)
                        self.trabalhando(app, pid)
                        self.por(perda(pid))
                        estados = self.volta(app) + self.volta(app)
                        self.por(snap(pid, sessao(pid, A.IDLE)))  # voltou já parada: não se sabe como terminou
                        self.assertNotIn("concluido", estados + self.volta(app))

    def test_depois_de_recuperar_um_trabalho_confirmado_volta_a_concluir(self):
        for pid in PROVIDERS:
            for nome, perda in PERDAS.items():
                with self.subTest(pid=pid, perda=nome):
                    self.dados.clear()
                    app = self.app()
                    self.trabalhando(app, pid)
                    self.por(perda(pid))
                    self.volta(app)
                    self.trabalhando(app, pid)
                    self.por(snap(pid, sessao(pid, A.IDLE)))
                    self.assertEqual(self.volta(app)[-1], "concluido")

    def test_o_contador_de_perdas_do_provider_tambem_bloqueia(self):
        app = self.app()
        self.trabalhando(app, "opencode")
        self.por(snap("opencode", sessao("opencode", A.IDLE), unconfirmed=1))
        self.assertNotIn("concluido", self.volta(app))

    def test_a_perda_de_um_bloqueia_o_conjunto_mas_nao_o_foco_de_outro(self):
        for cfg, esperado in (({}, False), ({"vista": "focus", "foco": "codex"}, True)):
            with self.subTest(cfg=cfg):
                self.dados.clear()
                app = self.app(**cfg)
                self.por(snap("claude", sessao("claude")), snap("codex", sessao("codex")))
                self.volta(app)
                self.por(snap("claude", sessao("claude", A.UNKNOWN, T.UNKNOWN)), snap("codex", sessao("codex", A.IDLE)))
                self.assertEqual("concluido" in self.volta(app), esperado)

    def test_a_perda_de_quem_esta_fora_do_conjunto_nao_bloqueia(self):
        app = self.app(**flags("codex"))
        self.por(snap("claude", sessao("claude")), snap("codex", sessao("codex")))
        self.volta(app)
        self.por(snap("claude"), snap("codex", sessao("codex", A.IDLE)))
        self.assertEqual(self.volta(app)[-1], "concluido")

    def test_esperar_voce_e_depois_parar_nao_conclui(self):
        app = self.app()
        self.trabalhando(app, "codex")
        self.por(snap("codex", sessao("codex", A.IDLE, T.WAITING_USER)))
        self.volta(app)
        self.por(snap("codex", sessao("codex", A.IDLE)))
        self.assertNotIn("concluido", self.volta(app))

    def test_trocar_visao_foco_ou_conjunto_nao_inventa_fim(self):
        app = self.app()
        self.por(snap("codex", sessao("codex")), snap("claude", sessao("claude", A.IDLE)))
        self.volta(app)
        for mudancas in ({"vista": "focus", "foco": "claude"}, {"vista": "attention"}, flags("claude"),
                         flags("claude", "codex"), {"vista": "overview"}, {"rotacao": True}):
            app.aplicar_cfg(preferencias.aplicar_em(app.cfg, mudancas))
            self.assertNotIn("concluido", self.volta(app), mudancas)

    def test_o_fim_confirmado_vale_mesmo_visto_depois(self):
        app = self.app(vista="focus", foco="claude")
        self.por(snap("codex", sessao("codex")))
        self.volta(app)
        self.por(snap("codex", sessao("codex", A.IDLE)))
        self.assertNotIn("concluido", self.volta(app))  # o foco é o Claude
        app.aplicar_cfg(replace(app.cfg, foco="codex"))
        self.assertEqual(self.volta(app)[-1], "concluido")

    def reset(self, app, horas):
        j = QuotaWindow("5h", "sessão 5h", 20.0, datetime.now().replace(microsecond=0) + timedelta(hours=horas))
        self.por(snap("claude", sessao("claude", A.IDLE), quotas=QuotaReport("statusline", AGORA, False, (j,))))
        app.ler_claude()
        self.quadro(app, 0.5)
        return app.mascote.estado

    def test_reset_confirmado_aparece_e_depois_de_uma_falha_nao(self):
        app = self.app()
        self.reset(app, 1)
        self.assertEqual(self.reset(app, 6), "reset")
        self.dados.clear()
        app = self.app()
        self.reset(app, 1)
        self.por(snap("claude", status=SnapshotStatus.ERROR, errors=("x",)))
        self.volta(app)
        self.assertNotEqual(self.reset(app, 6), "reset")

    def test_reset_so_com_o_claude_no_conjunto_e_nao_se_perde_ao_alternar_o_foco(self):
        app = self.app(**flags("codex"))
        self.reset(app, 1)
        self.assertNotEqual(self.reset(app, 6), "reset")
        self.dados.clear()
        app = self.app(vista="focus", foco="claude")
        self.reset(app, 1)
        app.aplicar_cfg(replace(app.cfg, foco="codex"))
        self.assertNotEqual(self.reset(app, 6), "reset")  # o foco é outro agente
        app.aplicar_cfg(replace(app.cfg, foco="claude"))
        self.assertEqual(self.reset(app, 6), "reset")


class MascoteEAvatar(NoApp):
    def assentar(self, app):
        self.volta(app)
        self.quadro(app, 2.0)
        return app.mascote.forma.avatar, app.mascote.estado

    def test_quem_esta_fora_do_conjunto_nao_mexe_no_mascote(self):
        app = self.app(**flags("codex", "cursor"))
        self.por(snap("claude", sessao("claude", atencao=T.ERROR), quotas=quota()), snap("codex", sessao("codex", A.IDLE)))
        self.assertEqual(self.assentar(app), (app.avatar_de("codex").id, "ocioso"))

    def test_no_foco_o_mascote_e_so_o_do_agente(self):
        app = self.app(vista="focus", foco="codex")
        self.por(snap("claude", sessao("claude")), snap("codex", sessao("codex", A.IDLE)))
        self.assertEqual(self.assentar(app), (app.avatar_de("codex").id, "ocioso"))
        self.assertEqual(app.sujeito_atual[0], "codex")

    def test_na_atencao_o_urgente(self):
        app = self.app(vista="focus", foco="codex")
        self.por(snap("codex", sessao("codex")), snap("cursor", sessao("cursor", A.IDLE, T.ERROR)))
        self.assertEqual(self.assentar(app), (app.avatar_de("cursor").id, "esperando"))

    def test_o_avatar_muda_no_mesmo_quadro_da_selecao(self):
        app = self.app(rotacao=True, intervalo_rotacao=5.0)
        self.por(snap("codex", sessao("codex", A.IDLE)), snap("cursor", sessao("cursor", A.IDLE)))
        app.ler_claude()
        vistos = []
        for _ in range(3):
            self.quadro(app, 5.1 if vistos else 0.0)
            vistos.append((app.efetivo.foco, app.sujeito_atual[0]))
            destino = app.mascote._troca[0].avatar if app.mascote._troca else app.mascote.forma.avatar
            self.assertEqual(destino, app.avatar_de(app.efetivo.sujeito).id)
        self.assertEqual(vistos, [(None, None), ("codex", "codex"), ("cursor", "cursor")])

    def test_avatar_cor_e_pacote_escolhidos_por_agente(self):
        for pacote in ("vivo", "classico"):
            for aid in avatares.catalogo().ids():
                with self.subTest(pacote=pacote, avatar=aid):
                    self.dados.clear()
                    app = self.app(vista="focus", foco="cursor", avatares=(("cursor", aid),), pacote_animacao=pacote,
                                   cores_avatares=((aid, "#112233"),))
                    self.por(snap("cursor", sessao("cursor", A.IDLE)))
                    self.assertEqual(self.assentar(app)[0], aid)
                    self.assertEqual((app.mascote.pacote, app.mascote.cor_atual(self.t)), (pacote, (0x11, 0x22, 0x33)))

    def test_limite_e_reset_na_visao_geral_sao_do_claude(self):
        app = self.app()
        self.por(snap("claude", quotas=quota(velha=True)), snap("codex", sessao("codex", A.IDLE)))
        self.assertEqual(self.assentar(app), (app.avatar_de("claude").id, "alerta"))
        self.assertEqual(app.efetivo.vista, "overview")  # número velho não interrompe


class QuadroEPublicacao(NoApp):
    def publicado(self, app):
        return app.multi_publicado

    def test_o_publicado_e_o_do_quadro(self):
        app = self.app(vista="focus", foco="codex", **flags("claude", "codex"))
        self.por(snap("codex", sessao("codex", A.IDLE)))
        self.volta(app)
        self.assertEqual(self.publicado(app), {
            "selected": ["claude", "codex"],
            "providers": [{"id": "claude", "state": "sem_sessoes", "eligible": False},
                          {"id": "codex", "state": "ocioso", "eligible": True}],
            "configured": {"view": "focus", "focus": "codex", "rotate": False},
            "view": "focus", "focus": "codex", "focus_source": "manual", "reason": "configured", "notice": None,
            "subject": "codex"})
        self.por(snap("claude", sessao("claude", atencao=T.WAITING_USER)))
        self.volta(app)
        p = self.publicado(app)
        self.assertEqual((p["view"], p["reason"], p["subject"], p["configured"]["view"]),
                         ("attention", "urgent", "claude", "focus"))

    def test_nos_outros_layouts_e_null_e_volta_sem_memoria(self):
        app = self.app()
        self.volta(app)
        app.aplicar_cfg(preferencias.aplicar_em(app.cfg, {"layout": "auto"}))
        self.volta(app)
        self.assertIsNone(app.multi_publicado)


class NoDaemon(Rodando):
    def test_hot_apply_publica_e_desligar_a_alternancia_restaura(self):
        d, app = self.daemon(layout="multiagente")
        d.m_config_update({"changes": {**flags("codex", "cursor"), "vista": "focus", "foco": "cursor", "rotacao": True}})

        def multi():
            return d._display().get("multi") or {}

        self.esperar(lambda: multi().get("selected") == ["codex", "cursor"] and multi()["configured"]["rotate"])
        d.m_config_update({"changes": {"rotacao": False}})
        self.esperar(lambda: not multi()["configured"]["rotate"])
        self.quadro_novo(app)
        m = multi()
        self.assertEqual((m["configured"], m["reason"] != "rotation"),
                         ({"view": "focus", "focus": "cursor", "rotate": False}, True))
        d.m_layout({"layout": "minimal-v2"})
        self.esperar(lambda: d._display().get("multi") is None)

    def test_a_previa_e_o_mesmo_quadro_mandado_para_a_saida(self):
        from tests.test_config_ao_vivo import TelaFalsa

        tela = TelaFalsa()
        d, app = self.daemon(tela, layout="multiagente", intervalo=0.05)
        visto = []
        real = tela.mostrar

        def mostrar(img):
            real(img)
            visto.append(img)

        tela.mostrar = mostrar

        def conferir():
            def no_laco():  # entre dois quadros: o último mandado e o guardado para a prévia
                return visto[-1] is app.ultimo_quadro, app.ultimo_quadro, d.m_preview({})

            return app.executar(no_laco)

        self.esperar(lambda: len(visto) > 2)
        mesmo, img, previa = conferir()
        self.assertTrue(mesmo)
        png = Image.open(io.BytesIO(base64.b64decode(previa["data_base64"])))
        self.assertEqual(png.convert("RGB").tobytes(), img.convert("RGB").tobytes())

    def test_publica_as_perdas_de_cada_agente(self):
        d, app = self.daemon(layout="multiagente")
        provs = {}

        def ler():
            d._publicar()
            provs.update({p["id"]: p for p in d.m_providers({})["providers"]})

        app.executar(ler)
        self.assertEqual({pid: "unconfirmed" in p for pid, p in provs.items()}, {pid: True for pid in PROVIDERS})

    def test_perder_o_trabalho_sobe_o_contador_publicado(self):
        d, app = self.daemon(layout="auto")
        dados = {}

        def passo(*sessoes):
            def no_laco():
                app.monitor.atualizar_todos = lambda: app.monitor.store.apply_snapshot(
                    replace(snap("codex", *sessoes), collected_at=datetime.now()))
                app.ler_claude()
                d._publicar()
                dados["codex"] = next(p for p in d.m_providers({})["providers"] if p["id"] == "codex")

            app.executar(no_laco)
            return dados["codex"]["unconfirmed"]

        antes = passo(sessao("codex"))
        self.assertEqual(passo(sessao("codex", A.IDLE)), antes)  # fim confirmado: não conta
        passo(sessao("codex"))
        self.assertEqual(passo(), antes + 1)


if __name__ == "__main__":
    unittest.main()
