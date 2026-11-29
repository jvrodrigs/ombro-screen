import { useEffect, useState } from "react";
import { Card, Notice, PageHeader, Segmented, Toggle } from "../../components/ui";
import { useConfig } from "../../hooks/useConfig";
import { errorMessage } from "../../services/api";
import { useOmbro } from "../../hooks/useOmbro";
import { PROVIDER_NAMES } from "../../lib/format";
import type { ConfigValue, ProviderInfo } from "../../types/ombro";
import { Preview } from "../display/Preview";
import { AvatarSettings } from "../avatars/AvatarSettings";
import { AnimationSettings } from "./AnimationSettings";
import { LayoutSettings } from "./LayoutSettings";
import { RestartNotice } from "../../components/RestartNotice";

type ModoCor = "agente" | "sorteada" | "fixa";

const VISTAS: Record<string, { label: string; desc: string }> = {
  overview: { label: "Visão geral", desc: "Os agentes visíveis juntos" },
  focus: { label: "Foco", desc: "Um agente em destaque" },
  attention: { label: "Atenção", desc: "Quem precisa de você, ou o aviso de que não há pedido confirmado" },
};
const AGENTES = ["claude", "codex", "cursor", "opencode"];
// por que um agente não tem o que mostrar agora (os estados de core/resumo.py)
const SEM_O_QUE_MOSTRAR: Record<string, string> = {
  nao_instalado: "não instalado",
  nao_configurado: "integração não configurada",
  indisponivel: "a coleta falhou",
  incompativel: "versão sem suporte",
  conflito: "origem em conflito",
  nao_verificado: "não comprovado",
  coletando: "lendo sessões",
  sem_plugin: "sem o plugin",
  desconectado: "desconectado",
  sem_sessoes: "sem sessões agora",
};

function condicao(p: ProviderInfo | undefined): string | null {
  if (!p) return null;
  if (p.enabled === false) return "desligado em Agentes (não é monitorado)";
  if (p.installed === false) return SEM_O_QUE_MOSTRAR.nao_instalado;
  return SEM_O_QUE_MOSTRAR[p.state ?? ""] ?? null;
}
const SUGESTOES = ["#DF8559", "#79A9D8", "#83B596", "#E7AF5E", "#C58AD8", "#3D7A4F"];

/** O que é físico (a página Tela) ou de outra página: não entra no aviso de pendente daqui. */
const DE_OUTRA_PAGINA = /^(usb|revisao|transporte|porta|porta_sim|brilho|girar|sem_macmon|debug|providers\..*)$/;

/** Preferências visuais da telinha, aplicadas pelo ombrod (fonte da verdade) e vistas na prévia real. */
export function Appearance() {
  const config = useConfig(); // o mesmo caminho da página Tela: o que aparece é o que o ombrod confirmou
  const opt = config.options;
  const v = config.values;
  const [erro, setErro] = useState<string | null>(null);
  const [cor, setCor] = useState<string>("#DF8559");
  const [rotacaoSeg, setRotacaoSeg] = useState<string>("");

  useEffect(() => {
    if (typeof v.cor_mascote === "string") setCor(v.cor_mascote);
    if (typeof v.intervalo_rotacao === "number") setRotacaoSeg(String(v.intervalo_rotacao));
  }, [v.cor_mascote, v.intervalo_rotacao]);

  // o que o campo mostra enquanto é editado; se o ombrod recusa, volta ao que está em uso
  const restaurar = () => {
    if (typeof v.cor_mascote === "string") setCor(v.cor_mascote);
    if (typeof v.intervalo_rotacao === "number") setRotacaoSeg(String(v.intervalo_rotacao));
  };
  const enviar = async (mudancas: Record<string, ConfigValue>) => {
    setErro(null);
    try {
      await config.update(mudancas);
    } catch (e) {
      setErro(errorMessage(e));
      restaurar();
    }
  };
  const mudar = (chave: string, valor: ConfigValue) => enviar({ [chave]: valor });

  const fixa = typeof v.cor_mascote === "string";
  const modoCor: ModoCor = fixa ? "fixa" : v.cor_modo === "sorteada" ? "sorteada" : "agente";
  const mudarModoCor = (m: ModoCor) =>
    enviar(m === "fixa" ? { cor_mascote: cor.toUpperCase() } : { cor_mascote: null, cor_modo: m });
  const rot = opt.get("intervalo_rotacao");
  const multi = v.layout === "multiagente";

  // os agentes visíveis: só o que o ombrod confirmou; as quatro chaves vão juntas, e ao menos uma fica ligada
  const { snapshot } = useOmbro();
  const doAgente = (id: string) => snapshot?.providers?.providers.find((p) => p.id === id);
  const escolheVisiveis = opt.has("multi_claude");
  const visiveis = AGENTES.filter((p) => !escolheVisiveis || v["multi_" + p] === true);
  const alternarVisivel = (id: string, marcado: boolean) =>
    enviar(Object.fromEntries(AGENTES.map((p) => ["multi_" + p, p === id ? marcado : visiveis.includes(p)])));
  const foco = typeof v.foco === "string" ? v.foco : "";
  const focoForaDosVisiveis = foco !== "" && !visiveis.includes(foco);
  const condicaoDoFoco = foco && !focoForaDosVisiveis ? condicao(doAgente(foco)) : null;

  const pendentes = Object.keys(config.pending).filter((k) => !DE_OUTRA_PAGINA.test(k));

  return (
    <>
      <PageHeader title="Aparência" subtitle="O layout da telinha, os agentes que ela mostra, os avatares, as animações e as cores." />
      {erro && <Notice tone="critical">{erro}</Notice>}
      {config.error && <Notice tone="critical">{config.error}</Notice>}

      <div className="appearance-layout">
        <div className="stack">
          <LayoutSettings config={config} />
          {pendentes.length > 0 && <RestartNotice key={pendentes.join(",")} keys={pendentes} onDone={() => config.reload()} />}

          {multi && (
            <Card>
              <div className="card-title">
                <h2>Multiagente</h2>
              </div>
              {escolheVisiveis && config.config && (
                <fieldset className="field agent-checks" disabled={config.busy("multi_claude")}>
                  <legend className="field-label">Agentes visíveis</legend>
                  {AGENTES.map((p) => {
                    const marcado = visiveis.includes(p);
                    const motivo = condicao(doAgente(p));
                    return (
                      <div key={p} className="agent-check">
                        <label>
                          <input
                            type="checkbox"
                            checked={marcado}
                            disabled={marcado && visiveis.length === 1}
                            onChange={(e) => alternarVisivel(p, e.target.checked)}
                          />
                          {PROVIDER_NAMES[p]}
                        </label>
                        {motivo && <span className="muted small">{motivo}</span>}
                      </div>
                    );
                  })}
                  <p className="muted small">
                    {visiveis.length === 1
                      ? "Pelo menos um agente precisa aparecer."
                      : "Vale só para a tela; quais agentes são monitorados continua na página Agentes."}
                  </p>
                </fieldset>
              )}
              <div className="field">
                <span className="field-label">Visão</span>
                <Segmented
                  label="Visão do multiagente"
                  value={String(v.vista ?? "overview")}
                  disabled={config.busy("vista") || !config.config}
                  onChange={(x) => mudar("vista", x)}
                  options={(opt.get("vista")?.choices ?? ["overview", "focus", "attention"]).map((c) => ({
                    value: String(c),
                    label: VISTAS[String(c)]?.label ?? String(c),
                    title: VISTAS[String(c)]?.desc,
                  }))}
                />
              </div>
              <div className="field">
                <label htmlFor="foco">Agente em foco</label>
                <select id="foco" value={foco} disabled={config.busy("foco") || !config.config} onChange={(e) => mudar("foco", e.target.value || null)}>
                  <option value="">Automático</option>
                  {(opt.get("foco")?.choices ?? [])
                    .map(String)
                    .filter((c) => visiveis.includes(c))
                    .map((c) => (
                      <option key={c} value={c}>
                        {PROVIDER_NAMES[c] ?? c}
                      </option>
                    ))}
                  {focoForaDosVisiveis && <option value={foco}>{PROVIDER_NAMES[foco] ?? foco} (fora dos visíveis)</option>}
                </select>
                {focoForaDosVisiveis && (
                  <p className="muted small" role="status">
                    O foco escolhido não está entre os agentes visíveis: a telinha diz isso, sem trocar de agente, até você mudar.
                  </p>
                )}
                {condicaoDoFoco && (
                  <p className="muted small" role="status">
                    {PROVIDER_NAMES[foco]}: {condicaoDoFoco}; a telinha mostra a condição, sem trocar de agente.
                  </p>
                )}
                {!foco && <p className="muted small">O automático escolhe só entre os visíveis que têm sessão agora.</p>}
              </div>
              <Toggle
                label="Alternar sozinho"
                description="Passa pela visão geral e por cada agente visível com sessão. Um pedido para você suspende, e depois ela retoma."
                checked={v.rotacao === true}
                pending={config.busy("rotacao")}
                disabled={!config.config}
                onChange={(x) => mudar("rotacao", x)}
              />
              {v.rotacao === true && (
                <div className="field">
                  <label htmlFor="rot">Segundos em cada visão</label>
                  <input
                    id="rot"
                    type="number"
                    className="mono"
                    min={rot?.min ?? 5}
                    max={rot?.max ?? 3600}
                    value={rotacaoSeg}
                    onChange={(e) => setRotacaoSeg(e.target.value)}
                    onBlur={() => {
                      const n = Number(rotacaoSeg);
                      if (Number.isFinite(n) && n !== v.intervalo_rotacao) mudar("intervalo_rotacao", n);
                    }}
                  />
                </div>
              )}
            </Card>
          )}

          <AvatarSettings config={config.config} onChanged={() => config.reload()} update={config.update} />

          <AnimationSettings config={config} />

          <Card>
            <div className="card-title">
              <h2>Cor do avatar</h2>
            </div>
            <Segmented<ModoCor>
              label="Cor do avatar"
              value={modoCor}
              disabled={!config.config || config.busy("cor_modo") || config.busy("cor_mascote")}
              onChange={mudarModoCor}
              options={[
                { value: "agente", label: "Do agente", title: "Claude laranja, Codex verde, Cursor azul, OpenCode lilás" },
                { value: "sorteada", label: "Sorteada", title: "Uma cor nova a cada troca de estado" },
                { value: "fixa", label: "Fixa", title: "Sempre a mesma cor" },
              ]}
            />
            <p className="muted small" style={{ marginTop: 8 }}>
              {modoCor === "agente"
                ? "Cada agente com a sua cor: o Claude laranja, o Codex verde, o Cursor azul e o OpenCode lilás."
                : modoCor === "sorteada"
                  ? "A cada troca de estado, o avatar ganha uma cor sorteada (legível no fundo escuro)."
                  : "A mesma cor para todos os avatares."}
            </p>
            {fixa && (
              <div className="color-row">
                <label htmlFor="cor" className="secondary">
                  Cor
                </label>
                <input
                  id="cor"
                  type="color"
                  value={cor.toLowerCase()}
                  onChange={(e) => setCor(e.target.value)}
                  onBlur={() => cor.toUpperCase() !== v.cor_mascote && mudar("cor_mascote", cor.toUpperCase())}
                />
                <span className="mono">{cor.toUpperCase()}</span>
                <div className="swatches" role="group" aria-label="Sugestões de cor">
                  {SUGESTOES.map((s) => (
                    <button
                      key={s}
                      type="button"
                      className={`swatch ${s === v.cor_mascote ? "active" : ""}`}
                      style={{ background: s }}
                      aria-label={`Usar ${s}`}
                      aria-pressed={s === v.cor_mascote}
                      onClick={() => {
                        setCor(s);
                        mudar("cor_mascote", s);
                      }}
                    />
                  ))}
                </div>
              </div>
            )}
            <p className="muted small">As animações do mascote (pulos, zZ, “?”, ✓) são as mesmas em todos os avatares.</p>
          </Card>

          <Card>
            <div className="card-title">
              <h2>Tema do app</h2>
            </div>
            <p className="secondary">Escuro, com a mesma paleta da telinha. Um tema claro só entra quando estiver completo.</p>
          </Card>
        </div>

        <Card className="appearance-preview">
          <div className="card-title">
            <h2>Prévia</h2>
          </div>
          <Preview intervalMs={200} zoomable={false} />
        </Card>
      </div>
    </>
  );
}
