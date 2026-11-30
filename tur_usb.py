"""TURZX 5,2" (VID:PID 1cbe:0050): o protocolo "TUR_USB", por transferências bulk, sem porta serial.

Código do próprio Ombro, escrito a partir de FATOS do protocolo (comandos, campos, cifra), sem copiar nem adaptar
código de terceiros. As fontes, o que veio de cada uma e o que continua sem confirmação estão em
docs/protocolo-tur-usb.md, assim como o que foi observado numa tela física e o que falta (o suporte é experimental).
Os testes usam um transporte falso.

Cada comando é um pacote de 512 bytes (um cabeçalho de 500 bytes cifrado em DES-CBC) e, no caso de uma imagem, os
bytes dela em claro no mesmo envio; a tela responde 512 bytes sem cifra. Os comandos usados são três: sincronizar,
mostrar JPEG e brilho (desligado até ser comprovado na tela). O de mostrar PNG existe só para os vetores de teste: numa
tela de 5,2" ele foi confirmado sem que a imagem fosse percebida, e o envio de imagem não o usa. Reiniciar, gravar ajustes ou
arquivos, girar pela tela, modo monitor e firmware não são montados por este módulo.

A resposta a um comando diz que a tela o recebeu; NÃO diz que a imagem foi decodificada nem que apareceu.

A rotação (em pé, deitada, 180°) é feita no computador: a tela recebe sempre um quadro de 720x1280.

Precisa de pyusb, libusb e PyCryptodome.
"""
from __future__ import annotations

import io
import os
import struct
from datetime import datetime
from enum import IntEnum
from time import perf_counter

from PIL import Image

from logging_config import logger

log = logger("usb")

VID, PID = 0x1CBE, 0x0050
ID = f"{VID:04x}:{PID:04x}"
MODELO = 'TURZX 5,2"'
LARGURA_NATIVA, ALTURA_NATIVA = 720, 1280  # tabelado nas fontes; a tela não informa
INTERFACE, CLASSE_DO_FABRICANTE = 0, 0xFF
EP_SAIDA, EP_ENTRADA = 0x01, 0x81
BULK = 2  # bmAttributes & 3

# A cifra do protocolo: DES-CBC, com o IV igual à chave. Não protege nada: é o formato que a tela espera.
CHAVE = b"slv3tuzx"
TAMANHO_CABECALHO, TAMANHO_PACOTE = 500, 512
FIM_DO_PACOTE = b"\xa1\x1a"
MAX_ARGUMENTOS = 488  # do byte 8 ao 495: o último bloco cifrado a tela pode ignorar
OK = 200

TIMEOUT_MS = 2000
DRENO_MS = 100
DRENO_MAX = 5  # respostas sobrando lidas e descartadas depois de cada comando
LIMITE_IMAGEM = 512 * 1024  # o menor dos limites relatados pelas fontes
QUALIDADES_JPEG = (90, 85, 75, 65, 50)  # a primeira que couber no limite
JPEG_420 = 2  # a subamostragem do Pillow para 4:2:0
BYTES_DO_DIAGNOSTICO = 16  # o começo da resposta, como veio: vai no erro e no log de depuração
# O comando de brilho está descrito nas fontes, mas nunca foi comprovado nesta tela: enquanto isto for False, ele não é
# transmitido e a interface não oferece o controle. Mudar só depois do teste físico supervisionado.
BRILHO_COMPROVADO = False


class Comando(IntEnum):
    SINCRONIZAR = 10
    BRILHO = 14
    MOSTRAR_JPEG = 101
    MOSTRAR_PNG = 102  # fora do envio de imagem (ver docs/protocolo-tur-usb.md)


class ErroTurUsb(OSError):
    """A tela não respondeu como o protocolo diz, ou o envio não saiu inteiro."""


# ---------- o pacote ----------
def ms_desde_meia_noite(agora: datetime | None = None) -> int:
    agora = agora or datetime.now()
    return ((agora.hour * 3600 + agora.minute * 60 + agora.second) * 1000 + agora.microsecond // 1000)


def cabecalho(cmd: int, argumentos: bytes, ms: int) -> bytes:
    """Os 500 bytes em claro: comando, 00 1a 6d, o horário (LE32) e os argumentos a partir do byte 8."""
    Comando(cmd)  # só os comandos desta lista; os outros levantam ValueError
    if len(argumentos) > MAX_ARGUMENTOS:
        raise ValueError(f"argumentos demais para o comando {int(cmd)}: {len(argumentos)} bytes")
    fixo = bytes((cmd, 0x00, 0x1A, 0x6D)) + struct.pack("<I", ms & 0xFFFFFFFF)
    return (fixo + argumentos).ljust(TAMANHO_CABECALHO, b"\x00")


def pacote(cmd: int, argumentos: bytes, ms: int) -> bytes:
    """O pacote de 512 bytes: o cabeçalho com preenchimento PKCS#7 até 504, cifrado; seis zeros; a1 1a."""
    from Crypto.Cipher import DES  # o PyCryptodome só é usado aqui, para o formato do protocolo
    from Crypto.Util.Padding import pad

    claro = pad(cabecalho(cmd, argumentos, ms), DES.block_size, style="pkcs7")
    cifrado = DES.new(CHAVE, DES.MODE_CBC, iv=CHAVE).encrypt(claro)
    return cifrado.ljust(TAMANHO_PACOTE - len(FIM_DO_PACOTE), b"\x00") + FIM_DO_PACOTE


def validar_resposta(cmd: int, resposta: bytes, exigir_ok: bool) -> None:
    """512 bytes que repetem o comando no primeiro; com `exigir_ok`, 200 no byte 1 ou no 8 (as fontes divergem).

    Os erros trazem o começo da resposta como veio, para o diagnóstico."""
    if not resposta:
        raise ErroTurUsb(f"a tela não respondeu ao comando {int(cmd)}")
    crua = f" (resposta: {resposta[:BYTES_DO_DIAGNOSTICO].hex()})"
    if len(resposta) != TAMANHO_PACOTE:
        raise ErroTurUsb(f"resposta incompleta ao comando {int(cmd)}: {len(resposta)} de {TAMANHO_PACOTE} bytes{crua}")
    if resposta[0] != cmd:
        raise ErroTurUsb(f"a tela respondeu a outro comando ({resposta[0]} no lugar de {int(cmd)}){crua}")
    if exigir_ok and OK not in (resposta[1], resposta[8]):
        raise ErroTurUsb(f"a tela recusou o comando {int(cmd)}{crua}")


def codificar(img: Image.Image) -> tuple[Comando, bytes]:
    """Sempre JPEG baseline (SOF0), RGB 4:2:0, no tamanho recebido: a maior qualidade da escada que couber."""
    img = img.convert("RGB")
    for qualidade in QUALIDADES_JPEG:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=qualidade, subsampling=JPEG_420, progressive=False)
        if buf.tell() <= LIMITE_IMAGEM:
            return Comando.MOSTRAR_JPEG, buf.getvalue()
    raise ErroTurUsb("o quadro não cabe no limite de envio da tela")


# ---------- o driver (sobre um transporte: assumir, escrever, ler, soltar) ----------
class TelaTurUsb:
    def __init__(self, transporte, relogio_ms=ms_desde_meia_noite, brilho_comprovado: bool = BRILHO_COMPROVADO):
        self.transporte, self._ms = transporte, relogio_ms
        self.brilho_comprovado = brilho_comprovado
        self.aberta = False
        self.versao = ""  # o texto que a tela devolve no sync (só para o diagnóstico)
        self.ultima_resposta = b""  # os primeiros bytes da última resposta, como vieram (também de uma recusada)
        self._status_no_log: dict = {}
        self.medir = None  # diagnóstico de tempos (ombro/medicao.py), só quando ligado: medir(etapa, valor)

    @property
    def capacidades(self) -> dict:
        return {"brightness": self.brilho_comprovado, "rotate": True}  # girar é feito no computador

    def abrir(self) -> None:
        """Assume a interface e sincroniza. Qualquer falha libera o que foi aberto."""
        if self.aberta:
            return
        try:
            self.transporte.assumir()
            resposta = self._comando(Comando.SINCRONIZAR)
        except BaseException:
            self._soltar()
            raise
        texto = resposta[8:40].split(b"\x00", 1)[0].decode("ascii", "replace")
        self.versao = "".join(c for c in texto if c.isprintable() and c != "�")
        self.aberta = True

    def _comando(self, cmd: Comando, argumentos: bytes = b"", dados: bytes = b"", exigir_ok: bool = False) -> bytes:
        self.ultima_resposta = b""
        envio = pacote(cmd, argumentos, self._ms()) + dados  # um comando, um envio
        medir = self.medir if cmd == Comando.MOSTRAR_JPEG else None  # só o comando de imagem é medido
        inicio = perf_counter() if medir else 0.0
        enviado = self.transporte.escrever(envio, TIMEOUT_MS)
        if medir:
            medir("usb_escrita_ms", (perf_counter() - inicio) * 1000)
        if enviado != len(envio):
            raise ErroTurUsb(f"envio USB incompleto: {enviado} de {len(envio)} bytes")
        inicio = perf_counter() if medir else 0.0
        resposta = self.transporte.ler(TAMANHO_PACOTE, TIMEOUT_MS)
        if medir:
            medir("usb_resposta_ms", (perf_counter() - inicio) * 1000)
        self._registrar(cmd, resposta)
        validar_resposta(cmd, resposta, exigir_ok)
        inicio = perf_counter() if medir else 0.0
        for _ in range(DRENO_MAX):  # o que sobrar atrapalharia a resposta do próximo comando
            if not self.transporte.ler(TAMANHO_PACOTE, DRENO_MS):
                break
        if medir:
            medir("usb_dreno_ms", (perf_counter() - inicio) * 1000)
        return resposta

    def _registrar(self, cmd: Comando, resposta: bytes) -> None:
        """Guarda o começo da resposta; no log de depuração, só quando o tamanho ou os bytes de status mudam (a cada
        quadro, não)."""
        self.ultima_resposta = bytes(resposta[:BYTES_DO_DIAGNOSTICO])
        status = (len(resposta), *self.ultima_resposta[:2], *self.ultima_resposta[8:9])
        if self._status_no_log.get(cmd) != status:
            self._status_no_log[cmd] = status
            log.debug("comando %d: resposta de %d bytes, começo %s (confirma o recebimento, não a exibição)", cmd,
                      len(resposta), self.ultima_resposta.hex())

    def _exigir_aberta(self) -> None:
        if not self.aberta:
            raise ErroTurUsb("a tela não está aberta")

    def enviar_imagem(self, img: Image.Image) -> int:
        """Envia um quadro já na orientação nativa (720x1280), em JPEG pelo comando 101. Devolve os bytes da imagem.

        Exige só a resposta de 512 bytes com o eco do 101: o status desse comando não é uniforme entre os firmwares,
        e nem um 200 diria que a imagem apareceu. Os bytes crus ficam em `ultima_resposta`."""
        self._exigir_aberta()
        if img.size != (LARGURA_NATIVA, ALTURA_NATIVA):
            raise ValueError(f"quadro {img.size} no lugar de {LARGURA_NATIVA}x{ALTURA_NATIVA}")
        inicio = perf_counter() if self.medir else 0.0
        cmd, dados = codificar(img)
        if self.medir:
            self.medir("jpeg_ms", (perf_counter() - inicio) * 1000)
            self.medir("jpeg_bytes", len(dados))
        self._comando(cmd, struct.pack(">I", len(dados)), dados)
        return len(dados)

    def definir_brilho(self, nivel: int) -> bool:
        """Falso: o comando não está comprovado nesta tela e nada foi transmitido."""
        if not 0 <= nivel <= 100:
            raise ValueError("brilho deve estar entre 0 e 100")
        if not self.brilho_comprovado:
            return False
        self._exigir_aberta()
        self._comando(Comando.BRILHO, bytes((nivel,)), exigir_ok=True)
        return True

    def _soltar(self) -> None:
        try:
            self.transporte.soltar()
        except Exception:  # noqa: BLE001 - fechar é arrumação; a conexão pode já ter sumido
            pass

    def fechar(self) -> None:
        """Libera a interface. Não envia nada à tela; chamar de novo não faz nada."""
        if self.aberta:
            self.aberta = False
            self._soltar()


# ---------- o USB de verdade ----------
def usb_bloqueado() -> bool:
    """A trava dos testes: com OMBRO_SEM_USB, nenhuma tela é procurada nem aberta."""
    return bool(os.environ.get("OMBRO_SEM_USB"))


def problema() -> str | None:
    """Por que o driver não pode funcionar aqui (ou None, se pode)."""
    try:
        from Crypto.Cipher import DES  # noqa: F401
    except ImportError:
        return "falta o PyCryptodome (pip install pycryptodome)"
    from usb_direto import problema as problema_do_usb

    return problema_do_usb()


def problema_nos_descritores(dev) -> str | None:
    """O aparelho é mesmo o esperado? Só lê descritores (nada é aberto nem transmitido). None: confere."""
    if (dev.idVendor, dev.idProduct) != (VID, PID):
        return "identidade diferente de " + ID
    for configuracao in dev:
        for interface in configuracao:
            if (interface.bInterfaceNumber, interface.bAlternateSetting) != (INTERFACE, 0):
                continue
            if interface.bInterfaceClass != CLASSE_DO_FABRICANTE:
                return "a interface 0 não é do fabricante"
            bulk = {p.bEndpointAddress for p in interface if p.bmAttributes & 3 == BULK}
            if not {EP_SAIDA, EP_ENTRADA} <= bulk:
                return "faltam os endpoints bulk 0x01 e 0x81"
            return None
    return "sem a interface 0"


def procurar() -> list:
    """Os aparelhos 1cbe:0050 no USB (só enumeração). Vazio com a trava dos testes ou sem pyusb/libusb."""
    if usb_bloqueado():
        return []
    try:
        import usb.core

        from usb_direto import _backend
    except ImportError:
        return []
    backend = _backend()
    if backend is None:
        return []
    return list(usb.core.find(find_all=True, idVendor=VID, idProduct=PID, backend=backend))


class TransporteUsb:
    """A interface 0 de um aparelho já enumerado. Não troca a configuração, não reinicia e não faz controle."""

    def __init__(self, dev):
        if usb_bloqueado():
            raise ErroTurUsb("o acesso ao USB está bloqueado (OMBRO_SEM_USB)")
        self.dev = dev

    def assumir(self) -> None:
        import usb.util

        usb.util.claim_interface(self.dev, INTERFACE)

    def escrever(self, dados: bytes, timeout_ms: int) -> int:
        return self.dev.write(EP_SAIDA, dados, timeout_ms)

    def ler(self, n: int, timeout_ms: int) -> bytes:
        import usb.core

        try:
            return bytes(self.dev.read(EP_ENTRADA, n, timeout_ms))
        except usb.core.USBTimeoutError:
            return b""

    def soltar(self) -> None:
        import usb.util

        try:
            usb.util.release_interface(self.dev, INTERFACE)
        finally:
            usb.util.dispose_resources(self.dev)
