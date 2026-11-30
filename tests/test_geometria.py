"""Os quatro layouts desenhados na resolução de cada tela: 480x320 como sempre, e nativos em 1280x720 e 720x1280.

Nada de imagens guardadas (outra versão do FreeType muda pixels): os testes conferem tamanho, nitidez contra um
aumento do quadro pequeno, o uso do espaço a mais, textos dentro da tela e sem se sobrepor, e que cores, avatares,
pacotes, estados e agentes chegam ao quadro grande. Os pixels de 480x320 são conferidos à parte, na mesma máquina
(scripts/quadros_referencia.py).
"""
import contextlib
import unittest
from unittest import mock

from PIL import Image, ImageChops, ImageDraw, ImageStat

import avatares
import layout_minimal_v2 as v2
import mascote as masc
from apresentacao import quadro_agente, visao_agente
from core.models import Activity, AgentSession, Attention
from geometria import PADRAO, Geometria
from layout_minimal_v2 import desenhar_minimal, reiniciar_niveis
from layout_multiagente import desenhar_multiagente
from layout_ombro import desenhar_ombro
from render import desenhar
from tests.test_layouts import AGORA, extremos, mascote, uso
from tests.test_multiagente import resumo_demo

GRANDE = Geometria(1280, 720)
EM_PE = Geometria(720, 1280)
PROVIDERS = ("claude", "codex", "cursor", "opencode")


def hardware():
    from coletores.hardware import Hardware

    return Hardware(cpu_pct=37.0, nucleos=[("E", 52.0), ("P", 26.0)], gpu_pct=14.0, ram_usada=14 * 1024**3,
                    ram_total=24 * 1024**3, disco_pct=63, disco_livre=342 * 1024**3, temp_cpu=51.0, temp_gpu=44.0,
                    watts_soc=8.2, hist_cpu=[30.0] * 60, hist_gpu=[10.0] * 60, macmon=True)


def visao(pid):
    s = (AgentSession(pid, "a", project="um-projeto-com-nome-comprido-demais", activity=Activity.WORKING,
                      attention=Attention.NONE, status_since=AGORA, updated_at=AGORA),
         AgentSession(pid, "b", project="outro", activity=Activity.IDLE, attention=Attention.WAITING_USER,
                      status_since=AGORA, updated_at=AGORA))
    return quadro_agente(visao_agente(pid, pid.title(), True, None, s), AGORA)


def quadros(g, m=None, h=None, u=None):
    """(nome, imagem) dos quatro layouts na geometria `g` (em pé, só o clássico tem desenho)."""
    h, u = h or hardware(), u or uso(trabalhando=2, esperando=1, espera_projeto="projeto", espera_desde=AGORA)
    m = m or mascote("trabalhando")
    reiniciar_niveis()
    if g.altura > g.largura:
        yield "classico", desenhar(h, u, AGORA, paisagem_=False, geometria=g)
        for pid in PROVIDERS:
            yield f"classico-{pid}", desenhar(h, u, AGORA, paisagem_=False, visao=visao(pid), geometria=g)
        return
    yield "auto", desenhar_ombro(h, u, m, AGORA, 11.0, usar_cache=False, geometria=g)
    yield "minimal", desenhar_minimal(h, u, m, AGORA, 11.0, usar_cache=False, geometria=g)
    yield "classico", desenhar(h, u, AGORA, paisagem_=True, geometria=g)
    for vista, foco in (("overview", None), ("focus", "claude"), ("focus", "codex"), ("attention", None)):
        yield f"multi-{vista}-{foco}", desenhar_multiagente(h, resumo_demo(True), m, AGORA, 11.0, vista, foco,
                                                            usar_cache=False, geometria=g)
    for pid in PROVIDERS:
        yield f"auto-{pid}", desenhar_ombro(h, u, m, AGORA, 11.0, usar_cache=False, visao=visao(pid), geometria=g)
        yield f"minimal-{pid}", desenhar_minimal(h, u, m, AGORA, 11.0, usar_cache=False, visao=visao(pid), geometria=g)
        yield f"classico-{pid}", desenhar(h, u, AGORA, paisagem_=True, visao=visao(pid), geometria=g)


@contextlib.contextmanager
def textos_desenhados():
    """As caixas de todo texto escrito: [(imagem, caixa, texto)]."""
    original, caixas = ImageDraw.ImageDraw.text, []

    def text(self, xy, s, *a, **kw):
        if str(s).strip():
            caixas.append((self.im.size, self.textbbox(xy, s, font=kw.get("font"), anchor=kw.get("anchor")), str(s)))
        return original(self, xy, s, *a, **kw)

    with mock.patch.object(ImageDraw.ImageDraw, "text", text):
        yield caixas


def nitidez(img):
    """A média do salto entre pixels vizinhos na horizontal: um aumento de imagem a derruba."""
    cinza = img.convert("L")
    d = ImageChops.difference(cinza.crop((1, 0, img.width, img.height)), cinza.crop((0, 0, img.width - 1, img.height)))
    h = d.histogram()
    fortes = sum(h[60:])
    return fortes / max(1, sum(h[8:]))


class Medidas(unittest.TestCase):
    def test_escala_e_espaco_a_mais(self):
        self.assertEqual((PADRAO.k, PADRAO.extra_x, PADRAO.extra_y), (1, 0, 0))
        self.assertEqual((GRANDE.k, GRANDE.extra_x, GRANDE.extra_y), (2.25, 88, 0))
        self.assertEqual((EM_PE.k, EM_PE.extra_x, EM_PE.extra_y), (2.25, 0, 88))
        self.assertEqual((Geometria(320, 480).k, Geometria(320, 480).extra_y), (1, 0))


class Resolucoes(unittest.TestCase):
    def test_tamanho_exato_e_deterministico(self):
        for g in (PADRAO, GRANDE, EM_PE, Geometria(320, 480)):
            primeira = dict(quadros(g))
            segunda = dict(quadros(g))
            for nome, img in primeira.items():
                with self.subTest(g=g, quadro=nome):
                    self.assertEqual((img.size, img.mode), ((g.largura, g.altura), "RGB"))
                    self.assertEqual(img.tobytes(), segunda[nome].tobytes())

    def test_sem_a_geometria_o_quadro_e_o_de_sempre(self):
        m = mascote("trabalhando")
        a = desenhar_ombro(hardware(), uso(), m, AGORA, 11.0, usar_cache=False)
        b = desenhar_ombro(hardware(), uso(), m, AGORA, 11.0, usar_cache=False, geometria=PADRAO)
        self.assertEqual((a.size, a.tobytes()), ((480, 320), b.tobytes()))

    def test_nao_e_um_aumento_do_quadro_pequeno(self):
        pequenos = dict(quadros(PADRAO))
        for nome, img in quadros(GRANDE):
            with self.subTest(nome):
                aumentado = pequenos[nome].resize(img.size, Image.LANCZOS)
                self.assertGreater(ImageStat.Stat(ImageChops.difference(img, aumentado).convert("L")).mean[0], 2)
                self.assertGreater(nitidez(img), nitidez(aumentado))

    def test_o_espaco_a_mais_e_usado_sem_faixas_vazias(self):
        for g in (GRANDE, EM_PE):
            for nome, img in quadros(g):
                with self.subTest(g=g, quadro=nome):
                    fundo = img.getpixel((1, 1))
                    x0, y0, x1, y1 = ImageChops.difference(img, Image.new("RGB", img.size, fundo)).getbbox()
                    margem = 24 * g.k
                    self.assertLess(x0, margem)
                    self.assertGreater(x1, g.largura - margem)  # nada de moldura à direita
                    self.assertGreater(y1, g.altura - margem - 8 * g.k)
                    self.assertGreaterEqual(x0, 2)  # e nada encostado ou cortado na borda
                    self.assertLessEqual(x1, g.largura - 2)

    def test_textos_dentro_da_tela(self):
        h, u = extremos()
        # o Automático não corta o nome do projeto de quem espera (já era assim em 480x320, com nomes enormes)
        u.espera_projeto = "um-projeto-de-nome-comprido"
        for g in (PADRAO, GRANDE, EM_PE):
            for dados in ((None, None), (h, u)):
                with textos_desenhados() as caixas:
                    list(quadros(g, h=dados[0], u=dados[1]))
                self.assertTrue(caixas)
                fora = [(s, c) for (w, alt), c, s in caixas if c[0] < 0 or c[1] < 0 or c[2] > w + 1 or c[3] > alt + 1]
                self.assertEqual(fora, [], g)

    def test_textos_sem_sobreposicao_no_grande(self):
        # o layout Automático escreve letra a letra numa grade; os outros, palavra inteira: duas não podem se cruzar
        h = hardware()
        casos = {
            "minimal": lambda g: desenhar_minimal(h, uso(trabalhando=1), mascote("trabalhando"), AGORA, 11.0,
                                                  usar_cache=False, geometria=g),
            "classico": lambda g: desenhar(h, uso(trabalhando=1), AGORA, paisagem_=g.largura > g.altura, geometria=g),
        }
        for vista, foco in (("overview", None), ("focus", "claude"), ("focus", "codex"), ("attention", None)):
            casos[f"multi-{vista}-{foco}"] = lambda g, v=vista, f=foco: desenhar_multiagente(
                h, resumo_demo(True), mascote("esperando"), AGORA, 11.0, v, f, usar_cache=False, geometria=g)
        for g in (GRANDE, EM_PE):
            for nome, desenho in casos.items():
                if g is EM_PE and nome != "classico":
                    continue
                reiniciar_niveis()
                with textos_desenhados() as caixas, mock.patch.object(masc.Mascote, "camada",
                                                                      lambda *a, **k: Image.new("RGBA", (2, 2))):
                    desenho(g)
                tela = [(c, s) for tamanho, c, s in caixas]
                cruzam = [(s, t) for i, (a, s) in enumerate(tela) for b, t in tela[i + 1:]
                          if min(a[2], b[2]) - max(a[0], b[0]) > 2 and min(a[3], b[3]) - max(a[1], b[1]) > 2]
                with self.subTest(g=g, quadro=nome):
                    self.assertEqual(cruzam, [])


class MascoteGrande(unittest.TestCase):
    def test_a_camada_e_desenhada_no_tamanho_pedido(self):
        m = mascote("trabalhando")
        self.assertEqual(m.camada(1.0).size, (masc.COL_W * 2, masc.COL_H * 2))
        grande = m.camada(1.0, escala=2.25)
        self.assertEqual(grande.size, (702, 764))
        aumentada = m.camada(1.0).resize(grande.size, Image.LANCZOS)
        self.assertIsNotNone(ImageChops.difference(grande, aumentada).getbbox())
        self.assertEqual(m.camada(1.0).size, (312, 340))  # o estilo de sempre volta

    def test_doze_avatares_dois_pacotes_todos_os_estados(self):
        ids = avatares.catalogo().ids()
        self.assertEqual(len(ids), 12)
        for aid in ids:
            av = avatares.escolher(aid, "claude")
            for pacote in masc.PACOTES:
                for estado in masc.ESTADOS:
                    m = masc.Mascote()
                    m.usar_pacote(pacote, 0.0, ja=True)
                    m.estado, m.inicio, m.anterior = estado, 0.0, None
                    m.usar(av, (61, 122, 79), 0.0, ja=True)
                    pequena, grande = m.camada(1.3), m.camada(1.3, escala=2.25)
                    with self.subTest(aid=aid, pacote=pacote, estado=estado):
                        # a mesma figura, 2,25 vezes maior (com a folga do arredondamento das bordas)
                        for a, b in zip(pequena.getbbox(), grande.getbbox()):
                            self.assertAlmostEqual(a * 2.25, b, delta=8)

    def test_cor_personalizada_e_ciclo_no_quadro_grande(self):
        cor = (10, 200, 250)
        av = avatares.escolher("broto", "claude") if "broto" in avatares.catalogo().ids() else None
        m = mascote("ocioso")
        if av:
            m.usar(av, None, 0.0, ja=True)
        m.definir_entradas({m.forma.avatar: ("fixa", cor)})
        reiniciar_niveis()
        img = desenhar_minimal(hardware(), uso(), m, AGORA, 11.0, usar_cache=False, geometria=GRANDE)
        self.assertGreater(dict((c, n) for n, c in img.getcolors(1 << 20)).get(cor, 0), 3000)
        m.definir_entradas({m.forma.avatar: ("rgb",)})
        a = desenhar_ombro(hardware(), uso(), m, AGORA, 3.0, usar_cache=False, geometria=GRANDE)
        b = desenhar_ombro(hardware(), uso(), m, AGORA, 7.0, usar_cache=False, geometria=GRANDE)
        self.assertNotEqual(a.tobytes(), b.tobytes())


class Cache(unittest.TestCase):
    def test_o_cache_nao_mistura_resolucoes(self):
        m = mascote()
        for desenho in (lambda g: desenhar_ombro(hardware(), uso(), m, AGORA, 1.0, geometria=g),
                        lambda g: desenhar_minimal(hardware(), uso(), m, AGORA, 1.0, geometria=g),
                        lambda g: desenhar_multiagente(hardware(), resumo_demo(True), m, AGORA, 1.0, geometria=g)):
            reiniciar_niveis()
            self.assertEqual([desenho(g).size for g in (PADRAO, GRANDE, PADRAO, GRANDE)],
                             [(480, 320), (1280, 720), (480, 320), (1280, 720)])
        self.assertEqual(v2.LARGURA, 480)


if __name__ == "__main__":
    unittest.main()
