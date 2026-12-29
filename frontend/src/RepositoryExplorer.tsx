import { useEffect, useRef, useState } from 'react'
import { ArrowUpRight, ChevronDown, ChevronRight, FileCode2, FileText, Folder, GitBranch, GitCommitHorizontal, Library, Search } from 'lucide-react'
import { githubRepositoryUrl, request, sourceUrl, isFixture, type ImportedRepository, type Snapshot, type Structure } from './api'
import { CodeSearch } from './RepositoryCard'
import { RepositoryQuestion } from './RepositoryQuestion'
import { Architecture } from './Architecture'
import { Onboarding } from './Onboarding'
import { Investigations } from './Investigations'

function LibraryView() {
  const [opening, setOpening] = useState(false)
  async function startExample(combined = false) {
    setOpening(true)
    try {
      const saved = await request<{repository_id: number, run_id: string}>(combined ? 'fixture?combined=true' : 'fixture', 'POST')
      location.hash = `repo/${saved.repository_id}/run/${saved.run_id}`
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setOpening(false)
    }
  }

  const [items, setItems] = useState<ImportedRepository[]>()
  const [error, setError] = useState('')
  useEffect(() => {
    request<{repositories: ImportedRepository[]}>('repositories')
      .then(result => setItems(result.repositories))
      .catch(error => setError(error.message))
  }, [])

  return <main className="wrap py-8">
    <h1>Repository explorer</h1>
    <p className="my-4 text-slate-600">These are repositories imported on this computer. Saved contains your bookmarks. Imported copies stay here after you close the browser.</p>
    <div className="mb-4 flex flex-wrap gap-4 text-sm font-semibold text-emerald-800">
      <button disabled={opening} onClick={() => startExample()}>Start local validation exercise</button>
      <button disabled={opening} onClick={() => startExample(true)}>Try a two-file validation exercise</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {!items && !error && <p role="status">Loading snapshots…</p>}
    {items && !items.some(repo => !isFixture(repo.id)) && <div className="panel p-6">
      <p>Import a repository from Discover to browse its code here.</p>
      <a className="mt-3 inline-block font-semibold text-emerald-800" href="#discover">Discover repositories →</a>
    </div>}
    <div className="grid gap-3">
      {items?.filter(repo => !isFixture(repo.id)).map(repo => <a className="panel flex items-center gap-4 p-5 hover:border-emerald-600"
        key={repo.id} href={`#repo/${repo.id}`}>
        <Library className="shrink-0 text-emerald-800"/>
        <div className="min-w-0 flex-1 break-all">
          <h2>{repo.full_name}</h2>
          {repo.limited ? <span className="text-xs font-semibold text-amber-800">Partial snapshot</span> : null}
          <p className="mt-1 text-sm text-slate-600">{repo.branch} · {repo.commit_sha.slice(0, 8)} · {repo.selected_files} files · Imported {new Date(repo.imported_at).toLocaleDateString()}</p>
        </div>
        <ChevronRight size={18}/>
      </a>)}
    </div>
    {items?.filter(item => isFixture(item.id)).map(item =>
      <a key={item.id} href={`#repo/${item.id}`} className="mt-5 block text-sm font-medium text-emerald-800 underline">
        Open saved exercise · {item.full_name.split('/')[1]}
      </a>)}
  </main>
}

function FileTree({paths, active, choose, prefix = '', filtering}: {
  paths: string[], active: string, choose: (path: string) => void, prefix?: string, filtering: boolean
}) {
  const folders = new Map<string, string[]>()
  const files: string[] = []
  for (const path of paths) {
    const [name, ...rest] = path.split('/')
    if (!rest.length) files.push(name)
    else {
      if (!folders.has(name)) folders.set(name, [])
      folders.get(name)!.push(rest.join('/'))
    }
  }
  return <ul>
    {[...folders].map(([name, children]) => {
      const folder = prefix + name + '/'
      return <li key={folder}>
        <details open={filtering || active.startsWith(folder)}>
          <summary><ChevronDown size={13}/><Folder size={15}/>{name}</summary>
          <FileTree paths={children} prefix={folder} active={active} choose={choose} filtering={filtering}/>
        </details>
      </li>
    })}
    {files.map(name => <li key={name}>
      <button aria-pressed={prefix + name === active} onClick={() => choose(prefix + name)}>
        {/\.pyi?$/i.test(name) ? <FileCode2 size={15}/> : <FileText size={15}/>}{name}
      </button>
    </li>)}
  </ul>
}

function SourceView({repo, path, outline}: {repo: Snapshot, path: string, outline?: Structure['files'][number]}) {
  const [content, setContent] = useState<string>()
  const [error, setError] = useState('')
  const [line, setLine] = useState(0)
  const preview = useRef<HTMLPreElement>(null)
  useEffect(() => {
    let active = true
    const params = new URLSearchParams({file_path: path, commit_sha: repo.commit_sha})
    request<{content: string}>(`repositories/${repo.id}/source?${params}`)
      .then(data => { if (active) setContent(data.content) })
      .catch(error => { if (active) setError(error.message) })
    return () => { active = false }
  }, [repo, path])

  const lines = content?.replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n')
  const definitions = outline?.symbols.filter(item => item.kind !== 'module') ?? []

  return <section className="panel min-w-0 overflow-hidden">
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 p-4">
      <h2 className="break-all font-mono text-sm">{path}</h2>
      <a className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-800" target="_blank" rel="noreferrer"
        href={sourceUrl(repo, repo.commit_sha, path) + (line ? '#L' + line : '')}>
        View on GitHub <ArrowUpRight size={14}/>
      </a>
    </div>
    {error && <p role="alert" className="p-4 text-red-800">{error}</p>}
    {outline?.error && <p className="p-3 text-amber-800">{outline.error}</p>}
    {content === undefined && !error && <p className="p-4" role="status">Reading source…</p>}
    {lines && <>
      <div className="flex items-center justify-between gap-2 bg-slate-50 px-4 py-2 text-xs text-slate-600">
        <span>{lines.length} lines</span>
        {definitions.length > 0 && <select aria-label="Jump to symbol" className="max-w-[72%] rounded-md border border-slate-300 bg-white p-2"
          value={line} onChange={event => {
            const next = Number(event.target.value)
            setLine(next)
            preview.current?.scrollTo({top: Math.max(0, (next - 3) * 20), left: 0})
          }}>
          <option value={0}>Jump to symbol</option>
          {definitions.map(item => <option key={item.start_line} value={item.start_line}>
            {item.name} · L{item.start_line}
          </option>)}
        </select>}
      </div>
      <pre ref={preview} aria-label="File contents" tabIndex={0} className="max-h-[65vh] overflow-auto py-3 text-xs leading-5">
        <code className="block w-max min-w-full">{lines.map((text, index) =>
          <span key={index} className="flex min-h-5">
            <span aria-hidden="true" className="sticky left-0 w-14 shrink-0 select-none border-r border-slate-200 bg-white px-3 text-right text-slate-400">
              {index + 1}
            </span>
            <span className={line === index + 1 ? 'grow bg-emerald-100 px-3' : 'px-3'}>{text}</span>
          </span>)}</code>
      </pre>
    </>}
  </section>
}

function FileBrowser({repo, structure, selected, choose}: {
  repo: Snapshot, structure: Structure, selected: string, choose: (path: string) => void
}) {
  const [filter, setFilter] = useState('')
  const visible = repo.files.map(file => file.path).filter(path => path.toLowerCase().includes(filter.toLowerCase()))
  return <div className="file-layout grid items-start gap-4">
    <aside className="panel min-w-0 p-4">
      <label className="flex items-center gap-2 rounded-md border border-slate-300 px-2 py-2">
        <Search size={15}/>
        <input className="min-w-0 flex-1" type="search" aria-label="Filter files" placeholder="Filter files"
          value={filter} onChange={event => setFilter(event.target.value)}/>
      </label>
      <div className="file-tree mt-3 max-h-[60vh] overflow-auto">
        {visible.length ? <FileTree paths={visible} active={selected} choose={choose} filtering={!!filter}/>
          : <p role="status">No matching files.</p>}
      </div>
    </aside>
    <SourceView key={selected} repo={repo} path={selected} outline={structure.files.find(file => file.path === selected)}/>
  </div>
}

function SnapshotPage({id, runId}: {id: number, runId?: string}) {
  const [repo, setRepo] = useState<Snapshot>()
  const [structure, setStructure] = useState<Structure>()
  const [path, setPath] = useState('')
  const [tab, setTab] = useState(runId ? 'Investigations' : 'Files')
  const [error, setError] = useState('')
  useEffect(() => {
    const base = 'repositories/' + id
    Promise.all([request<Snapshot>(base), request<Structure>(base + '/structure')])
      .then(([snapshot, outline]) => {
        if (snapshot.commit_sha !== outline.commit_sha) throw new Error('Snapshot changed. Reload this page.')
        const entry = snapshot.files.find(file => /(^|\/)readme\.md$/i.test(file.path)) ?? snapshot.files[0]
        setPath(entry.path)
        setRepo(snapshot)
        setStructure(outline)
      }).catch(error => setError(error.message))
  }, [id])

  return <main className="wrap pb-16 pt-7">
    <a className="text-sm font-semibold text-emerald-800" href="#explorer">← All snapshots</a>
    {error ? <p role="alert" className="panel mt-4 p-6">{error}</p> : repo && structure ? <>
      <h1 className="mt-4 break-all text-3xl">{repo.full_name}</h1>
      <p className="meta mt-3 flex flex-wrap items-center gap-4">
        <span><GitBranch size={15}/>{repo.branch}</span>
        {isFixture(repo.id) ? <span>Local exercise</span> : <a href={`${githubRepositoryUrl(repo)}/commit/${repo.commit_sha}`} target="_blank" rel="noreferrer">
          <GitCommitHorizontal size={16}/> {repo.commit_sha.slice(0, 8)}
        </a>}
        <span>{repo.files.length}{!repo.limited && ` of ${repo.total_files}`} files selected</span>
        <span>{repo.chunk_count} Python sections</span>
      </p>
      {repo.limited ? <p className="mt-3 text-sm text-amber-900">
        Partial snapshot · Search, answers and investigations cover the selected files only.
      </p> : null}
      <div className="my-5 flex flex-wrap gap-x-5 gap-y-0 border-b border-slate-200 text-sm font-semibold">
        {['Files', 'Onboarding', 'Architecture', 'Ask & search', 'Investigations'].map(name => <button key={name}
          className="border-b-2 border-transparent py-3 aria-pressed:border-emerald-700 aria-pressed:text-emerald-800"
          aria-pressed={tab === name} onClick={() => setTab(name)}>{name}</button>)}
      </div>
      {tab === 'Files' && <FileBrowser repo={repo} structure={structure} selected={path} choose={setPath}/>}
      {tab === 'Onboarding' && <Onboarding key={repo.commit_sha} repo={repo} openFile={name => {
        setPath(name)
        setTab('Files')
      }}/>}
      {tab === 'Investigations' && <Investigations repo={repo} runId={runId}/>}
      {tab === 'Architecture' && <Architecture repo={repo} structure={structure} openFile={path => {
        setPath(path)
        setTab('Files')
      }}/>}
      {repo.chunk_count > 0 ? <section className="panel p-5 [contain:inline-size]" hidden={tab !== 'Ask & search'}>
        <RepositoryQuestion repo={repo} snapshot={repo}/>
        <CodeSearch repo={repo}/>
      </section> : tab === 'Ask & search' && <p>No searchable Python sections found.</p>}
    </> : <p className="mt-4" role="status">Opening saved snapshot…</p>}
  </main>
}

export function RepositoryExplorer({route}: {route: string}) {
  if (route === '#explorer') return <LibraryView/>
  const [value, , runId] = route.slice('#repo/'.length).split('/')
  const id = Number(value)
  return Number.isSafeInteger(id) && id > 0 ? <SnapshotPage key={id} id={id} runId={runId}/> : <p role="alert">Invalid snapshot ID.</p>
}
