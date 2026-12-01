"""Onde está a CLI do Codex nesta máquina e que versão ela informa.

O app e o LaunchAgent rodam com um PATH curto, sem o que o terminal acrescenta (NVM, FNM, Volta, prefixo do
npm). Aqui o Ombro procura nesses lugares por conta própria: só olha o sistema de arquivos, sem abrir um shell
de login, sem mudar o PATH de ninguém e sem rodar nada.

Precedência, sempre a mesma (vale o primeiro `codex` executável; sem nenhum, o primeiro arquivo sem permissão):

  1. as entradas absolutas do PATH, na ordem;
  2. Homebrew (/opt/homebrew/bin, /usr/local/bin);
  3. prefixo do npm: npm_config_prefix, a linha `prefix=` do ~/.npmrc, ~/.npm-global;
  4. Volta: $VOLTA_HOME ou ~/.volta;
  5. NVM: $NVM_DIR ou ~/.nvm; primeiro o alias `default`, depois da maior versão do Node para a menor;
  6. FNM: $FNM_DIR, ~/.local/share/fnm, ~/Library/Application Support/fnm, ~/.fnm; a mesma regra do NVM.

Entradas relativas (e a pasta atual) nunca entram. A versão só é conferida quando alguém pede (`sondar`, no
doctor): a coleta do daemon apenas localiza.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, List, Mapping, Optional

EXECUTAVEL = "codex"
HOMEBREW = ("/opt/homebrew/bin", "/usr/local/bin")
PRAZO_S = 3.0  # o mesmo prazo do doctor para o `--version` dos outros agentes
AUSENTE, FALHOU, CONFIRMADA = "absent", "failed", "confirmed"

_VERSAO_NODE = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
_NUMERO = re.compile(r"v?(\d+(?:\.\d+){0,2})")
_ALIAS = re.compile(r"[A-Za-z0-9._*-]+(?:/[A-Za-z0-9._*-]+)*")
_VERSAO_CLI = re.compile(r"\d+\.\d+\.\d+")
_SEM_NODE_PROPRIO = ("path", "homebrew", "npm")  # origens que podem não ter um node junto do wrapper


@dataclass(frozen=True)
class Candidato:
    caminho: str  # absoluto
    origem: str  # path, homebrew, npm, volta, nvm, fnm (vai no doctor; o caminho não)


@dataclass(frozen=True)
class Sondagem:
    estado: str  # AUSENTE, FALHOU (achado, sem versão) ou CONFIRMADA
    versao: Optional[str] = None  # a linha que a CLI imprimiu, ainda sem sanitizar
    origem: Optional[str] = None
    motivo: Optional[str] = None  # em FALHOU: timeout, node_missing, not_executable, no_version, exit_N


# ---------- descoberta ----------
def _absoluta(valor: Optional[str]) -> Optional[Path]:
    return Path(valor) if valor and os.path.isabs(valor) else None


def _texto(arquivo: Path) -> str:
    try:
        return arquivo.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _prefixos_npm(env: Mapping[str, str], casa: Path) -> Iterator[Path]:
    for var in ("npm_config_prefix", "NPM_CONFIG_PREFIX"):
        p = _absoluta(env.get(var))
        if p:
            yield p
    # do ~/.npmrc só interessa a linha do prefixo; o resto (que pode ter credenciais) não sai daqui
    for linha in _texto(casa / ".npmrc").splitlines():
        chave, igual, valor = linha.partition("=")
        if igual and chave.strip() == "prefix":
            valor = valor.strip().strip("\"'").replace("${HOME}", str(casa))
            if valor == "~" or valor.startswith("~/"):
                valor = str(casa) + valor[1:]
            p = _absoluta(valor)
            if p:
                yield p
    yield casa / ".npm-global"


def _versoes(pasta: Path) -> List[tuple]:
    """[((maior, menor, correção), nome)] das versões do Node em `pasta`, da maior para a menor."""
    try:
        nomes = os.listdir(pasta)
    except OSError:
        return []
    achadas = ((m, n) for m, n in ((_VERSAO_NODE.fullmatch(n), n) for n in nomes) if m)
    return sorted(((tuple(map(int, m.groups())), n) for m, n in achadas), reverse=True)


def _default_do_nvm(raiz: Path, versoes: List[tuple]) -> Optional[str]:
    """O nome da versão que o alias `default` indica (segue aliases e `lts/*`), ou None."""
    nome = "default"
    for _ in range(6):  # o bastante para default -> lts/* -> lts/x -> versão; um ciclo para aqui
        valor = _texto(raiz / "alias" / nome).strip()
        if not valor:
            return None
        if valor in ("node", "stable"):
            return versoes[0][1] if versoes else None
        numero = _NUMERO.fullmatch(valor)
        if numero:
            pedida = tuple(map(int, numero.group(1).split(".")))
            return next((n for v, n in versoes if v[:len(pedida)] == pedida), None)
        if not _ALIAS.fullmatch(valor) or ".." in valor:
            return None
        nome = valor
    return None


def _pastas_nvm(env: Mapping[str, str], casa: Path) -> Iterator[Path]:
    raiz = _absoluta(env.get("NVM_DIR")) or casa / ".nvm"
    base = raiz / "versions" / "node"
    versoes = _versoes(base)
    padrao = _default_do_nvm(raiz, versoes)
    if padrao:
        yield base / padrao / "bin"
    for _, nome in versoes:
        yield base / nome / "bin"


def _pastas_fnm(env: Mapping[str, str], casa: Path) -> Iterator[Path]:
    raizes = [_absoluta(env.get("FNM_DIR")), casa / ".local/share/fnm", casa / "Library/Application Support/fnm",
              casa / ".fnm"]
    for raiz in filter(None, raizes):
        yield raiz / "aliases" / "default" / "bin"  # um link do FNM para a instalação escolhida
        for _, nome in _versoes(raiz / "node-versions"):
            yield raiz / "node-versions" / nome / "installation" / "bin"


def _entradas_do_path(env: Mapping[str, str]) -> List[str]:
    return [p for p in env.get("PATH", "").split(os.pathsep) if os.path.isabs(p)]


def _casa(env: Mapping[str, str]) -> Path:
    return _absoluta(env.get("HOME")) or Path.home()


def _pastas(env: Mapping[str, str]) -> Iterator[tuple]:
    casa = _casa(env)
    for p in _entradas_do_path(env):
        yield "path", p
    for p in HOMEBREW:
        yield "homebrew", p
    for prefixo in _prefixos_npm(env, casa):
        yield "npm", str(prefixo / "bin")
    volta = _absoluta(env.get("VOLTA_HOME")) or casa / ".volta"
    yield "volta", str(volta / "bin")
    for p in _pastas_nvm(env, casa):
        yield "nvm", str(p)
    for p in _pastas_fnm(env, casa):
        yield "fnm", str(p)


def localizar(ambiente: Optional[Mapping[str, str]] = None) -> Optional[Candidato]:
    """O `codex` que vale nesta máquina, ou None. Não executa nada.

    Sem nenhum executável, o primeiro arquivo `codex` sem permissão de execução ainda é devolvido: está
    instalado e não roda (`sondar` diz `not_executable`). Pasta e link quebrado não contam."""
    env = os.environ if ambiente is None else ambiente
    vistas = set()
    sem_permissao = None
    for origem, pasta in _pastas(env):
        if pasta in vistas or os.pathsep in pasta:
            continue
        vistas.add(pasta)
        achado = shutil.which(EXECUTAVEL, path=pasta)  # só arquivo com permissão de execução; link quebrado não
        if achado and os.path.isabs(achado):
            return Candidato(achado, origem)
        arquivo = os.path.join(pasta, EXECUTAVEL)
        if sem_permissao is None and os.path.isfile(arquivo) and not os.access(arquivo, os.X_OK):
            sem_permissao = Candidato(arquivo, origem)
    return sem_permissao


# ---------- versão ----------
def _node_de_reserva(env: Mapping[str, str]) -> Optional[str]:
    """A primeira pasta do NVM, depois do FNM (a mesma ordem da descoberta), que tem um node executável."""
    casa = _casa(env)
    for pastas in (_pastas_nvm, _pastas_fnm):
        for pasta in map(str, pastas(env, casa)):
            if os.pathsep not in pasta and shutil.which("node", path=pasta):
                return pasta
    return None


def ambiente_do_filho(candidato: Candidato, ambiente: Mapping[str, str]) -> dict:
    """O ambiente para rodar o candidato. A pasta dele vem primeiro no PATH: o wrapper do npm é
    `#!/usr/bin/env node`, e o node certo é o instalado ao lado. Só vale para o processo filho.

    Um prefixo próprio do npm não traz o node, e ele pode ser achado como npm, pelo PATH ou na pasta do
    Homebrew: nesses três casos, sem nenhum node ao lado, no PATH ou no Homebrew, entra no fim a pasta (e só
    ela) do node do NVM ou do FNM. Quem veio de um gerenciador de versões usa só o node dele."""
    pastas = [os.path.dirname(candidato.caminho), *_entradas_do_path(ambiente), *HOMEBREW]
    caminho = os.pathsep.join(dict.fromkeys(pastas))
    if candidato.origem in _SEM_NODE_PROPRIO and not shutil.which("node", path=caminho):
        reserva = _node_de_reserva(ambiente)
        if reserva:
            caminho += os.pathsep + reserva
    return {**ambiente, "PATH": caminho}


def _encerrar_grupo(processo: subprocess.Popen) -> None:
    """Encerra o candidato e o que ele abriu: um neto vivo seguraria a saída e estouraria o prazo."""
    try:
        os.killpg(processo.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        processo.kill()
    try:
        processo.communicate(timeout=0.5)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def sondar(candidato: Optional[Candidato], ambiente: Optional[Mapping[str, str]] = None,
           prazo: float = PRAZO_S) -> Sondagem:
    """Roda `codex --version` com prazo. O stderr só serve para reconhecer o motivo: nunca sai daqui."""
    if candidato is None:
        return Sondagem(AUSENTE)

    def falha(motivo: str) -> Sondagem:
        return Sondagem(FALHOU, None, candidato.origem, motivo)

    env = ambiente_do_filho(candidato, os.environ if ambiente is None else ambiente)
    try:
        processo = subprocess.Popen([candidato.caminho, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=env, cwd=os.path.abspath(os.sep), start_new_session=True,
                                    encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return falha("not_executable")
    try:
        saida, erros = processo.communicate(timeout=prazo)
    except subprocess.TimeoutExpired:
        _encerrar_grupo(processo)
        return falha("timeout")
    except BaseException:
        _encerrar_grupo(processo)
        raise
    if processo.returncode != 0:
        if processo.returncode == 127 and re.search(r"\bnode\b.*(No such file|not found)", erros):
            return falha("node_missing")
        return falha(f"exit_{processo.returncode}")
    linha = next((l.strip() for l in saida.splitlines() if _VERSAO_CLI.search(l)), None)
    return Sondagem(CONFIRMADA, linha, candidato.origem) if linha else falha("no_version")
