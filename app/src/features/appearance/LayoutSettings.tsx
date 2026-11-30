import { useState } from "react";
import { Card, Notice, Toggle } from "../../components/ui";
import { useAsync, useInterval } from "../../hooks/useAsync";
import type { ConfigStore } from "../../hooks/useConfig";
import { useOmbro } from "../../hooks/useOmbro";
import { PROVIDER_NAMES, PROVIDER_STATE } from "../../lib/format";
import { CHAVE_DO_AGENTE, LAYOUT_DESC, layoutCanonico, layoutNome, layoutsOferecidos } from "../../lib/layouts";
import { errorMessage } from "../../services/api";
import type { ConfigValue, DisplayStatus } from "../../types/ombro";

/** As condições que a tela do agente diz com outras palavras (ou que não são um estado do providers.list). */
const NA_TELA: Record<string, string> = { desligado: "Desligado", sem_agente: "Sem sessões", desconhecido: "Sem notícias" };

function agenteNaTela(a: NonNullable<DisplayStatus["agent"]>): string {
  if (!a.effective) return "nenhum agente com sessão";
  const estado = NA_TELA[a.condition] ?? PROVIDER_STATE[a.condition as keyof typeof PROVIDER_STATE]?.label;
  return `${PROVIDER_NAMES[a.effective] ?? a.effective}${estado ? ` · ${estado}` : ""}`;
}

/**
 * O layout da telinha e o que é de cada um: o agente (nos layouts de um agente só) e a orientação do Clássico. O que
 * aparece marcado é o que o ombrod confirmou; o gravado que ainda não entrou em uso é dito à parte.
 */
export function LayoutSettings({ config }: { config: ConfigStore }) {
  const { api, snapshot } = useOmbro();
  const status = useAsync(() => api.displayStatus(), []);
  const conectado = snapshot?.daemon?.state === "connected";
  useInterval(() => status.reload(), 3000, conectado);

  const valores = config.values;
  const d = status.data;
  const telaFora = d?.kind === "usb" && d.connection !== "connected";

  // Uma mudança: o ombrod responde com o que entrou em uso; o erro aparece e nada muda na tela.
  const [erro, setErro] = useState<string | null>(null);
  const [adiado, setAdiado] = useState<string[]>([]);
  const mudar = async (mudancas: Record<string, ConfigValue>) => {
    setErro(null);
    try {
      const r = await config.update(mudancas);
      setAdiado(r.deferred ?? []);
    } catch (e) {
      setErro(errorMessage(e));
    }
    status.reload();
  };

  // o clicado fica "trocando" até a resposta
  const [alvo, setAlvo] = useState<string | null>(null);
  const trocando = config.busy("layout");
  const atual = layoutCanonico(valores.layout);
  const gravado = layoutCanonico(config.pending.layout);
  const escolher = (v: string) => {
    // o que já está em uso não é gravado de novo, a não ser para desfazer um pendente
    if (v === atual && !trocando && gravado === null) return;
    setAlvo(v);
    mudar({ layout: v });
  };

  // o agente do layout em uso: cada layout de um agente guarda o seu (o multiagente tem os próprios controles)
  const chave = atual ? CHAVE_DO_AGENTE[atual] : undefined;
  const opcaoDoAgente = chave ? config.options.get(chave) : undefined;
  // o que a telinha mostra agora, só se a resposta for deste mesmo layout e desta mesma escolha
  const naTela = d && layoutCanonico(d.layout) === atual && d.agent && d.agent.selected === valores[chave ?? ""] ? d.agent : null;

  return (
    <Card>
      <div className="card-title">
        <h2>Layout</h2>
      </div>
      <div className="layout-choices" role="radiogroup" aria-label="Layout da tela">
        {layoutsOferecidos(config.options.get("layout")?.choices).map((v) => {
          const ativo = atual === v;
          const indo = trocando && alvo === v && !ativo;
          return (
            <button
              key={v}
              type="button"
              role="radio"
              aria-checked={ativo}
              aria-busy={indo}
              className={`choice ${ativo ? "active" : ""} ${indo ? "pending" : ""}`}
              disabled={!config.config}
              onClick={() => escolher(v)}
            >
              <strong>{layoutNome(v)}</strong>
              <span className="muted small">{indo ? "Trocando…" : (LAYOUT_DESC[v] ?? "")}</span>
            </button>
          );
        })}
      </div>
      {gravado !== null && (
        <p className="secondary small layout-pending" role="status">
          Gravado e ainda não em uso: {layoutNome(gravado)}.
        </p>
      )}
      {chave && opcaoDoAgente && (
        <div className="field">
          <label htmlFor="agente-do-layout">Agente deste layout</label>
          <select
            id="agente-do-layout"
            value={String(valores[chave] ?? "claude")}
            disabled={!config.config || config.busy(chave)}
            aria-busy={config.busy(chave)}
            onChange={(e) => mudar({ [chave]: e.target.value })}
          >
            {(opcaoDoAgente.choices ?? []).map((c) => (
              <option key={String(c)} value={String(c)}>
                {c === "automatic" ? "Automático (o que mais precisa de você)" : (PROVIDER_NAMES[String(c)] ?? String(c))}
              </option>
            ))}
          </select>
          <p className="muted small" role="status">
            {naTela ? `Na telinha agora: ${agenteNaTela(naTela)}. ` : ""}
            Vale só para este layout; os outros guardam a escolha deles.
          </p>
        </div>
      )}
      {atual === "classico" && (
        <>
          <Toggle
            label="Layout clássico deitado"
            description="Deitado em vez de em pé, na resolução da tela em uso. Muda na hora."
            checked={valores.paisagem === true}
            pending={config.busy("paisagem")}
            disabled={!config.config}
            onChange={(v) => mudar({ paisagem: v })}
          />
          <p className="muted small">
            O Clássico não desenha o mascote na telinha: os avatares, as cores e as animações continuam valendo no app.
          </p>
        </>
      )}
      {erro && <Notice tone="critical">{erro}</Notice>}
      {adiado.length > 0 && telaFora && (
        <Notice tone="info">Gravado e em uso. A tela USB está desconectada e recebe a mudança ao reconectar.</Notice>
      )}
      <p className="muted small layout-note">O layout muda na hora, sem reiniciar o monitoramento, e fica gravado.</p>
    </Card>
  );
}
