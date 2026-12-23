/** Phase 3 mapping-review contracts mirrored from the Change Intelligence API. */

export type MappingRelationshipType =
  | "pull_request_task"
  | "pull_request_project"
  | "pull_request_repository"
  | "commit_task"
  | "employee_task_assignment";

export type MappingReviewStatus =
  | "confirmed_automatically"
  | "pending_review"
  | "confirmed_by_reviewer"
  | "rejected_by_reviewer"
  | "conflict_requiring_review"
  | "unresolved";

export type MappingDecisionAction =
  | "system_seed"
  | "confirm"
  | "reject"
  | "correct"
  | "reopen";

export type MappingTargetEntityType =
  | "task"
  | "project"
  | "repository"
  | "employee"
  | "none";

export type ReviewerAuthenticity = "development_test";

export interface ReviewerIdentity {
  reviewer_id: string;
  display_name: string;
  authenticity: ReviewerAuthenticity;
}

export interface MappingSourceProvenance {
  source_systems: string[];
  source_record_ids: string[];
  method: string;
  explanation: string | null;
}

export interface MappingCandidate {
  candidate_id: string;
  target_entity_type: MappingTargetEntityType;
  target_entity_id: string | null;
  provenance: MappingSourceProvenance;
  explanation: string;
  is_automatic_suggestion: boolean;
}

export interface MappingOverride {
  override_id: string;
  mapping_id: string;
  relationship_type: MappingRelationshipType;
  target_entity_type: MappingTargetEntityType;
  target_entity_id: string | null;
  reviewer: ReviewerIdentity;
  rationale: string;
  created_at: string;
  decision_id: string;
}

export interface MappingSubjectReferences {
  repository_id: string | null;
  pull_request_id: string | null;
  pull_request_number: number | null;
  commit_sha: string | null;
  project_id: string | null;
  task_id: string | null;
  employee_id: string | null;
}

export interface TaskReferenceContext {
  task_id: string;
  location?: string;
  raw_value?: string | null;
}

export interface MappingOriginalAssociation {
  status: string;
  method: string | null;
  task_id: string | null;
  project_id: string | null;
  repository_id: string | null;
  employee_id: string | null;
  candidate_source_ids: string[];
  pull_request_references: TaskReferenceContext[];
  branch_references: TaskReferenceContext[];
  explanation: string;
  association: Record<string, unknown> | null;
}

export interface MappingReviewItem {
  mapping_id: string;
  relationship_type: MappingRelationshipType;
  status: MappingReviewStatus;
  subject: MappingSubjectReferences;
  original_association: MappingOriginalAssociation;
  candidates: MappingCandidate[];
  current_override: MappingOverride | null;
  latest_decision_id: string | null;
  source_fingerprint: string;
  source_changed_since_review: boolean;
  automatic_confirmed: boolean;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface MappingDecision {
  decision_id: string;
  mapping_id: string;
  action: MappingDecisionAction;
  previous_status: MappingReviewStatus | null;
  new_status: MappingReviewStatus;
  previous_decision_id: string | null;
  selected_candidate_id: string | null;
  corrected_target_entity_type: MappingTargetEntityType | null;
  corrected_target_entity_id: string | null;
  reviewer: ReviewerIdentity | null;
  rationale: string | null;
  reopen_reason: string | null;
  source_identifiers: string[];
  source_fingerprint: string;
  decided_at: string;
}

export interface MappingDecisionHistoryEntry {
  decision: MappingDecision;
  original_association_snapshot: MappingOriginalAssociation;
  previous_override: MappingOverride | null;
  new_override: MappingOverride | null;
}

export interface MappingReviewListResponse {
  items: MappingReviewItem[];
  total: number;
  storage: "in_memory_dev" | "postgresql";
}

export interface MappingReviewDetailResponse {
  item: MappingReviewItem;
  history: MappingDecisionHistoryEntry[];
  storage: "in_memory_dev" | "postgresql";
}

export interface MappingDecisionHistoryResponse {
  mapping_id: string;
  entries: MappingDecisionHistoryEntry[];
  storage: "in_memory_dev" | "postgresql";
}

export interface MappingDecisionConcurrencyFields {
  expected_version?: number | null;
  idempotency_key?: string | null;
}

export interface ConfirmMappingRequest extends MappingDecisionConcurrencyFields {
  reviewer: ReviewerIdentity;
  candidate_id: string;
  rationale: string;
}

export interface RejectMappingRequest extends MappingDecisionConcurrencyFields {
  reviewer: ReviewerIdentity;
  candidate_id?: string | null;
  rationale: string;
}

export interface CorrectMappingRequest extends MappingDecisionConcurrencyFields {
  reviewer: ReviewerIdentity;
  target_entity_type: MappingTargetEntityType;
  target_entity_id: string;
  rationale: string;
  candidate_id?: string | null;
}

export interface ReopenMappingRequest extends MappingDecisionConcurrencyFields {
  reviewer: ReviewerIdentity;
  rationale: string;
  reopen_reason: string;
}

export interface ListMappingReviewsParams {
  status?: MappingReviewStatus | null;
  relationship_type?: MappingRelationshipType | null;
  include_automatic?: boolean;
}

export type ReadinessStatusName =
  | "ready"
  | "conditionally_ready"
  | "not_ready"
  | "insufficient_evidence";

export interface PocFileChange {
  path: string;
  change_type: string;
  additions: number;
  deletions: number;
  summary: string | null;
}

export interface PocTaskView {
  task_id: string | null;
  title: string | null;
  description: string | null;
  category: string | null;
  mapping_status: string | null;
  mapping_method: string | null;
  mapping_explanation: string | null;
  explicit_mapping: boolean;
}

export interface PocSemanticEvidenceItemView {
  kind: string;
  role: string;
  path?: string | null;
  symbol?: string | null;
  excerpt?: string | null;
  novelty?: string | null;
  provenance?: string | null;
  evidence_id?: string | null;
  note?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  source_url?: string | null;
  html_url?: string | null;
}

/**
 * Structured packaging inspection diagnostics (D1.2).
 * Intra-file counters are accumulated event counts, not unique-definition counts.
 * inadequate_changed_path_count is the full total; inadequate_changed_paths is capped.
 * null/omit on the parent means unavailable; zeros on a present object mean observed none.
 */
export interface RequirementInspectionDiagnostics {
  inadequate_changed_path_count: number;
  inadequate_changed_paths: string[];
  definitions_discovered: number;
  definitions_term_matching: number;
  definitions_selected: number;
  definitions_term_matching_unselected: number;
  window_regions_omitted: number;
  changed_regions_compressed: number;
  relevant_excerpt_omissions: number;
  to_item_clips: number;
}

export interface PocSemanticRequirementView {
  statement: string;
  /** Final semantic fulfilment classification (authoritative for display). */
  classification: string;
  certainty: string;
  explanation: string;
  /** Task field origin; title/description must not alone drive file In-Scope. */
  source_kind?: string | null;
  /** explicit_acceptance_criterion | inferred_from_task */
  requirement_origin?: string | null;
  /** LLM proposal before preexisting-policy resolution, when distinct from final. */
  original_classification?: string | null;
  /** deterministic | llm | llm_coerced */
  assessment_method?: string | null;
  /** Why classification changed under preexisting policy; set only when coerced. */
  resolution_reason?: string | null;
  supported_behaviours: string[];
  unsupported_behaviours: string[];
  files: string[];
  symbols: string[];
  direct_evidence: string[];
  indirect_evidence: string[];
  missing_evidence: string[];
  /** Assertion lines associated with this AC (not test discovery alone). */
  assertion_evidence?: string[];
  /** Concise expected behaviour from assessment interpretation when available. */
  expected_behaviour?: string | null;
  actual_behaviour?: string | null;
  pr_contribution?: string[];
  preexisting_behaviour?: string[];
  already_present_before_pr?: string[];
  /** Decision rationale without lengthy interpretation preamble. */
  decision_explanation?: string | null;
  missing_behaviour?: string[];
  /** Informational judge notes (e.g. "not covered by a test"); never block delivery. */
  notes?: string[];
  /** Set when a deterministic consistency check changed the judge's label. */
  label_normalisation?: string | null;
  limitations?: string[];
  evidence_items?: PocSemanticEvidenceItemView[];
  /** From evidence package; null when no package for this requirement. */
  retrieval_complete?: boolean | null;
  /** From evidence package; null when no package for this requirement. */
  baseline_complete?: boolean | null;
  pr_change_inspection_complete?: boolean | null;
  baseline_candidate_inspection_complete?: boolean | null;
  behavioural_covering_found?: boolean | null;
  /** Packaging diagnostics; null when legacy/unavailable. */
  inspection_diagnostics?: RequirementInspectionDiagnostics | null;
}

export interface ScopeFulfilmentCounters {
  total: number;
  satisfied: number;
  implemented_in_pr: number;
  partially: number;
  already_implemented: number;
  not_completed: number;
  unproven: number;
  /** Criteria whose fulfilment judges disagreed without a majority (absent on older reports). */
  needs_review?: number;
}

export interface PocSemanticScopeView {
  available: boolean;
  overall: string | null;
  summary: string | null;
  requirements: PocSemanticRequirementView[];
  /** Authoritative backend file groups (Stage 3). Prefer these over client derivation. */
  in_scope_files?: string[];
  partially_in_scope_files?: string[];
  out_of_scope_files?: string[];
  limitations?: string[];
  /** Criterion counters derived by the API from ``scope_decision.fulfilment_summary``. */
  fulfilment_counters?: ScopeFulfilmentCounters | null;
  scope_decision?: {
    scope_verdict: "in_scope" | "partially_in_scope" | "out_of_scope" | "insufficient_evidence" | null;
    analysis_status?: "ok" | "analysis_failed";
    analysis_failure_reason?: string | null;
    fulfilment_summary?: Record<string, string>;
    confidence?: "high" | "medium" | "low";
    limitations?: string[];
    hunk_attributions?: Array<{
      hunk_id: string;
      path: string;
      role: string;
      serves_criteria?: string[];
      what_it_does?: string;
      evidence_lines?: string[];
    }>;
    attribution_normalisations?: Array<{
      hunk_id: string;
      from_role: string;
      to_role: string;
      reason: string;
    }>;
    judge_model?: string | null;
    cross_task_impacts?: Array<{
      task_id: string;
      title: string;
      status: string;
      repository: string;
      impact_type: string;
      affected_criteria?: string[];
      evidence?: Array<
        | string
        | {
            file?: string;
            symbol?: string;
            line?: string;
            line_number?: number | null;
          }
      >;
      reason: string;
      confidence?: string;
      delivery?: string | null;
      missing?: string | null;
      severity?: string | null;
    }>;
    cross_task_notes?: string[];
  } | null;
}

export interface PocScopeView {
  /** @deprecated Lexical Module 5 copy. Never used for scope decisions. */
  within_scope: string | null;
  scope_verdict?: string | null;
  summary: string | null;
  out_of_scope_paths: string[];
  in_scope_paths: string[];
  partially_related_paths: string[];
  uncertain_paths: string[];
  requirements_covered: string[];
  requirements_not_covered: string[];
  missing_evidence: string[];
  other_tasks: string[];
  declared_task_dependencies: string[];
  task_requirements: string[];
  files: PocFileScope[];
  semantic?: PocSemanticScopeView | null;
}

export interface PocChangedSymbol {
  name: string;
  kind: string;
  change: string;
}

export interface PocRequirementMatch {
  statement: string;
  /** Terms shared by the file's path or diff and the requirement. Not proof of implementation. */
  shared_terms: string[];
}

export interface PocFileScope {
  path: string;
  classification: string;
  certainty: string;
  explanation: string;
  matched_requirements: PocRequirementMatch[];
  unmatched_requirements: string[];
  changed_symbols: PocChangedSymbol[];
  commit_messages: string[];
  uncertainty_reasons: string[];
}

export interface PocDependencyEdge {
  changed_path: string | null;
  relationship: string;
  impacted_path: string;
  explanation: string;
}

export interface PocUnresolvedDependency {
  label: string;
  source_file_path: string | null;
  resolution_status: string | null;
  explanation: string;
}

export type PocImpactStatus = "complete" | "partial" | "insufficient_evidence" | "unavailable";

export interface PocImpactGap {
  kind: string;
  label: string;
  items: string[];
  source_paths: string[];
  explanation: string;
}

export interface PocImpactView {
  available: boolean;
  /** Coverage status from the impact analysis. `limitations` alone never means partial. */
  status: PocImpactStatus;
  status_explanation: string | null;
  coverage_gaps: PocImpactGap[];
  explanation: string | null;
  edges: PocDependencyEdge[];
  unresolved: PocUnresolvedDependency[];
  limitations: string[];
}

export interface PocRiskDimension {
  dimension: string;
  score: number | null;
  scored: boolean;
  status: string;
  explanation: string;
  reasons: string[];
  unscored_reason?: string | null;
}

export interface PocRiskView {
  available: boolean;
  level: string | null;
  score: number | null;
  explanation: string | null;
  coverage_ratio: number | null;
  coverage_explanation: string | null;
  meets_minimum_coverage: boolean | null;
  unscored_dimensions: string[];
  top_reasons?: string[];
  dimensions: PocRiskDimension[];
  limitations: string[];
}

export interface PocTestView {
  recommendation_id: string;
  name: string;
  priority: string | null;
  reason: string;
  related_files: string[];
  executed: boolean | null;
  execution_label: string;
  observed_result?: string | null;
  traceability_status?: string | null;
}

export interface PocCheckView {
  name: string;
  requirement: string;
  execution_status: string;
  observed_result: string;
  identity_status: string;
  workflow_name?: string | null;
  source_url?: string | null;
  run_id?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface PocValidationView {
  available: boolean;
  explanation: string | null;
  checks: PocCheckView[];
  missing_evidence: string[];
  limitations: string[];
}

export interface PocReadinessItem {
  title: string;
  detail: string;
}

export interface PocReadinessView {
  available: boolean;
  status: ReadinessStatusName | null;
  summary: string | null;
  explanation: string | null;
  blockers: PocReadinessItem[];
  conditions: PocReadinessItem[];
  missing_evidence: PocReadinessItem[];
  rationale: string[];
}

export interface PocReportFact {
  name: string;
  value: string | null;
  items: string[];
}

export interface PocReportSection {
  section_id: string;
  title: string;
  present: boolean;
  evidence_accepted: boolean;
  summary: string;
  facts: PocReportFact[];
}

export interface PocStageNote {
  name: string;
  execution_status: string;
  identity_status: string | null;
  reason: string | null;
}

export interface PocModelItem {
  kind: string;
  statement: string;
  reference: string;
}

export interface PocModelModule {
  module: string;
  title: string;
  status: string;
  model_calls: number;
  items: PocModelItem[];
  limitations: string[];
}

export interface PocModelExplanations {
  available: boolean;
  provider: string | null;
  model: string | null;
  model_calls: number;
  notice: string | null;
  modules: PocModelModule[];
  error: string | null;
}

export type PocAnalysisState = "analysed" | "not_analysed" | "stale" | "failed";

export interface PocPullRequest {
  id: string;
  pull_request_number: number;
  title: string;
  repository_name: string;
  source_branch: string | null;
  target_branch: string | null;
  base_revision?: string | null;
  head_revision?: string | null;
  author: string | null;
  created_at: string | null;
  state: string | null;
  organization_id: string | null;
  organization_name: string | null;
  team_id: string | null;
  team_name: string | null;
  project_id: string | null;
  project_name: string | null;
  employee_id: string | null;
  employee_name: string | null;
  task_id: string | null;
  task_title: string | null;
  files_changed: number;
  lines_added: number;
  lines_deleted: number;
  readiness_status: ReadinessStatusName | null;
  /** Analysis lifecycle; absent on legacy rows that were always analysed. */
  analysis_state?: PocAnalysisState | null;
  /** Head commit the stored analysis was produced for. */
  analysed_head_revision?: string | null;
  risk_level: string | null;
  risk_score: number | null;
  /** Latest analysis run for this pull request. */
  last_run_at: string | null;
  /** First generation of the stored report snapshot; reused while content is unchanged. */
  report_generated_at: string | null;
  files: PocFileChange[];
  task: PocTaskView;
  scope: PocScopeView;
  change_summary: string | null;
  impact: PocImpactView;
  risk: PocRiskView;
  tests: PocTestView[];
  validation: PocValidationView;
  readiness: PocReadinessView;
  report_sections: PocReportSection[];
  stages: PocStageNote[];
  limitations: string[];
  model_explanations?: PocModelExplanations;
}

export interface PocDataSourceProvenance {
  data_mode: "mock" | "hybrid";
  team1: "mock" | "live";
  team2: "mock" | "live";
  github: "mock" | "live";
  github_live_ready: boolean;
  provider_world: "unit" | "poc";
  hybrid_repository: string | null;
  summary: string;
}

export interface PocDashboardSelection {
  repository: string | null;
  pull_request_number: number | null;
  available_repositories: string[];
  available_pull_request_numbers: number[];
}

export interface PocDashboardResponse {
  last_run_at: string | null;
  /** Latest report snapshot generation time. */
  generated_at: string | null;
  data_source: string;
  /** Active CI data mode (default mock). */
  data_mode?: "mock" | "hybrid";
  source_provenance?: PocDataSourceProvenance | null;
  selection?: PocDashboardSelection | null;
  evidence_limitations?: string[];
  hierarchy_notes: string[];
  pull_requests: PocPullRequest[];
  latest_refresh_failed?: boolean;
  latest_refresh_failure_reason?: string | null;
  showing_cached_result?: boolean;
}
