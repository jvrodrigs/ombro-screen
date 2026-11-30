"""O Ombro rodando com o gerenciador de telas (aparelhos falsos): a prévia é o quadro enviado, a troca de tela não
mexe no monitoramento nem nas preferências, e sem tela o ombrod segue saudável. Também a abertura da saída e o doctor.
"""
import io
import unittest
from dataclasses import replace
from unittest import mock

from PIL import Image

import saida
import telas
from config import OmbroConfig, resolver
from ombro import doctor
from ombro.app import Aplicacao
from ombro.daemon import Daemon
from ombro.ipc import VALIDATION_ERROR, ErroIPC
from tests.test_cli import rodar as rodar_cli
from tests.test_config_ao_vivo import Rodando, TelaFalsa
from tests.test_telas import Mundo, comandos, diferenca
from tests.test_tur_usb import bom


class ComGerente(Rodando):
    def ligar(self, mundo, **cfg):
        cfg = {"usb": True, "demo_ciclo": 0, **cfg}
        c = OmbroConfig(demo=True, **cfg)
        relogio = mock.patch.object(telas, "REVARRER_S", 0.05)
        relogio.start()
        self.addCleanup(relogio.stop)
        mundo.relogio = None
        gerente = telas.GerenteDeTelas(
            c.brilho, c.paisagem_efetiva, c.girar,
            criar_legada=lambda *a: __import__("tests.test_telas", fromlist=["Legada"]).Legada(mundo, *a),
            legada_presente=lambda: mundo.legada, procurar_tur=mundo.procurar_tur,
            criar_transporte=mundo.transporte, problema_tur=lambda: None)
        app = self.app(gerente, **cfg)
        d = Daemon(app.cfg)
        d.app, d.estado = app, "running"
        return d, app, gerente

    def enviado(self, t):
        return Image.open(io.BytesIO(t.escritas[-1][512:])).convert("RGB")


class PreviaEEnvio(ComGerente):
    def test_o_quadro_enviado_e_o_da_previa_em_cada_layout(self):
        m = Mundo(tur=[bom()])
        d, app, g = self.ligar(m)
        for layout, paisagem, tamanho in (("auto", False, (1280, 720)), ("minimal-v2", False, (1280, 720)),
                                          ("multiagente", False, (1280, 720)), ("classico", True, (1280, 720)),
                                          ("classico", False, (720, 1280))):
            with self.subTest(layout=layout, paisagem=paisagem):
                d.m_config_update({"changes": {"layout": layout, "paisagem": paisagem}})
                self.assertEqual(self.quadro_novo(app).size, tamanho)
                # congela o laço entre dois quadros para comparar o mesmo quadro dos dois lados
                par = app.executar(lambda: (app.ultimo_quadro, self.enviado(m.transportes[-1]), d.m_preview({}),
                                            d._display()))
                quadro, no_fio, previa, status = par
                esperado = quadro if tamanho[0] < tamanho[1] else quadro.transpose(Image.ROTATE_270)
                self.assertEqual(no_fio.size, esperado.size)
                self.assertLess(diferenca(no_fio, esperado), 3.0)  # o mesmo quadro, com a perda do JPEG
                self.assertEqual((previa["width"], previa["height"]), tamanho)
                self.assertEqual((status["width"], status["height"]), tamanho)
                self.assertEqual(status["device"], "1cbe:0050")
        self.assertEqual({c for t in m.transportes for c in comandos(t)}, {10, 101})
        self.assertEqual(len(m.transportes), 1)  # trocar de layout não reabre a tela

    def test_trocar_de_tela_mantem_monitor_preferencias_e_sessoes(self):
        m = Mundo(tur=[bom()])
        d, app, g = self.ligar(m, brilho=44, cor_mascote="#3D7A4F")
        monitor, store, mascote = app.monitor, app.monitor.store, app.mascote
        self.assertEqual(self.quadro_novo(app).size, (1280, 720))
        sessoes = app.executar(lambda: sorted(s.session_id for p, _ in app.nomes for s in store.sessions(p)))
        cfg = app.cfg
        for tur, legada, tamanho in (([], True, (480, 320)), ([], False, (480, 320)), ([bom()], True, (1280, 720)),
                                     ([], True, (480, 320))):
            m.legada, m.tur = legada, tur
            if not legada and m.legadas:
                m.legadas[-1].conexao = "disconnected"
            esperado = "1cbe:0050" if tur else ("1a86:5722" if legada else None)
            self.esperar(lambda: d._display().get("device") == esperado)
            self.assertEqual(self.quadro_novo(app).size, tamanho)
            self.assertEqual(len(m.ativas), 1 if esperado else 0)
        self.assertIs(app.monitor, monitor)
        self.assertIs(app.monitor.store, store)
        self.assertIs(app.mascote, mascote)
        self.assertIs(app.cfg, cfg)
        self.assertEqual(app.executar(lambda: sorted(s.session_id for p, _ in app.nomes for s in store.sessions(p))),
                         sessoes)
        self.assertEqual(m.legadas[-1].brilho, 44)
        # a 3,5" recebe o próprio quadro da prévia
        self.assertTrue(app.executar(lambda: m.legadas[-1].quadros[-1] is app.ultimo_quadro))

    def test_sem_tela_o_ombrod_segue_saudavel_e_com_previa(self):
        m = Mundo()
        d, app, g = self.ligar(m)
        self.quadro_novo(app)
        status = d._display()
        self.assertEqual((status["connection"], status["device"], status["capabilities"]), ("disconnected", None, None))
        self.assertIsNone(status["brightness"])
        saude = d.saude()
        self.assertEqual(saude["components"]["daemon"]["status"], "healthy")
        self.assertEqual(saude["components"]["display"], {"status": "unavailable", "state": "disconnected"})
        self.assertNotEqual(saude["status"], "unhealthy")
        previa = d.m_preview({})
        self.assertEqual((previa["available"], previa["width"], previa["height"]), (True, 480, 320))
        self.assertEqual(m.transportes + m.legadas, [])
        m.tur = [bom()]
        self.esperar(lambda: d._display()["connection"] == "connected")
        self.assertEqual(self.quadro_novo(app).size, (1280, 720))

    def test_falha_de_envio_nao_derruba_e_volta(self):
        m = Mundo(tur=[bom()], legada=True)
        d, app, g = self.ligar(m)
        self.quadro_novo(app)
        m.preparar = lambda t: setattr(t, "erro_ao_assumir", OSError(16, "Resource busy"))
        app.executar(lambda: setattr(m.transportes[-1], "erro_ao_escrever", OSError(19, "No such device")))
        self.esperar(lambda: d._display()["connection"] == "error")
        self.assertEqual(self.quadro_novo(app).size, (1280, 720))
        self.assertEqual(m.legadas, [])
        m.preparar = None
        self.esperar(lambda: d._display()["connection"] == "connected")

    def test_reiniciar_escolhe_a_mesma_tela_e_le_o_que_foi_gravado(self):
        m = Mundo(tur=[bom()], legada=True)
        d, app, g = self.ligar(m)
        d.m_config_update({"changes": {"layout": "classico", "girar": True}, "persist": True})
        self.quadro_novo(app)
        cfg, _ = resolver({"demo": True, "usb": True}, self.arquivo)
        self.assertEqual((cfg.layout, cfg.girar), ("classico", True))
        outro = Mundo(tur=[bom()], legada=True)
        novo = outro.gerente(paisagem=cfg.paisagem_efetiva, girar=cfg.girar)
        app2 = Aplicacao(replace(cfg, intervalo=0.03), saida=novo)
        self.addCleanup(app2.fechar)
        novo.atualizar()
        self.assertEqual(novo.estado()["device"], "1cbe:0050")
        self.assertEqual(app2.geometria().largura, 720)
        self.assertEqual(novo.estado()["orientation"], "reverse_portrait")


class BrilhoNaoSuportado(ComGerente):
    """T-01: numa tela sem o controle, a mudança é recusada inteira: nada em uso, nada gravado, nada transmitido."""

    PEDIDOS = (("m_brilho", {"value": 70}), ("m_brilho", {"value": 70, "persist": True}),
               ("m_config_update", {"changes": {"brilho": 70}}),
               ("m_config_update", {"changes": {"brilho": 70}, "persist": False}),
               ("m_config_update", {"changes": {"brilho": 44}}))  # o valor que já está em uso também é recusado

    def ligar_52(self):
        m = Mundo(tur=[bom()])
        d, app, g = self.ligar(m, brilho=44)
        self.quadro_novo(app)
        return m, d, app, g

    def nada_mudou(self, m, d, app, g, antes):
        self.assertEqual((app.cfg.brilho, g.brilho), (44, 44))
        depois = d.m_config_get({})
        for chave in ("values", "pending", "revision"):
            self.assertEqual(depois[chave], antes[chave], chave)
        self.assertNotIn(14, [c for t in m.transportes for c in comandos(t)])

    def test_recusa_pela_ipc_sem_gravar(self):
        m, d, app, g = self.ligar_52()
        antes = d.m_config_get({})
        for metodo, params in self.PEDIDOS:
            with self.subTest(metodo=metodo, params=params):
                with self.assertRaises(ErroIPC) as erro:
                    getattr(d, metodo)(params)
                self.assertEqual(erro.exception.codigo, VALIDATION_ERROR)
                self.assertIn("não suportado", erro.exception.mensagem)
                self.assertIn("Nada mudou", erro.exception.mensagem)
                self.nada_mudou(m, d, app, g, antes)
                self.assertFalse(self.arquivo.exists())

    def test_o_arquivo_que_ja_existe_fica_byte_a_byte(self):
        m, d, app, g = self.ligar_52()
        d.m_config_update({"changes": {"layout": "minimal-v2"}, "persist": True})
        conteudo = self.arquivo.read_bytes()
        antes = d.m_config_get({})
        with self.assertRaises(ErroIPC):
            d.m_config_update({"changes": {"brilho": 70, "layout": "multiagente"}, "persist": True})  # tudo ou nada
        self.assertEqual(self.arquivo.read_bytes(), conteudo)
        self.assertEqual(app.cfg.layout, "minimal-v2")
        self.nada_mudou(m, d, app, g, antes)
        r = d.m_config_update({"changes": {"layout": "multiagente"}, "persist": True})  # sem o brilho, segue
        self.assertEqual(r["applied"], ["layout"])

    def test_aplicacao_recusa_sem_mudar_a_configuracao(self):
        m, d, app, g = self.ligar_52()
        cfg = app.cfg
        for valor in (70, 44):
            with self.assertRaises(telas.BrilhoNaoSuportado):
                app.executar(lambda v=valor: app.definir_brilho(v))
        with self.assertRaises(telas.BrilhoNaoSuportado):
            app.executar(lambda: app.aplicar_cfg(replace(app.cfg, brilho=70, layout="multiagente")))
        self.assertIs(app.cfg, cfg)

    def test_a_35_aplica_e_grava_como_antes(self):
        m = Mundo(legada=True)
        d, app, g = self.ligar(m, brilho=44)
        self.quadro_novo(app)
        r = d.m_brilho({"value": 70, "persist": True})
        self.assertEqual((r["applied"], r["deferred"], r["values"]), (["brilho"], [], {"brilho": 70}))
        self.assertEqual((m.legadas[0].brilho, app.cfg.brilho, self.no_arquivo()["brilho"]), (70, 70, 70))
        app.executar(lambda: setattr(m.legadas[0], "conexao", "disconnected"))
        r = d.m_config_update({"changes": {"brilho": 55}})
        self.assertEqual((r["applied"], r["deferred"]), (["brilho"], ["brilho"]))
        self.assertEqual(self.no_arquivo()["brilho"], 55)

    def test_sem_tela_continua_adiando(self):
        m = Mundo()
        d, app, g = self.ligar(m)
        r = d.m_brilho({"value": 60, "persist": True})
        self.assertEqual((r["applied"], r["deferred"]), (["brilho"], ["brilho"]))
        self.assertEqual(self.no_arquivo()["brilho"], 60)

    def pela_cli(self, d, *args):
        d._iniciar_ipc()
        self.addCleanup(d.ipc.parar)
        return rodar_cli(*args)

    def test_cli_diz_nao_suportado_e_nunca_agora(self):
        for args in (("display", "brightness", "70"), ("display", "brightness", "70", "--persist"),
                     ("config", "set", "brilho", "70"), ("display", "brightness", "70", "--json")):
            with self.subTest(args):
                m, d, app, g = self.ligar_52()
                codigo, saida, erro = self.pela_cli(d, *args)
                texto = saida + erro
                self.assertNotEqual(codigo, 0)
                self.assertIn("não suportado", texto)
                self.assertNotIn("agora", texto)
                self.assertNotIn("brilho: 70", texto)
                self.assertEqual(app.cfg.brilho, 44)
                self.assertFalse(self.arquivo.exists())
                self.assertNotIn(14, comandos(m.transportes[0]))
                d.ipc.parar()
                app.recusar_pedidos()

    def test_cli_na_35_segue_dizendo_agora(self):
        m = Mundo(legada=True)
        d, app, g = self.ligar(m)
        self.quadro_novo(app)
        codigo, saida, _ = self.pela_cli(d, "display", "brightness", "70")
        self.assertEqual((codigo, saida.strip()), (0, "brilho: 70 % (agora, até reiniciar)"))
        self.assertEqual(m.legadas[0].brilho, 70)


class SaidaSemGerente(unittest.TestCase):
    def test_a_geometria_de_sempre(self):
        for cfg, tamanho in ((OmbroConfig(demo=True), (480, 320)), (OmbroConfig(demo=True, layout="classico"), (320, 480)),
                             (OmbroConfig(demo=True, layout="classico", paisagem=True), (480, 320))):
            app = Aplicacao(cfg, saida=TelaFalsa())
            self.addCleanup(app.fechar)
            g = app.geometria()
            self.assertEqual((g.largura, g.altura), tamanho)


class AbrirSaida(unittest.TestCase):
    def abrir(self, **cfg):
        app = Aplicacao(OmbroConfig(demo=True, usb=True, **cfg))
        self.addCleanup(app.fechar)
        return app.abrir_saida()

    def test_a_tela_usb_e_o_gerenciador(self):
        # o transporte é escolhido sem carregar a libusb, e nenhuma varredura chega a usá-la
        with mock.patch("usb_direto.problema", return_value=None), \
                mock.patch("usb_direto._backend", side_effect=AssertionError("tocou o USB")):
            s = self.abrir()
        self.assertIsInstance(s, telas.GerenteDeTelas)
        self.assertIsNone(s.estado()["device"])

    def test_porta_serial_pedida_continua_so_com_a_tela_de_sempre(self):
        with mock.patch.object(saida, "TelaUSB") as antiga:
            s = self.abrir(transporte="serial", revisao="B")
        self.assertIs(s, antiga.return_value)
        self.assertEqual(antiga.call_args.kwargs["transporte"], "serial")

    def test_biblioteca_ausente_encerra_ao_abrir_como_antes(self):
        m = Mundo(legada=True)
        g = telas.GerenteDeTelas(30, True, False, criar_legada=mock.Mock(side_effect=SystemExit("sem a biblioteca")),
                                 legada_presente=lambda: None, procurar_tur=m.procurar_tur, criar_transporte=m.transporte,
                                 problema_tur=lambda: None, relogio=lambda: m.relogio)
        with self.assertRaises(SystemExit):
            g.atualizar()
        m.tur = [bom()]
        m.relogio += 10
        g.atualizar()  # agora rodando, com a 5,2"
        m.tur = []
        m.relogio += 10
        g.atualizar()  # ela saiu: diz o erro da outra e não derruba o Ombro
        self.assertEqual(g.estado()["connection"], "error")
        self.assertIn("sem a biblioteca", g.estado()["last_error"])


class Terminal(unittest.TestCase):
    def mostrar(self, d):
        import argparse
        import contextlib

        from ombro import cli

        saida = io.StringIO()
        with mock.patch.object(cli, "_chamar", return_value=d), contextlib.redirect_stdout(saida):
            cli.cmd_display(argparse.Namespace(acao=None, json=False))
        return saida.getvalue()

    def test_ombro_display_diz_o_modelo_e_o_que_nao_ajusta(self):
        texto = self.mostrar({"kind": "usb", "connection": "connected", "transport": "usb", "device": "1cbe:0050",
                              "model": 'TURZX 5,2"', "width": 1280, "height": 720, "revision": None, "port": None,
                              "brightness": None, "capabilities": {"brightness": False, "rotate": True},
                              "orientation": "landscape", "layout": "auto", "frames": 3, "last_frame_at": None,
                              "warning": "um aviso"})
        for parte in ('TURZX 5,2"', "1cbe:0050", "1280x720", "sem ajuste nesta tela", "um aviso"):
            self.assertIn(parte, texto)
        self.assertNotIn("None", texto)


class Doutor(unittest.TestCase):
    def checks(self, display):
        amb = mock.Mock(plataforma="darwin")
        amb.ipc.return_value = display
        with mock.patch("usb_direto.problema", return_value=None), mock.patch("tur_usb.problema", return_value=None):
            return {c.id: c for c in doctor.tela(amb, {})}

    def test_diz_o_modelo_a_resolucao_e_o_que_nao_e_suportado(self):
        c = self.checks({"kind": "usb", "connection": "connected", "transport": "usb", "device": "1cbe:0050",
                         "model": 'TURZX 5,2"', "width": 1280, "height": 720, "revision": None,
                         "capabilities": {"brightness": False, "rotate": True}, "warning": None})
        self.assertIn('TURZX 5,2" (1cbe:0050)', c["display.connection"].mensagem)
        self.assertIn("1280x720", c["display.connection"].mensagem)
        self.assertIn("sem ajuste de brilho", c["display.connection"].mensagem)
        self.assertEqual(c["display.connection"].detalhes["device"], "1cbe:0050")

    def test_falta_da_dependencia_da_52(self):
        with mock.patch("usb_direto.problema", return_value=None), \
                mock.patch("tur_usb.problema", return_value="falta o PyCryptodome (pip install pycryptodome)"):
            c = {x.id: x for x in doctor.tela(mock.Mock(plataforma="darwin"), None)}
        self.assertEqual(c["display.driver_tur"].status, doctor.WARN)
        self.assertIn("PyCryptodome", c["display.driver_tur"].mensagem)

    def test_aviso_de_aparelho_ignorado(self):
        c = self.checks({"kind": "usb", "connection": "disconnected", "transport": None, "device": None, "model": None,
                         "last_error": "tela USB não encontrada",
                         "warning": "um aparelho 1cbe:0050 foi ignorado: sem a interface 0"})
        self.assertEqual(c["display.connection"].status, doctor.WARN)
        self.assertIn("ignorado", c["display.connection"].mensagem)

    def test_sem_o_ombrod_acha_a_52_so_enumerando(self):
        amb = mock.Mock(plataforma="darwin")
        with mock.patch("usb_direto.problema", return_value=None), mock.patch("tur_usb.problema", return_value=None), \
                mock.patch("tur_usb.procurar", return_value=[bom()]):
            c = {x.id: x for x in doctor.tela(amb, None)}
        self.assertEqual(c["display.connection"].status, doctor.PASS)
        self.assertIn("1cbe:0050", c["display.connection"].mensagem)


if __name__ == "__main__":
    unittest.main()
