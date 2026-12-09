/** TypeScript contracts for Module 1 GitHub integration APIs (multi-PAT). */

export type GitHubOwnerType = "organisation" | "user";

export interface OrganisationOption {
  login: string;
  name: string | null;
  role: string | null;
  owner_type?: GitHubOwnerType;
}

export interface GitHubConnectionSummary {
  connection_id: string;
  organisation: string | null;
  organisation_name: string | null;
  account_login: string | null;
  membership_verified: boolean;
  last_validated_at: string | null;
  status: string;
  owner_type?: GitHubOwnerType;
}

export interface GitHubStatus {
  connected: boolean;
  connection_status: string;
  organisation: string | null;
  organisation_name: string | null;
  account_login: string | null;
  membership_verified: boolean;
  last_validated_at: string | null;
  message: string | null;
  eligible_organisations?: OrganisationOption[];
  connections?: GitHubConnectionSummary[];
  connection_id?: string | null;
  owner_type?: GitHubOwnerType | null;
}

export interface GitHubConnectionsResponse {
  connected: boolean;
  connection_count: number;
  connections: GitHubConnectionSummary[];
  message: string | null;
}

export interface GitHubConnectRequest {
  personal_access_token: string;
  organisation?: string | null;
}

export interface GitHubValidateRequest {
  personal_access_token?: string | null;
  organisation?: string | null;
  connection_id?: string | null;
}

export interface GitHubValidationResponse {
  valid: boolean;
  organisation: string | null;
  organisation_name: string | null;
  account_login: string | null;
  membership_verified: boolean;
  message: string;
  eligible_organisations?: OrganisationOption[];
  selection_required?: boolean;
  connection_id?: string | null;
  status?: string | null;
  owner_type?: GitHubOwnerType | null;
}

export interface ApiErrorBody {
  code?: string;
  message?: string;
  detail?: string | Array<{ msg?: string; loc?: unknown }>;
}

export interface PaginatedResponse<T> {
  items: T[];
  page: number;
  per_page: number;
  has_next: boolean;
}

export interface RepositorySummary {
  id: number;
  name: string;
  full_name: string;
  owner_login: string;
  description: string | null;
  html_url: string | null;
  private: boolean;
  visibility: string | null;
  default_branch: string | null;
  language: string | null;
  created_at: string | null;
  updated_at: string | null;
  pushed_at: string | null;
  archived: boolean;
  disabled: boolean;
  fork: boolean;
  stargazers_count: number | null;
  forks_count: number | null;
}

export interface CatalogueRepository extends RepositorySummary {
  accessible_via: string[];
  organisations: string[];
}

export interface ConnectionDiscoveryResult {
  connection_id: string;
  organisation: string | null;
  account_login: string | null;
  status: string;
  organisations_discovered: string[];
  repositories_discovered: number;
  pages_fetched: number;
  discovery_complete: boolean;
  truncated: boolean;
  message: string | null;
  warnings: string[];
}

export interface UnifiedRepositoryCatalogue {
  repositories: CatalogueRepository[];
  total_repositories: number;
  connection_results: ConnectionDiscoveryResult[];
  discovery_complete: boolean;
  truncated: boolean;
  warnings: string[];
  message: string | null;
}

export interface RepositoryDetail extends RepositorySummary {
  clone_url: string | null;
  ssh_url: string | null;
  open_issues_count: number | null;
}

export interface BranchSummary {
  name: string;
  protected: boolean;
  commit_sha: string | null;
  commit_url: string | null;
}

export interface CommitSummary {
  sha: string;
  short_sha: string;
  message: string;
  author_name: string | null;
  author_email: string | null;
  author_date: string | null;
  html_url: string | null;
  author_login: string | null;
  author_avatar_url: string | null;
}

export interface PullRequestSummary {
  number: number;
  title: string;
  body: string | null;
  state: string;
  draft: boolean;
  user_login: string | null;
  user_avatar_url: string | null;
  created_at: string | null;
  updated_at: string | null;
  closed_at: string | null;
  merged_at: string | null;
  html_url: string | null;
  base_ref: string | null;
  head_ref: string | null;
  head_sha: string | null;
  base_sha: string | null;
}

export interface PullRequestDetail extends PullRequestSummary {
  merged: boolean | null;
  mergeable: boolean | null;
  comments: number | null;
  review_comments: number | null;
  commits: number | null;
  additions: number | null;
  deletions: number | null;
  changed_files: number | null;
}

export interface ChangedFileSummary {
  filename: string;
  status: string;
  additions: number;
  deletions: number;
  changes: number;
  previous_filename: string | null;
  patch: string | null;
  blob_url: string | null;
  raw_url: string | null;
  contents_url: string | null;
}

export interface ReviewSummary {
  id: number;
  user_login: string | null;
  user_avatar_url: string | null;
  state: string;
  body: string | null;
  submitted_at: string | null;
  commit_id: string | null;
  html_url: string | null;
}
