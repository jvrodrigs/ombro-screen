"""As telas USB atendidas por um só Ombro: escolhe UMA, troca quando o que está plugado muda e reconecta.

A regra, sempre a mesma (também depois de reiniciar):
  1. há um 1cbe:0050 com os descritores esperados -> é ele (a TURZX 5,2", tur_usb.py), mesmo com a 3,5" plugada;
  2. senão, a tela de sempre (saida.TelaUSB: a 3,5" revisão A, ou a revisão configurada);
  3. senão, nenhuma: o Ombro segue coletando e a prévia continua.
Se a escolhida falha ao abrir ou ao receber um quadro, o Ombro diz o erro e continua tentando A MESMA: passar para a
outra só quando ela sai do USB. Assim as telas nunca se alternam sozinhas, e nunca há duas abertas.

Trocar de tela troca só a saída: o monitoramento, as preferências, o histórico e as sessões não são tocados.
A varredura só enumera o USB (descritores); nada é transmitido a uma tela que não foi escolhida.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from PIL import Image

import tur_usb
from logging_config import SoQuandoMuda, logger, sem_casa

log = logger("usb")

REVARRER_S = 3.0  # intervalo entre varreduras (e entre tentativas de reconectar a TURZX 5,2")
ID_REV_A = "1a86:5722"
MODELO_REV_A = 'TURZX 3,5" (revisão A)'
BASE = (480, 320)  # a tela de sempre, deitada
GRANDE = (1280, 720)  # a TURZX 5,2", deitada
CAPACIDADES_LEGADAS = {"brightness": True, "rotate": True}
# quanto girar o quadro (como se vê) para o quadro nativo, em pé: (deitada, girar 180°) -> transformação
PARA_O_NATIVO = {(False, False): None, (False, True): Image.ROTATE_180,
                 (True, False): Image.ROTATE_270, (True, True): Image.ROTATE_90}


class BrilhoNaoSuportado(Exception):
    """A tela escolhida não tem o ajuste de brilho: nada é guardado, aplicado nem transmitido."""

    def __init__(self):
        super().__init__(f"brilho não suportado: o ajuste está indisponível na {tur_usb.MODELO}")


class GerenteDeTelas:
    """Uma saída como a saida.TelaUSB (estado, pronta, mostrar, definir_*, fechar), mais `atualizar` (escolher a tela
    antes de desenhar) e `tamanho_do_quadro` (em que resolução desenhar). Só o laço do Ombro chama os que mudam algo."""

    def __init__(self, brilho: int, paisagem: bool, girar: bool, *, criar_legada, legada_presente, procurar_tur,
                 criar_transporte, problema_tur, relogio=time.monotonic, revisao: str = "A"):
        """`criar_legada(brilho, paisagem, girar)` devolve uma saida.TelaUSB; `legada_presente()` devolve True, False
        ou None (não dá para saber: a própria TelaUSB cuida disso); `procurar_tur()` devolve os 1cbe:0050."""
        self.brilho, self.paisagem, self.girar, self.revisao = brilho, paisagem, girar, revisao
        self._criar_legada, self._legada_presente = criar_legada, legada_presente
        self._procurar_tur, self._criar_transporte, self._problema_tur = procurar_tur, criar_transporte, problema_tur
        self._relogio = relogio
        self._tipo: str | None = None  # "tur", "legada" ou None (nenhuma tela)
        self._tur: tur_usb.TelaTurUsb | None = None
        self._endereco = None  # (barramento, endereço) do aparelho escolhido
        self._legada = None
        self._interromper = None
        self._medir = None
        self._proxima = float("-inf")
        self._ultimo: bytes | None = None  # os pixels do último quadro que a 5,2" aceitou
        self._bytes = 0
        self._fechado = False
        self._rodando = False  # já houve uma varredura: um erro de configuração da tela antiga não derruba mais
        self._avisos = SoQuandoMuda(log)
        self.aviso: str | None = None  # algo plugado que não foi usado, e por quê
        self.conexao, self.ultimo_erro, self.conectada_em = "disconnected", "tela USB não encontrada", None

    # ---------- a escolha ----------
    def _assinatura(self) -> tuple:
        return self._tipo, self._endereco, self.conexao

    def atualizar(self) -> bool:
        """Se é hora, varre o USB, escolhe a tela e (re)conecta. Verdadeiro se a tela ou a ligação mudou."""
        agora = self._relogio()
        if self._fechado or agora < self._proxima:
            return False
        self._proxima = agora + REVARRER_S
        antes = self._assinatura()
        try:
            aparelhos = list(self._procurar_tur())
        except Exception as e:  # noqa: BLE001 - a enumeração falhou: fica como está até a próxima
            self._avisos.registrar("varredura", logging.WARNING, "não consegui varrer o USB (%s)", sem_casa(e))
            return False
        self._avisos.resolver("varredura")
        escolhido, aviso = None, None
        for dev in sorted(aparelhos, key=lambda d: (getattr(d, "bus", 0) or 0, getattr(d, "address", 0) or 0)):
            try:
                problema = tur_usb.problema_nos_descritores(dev)
            except Exception as e:  # noqa: BLE001 - sem ler os descritores, não é uma tela confirmada
                problema = f"não consegui ler os descritores ({sem_casa(e)})"
            if problema is None:
                escolhido = dev
                break
            aviso = f"um aparelho {tur_usb.ID} foi ignorado: {problema}"
        self.aviso = None if escolhido is not None else aviso
        if self.aviso:
            self._avisos.registrar("descritores", logging.WARNING, "%s", self.aviso)
        else:
            self._avisos.resolver("descritores")
        if escolhido is not None:
            self._usar_tur(escolhido)
        else:
            self._usar_legada()
        self._rodando = True
        return self._assinatura() != antes

    def _usar_tur(self, dev) -> None:
        if self._legada is not None:
            self._fechar_legada()
        endereco = (getattr(dev, "bus", None), getattr(dev, "address", None))
        if self._tipo == "tur" and self._tur is not None and self._tur.aberta and endereco == self._endereco:
            return
        self._fechar_tur()
        self._tipo, self._endereco = "tur", endereco
        falta = self._problema_tur()
        if falta:
            self._falhou(OSError(falta))
            return
        try:
            tela = tur_usb.TelaTurUsb(self._criar_transporte(dev))
            tela.medir = self._medir
            tela.abrir()
        except Exception as e:  # noqa: BLE001 - qualquer falha vira nova tentativa na mesma tela
            self._falhou(e)
            return
        self._tur = tela
        self.conexao, self.ultimo_erro, self.conectada_em = "connected", None, time.time()
        self._avisos.resolver("tur", 'TURZX 5,2" conectada')

    def _usar_legada(self) -> None:
        if self._tipo == "tur":
            self._fechar_tur()
            self._tipo, self._endereco = None, None
            self._avisos.resolver("tur")
        if self._legada is not None:
            # ligada, quem decide é o envio; fora do ar e sumida do USB, é solta
            if self._legada.estado().get("connection") != "connected" and self._legada_presente() is False:
                self._fechar_legada()
            else:
                return
        if self._legada_presente() is False:
            self._tipo = None
            self.conexao, self.ultimo_erro, self.conectada_em = "disconnected", "tela USB não encontrada", None
            self._avisos.registrar("nenhuma", logging.WARNING, "tela USB não encontrada; procurando a cada %.0f s",
                                   REVARRER_S)
            return
        self._avisos.resolver("nenhuma")
        try:
            self._legada = self._criar_legada(self.brilho, self.paisagem, self.girar)
        except SystemExit as e:  # falta a biblioteca da porta serial, por exemplo
            if not self._rodando:
                raise  # ao abrir, o Ombro encerra dizendo o que falta, como sempre
            self._tipo = None
            self.conexao, self.ultimo_erro, self.conectada_em = "error", sem_casa(str(e))[:200], None
            self._avisos.registrar("legada", logging.WARNING, "não consegui usar a outra tela (%s)", self.ultimo_erro)
            return
        self._legada.interromper = self._interromper
        self._tipo = "legada"

    def _falhou(self, e: BaseException) -> None:
        self.conexao, self.ultimo_erro, self.conectada_em = "error", sem_casa(str(e) or type(e).__name__)[:200], None
        if self._avisos.registrar("tur", logging.WARNING, 'a TURZX 5,2" falhou (%s); tentando de novo a cada %.0f s',
                                  self.ultimo_erro, REVARRER_S):
            log.debug('detalhes da falha da TURZX 5,2"', exc_info=e)

    def _fechar_tur(self) -> None:
        tela, self._tur, self._ultimo = self._tur, None, None
        if tela is not None:
            tela.fechar()

    def _fechar_legada(self) -> None:
        tela, self._legada = self._legada, None
        if tela is not None:
            self._bytes += getattr(tela, "bytes_enviados", 0)
            tela.fechar()

    # ---------- a saída ----------
    def tamanho_do_quadro(self, paisagem: bool) -> tuple[int, int]:
        """A resolução em que desenhar agora. Sem tela, a de sempre (a prévia continua)."""
        w, h = GRANDE if self._tipo == "tur" else BASE
        return (w, h) if paisagem else (h, w)

    def pronta(self) -> bool:
        if self._tipo == "legada" and self._legada is not None:
            return self._legada.pronta()
        return self._tur is not None and self._tur.aberta

    def mostrar(self, img: Image.Image) -> None:
        if self._fechado or img.size != self.tamanho_do_quadro(self.paisagem):
            return  # um quadro desenhado para a tela de antes: o próximo já sai no tamanho certo
        if self._tipo == "legada" and self._legada is not None:
            self._legada.mostrar(img)
            return
        if self._tur is None or not self._tur.aberta:
            return
        pixels = img.tobytes()
        if pixels == self._ultimo:
            if self._medir:
                self._medir("quadros_iguais")
            return
        giro = PARA_O_NATIVO[(self.paisagem, self.girar)]
        try:
            self._bytes += self._tur.enviar_imagem(img if giro is None else img.transpose(giro))
        except Exception as e:  # noqa: BLE001 - sem o cabo, o libusb levanta de tudo: vira reconexão
            self._fechar_tur()
            self._falhou(e)
            self._proxima = self._relogio() + REVARRER_S
            if self._medir:
                self._medir("erros_envio")
            return
        self._ultimo = pixels
        if self._medir:
            self._medir("quadros_enviados")

    @property
    def bytes_enviados(self) -> int:
        return self._bytes + getattr(self._legada, "bytes_enviados", 0)

    @property
    def interromper(self):
        return self._interromper

    @interromper.setter
    def interromper(self, fn) -> None:
        self._interromper = fn
        if self._legada is not None:
            self._legada.interromper = fn

    @property
    def medir(self):
        """Diagnóstico de tempos (ombro/medicao.py): None, a não ser quando o laço o liga."""
        return self._medir

    @medir.setter
    def medir(self, fn) -> None:
        self._medir = fn
        if self._tur is not None:
            self._tur.medir = fn

    def aceita_brilho(self) -> bool:
        """Falso só com a 5,2" escolhida (ligada ou com erro) sem o controle comprovado."""
        if self._tipo != "tur":
            return True
        tela = self._tur
        return tela.capacidades["brightness"] if tela is not None else tur_usb.BRILHO_COMPROVADO

    def definir_brilho(self, nivel: int) -> bool:
        """Falso: ficou para quando uma tela reconectar. Numa tela sem esse controle, levanta BrilhoNaoSuportado."""
        if not self.aceita_brilho():
            raise BrilhoNaoSuportado()
        self.brilho = nivel
        if self._tipo == "legada" and self._legada is not None:
            return self._legada.definir_brilho(nivel)
        tela = self._tur
        if tela is not None:
            try:
                return tela.definir_brilho(nivel)
            except Exception as e:  # noqa: BLE001
                self._fechar_tur()
                self._falhou(e)
                return False
        return False

    def definir_orientacao(self, paisagem: bool, girar: bool) -> bool:
        self.paisagem, self.girar, self._ultimo = paisagem, girar, None
        if self._tipo == "legada" and self._legada is not None:
            return self._legada.definir_orientacao(paisagem, girar)
        return self._tur is not None and self._tur.aberta

    def estado(self) -> dict:
        """Para o `display.status` do ombrod (lido por outras threads: só referências lidas uma vez)."""
        tipo, legada, tur = self._tipo, self._legada, self._tur
        if tipo == "legada" and legada is not None:
            d = legada.estado()
            rev_a = self.revisao == "A"
            d.update(device=ID_REV_A if rev_a else None, capabilities=dict(CAPACIDADES_LEGADAS), warning=self.aviso,
                     model=MODELO_REV_A if rev_a else f"revisão {self.revisao}")
            return d
        w, h = self.tamanho_do_quadro(self.paisagem)
        eh_tur = tipo == "tur"
        nome = ("reverse_" if self.girar else "") + ("landscape" if self.paisagem else "portrait")
        return {
            "kind": "usb", "connection": self.conexao, "transport": "usb" if eh_tur else None,
            "device": tur_usb.ID if eh_tur else None, "model": tur_usb.MODELO if eh_tur else None,
            "capabilities": ({"brightness": tur.capacidades["brightness"] if tur else tur_usb.BRILHO_COMPROVADO,
                              "rotate": True} if eh_tur else None),
            "width": w, "height": h, "revision": None, "port": None, "brightness": None, "orientation": nome,
            "last_error": self.ultimo_erro, "connected_since": self.conectada_em, "warning": self.aviso,
        }

    def fechar(self) -> None:
        self._fechado = True
        self._fechar_tur()
        self._fechar_legada()
        self.conexao, self.conectada_em = "disconnected", None


def montar(*, brilho: int, paisagem: bool, girar: bool, revisao: str, porta: str, transporte: str,
           lib: Path | None) -> GerenteDeTelas:
    """O gerente de verdade. `transporte` é o já resolvido por saida.escolher_transporte (ou "auto" nos testes)."""
    from saida import TelaUSB

    def legada_presente():
        if tur_usb.usb_bloqueado():
            return False
        if transporte != "usb":
            return None  # a porta serial: a TelaUSB procura e reconecta sozinha, como sempre
        from usb_direto import LcdRevAUsb

        return LcdRevAUsb.auto_detect_com_port()

    def criar_legada(brilho, paisagem, girar):
        return TelaUSB(revisao, porta, brilho, lib, paisagem=paisagem, girar=girar, transporte=transporte)

    return GerenteDeTelas(brilho, paisagem, girar, criar_legada=criar_legada, legada_presente=legada_presente,
                          procurar_tur=tur_usb.procurar, criar_transporte=tur_usb.TransporteUsb,
                          problema_tur=tur_usb.problema, revisao=revisao)
