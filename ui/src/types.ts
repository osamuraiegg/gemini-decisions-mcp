export type DecisionKind = 'noul' | 'choice' | 'score' | 'evaluate' | 'ensemble' | 'dry_run';

export interface PlannedInputItemInfo {
  index: number;
  transport: 'inline_text' | 'inline_media' | 'auto_upload' | 'files_api_ref' | 'remote_uri' | string;
  raw_bytes: number;
  inline_cost_bytes: number;
  media_type?: string;
  mime_type?: string;
  path?: string;
  file_name?: string;
  uri?: string;
  options?: Record<string, unknown>;
}

export interface InputPlanInfo {
  item_count: number;
  total_inline_bytes: number;
  max_inline_bytes: number;
  auto_upload_enabled: boolean;
  would_auto_upload: {
    index: number;
    path: string;
    mime_type?: string;
    raw_bytes: number;
  }[];
  files_api_refs: string[];
  remote_uris: string[];
  items: PlannedInputItemInfo[];
}

export interface TransportInfo {
  auto_uploaded?: {
    path: string;
    file_name: string;
    mime_type?: string;
    raw_bytes?: number;
    cached?: boolean;
  }[];
  resolved_files?: {
    file_name: string;
    mime_type?: string;
  }[];
  remote_uris?: string[];
}

export interface ModalityTokenUsage {
  modality: string;
  tokens: number;
}

export interface UsageInfo {
  input_tokens: number;
  output_tokens: number;
  input_tokens_by_modality?: ModalityTokenUsage[];
}

export interface NoulAnswer {
  probability: number;
  is_likely: boolean;
  confidence: number;
  type?: 'noul';
  mean_probability?: number;
  median_probability?: number;
  min_probability?: number;
  max_probability?: number;
  stdev_probability?: number;
  yes_votes?: number;
  no_votes?: number;
  samples?: number[];
}

export interface ChoiceAnswer {
  choice: string | null;
  confidence: number;
  probabilities: Record<string, number>;
  type?: 'choice';
  agreement_rate?: number;
  vote_counts?: Record<string, number>;
  samples?: (string | null)[];
}

export interface ScoreAnswer {
  score: number;
  confidence: number;
  legend: Record<string, string>;
  probabilities?: Record<string, number>;
  type?: 'score';
  mean_score?: number;
  median_score?: number;
  min_score?: number;
  max_score?: number;
  stdev_score?: number;
  samples?: number[];
}

export type AnyAnswer = NoulAnswer | ChoiceAnswer | ScoreAnswer | Record<string, unknown>;

export interface QuestionDef {
  type: 'noul' | 'choice' | 'score' | string;
  instructions: string | Record<string, unknown> | unknown[];
  criteria?: Record<string, string | null> | string[] | null;
}

export interface SavedRun {
  id: string;
  created_at: string;
  tool_name: string;
  kind: DecisionKind;
  model: string;
  latency_ms: number;
  input_tokens: number;
  input_tokens_by_modality?: ModalityTokenUsage[];
  state_preview: string;
  file_paths: string[];
  summary_text: string;
  label?: string | null;
  question_count?: number;
  questions?: Record<string, QuestionDef>;
  answers?: Record<string, AnyAnswer>;
  dry_run?: boolean;
  input_plan?: InputPlanInfo;
  transport?: TransportInfo;
}

export interface RunStats {
  total_runs: number;
  total_input_tokens: number;
  avg_latency_ms: number;
  by_kind: Record<string, number>;
}

export interface PresetItem {
  id: string;
  name: string;
  description: string;
  kind: DecisionKind;
  questions: Record<string, QuestionDef>;
  default_state: string;
  is_builtin: boolean;
  updated_at: string;
}

export interface InlineToolPayload {
  view?: 'inline';
  kind: DecisionKind;
  run_id?: string;
  created_at?: string;
  question_id?: string;
  probability?: number;
  is_likely?: boolean;
  confidence?: number;
  choice?: string | null;
  probabilities?: Record<string, number>;
  score?: number;
  legend?: Record<string, string>;
  answers?: Record<string, AnyAnswer>;
  questions?: Record<string, QuestionDef>;
  state_preview?: string;
  file_paths?: string[];
  summary_text?: string;
  usage?: UsageInfo;
  latency_ms?: number;
  model?: string;
  dry_run?: boolean;
  valid?: boolean;
  question_count?: number;
  input_plan?: InputPlanInfo;
  transport?: TransportInfo;
  ui_locale?: 'auto' | 'ja' | 'en';
}

export interface BoardToolPayload {
  view: 'board';
  tab?: 'audit' | 'playground' | 'history' | 'presets';
  active_run: SavedRun | null;
  runs: SavedRun[];
  total_runs: number;
  stats: RunStats;
  presets: PresetItem[];
  ui_locale?: 'auto' | 'ja' | 'en';
}

export type ToolPayload = InlineToolPayload | BoardToolPayload;

export interface HostCaps {
  serverTools: boolean;
  message: boolean;
  updateModelContext: boolean;
  openLinks: boolean;
}
