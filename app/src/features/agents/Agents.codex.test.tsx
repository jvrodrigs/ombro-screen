// A página Agentes com a CLI do Codex: presença e versão vêm de duas leituras (integrações e doctor), que precisam
// ser refeitas juntas, e "encontrada com falha" não é o mesmo que "ausente" nem que uma versão confirmada.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { createMockApi } from "../../services/mock";
import { fakeApi, renderApp } from "../../test/render";
import type { OmbroApi } from "../../services/api";
import type { IntegrationCheck } from "../../types/ombro";

type Doctor = Awaited<ReturnType<OmbroApi["doctorRun"]>>;
type Lista = Awaited<ReturnType<OmbroApi["integrationsList"]>>;

const mock = createMockApi();

async function lista(codex: Partial<IntegrationCheck>): Promise<Lista> {
  const l = await mock.integrationsList();
  const integrations = l.result.integrations.map((c) => (c.provider === "codex" ? { ...c, ...codex } : c));
  return { ...l, result: { ...l.result, integrations } };
}

async function doctor(details: Record<string, unknown>): Promise<Doctor> {
  const d = await mock.doctorRun();
  const check = { id: "provider.codex", category: "providers", status: "WARN" as const, title: "Codex", message: "", action: null, details };
  return { ...d, result: { ...d.result, checks: [...d.result.checks.filter((c) => c.id !== "provider.codex"), check] } };
}

const confirmada = (version: string) => ({ version, binary: "confirmed" });

async function cartao() {
  return await screen.findByRole("region", { name: "Codex" });
}

/** O valor ao lado do rótulo no cartão. */
function valor(c: HTMLElement, rotulo: string): string {
  return within(c).getByText(rotulo, { exact: true }).nextElementSibling?.textContent ?? "";
}

describe("Agentes: CLI do Codex", () => {
  it("Conferir de novo relê a presença e a versão juntas", async () => {
    let instalado = false;
    const api = fakeApi({
      integrationsList: () => lista({ instalado }),
      doctorRun: () => doctor(instalado ? confirmada("codex-cli 0.172.0") : { version: null, binary: "absent" }),
    });
    renderApp(api, "agents");
    const c = await cartao();
    await waitFor(() => expect(valor(c, "Instalado")).toBe("Não encontrado neste Mac"));
    expect(valor(c, "Versão")).toBe("—");

    instalado = true;
    await userEvent.click(screen.getByRole("button", { name: "Conferir de novo" }));
    await waitFor(() => expect(valor(c, "Versão")).toBe("codex-cli 0.172.0"));
    expect(valor(c, "Instalado")).toBe("Sim");
    expect(api.doctorRun).toHaveBeenCalledTimes(2);
  });

  it("Conferir do cartão também relê a versão", async () => {
    let versao = "codex-cli 0.171.0";
    const api = fakeApi({
      integrationsList: () => lista({ instalado: true, state: "partial" }),
      doctorRun: () => doctor(confirmada(versao)),
    });
    renderApp(api, "agents");
    const c = await cartao();
    await waitFor(() => expect(valor(c, "Versão")).toBe("codex-cli 0.171.0"));
    versao = "codex-cli 0.172.0";
    await userEvent.click(within(c).getByRole("button", { name: "Conferir" }));
    await waitFor(() => expect(valor(c, "Versão")).toBe("codex-cli 0.172.0"));
  });

  it("encontrada com falha não é ausente nem versão confirmada", async () => {
    renderApp(
      fakeApi({
        integrationsList: () => lista({ instalado: true }),
        doctorRun: () => doctor({ version: null, binary: "failed", binary_reason: "node_missing" }),
      }),
      "agents",
    );
    const c = await cartao();
    await waitFor(() => expect(valor(c, "Versão")).toBe("Não confirmada (a CLI falhou)"));
    expect(valor(c, "Instalado")).toBe("Sim");
  });

  it("não mostra uma versão antiga quando a nova leitura do doctor falha", async () => {
    let falhar = false;
    const api = fakeApi({
      integrationsList: () => lista({ instalado: true }),
      doctorRun: () => (falhar ? Promise.reject(new Error("demorou")) : doctor(confirmada("codex-cli 0.172.0"))),
    });
    renderApp(api, "agents");
    const c = await cartao();
    await waitFor(() => expect(valor(c, "Versão")).toBe("codex-cli 0.172.0"));
    falhar = true;
    await userEvent.click(screen.getByRole("button", { name: "Conferir de novo" }));
    await waitFor(() => expect(valor(c, "Versão")).toBe("—"));
  });

  it("enquanto relê, não mostra a versão anterior", async () => {
    let soltar: (d: Doctor) => void = () => undefined;
    let primeira = true;
    const api = fakeApi({
      integrationsList: () => lista({ instalado: true }),
      doctorRun: () => {
        if (primeira) {
          primeira = false;
          return doctor(confirmada("codex-cli 0.172.0"));
        }
        return new Promise<Doctor>((r) => (soltar = r));
      },
    });
    renderApp(api, "agents");
    const c = await cartao();
    await waitFor(() => expect(valor(c, "Versão")).toBe("codex-cli 0.172.0"));
    await userEvent.click(screen.getByRole("button", { name: "Conferir de novo" }));
    await waitFor(() => expect(valor(c, "Versão")).toBe("conferindo…"));
    soltar(await doctor(confirmada("codex-cli 0.173.0")));
    await waitFor(() => expect(valor(c, "Versão")).toBe("codex-cli 0.173.0"));
  });

  it("uma resposta antiga que chega atrasada não vence a mais nova", async () => {
    const pendentes: ((d: Doctor) => void)[] = [];
    const api = fakeApi({
      integrationsList: () => lista({ instalado: true, state: "partial" }),
      doctorRun: () => new Promise<Doctor>((r) => pendentes.push(r)),
    });
    renderApp(api, "agents");
    const c = await cartao();
    await userEvent.click(await within(c).findByRole("button", { name: "Conferir" }));
    await waitFor(() => expect(pendentes).toHaveLength(2));
    pendentes[1]!(await doctor(confirmada("codex-cli 0.172.0")));
    await waitFor(() => expect(valor(c, "Versão")).toBe("codex-cli 0.172.0"));
    pendentes[0]!(await doctor({ version: null, binary: "absent" }));
    await new Promise((r) => setTimeout(r, 20));
    expect(valor(c, "Versão")).toBe("codex-cli 0.172.0");
  });
});
