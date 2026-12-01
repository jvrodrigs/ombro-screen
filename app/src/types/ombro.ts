// O contrato com o backend: a IPC v1 do ombrod (docs/ipc.md), a saída --json da CLI (integrations, service,
// doctor) e o que o lado Rust do app acrescenta (Snapshot, DaemonState, AppInfo). Campos desconhecidos são
// ignorados; campos que o backend não informa são `null`, e a interface nunca os troca por zero.

export type ProviderId = "claude" | "codex" | "cursor" | "opencode";
export const PROVIDER_IDS: ProviderId[] = ["claude", "codex", "cursor", "opencode"];

export type ErrorKind =
  | "daemon_unavailable"
  | "protocol_mismatch"
  | "rejected"
  | "ipc"
  | "backend_missing"
  | "cli"
  | "not_allowed";

export interface AppError {
  kind: ErrorKind;
  code?: string;
  message: string;
}

export type DaemonOwner = "app" | "launchd" | "external";

export type DaemonState =
  | { state: "connected"; owner: DaemonOwner; pid: number | null }
  | { state: "waiting_for_service" }
  | { state: "incompatible"; reason: string }
  | { state: "failed"; reason: string };

export type Lifecycle = "starting" | "running" | "degraded" | "stopping" | "stopped";
export type HealthStatus = "healthy" | "degraded" | "unhealthy" | "unavailable";

export interface SystemMetrics {
  cpu_percent: number;
  ram_used_bytes: number;
  ram_total_bytes: number;
  memory_pressure: "normal" | "warning" | "critical" | null;
}

export interface DaemonStatus {
  daemon: Lifecycle;
  version: string;
  protocol: number;
  pid: number;
  started_at: string | null;
  uptime_s: number;
  health: HealthStatus;
  providers: { configured: number; installed: number; operational: number };
  sessions: number;
  waiting: number;
  errors: number;
  display: { kind: DisplayKind; connection: DisplayConnection; layout: string };
  storage: "persistent" | "memory_only" | "disabled" | string;
  demo: boolean;
  collected_at: string | null;
  conflicts: number[];
  system?: SystemMetrics | null;
}

export type Capability =
  | "sessions"
  | "attention"
  | "token_usage"
  | "quota_windows"
  | "context_usage"
  | "costs"
  | "events";

export interface QuotaWindow {
  id: string;
  label: string;
  used_percent: number | null;
  resets_at: string | null;
  /** A janela reiniciou depois da última observação: sem número até a próxima (nunca 0% presumido). */
  expired?: boolean;
}

/** fresh: observado há pouco; stale: o último valor conhecido; awaiting_update: reiniciou e não há número novo. */
export type QuotaState = "fresh" | "stale" | "awaiting_update";

export interface Quotas {
  source: string;
  /** Quando o dado foi observado (não quando o ombrod leu o arquivo de novo). */
  fetched_at: string | null;
  observed_at?: string | null;
  stale: boolean;
  state?: QuotaState;
  /** O que os percentuais cobrem: a assinatura inteira, ou não informado pela fonte. */
  scope?: "account" | "unknown";
  /** A fonte se atualiza sozinha? Falso: só há número novo quando o agente no terminal faz algo que o produz. */
  auto_update?: boolean;
  windows: QuotaWindow[];
}

export interface Usage {
  scope: string;
  total_tokens: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  messages: number | null;
}

/** Estados do core/resumo.py (em português no backend). */
export type ProviderState =
  | "nao_instalado"
  | "nao_configurado"
  | "indisponivel"
  | "erro"
  | "aprovacao"
  | "aguardando"
  | "alerta"
  | "trabalhando"
  | "sem_sessoes"
  | "ocioso"
  | "desconhecido"
  | "incompativel"
  | "conflito"
  | "coletando"
  | "sem_plugin"
  | "nao_verificado"
  | "desconectado";

export interface ProviderInfo {
  /** O que a integração diz de si (hoje, só o OpenCode). */
  condition?: "offline" | "never" | "collecting" | "incompatible" | "unverified" | "unregistered" | "conflict" | "partial" | null;
  /** Quantas sessões estão com estado desconhecido (só o OpenCode publica). */
  unknown_sessions?: number;
  /** Sessões cuja origem saiu do ar: só o último estado conhecido, fora das contagens de agora (só o OpenCode). */
  disconnected_sessions?: number;
  condition_detail?: string | null;
  version?: string | null;
  /** Sobe quando uma sessão deixa de trabalhar sem um fim confirmado: o app não comemora um "concluído" por isso. */
  unconfirmed?: number;
  id: ProviderId;
  name?: string;
  enabled: boolean;
  capabilities?: Capability[];
  installed?: boolean | null;
  integration?: "ok" | "not_installed" | "not_configured" | null;
  collection?: "ok" | "partial" | "error" | null;
  state?: ProviderState;
  sessions?: number;
  working?: number;
  waiting?: number;
  errors?: number;
  quota_max_percent?: number | null;
  stale_parts?: string[];
  recovered?: boolean;
  last_collected_at?: string | null;
  last_event_at?: string | null;
  quotas?: Quotas | null;
  usage?: Usage | null;
  /** O avatar que o ombrod usa para este agente agora (o "aleatório ao iniciar" já sorteado). */
  avatar?: ResolvedAvatar | null;
}

export interface ResolvedAvatar {
  avatar: string;
  color: string;
  /** A preferência: "padrao", "aleatorio" ou o id de um avatar. */
  choice: string;
}

export type SessionStatus = "working" | "idle" | "waiting" | "approval" | "error" | "unknown";

export interface Session {
  provider: ProviderId;
  session_id: string;
  project: string | null;
  status: SessionStatus;
  activity: string;
  attention: string;
  started_at: string | null;
  status_since: string | null;
  updated_at: string | null;
  /** A espera veio de uma releitura: aparece, mas não notifica. */
  recovered?: boolean;
  /** A fonte saiu do ar: o status é o último conhecido, não o de agora (hoje, só o OpenCode). */
  disconnected?: boolean;
}

export interface HealthComponent {
  status: HealthStatus;
  state: string;
}

export interface Health {
  status: HealthStatus;
  components: Record<string, HealthComponent>;
}

/**
 * O pacote de animações do mascote (ombro/animacoes.py): o escolhido, o em uso no app e na telinha, e por que a troca
 * ainda espera. Ausente num ombrod de antes desta opção (então vale o "vivo").
 */
export interface AnimationStatus {
  desired: string;
  applied: string;
  pending: boolean;
  /** starting: o Ombro ainda não leu os agentes; activity: um agente trabalhando ou esperando você; settling: algo
   * acabou de terminar; mascot: o mascote da telinha está no meio de uma animação. */
  waiting_for: "starting" | "activity" | "settling" | "mascot" | null;
  busy_providers: ProviderId[];
  /** Um pacote que não carregou (segue o em uso). */
  failed: string | null;
  choices: string[];
  /** Os pacotes da biblioteca que ainda não dá para escolher, com o porquê. */
  unavailable: { id: string; reason: string }[];
}

export interface Snapshot {
  seq: number;
  at_ms: number;
  daemon: DaemonState | null;
  status: DaemonStatus | null;
  providers: {
    providers: ProviderInfo[];
    collected_at: string | null;
    ombro_avatar?: ResolvedAvatar | null;
    random_mode?: "inicio" | "sessao";
    /** A cor do corpo por id de avatar: "default", "rgb" ou "#RRGGBB" (só os que têm entrada; ver cores.tsx). */
    avatar_colors?: Record<string, string>;
    animation?: AnimationStatus | null;
  } | null;
  sessions: { sessions: Session[]; collected_at: string | null } | null;
  health: Health | null;
  error: AppError | null;
}

export type DisplayKind = "usb" | "simulator" | "none";
export type DisplayConnection = "connected" | "disconnected" | "error" | "conflict" | "none";

export interface DisplayStatus {
  kind: DisplayKind;
  connection: DisplayConnection;
  transport?: string | null;
  revision?: string | null;
  port?: string | null;
  brightness?: number | null;
  orientation?: string | null;
  layout: string;
  /** O tamanho do quadro: o da tela escolhida, na orientação em uso (sem tela, 480×320 ou 320×480). */
  width?: number;
  height?: number;
  /** A tela USB escolhida ("1cbe:0050", "1a86:5722"); null sem nenhuma (ou numa revisão sem identificação). */
  device?: string | null;
  model?: string | null;
  /** O que essa tela permite ajustar; null sem tela. Um ombrod anterior não manda o campo. */
  capabilities?: { brightness: boolean; rotate: boolean } | null;
  /** Algo plugado que não foi usado, e por quê. */
  warning?: string | null;
  frames: number;
  last_frame_at: string | null;
  connected_since?: string | null;
  last_error?: string | null;
  url?: string | null;
  /** O agente do layout de um agente no último quadro desenhado; null no multiagente (ou antes do primeiro quadro). */
  agent?: { selected: string; effective: ProviderId | null; condition: ProviderState | "desligado" | "sem_agente" } | null;
  /** No multiagente, o que o último quadro desenhado resolveu; null nos outros layouts. */
  multi?: {
    selected: ProviderId[];
    providers: { id: ProviderId; state: ProviderState | "desligado"; eligible: boolean }[];
    configured: { view: string; focus: ProviderId | null; rotate: boolean };
    view: "overview" | "focus" | "attention";
    focus: ProviderId | null;
    focus_source: "manual" | "automatic" | "rotation" | null;
    reason: "configured" | "urgent" | "rotation";
    notice: "outside_selection" | "no_eligible" | null;
    subject: ProviderId | null;
  } | null;
  /** Quem o mascote da telinha representa agora, com qual avatar, estado e cor. */
  mascot?: { avatar: string; provider: ProviderId | null; state: string; color: string; package?: string };
}

export type Preview =
  | { available: false }
  | { available: true; format: "png"; width: number; height: number; captured_at: string | null; data_base64: string };

export type ConfigValue = string | number | boolean | null;

export interface ConfigInfo {
  file: string;
  file_exists: boolean;
  /** O que está em uso agora no ombrod (não o que está no arquivo). */
  values: Record<string, unknown>;
  providers_enabled: Record<ProviderId, boolean>;
  editable: string[];
  live: string[];
  layouts_live: string[];
  views: string[];
  /** Gravado no config.json, mas só entra em uso ao reiniciar o ombrod: {chave: valor gravado}. */
  pending?: Record<string, ConfigValue>;
  /** Sobe a cada mudança de preferência neste ombrod: uma resposta com revisão menor é velha. */
  revision?: number;
  /** Qual ombrod respondeu: as revisões só se comparam dentro da mesma instância (reiniciou, recomeçam). */
  instance?: string;
  animation?: AnimationStatus | null;
}

export interface SchemaOption {
  key: string;
  group: "display" | "appearance" | "multi_agent" | "providers" | "hardware" | "diagnostics" | string;
  type: "boolean" | "enum" | "string" | "integer" | "number" | "color";
  description: string;
  live: boolean;
  nullable: boolean;
  choices?: (string | number)[];
  min?: number;
  max?: number;
}

export interface ConfigSchema {
  version: number;
  options: SchemaOption[];
}

export interface ConfigUpdateResult {
  /** Em uso agora. */
  applied: string[];
  /** Gravadas, mas só entram em uso ao reiniciar o ombrod. */
  restart_required: string[];
  /** Em uso, mas a tela USB está fora: ela recebe (brilho, orientação) quando reconectar. */
  deferred?: string[];
  persisted: boolean;
  file: string | null;
  /** O valor em uso de cada chave pedida, depois da operação. */
  values?: Record<string, ConfigValue>;
  pending?: Record<string, ConfigValue>;
  revision?: number;
  instance?: string;
  animation?: AnimationStatus | null;
}

/** O que a CLI imprimiu (`result`) e o código de saída. */
export interface CliResult<T> {
  exit_code: number;
  result: T;
}

export type IntegrationState = "configured" | "partial" | "not_configured" | "conflict" | "invalid";

export interface IntegrationCheck {
  provider: ProviderId;
  file: string;
  existe: boolean;
  instalado: boolean;
  eventos: string[];
  presentes: string[];
  desatualizados: string[];
  ambiguos: string[];
  sobrando: string[];
  hook_existe: boolean;
  erro: string | null;
  state: IntegrationState;
  /** Só o Codex: eventos com as entradas importadas do Cursor (recuperáveis, com prévia). */
  importadas?: string[];
  /** Só o Codex: eventos com o hook do Ombro preso a um matcher. */
  restritos?: string[];
  /** Só o OpenCode: o trecho que você cola na configuração dele (o Ombro não a edita). */
  trecho?: string | null;
}

export type IntegrationAction = "check" | "install" | "uninstall" | "rollback";

export type IntegrationRunResult =
  | {
      ok: true;
      provider: ProviderId;
      action: string;
      file: string;
      changed: boolean;
      dry_run: boolean;
      diff: string;
      backup: string | null;
      check: IntegrationCheck | null;
      note: string;
      /** Só o Codex: a marca da prévia; confirmar com ela recusa qualquer diferença. */
      base?: string | null;
    }
  | { ok: false; provider: ProviderId; action: string; error: string };

export type ServiceAction = "status" | "install" | "uninstall" | "start" | "stop" | "restart" | "migrate" | "rollback";

export interface LaunchdInfo {
  state?: string;
  pid?: number;
  last_exit_code?: string;
}

export interface ServiceStatus {
  label: string;
  plist: string;
  installed: boolean;
  ours: boolean;
  loaded: LaunchdInfo | null;
  log: string;
  program: string[];
  legacy: { label: string; plist: string; installed: boolean; loaded: LaunchdInfo | null };
  backups: string[];
}

export type ServiceRunResult =
  | { ok: true; action: string; dry_run: boolean; steps: string[] }
  | { ok: false; action: string; error: string; steps?: string[] };

export type CheckStatus = "PASS" | "WARN" | "FAIL" | "SKIP";

export interface DoctorCheck {
  id: string;
  category: "environment" | "service" | "providers" | "storage" | "display" | "configuration" | string;
  status: CheckStatus;
  title: string;
  message: string;
  action: string | null;
  details?: Record<string, unknown>;
}

export interface DoctorResult {
  schema: "ombro.doctor";
  schema_version: number;
  ombro_version: string;
  ipc_protocol: number;
  generated_at: string;
  summary: { status: CheckStatus; pass: number; warn: number; fail: number; skip: number };
  checks: DoctorCheck[];
}

export interface AppInfo {
  version: string;
  protocol: number;
  mode: "bundled" | "development" | null;
  backend_error: AppError | null;
  location_problem: string | null;
  service_installed: boolean;
  legacy_installed: boolean;
  arch: string;
  os_version: string | null;
}

export interface AppPrefs {
  onboarding_completed: boolean;
  notifications: boolean;
  owned_daemon_pid: number | null;
  autostart: boolean;
}

export type Link = "repository" | "releases" | "issues" | "docs" | "troubleshooting" | "notification_settings" | "third_party_notices";
