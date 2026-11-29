"""Os quatro layouts que se escolhem (Automático, Clássico, Minimal e Multiagente) e a compatibilidade com o que já
existia: "ombro" é um nome antigo de "auto" (o mesmo desenho), aceito sem ser anunciado, e "minimal-v2" continua sendo
o id do Minimal. Um config.json antigo continua abrindo, e não é reescrito por causa disso.
"""
import contextlib
import io
import json
import unittest
from datetime import datetime
from unittest import mock

import ombro.app as modulo
import tela
from coletores.hardware import Hardware
from config import LAYOUTS, LAYOUTS_ACEITOS, ConfigInvalida, OmbroConfig, ler_arquivo, resolver, validar
from ombro import preferencias
from ombro.ipc import ErroIPC
from tests.test_config_ao_vivo import Rodando

QUATRO = ("auto", "classico", "minimal-v2", "multiagente")


class Escolhas(unittest.TestCase):
    def test_se_escolhe_entre_quatro_e_o_nome_antigo_so_e_aceito(self):
        self.assertEqual(LAYOUTS, QUATRO)
        self.assertEqual(LAYOUTS_ACEITOS, ("auto", "ombro", "classico", "minimal-v2", "multiagente"))
        self.assertEqual(OmbroConfig().layout, "auto")

    def test_o_esquema_anuncia_so_os_quatro(self):
        opcao = next(o for o in preferencias.esquema()["options"] if o["key"] == "layout")
        self.assertEqual(opcao["choices"], list(QUATRO))

    def test_ombro_vira_auto_e_minimal_v2_fica(self):
        self.assertEqual(validar("layout", "ombro"), "auto")
        self.assertEqual(validar("layout", "minimal-v2"), "minimal-v2")
        for ruim in ("Ombro", "minimal", "Minimal"):  # nenhum id novo, e a caixa continua valendo
            with self.assertRaises(ConfigInvalida) as erro:
                validar("layout", ruim)
            self.assertNotIn("ombro", str(erro.exception).split("(")[0])  # a lista de opções não o anuncia

    def test_a_mudanca_pela_ipc_normaliza_o_nome_antigo(self):
        self.assertEqual(preferencias.validar_mudancas({"layout": "ombro"}), {"layout": "auto"})

    def test_linha_de_comando(self):
        self.assertEqual(resolver({"layout": "ombro"})[0].layout, "auto")
        with mock.patch.dict("os.environ", {"OMBRO_SCREEN_DIR": "/nao/existe"}):
            self.assertEqual(tela.argumentos(["--layout", "ombro"])[0].layout, "auto")
            self.assertEqual(tela.argumentos(["--layout", "minimal-v2"])[0].layout, "minimal-v2")
            ajuda, erro = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(ajuda), self.assertRaises(SystemExit):
                tela.argumentos(["--help"])
            self.assertIn("{auto,classico,minimal-v2,multiagente}", ajuda.getvalue())
            self.assertNotIn("ombro,", ajuda.getvalue())
            with contextlib.redirect_stderr(erro), self.assertRaises(SystemExit):
                tela.argumentos(["--layout", "outro"])
            self.assertIn("--layout", erro.getvalue())


class ArquivoAntigo(Rodando):
    ANTIGO = {"versao": 1, "layout": "ombro", "agente_auto": "codex", "brilho": 40, "chave_de_outra_versao": 1}

    def gravar_antigo(self):
        self.arquivo.write_text(json.dumps(self.ANTIGO, indent=4))
        return self.arquivo.read_bytes()

    def test_abre_como_auto_sem_reescrever_o_arquivo(self):
        antes = self.gravar_antigo()
        valores, avisos = ler_arquivo(self.arquivo)
        self.assertEqual(valores["layout"], "auto")
        self.assertFalse([a for a in avisos if "layout" in a])
        cfg, _ = resolver({}, self.arquivo)
        self.assertEqual((cfg.layout, cfg.agente_do_layout), ("auto", "codex"))  # a mesma escolha de agente de antes
        self.assertEqual(self.arquivo.read_bytes(), antes)

    def test_mudar_outra_preferencia_conserva_o_nome_gravado(self):
        self.gravar_antigo()
        d, app = self.daemon(layout="auto", agente_auto="codex")
        d.m_config_update({"changes": {"brilho": 55}})
        d.m_config_update({"changes": {"agente_auto": "cursor"}})
        gravado = self.no_arquivo()
        self.assertEqual((gravado["layout"], gravado["brilho"], gravado["agente_auto"], gravado["chave_de_outra_versao"]),
                         ("ombro", 55, "cursor", 1))
        self.assertEqual(d.m_config_get({})["values"]["layout"], "auto")

    def test_minimal_v2_gravado_continua_igual(self):
        self.arquivo.write_text(json.dumps({"versao": 1, "layout": "minimal-v2"}))
        self.assertEqual(resolver({}, self.arquivo)[0].layout, "minimal-v2")
        d, app = self.daemon(layout="minimal-v2")
        d.m_config_update({"changes": {"layout": "minimal-v2"}})
        self.assertEqual(self.no_arquivo()["layout"], "minimal-v2")


class PelaIPC(Rodando):
    def test_set_layout_aceita_o_nome_antigo_e_responde_o_que_vale(self):
        d, app = self.daemon(layout="minimal-v2")
        self.assertIn("ombro", d.metodos()["display.set_layout"].params["layout"].opcoes)
        r = d.m_layout({"layout": "ombro", "persist": True})
        self.assertEqual((r["applied"], r["values"]), (["layout"], {"layout": "auto"}))
        self.assertEqual((app.cfg.layout, self.no_arquivo()["layout"]), ("auto", "auto"))  # gravar foi pedido
        self.assertEqual(d.m_status({})["display"]["layout"], "auto")

    def test_config_get_e_esquema(self):
        d, _ = self.daemon()
        c = d.m_config_get({})
        self.assertEqual(c["layouts_live"], ["auto", "ombro", "classico", "minimal-v2", "multiagente"])  # o que se aceita
        opcao = next(o for o in d.m_config_schema({})["options"] if o["key"] == "layout")
        self.assertEqual(opcao["choices"], list(QUATRO))

    def test_recusa_continua_igual(self):
        d, app = self.daemon(layout="minimal-v2")
        with self.assertRaises(ErroIPC):
            d.m_config_update({"changes": {"layout": "minimal"}})
        self.assertEqual(app.cfg.layout, "minimal-v2")


class MesmoDesenho(Rodando):
    def test_o_nome_antigo_e_o_automatico_desenham_os_mesmos_pixels(self):
        agora = datetime(2026, 11, 29, 10, 0)

        class Relogio(datetime):
            @classmethod
            def now(cls, tz=None):
                return agora

        quadros = []
        with mock.patch.object(modulo, "datetime", Relogio):
            for cfg in (resolver({"layout": "ombro", "demo": True, "sem_macmon": True})[0],
                        OmbroConfig(demo=True, sem_macmon=True)):
                app = modulo.Aplicacao(cfg)
                self.addCleanup(app.fechar)
                app.semente = 7
                app.mascote.inicio, app.mascote.cor = 0.0, (200, 120, 80)
                uso = app.ler_claude()
                quadros.append(app.quadro(Hardware(disponivel=False), uso, 10.0))
        self.assertEqual(quadros[0].size, (480, 320))
        self.assertEqual(quadros[0].tobytes(), quadros[1].tobytes())


if __name__ == "__main__":
    unittest.main()
