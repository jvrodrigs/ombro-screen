import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fakeApi, renderApp } from "../../test/render";
import { createMockApi, mockSchema } from "../../services/mock";
import type { OmbroApi } from "../../services/api";
import type { ConfigValue } from "../../types/ombro";

const grupo = () => screen.findByRole("group", { name: "Agentes visíveis" });
const caixa = async (nome: string) => within(await grupo()).getByRole("checkbox", { name: nome });
const foco = () => screen.getByLabelText("Agente em foco") as HTMLSelectElement;
const opcoesDoFoco = () => [...foco().options].map((o) => o.textContent);
const conjunto = (...v: string[]) =>
  Object.fromEntries(["claude", "codex", "cursor", "opencode"].map((p) => [`multi_${p}`, v.includes(p)]));

/** O mock já no Multiagente (os controles dele só aparecem nesse layout), com um conjunto e outras preferências. */
async function apiCom(mudancas: Record<string, ConfigValue> = {}, over: Partial<OmbroApi> = {}) {
  const base = createMockApi();
  await base.configUpdate({ layout: "multiagente", ...mudancas }, true);
  return fakeApi({ configGet: base.configGet, configUpdate: base.configUpdate, ...over });
}

describe("agentes visíveis no Multiagente", () => {
  it("mostra os quatro, marcados como o ombrod confirmou, e manda as quatro chaves juntas", async () => {
    const api = await apiCom();
    renderApp(api, "appearance");
    for (const nome of ["Claude Code", "Codex", "Cursor", "OpenCode"]) expect(await caixa(nome)).toBeChecked();
    await userEvent.click(await caixa("Codex"));
    await waitFor(async () => expect(await caixa("Codex")).not.toBeChecked());
    expect(api.configUpdate).toHaveBeenLastCalledWith(conjunto("claude", "cursor", "opencode"), true);
    await userEvent.click(await caixa("Codex"));
    await waitFor(async () => expect(await caixa("Codex")).toBeChecked());
    expect(api.configUpdate).toHaveBeenLastCalledWith(conjunto("claude", "codex", "cursor", "opencode"), true);
  });

  it("não deixa desmarcar o último e diz por quê", async () => {
    const api = await apiCom(conjunto("cursor"));
    renderApp(api, "appearance");
    expect(await caixa("Cursor")).toBeChecked();
    expect(await caixa("Cursor")).toBeDisabled();
    expect(await caixa("Codex")).toBeEnabled();
    expect(screen.getByText("Pelo menos um agente precisa aparecer.")).toBeInTheDocument();
    await userEvent.click(await caixa("Cursor"));
    expect(api.configUpdate).not.toHaveBeenCalled();
  });

  it("se o ombrod recusa, a marcação não muda e o erro aparece", async () => {
    const api = await apiCom({}, { configUpdate: () => Promise.reject({ kind: "validation", message: "não consegui gravar" }) });
    renderApp(api, "appearance");
    await userEvent.click(await caixa("Codex"));
    expect(await screen.findByRole("alert")).toHaveTextContent("não consegui gravar");
    expect(await caixa("Codex")).toBeChecked();
  });

  it("diz quem está indisponível, sem desmarcar", async () => {
    renderApp(await apiCom(), "appearance");
    expect(await within(await grupo()).findByText("integração não configurada")).toBeInTheDocument(); // o Cursor do mock
    expect(await caixa("Cursor")).toBeChecked();
  });

  it("um ombrod sem estas chaves não mostra o controle", async () => {
    const antigo = { ...mockSchema, options: mockSchema.options.filter((o) => !o.key.startsWith("multi_")) };
    renderApp(await apiCom({}, { configSchema: () => Promise.resolve(antigo) }), "appearance");
    await screen.findByLabelText("Agente em foco");
    await waitFor(() => expect(opcoesDoFoco()).toHaveLength(5));
    expect(screen.queryByRole("group", { name: "Agentes visíveis" })).toBeNull();
  });
});

describe("foco do Multiagente", () => {
  it("oferece o automático e só os visíveis", async () => {
    renderApp(await apiCom(conjunto("codex", "cursor")), "appearance");
    await grupo();
    await waitFor(() => expect(opcoesDoFoco()).toEqual(["Automático", "Codex", "Cursor"]));
    expect(foco().value).toBe("");
  });

  it("um foco fora dos visíveis continua escolhido, com aviso", async () => {
    renderApp(await apiCom({ ...conjunto("cursor"), foco: "codex" }), "appearance");
    await grupo();
    await waitFor(() => expect(foco().value).toBe("codex"));
    expect(opcoesDoFoco()).toEqual(["Automático", "Cursor", "Codex (fora dos visíveis)"]);
    expect(screen.getByText(/não está entre os agentes visíveis/)).toBeInTheDocument();
  });

  it("um foco indisponível diz que a telinha mostra a condição", async () => {
    renderApp(await apiCom({ foco: "cursor" }), "appearance");
    expect(await screen.findByText(/a telinha mostra a condição, sem trocar de agente/)).toBeInTheDocument();
  });
});
