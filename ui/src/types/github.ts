/** TypeScript contracts for Module 1 GitHub integration APIs. */

export interface OrganisationOption {
  login: string;
  name: string | null;
  role: string | null;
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
}

export interface GitHubConnectRequest {
  personal_access_token: string;
  organisation?: string | null;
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
