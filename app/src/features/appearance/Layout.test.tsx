import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fakeApi, renderApp } from "../../test/render";
import { createMockApi, mockSchema } from "../../services/mock";
import type { OmbroApi } from "../../services/api";
import type { ConfigUpdateResult, ConfigValue } from "../../types/ombro";

const NOMES = ["Automático", "Clássico", "Minimal", "Multiagente"];
const IDS = ["auto", "classico", "minimal-v2", "multiagente"];
const escolhas = () => screen.findByRole("radiogroup", { name: "Layout da tela" });
const radio = async (nome: string) => within(await escolhas()).findByRole("radio", { name: new RegExp("^" + nome) });
const marcado = async (nome: string) => waitFor(async () => expect(await radio(nome)).toHaveAttribute("aria-checked", "true"));
const nomesOferecidos = async () => within(await escolhas()).getAllByRole("radio").map((r) => r.querySelector("strong")!.textContent);
const agente = () => screen.queryByRole("combobox", { name: "Agente deste layout" }) as HTMLSelectElement | null;
const agentePronto = async () => {
  const s = (await screen.findByRole("combobox", { name: "Agente deste layout" })) as HTMLSelectElement;
  await waitFor(() => expect(s).toBeEnabled());
  return s;
};
const deitado = () => screen.queryByRole("switch", { name: "Layout clássico deitado" });
const doMultiagente = () => [
  screen.queryByRole("group", { name: "Agentes visíveis" }),
  screen.queryByLabelText("Agente em foco"),
  screen.queryByRole("switch", { name: "Alternar sozinho" }),
];

function adiada<T>() {
  let resolver!: (v: T) => void;
  const promessa = new Promise<T>((res) => (resolver = res));
  return { promessa, resolver };
}

async function apiCom(mudancas: Record<string, ConfigValue>, over: Partial<OmbroApi> = {}) {
  const base = createMockApi();
  await base.configUpdate(mudancas, true);
  return fakeApi({ configGet: base.configGet, configUpdate: base.configUpdate, displayStatus: base.displayStatus, ...over });
}

/** O ombrod ainda sem a tela (esperando outro Ombro sair): tudo é gravado e nada entra em uso. */
function semTela(over: Partial<OmbroApi> = {}) {
  const base = createMockApi();
  const pendente: Record<string, ConfigValue> = {};
  let revisao = 0;
  return fakeApi({
    configGet: async () => ({ ...(await base.configGet()), pending: { ...pendente }, revision: revisao }),
    configUpdate: async (changes) => {
      const c = await base.configGet();
      for (const [k, v] of Object.entries(changes)) {
        if (c.values[k] === v) delete pendente[k];
        else pendente[k] = v;
      }
      return {
        applied: [], restart_required: Object.keys(changes).filter((k) => k in pendente), deferred: [], persisted: true, file: c.file,
        values: Object.fromEntries(Object.keys(changes).map((k) => [k, c.values[k] as ConfigValue])),
        pending: { ...pendente }, revision: ++revisao, instance: c.instance,
      };
    },
    ...over,
  });
}

describe("os quatro layouts", () => {
  it("aparecem na ordem, com os nomes de hoje", async () => {
    renderApp(fakeApi(), "appearance");
    await waitFor(async () => expect(await nomesOferecidos()).toEqual(NOMES));
    expect(screen.queryByText(/Minimal v2/)).toBeNull();
    expect(within(await escolhas()).queryByText("Ombro")).toBeNull();
  });

  it("um ombrod anterior, que anuncia e usa o ombro, mostra os mesmos quatro com o Automático marcado", async () => {
    const antigo = {
      ...mockSchema,
      options: mockSchema.options.map((o) => (o.key === "layout" ? { ...o, choices: ["auto", "ombro", "classico", "minimal-v2", "multiagente"] } : o)),
    };
    const api = await apiCom({ layout: "ombro", agente_auto: "codex" }, { configSchema: () => Promise.resolve(antigo) });
    renderApp(api, "appearance");
    await marcado("Automático");
    expect(await nomesOferecidos()).toEqual(NOMES);
    expect(await agentePronto()).toHaveValue("codex"); // o ombro divide a escolha do Automático
    await userEvent.click(await radio("Automático"));
    expect(api.configUpdate).not.toHaveBeenCalled(); // já é o que está em uso: o nome gravado não é trocado
  });

  it("cada um vira o marcado quando o ombrod confirma, com o id de sempre", async () => {
    const api = fakeApi();
    renderApp(api, "appearance");
    await agentePronto();
    for (const i of [2, 1, 3, 0]) {
      await userEvent.click(await radio(NOMES[i]));
      await marcado(NOMES[i]);
      expect(api.configUpdate).toHaveBeenLastCalledWith({ layout: IDS[i] }, true);
    }
    expect(within(await escolhas()).getAllByRole("radio", { checked: true })).toHaveLength(1);
    expect(screen.queryByText(/vale depois de reiniciar/)).toBeNull();
    expect(api.daemonRestart).not.toHaveBeenCalled();
  });

  it("cliques seguidos saem um de cada vez, na ordem, e o último é o que fica", async () => {
    const pedidos: { layout: unknown; r: ReturnType<typeof adiada<void>> }[] = [];
    const base = createMockApi();
    const api = fakeApi({
      configUpdate: (changes, persist) => {
        const r = adiada<void>();
        pedidos.push({ layout: changes.layout, r });
        return r.promessa.then(() => base.configUpdate(changes, persist));
      },
    });
    renderApp(api, "appearance");
    await agentePronto();
    const [minimal, classico, multi] = [await radio("Minimal"), await radio("Clássico"), await radio("Multiagente")];
    await userEvent.click(minimal);
    await userEvent.click(classico);
    await userEvent.click(multi);
    expect(pedidos.map((p) => p.layout)).toEqual(["minimal-v2"]); // os outros esperam a vez
    expect(multi).toHaveAttribute("aria-busy", "true");
    expect(doMultiagente()).toEqual([null, null, null]); // nada muda antes de o ombrod confirmar
    for (let i = 0; i < 3; i++) {
      await waitFor(() => expect(pedidos.length).toBeGreaterThan(i));
      await act(async () => pedidos[i].r.resolver());
    }
    expect(pedidos.map((p) => p.layout)).toEqual(["minimal-v2", "classico", "multiagente"]);
    await waitFor(() => expect(multi).toHaveAttribute("aria-checked", "true"));
    expect(minimal).toHaveAttribute("aria-checked", "false");
  });

  it("se o ombrod recusa, o layout em uso continua marcado e o erro aparece", async () => {
    const api = fakeApi({ configUpdate: () => Promise.reject({ kind: "ipc", message: "o ombrod não respondeu" }) });
    renderApp(api, "appearance");
    await agentePronto();
    const minimal = await radio("Minimal");
    await userEvent.click(minimal);
    expect(await screen.findByRole("alert")).toHaveTextContent("o ombrod não respondeu");
    expect(await radio("Automático")).toHaveAttribute("aria-checked", "true");
    expect(minimal).toHaveAttribute("aria-checked", "false");
    expect(screen.queryByText(/Gravado/)).toBeNull();
  });
});

describe("controles de cada layout", () => {
  it("o agente só nos layouts de um agente, o Multiagente só no dele e o deitado só no Clássico", async () => {
    renderApp(fakeApi(), "appearance");
    await agentePronto();
    expect(doMultiagente()).toEqual([null, null, null]);
    expect(deitado()).toBeNull();

    await userEvent.click(await radio("Multiagente"));
    expect(await screen.findByRole("group", { name: "Agentes visíveis" })).toBeInTheDocument();
    expect(screen.getByLabelText("Agente em foco")).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Alternar sozinho" })).toBeInTheDocument();
    expect(agente()).toBeNull();
    expect(deitado()).toBeNull();

    await userEvent.click(await radio("Clássico"));
    await waitFor(() => expect(deitado()).toBeInTheDocument());
    expect(agente()).not.toBeNull();
    expect(doMultiagente()).toEqual([null, null, null]);
    expect(screen.getByText(/não desenha o mascote na telinha/)).toBeInTheDocument();

    await userEvent.click(await radio("Minimal"));
    await waitFor(() => expect(deitado()).toBeNull());
    expect(agente()).not.toBeNull();
    expect(screen.queryByText(/não desenha o mascote na telinha/)).toBeNull();
  });

  it("o clássico deitado muda ao vivo", async () => {
    const api = await apiCom({ layout: "classico" });
    renderApp(api, "appearance");
    const s = await screen.findByRole("switch", { name: "Layout clássico deitado" });
    await waitFor(() => expect(s).toBeEnabled());
    expect(s).not.toBeChecked();
    await userEvent.click(s);
    expect(api.configUpdate).toHaveBeenLastCalledWith({ paisagem: true }, true);
    await waitFor(() => expect(s).toBeChecked());
  });

  it.each(IDS.map((id, i) => [id, NOMES[i]]))("avatares, cor, animações e prévia ficam no layout %s", async (layout, nome) => {
    renderApp(await apiCom({ layout }), "appearance");
    await marcado(nome);
    for (const titulo of ["Avatares", "Animações", "Cor do avatar", "Prévia"]) {
      expect(await screen.findByRole("heading", { level: 2, name: titulo })).toBeInTheDocument();
    }
  });
});

describe("agente de cada layout", () => {
  it("mostra a escolha do layout em uso, grava ao vivo e cada layout guarda a sua", async () => {
    const api = fakeApi();
    renderApp(api, "appearance");
    const s = await agentePronto();
    expect(s).toHaveValue("claude"); // sem escolha, o Claude
    expect([...s.options].map((o) => o.value)).toEqual(["automatic", "claude", "codex", "cursor", "opencode"]);
    await userEvent.selectOptions(s, "codex");
    expect(api.configUpdate).toHaveBeenLastCalledWith({ agente_auto: "codex" }, true);
    await waitFor(() => expect(s).toHaveValue("codex"));
    await userEvent.click(await radio("Minimal"));
    await waitFor(() => expect(agente()).toHaveValue("claude"));
    await userEvent.selectOptions(await agentePronto(), "opencode");
    expect(api.configUpdate).toHaveBeenLastCalledWith({ agente_minimal: "opencode" }, true);
    await userEvent.click(await radio("Clássico"));
    await waitFor(() => expect(agente()).toHaveValue("claude"));
    await userEvent.selectOptions(await agentePronto(), "automatic");
    expect(api.configUpdate).toHaveBeenLastCalledWith({ agente_classico: "automatic" }, true);
    await userEvent.click(await radio("Automático"));
    await waitFor(() => expect(agente()).toHaveValue("codex"));
    await userEvent.click(await radio("Minimal"));
    await waitFor(() => expect(agente()).toHaveValue("opencode"));
    expect(api.daemonRestart).not.toHaveBeenCalled();
  });

  it("diz o que a telinha está mostrando, inclusive quando o agente escolhido não está disponível", async () => {
    const base = createMockApi();
    const api = fakeApi({
      displayStatus: async () => ({ ...(await base.displayStatus()), agent: { selected: "claude", effective: "claude" as const, condition: "desligado" as const } }),
    });
    renderApp(api, "appearance");
    expect(await screen.findByText(/Na telinha agora: Claude Code · Desligado/)).toBeInTheDocument();
  });

  it.each([
    ["desconhecido", "Sem notícias"],
    ["sem_sessoes", "Sem sessões"],
    ["nao_instalado", "Não instalado"],
    ["indisponivel", "Indisponível"],
    ["desconectado", "Desconectado"],
  ] as const)("diz a condição real do Claude (%s), nunca ocioso", async (condition, rotulo) => {
    const base = createMockApi();
    const api = fakeApi({
      displayStatus: async () => ({ ...(await base.displayStatus()), agent: { selected: "claude", effective: "claude" as const, condition } }),
    });
    renderApp(api, "appearance");
    expect(await screen.findByText(new RegExp("Na telinha agora: Claude Code · " + rotulo))).toBeInTheDocument();
    expect(screen.queryByText(/Na telinha agora:.*Ocioso/)).toBeNull();
  });

  it("não mostra o estado de outra escolha como se fosse o de agora", async () => {
    const base = createMockApi();
    const api = fakeApi({
      displayStatus: async () => ({ ...(await base.displayStatus()), agent: { selected: "codex", effective: "codex" as const, condition: "trabalhando" as const } }),
    });
    renderApp(api, "appearance");
    await agentePronto();
    expect(screen.queryByText(/Na telinha agora/)).toBeNull();
  });

  it("falha ao mudar mantém a escolha em uso e mostra o erro", async () => {
    const api = fakeApi({ configUpdate: () => Promise.reject({ kind: "ipc", message: "o ombrod não respondeu" }) });
    renderApp(api, "appearance");
    const s = await agentePronto();
    await userEvent.selectOptions(s, "cursor");
    expect(await screen.findByText(/o ombrod não respondeu/)).toBeInTheDocument();
    expect(s).toHaveValue("claude");
  });
});

describe("gravado, mas ainda não em uso", () => {
  it("mantém o que está em uso, diz o que ficou gravado e deixa desistir", async () => {
    const api = semTela();
    renderApp(api, "appearance");
    await agentePronto();
    await userEvent.click(await radio("Minimal"));
    expect(await screen.findByText("Gravado e ainda não em uso: Minimal.")).toBeInTheDocument();
    expect(await radio("Automático")).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText(/layout\. A tela pisca/)).toBeInTheDocument(); // o nome da preferência, não a chave
    await userEvent.click(await radio("Automático")); // voltar ao que está em uso desfaz o pendente
    await waitFor(() => expect(screen.queryByText(/Gravado/)).toBeNull());
    expect(api.configUpdate).toHaveBeenLastCalledWith({ layout: "auto" }, true);
  });

  it("o agente pendente aparece pelo nome", async () => {
    renderApp(semTela(), "appearance");
    await userEvent.selectOptions(await agentePronto(), "codex");
    expect(await screen.findByText(/agente do Automático\. A tela pisca/)).toBeInTheDocument();
    expect(agente()).toHaveValue("claude");
  });

  it("o que é da Tela não aparece como pendente na Aparência", async () => {
    const base = createMockApi();
    const api = fakeApi({ configGet: async () => ({ ...(await base.configGet()), pending: { usb: true } }) });
    renderApp(api, "appearance");
    await agentePronto();
    expect(screen.queryByRole("button", { name: "Reiniciar agora" })).toBeNull();
  });

  it("com a tela USB fora, diz que ela recebe a mudança ao reconectar", async () => {
    const base = createMockApi();
    const api = fakeApi({
      displayStatus: async () => ({ ...(await base.displayStatus()), kind: "usb" as const, connection: "disconnected" as const }),
      configUpdate: async (c, p): Promise<ConfigUpdateResult> => ({ ...(await base.configUpdate(c, p)), deferred: ["layout"] }),
    });
    renderApp(api, "appearance");
    await agentePronto();
    await userEvent.click(await radio("Clássico"));
    expect(await screen.findByText(/A tela USB está desconectada e recebe a mudança ao reconectar/)).toBeInTheDocument();
  });
});

describe("o que a Aparência edita volta atrás se o ombrod recusa", () => {
  const recusa = () => Promise.reject({ kind: "validation", message: "recusado" });

  it("a cor fixa", async () => {
    const api = await apiCom({ cor_mascote: "#3D7A4F" }, { configUpdate: recusa });
    renderApp(api, "appearance");
    const campo = await screen.findByLabelText("Cor");
    await waitFor(() => expect(campo).toHaveValue("#3d7a4f"));
    await userEvent.click(screen.getByRole("button", { name: "Usar #79A9D8" }));
    expect(await screen.findByText("recusado")).toBeInTheDocument();
    await waitFor(() => expect(campo).toHaveValue("#3d7a4f"));
  });

  it("os segundos da alternância", async () => {
    const api = await apiCom({ layout: "multiagente", rotacao: true, intervalo_rotacao: 15 }, { configUpdate: recusa });
    renderApp(api, "appearance");
    const campo = await screen.findByLabelText("Segundos em cada visão");
    await waitFor(() => expect(campo).toHaveValue(15));
    await userEvent.clear(campo);
    await userEvent.type(campo, "2");
    await userEvent.tab();
    expect(await screen.findByText("recusado")).toBeInTheDocument();
    await waitFor(() => expect(campo).toHaveValue(15));
  });
});

describe("com a janela escondida", () => {
  const esconder = (v: boolean) => {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => v });
    document.dispatchEvent(new Event("visibilitychange"));
  };
  afterEach(() => {
    delete (document as unknown as { hidden?: boolean }).hidden;
  });

  it("a Aparência não consulta a prévia nem a tela, e volta a consultar ao reaparecer", async () => {
    const api = fakeApi();
    renderApp(api, "appearance");
    await agentePronto();
    act(() => esconder(true));
    const contar = () => [vi.mocked(api.displayPreview).mock.calls.length, vi.mocked(api.displayStatus).mock.calls.length];
    const antes = contar();
    await act(() => new Promise<void>((r) => setTimeout(r, 700))); // mais de três intervalos da prévia
    expect(contar()).toEqual(antes);
    act(() => esconder(false));
    await waitFor(() => expect(contar()[0]).toBeGreaterThan(antes[0]));
    expect(contar()[1]).toBeGreaterThan(antes[1]);
  });
});

describe("o primeiro uso", () => {
  const prefsGet = () => Promise.resolve({ onboarding_completed: false, notifications: false, owned_daemon_pid: null, autostart: false });
  /** O passo "Preferências" do primeiro uso, com o seletor de layout liberado. */
  const abrir = async (api: OmbroApi) => {
    renderApp(api);
    await userEvent.click(await screen.findByRole("button", { name: "Começar" }));
    for (let i = 0; i < 3; i++) await userEvent.click(screen.getByRole("button", { name: "Continuar" }));
    const s = (await screen.findByLabelText("Layout da tela")) as HTMLSelectElement;
    await waitFor(() => expect(s).toBeEnabled());
    return s;
  };

  it("oferece os mesmos quatro, inclusive o Clássico, e grava pelo ombrod", async () => {
    const api = fakeApi({ prefsGet });
    const s = await abrir(api);
    expect([...s.options].map((o) => o.textContent)).toEqual(NOMES);
    await userEvent.selectOptions(s, "classico");
    expect(api.configUpdate).toHaveBeenLastCalledWith({ layout: "classico" }, true);
    await waitFor(() => expect(s).toHaveValue("classico"));
  });

  it("diz quando o layout ficou gravado e ainda não está em uso", async () => {
    const s = await abrir(semTela({ prefsGet }));
    await userEvent.selectOptions(s, "minimal-v2");
    expect(await screen.findByText(/Gravado e ainda não em uso: Minimal/)).toBeInTheDocument();
    expect(s).toHaveValue("auto");
  });

  it("se o ombrod recusa, o layout em uso continua escolhido", async () => {
    const s = await abrir(fakeApi({ prefsGet, configUpdate: () => Promise.reject({ kind: "ipc", message: "recusado" }) }));
    await userEvent.selectOptions(s, "multiagente");
    expect(await screen.findByText("recusado")).toBeInTheDocument();
    expect(s).toHaveValue("auto");
  });
});
