// Hooks do Codex no app: confirmar exatamente a prévia, recuperar as entradas importadas do Cursor, orientar o
// /hooks sem afirmar confiança e nunca mostrar como saudável uma integração quebrada.
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { createMockApi, mockProviders, mockSnapshot } from "../../services/mock";
import { fakeApi, renderApp } from "../../test/render";
import type { OmbroApi } from "../../services/api";
import type { IntegrationCheck, IntegrationRunResult, ProviderInfo } from "../../types/ombro";
import { ProviderCard } from "../dashboard/ProviderCard";
import { providerBadge } from "../../lib/format";

const mock = createMockApi();
const BASE = "a".repeat(64);
const IMPORTADAS = ["SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"];

async function lista(codex: Partial<IntegrationCheck>) {
  const l = await mock.integrationsList();
  const integrations = l.result.integrations.map((c) =>
    c.provider === "codex" ? { ...c, instalado: true, existe: true, presentes: [], desatualizados: [], ambiguos: [], sobrando: [], ...codex } : c,
  );
  return { ...l, result: { ...l.result, integrations } };
}

const resposta = (dry: boolean, extra: Partial<Extract<IntegrationRunResult, { ok: true }>> = {}) => ({
  exit_code: 0,
  result: {
    ok: true as const,
    provider: "codex" as const,
    action: "install",
    file: "~/.codex/hooks.json",
    changed: true,
    dry_run: dry,
    diff: '-"command": "x cursor"\n+"command": "x codex"\n',
    backup: dry ? null : "~/.ombro-screen/backups/x.bak",
    check: null,
    note: "O Ombro não altera o config.toml: revise os hooks novos no Codex (/hooks).",
    base: BASE,
    ...extra,
  },
});

const codex = (extra: Partial<ProviderInfo>): ProviderInfo => ({ ...mockProviders().find((p) => p.id === "codex")!, ...extra });
const cartao = () => screen.findByRole("region", { name: "Codex" });

function comProvider(p: ProviderInfo, over: Partial<OmbroApi>) {
  const base = mockSnapshot();
  const snapshot = { ...base, providers: { ...base.providers!, providers: base.providers!.providers.map((x) => (x.id === "codex" ? p : x)) } };
  return fakeApi({ getSnapshot: () => Promise.resolve(snapshot), onSnapshot: () => Promise.resolve(() => undefined), ...over });
}

describe("Agentes: hooks do Codex", () => {
  it("explica as entradas importadas e confirma exatamente a prévia", async () => {
    const api = fakeApi({
      integrationsList: () => lista({ state: "partial", importadas: IMPORTADAS }),
      integrationRun: (_p, _a, dry) => Promise.resolve(resposta(dry)),
    });
    renderApp(api, "agents");
    const c = await cartao();
    expect(await within(c).findByText("Hooks importados do Cursor")).toBeInTheDocument();
    expect(within(c).queryByRole("button", { name: "Remover" })).not.toBeInTheDocument();

    await userEvent.click(within(c).getByRole("button", { name: "Reparar integração" }));
    const janela = await screen.findByRole("dialog");
    expect(await within(janela).findByText(/x cursor/)).toBeInTheDocument();
    expect(within(janela).getByText(/config\.toml/)).toBeInTheDocument();
    expect(api.integrationRun).toHaveBeenCalledTimes(1);
    await userEvent.click(within(janela).getByRole("button", { name: "Instalar integração" }));
    await waitFor(() => expect(api.integrationRun).toHaveBeenLastCalledWith("codex", "install", false, BASE));
  });

  it("uma prévia vencida não altera nada e dá para tentar de novo", async () => {
    const api = fakeApi({
      integrationsList: () => lista({ state: "partial", presentes: ["Stop"] }),
      integrationRun: (_p, _a, dry) =>
        Promise.resolve(
          dry ? resposta(true) : { exit_code: 1, result: { ok: false as const, provider: "codex" as const, action: "install", error: "não é mais o da prévia" } },
        ),
    });
    renderApp(api, "agents");
    const c = await cartao();
    await userEvent.click(await within(c).findByRole("button", { name: "Reparar integração" }));
    const janela = await screen.findByRole("dialog");
    await userEvent.click(await within(janela).findByRole("button", { name: "Instalar integração" }));
    expect(await within(janela).findByText("não é mais o da prévia")).toBeInTheDocument();
    expect(within(janela).getByText("Nada foi alterado")).toBeInTheDocument();
    await userEvent.click(within(janela).getByRole("button", { name: "Tentar de novo" }));
    await waitFor(() => expect(api.integrationRun).toHaveBeenLastCalledWith("codex", "install", true));
  });

  it("avisa quando o hook está preso a um matcher", async () => {
    renderApp(fakeApi({ integrationsList: () => lista({ state: "partial", restritos: ["PostToolUse"] }) }), "agents");
    const c = await cartao();
    expect(await within(c).findByText(/matcher.*PostToolUse|PostToolUse.*matcher/)).toBeInTheDocument();
    expect(within(c).getByRole("button", { name: "Reparar integração" })).toBeInTheDocument();
  });

  it("em conflito não oferece reparo", async () => {
    renderApp(fakeApi({ integrationsList: () => lista({ state: "conflict", ambiguos: ["Stop"] }) }), "agents");
    const c = await cartao();
    expect(await within(c).findByText("Conflito")).toBeInTheDocument();
    expect(within(c).queryByRole("button", { name: /Reparar|Instalar integração/ })).not.toBeInTheDocument();
  });

  it("mostra a orientação do daemon sem inventar confiança", async () => {
    const detalhe = "Hooks configurados; nenhum evento do Codex observado desde que o monitoramento iniciou. Confira os hooks no Codex (/hooks).";
    renderApp(comProvider(codex({ enabled: true, integration: "ok", state: "sem_sessoes", condition: null, condition_detail: detalhe }), { integrationsList: () => lista({ state: "configured" }) }), "agents");
    const c = await cartao();
    expect(await within(c).findByText(detalhe)).toBeInTheDocument();
    expect(within(c).queryByText(/confiad|confiáve/i)).not.toBeInTheDocument();
  });
});

describe("o estado do Codex nunca parece saudável quando a integração está quebrada", () => {
  const quebrado = codex({
    enabled: true,
    installed: true,
    integration: "not_configured",
    state: "ocioso",
    sessions: 1,
    condition: null,
    condition_detail: "Os hooks do Ombro no Codex estão incompletos ou desatualizados. Confira em Agentes.",
  });

  it("o selo diz que há problema, mesmo com atividade anterior", () => {
    expect(providerBadge(quebrado)).toEqual({ label: "Integração com problema", tone: "warning" });
    expect(providerBadge({ ...quebrado, integration: "ok" }).label).toBe("Ocioso");
    expect(providerBadge({ ...quebrado, enabled: false }).label).toBe("Desligado");
    expect(providerBadge({ ...quebrado, condition_detail: null, state: "nao_configurado" }).label).toBe("Integração não instalada");
  });

  it("o cartão do Painel mostra o problema e não a frase de integração ausente", () => {
    render(<ProviderCard p={quebrado} />);
    const c = screen.getByRole("region", { name: "Codex" });
    expect(within(c).getByText("Integração com problema")).toBeInTheDocument();
    expect(within(c).getByText(/incompletos ou desatualizados/)).toBeInTheDocument();
    expect(within(c).queryByText(/sem a integração do Ombro/)).not.toBeInTheDocument();
    expect(within(c).queryByText("Ocioso")).not.toBeInTheDocument();
  });

  it("os outros agentes sem integração seguem como antes", () => {
    const cursor = { ...mockProviders().find((p) => p.id === "cursor")!, enabled: true, installed: true, integration: "not_configured" as const, state: "nao_configurado" as const, condition_detail: null };
    render(<ProviderCard p={cursor} />);
    expect(screen.getByText(/sem a integração do Ombro/)).toBeInTheDocument();
    expect(screen.getByText("Integração não instalada")).toBeInTheDocument();
  });
});
