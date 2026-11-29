import { useAction } from "../hooks/useAsync";
import { useOmbro } from "../hooks/useOmbro";
import { Button, Notice } from "./ui";

/** O nome de cada preferência no aviso; as que começam por um dos prefixos dividem o nome. */
const NOMES: Record<string, string> = {
  usb: "usar a tela USB",
  revisao: "revisão do hardware",
  transporte: "transporte",
  porta: "porta serial",
  porta_sim: "porta do simulador",
  brilho: "brilho",
  girar: "girar 180°",
  layout: "layout",
  paisagem: "clássico deitado",
  agente_auto: "agente do Automático",
  agente_classico: "agente do Clássico",
  agente_minimal: "agente do Minimal",
  vista: "visão do Multiagente",
  foco: "agente em foco",
  rotacao: "alternância",
  intervalo_rotacao: "segundos em cada visão",
  intervalo: "intervalo entre quadros",
  cor_mascote: "cor do avatar",
  cor_modo: "cor do avatar",
  pacote_animacao: "pacote de animações",
  avatar_sorteio: "sorteio do avatar",
  "providers.claude": "Claude Code",
  "providers.codex": "Codex",
  "providers.cursor": "Cursor",
  "providers.opencode": "OpenCode",
};
const PREFIXOS: [string, string][] = [
  ["multi_", "agentes visíveis"],
  ["avatares.", "avatares"],
  ["cores_avatares.", "cores dos avatares"],
];

function nomeDe(chave: string): string {
  return NOMES[chave] ?? PREFIXOS.find(([p]) => chave.startsWith(p))?.[1] ?? chave;
}

/**
 * O aviso de "gravado, vale ao reiniciar", com o botão que reinicia o monitoramento (o ombrod, não os agentes).
 * `keys` vem do `pending` do ombrod: o aviso fica enquanto houver algo gravado que ainda não está em uso.
 */
export function RestartNotice({ keys, onDone }: { keys: string[]; onDone?: () => void }) {
  const { api, snapshot } = useOmbro();
  const restart = useAction(() => api.daemonRestart());
  const externo = snapshot?.daemon?.state === "connected" && snapshot.daemon.owner === "external";
  if (!keys.length) return null;
  return (
    <Notice
      tone="info"
      title="Gravado; vale depois de reiniciar o monitoramento"
      actions={
        !externo && (
          <Button size="sm" pending={restart.pending} onClick={() => restart.run().then(onDone)}>
            Reiniciar agora
          </Button>
        )
      }
    >
      {[...new Set(keys.map(nomeDe))].join(", ")}. A tela pisca por um instante; os agentes não são afetados.
      {externo && " Este ombrod foi iniciado num terminal: reinicie-o por lá."}
      {restart.state.status === "error" && <div className="tone-critical">{restart.state.message}</div>}
    </Notice>
  );
}
