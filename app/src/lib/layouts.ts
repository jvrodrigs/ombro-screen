/**
 * Os layouts da telinha como a interface os mostra. Os ids são os do config.json (config.py): "minimal-v2" aparece como
 * Minimal. "ombro" é um nome antigo de "auto" (o mesmo desenho), que um ombrod anterior ainda anuncia e pode ter em
 * uso: a interface o mostra como Automático e não o oferece.
 */
export const LAYOUTS = ["auto", "classico", "minimal-v2", "multiagente"] as const;

const NOMES_ANTIGOS: Record<string, string> = { ombro: "auto" };

/** O id de hoje de um layout em uso ou gravado; null se não há um texto. */
export function layoutCanonico(id: unknown): string | null {
  return typeof id === "string" ? (NOMES_ANTIGOS[id] ?? id) : null;
}

/** O que se oferece: os quatro, na ordem da tela, entre os que o ombrod aceita. */
export function layoutsOferecidos(choices: unknown[] | undefined): string[] {
  return LAYOUTS.filter((l) => choices?.includes(l));
}

const NOMES: Record<string, string> = {
  auto: "Automático",
  classico: "Clássico",
  "minimal-v2": "Minimal",
  multiagente: "Multiagente",
};

export function layoutNome(id: string): string {
  const atual = layoutCanonico(id) ?? id;
  return NOMES[atual] ?? atual;
}

export const LAYOUT_DESC: Record<string, string> = {
  auto: "O padrão: uso, tokens, sistema e o cloud",
  classico: "O painel antigo, com GPU, rede e disco; em pé ou deitado",
  "minimal-v2": "O mesmo conteúdo, mais limpo, com CPU e RAM em barras",
  multiagente: "Claude Code, Codex, Cursor e OpenCode juntos",
};

/** A preferência de agente de cada layout de um agente só (config.py: CHAVE_DO_AGENTE). */
export const CHAVE_DO_AGENTE: Record<string, string> = {
  auto: "agente_auto",
  classico: "agente_classico",
  "minimal-v2": "agente_minimal",
};
