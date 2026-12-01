"""Onde está a CLI do Codex e que versão ela informa (providers/codex_cli.py), e quem usa isso.

Tudo em pastas temporárias, com executáveis de mentira: nenhum Codex, Node ou arquivo desta máquina entra.
"""
import os
import shutil
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from ombro import doctor, integracoes
from ombro.doctor import FAIL, PASS, SKIP, WARN, Ambiente
from ombro.ipc import DaemonIndisponivel
from providers import codex_cli
from providers.codex import CodexProvider
from providers.codex_cli import AUSENTE, CONFIRMADA, FALHOU, Candidato, Sondagem

# o PATH que o app e o LaunchAgent entregam (sem as pastas do Homebrew, trocadas por temporárias abaixo)
PATH_MINIMO = "/usr/bin:/bin:/usr/sbin:/sbin"


class Base(unittest.TestCase):
    def setUp(self):
        self.casa = Path(tempfile.mkdtemp(prefix="omcodex")).resolve()
        self.addCleanup(shutil.rmtree, self.casa, ignore_errors=True)
        pilha = ExitStack()
        self.addCleanup(pilha.close)
        self.brew = self.casa / "brew/bin"
        pilha.enter_context(mock.patch.object(codex_cli, "HOMEBREW", (str(self.brew),)))
        pilha.enter_context(mock.patch.dict(os.environ, {
            "HOME": str(self.casa), "OMBRO_SCREEN_DIR": str(self.casa / ".ombro-screen"), "PATH": PATH_MINIMO,
            "CODEX_HOME": str(self.casa / ".codex"), "CLAUDE_CONFIG_DIR": str(self.casa / ".claude")}))
        for var in ("NVM_DIR", "FNM_DIR", "VOLTA_HOME", "npm_config_prefix",
                    "NPM_CONFIG_PREFIX"):
            os.environ.pop(var, None)

    # ---------- executáveis de mentira ----------
    def script(self, caminho: Path, corpo: str, modo: int = 0o755, shebang: str = "#!/bin/sh") -> Path:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(f"{shebang}\n{corpo}\n", encoding="utf-8")
        caminho.chmod(modo)
        return caminho

    def instalar(self, pasta: Path, versao: str = "0.172.0", com_node: bool = True) -> Path:
        """Como o npm instala: `codex` com `#!/usr/bin/env node` e, ao lado, o node daquela instalação."""
        if com_node:
            self.script(pasta / "node", f'echo "codex-cli {versao}"')
        return self.script(pasta / "codex", "// wrapper", shebang="#!/usr/bin/env node")

    def nvm(self, versao_node: str, raiz: Path = None) -> Path:
        return (raiz or self.casa / ".nvm") / "versions/node" / versao_node / "bin"

    def fnm(self, versao_node: str, raiz: Path = None) -> Path:
        return (raiz or self.casa / ".local/share/fnm") / "node-versions" / versao_node / "installation/bin"

    def alias_nvm(self, nome: str, valor: str) -> None:
        arq = self.casa / ".nvm/alias" / nome
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text(valor + "\n", encoding="utf-8")

    def achado(self):
        c = codex_cli.localizar()
        return None if c is None else (c.origem, Path(c.caminho).parent)


class Descoberta(Base):
    def test_ausente(self):
        self.assertIsNone(codex_cli.localizar())
        self.assertEqual(codex_cli.sondar(codex_cli.localizar()), Sondagem(AUSENTE))

    def test_cada_origem_com_o_path_minimo(self):
        casos = (
            ("homebrew", self.brew),
            ("npm", self.casa / ".npm-global/bin"),
            ("volta", self.casa / ".volta/bin"),
            ("nvm", self.nvm("v24.4.1")),
            ("fnm", self.fnm("v22.1.0")),
            ("fnm", self.fnm("v22.1.0", self.casa / "Library/Application Support/fnm")),
            ("fnm", self.fnm("v22.1.0", self.casa / ".fnm")),
        )
        for origem, pasta in casos:
            with self.subTest(origem=origem, pasta=str(pasta.relative_to(self.casa))):
                self.instalar(pasta)
                self.assertEqual(self.achado(), (origem, pasta))
                self.assertEqual(codex_cli.sondar(codex_cli.localizar()),
                                 Sondagem(CONFIRMADA, "codex-cli 0.172.0", origem))
                shutil.rmtree(pasta)

    def test_pastas_escolhidas_por_variavel_de_ambiente(self):
        casos = (("npm_config_prefix", "pref", "npm", "pref/bin"), ("NPM_CONFIG_PREFIX", "PREF", "npm", "PREF/bin"),
                 ("VOLTA_HOME", "v", "volta", "v/bin"), ("NVM_DIR", "n", "nvm", "n/versions/node/v20.0.0/bin"),
                 ("FNM_DIR", "f", "fnm", "f/node-versions/v20.0.0/installation/bin"))
        for var, valor, origem, relativo in casos:
            with self.subTest(var=var), mock.patch.dict(os.environ, {var: str(self.casa / valor)}):
                pasta = self.casa / relativo
                self.instalar(pasta)
                self.assertEqual(self.achado(), (origem, pasta))
                shutil.rmtree(pasta)

    def test_prefixo_do_npmrc(self):
        for linha in ("prefix=~/meu-npm", "prefix = ${HOME}/meu-npm", f'prefix="{self.casa}/meu-npm"'):
            with self.subTest(linha=linha.replace(str(self.casa), "<casa>")):
                (self.casa / ".npmrc").write_text(f"//registro/:_authToken=segredo\n{linha}\n", encoding="utf-8")
                pasta = self.casa / "meu-npm/bin"
                self.instalar(pasta)
                self.assertEqual(self.achado(), ("npm", pasta))

    def test_path_vem_primeiro(self):
        pasta = self.casa / "no-path"
        self.instalar(pasta)
        self.instalar(self.brew)
        os.environ["PATH"] = f"{pasta}:{PATH_MINIMO}"
        self.assertEqual(self.achado(), ("path", pasta))

    def test_precedencia_entre_as_origens(self):
        pastas = [("path", self.casa / "p"), ("homebrew", self.brew), ("npm", self.casa / ".npm-global/bin"),
                  ("volta", self.casa / ".volta/bin"), ("nvm", self.nvm("v18.0.0")), ("fnm", self.fnm("v24.0.0"))]
        for _, pasta in pastas:
            self.instalar(pasta)
        os.environ["PATH"] = f"{pastas[0][1]}:{PATH_MINIMO}"
        for origem, pasta in pastas:
            self.assertEqual(self.achado(), (origem, pasta))
            shutil.rmtree(pasta)
        self.assertIsNone(self.achado())

    def test_nvm_sem_alias_usa_a_maior_versao_numerica(self):
        for v in ("v9.11.2", "v24.4.1", "v22.19.0"):
            self.instalar(self.nvm(v))
        self.instalar(self.casa / ".nvm/versions/node/nao-e-versao/bin")
        self.assertEqual(self.achado(), ("nvm", self.nvm("v24.4.1")))

    def test_nvm_alias_default(self):
        for v in ("v18.20.0", "v20.5.0", "v20.18.1", "v24.4.1"):
            self.instalar(self.nvm(v))
        casos = (({"default": "v18.20.0"}, "v18.20.0"), ({"default": "20"}, "v20.18.1"), ({"default": "20.5"}, "v20.5.0"),
                 ({"default": "node"}, "v24.4.1"), ({"default": "meu", "meu": "18"}, "v18.20.0"),
                 ({"default": "lts/*", "lts/*": "lts/iron", "lts/iron": "v20.5.0"}, "v20.5.0"))
        for aliases, esperada in casos:
            with self.subTest(aliases=aliases):
                shutil.rmtree(self.casa / ".nvm/alias", ignore_errors=True)
                for nome, valor in aliases.items():
                    self.alias_nvm(nome, valor)
                self.assertEqual(self.achado(), ("nvm", self.nvm(esperada)))

    def test_nvm_alias_ruim_cai_na_maior_versao(self):
        self.instalar(self.nvm("v20.0.0"))
        self.instalar(self.nvm("v24.4.1"))
        (self.casa / "fora").write_text("v20.0.0\n", encoding="utf-8")
        for valor in ("../../fora", str(self.casa / "fora"), "default", "99", "", "system"):
            with self.subTest(valor=valor.replace(str(self.casa), "<casa>")):
                self.alias_nvm("default", valor)
                self.assertEqual(self.achado(), ("nvm", self.nvm("v24.4.1")))

    def test_nvm_default_sem_codex_passa_para_a_proxima(self):
        self.script(self.nvm("v18.0.0") / "node", "echo v18")
        self.instalar(self.nvm("v20.0.0"))
        self.alias_nvm("default", "18")
        self.assertEqual(self.achado(), ("nvm", self.nvm("v20.0.0")))

    def test_fnm_alias_default_antes_da_maior_versao(self):
        self.instalar(self.fnm("v20.0.0"))
        self.instalar(self.fnm("v24.0.0"))
        raiz = self.casa / ".local/share/fnm"
        (raiz / "aliases").mkdir(parents=True)
        (raiz / "aliases/default").symlink_to(raiz / "node-versions/v20.0.0/installation")
        self.assertEqual(self.achado(), ("fnm", raiz / "aliases/default/bin"))

    def test_nunca_a_partir_da_pasta_atual_nem_de_entradas_relativas(self):
        self.instalar(self.casa / "projeto")
        self.instalar(self.casa / "projeto/node_modules/.bin")
        antes = os.getcwd()
        os.chdir(self.casa / "projeto")
        self.addCleanup(os.chdir, antes)
        os.environ["PATH"] = f":.:node_modules/.bin:{PATH_MINIMO}:"
        self.assertIsNone(codex_cli.localizar())
        with mock.patch.dict(os.environ, {"NVM_DIR": "relativa", "VOLTA_HOME": ".", "npm_config_prefix": "."}):
            self.assertIsNone(codex_cli.localizar())

    def test_link_quebrado_e_pasta_continuam_ausentes(self):
        (self.casa / ".volta/bin").mkdir(parents=True)
        (self.casa / ".volta/bin/codex").symlink_to(self.casa / "sumiu")
        (self.casa / ".npm-global/bin/codex").mkdir(parents=True)
        self.assertIsNone(codex_cli.localizar())
        self.assertEqual(codex_cli.sondar(codex_cli.localizar()), Sondagem(AUSENTE))

    def test_arquivo_sem_permissao_e_achado_com_falha(self):
        self.script(self.brew / "codex", "echo 1.2.3", modo=0o644)
        self.assertEqual(self.achado(), ("homebrew", self.brew))
        self.assertEqual(codex_cli.sondar(codex_cli.localizar()),
                         Sondagem(FALHOU, None, "homebrew", "not_executable"))

    def test_link_para_arquivo_sem_permissao_tambem(self):
        alvo = self.script(self.casa / "pacote/codex.js", "echo 1.2.3", modo=0o644)
        (self.casa / ".volta/bin").mkdir(parents=True)
        (self.casa / ".volta/bin/codex").symlink_to(alvo)
        r = codex_cli.sondar(codex_cli.localizar())
        self.assertEqual((r.estado, r.motivo, r.origem), (FALHOU, "not_executable", "volta"))

    def test_um_executavel_depois_vence_o_sem_permissao(self):
        self.script(self.casa / "p/codex", "echo 1.2.3", modo=0o644)
        self.script(self.brew / "codex", "echo 1.2.3", modo=0o644)
        os.environ["PATH"] = f"{self.casa / 'p'}:{PATH_MINIMO}"
        self.instalar(self.fnm("v20.0.0"))
        self.assertEqual(self.achado(), ("fnm", self.fnm("v20.0.0")))
        self.assertEqual(codex_cli.sondar(codex_cli.localizar()).estado, CONFIRMADA)

    def test_entre_dois_sem_permissao_vale_a_mesma_precedencia(self):
        self.script(self.brew / "codex", "x", modo=0o644)
        self.script(self.nvm("v24.4.1") / "codex", "x", modo=0o644)
        self.assertEqual(self.achado(), ("homebrew", self.brew))

    def test_sem_permissao_na_pasta_atual_nao_conta(self):
        self.script(self.casa / "projeto/codex", "x", modo=0o644)
        antes = os.getcwd()
        os.chdir(self.casa / "projeto")
        self.addCleanup(os.chdir, antes)
        os.environ["PATH"] = f".::{PATH_MINIMO}"
        self.assertIsNone(codex_cli.localizar())

    def test_sem_shell_de_login_e_sem_mudar_o_ambiente(self):
        self.instalar(self.nvm("v24.4.1"))
        self.script(self.casa / ".zprofile", "exit 99")
        antes = dict(os.environ)
        self.assertEqual(codex_cli.sondar(codex_cli.localizar()).estado, CONFIRMADA)
        self.assertEqual(dict(os.environ), antes)


class Sonda(Base):
    def candidato(self, corpo: str, **kw) -> Candidato:
        return Candidato(str(self.script(self.casa / "c/codex", corpo, **kw)), "nvm")

    def test_o_node_ao_lado_do_wrapper_vence_o_do_path(self):
        outro = self.casa / "outro"
        self.script(outro / "node", 'echo "codex-cli 9.9.9"')
        os.environ["PATH"] = f"{outro}:{PATH_MINIMO}"
        self.instalar(self.nvm("v24.4.1"))
        c = Candidato(str(self.nvm("v24.4.1") / "codex"), "nvm")
        self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 0.172.0")
        caminho = codex_cli.ambiente_do_filho(c, os.environ)["PATH"].split(":")
        self.assertEqual(caminho[:2], [str(self.nvm("v24.4.1")), str(outro)])
        self.assertTrue(all(os.path.isabs(p) for p in caminho))

    def test_ambiente_do_filho_descarta_entradas_relativas(self):
        c = Candidato("/x/bin/codex", "path")
        env = codex_cli.ambiente_do_filho(c, {"PATH": ".::relativa:/usr/bin", "HOME": "/h"})
        self.assertEqual(env["PATH"].split(":"), ["/x/bin", "/usr/bin", str(self.brew)])
        self.assertEqual(env["HOME"], "/h")

    @unittest.skipIf(any(Path(p, "node").exists() for p in PATH_MINIMO.split(":")), "há um node nas pastas do sistema")
    def test_wrapper_sem_node(self):
        self.instalar(self.nvm("v24.4.1"), com_node=False)
        r = codex_cli.sondar(codex_cli.localizar())
        self.assertEqual((r.estado, r.motivo, r.versao, r.origem), (FALHOU, "node_missing", None, "nvm"))

    # ---------- o wrapper do prefixo do npm sem node ao lado (o Node veio do NVM ou do FNM) ----------
    def wrapper_do_npm(self) -> Candidato:
        os.environ["PATH"] = str(self.casa / "path-sem-node")  # nem o node do sistema entra
        self.instalar(self.casa / ".npm-global/bin", com_node=False)
        c = codex_cli.localizar()
        self.assertEqual(c.origem, "npm")
        return c

    def node(self, pasta: Path, versao: str) -> Path:
        self.script(pasta / "node", f'echo "codex-cli {versao}"')
        return pasta

    def caminho_do_filho(self, c: Candidato) -> list:
        return codex_cli.ambiente_do_filho(c, os.environ)["PATH"].split(":")

    def test_npm_usa_o_node_do_nvm(self):
        c = self.wrapper_do_npm()
        pasta = self.node(self.nvm("v24.4.1"), "1.0.1")
        antes = dict(os.environ)
        self.assertEqual(codex_cli.sondar(c), Sondagem(CONFIRMADA, "codex-cli 1.0.1", "npm"))
        # só a pasta daquele node entra, no fim, e só no ambiente do filho
        self.assertEqual(self.caminho_do_filho(c),
                         [str(self.casa / ".npm-global/bin"), str(self.casa / "path-sem-node"), str(self.brew), str(pasta)])
        self.assertEqual(dict(os.environ), antes)

    def test_npm_usa_o_node_do_fnm(self):
        c = self.wrapper_do_npm()
        pasta = self.node(self.fnm("v22.1.0"), "1.0.2")
        self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 1.0.2")
        self.assertEqual(self.caminho_do_filho(c)[-1], str(pasta))

    def test_node_de_reserva_em_ordem_fixa(self):
        c = self.wrapper_do_npm()
        self.node(self.fnm("v30.0.0"), "3.0.0")
        self.node(self.nvm("v18.0.0"), "1.8.0")
        self.node(self.nvm("v20.0.0"), "2.0.0")
        self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 2.0.0")  # NVM antes do FNM, maior primeiro
        self.alias_nvm("default", "18")
        self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 1.8.0")  # o default antes da maior
        self.assertNotIn(str(self.nvm("v20.0.0")), self.caminho_do_filho(c))

    def test_wrapper_no_path_sem_node_usa_a_reserva(self):
        pasta = self.casa / "prefixo-no-path"
        os.environ["PATH"] = str(pasta)
        self.instalar(pasta, com_node=False)
        reserva = self.node(self.nvm("v24.4.1"), "1.0.3")
        c = codex_cli.localizar()
        self.assertEqual(c.origem, "path")
        self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 1.0.3")
        self.assertEqual(self.caminho_do_filho(c)[-1], str(reserva))

    def test_wrapper_do_homebrew_sem_node_usa_a_reserva(self):
        os.environ["PATH"] = str(self.casa / "path-sem-node")
        self.instalar(self.brew, com_node=False)
        reserva = self.node(self.fnm("v22.1.0"), "1.0.4")
        c = codex_cli.localizar()
        self.assertEqual(c.origem, "homebrew")
        self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 1.0.4")
        self.assertEqual(self.caminho_do_filho(c)[-1], str(reserva))

    def test_o_node_ao_lado_dispensa_a_reserva(self):
        c = self.wrapper_do_npm()
        reserva = self.node(self.nvm("v24.4.1"), "2.0.0")
        self.node(self.casa / ".npm-global/bin", "1.0.0")
        self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 1.0.0")
        self.assertNotIn(str(reserva), self.caminho_do_filho(c))

    def test_o_node_do_path_ou_do_homebrew_dispensa_a_reserva(self):
        c = self.wrapper_do_npm()
        reserva = self.node(self.nvm("v24.4.1"), "2.0.0")
        for pasta in (self.casa / "path-sem-node", self.brew):
            with self.subTest(pasta=pasta.name):
                self.node(pasta, "1.5.0")
                self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 1.5.0")
                self.assertNotIn(str(reserva), self.caminho_do_filho(c))
                (pasta / "node").unlink()

    def test_reserva_relativa_ou_sem_permissao_nao_conta(self):
        c = self.wrapper_do_npm()
        self.script(self.nvm("v24.4.1") / "node", "echo 9.9.9", modo=0o644)
        self.node(self.casa / "projeto/versions/node/v20.0.0/bin", "9.9.9")
        antes = os.getcwd()
        os.chdir(self.casa)
        self.addCleanup(os.chdir, antes)
        with mock.patch.dict(os.environ, {"FNM_DIR": "projeto"}):
            self.assertEqual(codex_cli.sondar(c).motivo, "node_missing")
        with mock.patch.dict(os.environ, {"NVM_DIR": "projeto"}):
            self.assertEqual(codex_cli.sondar(c).motivo, "node_missing")

    def test_a_reserva_nao_vale_para_os_gerenciadores_de_versao(self):
        os.environ["PATH"] = str(self.casa / "path-sem-node")
        self.node(self.nvm("v24.4.1"), "2.0.0")
        self.instalar(self.casa / ".volta/bin", com_node=False)
        self.assertEqual(codex_cli.sondar(codex_cli.localizar()).motivo, "node_missing")

    def test_aviso_no_stderr_nao_atrapalha(self):
        c = self.candidato('echo "aviso 1.2.3" >&2; echo; echo "codex-cli 0.172.0"')
        self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 0.172.0")

    def test_codigo_de_saida_diferente_de_zero(self):
        r = codex_cli.sondar(self.candidato('echo "codex-cli 0.172.0"; echo "token=abc" >&2; exit 3'))
        self.assertEqual((r.estado, r.motivo, r.versao), (FALHOU, "exit_3", None))

    def test_sem_versao_no_stdout(self):
        for corpo in ("exit 0", 'echo "ola"', 'echo "codex-cli 0.172.0" >&2'):
            with self.subTest(corpo=corpo):
                r = codex_cli.sondar(self.candidato(corpo))
                self.assertEqual((r.estado, r.motivo), (FALHOU, "no_version"))

    def test_executavel_quebrado(self):
        r = codex_cli.sondar(self.candidato("x", shebang="#!/nao/existe"))
        self.assertEqual((r.estado, r.motivo), (FALHOU, "not_executable"))

    def test_saida_que_nao_e_texto(self):
        r = codex_cli.sondar(self.candidato(r"printf '\377\376 0.172.0\n'"))
        self.assertEqual(r.estado, CONFIRMADA)

    def test_prazo_mesmo_com_um_neto_segurando_a_saida(self):
        marca = self.casa / "neto-vivo"
        # como o wrapper do npm: um processo filho herda o stdout; matar só o pai não libera a leitura
        c = self.candidato(f'(sleep 2; : > "{marca}") & sleep 30')
        inicio = time.monotonic()
        r = codex_cli.sondar(c, prazo=0.4)
        self.assertLess(time.monotonic() - inicio, 1.8)
        self.assertEqual((r.estado, r.motivo), (FALHOU, "timeout"))
        time.sleep(2.2)
        self.assertFalse(marca.exists(), "o grupo inteiro devia ter sido encerrado")

    def test_roda_fora_da_pasta_atual_e_sem_stdin(self):
        c = self.candidato('read x && echo "9.9.9" || echo "codex-cli 1.0.0 $(pwd)"')
        self.assertEqual(codex_cli.sondar(c).versao, "codex-cli 1.0.0 /")

    def test_prazo_padrao_e_o_de_antes(self):
        self.assertEqual(codex_cli.PRAZO_S, 3.0)


class Provider(Base):
    def provider(self):
        self.agora = 0.0
        return CodexProvider(monotonic=lambda: self.agora)

    def sem_app(self):
        return mock.patch.object(CodexProvider, "apps", ())

    def test_nvm_com_path_minimo_deixa_de_ser_ausente(self):
        self.instalar(self.nvm("v24.4.1"))
        with self.sem_app():
            self.assertEqual(self.provider().integracao(), "not_configured")

    def test_hooks_configurados_continuam_ok_e_ausente_continua_ausente(self):
        with self.sem_app():
            self.assertEqual(self.provider().integracao(), "not_installed")
            (self.casa / ".codex").mkdir()
            integracoes.instalar("codex")  # citar o script já não basta: precisa ser a integração inteira
            self.assertEqual(self.provider().integracao(), "ok")

    def test_a_coleta_nunca_executa_a_cli(self):
        self.instalar(self.nvm("v24.4.1"))
        with self.sem_app(), mock.patch("subprocess.Popen", side_effect=AssertionError("executou")), \
                mock.patch("subprocess.run", side_effect=AssertionError("executou")):
            p = self.provider()
            for self.agora in (0.0, 30.0, 61.0, 200.0):
                self.assertEqual(p.collect().integration, "not_configured")

    def test_cache_de_um_minuto(self):
        with self.sem_app():
            p = self.provider()
            self.assertEqual(p.integracao(), "not_installed")
            self.instalar(self.nvm("v24.4.1"))
            self.agora = 59.0
            self.assertEqual(p.integracao(), "not_installed")
            self.agora = 61.0
            self.assertEqual(p.integracao(), "not_configured")
            shutil.rmtree(self.casa / ".nvm")
            self.agora = 122.0
            self.assertEqual(p.integracao(), "not_installed")

    def test_o_app_desktop_continua_valendo(self):
        app = self.casa / "Codex.app"
        app.mkdir()
        with mock.patch.object(CodexProvider, "apps", (str(app),)):
            self.assertTrue(self.provider().instalado())


class IntegracoesEDoctor(Base):
    def setUp(self):
        super().setUp()
        alvo = integracoes.ALVOS["codex"]
        sem_app = mock.patch.dict(integracoes.ALVOS, {"codex": integracoes.Alvo(
            alvo.provider, alvo.nome, alvo.executaveis, (str(self.casa / "Codex.app"),), alvo.nota)})
        sem_app.start()
        self.addCleanup(sem_app.stop)
        for alvo_ in ("ombro.processos.processos_do_ombro",):
            m = mock.patch(alvo_, return_value=[])
            m.start()
            self.addCleanup(m.stop)

    def codex(self, **kw):
        def sem_daemon(_m, _p=None):
            raise DaemonIndisponivel("parado")

        base = dict(plataforma="darwin", ipc=sem_daemon, executar=lambda args: None, tem_modulo=lambda n: True)
        base.update(kw)
        return {c.id: c for c in doctor.agentes(Ambiente(**base), None)}["provider.codex"]

    def configurar(self):
        (self.casa / ".codex").mkdir()
        integracoes.instalar("codex", False)

    def test_integracoes_enxerga_o_nvm(self):
        self.assertFalse(integracoes.analisar(integracoes.ALVOS["codex"]).instalado)
        self.instalar(self.nvm("v24.4.1"))
        self.assertTrue(integracoes.analisar(integracoes.ALVOS["codex"]).instalado)

    def test_doctor_ausente(self):
        v = self.codex()
        self.assertEqual((v.status, v.mensagem), (SKIP, "não instalado"))
        self.assertEqual(v.detalhes["binary"], "absent")
        self.assertIsNone(v.detalhes["version"])

    def test_doctor_versao_confirmada_pelo_caminho_inteiro(self):
        self.instalar(self.nvm("v24.4.1"))
        v = self.codex()
        self.assertEqual(v.status, WARN)  # instalado e sem hooks
        self.assertIn("codex-cli 0.172.0; integração não configurada", v.mensagem)
        self.assertEqual((v.detalhes["version"], v.detalhes["binary"], v.detalhes["binary_source"]),
                         ("codex-cli 0.172.0", "confirmed", "nvm"))
        self.assertNotIn(str(self.casa), repr(v.como_dict()))

    def test_doctor_encontrado_com_falha(self):
        self.script(self.nvm("v24.4.1") / "codex", 'echo "segredo" >&2; exit 5')
        v = self.codex()
        self.assertEqual((v.status, v.detalhes["binary"], v.detalhes["binary_reason"]), (WARN, "failed", "exit_5"))
        self.assertIn("CLI encontrada, mas não informou a versão (saiu com código 5)", v.mensagem)
        self.assertNotIn("segredo", repr(v.como_dict()))
        self.assertIsNone(v.detalhes["version"])

    def test_doctor_falha_rebaixa_uma_integracao_configurada(self):
        self.configurar()
        v = self.codex(sondar_codex=lambda: Sondagem(FALHOU, None, "nvm", "node_missing"))
        self.assertEqual(v.status, WARN)
        self.assertIn("não encontrou o node", v.mensagem)
        self.assertIn("codex --version", v.acao)
        ok = self.codex(sondar_codex=lambda: Sondagem(CONFIRMADA, "codex-cli 0.172.0", "nvm"))
        self.assertEqual(ok.status, PASS)

    def test_doctor_falha_nao_esconde_um_problema_pior(self):
        (self.casa / ".codex").mkdir()
        (self.casa / ".codex/hooks.json").write_text("{", encoding="utf-8")
        v = self.codex(sondar_codex=lambda: Sondagem(FALHOU, None, "nvm", "timeout"))
        self.assertEqual(v.status, FAIL)
        self.assertIn("corrija", v.acao)

    def test_arquivo_sem_permissao_sem_contradicao_entre_provider_integracoes_e_doctor(self):
        self.script(self.nvm("v24.4.1") / "codex", "x", modo=0o644)
        with mock.patch.object(CodexProvider, "apps", ()):
            self.assertEqual(CodexProvider().integracao(), "not_configured")
        self.assertTrue(integracoes.analisar(integracoes.ALVOS["codex"]).instalado)
        for com_app in (False, True):
            with self.subTest(com_app=com_app):
                if com_app:
                    (self.casa / "Codex.app").mkdir()
                v = self.codex()
                self.assertEqual((v.status, v.detalhes["installed"], v.detalhes["binary"], v.detalhes["binary_reason"]),
                                 (WARN, True, "failed", "not_executable"))
                self.assertIn("o arquivo não executa", v.mensagem)

    def test_doctor_so_o_app_desktop_segue_como_antes(self):
        (self.casa / "Codex.app").mkdir()
        v = self.codex()
        self.assertEqual((v.status, v.detalhes["binary"], v.detalhes["installed"]), (WARN, "absent", True))
        self.assertIn("versão desconhecida", v.mensagem)

    def test_doctor_sanitiza_a_versao(self):
        v = self.codex(sondar_codex=lambda: Sondagem(
            CONFIRMADA, f"codex-cli 1.0.0 {self.casa}/x " + "y" * 90, "path"))
        self.assertNotIn(str(self.casa), v.detalhes["version"])
        self.assertLessEqual(len(v.detalhes["version"]), 60)

    def test_os_outros_agentes_nao_mudam(self):
        chamadas = []
        with mock.patch("shutil.which", side_effect=lambda nome, **kw: f"/usr/bin/{nome}" if nome != "codex" else None):
            r = {c.id: c for c in doctor.agentes(Ambiente(
                plataforma="darwin", executar=lambda args: chamadas.append(args) or "7.0.0\n",
                sondar_codex=lambda: Sondagem(AUSENTE)), None)}
        self.assertEqual(sorted(a[0] for a in chamadas), ["/usr/bin/claude", "/usr/bin/cursor-agent"])
        self.assertNotIn("binary", r["provider.cursor"].detalhes)
        self.assertEqual(r["provider.claude"].detalhes["version"], "7.0.0")


if __name__ == "__main__":
    unittest.main()
