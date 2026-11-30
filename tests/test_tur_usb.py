"""O driver da TURZX 5,2" (TUR_USB), só com transporte falso: nada aqui toca o USB.

Os vetores de DES são públicos (FIPS 46 e FIPS 81). Os pacotes de referência são os valores cifrados publicados como
fatos do protocolo (docs/protocolo-tur-usb.md), com o horário fixo em 0x01020304 e o preenchimento PKCS#7. Eles
provam que o nosso pacote é o descrito; não provam que a tela o aceita (não há teste em hardware).
"""
import hashlib
import io
import os
import struct
import unittest
from unittest import mock

from PIL import Image

import tur_usb
from tur_usb import ErroTurUsb, TelaTurUsb

AGORA_MS = 0x01020304


def resposta(cmd, status=200, onde=1, tamanho=512):
    r = bytearray(tamanho)
    r[0] = cmd
    r[onde] = status
    return bytes(r)


class TransporteFalso:
    """Guarda o que foi escrito e responde a cada comando; `respostas` troca a resposta automática."""

    def __init__(self):
        self.escritas, self.eventos, self.fila = [], [], []
        self.respostas = {}  # cmd -> bytes (b"": estouro de tempo)
        self.curta = None  # quantos bytes a escrita diz ter enviado
        self.erro_ao_assumir = self.erro_ao_escrever = self.erro_ao_soltar = None

    def assumir(self):
        if self.erro_ao_assumir:
            raise self.erro_ao_assumir
        self.eventos.append("assumir")

    def escrever(self, dados, timeout_ms):
        if self.erro_ao_escrever:
            raise self.erro_ao_escrever
        self.escritas.append(bytes(dados))
        self.eventos.append("escrever")
        cmd = abrir_pacote(dados[:512])[0]
        self.fila.append(self.respostas.get(cmd, resposta(cmd)))
        return len(dados) if self.curta is None else self.curta

    def ler(self, n, timeout_ms):
        return self.fila.pop(0) if self.fila else b""

    def soltar(self):
        self.eventos.append("soltar")
        if self.erro_ao_soltar:
            raise self.erro_ao_soltar


def abrir_pacote(pacote):
    """O cabeçalho em claro de um pacote (o que a tela faria)."""
    from Crypto.Cipher import DES

    return DES.new(tur_usb.CHAVE, DES.MODE_CBC, iv=tur_usb.CHAVE).decrypt(bytes(pacote[:504]))


def tela(t=None, **kw):
    t = t or TransporteFalso()
    return t, TelaTurUsb(t, relogio_ms=lambda: AGORA_MS, **kw)


class Des(unittest.TestCase):
    def test_vetor_publico_de_um_bloco(self):
        from Crypto.Cipher import DES

        c = DES.new(bytes.fromhex("133457799BBCDFF1"), DES.MODE_ECB)
        self.assertEqual(c.encrypt(bytes.fromhex("0123456789ABCDEF")).hex(), "85e813540f0ab405")

    def test_vetor_publico_em_cbc(self):
        from Crypto.Cipher import DES

        c = DES.new(bytes.fromhex("0123456789abcdef"), DES.MODE_CBC, iv=bytes.fromhex("1234567890abcdef"))
        self.assertEqual(c.encrypt(b"Now is the time for all ").hex(),
                         "e5c7cdde872bf27c43e934008c389c0f683788499a7c05f6")


class Pacote(unittest.TestCase):
    def test_cabecalho_em_claro(self):
        c = tur_usb.cabecalho(102, struct.pack(">I", 3703), AGORA_MS)
        self.assertEqual(len(c), 500)
        self.assertEqual(c[:8].hex(), "66001a6d04030201")  # comando, 00 1a 6d, horário em little-endian
        self.assertEqual(c[8:12].hex(), "00000e77")  # argumento em big-endian
        self.assertEqual(c[12:], bytes(488))

    def test_pacotes_de_referencia(self):
        casos = (
            (10, b"", "ccffa6fb53021074fd8ec712b392c6a6", "fc104abac4effccf", "781a5f0c81c05598"),
            (14, bytes([40]), "d9284351e56cef7f51328753232e04f6", "8958dce7444dd6ee", "291216b3d7063cc9"),
            (102, struct.pack(">I", 3703), "d508e75bad1759cba626c175906a610e", "f77fb80875b076be", "736b1583c879fae5"),
        )
        for cmd, args, inicio, penultimo, ultimo in casos:
            with self.subTest(cmd=cmd):
                p = tur_usb.pacote(cmd, args, AGORA_MS)
                self.assertEqual(len(p), 512)
                self.assertEqual(p[:16].hex(), inicio)
                self.assertEqual(p[488:496].hex(), penultimo)
                self.assertEqual(p[496:504].hex(), ultimo)
                self.assertEqual(p[504:].hex(), "000000000000a11a")

    def test_preenchimento_pkcs7_e_chave_igual_ao_iv(self):
        claro = abrir_pacote(tur_usb.pacote(10, b"", AGORA_MS))
        self.assertEqual(claro[500:], b"\x04\x04\x04\x04")
        self.assertEqual(tur_usb.CHAVE, bytes.fromhex("736c76337475 7a78".replace(" ", "")))

    def test_cbc_encadeia_os_blocos(self):
        a, b = tur_usb.pacote(14, bytes([1]), 0), tur_usb.pacote(14, bytes([2]), 0)
        self.assertEqual(a[:8], b[:8])  # o primeiro bloco não tem o argumento
        self.assertNotEqual(a[8:16], b[8:16])
        self.assertNotEqual(a[496:504], b[496:504])  # a diferença se propaga até o fim

    def test_argumentos_nao_passam_do_que_a_tela_le(self):
        with self.assertRaises(ValueError):
            tur_usb.cabecalho(10, bytes(489), 0)  # entraria nos bytes 496..503, que a tela pode ignorar

    def test_comando_fora_da_lista_nao_e_montado(self):
        for proibido in (11, 12, 13, 38, 39, 40, 42, 125, 150):
            with self.subTest(proibido), self.assertRaises(ValueError):
                tur_usb.pacote(proibido, b"", 0)

    def test_horario_e_o_de_desde_a_meia_noite(self):
        from datetime import datetime

        self.assertEqual(tur_usb.ms_desde_meia_noite(datetime(2026, 11, 29, 0, 0, 1, 500000)), 1500)


def segmentos_jpeg(dados):
    """Os marcadores de um JPEG até o início da varredura: [(marcador, conteúdo)]. Falha se a estrutura não fecha."""
    assert dados[:2] == b"\xff\xd8", "sem o SOI"
    assert dados[-2:] == b"\xff\xd9", "sem o EOI"
    achados, i = [], 2
    while True:
        assert dados[i] == 0xFF, f"marcador esperado no byte {i}"
        marcador = dados[i + 1]
        tamanho = struct.unpack(">H", dados[i + 2:i + 4])[0]
        achados.append((marcador, dados[i + 4:i + 2 + tamanho]))
        i += 2 + tamanho
        if marcador == 0xDA:  # SOS: daqui em diante são os dados comprimidos
            return achados


def quadros_sof(dados):
    """Os marcadores de início de quadro (SOF0..SOF15, sem DHT, JPG e DAC)."""
    return [(m, c) for m, c in segmentos_jpeg(dados) if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC)]


def padrao(cor_fundo=(18, 17, 16)):
    """Um quadro nativo com marcas assimétricas: vermelho em cima à esquerda, verde embaixo à direita."""
    img = Image.new("RGB", (720, 1280), cor_fundo)
    img.paste((255, 0, 0), (16, 16, 176, 176))
    img.paste((0, 255, 0), (544, 1104, 704, 1264))
    return img


def ruido():
    base = Image.frombytes("RGB", (180, 320), bytes((i * 73 + i // 7 * 31) % 256 for i in range(180 * 320 * 3)))
    return base.resize((720, 1280))


def jpeg(img, qualidade):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=qualidade, subsampling=2, progressive=False)
    return buf.getvalue()


class Jpeg(unittest.TestCase):
    def test_sempre_o_comando_101_mesmo_quando_o_png_seria_menor(self):
        for img in (Image.new("RGB", (720, 1280)), padrao(), ruido()):
            self.assertEqual(tur_usb.codificar(img)[0], 101)

    def test_baseline_sof0_tres_componentes_420_no_tamanho_nativo(self):
        for nome, img in (("padrão", padrao()), ("ruído", ruido()), ("rgba", padrao().convert("RGBA"))):
            with self.subTest(nome):
                _, dados = tur_usb.codificar(img)
                sofs = quadros_sof(dados)
                self.assertEqual([m for m, _ in sofs], [0xC0])  # SOF0, nunca SOF2 (progressivo) nem outro
                corpo = sofs[0][1]
                precisao, altura, largura, componentes = struct.unpack(">BHHB", corpo[:6])
                self.assertEqual((precisao, largura, altura, componentes), (8, 720, 1280, 3))
                amostragem = [corpo[7 + 3 * i] for i in range(3)]
                self.assertEqual(amostragem, [0x22, 0x11, 0x11])  # 4:2:0
                self.assertEqual([m for m, _ in segmentos_jpeg(dados)].count(0xDA), 1)  # uma varredura só

    def test_conteudo_e_orientacao_preservados(self):
        img = padrao()
        volta = Image.open(io.BytesIO(tur_usb.codificar(img)[1]))
        self.assertEqual((volta.format, volta.mode, volta.size), ("JPEG", "RGB", (720, 1280)))
        for ponto, cor in (((96, 96), (255, 0, 0)), ((624, 1184), (0, 255, 0)), ((360, 640), (18, 17, 16)),
                           ((624, 96), (18, 17, 16)), ((96, 1184), (18, 17, 16))):
            for obtido, esperado in zip(volta.getpixel(ponto), cor):
                self.assertAlmostEqual(obtido, esperado, delta=6, msg=ponto)

    def test_a_escada_de_qualidade_so_desce(self):
        self.assertEqual(tur_usb.QUALIDADES_JPEG, (90, 85, 75, 65, 50))

    def test_usa_a_maior_qualidade_que_cabe(self):
        img = ruido()
        tamanhos = {q: len(jpeg(img, q)) for q in tur_usb.QUALIDADES_JPEG}
        self.assertEqual(sorted(tamanhos.values(), reverse=True), list(tamanhos.values()))  # a premissa do teste
        for q in tur_usb.QUALIDADES_JPEG:
            with self.subTest(q), mock.patch.object(tur_usb, "LIMITE_IMAGEM", tamanhos[q]):
                self.assertEqual(tur_usb.codificar(img)[1], jpeg(img, q))
        with mock.patch.object(tur_usb, "LIMITE_IMAGEM", tamanhos[50] - 1), self.assertRaises(ErroTurUsb):
            tur_usb.codificar(img)

    def test_o_limite_continua_512_kib(self):
        self.assertEqual(tur_usb.LIMITE_IMAGEM, 512 * 1024)
        self.assertLessEqual(len(tur_usb.codificar(ruido())[1]), tur_usb.LIMITE_IMAGEM)

    def test_pacote_do_101_igual_ao_vetor_publicado_para_a_52(self):
        # jijiechen/turing-monitor, docs/PROTOCOL.md (commit f1b1380): comando 101, 26991 bytes, horário zero
        p = tur_usb.pacote(101, struct.pack(">I", 26991), 0)
        self.assertEqual(p[:16].hex(), "96cd0b62e7370d33e99363c99eb3a3f5")
        self.assertEqual(hashlib.sha256(p).hexdigest(),
                         "cb2a2880c5fb65945b4fc0eced71a9bfc83c858a8adc58ff9ee602fa3fab8d2c")


class Resposta(unittest.TestCase):
    def test_eco_e_status(self):
        tur_usb.validar_resposta(10, resposta(10, status=0), exigir_ok=False)  # o sync só precisa do eco
        for onde in (1, 8):
            tur_usb.validar_resposta(102, resposta(102, onde=onde), exigir_ok=True)

    def test_respostas_ruins(self):
        for nome, r, exigir in (("sem resposta", b"", False), ("curta", resposta(10, tamanho=64), False),
                                ("outro comando", resposta(14), False), ("sem ok", resposta(10, status=1), True)):
            with self.subTest(nome), self.assertRaises(ErroTurUsb):
                tur_usb.validar_resposta(10, r, exigir_ok=exigir)


class Driver(unittest.TestCase):
    def test_abrir_assume_e_sincroniza_so_isso(self):
        t, d = tela()
        r = bytearray(resposta(10))
        r[8:8 + 15] = b"turzx_0001_0015"
        t.respostas[10] = bytes(r)
        d.abrir()
        self.assertEqual(t.eventos, ["assumir", "escrever"])
        self.assertEqual(abrir_pacote(t.escritas[0])[0], 10)
        self.assertEqual(len(t.escritas[0]), 512)
        self.assertEqual(d.versao, "turzx_0001_0015")
        self.assertTrue(d.aberta)

    def test_imagem_um_envio_comando_101_e_tamanho_em_big_endian(self):
        t, d = tela()
        d.abrir()
        antes = len(t.escritas)
        enviados = d.enviar_imagem(padrao())
        self.assertEqual(len(t.escritas), antes + 1)  # um envio por chamada
        ultimo = t.escritas[-1]
        cab = abrir_pacote(ultimo)
        self.assertEqual(cab[:4].hex(), "65001a6d")
        self.assertEqual(cab[8:12], struct.pack(">I", enviados))
        self.assertEqual(cab[12:500], bytes(488))
        self.assertEqual(len(ultimo), 512 + enviados)
        self.assertEqual((ultimo[512:514], ultimo[-2:]), (b"\xff\xd8", b"\xff\xd9"))

    def test_o_102_nunca_sai_no_envio_de_imagem(self):
        t, d = tela()
        d.abrir()
        for img in (Image.new("RGB", (720, 1280)), padrao(), ruido()):
            d.enviar_imagem(img)
        self.assertEqual([abrir_pacote(e)[0] for e in t.escritas], [10, 101, 101, 101])

    def test_imagem_que_nao_cabe_e_erro_sem_transmitir(self):
        t, d = tela()
        d.abrir()
        with mock.patch.object(tur_usb, "LIMITE_IMAGEM", 100), self.assertRaises(ErroTurUsb):
            d.enviar_imagem(padrao())
        self.assertEqual(len(t.escritas), 1)

    def test_101_aceita_o_eco_com_qualquer_status_e_guarda_a_resposta_crua(self):
        # o status do 101 não é uniforme: o eco confirma o recebimento, não que a imagem apareceu
        for nome, r in (("200 no byte 1", resposta(101)), ("200 no byte 8", resposta(101, onde=8)),
                        ("sem 200", resposta(101, status=0)), ("outro valor", resposta(101, status=7))):
            with self.subTest(nome):
                t, d = tela()
                d.abrir()
                t.respostas[101] = r
                d.enviar_imagem(padrao())
                self.assertEqual(d.ultima_resposta, r[:16])
                self.assertTrue(d.aberta)
                self.assertEqual(len(t.escritas), 2)  # sem repetir

    def test_respostas_inesperadas_ao_101(self):
        casos = (("estouro de tempo", b"", "não respondeu"), ("curta", resposta(101, tamanho=20), "20 de 512"),
                 ("eco do 102", resposta(102), "outro comando"), ("longa", resposta(101, tamanho=1024), "1024 de 512"))
        for nome, r, trecho in casos:
            with self.subTest(nome):
                t, d = tela()
                d.abrir()
                t.respostas[101] = r
                with self.assertRaisesRegex(ErroTurUsb, trecho) as erro:
                    d.enviar_imagem(padrao())
                if r:
                    self.assertIn(r[:16].hex(), str(erro.exception))  # os primeiros bytes crus vão no erro
                self.assertEqual(len(t.escritas), 2)

    def test_um_envio_que_falha_nao_deixa_a_resposta_de_antes(self):
        t, d = tela()
        d.abrir()
        self.assertTrue(d.ultima_resposta)
        t.erro_ao_escrever = OSError(19, "No such device")
        with self.assertRaises(OSError):
            d.enviar_imagem(padrao())
        self.assertEqual(d.ultima_resposta, b"")  # senão o diagnóstico mostraria a resposta do sync como a do 101

    def test_diagnostico_so_em_debug_e_so_quando_o_status_muda(self):
        t, d = tela()
        with self.assertLogs("ombro.usb", "DEBUG") as registrado:
            d.abrir()
            for status in (200, 200, 200, 7, 7):
                t.respostas[101] = resposta(101, status=status)
                d.enviar_imagem(padrao())
        self.assertEqual({r.levelname for r in registrado.records}, {"DEBUG"})
        textos = [r.getMessage() for r in registrado.records]
        self.assertEqual(len(textos), 3)  # o sync, o primeiro 101 e a mudança de status
        self.assertIn(resposta(101, status=7)[:16].hex(), textos[-1])
        self.assertIn("recebimento", textos[-1])

    def test_so_o_tamanho_nativo(self):
        t, d = tela()
        d.abrir()
        with self.assertRaises(ValueError):
            d.enviar_imagem(Image.new("RGB", (480, 320)))
        self.assertEqual(len(t.escritas), 1)  # nada além do sync

    def test_enviar_sem_abrir_e_erro(self):
        t, d = tela()
        with self.assertRaises(ErroTurUsb):
            d.enviar_imagem(Image.new("RGB", (720, 1280)))
        self.assertEqual(t.escritas, [])

    def test_brilho_nao_comprovado_nao_transmite(self):
        self.assertFalse(tur_usb.BRILHO_COMPROVADO)
        t, d = tela()
        d.abrir()
        self.assertFalse(d.definir_brilho(40))
        self.assertEqual(len(t.escritas), 1)
        self.assertEqual(d.capacidades, {"brightness": False, "rotate": True})

    def test_brilho_quando_comprovado(self):
        t, d = tela(brilho_comprovado=True)
        d.abrir()
        self.assertTrue(d.definir_brilho(40))
        cab = abrir_pacote(t.escritas[-1])
        self.assertEqual((cab[0], cab[8]), (14, 40))
        for ruim in (-1, 101):
            with self.assertRaises(ValueError):
                d.definir_brilho(ruim)

    def test_falhas_viram_erro(self):
        casos = (("escrita incompleta", {"curta": 10}), ("sem resposta", {"respostas": {10: b""}}),
                 ("resposta curta", {"respostas": {10: b"\x0a\xc8"}}),
                 ("eco errado", {"respostas": {10: resposta(14)}}),
                 ("interface ocupada", {"erro_ao_assumir": OSError(16, "Resource busy")}),
                 ("sem o cabo", {"erro_ao_escrever": OSError(19, "No such device")}))
        for nome, atributos in casos:
            with self.subTest(nome):
                t, d = tela()
                for k, v in atributos.items():
                    setattr(t, k, v)
                with self.assertRaises((ErroTurUsb, OSError)):
                    d.abrir()
                self.assertFalse(d.aberta)
                self.assertEqual(t.eventos.count("soltar"), 1)  # o que abriu pela metade é liberado

    def test_drena_respostas_sobrando(self):
        t, d = tela()
        original = t.escrever

        def escrever(dados, timeout_ms):
            n = original(dados, timeout_ms)
            t.fila.extend([bytes(512)] * 3)
            return n

        t.escrever = escrever
        d.abrir()
        self.assertEqual(t.fila, [])

    def test_o_dreno_tem_fim(self):
        t, d = tela()
        lidas = []
        t.ler = lambda n, ms: lidas.append(ms) or resposta(10)  # uma tela que não para de responder
        d.abrir()
        self.assertEqual(len(lidas), 1 + tur_usb.DRENO_MAX)

    def test_fechar_e_idempotente_e_nao_transmite(self):
        t, d = tela()
        d.abrir()
        t.erro_ao_soltar = OSError("já foi")
        d.fechar()
        d.fechar()
        self.assertEqual(t.eventos, ["assumir", "escrever", "soltar"])
        self.assertFalse(d.aberta)

    def test_fechar_sem_ter_aberto_nao_toca_no_transporte(self):
        t, d = tela()
        d.fechar()
        self.assertEqual(t.eventos, [])


class Ponto:
    def __init__(self, endereco, atributos=2, tamanho=512):
        self.bEndpointAddress, self.bmAttributes, self.wMaxPacketSize = endereco, atributos, tamanho


class Interface(list):
    def __init__(self, pontos, numero=0, classe=0xFF):
        super().__init__(pontos)
        self.bInterfaceNumber, self.bAlternateSetting, self.bInterfaceClass = numero, 0, classe


class Dispositivo(list):
    def __init__(self, *interfaces, vid=0x1CBE, pid=0x0050):
        super().__init__([list(interfaces)])
        self.idVendor, self.idProduct, self.bus, self.address = vid, pid, 1, 5


def bom():
    return Dispositivo(Interface([Ponto(0x01), Ponto(0x81)]))


class Descritores(unittest.TestCase):
    def test_identidade_esperada(self):
        self.assertIsNone(tur_usb.problema_nos_descritores(bom()))

    def test_o_que_nao_confere(self):
        casos = (("outro produto", Dispositivo(Interface([Ponto(1), Ponto(0x81)]), pid=0x0088)),
                 ("outra interface", Dispositivo(Interface([Ponto(1), Ponto(0x81)], numero=1))),
                 ("não é do fabricante", Dispositivo(Interface([Ponto(1), Ponto(0x81)], classe=0x03))),
                 ("sem a entrada", Dispositivo(Interface([Ponto(1)]))),
                 ("endpoints trocados", Dispositivo(Interface([Ponto(0x02), Ponto(0x82)]))),
                 ("interrupção, não bulk", Dispositivo(Interface([Ponto(1, atributos=3), Ponto(0x81, atributos=3)]))),
                 ("sem interfaces", Dispositivo()))
        for nome, dev in casos:
            with self.subTest(nome):
                self.assertTrue(tur_usb.problema_nos_descritores(dev))


class SemUsbNosTestes(unittest.TestCase):
    def test_a_trava_esta_ligada(self):
        self.assertEqual(os.environ.get("OMBRO_SEM_USB"), "1")
        with mock.patch("usb_direto._backend", side_effect=AssertionError("tocou o USB")):
            self.assertEqual(tur_usb.procurar(), [])

    def test_o_transporte_real_se_recusa(self):
        with self.assertRaises(ErroTurUsb):
            tur_usb.TransporteUsb(object())


if __name__ == "__main__":
    unittest.main()
