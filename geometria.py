"""A resolução em que um quadro é desenhado, e o lápis que desenha nela.

Os layouts são escritos em unidades da tela de 480x320 (ou 320x480, em pé). Numa tela maior, cada unidade vale `k`
pixels e as letras, linhas e o mascote são rasterizados nesse tamanho (nada é um quadro pequeno aumentado). Como a
proporção muda (3:2 -> 16:9), sobra espaço no lado comprido (`extra_x` ou `extra_y`, em unidades), que cada layout
usa para alargar colunas, barras e gráficos.
"""
from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageDraw


@dataclass(frozen=True)
class Geometria:
    largura: int = 480  # pixels
    altura: int = 320

    @property
    def base(self) -> tuple[int, int]:
        return (480, 320) if self.largura >= self.altura else (320, 480)

    @property
    def k(self) -> float:
        """Pixels por unidade."""
        bw, bh = self.base
        return min(self.largura / bw, self.altura / bh)

    @property
    def extra_x(self) -> int:
        return int(self.largura / self.k) - self.base[0]

    @property
    def extra_y(self) -> int:
        return int(self.altura / self.k) - self.base[1]


PADRAO = Geometria(480, 320)
PADRAO_EM_PE = Geometria(320, 480)


class Pincel:
    """O pedaço do ImageDraw que o Minimal e o Multiagente usam, em unidades, numa imagem de `k` pixels por unidade.

    Um pixel da tela de 480x320 vira um quadrado de k x k: os retângulos e as linhas mantêm as bordas no lugar."""

    def __init__(self, img: Image.Image, k: float, extra: int):
        self.d, self.k, self.extra = ImageDraw.Draw(img), k, extra

    def _centros(self, xy) -> list:
        """Pontos (pares, ou uma sequência plana) levados ao centro do pixel correspondente."""
        pts = list(xy)
        if pts and not isinstance(pts[0], (tuple, list)):
            pts = list(zip(pts[::2], pts[1::2]))
        k = self.k
        return [((x + .5) * k - .5, (y + .5) * k - .5) for x, y in pts]

    def _caixa(self, xy) -> tuple:
        """Um retângulo (x0, y0, x1, y1) com o x1 e o y1 incluídos, como no ImageDraw."""
        pts = list(xy)
        if len(pts) == 2:
            pts = [*pts[0], *pts[1]]
        x0, y0, x1, y1 = pts
        k = self.k
        return (round(x0 * k), round(y0 * k), max(round(x0 * k), round((x1 + 1) * k) - 1),
                max(round(y0 * k), round((y1 + 1) * k) - 1))

    def _esp(self, largura) -> int:
        return max(1, round(max(largura, 1) * self.k))

    def line(self, xy, fill=None, width=1, joint=None):
        self.d.line(self._centros(xy), fill=fill, width=self._esp(width), joint=joint)

    def rectangle(self, xy, fill=None):
        self.d.rectangle(self._caixa(xy), fill=fill)

    def ellipse(self, xy, fill=None, outline=None, width=1):
        self.d.ellipse(self._caixa(xy), fill=fill, outline=outline, width=self._esp(width))

    def polygon(self, xy, fill=None):
        self.d.polygon(self._centros(xy), fill=fill)


def pincel(img: Image.Image, g: Geometria):
    """Na tela de sempre, o próprio ImageDraw (os mesmos pixels); numa maior, o Pincel."""
    return ImageDraw.Draw(img) if g.k == 1 else Pincel(img, g.k, g.extra_x)


def escala(d) -> tuple[float, int]:
    """(pixels por unidade, largura a mais) de um lápis."""
    return (d.k, d.extra) if isinstance(d, Pincel) else (1, 0)
