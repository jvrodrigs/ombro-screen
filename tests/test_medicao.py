"""O diagnóstico de tempos (ombro/medicao.py): a conta, a chave que liga e o que cada etapa mede. Desligado, nada é
medido. Só relógios e transportes falsos: nada aqui toca o USB.
"""
import os
import re
import unittest
from unittest import mock

from PIL import Image

import tur_usb
from ombro import app as modulo_app
from ombro import medicao
from tests.test_app_telas import ComGerente
from tests.test_config_ao_vivo import Rodando, TelaFalsa
from tests.test_telas import Mundo, comandos, quadro
from tests.test_tur_usb import ErroTurUsb, TransporteFalso, bom, tela

LIGADA = {medicao.VARIAVEL: "1"}


def sem_relogio(*_):
    raise AssertionError("com o diagnóstico desligado, o relógio de medição não é lido")


class Coletor:
    def __init__(self):
        self.chamadas = []

    def __call__(self, nome, valor=None):
        self.chamadas.append((nome, valor))

    def nomes(self):
        return [n for n, _ in self.chamadas]

    def valores(self, nome):
        return [v for n, v in self.chamadas if n == nome]


class Percentil(unittest.TestCase):
    def test_posto_mais_proximo_sobre_amostras_reais(self):
        ordenadas = list(range(1, 101))
        self.assertEqual(medicao.percentil(ordenadas, 50), 50)
        self.assertEqual(medicao.percentil(ordenadas, 95), 95)
        self.assertEqual(medicao.percentil([1, 2, 3, 4], 50), 2)  # sempre uma amostra que existiu, sem interpolar
        self.assertEqual(medicao.percentil([1, 2, 3, 4], 95), 4)

    def test_uma_amostra_e_nenhuma(self):
        self.assertEqual(medicao.percentil([7.5], 50), 7.5)
        self.assertEqual(medicao.percentil([7.5], 95), 7.5)
        self.assertIsNone(medicao.percentil([], 50))


class Agregacao(unittest.TestCase):
    def test_p50_e_p95_fora_de_ordem(self):
        m = medicao.Medicao(0.0)
        for v in (30, 10, 50, 20, 40):
            m.medir("desenho_ms", v)
        e = m.resumo(10.0)["etapas"]["desenho_ms"]
        self.assertEqual((e["n"], e["amostras"], e["p50"], e["p95"]), (5, 5, 30, 50))

    def test_janela_vazia(self):
        r = medicao.Medicao(0.0).resumo(60.0)
        self.assertEqual(set(r["etapas"]), set(medicao.ETAPAS))
        self.assertTrue(all((e["n"], e["p50"], e["p95"]) == (0, None, None) for e in r["etapas"].values()))
        self.assertEqual((r["voltas_por_s"], r["enviados_por_s"]), (0.0, 0.0))
        self.assertTrue(all(v == 0 for v in r["contadores"].values()))
        self.assertEqual(medicao.Medicao(5.0).resumo(5.0)["enviados_por_s"], 0.0)  # janela de duração zero

    def test_excesso_guarda_as_ultimas_e_conta_todas(self):
        m = medicao.Medicao(0.0, capacidade=4)
        for v in range(1, 11):
            m.medir("ciclo_ms", v)
        e = m.resumo(1.0)["etapas"]["ciclo_ms"]
        self.assertEqual((e["n"], e["amostras"], e["p50"], e["p95"]), (10, 4, 8, 10))
        self.assertEqual(len(m._amostras["ciclo_ms"]), 4)

    def test_contadores_e_fps_efetivo(self):
        m = medicao.Medicao(100.0)
        for _ in range(30):
            m.medir("trabalho_ms", 5)
            m.medir("quadros_enviados")
        m.medir("quadros_iguais")
        r = m.resumo(110.0)
        self.assertEqual((r["segundos"], r["voltas_por_s"], r["enviados_por_s"]), (10.0, 3.0, 3.0))
        self.assertEqual((r["contadores"]["quadros_enviados"], r["contadores"]["quadros_iguais"]), (30, 1))

    def test_publica_a_cada_janela_e_recomeca(self):
        m = medicao.Medicao(0.0)
        m.medir("desenho_ms", 12.34)
        self.assertFalse(m.publicar_se_hora(medicao.JANELA_S - 0.1))
        with self.assertLogs("ombro.diagnostico", "INFO") as logs:
            self.assertTrue(m.publicar_se_hora(medicao.JANELA_S))
        self.assertEqual(len(logs.output), 1)
        self.assertIn("desenho_ms: n=1 p50=12.3 p95=12.3", logs.output[0])
        self.assertIn("ciclo_ms: sem amostras", logs.output[0])
        self.assertEqual(m.resumo(medicao.JANELA_S)["etapas"]["desenho_ms"]["n"], 0)
        self.assertFalse(m.publicar_se_hora(medicao.JANELA_S + 1))

    def test_o_excesso_aparece_no_texto(self):
        m = medicao.Medicao(0.0, capacidade=2)
        for v in (1, 2, 3):
            m.medir("jpeg_bytes", v)
        with self.assertLogs("ombro.diagnostico", "INFO") as logs:
            m.publicar(1.0)
        self.assertIn("jpeg_bytes: n=3 (percentis das últimas 2) p50=2 p95=3", logs.output[0])


class Chave(unittest.TestCase):
    def test_desligada_por_padrao(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(medicao.VARIAVEL, None)
            with mock.patch.object(medicao, "Medicao", side_effect=AssertionError("alocou")):
                self.assertIsNone(medicao.do_ambiente(0.0))

    def test_so_o_valor_1_liga(self):
        for valor in ("", "0", "false", "true", "sim", "2"):
            with self.subTest(valor=valor), mock.patch.dict(os.environ, {medicao.VARIAVEL: valor}):
                self.assertIsNone(medicao.do_ambiente(0.0))
        with mock.patch.dict(os.environ, LIGADA):
            self.assertIsInstance(medicao.do_ambiente(0.0), medicao.Medicao)

    def test_a_distribuicao_nao_define_a_variavel(self):
        raiz = os.path.dirname(os.path.dirname(os.path.abspath(medicao.__file__)))
        for arquivo in ("ombro/launchagent.py", "app/scripts/build_backend.py"):
            with open(os.path.join(raiz, arquivo), encoding="utf-8") as f:
                self.assertNotIn(medicao.VARIAVEL, f.read(), arquivo)


class TransporteComRelogio(TransporteFalso):
    """Cada chamada avança um relógio falso e anota o limite de tempo pedido."""

    def __init__(self):
        super().__init__()
        self.agora, self.chamadas, self._leituras = 0.0, [], 0

    def escrever(self, dados, timeout_ms):
        self.chamadas.append(("escrever", len(dados), timeout_ms))
        self.agora += 0.007
        self._leituras = 0
        return super().escrever(dados, timeout_ms)

    def ler(self, n, timeout_ms):
        self.chamadas.append(("ler", n, timeout_ms))
        self._leituras += 1
        self.agora += 0.011 if self._leituras == 1 else 0.100
        return super().ler(n, timeout_ms)


class Driver(unittest.TestCase):
    IMG = Image.new("RGB", (720, 1280), (200, 30, 40))

    def aberta(self, coletor=None):
        t, d = tela(TransporteComRelogio())
        d.abrir()
        if coletor is not None:
            d.medir = coletor
        return t, d

    def test_cada_etapa_mede_so_o_seu_trecho(self):
        c = Coletor()
        t, d = self.aberta(c)
        codificar = tur_usb.codificar

        def lento(img):
            t.agora += 0.003
            return codificar(img)

        with mock.patch.object(tur_usb, "perf_counter", lambda: t.agora), mock.patch.object(tur_usb, "codificar", lento):
            tamanho = d.enviar_imagem(self.IMG)
        self.assertEqual(c.nomes(), ["jpeg_ms", "jpeg_bytes", "usb_escrita_ms", "usb_resposta_ms", "usb_dreno_ms"])
        for nome, ms in (("jpeg_ms", 3), ("usb_escrita_ms", 7), ("usb_resposta_ms", 11), ("usb_dreno_ms", 100)):
            self.assertAlmostEqual(c.valores(nome)[0], ms, places=6, msg=nome)
        self.assertEqual(c.valores("jpeg_bytes"), [tamanho])
        self.assertEqual(tamanho, len(t.escritas[-1]) - 512)

    def test_o_sync_nao_e_medido(self):
        c = Coletor()
        t, d = tela(TransporteComRelogio())
        d.medir = c
        d.abrir()
        self.assertEqual(c.chamadas, [])

    def test_desligado_nao_le_o_relogio(self):
        with mock.patch.object(tur_usb, "perf_counter", sem_relogio):
            t, d = self.aberta()
            self.assertIsNone(d.medir)
            d.enviar_imagem(self.IMG)

    def test_ligado_manda_os_mesmos_bytes_com_os_mesmos_limites(self):
        desligado, d1 = self.aberta()
        ligado, d2 = self.aberta(Coletor())
        r1, r2 = d1.enviar_imagem(self.IMG), d2.enviar_imagem(self.IMG)
        self.assertEqual(r1, r2)
        self.assertEqual(desligado.escritas, ligado.escritas)
        self.assertEqual(desligado.chamadas, ligado.chamadas)
        self.assertEqual(desligado.eventos, ligado.eventos)

    def test_os_erros_sao_os_mesmos(self):
        mensagens = []
        for coletor in (None, Coletor()):
            t, d = self.aberta(coletor)
            t.curta = 10
            with self.assertRaises(ErroTurUsb) as erro:
                d.enviar_imagem(self.IMG)
            mensagens.append(str(erro.exception))
            self.assertEqual([c for c in t.chamadas if c[0] == "ler"][2:], [])  # só as duas leituras do sync
        self.assertEqual(mensagens[0], mensagens[1])
        self.assertNotIn("usb_resposta_ms", coletor.nomes())
        self.assertNotIn("usb_dreno_ms", coletor.nomes())


class Gerente(unittest.TestCase):
    def test_conta_enviados_iguais_e_erros_e_entrega_a_medicao_ao_driver(self):
        m, c = Mundo(tur=[bom()]), Coletor()
        g = m.gerente()
        g.medir = c  # antes de haver tela
        g.atualizar()
        g.mostrar(quadro(g))
        g.mostrar(quadro(g))
        m.transportes[-1].erro_ao_escrever = OSError(19, "No such device")
        g.mostrar(quadro(g, cor=(200, 0, 0)))
        self.assertEqual([n for n in c.nomes() if n.startswith(("quadros_", "erros_"))],
                         ["quadros_enviados", "quadros_iguais", "erros_envio"])
        self.assertEqual(len(c.valores("usb_escrita_ms")), 1)
        m.transportes[-1].erro_ao_escrever = None
        m.passar(g)  # reconecta: o driver novo também mede
        g.mostrar(quadro(g))
        self.assertEqual(len(c.valores("usb_escrita_ms")), 2)

    def test_ligar_com_a_tela_ja_aberta(self):
        m, c = Mundo(tur=[bom()]), Coletor()
        g = m.gerente()
        g.atualizar()
        g.medir = c
        g.mostrar(quadro(g))
        self.assertIn("usb_dreno_ms", c.nomes())
        g.medir = None
        g.mostrar(quadro(g, cor=(1, 2, 3)))
        self.assertEqual(c.nomes().count("usb_dreno_ms"), 1)
        self.assertEqual(comandos(m.transportes[-1]), [10, 101, 101])

    def test_desligado_nao_le_o_relogio(self):
        m = Mundo(tur=[bom()])
        with mock.patch.object(tur_usb, "perf_counter", sem_relogio):
            g = m.gerente()
            g.atualizar()
            g.mostrar(quadro(g))
        self.assertIsNone(g.medir)
        self.assertEqual(comandos(m.transportes[-1]), [10, 101])


class LacoDesligado(Rodando):
    def test_sem_medicao_nem_relogio_por_quadro(self):
        tela_falsa = TelaFalsa()
        tela_falsa.medir = None
        with mock.patch.dict(os.environ, {medicao.VARIAVEL: ""}), \
                mock.patch.object(medicao, "Medicao", side_effect=AssertionError("alocou")), \
                mock.patch.object(modulo_app, "perf_counter", sem_relogio):
            app = self.app(tela_falsa)
            self.quadro_novo(app)
        self.assertIsNone(tela_falsa.medir)


class LacoLigado(ComGerente):
    def rodar(self, mundo):
        for alvo, nome, valor in ((medicao, "JANELA_S", 0.2),):
            p = mock.patch.object(alvo, nome, valor)
            p.start()
            self.addCleanup(p.stop)
        amb = mock.patch.dict(os.environ, LIGADA)
        amb.start()
        self.addCleanup(amb.stop)
        return self.ligar(mundo)

    def test_resumo_periodico_com_todas_as_etapas_e_so_numeros(self):
        m = Mundo(tur=[bom()])
        with self.assertLogs("ombro.diagnostico", "INFO") as logs:
            d, app, g = self.rodar(m)
            completo = re.compile("".join(rf"(?=[\s\S]*{etapa}: n=[1-9])" for etapa in medicao.ETAPAS))
            self.esperar(lambda: any(completo.search(s) for s in logs.output), prazo=10.0)
        resumo = next(s for s in logs.output if completo.search(s))
        etapa = re.compile(r"  (\w+): (sem amostras|n=\d+( \(percentis das últimas \d+\))? p50=[\d.]+ p95=[\d.]+)")
        linhas = resumo.split("\n")[1:]
        self.assertEqual([etapa.fullmatch(x).group(1) for x in linhas], list(medicao.ETAPAS))
        cabeca = resumo.split("\n")[0]
        self.assertRegex(cabeca, r"^INFO:ombro\.diagnostico:diagnóstico de tempos, [\d.]+ s: ")
        for sid in (s.session_id for p, _ in app.nomes for s in app.monitor.store.sessions(p)):
            self.assertNotIn(sid, "".join(logs.output))
        self.assertEqual(set(comandos(m.transportes[-1])), {10, 101})

    def test_sem_tela_conta_as_voltas_e_nao_mede_o_desenho(self):
        with self.assertLogs("ombro.diagnostico", "INFO") as logs:
            self.rodar(Mundo())
            self.esperar(lambda: len(logs.output) >= 2, prazo=10.0)
        self.assertRegex(logs.output[-1], r"[1-9]\d* voltas sem tela")
        self.assertIn("desenho_ms: sem amostras", logs.output[-1])
        self.assertIn("ciclo_ms: sem amostras", logs.output[-1])

    def test_ao_parar_publica_o_resto_da_janela_e_solta_a_saida(self):
        m = Mundo(tur=[bom()])
        with mock.patch.dict(os.environ, LIGADA), self.assertLogs("ombro.diagnostico", "INFO") as logs:
            d, app, g = self.ligar(m)
            self.quadro_novo(app)
            self.doCleanups()  # para o laço
        self.assertEqual(len(logs.output), 1)  # a janela é de 60 s: só o resumo final
        self.assertIn("trabalho_ms: n=", logs.output[0])
        self.assertIsNone(g.medir)


if __name__ == "__main__":
    unittest.main()
