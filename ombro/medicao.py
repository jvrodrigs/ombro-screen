"""Diagnóstico temporário de tempos, para sessões de desenvolvimento (a estabilidade da tela USB). DESLIGADO por padrão.

Liga só com a variável de ambiente OMBRO_DIAGNOSTICO_TEMPOS=1, que nada na distribuição define. Desligado, nada aqui é
criado e o laço e o driver não leem relógio nem guardam amostra. Ligado, só observa: não muda cadência, bytes, limites
de tempo nem o tratamento de erros, e não transmite nada.

As amostras ficam na memória (as últimas CAPACIDADE de cada etapa) e a cada JANELA_S sai um resumo no log
("ombro.diagnostico"). Só nomes fixos e números: durações, tamanhos e contadores.

  desenho_ms       desenhar um quadro, nas voltas com a tela pronta
  jpeg_ms          converter e codificar o JPEG (as tentativas de qualidade incluídas)
  jpeg_bytes       o tamanho do JPEG codificado
  usb_escrita_ms   a escrita do pacote e do JPEG
  usb_resposta_ms  a leitura da resposta
  usb_dreno_ms     as leituras do que sobra (inclui o limite de tempo da leitura vazia)
  trabalho_ms      a volta do laço sem a espera: coleta, hardware, desenho e envio
  ciclo_ms         do começo de uma volta ao da seguinte, as duas com a tela pronta (a espera incluída)

As etapas jpeg_* e usb_* são da TURZX 5,2" e só do comando de imagem.
"""
from __future__ import annotations

import math
import os
from collections import deque

from logging_config import logger

log = logger("diagnostico")

VARIAVEL = "OMBRO_DIAGNOSTICO_TEMPOS"
JANELA_S = 60.0
CAPACIDADE = 2048  # por etapa; o laço faz no máximo 20 voltas por segundo (1200 numa janela)
ETAPAS = ("desenho_ms", "jpeg_ms", "jpeg_bytes", "usb_escrita_ms", "usb_resposta_ms", "usb_dreno_ms", "trabalho_ms",
          "ciclo_ms")
CONTADORES = ("quadros_enviados", "quadros_iguais", "erros_envio", "voltas_sem_tela")


def percentil(ordenadas, p: int):
    """Pelo posto mais próximo: sempre uma amostra que existiu, sem interpolar. None sem amostras."""
    if not ordenadas:
        return None
    return ordenadas[max(1, math.ceil(p * len(ordenadas) / 100)) - 1]


class Medicao:
    """As amostras e os contadores de uma janela. Só a thread do laço usa."""

    def __init__(self, agora: float, capacidade: int = CAPACIDADE):
        self.capacidade = capacidade
        self._zerar(agora)

    def _zerar(self, agora: float) -> None:
        self.inicio = agora
        self._amostras = {nome: deque(maxlen=self.capacidade) for nome in ETAPAS}
        self._total = dict.fromkeys(ETAPAS, 0)
        self._contadores = dict.fromkeys(CONTADORES, 0)

    def medir(self, nome: str, valor: float | None = None) -> None:
        """Com `valor`, uma amostra da etapa; sem, mais um no contador."""
        if valor is None:
            self._contadores[nome] += 1
            return
        self._amostras[nome].append(valor)
        self._total[nome] += 1

    def resumo(self, agora: float) -> dict:
        segundos = agora - self.inicio

        def por_segundo(n):
            return n / segundos if segundos > 0 else 0.0

        etapas = {}
        for nome, amostras in self._amostras.items():
            ordenadas = sorted(amostras)
            etapas[nome] = {"n": self._total[nome], "amostras": len(ordenadas),
                            "p50": percentil(ordenadas, 50), "p95": percentil(ordenadas, 95)}
        return {"segundos": segundos, "voltas_por_s": por_segundo(self._total["trabalho_ms"]),
                "enviados_por_s": por_segundo(self._contadores["quadros_enviados"]),
                "contadores": dict(self._contadores), "etapas": etapas}

    def publicar(self, agora: float) -> None:
        """Registra o resumo da janela e começa outra."""
        r = self.resumo(agora)
        c = r["contadores"]
        linhas = [f"diagnóstico de tempos, {r['segundos']:.1f} s: {r['voltas_por_s']:.2f} voltas/s com tela, "
                  f"{r['enviados_por_s']:.2f} quadros/s confirmados pela 5,2\" ({c['quadros_enviados']} enviados, "
                  f"{c['quadros_iguais']} iguais, {c['erros_envio']} erros de envio, {c['voltas_sem_tela']} voltas "
                  "sem tela)"]
        for nome, e in r["etapas"].items():
            if not e["n"]:
                linhas.append(f"  {nome}: sem amostras")
                continue
            resto = f" (percentis das últimas {e['amostras']})" if e["n"] > e["amostras"] else ""
            casas = 0 if nome.endswith("_bytes") else 1
            linhas.append(f"  {nome}: n={e['n']}{resto} p50={e['p50']:.{casas}f} p95={e['p95']:.{casas}f}")
        log.info("%s", "\n".join(linhas))
        self._zerar(agora)

    def publicar_se_hora(self, agora: float) -> bool:
        if agora - self.inicio < JANELA_S:
            return False
        self.publicar(agora)
        return True


def do_ambiente(agora: float) -> Medicao | None:
    """A medição, só com a variável em "1"; senão None."""
    return Medicao(agora) if os.environ.get(VARIAVEL) == "1" else None
