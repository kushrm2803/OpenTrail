import { useEffect, useState, type FormEvent } from 'react'
import { RepositoryQuestion } from './RepositoryQuestion'
import type { RepositoryIdentity } from './api'
import { ArrowUpRight, Bookmark, ChevronDown, CircleDot, Download, History, LoaderCircle, MessageSquare, Scale, Search } from 'lucide-react'
import { githubAvatarUrl, githubRepositoryUrl, request, sourceUrl, type Repository, type Issue, type Snapshot, type Structure, type CodeSection, type CodeContext } from './api'

const relations = {
  outgoing: {calls: 'Calls', imports: 'Imports', inherits: 'Inherits from'},
  incoming: {calls: 'Called by', imports: 'Imported by', inherits: 'Subclass'},
}

function RelatedCode({repo, section}: {repo: RepositoryIdentity, section: CodeSection}) {
  const [context, setContext] = useState<CodeContext>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  async function load() {
    setLoading(true)
    setError('')
    try {
      const params = new URLSearchParams({file_path: section.file_path, line: String(section.start_line)})
      const data = await request<CodeContext>(`repositories/${repo.id}/graph?${params}`)
      if (data.commit_sha !== section.commit_sha) throw new Error('The snapshot changed. Search again.')
      setContext(data)
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setLoading(false)
    }
  }

  return <details className="mt-2 border-l border-slate-200 pl-3" onToggle={event => {
    if (event.currentTarget.open && !context && !loading && !error) void load()
  }}>
    <summary><ChevronDown size={14}/>Related code</summary>
    {loading && <p role="status">Reading the dependency graph…</p>}
    {error && <p role="alert">{error} <button onClick={load}>Retry</button></p>}
    {context && <>
      {context.total_related === 0 && <p>No linked definitions found in this snapshot.</p>}
      {context.total_related > context.related.length &&
        <p>Showing {context.related.length} of {context.total_related} linked definitions.</p>}
      {context.related.map(item => <details className="my-2" key={item.file_path + ':' + item.start_line}>
        <summary className="flex-wrap">
          <ChevronDown size={14}/>{relations[item.direction][item.relation]} {item.symbol || item.file_path}
          {item.confidence === 'inferred' && <span className="text-amber-800">Inferred</span>}
        </summary>
        <pre className="my-2 max-h-56 overflow-auto rounded-md bg-slate-900 p-3 text-xs leading-5 text-slate-100">
          <code>{item.content}</code>
        </pre>
        <a target="_blank" rel="noreferrer" className="break-all"
          href={`${sourceUrl(repo, context.commit_sha, item.file_path)}#L${item.start_line}-L${item.end_line}`}>
          {item.file_path} · L{item.start_line}–{item.end_line} <ArrowUpRight size={14}/>
        </a>
      </details>)}
      {context.unresolved.length > 0 && <details>
        <summary>Unresolved references ({context.unresolved.length})</summary>
        <ul>{context.unresolved.map((item, i) => <li key={i}>
          {item.relation} <code>{item.name}</code> · L{item.line}
        </li>)}</ul>
      </details>}
    </>}
  </details>
}

export function CodeSearch({repo}: {repo: RepositoryIdentity}) {
  const [mode, setMode] = useState('hybrid')
  const [results, setResults] = useState<CodeSection[]>()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const query = String(new FormData(event.currentTarget).get('q')).trim()
    setLoading(true)
    setError('')
    setResults(undefined)
    try {
      const params = new URLSearchParams({q: query, mode})
      const data = await request<{results: CodeSection[]}>(`repositories/${repo.id}/search?${params}`)
      setResults(data.results)
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setLoading(false)
    }
  }

  return <div className="mt-3 [contain:inline-size]">
    <form className="flex flex-wrap gap-2" onSubmit={search}>
      <select aria-label="Search mode" className="rounded-md border border-slate-300 p-2" disabled={loading}
        value={mode} onChange={event => {
          setMode(event.target.value)
          setResults(undefined)
          setError('')
        }}>
        <option value="hybrid">Hybrid</option>
        <option value="keyword">Keyword</option>
        <option value="semantic">Semantic</option>
      </select>
      <input className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2" name="q"
        aria-label="Search Python code" placeholder={mode === 'keyword' ? 'Symbol or keywords' : 'Describe code or enter a symbol'}
        required maxLength={120} disabled={loading}/>
      <button className="flex items-center gap-1 font-semibold text-emerald-800" disabled={loading}>
        <Search size={15}/>{loading ? 'Searching…' : 'Search'}
      </button>
    </form>
    {error && <p role="alert" className="mt-2 text-red-800">{error}</p>}
    {loading && mode !== 'keyword' && <p role="status" className="mt-2">The first search builds the local vector index. Large snapshots can take several minutes.</p>}
    {results?.length === 0 && <p role="status" className="mt-2">No matching Python sections.</p>}
    {results?.map(item => <details key={item.file_path + ':' + item.start_line} className="mt-2">
      <summary className="flex-wrap">
        <ChevronDown size={14}/>{item.symbol || 'Module'}
        <span className="break-all text-xs font-normal">{item.file_path} · L{item.start_line}–{item.end_line}</span>
      </summary>
      <pre className="my-2 max-h-72 overflow-auto rounded-md bg-slate-900 p-3 text-xs leading-5 text-slate-100">
        <code>{item.content}</code>
      </pre>
      <a target="_blank" rel="noreferrer"
        href={`${sourceUrl(repo, item.commit_sha, item.file_path)}#L${item.start_line}-L${item.end_line}`}>
        View on GitHub <ArrowUpRight size={14}/>
      </a>
      <RelatedCode repo={repo} section={item}/>
    </details>)}
  </div>
}

function PythonOutline({file, url}: {file: Structure['files'][number], url: string}) {
  if (file.error) return <p className="text-amber-800">{file.error}</p>
  return <ul className="ml-3 border-l border-slate-200 pl-3">
    {file.symbols.map((symbol, index) => <li key={index} className="my-2">
      <details>
        <summary className="flex-wrap">
          <ChevronDown size={14}/>
          <span className="text-slate-500">{symbol.async && 'async '}{symbol.kind}</span>
          {symbol.name}
          <span className="text-xs font-normal">L{symbol.start_line}–{symbol.end_line}</span>
        </summary>
        <div className="my-2 ml-5 font-sans text-sm leading-6">
          <a href={`${url}#L${symbol.start_line}-L${symbol.end_line}`} target="_blank" rel="noreferrer">
            View on GitHub <ArrowUpRight size={14}/>
          </a>
          {symbol.docstring && <p className="whitespace-pre-wrap">{symbol.docstring}</p>}
          {symbol.bases.length > 0 && <p>Inherits from {symbol.bases.join(', ')}</p>}
          {symbol.imports.map((item, i) => <p key={i}><code>{item.statement}</code> · L{item.start_line}</p>)}
          {symbol.calls.length > 0 && <p>Calls {symbol.calls.map(call =>
            `${call.name} (L${call.start_line})`).join(', ')}</p>}
        </div>
      </details>
    </li>)}
  </ul>
}

function RepositoryImport({repo}: {repo: Repository}) {
  const large = (repo.size_kb ?? 0) > 100_000
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [structure, setStructure] = useState<Structure>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [progress, setProgress] = useState('')

  useEffect(() => {
    if (!busy) return
    let active = true
    const timer = window.setInterval(async () => {
      const status = await request<{stage: string, done?: number, total?: number}>(
        `repositories/${repo.id}/import-progress`,
      ).catch(() => undefined)
      if (active && status?.stage === 'indexing' && status.total) {
        setProgress(`Indexed ${status.done} of ${status.total} Python files`)
      }
    }, 2000)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [busy, repo.id])

  async function startImport() {
    setBusy(true)
    setError('')
    setProgress('')
    try {
      const result = await request<Snapshot>('repositories/import', 'POST', {repository_id: repo.id})
      setSnapshot(result)
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function loadStructure() {
    setError('')
    try {
      setStructure(await request<Structure>(`repositories/${repo.id}/structure`))
    } catch (error) {
      setError((error as Error).message)
    }
  }

  return <div className="border-t border-slate-200 py-3 text-sm">
    {!snapshot && large && <p className="mb-2 text-xs leading-5 text-slate-600">
      Large project · {repo.size_kb?.toLocaleString()} KB on GitHub. Import prioritizes Python and documentation
      within 1,000 files and 20 MiB.
    </p>}
    {snapshot?.limited ? <p className="mb-2 text-sm text-amber-900">
      Partial snapshot · Search and investigations cover selected files only.
    </p> : null}
    {snapshot && <a href={`#repo/${repo.id}`} className="mb-2 inline-flex items-center gap-1 font-semibold text-emerald-800">
      Open explorer <ArrowUpRight size={15}/>
    </a>}
    {snapshot ? <details onToggle={event => {
      if (event.currentTarget.open && !structure) void loadStructure()
    }}>
      <summary className="flex-wrap">
        {snapshot.files.length}{!snapshot.limited && ` of ${snapshot.total_files}`} files selected · {snapshot.branch} · {snapshot.commit_sha.slice(0, 8)}
        <ChevronDown size={15}/>
      </summary>
      {snapshot.chunk_count > 0 ? <>
        <RepositoryQuestion repo={repo} snapshot={snapshot}/>
        <CodeSearch repo={repo}/>
      </> : <p>No searchable Python code in this snapshot.</p>}
      <ul className="mt-2 max-h-96 overflow-auto font-mono text-xs leading-6">
        {structure?.files.map(file => <li key={file.path}>
          <details>
            <summary><ChevronDown size={14}/>{file.path}</summary>
            <PythonOutline file={file} url={sourceUrl(repo, structure.commit_sha, file.path)}/>
          </details>
        </li>)}
        {snapshot.files.filter(file => !/\.pyi?$/i.test(file.path)).map(file => <li key={file.path}>{file.path}</li>)}
      </ul>
    </details> : <button onClick={startImport} disabled={busy} className="flex items-center gap-2 font-semibold text-emerald-800">
      {busy ? <LoaderCircle size={16} className="animate-spin"/> : <Download size={16}/>}
      {busy ? 'Importing snapshot…' : large ? 'Import selected source' : 'Import repository'}
    </button>}
    {busy && progress && <p role="status" className="mt-2 text-slate-600">{progress}</p>}
    {error && <p role="alert" className="mt-2 text-red-800">{error}</p>}
  </div>
}

function IssueList({repository}: {repository: Repository}) {
  const [issues, setIssues] = useState<Issue[]>()
  const [error, setError] = useState('')

  async function load() {
    setError('')
    try {
      const result = await request<{issues: Issue[]}>(`repositories/${repository.id}/issues`)
      setIssues(result.issues)
    } catch (error) {
      setError((error as Error).message)
    }
  }

  return <details className="issues" onToggle={event => {
    if (event.currentTarget.open && !issues && !error) void load()
  }}>
    <summary><CircleDot size={16}/>Suggested issues<ChevronDown size={15}/></summary>
    <div className="issue-list" aria-live="polite">
      {error ? <p>{error} <button onClick={load}>Retry</button></p>
        : !issues ? 'Checking GitHub…' : !issues.length ? 'No open issues found in the latest 100 items.'
        : issues.map(issue => <div key={issue.number} className="issue">
          <a target="_blank" rel="noreferrer" href={`${githubRepositoryUrl(repository)}/issues/${issue.number}`}>
            <span>#{issue.number}</span> {issue.title} <ArrowUpRight size={14}/>
          </a>
          <div className="flex gap-3 items-center flex-wrap mt-2 capitalize">
            <span>{issue.availability}</span>
            {issue.difficulty !== 'unknown' && <span>{issue.difficulty} difficulty</span>}
            {issue.scope !== 'unknown' && <span>{issue.scope} scope</span>}
            <span className="flex items-center gap-1"><MessageSquare size={14}/>{issue.comments}</span>
          </div>
          {issue.reasons.length > 0 && <p>{issue.reasons.join(' · ')}</p>}
        </div>)}
    </div>
  </details>
}

export function RepositoryCard({repo, saved, onSave}: {
  repo: Repository
  saved: boolean
  onSave: () => void
}) {
  const [owner, name] = repo.full_name.split('/')
  const [language, activity, opportunities] = repo.reasons
  return <article className="panel repo">
    <div className="flex items-center gap-3">
      <div className="avatar" aria-hidden="true">
        {owner[0].toUpperCase()}
        <img referrerPolicy="no-referrer" alt="" onError={event => event.currentTarget.hidden = true}
          src={`${githubAvatarUrl}/${encodeURIComponent(owner)}?s=80`}/>
      </div>
      <h3 className="flex-1 min-w-0">
        <a href={githubRepositoryUrl(repo)} target="_blank" rel="noreferrer">
          <span>{owner} / </span>{name} <ArrowUpRight size={15}/>
        </a>
      </h3>
      <span className="match">{repo.score}% match</span>
      <button className="save" aria-label={`${saved ? 'Unsave' : 'Save'} ${repo.full_name}`}
        aria-pressed={saved} title={saved ? 'Remove from saved' : 'Save repository'} onClick={onSave}>
        <Bookmark size={19} fill={saved ? 'currentColor' : 'none'}/>
      </button>
    </div>
    <p className="description line-clamp-2">{repo.description || 'No description provided on GitHub.'}</p>
    <div className="meta flex flex-wrap items-center gap-x-5 gap-y-2">
      <span><i style={{background: colors[language] || '#198772'}}/>{language}</span>
      <span><Scale size={15}/>{repo.license}</span>
      <span><History size={15}/>{activity}</span>
    </div>
    <div className="actions flex items-start justify-between gap-3">
      <IssueList repository={repo}/>
      <details className="explanation">
        <summary>Why this match?<ChevronDown size={15}/></summary>
        <ul>{[opportunities, ...repo.reasons.slice(3)].map(reason => <li key={reason}>{reason}</li>)}</ul>
      </details>
    </div>
    <RepositoryImport repo={repo}/>
  </article>
}

const colors: Record<string, string> = {
  Python: '#3776ab', TypeScript: '#3178c6', JavaScript: '#e6bd15', Java: '#b07219',
  Rust: '#ce5e34', Go: '#00add8', Ruby: '#cc342d', 'C++': '#f34b7d',
}
