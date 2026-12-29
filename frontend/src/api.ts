export type Preferences = {
  language: string
  technology: string | null
  interests: string[]
  experience: string
  complexity: string | null
  contribution: string | null
  limit: number
}

export type RepositoryIdentity = {id: number, full_name: string}

declare const __GITHUB_WEB_URL__: string
declare const __GITHUB_AVATAR_URL__: string
export const githubWebUrl = __GITHUB_WEB_URL__
export const githubAvatarUrl = __GITHUB_AVATAR_URL__

export function githubRepositoryUrl(repo: RepositoryIdentity) {
  return `${githubWebUrl}/${repo.full_name}`
}

const fixtureId = 9_000_000_000_000_000
export const isFixture = (id: number) => id === fixtureId || id === fixtureId + 1

export type Repository = {
  size_kb?: number
  id: number
  full_name: string
  description: string
  score: number
  license: string
  reasons: string[]
  points: Record<string, number>
  possible_points: number
}

export type Issue = {
  number: number
  title: string
  description: string
  comments: number
  difficulty: string
  scope: string
  availability: string
  reasons: string[]
}

export type ImportedRepository = RepositoryIdentity & {
  limited?: number
  imported_at: string
  branch: string
  commit_sha: string
  total_files: number
  selected_files: number
}

export type Snapshot = RepositoryIdentity & {
  limited?: number
  chunk_count: number
  branch: string
  commit_sha: string
  total_files: number
  files: {path: string, bytes: number}[]
}

export type PythonSymbol = {
  name: string
  kind: 'module' | 'class' | 'function' | 'method'
  start_line: number
  end_line: number
  async?: boolean
  docstring: string | null
  bases: string[]
  imports: {statement: string, start_line: number, end_line: number}[]
  calls: {name: string, start_line: number, end_line: number}[]
}

export type Structure = {
  commit_sha: string
  files: {path: string, error: string | null, symbols: PythonSymbol[]}[]
}

export type CodeSection = {
  file_path: string
  commit_sha: string
  symbol: string
  symbol_type: string
  start_line: number
  end_line: number
  content: string
  dependencies: string[]
}

export type CodeContext = {
  commit_sha: string
  total_related: number
  unresolved: {name: string, line: number, relation: string}[]
  related: (Pick<CodeSection, 'symbol' | 'file_path' | 'start_line' | 'end_line' | 'content'> & {
    relation: 'imports' | 'calls' | 'inherits'
    direction: 'incoming' | 'outgoing'
    confidence: 'static' | 'inferred'
    line: number
  })[]
}

export type RepositoryAnswer = {
  commit_sha: string
  answer: string
  sources: (Pick<CodeSection, 'file_path' | 'start_line' | 'end_line' | 'content' | 'symbol'> & {id: number})[]
}

export function sourceUrl(repo: RepositoryIdentity, commit: string, path: string) {
  if (isFixture(repo.id)) {
    return `/api/repositories/${repo.id}/source?file_path=${encodeURIComponent(path)}&commit_sha=${commit}`
  }
  const encoded = path.split('/').map(encodeURIComponent).join('/')

  return `${githubRepositoryUrl(repo)}/blob/${commit}/${encoded}`
}

type Payload = Preferences | {repository_id: number, question?: string} |
  {repository_id: number, issue: string} | {checkpoint_id: string, tests?: string[], replacement?: string, file_path?: string, query?: string, question?: string, decision?: 'approved' | 'rejected', clarification?: string}

export async function request<T>(path: string, method = 'GET', body?: Payload): Promise<T> {
  const buildsEmbeddings = path === 'chat' ||
    (path.includes('/search?') && /[?&]mode=(semantic|hybrid)(?:&|$)/.test(path))
  const slow = path.endsWith('/onboarding') || path.endsWith('/resume') || path.endsWith('/plan') || path.endsWith('/review')
  const response = await fetch('/api/' + path, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body && JSON.stringify(body),
    signal: buildsEmbeddings ? undefined : AbortSignal.timeout(
      path.endsWith('/investigate') ? 650000 : path.startsWith('runs/') ? 300000 : slow ? 180000 : path === 'repositories/import' ? 240000 : 20000,
    ),
  }).catch(error => {
    if (error.name === 'TimeoutError') throw new Error('The request timed out. Try again after local indexing finishes.')
    throw new Error('Could not reach OpenTrail. Check the backend and try again.')
  })
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    if (Array.isArray(data?.detail)) {
      const error = data.detail[0]
      throw new Error(error.loc.slice(1).join(' ') + ' — ' + error.msg)
    }
    throw new Error(data?.detail || 'OpenTrail could not complete the request. Check the backend and retry.')
  }
  return data
}
