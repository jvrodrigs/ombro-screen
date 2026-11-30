"""Desenha a tela com Pillow: retrato (320x480) ou paisagem (480x320).

Tudo é desenhado em 2x e reduzido no final, para os arcos e textos ficarem lisos.
"""
from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from PIL import __version__ as PILLOW

from coletores.claude import Janela, UsoClaude
from coletores.hardware import Hardware
from geometria import Geometria

LARGURA, ALTURA = 320, 480
S = 2  # fator de supersampling

# ---------- paleta ----------
FUNDO = (18, 17, 16)
PAINEL = (28, 26, 24)
TRILHO = (44, 41, 38)
TEXTO = (237, 232, 225)
APAGADO = (140, 133, 124)
FRACO = (92, 87, 81)
CORAL = (224, 122, 87)
AZUL = (111, 168, 220)
VERDE = (127, 183, 126)
AMBAR = (232, 176, 75)
VERMELHO = (229, 96, 79)

PASTA_FONTES = Path(__file__).parent / "fontes"
_cache_fontes: dict[tuple[str, float], ImageFont.FreeTypeFont] = {}
_FRACIONARIA = tuple(int(x) for x in PILLOW.split(".")[:2]) >= (10, 1)  # antes disso, só tamanhos inteiros


def fonte(peso: str, tam: int, s: float = S) -> ImageFont.FreeTypeFont:
    """A fonte de `tam` unidades numa tela desenhada com `s` pixels por unidade. Um tamanho fracionário é mantido (o
    FreeType aceita): arredondado, o passo das letras não bateria com a grade e as barras em blocos ficariam com frestas."""
    px = tam * s
    if px == int(px) or not _FRACIONARIA:
        px = int(round(px))
    chave = (peso, px)
    if chave not in _cache_fontes:
        arq = PASTA_FONTES / f"JetBrainsMono-{peso}.ttf"
        try:
            _cache_fontes[chave] = ImageFont.truetype(str(arq), px)
        except OSError:  # fonte ausente: usa a padrão do Pillow
            _cache_fontes[chave] = ImageFont.load_default(px)
    return _cache_fontes[chave]


def misturar(a, b, t: float):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def cor_carga(pct: float, base):
    """A cor `base` no uso normal; âmbar e vermelho perto do limite."""
    if pct >= 90:
        return VERMELHO
    if pct >= 75:
        return AMBAR
    return base


def cor_uso(pct: float):
    return cor_carga(pct, CORAL)


# ---------- formatação (pt-BR) ----------
def br(n: float, casas: int = 1) -> str:
    return f"{n:.{casas}f}".replace(".", ",")


def total_de_tokens(u: UsoClaude) -> int | None:
    """Os tokens de hoje, ou None quando não há o dado e algo está sem confirmar (ver UsoClaude.sem_tokens)."""
    return None if u.sem_tokens else u.tokens_entrada + u.tokens_saida


def tokens_de_saida(u: UsoClaude) -> int | None:
    return None if u.sem_tokens else u.tokens_saida


def tokens(n: int | None) -> str:
    if n is None:
        return "—"
    if n >= 1_000_000_000:
        return br(n / 1e9) + "B"
    if n >= 1_000_000:
        return br(n / 1e6) + "M"
    if n >= 1_000:
        return f"{n / 1e3:.0f}k"
    return str(n)


def gb(b: int, casas: int = 1) -> str:
    return br(b / 1024**3, casas)


def taxa(bps: float) -> str:
    if bps >= 1024**2:
        return br(bps / 1024**2) + " MB/s"
    return f"{bps / 1024:.0f} kB/s"


DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def quando_reseta(j: Janela | None, agora: datetime) -> str:
    if not j or not j.reseta_em:
        return ""
    falta = j.reseta_em - agora
    seg = int(falta.total_seconds())
    if seg < 0:
        return "reiniciando"
    h, m = seg // 3600, (seg % 3600) // 60
    if h < 24:
        return f"reseta em {h}h{m:02d}" if h else f"reseta em {m} min"
    return f"reseta {DIAS[j.reseta_em.weekday()]} {j.reseta_em:%H:%M}"


# ---------- primitivas (coordenadas em pixels da tela; multiplicadas por S aqui) ----------
class Tela:
    def __init__(self, largura: int = LARGURA, altura: int = ALTURA, img: Image.Image | None = None,
                 geometria: Geometria | None = None, escala: float = 1):
        """`img`: desenhar por cima de uma imagem já pronta, em vez de começar do fundo liso.

        Sem `geometria`, a tela tem `largura` x `altura` unidades de `escala` pixels cada; com ela, o tamanho e a
        escala saem dela (as unidades incluem a largura ou a altura a mais). `s` são os pixels por unidade na imagem
        em que se desenha, que tem o dobro do tamanho final."""
        if geometria is not None:
            escala = geometria.k
            largura, altura = geometria.base[0] + geometria.extra_x, geometria.base[1] + geometria.extra_y
            self.pixels = (geometria.largura, geometria.altura)
        else:
            self.pixels = (round(largura * escala), round(altura * escala))
        self.w, self.h, self.escala = largura, altura, escala
        self.s = S if escala == 1 else S * escala
        self.img = img if img is not None else Image.new("RGB", (self.pixels[0] * S, self.pixels[1] * S), FUNDO)
        self.d = ImageDraw.Draw(self.img)

    def texto(self, x, y, s, peso="Regular", tam=12, cor=TEXTO, ancora="la"):
        self.d.text((x * self.s, y * self.s), s, font=fonte(peso, tam, self.s), fill=cor, anchor=ancora)

    def largura(self, s, peso="Regular", tam=12) -> float:
        return self.d.textlength(s, font=fonte(peso, tam, self.s)) / self.s

    def ret(self, x0, y0, x1, y1, cor, raio=0):
        s = self.s
        self.d.rounded_rectangle((x0 * s, y0 * s, x1 * s, y1 * s), radius=raio * s, fill=cor)

    def linha(self, x0, y0, x1, y1, cor, esp=1):
        s = self.s
        self.d.line((x0 * s, y0 * s, x1 * s, y1 * s), fill=cor, width=round(esp * s))

    def barra(self, x, y, w, h, pct, cor, trilho=TRILHO):
        self.ret(x, y, x + w, y + h, trilho, raio=h / 2)
        if pct > 0:
            self.ret(x, y, x + max(h, w * min(pct, 100) / 100), y + h, cor, raio=h / 2)

    def anel(self, cx, cy, r, esp, pct, cor):
        s = self.s
        caixa = ((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s)
        self.d.arc(caixa, 0, 360, fill=TRILHO, width=round(esp * s))
        if pct > 0:
            fim = -90 + 360 * min(pct, 100) / 100
            self.d.arc(caixa, -90, fim, fill=cor, width=round(esp * s))
            for ang in (-90, fim):  # pontas arredondadas
                a = math.radians(ang)
                px = cx + (r - esp / 2) * math.cos(a)
                py = cy + (r - esp / 2) * math.sin(a)
                rr = esp / 2
                self.d.ellipse(((px - rr) * s, (py - rr) * s, (px + rr) * s, (py + rr) * s), fill=cor)

    def grafico(self, x, y, w, h, valores, cor):
        """Gráfico de área dos últimos 60 s (0–100%)."""
        self.ret(x, y, x + w, y + h, PAINEL, raio=4)
        for frac in (0.5,):  # linha-guia em 50%
            gy = y + h * frac
            self.linha(x + 4, gy, x + w - 4, gy, TRILHO)
        if len(valores) < 2:
            return
        n = 60
        passo = (w - 8) / (n - 1)
        vs = valores[-n:]
        x0 = x + 4 + passo * (n - len(vs))
        s = self.s
        pts = [((x0 + i * passo) * s, (y + h - 3 - (h - 6) * min(v, 100) / 100) * s) for i, v in enumerate(vs)]
        area = pts + [(pts[-1][0], (y + h - 3) * s), (pts[0][0], (y + h - 3) * s)]
        self.d.polygon(area, fill=misturar(PAINEL, cor, 0.22))
        self.d.line(pts, fill=cor, width=int(1.5 * s), joint="curve")

    def caber(self, s, peso="Bold", max_w=100, tamanhos=(12, 10, 9)) -> int:
        """Maior tamanho de fonte em que o texto cabe na largura."""
        for tam in tamanhos:
            if self.largura(s, peso, tam) <= max_w:
                return tam
        return tamanhos[-1]

    def final(self) -> Image.Image:
        return self.img.resize(self.pixels, Image.LANCZOS)


# ---------- seções ----------
def cabecalho(t: Tela, u: UsoClaude, agora: datetime):
    t.texto(16, 12, "CLAUDE", "Bold", 13, CORAL)
    t.texto(16 + t.largura("CLAUDE ", "Bold", 13), 12, "· uso", "Regular", 13, APAGADO)
    t.texto(t.w - 16, 12, f"{agora:%H:%M}", "Bold", 13, TEXTO, ancora="ra")


def bloco_uso(t: Tela, u: UsoClaude, agora: datetime):
    e = t.h - ALTURA  # a altura a mais de uma tela mais comprida
    y_anel = 90 + e // 8
    for cx, rotulo, j in ((84, "SESSÃO 5H", u.cinco_horas), (236, "SEMANA", u.semana)):
        anel_uso(t, cx, y_anel, 46, 8, j, 28, base_num=y_anel + 10)
        t.texto(cx, y_anel + 62, rotulo, "Bold", 10, APAGADO, ancora="mm")
        t.texto(cx, y_anel + 76, quando_reseta(j, agora), "Regular", 10, FRACO, ancora="mm")

    aviso = aviso_uso(u, agora)
    if aviso:
        t.texto(LARGURA / 2, 182 + e // 5, aviso, "Regular", 9, AMBAR, ancora="mm")

    # cartão "hoje"
    y0 = 192 + e // 4
    t.ret(12, y0, LARGURA - 12, y0 + 42 + e // 10, PAINEL, raio=8)
    sess, cor_sess = texto_sessoes(u, agora)
    colunas = [
        ("TOKENS HOJE", tokens(total_de_tokens(u)), TEXTO),
        ("SAÍDA", tokens(tokens_de_saida(u)), TEXTO),
        ("SESSÕES", sess, cor_sess),
    ]
    for x, (rot, val, cor) in zip((24, 124, 192), colunas):
        t.texto(x, y0 + 8 + e // 20, rot, "Bold", 8, FRACO)
        t.texto(x, y0 + 21 + e // 20, val, "Bold", 13 if t.largura(val, "Bold", 13) < 112 else 11, cor)


def bloco_hardware(t: Tela, h: Hardware):
    e = t.h - ALTURA
    y = 246 + e * 2 // 5
    alto = e * 9 // 50  # a mais em cada gráfico
    t.texto(16, y, "HARDWARE", "Bold", 10, APAGADO)
    t.linha(16 + t.largura("HARDWARE ", "Bold", 10) + 2, y + 7, LARGURA - 16, y + 7, TRILHO)

    def linha_carga(y, rotulo, pct, detalhe, hist, base):
        cor = cor_carga(pct, base) if pct is not None else FRACO
        t.texto(16, y, rotulo, "Bold", 10, APAGADO)
        valor = f"{pct:.0f}%" if pct is not None else "—"
        t.texto(16, y + 13, valor, "Bold", 22, TEXTO)
        if detalhe:
            t.texto(16, y + 38, detalhe, "Regular", 9, FRACO)
        t.grafico(112, y, LARGURA - 112 - 12, 46 + alto, hist, cor if pct is not None else FRACO)

    nucleos = "  ".join(f"{rot} {v:.0f}" for rot, v in h.nucleos)
    linha_carga(y + 16, "CPU", h.cpu_pct, nucleos, h.hist_cpu, CORAL)
    linha_carga(y + 68 + alto, "GPU", h.gpu_pct, "" if h.macmon else "sem macmon", h.hist_gpu, AZUL)

    # RAM
    yr = y + 122 + 2 * alto
    pct_ram = 100 * h.ram_usada / h.ram_total if h.ram_total else 0
    t.texto(16, yr, "RAM", "Bold", 10, APAGADO)
    t.texto(LARGURA - 16, yr, f"{gb(h.ram_usada)} / {gb(h.ram_total, 0)} GB", "Medium", 10, TEXTO, ancora="ra")
    t.barra(16, yr + 15, LARGURA - 32, 6, pct_ram, cor_carga(pct_ram, VERDE))

    # mosaico 2x2
    yt = yr + 30
    w, hh, gap = (LARGURA - 24 - 8) / 2, 34 + e // 10, 6
    for i, (rot, val) in enumerate(mosaico(h, sufixo_disco=" uso")):
        x = 12 + (i % 2) * (w + 8)
        yy = yt + (i // 2) * (hh + gap)
        t.ret(x, yy, x + w, yy + hh, PAINEL, raio=6)
        t.texto(x + 8, yy + 6 + e // 20, rot, "Bold", 8, FRACO)
        tam = 12 if t.largura(val, "Bold", 12) < w - 14 else 10
        t.texto(x + 8, yy + 17 + e // 20, val, "Bold", tam, TEXTO)


# ---------- partes reaproveitadas pelas duas orientações ----------
def anel_uso(t: Tela, cx, cy, r, esp, j: Janela | None, tam_num: int, base_num: float | None = None):
    """Anel de uso com o número no meio; `base_num` fixa a linha de base do número."""
    if j:
        t.anel(cx, cy, r, esp, j.pct, cor_uso(j.pct))
        num = f"{j.pct:.0f}"
        tam_p = max(9, tam_num * 3 // 7)
        wn, wp = t.largura(num, "Bold", tam_num), t.largura("%", "Medium", tam_p)
        x = cx - (wn + wp + 1) / 2
        base = base_num if base_num is not None else cy + tam_num * 0.36
        t.texto(x, base, num, "Bold", tam_num, TEXTO, ancora="ls")
        t.texto(x + wn + 1, base, "%", "Medium", tam_p, APAGADO, ancora="ls")
    else:
        t.anel(cx, cy, r, esp, 0, FRACO)
        t.texto(cx, cy, "—", "Bold", tam_num - 4, FRACO, ancora="mm")


def aviso_uso(u: UsoClaude, agora: datetime) -> str:
    if not u.configurado:
        return "sem dados de uso: veja o README"
    if u.desatualizado and u.coletado_em:
        mins = int((agora - u.coletado_em).total_seconds() // 60)
        return f"números de {mins} min atrás" if mins < 120 else f"números de {mins // 60} h atrás"
    if getattr(u, "expiradas", None):  # a janela reiniciou e ainda não chegou número novo (nunca vira 0% sozinho)
        return "limite reiniciou: sem número novo"
    return ""


def texto_sessoes(u: UsoClaude, agora: datetime):
    if u.esperando and agora.second % 2 == 0:  # pisca quando alguém precisa de você
        return f"{u.esperando} espera você", AMBAR
    if u.condicao == "sem_sessoes":  # o que falta confirmar (ver UsoClaude.condicao)
        return "sem sessões", APAGADO
    if u.condicao == "indisponivel":
        return "coleta falhou", AMBAR
    if u.condicao == "desconhecido":
        if u.sem_noticias >= u.sessoes:
            return f"{u.sem_noticias} sem notícias", APAGADO
        return f"{u.sessoes} · {u.sem_noticias} s/ notícia", APAGADO
    return f"{u.sessoes}" + (f" · {u.trabalhando} ativ." if u.trabalhando else ""), TEXTO


def mosaico(h: Hardware, sufixo_disco: str = ""):
    temp = "—"
    if h.temp_cpu is not None:
        temp = f"{h.temp_cpu:.0f}°"
        if h.temp_gpu is not None:
            temp += f" / {h.temp_gpu:.0f}°"
    return [
        ("TEMP CPU/GPU", temp),
        ("CHIP", f"{br(h.watts_soc)} W" if h.watts_soc is not None else "—"),
        ("REDE ↓ / ↑", f"{taxa(h.rede_down)} / {taxa(h.rede_up)}"),
        ("DISCO LIVRE", f"{gb(h.disco_livre, 0)} GB · {h.disco_pct:.0f}%{sufixo_disco}"),
    ]


# ---------- paisagem (480x320): uso à esquerda, hardware à direita ----------
def paisagem(t: Tela, h: Hardware, u: UsoClaude, agora: datetime, visao=None):
    div = 206 + (t.w - ALTURA) // 2  # divisória entre as colunas
    if visao is None:
        cabecalho(t, u, agora)
        t.linha(div, 36, div, t.h - 14, TRILHO)
        _coluna_claude(t, u, agora, div)
    else:
        _cabecalho_agente(t, visao, agora)
        t.linha(div, 36, div, t.h - 14, TRILHO)
        _coluna_agente(t, visao, 16, div - 14, 44)
    _coluna_hardware(t, h, div)


def _coluna_claude(t: Tela, u: UsoClaude, agora: datetime, div: float):
    # --- coluna Claude ---
    d = div - 206  # a largura a mais desta coluna
    for cx, rotulo, j in ((58 + d // 4, "SESSÃO 5H", u.cinco_horas), (150 + 3 * d // 4, "SEMANA", u.semana)):
        anel_uso(t, cx, 86, 40, 7, j, 24)
        t.texto(cx, 142, rotulo, "Bold", 9, APAGADO, ancora="mm")
        t.texto(cx, 155, quando_reseta(j, agora), "Regular", 9, FRACO, ancora="mm")
    aviso = aviso_uso(u, agora)
    if aviso:
        t.texto(104 + d // 2, 171, aviso, "Regular", 8, AMBAR, ancora="mm")

    sess, cor_sess = texto_sessoes(u, agora)
    linhas = [
        ("TOKENS HOJE", tokens(total_de_tokens(u)), TEXTO),
        ("SAÍDA", tokens(tokens_de_saida(u)), TEXTO),
        ("SESSÕES", sess, cor_sess),
    ]
    y0, alt = 182, 36
    t.ret(12, y0, div - 10, y0 + alt * 3, PAINEL, raio=8)
    for i, (rot, val, cor) in enumerate(linhas):
        y = y0 + i * alt
        if i:
            t.linha(22, y, div - 20, y, TRILHO)
        t.texto(22, y + alt / 2, rot, "Bold", 8, FRACO, ancora="lm")
        tam = t.caber(val, max_w=96 + d, tamanhos=(14, 12, 10))
        t.texto(div - 20, y + alt / 2, val, "Bold", tam, cor, ancora="rm")


def _coluna_hardware(t: Tela, h: Hardware, div: float):
    # --- coluna hardware ---
    x0, x1 = div + 12, t.w - 12
    gx = x0 + 74  # início dos gráficos

    def carga(y, rotulo, pct, detalhe, hist, base):
        cor = cor_carga(pct, base) if pct is not None else FRACO
        t.texto(x0, y, rotulo, "Bold", 9, APAGADO)
        t.texto(x0, y + 11, f"{pct:.0f}%" if pct is not None else "—", "Bold", 20, TEXTO)
        if detalhe:
            t.texto(x0, y + 35, detalhe, "Regular", 8, FRACO)
        t.grafico(gx, y, x1 - gx, 44, hist, cor)

    nucleos = "  ".join(f"{rot} {v:.0f}" for rot, v in h.nucleos)
    carga(42, "CPU", h.cpu_pct, nucleos, h.hist_cpu, CORAL)
    carga(94, "GPU", h.gpu_pct, "" if h.macmon else "sem macmon", h.hist_gpu, AZUL)

    yr = 150
    pct_ram = 100 * h.ram_usada / h.ram_total if h.ram_total else 0
    t.texto(x0, yr, "RAM", "Bold", 9, APAGADO)
    t.texto(x1, yr, f"{gb(h.ram_usada)} / {gb(h.ram_total, 0)} GB", "Medium", 9, TEXTO, ancora="ra")
    t.barra(x0, yr + 14, x1 - x0, 6, pct_ram, cor_carga(pct_ram, VERDE))

    yt, alt_t, gap = 182, 50, 8
    w = (x1 - x0 - gap) / 2
    for i, (rot, val) in enumerate(mosaico(h)):
        x = x0 + (i % 2) * (w + gap)
        y = yt + (i // 2) * (alt_t + gap)
        t.ret(x, y, x + w, y + alt_t, PAINEL, raio=6)
        t.texto(x + 8, y + 8, rot, "Bold", 8, FRACO)
        t.texto(x + 8, y + 22, val, "Bold", t.caber(val, max_w=w - 14, tamanhos=(13, 11, 9)), TEXTO)


# ---------- outro agente (apresentacao.FixoAgente): o lugar dos limites do Claude diz a condição dele ----------
TONS = {"erro": VERMELHO, "alerta": AMBAR, "ativo": CORAL, "ok": VERDE, "neutro": APAGADO}


def _cortar(t: Tela, s: str, peso: str, tam: int, largura: float) -> str:
    if t.largura(s, peso, tam) <= largura:
        return s
    while s and t.largura(s + "…", peso, tam) > largura:
        s = s[:-1]
    return s + "…"


def _cabecalho_agente(t: Tela, v, agora: datetime) -> None:
    nome = v.titulo.upper()
    t.texto(16, 12, nome, "Bold", 13, CORAL)
    t.texto(16 + t.largura(nome + " ", "Bold", 13), 12, f"· {v.modo}", "Regular", 13, APAGADO)
    t.texto(t.w - 16, 12, f"{agora:%H:%M}", "Bold", 13, TEXTO, ancora="ra")


def _coluna_agente(t: Tela, v, x0: float, x1: float, y: float) -> None:
    """Condição, mensagem, até três sessões, o rodapé e o cartão de tokens e sessões, entre x0 e x1, a partir de y."""
    w = x1 - x0

    def inteiro(s: str, yy: float, cor) -> None:  # encolhe antes de cortar: na coluna deitada o texto é apertado
        tam = t.caber(s, "Regular", w, tamanhos=(9, 8, 7))
        t.texto(x0, yy, _cortar(t, s, "Regular", tam, w), "Regular", tam, cor)

    t.texto(x0, y, _cortar(t, v.rotulo, "Bold", 17, w), "Bold", 17, TONS[v.tom])
    inteiro(v.mensagem, y + 26, APAGADO)
    for i, (projeto, estado, tom, _) in enumerate(v.linhas):
        yy = y + 46 + 17 * i
        tam = t.caber(estado, "Regular", w * .62, tamanhos=(10, 9, 8))
        resto = w - t.largura(estado, "Regular", tam) - 8  # o estado vai inteiro; o projeto cede
        t.texto(x0, yy, _cortar(t, projeto, "Bold", 10, resto), "Bold", 10, TEXTO)
        t.texto(x1, yy, estado, "Regular", tam, TONS[tom], ancora="ra")
    cor = APAGADO if v.tom_rodape in ("ok", "neutro") else TONS[v.tom_rodape]
    inteiro(v.rodape, y + 104, cor)
    y0, alt = y + 122, 28
    t.ret(x0 - 4, y0, x1 + 4, y0 + alt * 3, PAINEL, raio=8)
    for i, (rot, val) in enumerate((("TOKENS HOJE", v.tokens), ("SAÍDA", v.saida), ("SESSÕES", v.conta))):
        yy = y0 + i * alt
        if i:
            t.linha(x0 + 6, yy, x1 - 6, yy, TRILHO)
        t.texto(x0 + 6, yy + alt / 2, rot, "Bold", 8, FRACO, ancora="lm")
        t.texto(x1 - 6, yy + alt / 2, val, "Bold", 12, TEXTO if val != "—" else FRACO, ancora="rm")


def desenhar(h: Hardware, u: UsoClaude, agora: datetime | None = None, paisagem_: bool = False,
             visao=None, geometria: Geometria | None = None) -> Image.Image:
    """O clássico. `geometria` (da orientação pedida) desenha numa tela de mais pixels; sem ela, 480x320 ou 320x480."""
    agora = agora or datetime.now()
    if geometria is not None and (geometria.largura >= geometria.altura) != paisagem_:
        raise ValueError(f"geometria {geometria.largura}x{geometria.altura} não é da orientação pedida")
    if paisagem_:
        t = Tela(ALTURA, LARGURA, geometria=geometria)  # sem geometria, 480x320
        if visao is None:
            paisagem(t, h, u, agora)
        else:
            paisagem(t, h, u, agora, visao)
    else:
        t = Tela(geometria=geometria)
        if visao is None:
            cabecalho(t, u, agora)
            bloco_uso(t, u, agora)
        else:
            _cabecalho_agente(t, visao, agora)
            _coluna_agente(t, visao, 16, LARGURA - 16, 34 + (t.h - ALTURA) // 5)  # termina antes do hardware
        bloco_hardware(t, h)
    return t.final()
