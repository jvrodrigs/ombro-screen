"""O gerenciador de telas: qual das duas é usada, a troca, a reconexão e a liberação, com aparelhos falsos."""
import unittest
from unittest import mock

from PIL import Image, ImageChops, ImageStat

import telas
from telas import GerenteDeTelas
from tests.test_tur_usb import Dispositivo, Interface, Ponto, TransporteFalso, abrir_pacote, bom, resposta


class Legada:
    """Faz o papel da saida.TelaUSB da revisão A (ou das outras)."""

    def __init__(self, mundo, brilho, paisagem, girar):
        if mundo.ativas:
            raise AssertionError("duas telas ativas ao mesmo tempo")
        self.mundo, self.brilho, self.paisagem, self.girar = mundo, brilho, paisagem, girar
        self.quadros, self.fechada, self.conexao = [], False, "connected" if mundo.legada else "disconnected"
        self.interromper, self.bytes_enviados = None, 0
        mundo.legadas.append(self)

    def estado(self):
        return {"kind": "usb", "connection": self.conexao, "transport": "usb", "width": 480 if self.paisagem else 320,
                "height": 320 if self.paisagem else 480, "revision": "A", "port": "auto", "brightness": self.brilho,
                "orientation": "landscape" if self.paisagem else "portrait", "last_error": None, "connected_since": 1.0}

    def pronta(self):
        return True

    def mostrar(self, img):
        self.quadros.append(img)
        self.bytes_enviados += img.width * img.height * 2

    def definir_brilho(self, nivel):
        self.brilho = nivel
        return self.conexao == "connected"

    def definir_orientacao(self, paisagem, girar):
        self.paisagem, self.girar = paisagem, girar
        return self.conexao == "connected"

    def fechar(self):
        self.fechada, self.conexao = True, "disconnected"


class Mundo:
    """O que está plugado, e tudo o que foi aberto."""

    def __init__(self, tur=None, legada=False):
        self.tur, self.legada = tur, legada  # tur: a lista de aparelhos 1cbe:0050
        self.tur = tur or []
        self.transportes, self.legadas = [], []
        self.preparar = None  # ajusta o próximo transporte (falhas)
        self.relogio = 100.0
        self.erro_ao_procurar = None
        self.problema = None

    @property
    def ativas(self):
        abertas = [t for t in self.transportes if t.eventos.count("assumir") > t.eventos.count("soltar")]
        return abertas + [x for x in self.legadas if not x.fechada]

    def procurar_tur(self):
        if self.erro_ao_procurar:
            raise self.erro_ao_procurar
        return list(self.tur)

    def transporte(self, dev):
        if self.ativas:
            raise AssertionError("duas telas ativas ao mesmo tempo")
        t = TransporteFalso()
        t.dev = dev
        if self.preparar:
            self.preparar(t)
        self.transportes.append(t)
        return t

    def gerente(self, brilho=30, paisagem=True, girar=False):
        return GerenteDeTelas(brilho, paisagem, girar, criar_legada=lambda *a: Legada(self, *a),
                              legada_presente=lambda: self.legada, procurar_tur=self.procurar_tur,
                              criar_transporte=self.transporte, problema_tur=lambda: self.problema,
                              relogio=lambda: self.relogio)

    def passar(self, g, segundos=None):
        self.relogio += telas.REVARRER_S + .1 if segundos is None else segundos
        return g.atualizar()


def quadro(g, paisagem=True, cor=(10, 20, 30)):
    return Image.new("RGB", g.tamanho_do_quadro(paisagem), cor)


def comandos(t):
    return [abrir_pacote(e[:512])[0] for e in t.escritas]


class Escolha(unittest.TestCase):
    def test_nenhuma_tela(self):
        m = Mundo()
        g = m.gerente()
        g.atualizar()
        d = g.estado()
        self.assertEqual((d["kind"], d["connection"], d["device"], d["model"]), ("usb", "disconnected", None, None))
        self.assertEqual((d["width"], d["height"]), (480, 320))
        self.assertIsNone(d["capabilities"])
        self.assertEqual(d["last_error"], "tela USB não encontrada")
        g.mostrar(quadro(g))  # sem tela, nada acontece e nada levanta
        self.assertEqual((m.transportes, m.legadas), ([], []))
        self.assertFalse(g.pronta())

    def test_so_a_52(self):
        m = Mundo(tur=[bom()])
        g = m.gerente()
        self.assertTrue(g.atualizar())
        self.assertEqual(g.tamanho_do_quadro(True), (1280, 720))
        self.assertEqual(g.tamanho_do_quadro(False), (720, 1280))
        d = g.estado()
        self.assertEqual((d["connection"], d["device"], d["model"]), ("connected", "1cbe:0050", 'TURZX 5,2"'))
        self.assertEqual((d["width"], d["height"], d["orientation"]), (1280, 720, "landscape"))
        self.assertEqual(d["capabilities"], {"brightness": False, "rotate": True})
        self.assertIsNone(d["brightness"])
        self.assertEqual(comandos(m.transportes[0]), [10])
        self.assertEqual(m.legadas, [])

    def test_so_a_35(self):
        m = Mundo(legada=True)
        g = m.gerente()
        g.atualizar()
        d = g.estado()
        self.assertEqual((d["connection"], d["device"], d["revision"]), ("connected", "1a86:5722", "A"))
        self.assertEqual(d["capabilities"], {"brightness": True, "rotate": True})
        self.assertEqual(d["brightness"], 30)
        self.assertEqual(g.tamanho_do_quadro(True), (480, 320))
        img = quadro(g)
        g.mostrar(img)
        self.assertIs(m.legadas[0].quadros[0], img)  # o mesmo quadro, sem cópia nem escala
        self.assertEqual(m.transportes, [])

    def test_as_duas_usa_so_a_52(self):
        m = Mundo(tur=[bom()], legada=True)
        g = m.gerente()
        for _ in range(3):
            m.passar(g)
        self.assertEqual(g.estado()["device"], "1cbe:0050")
        self.assertEqual((len(m.transportes), len(m.legadas)), (1, 0))

    def test_duas_iguais_abre_uma_a_de_menor_endereco(self):
        a, b = bom(), bom()
        a.bus, a.address, b.bus, b.address = 2, 9, 1, 7
        m = Mundo(tur=[a, b])
        g = m.gerente()
        g.atualizar()
        self.assertEqual([t.dev for t in m.transportes], [b])

    def test_falha_na_52_nao_passa_para_a_35(self):
        m = Mundo(tur=[bom()], legada=True)
        m.preparar = lambda t: setattr(t, "erro_ao_assumir", OSError(16, "Resource busy"))
        g = m.gerente()
        for _ in range(5):
            m.passar(g)
        d = g.estado()
        self.assertEqual((d["device"], d["connection"]), ("1cbe:0050", "error"))
        self.assertIn("Resource busy", d["last_error"])
        self.assertEqual(m.legadas, [])
        self.assertGreaterEqual(len(m.transportes), 2)  # continua tentando a mesma
        self.assertEqual(g.tamanho_do_quadro(True), (1280, 720))  # a prévia segue a tela escolhida

    def test_descritores_inesperados_nao_sao_escolhidos(self):
        ruim = Dispositivo(Interface([Ponto(0x02), Ponto(0x82)]))
        m = Mundo(tur=[ruim], legada=True)
        g = m.gerente()
        g.atualizar()
        d = g.estado()
        self.assertEqual(d["device"], "1a86:5722")
        self.assertIn("1cbe:0050", d["warning"])
        self.assertEqual(m.transportes, [])
        m.legada = False
        m.legadas[0].conexao = "disconnected"
        m.passar(g)
        self.assertIn("1cbe:0050", g.estado()["warning"])
        self.assertIsNone(g.estado()["device"])

    def test_sem_a_dependencia_diagnostica_e_nao_troca(self):
        m = Mundo(tur=[bom()], legada=True)
        m.problema = "falta o PyCryptodome (pip install pycryptodome)"
        g = m.gerente()
        g.atualizar()
        d = g.estado()
        self.assertEqual((d["device"], d["connection"]), ("1cbe:0050", "error"))
        self.assertIn("PyCryptodome", d["last_error"])
        self.assertEqual((m.transportes, m.legadas), ([], []))


class Troca(unittest.TestCase):
    def test_plugar_a_52_troca_e_libera_a_35(self):
        m = Mundo(legada=True)
        g = m.gerente()
        g.atualizar()
        m.tur = [bom()]
        self.assertFalse(g.atualizar())  # antes do intervalo, nada é varrido
        self.assertTrue(m.passar(g))
        self.assertTrue(m.legadas[0].fechada)
        self.assertEqual(g.estado()["device"], "1cbe:0050")
        self.assertEqual(len(m.ativas), 1)

    def test_tirar_a_52_volta_para_a_35(self):
        m = Mundo(tur=[bom()], legada=True)
        g = m.gerente()
        g.atualizar()
        m.tur = []
        self.assertTrue(m.passar(g))
        self.assertIn("soltar", m.transportes[0].eventos)
        self.assertEqual(g.estado()["device"], "1a86:5722")
        self.assertEqual(len(m.ativas), 1)

    def test_tirar_e_por_de_volta_sem_a_35(self):
        m = Mundo(tur=[bom()])
        g = m.gerente()
        g.atualizar()
        m.tur = []
        m.passar(g)
        self.assertEqual(g.estado()["connection"], "disconnected")
        self.assertEqual(m.ativas, [])
        m.tur = [bom()]
        m.passar(g)
        self.assertEqual(g.estado()["connection"], "connected")
        self.assertEqual(len(m.transportes), 2)

    def test_endereco_novo_reconecta(self):
        m = Mundo(tur=[bom()])
        g = m.gerente()
        g.atualizar()
        outro = bom()
        outro.address = 12  # saiu e voltou entre duas varreduras
        m.tur = [outro]
        m.passar(g)
        self.assertIn("soltar", m.transportes[0].eventos)
        self.assertEqual(m.transportes[-1].dev, outro)

    def test_a_35_sumida_e_fechada(self):
        m = Mundo(legada=True)
        g = m.gerente()
        g.atualizar()
        m.legada, m.legadas[0].conexao = False, "disconnected"
        m.passar(g)
        self.assertTrue(m.legadas[0].fechada)
        self.assertIsNone(g.estado()["device"])

    def test_a_35_ligada_nao_e_derrubada_por_uma_enumeracao_que_falhou(self):
        m = Mundo(legada=True)
        g = m.gerente()
        g.atualizar()
        m.legada = False  # a biblioteca diz que não vê, mas a conexão está boa: quem decide é o envio
        m.passar(g)
        self.assertFalse(m.legadas[0].fechada)

    def test_erro_ao_enumerar_mantem_o_que_esta(self):
        m = Mundo(tur=[bom()])
        g = m.gerente()
        g.atualizar()
        m.erro_ao_procurar = OSError("libusb ocupado")
        m.passar(g)
        self.assertEqual(g.estado()["connection"], "connected")

    def test_presenca_desconhecida_deixa_o_driver_antigo_cuidar(self):
        m = Mundo()
        g = GerenteDeTelas(30, True, False, criar_legada=lambda *a: Legada(m, *a), legada_presente=lambda: None,
                           procurar_tur=m.procurar_tur, criar_transporte=m.transporte, problema_tur=lambda: None,
                           relogio=lambda: m.relogio)
        g.atualizar()
        self.assertEqual(len(m.legadas), 1)


class Envio(unittest.TestCase):
    def assertParecidas(self, a, b):
        """O JPEG perde um pouco: o enviado é a imagem esperada, e não ela girada de outro jeito."""
        self.assertEqual(a.size, b.size)
        self.assertLess(diferenca(a, b), 1.0)
        if a.getbbox():
            self.assertGreater(diferenca(a, b.transpose(Image.ROTATE_180)), 2 * diferenca(a, b))

    def ligada(self, **kw):
        m = Mundo(tur=[bom()])
        g = m.gerente(**kw)
        g.atualizar()
        return m, g, m.transportes[0]

    def test_manda_o_proprio_quadro_deitado_girado_para_o_nativo(self):
        m, g, t = self.ligada()
        img = Image.new("RGB", (1280, 720))
        img.paste((255, 0, 0), (0, 0, 40, 40))  # um canto marcado
        g.mostrar(img)
        enviado = _imagem(t)
        self.assertEqual(enviado.size, (720, 1280))
        self.assertParecidas(enviado, img.transpose(Image.ROTATE_270))
        self.assertEqual(img.size, (1280, 720))  # o quadro da prévia não é alterado

    def test_orientacoes(self):
        img = Image.new("RGB", (720, 1280))
        img.paste((255, 0, 0), (0, 0, 40, 40))
        for paisagem, girar, transformacao in ((False, False, None), (False, True, Image.ROTATE_180),
                                               (True, False, Image.ROTATE_270), (True, True, Image.ROTATE_90)):
            with self.subTest(paisagem=paisagem, girar=girar):
                m, g, t = self.ligada(paisagem=paisagem, girar=girar)
                q = img.transpose(Image.ROTATE_90) if paisagem else img
                g.mostrar(q)
                esperado = q if transformacao is None else q.transpose(transformacao)
                self.assertParecidas(_imagem(t), esperado)

    def test_quadro_igual_nao_e_reenviado(self):
        m, g, t = self.ligada()
        for _ in range(3):
            g.mostrar(quadro(g))
        self.assertEqual(comandos(t), [10, 101])
        g.mostrar(quadro(g, cor=(1, 2, 3)))
        self.assertEqual(comandos(t), [10, 101, 101])
        self.assertGreater(g.bytes_enviados, 0)

    def test_girar_manda_de_novo(self):
        m, g, t = self.ligada()
        g.mostrar(quadro(g))
        self.assertTrue(g.definir_orientacao(True, True))
        g.mostrar(quadro(g))
        self.assertEqual(comandos(t), [10, 101, 101])  # nenhum comando de rotação

    def test_quadro_de_outra_geometria_e_descartado(self):
        m, g, t = self.ligada()
        g.mostrar(Image.new("RGB", (480, 320)))  # desenhado antes de a tela trocar
        self.assertEqual(comandos(t), [10])
        self.assertEqual(g.estado()["connection"], "connected")

    def test_orientacao_vale_para_a_proxima_tela(self):
        m = Mundo()
        g = m.gerente()
        g.atualizar()
        self.assertFalse(g.definir_orientacao(False, True))
        m.legada = True
        m.passar(g)
        self.assertEqual((m.legadas[0].paisagem, m.legadas[0].girar), (False, True))

    def test_falha_no_envio_libera_e_reconecta_depois_do_intervalo(self):
        m, g, t = self.ligada()
        t.respostas[101] = b""  # estouro de tempo
        g.mostrar(quadro(g))
        self.assertEqual(g.estado()["connection"], "error")
        self.assertEqual(t.eventos.count("soltar"), 1)
        self.assertFalse(g.pronta())
        self.assertFalse(g.atualizar())
        self.assertEqual(len(m.transportes), 1)
        m.passar(g)
        self.assertEqual(g.estado()["connection"], "connected")
        g.mostrar(quadro(g))
        self.assertEqual(comandos(m.transportes[-1]), [10, 101])  # o quadro vai de novo na conexão nova

    def test_resposta_incompleta_e_cabo_solto(self):
        for nome, falha in (("incompleta", lambda t: t.respostas.update({101: resposta(101, tamanho=20)})),
                            ("cabo", lambda t: setattr(t, "erro_ao_escrever", OSError(19, "No such device")))):
            with self.subTest(nome):
                m, g, t = self.ligada()
                falha(t)
                g.mostrar(quadro(g))
                self.assertEqual(g.estado()["connection"], "error")
                self.assertEqual(m.ativas, [])

    def test_fechar_e_idempotente(self):
        m, g, t = self.ligada()
        g.fechar()
        g.fechar()
        self.assertEqual(t.eventos.count("soltar"), 1)
        self.assertFalse(g.atualizar())  # fechado: não abre mais nada
        g.mostrar(Image.new("RGB", (1280, 720)))
        self.assertEqual(len(m.transportes), 1)

    def test_aviso_sem_repetir_no_log(self):
        m = Mundo(tur=[bom()])
        m.preparar = lambda t: setattr(t, "erro_ao_assumir", OSError("ocupada"))
        g = m.gerente()
        with self.assertLogs("ombro.usb", "WARNING") as registrado:
            for _ in range(4):
                m.passar(g)
        self.assertEqual(len(registrado.records), 1)


class Brilho(unittest.TestCase):
    def test_a_52_recusa_sem_guardar_e_sem_transmitir(self):
        m = Mundo(tur=[bom()])
        g = m.gerente(brilho=30)
        g.atualizar()
        self.assertFalse(g.aceita_brilho())
        with self.assertRaisesRegex(telas.BrilhoNaoSuportado, "não suportado"):
            g.definir_brilho(80)
        self.assertEqual(g.brilho, 30)
        self.assertEqual(comandos(m.transportes[0]), [10])  # nenhum comando 14
        self.assertEqual(g.estado()["connection"], "connected")  # a recusa não derruba a tela
        m.tur, m.legada = [], True
        m.passar(g)
        self.assertEqual(m.legadas[0].brilho, 30)  # a 3,5" assume com o valor de antes, não com o recusado

    def test_a_52_com_erro_continua_sem_suporte(self):
        m = Mundo(tur=[bom()])
        m.preparar = lambda t: setattr(t, "erro_ao_assumir", OSError("ocupada"))
        g = m.gerente()
        g.atualizar()
        self.assertEqual(g.estado()["connection"], "error")
        with self.assertRaises(telas.BrilhoNaoSuportado):
            g.definir_brilho(80)
        self.assertEqual(g.brilho, 30)

    def test_a_35_aplica_como_sempre(self):
        m = Mundo(legada=True)
        g = m.gerente()
        g.atualizar()
        self.assertTrue(g.aceita_brilho())
        self.assertTrue(g.definir_brilho(80))
        self.assertEqual((g.brilho, m.legadas[0].brilho), (80, 80))

    def test_desconectada_continua_adiando(self):
        m = Mundo(legada=True)
        g = m.gerente()
        g.atualizar()
        m.legadas[0].conexao = "disconnected"
        self.assertFalse(g.definir_brilho(70))  # adiado, como antes
        self.assertEqual(m.legadas[0].brilho, 70)
        sem_tela = Mundo().gerente()
        sem_tela.atualizar()
        self.assertTrue(sem_tela.aceita_brilho())
        self.assertFalse(sem_tela.definir_brilho(60))
        self.assertEqual(sem_tela.brilho, 60)

    def test_quando_comprovado_o_comando_sai(self):
        m = Mundo(tur=[bom()])
        g = m.gerente()
        g.atualizar()
        g._tur.brilho_comprovado = True  # como ficará depois do teste físico
        self.assertTrue(g.aceita_brilho())
        self.assertTrue(g.definir_brilho(55))
        self.assertEqual(comandos(m.transportes[0]), [10, 14])


class Trava(unittest.TestCase):
    def test_o_gerente_de_verdade_nao_ve_nada_nos_testes(self):
        with mock.patch("usb_direto._backend", side_effect=AssertionError("tocou o USB")):
            g = telas.montar(brilho=30, paisagem=True, girar=False, revisao="A", porta="AUTO", transporte="auto", lib=None)
            g.atualizar()
            self.assertIsNone(g.estado()["device"])
            g.fechar()


def diferenca(a, b):
    """A diferença média entre duas imagens do mesmo tamanho, de 0 a 255."""
    return sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3


def _imagem(t):
    import io

    img = Image.open(io.BytesIO(t.escritas[-1][512:]))
    return img.convert("RGB")


if __name__ == "__main__":
    unittest.main()
