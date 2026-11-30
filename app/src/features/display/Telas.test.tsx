import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fakeApi, renderApp } from "../../test/render";
import { createMockApi } from "../../services/mock";
import type { DisplayStatus } from "../../types/ombro";

/** O display.status de uma tela USB, como o ombrod o manda. */
async function comTela(over: Partial<DisplayStatus>, mais: Parameters<typeof fakeApi>[0] = {}) {
  const base = await createMockApi().displayStatus();
  const d: DisplayStatus = { ...base, kind: "usb", connection: "connected", transport: "usb", url: null, ...over };
  return fakeApi({ displayStatus: async () => d, ...mais });
}

const GRANDE: Partial<DisplayStatus> = {
  device: "1cbe:0050", model: 'TURZX 5,2"', width: 1280, height: 720, orientation: "landscape", revision: null,
  port: null, brightness: null, capabilities: { brightness: false, rotate: true },
};
const PEQUENA: Partial<DisplayStatus> = {
  device: "1a86:5722", model: 'TURZX 3,5" (revisão A)', width: 480, height: 320, orientation: "landscape", revision: "A",
  port: "auto", brightness: 30, capabilities: { brightness: true, rotate: true },
};
const NENHUMA: Partial<DisplayStatus> = {
  connection: "disconnected", transport: null, device: null, model: null, capabilities: null, brightness: null,
  width: 480, height: 320, last_error: "tela USB não encontrada",
};

const linha = (rotulo: string) => screen.getByText(rotulo, { selector: "dt" }).parentElement!.textContent;
const brilho = () => screen.getByRole("slider", { name: "Brilho da tela USB" });

describe("a tela escolhida pelo ombrod", () => {
  it("a TURZX 5,2: modelo, identificação, resolução e brilho sem controle", async () => {
    renderApp(await comTela(GRANDE), "display");
    await waitFor(() => expect(linha("Modelo")).toContain('TURZX 5,2"'));
    expect(linha("Identificação")).toContain("1cbe:0050");
    expect(linha("Resolução")).toContain("1280×720");
    expect(linha("Brilho")).toContain("Sem ajuste nesta tela");
    expect(screen.queryByText("Revisão", { selector: "dt" })).toBeNull();
    await waitFor(() => expect(brilho()).toBeDisabled());
    expect(screen.getByText(/ainda não foi comprovado nesta tela/)).toBeInTheDocument();
    expect(screen.queryByText(/revisão A esquenta/)).toBeNull();
    expect(screen.getByRole("switch", { name: "Girar 180°" })).toBeInTheDocument();
  });

  it("a TURZX 3,5 mantém o brilho", async () => {
    renderApp(await comTela(PEQUENA), "display");
    await waitFor(() => expect(linha("Modelo")).toContain("revisão A"));
    expect(linha("Brilho")).toContain("30%");
    await waitFor(() => expect(brilho()).toBeEnabled());
  });

  it("sem tela: diz que não há nenhuma, com o último erro, e deixa o valor guardado editável", async () => {
    renderApp(await comTela(NENHUMA), "display");
    await waitFor(() => expect(linha("Modelo")).toContain("Nenhuma tela detectada"));
    expect(linha("Conexão")).toContain("Desconectada");
    expect(screen.getByText("tela USB não encontrada")).toBeInTheDocument();
    await waitFor(() => expect(brilho()).toBeEnabled());
  });

  it("mostra o erro da tela escolhida e o aviso de um aparelho ignorado", async () => {
    renderApp(
      await comTela({ ...GRANDE, connection: "error", last_error: "a tela não respondeu ao comando 10" }),
      "display",
    );
    expect(await screen.findByText("a tela não respondeu ao comando 10")).toBeInTheDocument();
    expect(linha("Conexão")).toContain("Com erro");
  });

  it("avisa quando um aparelho foi ignorado", async () => {
    renderApp(await comTela({ ...PEQUENA, warning: "um aparelho 1cbe:0050 foi ignorado: sem a interface 0" }), "display");
    expect(await screen.findByText(/foi ignorado/)).toBeInTheDocument();
  });

  it("não pede para escolher a tela: a detecção é automática", async () => {
    renderApp(await comTela(GRANDE), "display");
    expect(await screen.findByText(/reconhecida sozinha e tem prioridade/)).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: /Dispositivo|Tela ativa/ })).toBeNull();
  });

  it("a prévia usa o tamanho do quadro recebido", async () => {
    const api = await comTela(GRANDE, {
      displayPreview: async () => ({ available: true, format: "png", width: 1280, height: 720, captured_at: null, data_base64: "AAAA" }),
    });
    renderApp(api, "display");
    const img = await screen.findByRole("img", { name: "O que a telinha está mostrando agora" });
    expect(img).toHaveAttribute("width", "1280");
    expect(img).toHaveAttribute("height", "720");
    await userEvent.click(screen.getByRole("radio", { name: "1×" }));
    expect(screen.getByRole("radio", { name: "1×" })).toHaveAttribute("title", "Um pixel da imagem por ponto (1280×720)");
  });
});
