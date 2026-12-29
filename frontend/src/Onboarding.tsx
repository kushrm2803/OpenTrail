import { useEffect, useState } from 'react'
import { Check, Copy, FileText, ArrowUpRight } from 'lucide-react'
import { githubRepositoryUrl, githubWebUrl, isFixture, request, sourceUrl, type Issue, type Snapshot } from './api'

type Instruction = {text: string, path: string, line: number, kind: string, copy?: boolean, development?: boolean}
type Guide = {
  commit_sha: string
  overview: string
  sources: string[]
  knowledge: {name: string, path: string}[]
  setup: Instruction[]
  testing: Instruction[]
  contributing: Instruction[]
  workflow: Record<'fork' | 'clone' | 'work' | 'submit' | 'review', Instruction[]>
  reading: {path: string, reason: string, line: number}[]
  references: string[]
}

export function CopyCommand({value}: {value: string}) {
  const [status, setStatus] = useState<'Copy' | 'Copied' | 'Select to copy'>('Copy')
  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setStatus('Copied')
    } catch {
      setStatus('Select to copy')
    }
  }

  return <div className="flex min-w-0 items-center gap-3 rounded-md bg-slate-900 p-3 text-slate-50">
    <code className="min-w-0 flex-1 select-all whitespace-pre-wrap break-all text-xs">{value}</code>
    <button onClick={copy} aria-label={`Copy ${value}`} className="flex shrink-0 items-center gap-1 !text-white">
      {status === 'Copied' ? <Check size={14}/> : <Copy size={14}/>}
      <span aria-live="polite" className="text-xs">{status}</span>
    </button>
  </div>
}

function StarterIssues({repo}: {repo: Snapshot}) {
  const [issues, setIssues] = useState<Issue[]>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  async function search() {
    setLoading(true)
    setError('')
    try {
      const data = await request<{issues: Issue[]}>(`repositories/${repo.id}/issues?limit=10&beginner_only=true`)
      setIssues(data.issues.slice(0, 3))
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setLoading(false)
    }
  }
  return <details className="mt-4 text-sm" onToggle={event => {
    if (event.currentTarget.open && !issues && !loading && !error) void search()
  }}>
    <summary className="cursor-pointer font-semibold text-emerald-800">Beginner issues on GitHub</summary>
    {loading && <p role="status">Reading open issues…</p>}
    {error && <p role="alert">{error} <button className="underline" onClick={search}>Retry</button></p>}
    {issues?.length === 0 && <p>No unassigned beginner-labeled issue surfaced in the latest 100 GitHub items.</p>}
    {issues?.map(issue => <a className="mt-2 block break-words text-emerald-900 underline" key={issue.number}
      href={`${githubRepositoryUrl(repo)}/issues/${issue.number}`} target="_blank" rel="noreferrer">
      #{issue.number} {issue.title} <ArrowUpRight size={12}/>
    </a>)}
    <p className="mt-2 text-xs text-slate-500">Check the discussion for availability before starting work.</p>
  </details>
}

export function Onboarding({repo, openFile}: {repo: Snapshot, openFile: (path: string) => void}) {
  const [guide, setGuide] = useState<Guide | null>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const endpoint = `repositories/${repo.id}/onboarding`

  useEffect(() => {
    let active = true
    request<Guide | null>(endpoint).then(data => {
      if (active) setGuide(data)
    }).catch(error => { if (active) setError(error.message) })
    return () => { active = false }
  }, [endpoint])

  async function generate() {
    setBusy(true)
    setError('')
    try {
      setGuide(await request<Guide>(endpoint, 'POST'))
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function reference(path: string, label = path, line?: number) {
    const className = 'break-all text-left text-sm font-semibold text-emerald-800 hover:underline'
    if (repo.files.some(file => file.path === path)) {
      return <button key={path} className={className} title={path} onClick={() => openFile(path)}>{label}</button>
    }
    return <a key={path} href={sourceUrl(repo, repo.commit_sha, path) + (line ? '#L' + line : '')}
      target="_blank" rel="noreferrer" className={className}>{label} <ArrowUpRight size={12}/></a>
  }

  function steps(rows: Instruction[], fallback: string) {
    if (!rows.length) return <p className="mt-1 text-sm text-slate-600">{fallback}</p>
    return <ol className="mt-3 list-decimal space-y-3 pl-5 text-sm marker:font-semibold">
      {rows.map(step => <li key={step.path + step.line} className="pl-1">
        {(step.copy ?? step.kind !== 'contribute') ? <CopyCommand value={step.text}/> : <p>{step.text}</p>}
        <div className="mt-1">{reference(step.path, step.path + ' · L' + step.line, step.line)}</div>
      </li>)}
    </ol>
  }

  if (!guide) return <section className="panel p-6">
    <h2>Repository onboarding</h2>
    <p className="my-3 max-w-2xl text-sm text-slate-600">Get a short guide to {repo.full_name}, its setup, key files and contribution process. The guide is saved locally for this snapshot.</p>
    {guide === undefined && !error ? <p role="status">Looking for a saved guide…</p> :
      <button className="rounded-md bg-emerald-800 px-4 py-2 text-sm font-semibold !text-white" disabled={busy} onClick={generate}>
        {busy ? 'Reading the saved evidence…' : 'Generate guide'}
      </button>}
    {error && <p role="alert" className="mt-3 text-sm text-red-800">{error}</p>}
  </section>

  if (guide.commit_sha !== repo.commit_sha) return <p role="alert">Snapshot changed. Reload this page to view its guide.</p>
  const projectUrl = githubRepositoryUrl(repo)
  const repoName = repo.full_name.split('/').at(-1)
  return <article className="panel min-w-0 divide-y divide-slate-200 px-5 text-sm sm:px-7">
    <section className="py-5">
      <h2>What is this project?</h2>
      <p className="mt-2 max-w-3xl text-base leading-7">{guide.overview || 'The available sources do not establish the project’s purpose. Start with the files below.'}</p>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">{guide.sources.map(path => reference(path))}</div>
    </section>
    <section className="py-5">
      <h3 className="text-base font-semibold">What should I know?</h3>
      {guide.knowledge.length ? <p className="mt-2 leading-6">Languages and tools found in this snapshot</p> :
        <p className="mt-2">No prerequisites could be confirmed.</p>}
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">{guide.knowledge.map(item =>
        <span key={item.name}>{reference(item.path, item.name)}</span>)}</div>
      {!guide.references.length && <p className="mt-2 text-slate-600">No project documentation or dependency file was available.</p>}
    </section>
    <section className="py-5">
      <h3 className="text-base font-semibold">How do I get started?</h3>
      {!isFixture(repo.id) && <>
        <h4 className="mt-3 font-semibold">1. Fork the repository</h4>
        {steps(guide.workflow.fork, 'The selected documentation does not mention forking.')}
        <a href={`${projectUrl}/fork`} target="_blank" rel="noreferrer" className="text-emerald-800 underline">Open the GitHub fork page</a>
        <h4 className="mt-4 font-semibold">2. Clone and open the repository</h4>
        {steps(guide.workflow.clone, 'The selected documentation does not mention how to clone the repository.')}
        {!guide.workflow.clone.length && (repoName && /^[\w.-]+$/.test(repoName)) && <>
          <p className="my-2">For a GitHub fork, replace YOUR-USERNAME with your account name.</p>
          <CopyCommand value={`git clone ${githubWebUrl}/YOUR-USERNAME/${repoName}.git\ncd "${repoName}"`}/>
        </>}
        <h4 className="mt-4 font-semibold">3. Set up the project</h4>
      </>}
      {guide.setup.length > 0 && !guide.setup.some(step => step.development) &&
        <p className="mt-2 text-slate-600">The project docs explain how to install the software. OpenTrail couldn’t find separate setup instructions for contributors.</p>}
      {steps(guide.setup, 'The selected documentation does not mention installation commands.')}
      {(guide.setup.length > 0 || guide.testing.length > 0) &&
        <p className="mt-3 text-xs text-slate-600">Commands are copied from the project. Check the linked context before running them yourself.</p>}
    </section>
    <section className="py-5">
      <h3 className="text-base font-semibold">Where should I start reading?</h3>
      {guide.reading.length < 3 && <p className="mt-2 text-slate-600">Only {guide.reading.length} readable Python file(s) in this selection.</p>}
      <ol className="mt-2 divide-y divide-slate-100">
        {guide.reading.map(item => <li key={item.path} className="flex items-start gap-3 py-2">
          <FileText size={16} className="mt-1 shrink-0 text-slate-500"/>
          <div className="min-w-0">{reference(item.path)}
            <p className="mt-1 break-words text-slate-600">{item.reason}</p>
          </div>
        </li>)}
      </ol>
    </section>
    <section className="py-5">
      <h3 className="text-base font-semibold">How do I contribute?</h3>
      <h4 className="mt-3 font-semibold">1. Make your changes</h4>
      {steps(guide.workflow.work, 'The selected documentation does not mention a contribution branch or editing workflow. A typical GitHub contribution starts with a branch for one change.')}
      {guide.contributing.length > 0 && steps(guide.contributing, '')}
      <h4 className="mt-4 font-semibold">2. Run the project checks</h4>
      {steps(guide.testing, 'The selected documentation does not mention test commands.')}
      {!isFixture(repo.id) && <>
        <h4 className="mt-4 font-semibold">3. Submit the change</h4>
        {steps(guide.workflow.submit, 'The selected documentation does not mention how to submit a pull request. On GitHub, push your branch to your fork and open a pull request to the original repository.')}
        <a href={`${projectUrl}/pulls`} target="_blank" rel="noreferrer" className="text-emerald-800 underline">Open GitHub pull requests</a>
        <h4 className="mt-4 font-semibold">4. Ask for review and respond to feedback</h4>
        {steps(guide.workflow.review, 'The selected documentation does not mention where to request review or post replies. GitHub pull requests have a Conversation tab for discussion.')}
      </>}
      {!isFixture(repo.id) && <StarterIssues repo={repo}/>}
      {!!guide.references.length && <details className="mt-4">
        <summary className="cursor-pointer font-semibold">Documentation and configuration ({guide.references.length})</summary>
        <ul>{guide.references.map(path => <li key={path} className="mt-2">{reference(path)}</li>)}</ul>
      </details>}
    </section>
  </article>
}
