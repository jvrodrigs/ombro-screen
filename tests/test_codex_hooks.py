"""Hooks do Codex 0.172.0: gerar, recuperar as entradas importadas do Cursor, preservar o que é de terceiros e
dizer a verdade sobre o estado da integração.

Tudo em um HOME temporário (ou num CODEX_HOME temporário): nunca nos arquivos reais.
"""
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import ombro_hook
from core.caixa import CaixaDeEventos
from core.models import Activity, Attention
from core.resumo import resumir_provider
from ombro import cli, integracoes
from ombro.arquivos import assinatura, destino_real, gravar_atomico
from ombro.integracoes import ALVOS, HOOK, ErroIntegracao, comando_do_hook
from providers.codex import CodexProvider

RAIZ = Path(__file__).resolve().parent.parent
FIXTURE = json.loads((RAIZ / "tests/codex_hooks_0172.json").read_text(encoding="utf-8"))["eventos"]
PY = sys.executable
EVENTOS = {"SessionStart", "SessionEnd", "UserPromptSubmit", "PermissionRequest", "PostToolUse", "Stop", "Interrupt",
           "PostModelRequest"}
IMPORTADOS = ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop")
# o comando que o instalador do Cursor grava e que o migrador do Codex copia sem transformar
DO_CURSOR = "/usr/bin/python3 /Applications/Ombro.app/Contents/Resources/backend/ombro_hook.py cursor 2>/dev/null || echo '{}'"
CONFIG_TOML = '[features]\nmulti_agent = true\n[hooks.state."/x/.codex/hooks.json:stop:0:0"]\ntrusted_hash = "sha256:abc"\n'


def terceiro(nome):
    return {"type": "command", "command": f"{nome}.sh"}


def importado(extra=None):
    """Como o Codex grava ao importar do Cursor: um grupo por handler, só `type` e `command`."""
    hooks = {ev: [{"hooks": [{"type": "command", "command": DO_CURSOR}]}] for ev in IMPORTADOS}
    hooks.update(extra or {})
    return {"hooks": hooks}


class Base(unittest.TestCase):
    def setUp(self):
        self.casa = Path(tempfile.mkdtemp(prefix="omhk")).resolve()
        self.addCleanup(shutil.rmtree, self.casa, ignore_errors=True)
        p = mock.patch.dict(os.environ, {
            "HOME": str(self.casa), "OMBRO_SCREEN_DIR": str(self.casa / ".ombro-screen"),
            "CODEX_HOME": str(self.casa / ".codex"), "CLAUDE_CONFIG_DIR": str(self.casa / ".claude")})
        p.start()
        self.addCleanup(p.stop)
        self.proteger()
        (self.casa / ".codex").mkdir()
        self.arq = self.casa / ".codex/hooks.json"
        self.toml = self.casa / ".codex/config.toml"
        self.toml.write_text(CONFIG_TOML, encoding="utf-8")
        self.toml_antes = (self.toml.read_bytes(), self.toml.stat().st_mtime_ns)
        self.addCleanup(self.conferir_toml)

    def no_teste(self, *caminhos):
        for caminho in caminhos:
            real = Path(os.path.realpath(caminho))
            if self.casa not in real.parents:
                raise AssertionError(f"fora da pasta do teste, nada foi feito: {real}")

    def proteger(self):
        """Antes de cada leitura ou gravação do instalador: o alvo e o arquivo real têm de estar na pasta do teste."""
        ler, gravar = integracoes.ler, integracoes.gravar_atomico

        def ler_no_teste(alvo):
            self.no_teste(alvo.arquivo, destino_real(alvo.arquivo))
            return ler(alvo)

        def gravar_no_teste(caminho, *a, **kw):
            self.no_teste(caminho, destino_real(caminho))
            return gravar(caminho, *a, **kw)

        for nome, funcao in (("ler", ler_no_teste), ("gravar_atomico", gravar_no_teste)):
            m = mock.patch.object(integracoes, nome, funcao)
            m.start()
            self.addCleanup(m.stop)
        for alvo in ALVOS.values():
            self.no_teste(alvo.arquivo, destino_real(alvo.arquivo))

    def conferir_toml(self):
        if self.toml.exists():
            self.assertEqual((self.toml.read_bytes(), self.toml.stat().st_mtime_ns), self.toml_antes, "config.toml mudou")

    def gravar(self, dados):
        self.arq.write_text(dados if isinstance(dados, str) else json.dumps(dados, indent=2) + "\n", encoding="utf-8")
        return self.arq.read_bytes()

    def dados(self):
        return json.loads(self.arq.read_text(encoding="utf-8"))

    def analise(self):
        return integracoes.analisar(ALVOS["codex"])

    def backups(self):
        return integracoes.backups("codex")

    def instalar(self, **kw):
        kw.setdefault("python", PY)
        return integracoes.instalar("codex", **kw)

    def confirmar(self):
        """Prévia e confirmação, como o app faz."""
        previa = self.instalar(dry_run=True)
        return self.instalar(esperado=previa.base)

    def esperado(self, evento):
        h = {"type": "command", "command": comando_do_hook("codex", PY)}
        h.update({"timeout": 3} if evento == "SessionEnd" else {"async": True})
        return h

    def handlers(self, evento):
        return [h for g in self.dados()["hooks"].get(evento, []) for h in g.get("hooks", [])]

    def recusa(self, trecho=""):
        antes = self.arq.read_bytes()
        for kw in ({"dry_run": True}, {}):
            with self.assertRaises(ErroIntegracao) as e:
                self.instalar(**kw)
            self.assertIn(trecho, str(e.exception))
        self.assertEqual(self.arq.read_bytes(), antes)
        self.assertEqual(self.backups(), [])


class Geracao(Base):
    def conferir_os_oito(self):
        h = self.dados()["hooks"]
        for ev in EVENTOS:
            nossos = [x for x in self.handlers(ev) if "ombro_hook.py" in x.get("command", "")]
            self.assertEqual(nossos, [self.esperado(ev)], ev)
        self.assertEqual({ev for ev, g in h.items() if "ombro_hook.py" in json.dumps(g)}, EVENTOS)
        self.assertNotIn("async", self.handlers("SessionEnd")[-1])
        self.assertEqual(self.analise().estado, "configured")

    def test_os_oito_eventos_sao_os_do_hook(self):
        self.assertEqual(set(ombro_hook.EVENTOS["codex"]), EVENTOS)
        self.assertEqual(set(FIXTURE), EVENTOS)

    def test_arquivo_ausente(self):
        r = self.instalar()
        self.assertTrue(r.mudou)
        self.assertEqual(self.arq.stat().st_mode & 0o777, 0o600)
        self.assertEqual(set(self.dados()), {"hooks"})  # o Codex recusa chaves desconhecidas no topo
        self.conferir_os_oito()

    def test_arquivo_vazio_e_hooks_vazio(self):
        for texto in ("", "  \n", '{\n  "hooks": {}\n}\n', "{}"):
            with self.subTest(texto=texto):
                self.gravar(texto)
                self.assertEqual(self.analise().estado, "not_configured")
                self.instalar()
                self.conferir_os_oito()

    def test_arquivo_invalido_nao_e_tocado(self):
        for texto in ("{", "[]", '{"hooks": []}', '{"hooks": {"Stop": {}}}', '{"hooks": {"Stop": [{"hooks": 1}]}}'):
            with self.subTest(texto=texto):
                self.gravar(texto)
                self.assertEqual(self.analise().estado, "invalid")
                self.recusa()

    def test_preview_nao_grava_e_repetir_nao_muda(self):
        antes = self.gravar({"hooks": {}})
        r = self.instalar(dry_run=True)
        self.assertTrue(r.mudou and r.base and "PostModelRequest" in r.diff)
        self.assertEqual((self.arq.read_bytes(), self.backups()), (antes, []))
        self.instalar(esperado=r.base)
        depois, backups = self.arq.read_bytes(), self.backups()
        de_novo = self.confirmar()
        self.assertFalse(de_novo.mudou)
        self.assertEqual((self.arq.read_bytes(), self.backups()), (depois, backups))

    def test_codex_home_proprio(self):
        outro = self.casa / "outro codex"
        outro.mkdir()
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(outro)}):
            self.instalar()
            self.assertEqual(self.analise().estado, "configured")
            self.assertEqual(CodexProvider().collect().integration, "ok")
        self.assertTrue((outro / "hooks.json").is_file())
        self.assertFalse(self.arq.exists())

    def test_terceiros_ordem_matchers_grupos_vazios_e_metadados(self):
        original = {
            "description": "meus hooks",
            "hooks": {
                "PreToolUse": [{"matcher": "Bash", "hooks": [terceiro("guarda")], "nota": "minha"}, {"hooks": []}],
                "Stop": [{"hooks": []}, {"hooks": [terceiro("a"), {**terceiro("b"), "statusMessage": "ação"}]}],
                "PostToolUse": [{"matcher": "Edit|Write", "hooks": []}, {"matcher": "Read", "hooks": [terceiro("c")]}],
                "SubagentStop": [],
                "Interrupt": [],
            },
        }
        self.gravar(original)
        self.instalar()
        novo = self.dados()
        self.assertEqual(novo["description"], "meus hooks")
        self.assertEqual(list(novo["hooks"])[:5], list(original["hooks"]))  # a ordem dos eventos fica
        for ev, grupos in original["hooks"].items():
            self.assertEqual(novo["hooks"][ev][:len(grupos)], grupos, ev)  # o que existia, igual e no lugar
        self.conferir_os_oito()
        integracoes.remover("codex")
        # uma lista de evento que estava vazia e recebeu o hook sai com ele (como nos outros agentes)
        del original["hooks"]["Interrupt"]
        self.assertEqual(self.dados(), original)

    def test_atualiza_a_entrada_antiga_no_mesmo_lugar(self):
        velho = {"type": "command", "command": "/usr/bin/python3 /velho/ombro_hook.py codex"}
        self.gravar({"hooks": {"Stop": [{"hooks": [terceiro("a"), velho, terceiro("b")]}]}})
        self.assertEqual(self.analise().estado, "partial")
        self.instalar()
        self.assertEqual(self.handlers("Stop"), [terceiro("a"), self.esperado("Stop"), terceiro("b")])


class ImportadasDoCursor(Base):
    def com_terceiros(self):
        dados = importado()
        for ev in IMPORTADOS:
            dados["hooks"][ev][0]["hooks"] = [terceiro("antes"), {"type": "command", "command": DO_CURSOR},
                                              terceiro("depois")]
        dados["hooks"]["PreToolUse"] = [{"matcher": "Bash", "hooks": [terceiro("guarda")]}]
        return dados

    def test_reconhecidas_aparecem_como_incompletas_e_nao_como_conflito(self):
        self.gravar(importado())
        a = self.analise()
        self.assertEqual((a.estado, sorted(a.importadas), a.ambiguos, a.presentes),
                         ("partial", sorted(IMPORTADOS), [], []))
        self.assertEqual(a.como_dict()["importadas"], a.importadas)

    def test_o_conteudo_exato_do_backup_do_discovery(self):
        texto = json.dumps(importado(), indent=2) + "\n"
        self.assertEqual(len(texto.encode()), 1087)  # os bytes reproduzidos no Discovery
        self.gravar(texto)
        self.assertEqual(self.analise().estado, "partial")

    def test_a_previa_mostra_a_troca_e_nao_grava(self):
        antes = self.gravar(self.com_terceiros())
        r = self.instalar(dry_run=True)
        self.assertIn("-            \"command\": \"/usr/bin/python3", r.diff)
        self.assertIn("ombro_hook.py codex || true", r.diff)
        self.assertIn("/hooks", r.nota)
        self.assertEqual((self.arq.read_bytes(), self.backups()), (antes, []))

    def test_sem_confirmar_a_previa_nada_muda(self):
        self.gravar(importado())
        antes = self.arq.read_bytes()
        with self.assertRaises(ErroIntegracao) as e:
            self.instalar()
        self.assertIn("--dry-run", str(e.exception))
        self.assertEqual((self.arq.read_bytes(), self.backups()), (antes, []))

    def test_confirmada_troca_no_lugar_e_preserva_os_terceiros(self):
        antes = self.gravar(self.com_terceiros())
        r = self.confirmar()
        for ev in IMPORTADOS:
            self.assertEqual(self.handlers(ev), [terceiro("antes"), self.esperado(ev), terceiro("depois")], ev)
        self.assertEqual(self.dados()["hooks"]["PreToolUse"], [{"matcher": "Bash", "hooks": [terceiro("guarda")]}])
        self.assertNotIn(" cursor ", self.arq.read_text())
        self.assertEqual(self.analise().estado, "configured")
        self.assertEqual(self.backups()[-1].read_bytes(), antes)
        self.assertIn("config.toml", r.nota)
        self.assertFalse(self.confirmar().mudou)

    def test_desfazer_devolve_os_bytes(self):
        antes = self.gravar(self.com_terceiros())
        self.confirmar()
        previa = integracoes.restaurar("codex", dry_run=True)
        integracoes.restaurar("codex", esperado=previa.base)
        self.assertEqual(self.arq.read_bytes(), antes)

    def test_remover_nao_apaga_as_importadas_sem_a_recuperacao(self):
        antes = self.gravar(importado())
        r = integracoes.remover("codex")
        self.assertFalse(r.mudou)
        self.assertIn("Cursor", r.nota)
        self.assertEqual(self.arq.read_bytes(), antes)

    def test_qualquer_outra_forma_continua_em_conflito(self):
        def com(mudar):
            dados = importado()
            mudar(dados["hooks"])
            return dados

        um = lambda h, ev="Stop": h[ev][0]["hooks"][0]
        casos = {
            "só três": lambda h: h.pop("Stop"),
            "um a mais": lambda h: h.update(PreToolUse=[{"hooks": [{"type": "command", "command": DO_CURSOR}]}]),
            "repetida": lambda h: h["Stop"].append({"hooks": [{"type": "command", "command": DO_CURSOR}]}),
            "comandos diferentes": lambda h: um(h).update(command=DO_CURSOR.replace("/usr/bin/python3", "/x/python3")),
            "com async": lambda h: um(h).update({"async": False}),
            "com timeout": lambda h: um(h).update(timeout=3),
            "com mensagem": lambda h: um(h).update(statusMessage="x"),
            "sem tipo": lambda h: um(h).pop("type"),
            "com matcher": lambda h: h["Stop"][0].update(matcher="*"),
            "sem o fallback": lambda h: [x[0]["hooks"][0].update(command="/usr/bin/python3 /x/ombro_hook.py cursor") for x in h.values()],
            "espaço a mais": lambda h: [x[0]["hooks"][0].update(command=DO_CURSOR.replace(" cursor", "  cursor")) for x in h.values()],
            "encadeado": lambda h: [x[0]["hooks"][0].update(command=DO_CURSOR + " && x") for x in h.values()],
            "relativo": lambda h: [x[0]["hooks"][0].update(command=DO_CURSOR.replace("/Applications/Ombro.app/Contents/Resources/backend/", "")) for x in h.values()],
            "do claude": lambda h: [x[0]["hooks"][0].update(command="/usr/bin/python3 /x/ombro_hook.py claude || true") for x in h.values()],
            "outro homônimo": lambda h: h.update(PreCompact=[{"hooks": [{"type": "command", "command": "cd /x && python3 ombro_hook.py codex"}]}]),
        }
        for nome, mudar in casos.items():
            with self.subTest(nome):
                self.gravar(com(mudar))
                a = self.analise()
                self.assertEqual((a.estado, a.importadas), ("conflict", []), nome)
                self.recusa("não reconhece")

    def test_formato_do_cursor_dentro_do_codex_e_conflito(self):
        self.gravar({"hooks": {"stop": [{"command": DO_CURSOR}]}})
        self.assertEqual(self.analise().estado, "conflict")
        self.recusa("não reconhece")

    def test_o_cursor_continua_como_antes(self):
        (self.casa / ".cursor").mkdir()
        integracoes.instalar("cursor", python=PY)
        a = integracoes.analisar(ALVOS["cursor"])
        self.assertEqual(a.estado, "configured")
        self.assertNotIn("importadas", a.como_dict())
        self.assertEqual(integracoes.instalar("cursor", dry_run=True).base, None)


class Matcher(Base):
    def restrito(self, evento="PostToolUse", matcher="Bash", junto=()):
        return {"hooks": {evento: [{"matcher": matcher, "hooks": [*junto, self.esperado(evento)]}]}}

    def completo_menos(self, evento, grupo):
        self.instalar()
        dados = self.dados()
        dados["hooks"][evento] = [grupo]
        self.gravar(dados)

    def test_restrito_nao_vale_como_global(self):
        self.completo_menos("PostToolUse", {"matcher": "Bash", "hooks": [self.esperado("PostToolUse")]})
        a = self.analise()
        self.assertEqual((a.estado, a.restritos), ("partial", ["PostToolUse"]))
        self.assertNotIn("PostToolUse", a.presentes)

    def test_instalar_move_para_um_grupo_global_e_mantem_o_do_terceiro(self):
        for junto in ((terceiro("a"),), ()):
            with self.subTest(junto=len(junto)):
                self.gravar(self.restrito(junto=junto))
                self.instalar()
                self.assertEqual(self.dados()["hooks"]["PostToolUse"],
                                 [{"matcher": "Bash", "hooks": list(junto)}, {"hooks": [self.esperado("PostToolUse")]}])
                self.assertEqual(self.analise().estado, "configured")

    def test_restrito_alem_do_global_e_retirado(self):
        self.instalar()
        dados = self.dados()
        dados["hooks"]["SessionStart"].append({"matcher": "resume", "hooks": [self.esperado("SessionStart")]})
        self.gravar(dados)
        self.assertEqual(self.analise().estado, "partial")
        self.instalar()
        self.assertEqual(self.handlers("SessionStart"), [self.esperado("SessionStart")])

    def test_matcher_que_pega_tudo_ou_que_o_codex_ignora_vale(self):
        for evento, matcher in (("PostToolUse", "*"), ("PostToolUse", ""), ("Stop", "Bash"), ("Interrupt", "x"),
                                ("UserPromptSubmit", "x"), ("PostModelRequest", "x")):
            with self.subTest(evento=evento, matcher=matcher):
                self.arq.unlink(missing_ok=True)
                self.completo_menos(evento, {"matcher": matcher, "hooks": [self.esperado(evento)]})
                self.assertEqual(self.analise().estado, "configured")
                self.assertFalse(self.instalar().mudou)

    def test_todos_os_eventos_com_matcher_do_codex(self):
        for evento in ("SessionStart", "SessionEnd", "PermissionRequest", "PostToolUse"):
            with self.subTest(evento):
                self.arq.unlink(missing_ok=True)
                self.completo_menos(evento, {"matcher": "x", "hooks": [self.esperado(evento)]})
                self.assertEqual(self.analise().restritos, [evento])


class Seguranca(Base):
    def test_mudou_entre_a_previa_e_a_confirmacao(self):
        self.gravar(importado())
        previa = self.instalar(dry_run=True)
        depois = self.gravar(importado({"PreToolUse": [{"hooks": [terceiro("novo")]}]}))
        with self.assertRaises(ErroIntegracao) as e:
            self.instalar(esperado=previa.base)
        self.assertIn("prévia", str(e.exception))
        self.assertEqual((self.arq.read_bytes(), self.backups()), (depois, []))

    def test_arquivo_criado_depois_da_previa(self):
        previa = self.instalar(dry_run=True)
        depois = self.gravar({"hooks": {"Stop": [{"hooks": [terceiro("x")]}]}})
        with self.assertRaises(ErroIntegracao):
            self.instalar(esperado=previa.base)
        self.assertEqual(self.arq.read_bytes(), depois)

    def test_outro_python_depois_da_previa(self):
        self.gravar({"hooks": {}})
        previa = self.instalar(dry_run=True)
        with self.assertRaises(ErroIntegracao):
            self.instalar(python="/outro/python3", esperado=previa.base)

    def test_remover_e_desfazer_tambem_conferem_a_previa(self):
        self.instalar()
        remover = integracoes.remover("codex", dry_run=True)
        dados = self.dados()
        dados["description"] = "mudou"
        antes = self.gravar(dados)
        with self.assertRaises(ErroIntegracao):
            integracoes.remover("codex", esperado=remover.base)
        self.assertEqual(self.arq.read_bytes(), antes)
        self.gravar({"hooks": {"Stop": [{"hooks": [terceiro("x")]}]}})
        self.instalar()  # cria um backup
        desfazer = integracoes.restaurar("codex", dry_run=True)
        antes = self.gravar({"hooks": {}})
        with self.assertRaises(ErroIntegracao):
            integracoes.restaurar("codex", esperado=desfazer.base)
        self.assertEqual(self.arq.read_bytes(), antes)

    def test_previa_so_existe_para_o_codex(self):
        (self.casa / ".claude").mkdir()
        self.assertIsNone(integracoes.instalar("claude", dry_run=True).base)
        with self.assertRaises(ErroIntegracao):
            integracoes.instalar("claude", esperado="0" * 64)

    def test_mudou_durante_a_gravacao(self):
        self.gravar({"hooks": {}})
        ler = integracoes.ler

        def ler_e_alguem_mexe(alvo):
            leitura = ler(alvo)
            self.arq.write_text('{"description": "outro", "hooks": {}}')
            return leitura

        with mock.patch("ombro.integracoes.ler", side_effect=ler_e_alguem_mexe), self.assertRaises(ErroIntegracao):
            self.instalar()
        self.assertEqual(self.dados()["description"], "outro")

    def test_troca_interrompida_deixa_o_original(self):
        antes = self.gravar(importado())
        previa = self.instalar(dry_run=True)
        with mock.patch("ombro.arquivos.os.replace", side_effect=OSError("disco")), self.assertRaises(ErroIntegracao):
            self.instalar(esperado=previa.base)
        self.assertEqual(self.arq.read_bytes(), antes)
        self.assertEqual(sorted(p.name for p in self.arq.parent.iterdir()), ["config.toml", "hooks.json"])

    def test_sem_backup_nao_grava(self):
        antes = self.gravar({"hooks": {}})
        with mock.patch("ombro.integracoes.fazer_backup", side_effect=OSError("cheio")), self.assertRaises(ErroIntegracao):
            self.instalar()
        self.assertEqual(self.arq.read_bytes(), antes)

    def test_cli_previa_e_confirmacao(self):
        self.gravar(importado())

        def rodar(*args):
            saida = io.StringIO()
            with redirect_stdout(saida):
                codigo = cli.main(["integrations", *args, "--json"])
            return codigo, json.loads(saida.getvalue())

        codigo, previa = rodar("install", "codex", "--dry-run", "--python", PY)
        self.assertEqual((codigo, len(previa["base"])), (0, 64))
        codigo, r = rodar("install", "codex", "--python", PY)
        self.assertEqual((codigo, r["ok"]), (1, False))
        codigo, r = rodar("install", "codex", "--python", PY, "--expect", "f" * 64)
        self.assertEqual((codigo, r["ok"]), (1, False))
        codigo, r = rodar("install", "codex", "--python", PY, "--expect", previa["base"])
        self.assertEqual((codigo, r["ok"], r["check"]["state"]), (0, True, "configured"))

    def falhar_a_conferencia(self, antes_de_falhar=lambda: None):
        analisar = integracoes.analisar

        def falsa(alvo, python=None, leitura=None, **kw):
            a = analisar(alvo, python, leitura, **kw)
            if leitura is not None and "ombro_hook.py codex" in leitura.texto:  # a releitura depois de gravar
                antes_de_falhar()
                a.erro = "simulado"
            return a

        return mock.patch("ombro.integracoes.analisar", side_effect=falsa)


class DepoisDeGravar(Base):
    """B-01: o Codex nunca é desfeito sozinho. Quem é dono do arquivo se prova pela assinatura do temporário do
    próprio Ombro, tirada antes da troca; o que outro programa gravar fica, e o erro diz como recuperar."""

    OUTRO = b'{"description": "gravado por outro programa", "hooks": {}}\n'
    falhar_a_conferencia = Seguranca.falhar_a_conferencia

    def preparar(self, existente=True):
        if existente:
            self.arq.write_bytes(b'{\r\n    "hooks": {}\r\n}\r\n')
        return self.arq.read_bytes() if existente else None

    def falhar(self, **kw):
        with self.assertRaises(ErroIntegracao) as e:
            self.instalar(**kw)
        return str(e.exception)

    def sem_temporarios(self):
        self.assertEqual([p.name for p in self.arq.parent.iterdir() if p.name.endswith(".tmp")], [])

    def externo(self, atomico=False):
        if atomico:
            tmp = self.arq.with_name("outro.novo")
            tmp.write_bytes(self.OUTRO)
            os.replace(tmp, self.arq)
        else:
            self.arq.write_bytes(self.OUTRO)

    # ---------- primeira janela: temporário pronto, troca ainda não feita ----------
    def editar_com_o_temporario_pronto(self, atomico):
        gravar = integracoes.gravar_atomico

        def com_terceiro(caminho, dados, **kw):
            avisar = kw.get("ao_preparar")
            self.assertIsNotNone(avisar, "o instalador precisa da assinatura do temporário")

            def preparado(assinado):
                avisar(assinado)
                self.externo(atomico)

            return gravar(caminho, dados, **{**kw, "ao_preparar": preparado})

        return mock.patch.object(integracoes, "gravar_atomico", com_terceiro)

    def test_externo_antes_da_troca_e_preservado(self):
        for existente in (True, False):
            for atomico in (False, True):
                with self.subTest(existente=existente, atomico=atomico):
                    self.arq.unlink(missing_ok=True)
                    self.preparar(existente)
                    with self.editar_com_o_temporario_pronto(atomico):
                        erro = self.falhar()
                    self.assertIn("mudou", erro)
                    self.assertIn("nada foi gravado", erro)
                    self.assertEqual(self.arq.read_bytes(), self.OUTRO)
                    self.sem_temporarios()

    # ---------- segunda janela: logo depois da troca ----------
    def editar_antes_de_a_gravacao_retornar(self, atomico):
        gravar, vezes = integracoes.gravar_atomico, []

        def com_terceiro(caminho, dados, **kw):
            r = gravar(caminho, dados, **kw)
            if not vezes:
                vezes.append(1)
                self.externo(atomico)
            return r

        return mock.patch.object(integracoes, "gravar_atomico", com_terceiro)

    def conferir_conflito(self, erro, existente):
        self.assertEqual(self.arq.read_bytes(), self.OUTRO, "a edição do outro programa foi apagada")
        self.assertIn("CONFLITO", erro)
        self.assertIn("não desfez", erro)
        if existente:
            self.assertIn(f"diff -- {self.backups()[-1]} {self.arq}", erro)
            self.assertIn("apaga a mudança", erro)
        else:
            self.assertIn("Antes não havia arquivo", erro)
            self.assertNotIn("cp -- ", erro)
            self.assertNotIn("rm ", erro)

    def test_externo_antes_de_a_gravacao_retornar(self):
        for existente in (True, False):
            for atomico in (False, True):
                with self.subTest(existente=existente, atomico=atomico):
                    self.arq.unlink(missing_ok=True)
                    self.preparar(existente)
                    with self.editar_antes_de_a_gravacao_retornar(atomico):
                        erro = self.falhar()
                    self.conferir_conflito(erro, existente)

    def test_externo_durante_a_conferencia_que_falha(self):
        for existente in (True, False):
            with self.subTest(existente=existente):
                self.arq.unlink(missing_ok=True)
                self.preparar(existente)
                with self.falhar_a_conferencia(self.externo):
                    erro = self.falhar()
                self.conferir_conflito(erro, existente)

    def test_externo_entre_a_releitura_e_o_fim_mesmo_com_conferencia_boa(self):
        analisar, feito = integracoes.analisar, []

        def boa_e_alguem_grava(alvo, python=None, leitura=None, **kw):
            a = analisar(alvo, python, leitura, **kw)
            if leitura is not None and "ombro_hook.py codex" in leitura.texto and not feito:
                feito.append(1)
                self.externo()
            return a

        self.preparar()
        with mock.patch("ombro.integracoes.analisar", side_effect=boa_e_alguem_grava):
            erro = self.falhar()
        self.conferir_conflito(erro, True)

    def test_a_propriedade_nao_vem_de_reler_o_destino(self):
        """Outro programa regrava os mesmos bytes: a conferência passa, mas o arquivo já não é o que o Ombro trocou."""
        gravar = integracoes.gravar_atomico

        def regrava_igual(caminho, dados, **kw):
            r = gravar(caminho, dados, **kw)
            self.arq.write_bytes(dados)
            os.utime(self.arq, ns=(1, 1))
            return r

        self.preparar()
        with mock.patch.object(integracoes, "gravar_atomico", regrava_igual):
            self.assertIn("CONFLITO", self.falhar())
        self.assertEqual(self.analise().estado, "configured")

    def test_arquivo_apagado_por_outro_logo_depois(self):
        original = self.preparar()
        gravar = integracoes.gravar_atomico

        def apaga(caminho, dados, **kw):
            r = gravar(caminho, dados, **kw)
            self.arq.unlink()
            return r

        with mock.patch.object(integracoes, "gravar_atomico", apaga):
            erro = self.falhar()
        self.assertIn("CONFLITO", erro)
        self.assertFalse(self.arq.exists())
        self.assertEqual(self.backups()[-1].read_bytes(), original)

    # ---------- sem concorrência: recuperação manual pelo backup ----------
    def sem_escritas_depois_de_falhar(self):
        gravar, destinos = integracoes.gravar_atomico, []

        def contar(caminho, dados, **kw):
            destinos.append(Path(caminho))
            return gravar(caminho, dados, **kw)

        return mock.patch.object(integracoes, "gravar_atomico", contar), destinos

    def test_conferencia_falha_nao_desfaz_e_a_instrucao_recupera_os_bytes(self):
        original = self.preparar()
        contagem, destinos = self.sem_escritas_depois_de_falhar()
        with contagem, self.falhar_a_conferencia():
            erro = self.falhar()
        self.assertEqual(destinos, [self.arq])  # uma gravação só: nada foi desfeito
        self.assertNotEqual(self.arq.read_bytes(), original)
        self.assertNotIn("CONFLITO", erro)
        self.assertNotIn("nada foi gravado", erro)
        self.assertIn("foi gravado", erro)
        comando = shlex.split(erro[erro.index("cp -- "):])[:4]
        origem, destino = Path(comando[2]), Path(comando[3])
        self.no_teste(origem, destino)
        self.assertEqual((origem, destino), (self.backups()[-1], self.arq))
        shutil.copyfile(origem, destino)  # o que a instrução manda fazer
        self.assertEqual(self.arq.read_bytes(), original)

    def test_conferencia_falha_sem_arquivo_antes_nao_apaga(self):
        contagem, destinos = self.sem_escritas_depois_de_falhar()
        with contagem, self.falhar_a_conferencia():
            erro = self.falhar()
        self.assertTrue(self.arq.is_file())
        self.assertEqual((destinos, self.backups()), ([self.arq], []))
        self.assertIn("Antes não havia arquivo", erro)
        self.assertIn(f"rm -i -- {self.arq}", erro)

    def test_gravacao_que_nao_confere_o_conteudo_inteiro(self):
        self.gravar({"hooks": {"Stop": [{"hooks": [terceiro("x")]}]}})
        antes = self.arq.read_bytes()
        gravar = integracoes.gravar_atomico

        def perde_um_terceiro(caminho, dados, **kw):
            return gravar(caminho, dados.replace(b"x.sh", b"y.sh"), **kw)

        with mock.patch.object(integracoes, "gravar_atomico", perde_um_terceiro):
            erro = self.falhar()
        self.assertIn(b"y.sh", self.arq.read_bytes())
        self.assertIn("cp -- ", erro)
        self.assertEqual(self.backups()[-1].read_bytes(), antes)

    def test_remover_segue_a_mesma_regra(self):
        self.instalar()
        instalado = self.arq.read_bytes()
        with self.editar_antes_de_a_gravacao_retornar(False), self.assertRaises(ErroIntegracao) as e:
            integracoes.remover("codex")
        self.assertIn("CONFLITO", str(e.exception))
        self.assertEqual(self.arq.read_bytes(), self.OUTRO)
        self.assertEqual(self.backups()[-1].read_bytes(), instalado)

    def test_caminho_com_espaco_na_instrucao(self):
        outro = self.casa / "pasta do codex"
        outro.mkdir()
        (outro / "hooks.json").write_text('{"hooks": {}}')
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(outro)}), self.falhar_a_conferencia():
            erro = self.falhar()
        comando = shlex.split(erro[erro.index("cp -- "):])[:4]
        self.assertEqual(Path(comando[3]), outro / "hooks.json")

    def test_sucesso_continua_idempotente(self):
        self.preparar()
        self.confirmar()
        depois, quantos = self.arq.read_bytes(), len(self.backups())
        self.assertFalse(self.confirmar().mudou)
        self.assertEqual((self.arq.read_bytes(), len(self.backups())), (depois, quantos))

    def test_assinatura_preparada_e_a_do_arquivo_trocado(self):
        alvo, vistas = self.casa / "alvo.json", []
        self.assertEqual(gravar_atomico(alvo, b"um", ao_preparar=vistas.append), alvo)
        self.assertEqual(vistas, [assinatura(alvo)])
        self.assertEqual(gravar_atomico(alvo, b"dois"), alvo)  # sem o argumento, nada muda para os outros


class HookNosOitoEventos(Base):
    def rodar(self, comando, entrada):
        return subprocess.run(["/bin/sh", "-c", comando], input=json.dumps(entrada).encode(), capture_output=True,
                              env={**os.environ, "PATH": "/usr/bin:/bin"}, timeout=20)

    def test_cada_evento_sai_com_zero_sem_nada_no_stdout_e_sem_conteudo(self):
        caixa = self.casa / ".ombro-screen/eventos"
        for nome, caso in FIXTURE.items():
            with self.subTest(nome):
                self.assertLessEqual(set(caso["obrigatorios"]), set(caso["entrada"]))
                r = self.rodar(comando_do_hook("codex", PY), caso["entrada"])
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))
                arquivos = sorted(caixa.glob("*.json"))
                texto = arquivos[-1].read_text()
                registro = json.loads(texto)
                self.assertEqual((registro["provider"], registro["event"], registro["session"], registro["project"],
                                  registro["detail"]), ("codex", nome, "sessao-1", "projeto-demo", caso["detalhe"]))
                self.assertNotIn("SEGREDO", texto)
        self.assertEqual(len(list(caixa.glob("*.json"))), 8)

    def test_hook_sumido_continua_inofensivo(self):
        r = self.rodar(comando_do_hook("codex", PY).replace(str(HOOK), str(self.casa / "sumiu/ombro_hook.py")), {})
        self.assertEqual((r.returncode, r.stdout), (0, b""))

    def test_do_hook_ao_provider(self):
        self.instalar()
        p = CodexProvider()
        esperado = {"SessionStart": (Activity.IDLE, Attention.NONE), "UserPromptSubmit": (Activity.WORKING, Attention.NONE),
                    "PermissionRequest": (Activity.WORKING, Attention.WAITING_APPROVAL),
                    "PostToolUse": (Activity.WORKING, Attention.NONE), "PostModelRequest": (Activity.WORKING, Attention.ERROR),
                    "Stop": (Activity.IDLE, Attention.ERROR), "Interrupt": (Activity.IDLE, Attention.NONE), "SessionEnd": None}
        caixa = CaixaDeEventos(self.casa / ".ombro-screen/eventos")
        for nome, estado in esperado.items():
            with self.subTest(nome):
                self.rodar(comando_do_hook("codex", PY), FIXTURE[nome]["entrada"])
                eventos = caixa.ler()
                p.receber(eventos)
                caixa.confirmar(eventos)
                sessoes = p.collect().sessions
                self.assertEqual((sessoes[0].activity, sessoes[0].attention) if sessoes else None, estado)


class EstadoNoDaemon(Base):
    def provider(self):
        self.agora = 0.0
        p = CodexProvider(monotonic=lambda: self.agora)
        p.apps = ()
        return p

    def evento(self, p):
        from datetime import datetime

        from core.caixa import EventoLocal

        p.receber([EventoLocal("codex", "s", "UserPromptSubmit", datetime.now(), "demo", None)])

    def integridade(self, p):
        s = p.collect()
        return s.integration, s.condition_detail

    def test_configurado_orienta_o_hooks_so_ate_o_primeiro_evento(self):
        self.instalar()
        p = self.provider()
        integracao, detalhe = self.integridade(p)
        self.assertEqual(integracao, "ok")
        self.assertIn("nenhum evento do Codex", detalhe)
        self.assertIn("/hooks", detalhe)
        self.assertNotIn("confiad", detalhe.lower())
        self.evento(p)
        self.assertEqual(self.integridade(p), ("ok", None))

    def test_quebrado_nunca_e_saudavel_mesmo_com_cache_e_atividade(self):
        self.instalar()
        bom = self.arq.read_bytes()
        p = self.provider()
        self.evento(p)
        self.assertEqual(p.collect().integration, "ok")
        incompleto = self.dados()
        del incompleto["hooks"]["Stop"]
        casos = {"incompletos": incompleto, "importados do Cursor": importado(),
                 "em conflito": {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "cd /x && python3 ombro_hook.py codex"}]}]}},
                 "num arquivo inválido": "{"}
        for trecho, conteudo in casos.items():
            with self.subTest(trecho):
                self.arq.write_bytes(bom)
                self.assertEqual(p.collect().integration, "ok")
                self.gravar(conteudo)  # o relógio não anda: nada de cache de um minuto para a integridade
                integracao, detalhe = self.integridade(p)
                self.assertEqual(integracao, "not_configured")
                self.assertIn(trecho, detalhe)
        self.assertTrue(p.collect().sessions)  # a atividade observada continua; o que não é saudável é a integração
        self.arq.write_bytes(bom)
        self.assertEqual(p.collect().integration, "ok")

    def test_conflito_sem_sessoes_aparece_como_nao_configurado(self):
        self.gravar("{")
        p = self.provider()
        s = p.collect()
        self.assertEqual(resumir_provider("codex", "Codex", s, s.sessions).estado, "nao_configurado")

    def test_citar_o_script_nao_basta(self):
        self.gravar({"hooks": {}})
        self.toml.write_text("# ombro_hook.py citado num comentário\n", encoding="utf-8")
        self.toml_antes = (self.toml.read_bytes(), self.toml.stat().st_mtime_ns)
        p = self.provider()
        with mock.patch("providers.codex_cli.localizar", return_value=None):
            self.assertEqual(p.collect().integration, "not_installed")

    def test_hooks_de_projeto_com_eventos_continuam_ok(self):
        p = self.provider()
        self.evento(p)
        self.assertEqual(self.integridade(p), ("ok", None))

    @unittest.skipIf(os.geteuid() == 0, "root lê tudo")
    def test_sem_permissao_de_leitura_nao_e_saudavel(self):
        self.instalar()
        p = self.provider()
        self.evento(p)
        for alvo, modo, volta in ((self.arq, 0o000, 0o600), (self.arq.parent, 0o000, 0o700)):
            with self.subTest(alvo.name):
                os.chmod(alvo, modo)
                try:
                    self.assertEqual(p.collect().integration, "not_configured")
                finally:
                    os.chmod(alvo, volta)
        self.assertEqual(p.collect().integration, "ok")

    def test_a_integridade_nao_procura_a_cli_a_cada_coleta(self):
        self.instalar()
        p = self.provider()
        with mock.patch("providers.codex_cli.localizar", side_effect=AssertionError("procurou")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("executou")):
            for self.agora in (0.0, 70.0, 140.0):
                self.assertEqual(p.collect().integration, "ok")


class DaemonEDoctor(Base):
    """O que o ombrod publica (providers.list, health) e o que o doctor diz, antes e depois de cada mudança."""

    def montar(self):
        from config import OmbroConfig
        from core.monitor import Monitor
        from ombro.daemon import Daemon

        self.monitor = Monitor.montar([CodexProvider()], eventos=self.casa / ".ombro-screen/eventos")
        self.addCleanup(self.monitor.fechar)
        d = Daemon(OmbroConfig(demo=True))
        d.app = SimpleNamespace(monitor=self.monitor, avatares_resolvidos=dict, coletado_em=None, cfg=d.cfg)
        d._reavaliar = lambda: None
        d._display = lambda: {"connection": "connected"}
        return d

    def retrato(self, d):
        self.monitor.atualizar_todos()
        d._publicar()
        p = next(x for x in d.publicado["providers"] if x["id"] == "codex")
        return p, d.saude()["components"]["provider.codex"]

    def hook(self, nome):
        subprocess.run(["/bin/sh", "-c", comando_do_hook("codex", PY)], input=json.dumps(FIXTURE[nome]["entrada"]).encode(),
                       check=True, capture_output=True, timeout=20)

    def test_antes_e_depois(self):
        self.gravar(importado())
        d = self.montar()
        p, saude = self.retrato(d)
        self.assertEqual((p["integration"], p["state"], saude["status"], saude["state"]),
                         ("not_configured", "nao_configurado", "unavailable", "not_configured"))
        self.confirmar()
        p, saude = self.retrato(d)
        self.assertEqual((p["integration"], saude["status"]), ("ok", "healthy"))
        self.assertIn("/hooks", p["condition_detail"])
        self.hook("UserPromptSubmit")
        p, _ = self.retrato(d)
        self.assertEqual((p["integration"], p["working"], p["condition_detail"]), ("ok", 1, None))
        dados = self.dados()
        del dados["hooks"]["Stop"]
        self.gravar(dados)
        p, saude = self.retrato(d)
        self.assertEqual((p["integration"], p["sessions"], saude["status"], saude["state"]),
                         ("not_configured", 1, "unavailable", "not_configured"))
        self.assertIn("incompletos", p["condition_detail"])

    def doutor(self, provider=None):
        from ombro import doctor
        from providers import codex_cli

        def ipc(metodo, params=None):
            return {"providers": [provider] if provider else []}

        amb = doctor.Ambiente(ipc=ipc, executar=lambda a: None,
                              sondar_codex=lambda: codex_cli.Sondagem(codex_cli.CONFIRMADA, "codex-cli 0.172.0", "nvm"))
        with mock.patch("shutil.which", return_value=None):
            return next(v for v in doctor.agentes(amb, {} if provider else None) if v.id == "provider.codex")

    def test_doctor_nas_importadas_manda_ver_a_previa(self):
        self.gravar(importado())
        v = self.doutor()
        self.assertEqual(v.status, "WARN")
        self.assertIn("importados do Cursor", v.mensagem)
        self.assertIn("install codex --dry-run", v.acao)

    def test_doctor_orienta_o_hooks_sem_evento_observado(self):
        self.instalar()
        sem = self.doutor({"id": "codex", "enabled": True})
        self.assertEqual(sem.status, "PASS")
        self.assertIn("nenhum evento do Codex observado", sem.mensagem)
        self.assertIn("/hooks", sem.mensagem)
        com = self.doutor({"id": "codex", "enabled": True, "last_event_at": "2026-11-30T10:00:00"})
        self.assertNotIn("/hooks", com.mensagem)
        self.assertNotIn("/hooks", self.doutor({"id": "codex", "enabled": False}).mensagem)
        parado = self.doutor()
        self.assertNotIn("nenhum evento", parado.mensagem)  # sem o ombrod não se sabe o que foi observado


if __name__ == "__main__":
    unittest.main()
