import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fakeApi, renderApp } from "../../test/render";
import { createMockApi } from "../../services/mock";

/** Uma promessa que o teste resolve quando quiser: para pôr as respostas na ordem que o teste precisa. */
function adiada<T>() {
  let resolver!: (v: T) => void;
  let rejeitar!: (e: unknown) => void;
  const promessa = new Promise<T>((res, rej) => {
    resolver = res;
    rejeitar = rej;
  });
  return { promessa, resolver, rejeitar };
}

const girar = () => screen.getByRole("switch", { name: "Girar 180°" });
/** O tamanho do quadro na linha "Resolução" do estado da tela. */
const resolucao = () => screen.getByText("Resolução").parentElement!.textContent;

/** A página carregou: as preferências chegaram e os controles estão liberados. */
const carregada = () => waitFor(() => expect(girar()).toBeEnabled());

describe("a Tela cuida só da tela física", () => {
  it("não tem escolha de layout, de agente, do Multiagente nem do clássico deitado", async () => {
    renderApp(fakeApi(), "display");
    await screen.findByRole("switch", { name: "Girar 180°" });
    await carregada();
    expect(screen.queryByRole("radiogroup", { name: "Layout da tela" })).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Agente deste layout" })).toBeNull();
    expect(screen.queryByRole("group", { name: "Agentes visíveis" })).toBeNull();
    expect(screen.queryByRole("switch", { name: "Layout clássico deitado" })).toBeNull();
    expect(screen.getByRole("slider", { name: "Brilho da tela USB" })).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Usar a tela USB" })).toBeInTheDocument();
    expect(screen.getByLabelText("Revisão do hardware")).toBeInTheDocument();
    expect(screen.getByLabelText("Transporte")).toBeInTheDocument();
    await waitFor(() => expect(resolucao()).toContain("480×320"));
  });

  it("mostra o layout em uso só como informação, com o nome de hoje", async () => {
    const base = createMockApi();
    const api = fakeApi({ displayStatus: async () => ({ ...(await base.displayStatus()), layout: "minimal-v2" }) });
    renderApp(api, "display");
    expect(await screen.findByText("Minimal")).toBeInTheDocument();
    expect(screen.queryByText(/Minimal v2/)).toBeNull();
  });

  it("leva à Aparência, onde o layout é escolhido", async () => {
    renderApp(fakeApi(), "display");
    await userEvent.click(await screen.findByRole("button", { name: "Escolher o layout em Aparência" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Aparência" })).toBeInTheDocument();
  });

  it("abre o Diagnóstico a partir do estado da tela", async () => {
    renderApp(fakeApi(), "display");
    await userEvent.click(await screen.findByRole("button", { name: "Abrir o Diagnóstico" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Diagnóstico" })).toBeInTheDocument();
  });
});

describe("girar 180°", () => {
  it("liga e desliga na hora, e o switch mostra o que o ombrod confirmou", async () => {
    const api = fakeApi();
    renderApp(api, "display");
    await carregada();
    expect(girar()).not.toBeChecked();
    await userEvent.click(girar());
    expect(api.configUpdate).toHaveBeenLastCalledWith({ girar: true }, true);
    await waitFor(() => expect(girar()).toBeChecked());
    await userEvent.click(girar());
    expect(api.configUpdate).toHaveBeenLastCalledWith({ girar: false }, true);
    await waitFor(() => expect(girar()).not.toBeChecked()); // desligou: não fica verde
    expect(screen.queryByText(/vale depois de reiniciar/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Salvar" })).toBeDisabled(); // nada "por salvar": já está valendo
  });

  it("o switch só muda com a resposta: enquanto espera, mostra o valor em uso", async () => {
    const r = adiada<void>();
    const base = createMockApi();
    const api = fakeApi({ configUpdate: (c, p) => r.promessa.then(() => base.configUpdate(c, p)) });
    renderApp(api, "display");
    await carregada();
    await userEvent.click(girar());
    expect(girar()).not.toBeChecked(); // ainda não confirmado
    expect(screen.getByLabelText("Salvando")).toBeInTheDocument();
    await act(async () => r.resolver());
    await waitFor(() => expect(girar()).toBeChecked());
  });

  it("falha da IPC: aparece o erro, o switch fica como estava, sem sucesso falso", async () => {
    const api = fakeApi({ configUpdate: () => Promise.reject({ kind: "ipc", message: "o ombrod não respondeu" }) });
    renderApp(api, "display");
    await carregada();
    await userEvent.click(girar());
    expect(await screen.findByText(/o ombrod não respondeu/)).toBeInTheDocument();
    expect(girar()).not.toBeChecked();
    expect(screen.queryByText(/Gravado/)).toBeNull();
  });

  it("depois de sair e voltar à página, o switch é o do ombrod", async () => {
    const api = fakeApi();
    const { unmount } = renderApp(api, "display");
    await carregada();
    await userEvent.click(girar());
    await waitFor(() => expect(girar()).toBeChecked());
    unmount(); // fechou a janela
    renderApp(api, "display");
    await carregada();
    await waitFor(() => expect(girar()).toBeChecked());
    await userEvent.click(girar());
    await waitFor(() => expect(girar()).not.toBeChecked());
    unmount();
  });
});

describe("o que só vale ao reiniciar", () => {
  it("uma releitura das preferências não apaga o que está sendo editado", async () => {
    const api = fakeApi();
    renderApp(api, "display");
    await carregada();
    await userEvent.click(screen.getByRole("switch", { name: "Usar a tela USB" }));
    expect(screen.getByText("Alterações não salvas")).toBeInTheDocument();
    await userEvent.click(girar()); // outra mudança (ao vivo) relê as preferências
    await waitFor(() => expect(girar()).toBeChecked());
    expect(screen.getByRole("switch", { name: "Usar a tela USB" })).toBeChecked();
    expect(screen.getByText("Alterações não salvas")).toBeInTheDocument();
  });

  it("gravado fica pendente até reiniciar; depois de reiniciar, está em uso e o aviso some", async () => {
    const api = fakeApi();
    renderApp(api, "display");
    await carregada();
    await userEvent.click(screen.getByRole("switch", { name: "Usar a tela USB" }));
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    const reiniciar = await screen.findByRole("button", { name: "Reiniciar agora" });
    expect(screen.getByText(/usar a tela USB\. A tela pisca/)).toBeInTheDocument();
    await userEvent.click(reiniciar);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Reiniciar agora" })).toBeNull());
    expect(screen.getByRole("switch", { name: "Usar a tela USB" })).toBeChecked();
    expect(screen.getByText("Sem alterações")).toBeInTheDocument();
  });

  it("falha ao gravar mantém o que foi editado e não diz que gravou", async () => {
    const api = fakeApi({ configUpdate: () => Promise.reject({ kind: "rejected", message: "não consegui gravar o config.json" }) });
    renderApp(api, "display");
    await carregada();
    await userEvent.click(screen.getByRole("switch", { name: "Usar a tela USB" }));
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    expect(await screen.findByText(/não consegui gravar/)).toBeInTheDocument();
    expect(screen.getByText("Alterações não salvas")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reiniciar agora" })).toBeNull();
  });
});
