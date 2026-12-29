import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowUpRight, History, LoaderCircle, Plus } from 'lucide-react'
import { githubRepositoryUrl, request, sourceUrl, isFixture, type Issue, type Snapshot } from './api'
import { CopyCommand } from './Onboarding'

type CheckResult = {name: string, passed: boolean, detail: string}
type SavedRun = {run_id: string, issue: string, commit_sha: string}
type Run = SavedRun & {
  repository_id: number
  partial_snapshot?: boolean
  issue_number?: number
  controlled: boolean
  repairs?: number
  patch?: {
    changes: {file_path: string, start_line: number, after: string, diff: string, additions: number, deletions: number}[]
    filename: string
    verification: string
    files_modified: number
    additions: number
    deletions: number
    workspace?: {path: string}
    checks?: {name: string, purpose: string}[]
    validation?: {baseline: CheckResult[], results: CheckResult[], passed: boolean}
    diff: string
    decision: 'pending' | 'approved' | 'rejected'
    test?: {file_path: string, start_line: number}
  }
  diagnosis?: {kind: 'probable_cause' | 'behavior' | 'unknown', explanation: string, check: string, sources: number[]}
  messages?: {question: string, answer: string, sources: number[]}[]
  action?: string
  plan?: {query: string, check: string, file_path: string, start_line: number, end_line: number}[]
  clarification?: string
  matched_queries?: string[]
  review?: {
    sufficient: boolean
    observation: string
    missing: string
    sources: number[]
    sections: {id: number, kind: string, symbol: string, file_path: string, start_line: number, end_line: number}[]
  }
  checkpoint_id: string
  status: 'awaiting_query' | 'interrupted' | 'evidence_ready' | 'no_matches' | 'supported' | 'needs_clarification' | 'reported' | 'awaiting_approval'
  max_searches: number
  searches: string[]
  query?: string
  error?: string
  evidence: {file_path: string, symbol: string, start_line: number, end_line: number}[]
}

function issueInline(text: string) {
  return text.split(/(\x60[^\x60]+\x60|\*\*[^*]+\*\*)/g).map((part, index) => {
    if (index % 2 === 0) return part
    if (part.startsWith('**')) return <strong key={index}>{part.slice(2, -2)}</strong>
    return <code key={index} className="rounded bg-slate-100 px-1">{part.slice(1, -1)}</code>
  })
}

function IssueDescription({body}: {body: string}) {
  return <div className="my-3 space-y-2 break-words text-sm">
    {body.split(/^[ \t]*\x60\x60\x60[^\n]*$/m).map((block, index) => index % 2 === 1
      ? <pre key={index} className="overflow-auto rounded bg-slate-100 p-3"><code>{block.replace(/^\n|\n$/g, '')}</code></pre>
      : <div key={index} className="space-y-2">{block.split('\n').map((line, row) => {
        if (!line.trim()) return null
        const heading = line.match(/^#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$/)
        return heading ? <h3 key={row} className="font-semibold">{issueInline(heading[1])}</h3>
          : <p key={row}>{issueInline(line)}</p>
      })}</div>)}
  </div>
}

function PatchInstructions({filename, files, repo}: {filename: string, files: string[], repo: Snapshot}) {
  const [commands, setCommands] = useState<string[]>()
  const branch = filename.slice(0, -4)
  return <details className="min-w-0" onToggle={event => {
    if (event.currentTarget.open && commands === undefined && !isFixture(repo.id)) {
      void request<{testing: {text: string}[]}>(`repositories/${repo.id}/onboarding/checks`)
        .then(guide => setCommands(guide.testing.map(test => test.text)))
        .catch(() => setCommands([]))
    }
  }}>
    <summary className="cursor-pointer font-semibold">{isFixture(repo.id) ? 'Apply this patch to a local fixture copy' : 'Apply this patch and open a pull request'}</summary>
    <p className="my-2">This Git-compatible .diff contains every proposed change. {isFixture(repo.id)
      ? 'Save it in a clean local Git copy of the original exercise files and run the commands there.'
      : <>Save it at the root of your local clone of <strong>{repo.full_name}</strong> and run these commands there.
        Start with a clean working tree at the base commit shown above.</>}</p>
    <ol className="list-decimal space-y-3 pl-5">
      <li>Check your working tree and create a contribution branch.
        <CopyCommand value={`git status --short\ngit switch -c ${branch}`}/></li>
      <li>Check that the patch fits. Continue when the check succeeds.
        <CopyCommand value={`git apply --check -- "${filename}"`}/></li>
      <li>Apply the patch and review all changes.
        <CopyCommand value={`git apply -- "${filename}"\ngit diff --stat\ngit diff`}/></li>
      <li>Check the diff and run the project’s documented tests.
        <CopyCommand value="git diff --check"/>
        {commands?.map(command => <CopyCommand key={command} value={command}/>)}
        {!commands?.length && <p>See the project’s contribution guide for the test command.</p>}
      </li>
      {!isFixture(repo.id) && <li>Commit the reviewed files, check that origin points to your fork, then push your branch.
        <CopyCommand value={`git add -- ${files.map(file => `"${file}"`).join(' ')}\ngit commit -m "Apply reviewed fix"\ngit remote -v`}/>
        <CopyCommand value={`git push -u origin ${branch}`}/>
        <p className="mt-2">Open a pull request from your branch to <strong>{repo.full_name}</strong> on GitHub.
          Explain the fix, link the issue and list the tests you ran. Reply to feedback in the pull request.</p>
        <p className="mt-2">If you use the GitHub CLI, you can open the pull request from your terminal.</p>
        <CopyCommand value={`gh pr create --repo "${repo.full_name}" --fill`}/>
      </li>}
    </ol>
  </details>
}

export function Investigations({repo, runId}: {repo: Snapshot, runId?: string}) {
  const [selected, setSelected] = useState<string[]>([])
  const [issues, setIssues] = useState<Issue[]>()
  const [events, setEvents] = useState<string[]>([])
  const [history, setHistory] = useState<SavedRun[]>([])
  const [run, setRun] = useState<Run>()
  const [busy, setBusy] = useState(false)
  const [planning, setPlanning] = useState(false)
  const focus = useRef<HTMLInputElement>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    request<{runs: SavedRun[]}>(`repositories/${repo.id}/runs`)
      .then(data => setHistory(data.runs)).catch(error => setError(error.message))
  }, [repo.id])

  useEffect(() => {
    setEvents([])
    if (!run) return
    const stream = new EventSource(`/api/runs/${run.run_id}/events?once=${!busy}`)
    let lastId = 0
    stream.onmessage = event => {
      if (Number(event.lastEventId) <= lastId) return
      lastId = Number(event.lastEventId)
      setEvents(items => [...items, JSON.parse(event.data)].slice(-8))
    }
    if (!busy) stream.onerror = () => stream.close()
    return () => stream.close()
  }, [run?.run_id, busy])

  useEffect(() => {
    if (!runId) return
    let current = true
    request<Run>('runs/' + runId).then(saved => {
      if (current && saved.repository_id === repo.id) {
        setRun(saved)
        const remaining = saved.patch?.checks?.find(test => !saved.patch?.validation?.results.some(row => row.name === test.name))
        setSelected(remaining ? [remaining.name] : [])
      }
    }).catch(error => { if (current) setError(error.message) })
    return () => { current = false }
  }, [repo.id, runId])

  async function load(operation: () => Promise<Run>) {
    setBusy(true)
    setError('')
    try {
      const saved = await operation()
      setRun(saved)
      const completed = saved.patch?.validation?.results.map(item => item.name) ?? []
      const next = saved.patch?.checks?.find(item => !completed.includes(item.name))
      setSelected(next ? [next.name] : [])
      setHistory(items => items.some(item => item.run_id === saved.run_id) ? items : [saved, ...items].slice(0, 20))
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function plan(saved: Run) {
    setPlanning(true)
    await load(() => request<Run>(`runs/${saved.run_id}/plan`, 'POST', {checkpoint_id: saved.checkpoint_id}))
    setPlanning(false)
  }

  function advance(saved: Run, step: string, question?: string) {
    return load(() => request<Run>(`runs/${saved.run_id}/${step}`, 'POST', {checkpoint_id: saved.checkpoint_id, question}))
  }

  function decide(saved: Run, decision: 'approved' | 'rejected') {
    return load(() => request<Run>(`runs/${saved.run_id}/approve`, 'POST', {checkpoint_id: saved.checkpoint_id, decision}))
  }

  function openIssue(number: number) {
    return load(() => request<Run>(`repositories/${repo.id}/issues/${number}/investigations`, 'POST'))
  }

  async function suggestIssues() {
    setBusy(true)
    setError('')
    try {
      const data = await request<{issues: Issue[]}>(`repositories/${repo.id}/issues`)
      setIssues(data.issues)
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const input = String(fields.get('input') ?? run?.query ?? '').trim()
    const clarification = String(fields.get('clarification') ?? '').trim()
    if (run) {
      void load(() => request<Run>(`runs/${run.run_id}/resume`, 'POST', {query: input, clarification, checkpoint_id: run.checkpoint_id}))
    } else {
      void load(() => request<Run>('investigations', 'POST', {repository_id: repo.id, issue: input}))
    }
  }

  function citations(ids: number[]) {
    return run?.review?.sections.filter(ref => ids.includes(ref.id)).map(ref =>
      <a key={ref.id} target="_blank" rel="noreferrer" className="mr-2 text-sm font-semibold text-emerald-800 underline"
        href={`${sourceUrl(repo, run.commit_sha, ref.file_path)}#L${ref.start_line}-L${ref.end_line}`}>
        [{ref.id}] {ref.symbol || ref.file_path} L{ref.start_line}–{ref.end_line}
      </a>)
  }

  const patch = run?.patch
  const validation = patch?.validation
  const ready = run?.status === 'evidence_ready'
  const canRefine = ready && Boolean(run.error) && run.searches.length < run.max_searches
  const finished = run?.status === 'awaiting_approval' || run?.status === 'reported' || run?.status === 'supported' || run?.status === 'needs_clarification'
  const exhausted = run?.status === 'no_matches'
  const interrupted = run?.status === 'interrupted'
  const changed = run && run.commit_sha !== repo.commit_sha
  const [issueTitle, ...issueBody] = run?.issue_number ? run.issue.split(/\r?\n/) : []

  return <div className="grid items-start gap-5 md:grid-cols-[minmax(0,1fr)_16rem]">
    <section className="panel min-w-0 p-5">
      <h2 className="whitespace-pre-line break-words">{issueTitle ? issueInline(issueTitle) : run?.issue ?? 'Start an investigation'}</h2>
      {issueBody.some(line => line.trim()) && <IssueDescription body={issueBody.join('\n')}/>}
      {!run && !isFixture(repo.id) && <div className="my-4">
        <button disabled={busy} className="text-sm font-semibold text-emerald-800" onClick={suggestIssues}>Browse GitHub issues</button>
        <form className="my-3 flex flex-wrap items-center gap-2" onSubmit={event => {
          event.preventDefault()
          void openIssue(Number(new FormData(event.currentTarget).get('number')))
        }}>
          <input name="number" type="number" aria-label="GitHub issue number" min={1} max={2147483647} required
            placeholder="Issue number" disabled={busy} className="w-36 rounded-md border border-slate-300 p-2 text-sm"/>
          <button disabled={busy} className="text-sm font-semibold text-emerald-800">Open issue</button>
        </form>
        {issues?.length === 0 && <p>No suggested issues found.</p>}
        {issues?.map(item => <button key={item.number} disabled={busy}
          className="mt-2 block w-full break-words rounded-md border border-slate-200 p-3 text-left text-sm hover:bg-emerald-50"
          onClick={() => openIssue(item.number)}>
          <strong>#{item.number}</strong> {item.title}
        </button>)}
      </div>}
      {run?.issue_number && <a className="text-sm text-emerald-800 underline" target="_blank" rel="noreferrer"
        href={`${githubRepositoryUrl(repo)}/issues/${run.issue_number}`}>Open GitHub issue #{run.issue_number}</a>}
      {run && <p className="my-2 text-sm text-slate-600">Saved locally · {run.commit_sha.slice(0, 8)} · {run.searches.length} of {run.max_searches} searches</p>}
      {run?.searches.map((term, index) => <p key={index} className="my-2 break-words text-sm">
        <code>{term}</code> · {(run.matched_queries?.includes(term) ?? (ready && index === run.searches.length - 1)) ? 'Matches found' : 'No matches'}
      </p>)}
      {error && <p role="alert" className="my-2 text-red-800">{error}</p>}
      {run?.error && <p role="alert" className="my-2 text-red-800">{run.error}</p>}
      {run?.plan && <section className="mt-4 rounded-lg border border-emerald-200 bg-emerald-50 p-4">
        <h3 className="font-semibold">Investigation plan</h3>
        <p className="mt-1 text-xs text-slate-600">Local model suggestions · Source locations checked against the saved commit</p>
        <ol className="mt-3 grid gap-3">
          {run.plan.map((step, index) => <li key={step.query}>
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span className="min-w-0 break-all">{index + 1}. Check {step.check} in <code>{step.query}</code></span>
              {run.searches.includes(step.query) ? <span className="text-xs">Searched</span>
                : (!ready || canRefine) && !exhausted && !finished && !changed && !interrupted && <button type="button" disabled={busy}
                  className="text-xs font-semibold text-emerald-900 underline" onClick={() => {
                    if (!focus.current) return
                    focus.current.value = step.query
                    focus.current.focus()
                  }}>Use query</button>}
            </div>
            <a className="break-all text-xs text-emerald-800" target="_blank" rel="noreferrer"
              href={`${sourceUrl(repo, run.commit_sha, step.file_path)}#L${step.start_line}-L${step.end_line}`}>
              {step.file_path} · L{step.start_line}–{step.end_line} <ArrowUpRight size={13}/>
            </a>
          </li>)}
        </ol>
      </section>}
      {run?.status === 'awaiting_query' && !changed && run.searches.length === 0 &&
        <button disabled={busy} onClick={() => advance(run, 'investigate')}
          className="my-3 rounded-md bg-emerald-800 px-4 py-2 text-sm font-semibold !text-white">Investigate automatically</button>}
      {run && !run.plan && !changed && run.status === 'awaiting_query' &&
        <div className="my-4 border-y border-slate-200 py-4">
          <button type="button" onClick={() => plan(run)} disabled={busy}
            className="inline-flex items-center gap-2 font-semibold text-emerald-800">
            {planning && <LoaderCircle size={16} className="animate-spin"/>}
            {planning ? 'Planning locally…' : 'Generate plan'}
          </button>
          <p className="mt-1 text-xs text-slate-600">Use the issue description to suggest Python definitions to inspect, or enter your own query below.</p>
        </div>}
      {run?.clarification && <p className="my-3 break-words text-sm">Additional context: {run.clarification}</p>}
      {(run?.status === 'supported' || (run?.status === 'reported' && !run.patch)) && !changed && <button disabled={busy} onClick={() => advance(run, 'report')}
        className="my-3 rounded-md bg-emerald-800 px-4 py-2 text-sm font-semibold !text-white">{run.diagnosis ? 'Reassess evidence' : 'Generate report'}</button>}
      {run?.diagnosis && <section className="my-4 min-w-0 break-words rounded-lg bg-slate-50 p-4">
        <h3 className="font-semibold">Investigation report</h3>
        {(run.partial_snapshot ?? (!changed && Boolean(repo.limited))) &&
          <p className="mt-2 text-sm text-amber-900">Partial snapshot. This investigation covers the selected files only.</p>}
        <h4 className="mt-3 text-sm font-semibold text-emerald-900">
          {{probable_cause: 'Probable cause', behavior: 'Observed behavior', unknown: 'Cause unresolved'}[run.diagnosis.kind]}
        </h4>
        <p>{run.diagnosis.explanation || 'The saved code does not establish a cause.'} {citations(run.diagnosis.sources)}</p>
        {run.diagnosis.check && <><h4 className="mt-3 text-sm font-semibold">Suggested check</h4><p>{run.diagnosis.check}</p></>}
        {run.patch && <div className="mt-4 border-t border-slate-200 pt-3">
          <h4 className="font-semibold">Proposed patch</h4>
          <p className="my-2 text-sm">{run.patch.files_modified} modified {run.patch.files_modified === 1 ? 'file' : 'files'} ·
            {' '}+{run.patch.additions} additions · −{run.patch.deletions} deletions</p>
          {run.patch.test && <a className="text-sm font-semibold text-emerald-800 underline" target="_blank" rel="noreferrer"
            href={`${sourceUrl(repo, run.commit_sha, run.patch.test.file_path)}#L${run.patch.test.start_line}`}>
            Related test · {run.patch.test.file_path} L{run.patch.test.start_line}
          </a>}
          {run.patch.changes.map(change => <section key={change.file_path} className="my-3 min-w-0 border-t border-slate-200 pt-3">
            <h5 className="break-all font-mono text-sm">{change.file_path} · +{change.additions} −{change.deletions}</h5>
            <pre aria-label={`Diff for ${change.file_path}`} className="my-2 max-h-96 overflow-auto rounded-md bg-slate-950 p-3 text-xs leading-5 text-slate-200">
              {change.diff.split('\n').map((line, index) => <span key={index}
                className={line.startsWith('+') ? 'text-emerald-300' : line.startsWith('-') ? 'text-rose-300' : 'text-slate-200'}>
                {line}{'\n'}
              </span>)}
            </pre>
            {run.status === 'awaiting_approval' && !changed && <details className="mb-3 text-sm">
              <summary className="cursor-pointer font-semibold">Revise this file</summary>
              <form key={run.checkpoint_id} onSubmit={event => {
                event.preventDefault()
                const replacement = String(new FormData(event.currentTarget).get('replacement'))
                void load(() => request<Run>(`runs/${run.run_id}/revise`, 'POST', {
                  checkpoint_id: run.checkpoint_id, replacement, file_path: change.file_path,
                }))
              }}>
                <textarea className="my-2 w-full rounded-md border border-slate-300 p-2 font-mono" rows={4}
                  name="replacement" aria-label={`Replacement code for ${change.file_path}`} defaultValue={change.after} maxLength={1200} required/>
                <button disabled={busy} className="font-semibold text-emerald-800">Update diff for review</button>
              </form>
            </details>}
          </section>)}
          {run.status === 'awaiting_approval' && !changed ? <>
            <p className="text-sm">Approval covers every file in this draft. Applying the patch and running checks each require your action.</p>
            <div className="mt-3 flex flex-wrap gap-3">
              <button disabled={busy} onClick={() => decide(run, 'approved')}
                className="rounded-md bg-emerald-800 px-4 py-2 text-sm font-semibold !text-white">Approve complete patch</button>
              <button disabled={busy} onClick={() => decide(run, 'rejected')}
                className="rounded-md border border-slate-300 px-4 py-2 text-sm font-semibold">Reject diff</button>
            </div>
          </> : <p className="text-sm font-semibold">Review decision · {run.patch.decision}</p>}
          <div className="mt-4 grid gap-3 break-words text-sm">
            {run.patch.decision === 'approved' && !changed && !run.patch.workspace &&
              <button disabled={busy} className="w-fit rounded-md border border-emerald-800 px-3 py-2 font-semibold"
                onClick={() => advance(run, 'apply')}>Apply to separate copy</button>}
            {run.patch.workspace && <p>Saved copy · <code className="break-all">{run.patch.workspace.path}</code></p>}
            {!run.controlled && run.patch.workspace && !run.patch.checks?.length &&
              <p>This copy is for manual review. OpenTrail only runs the approved local exercise.</p>}
            {run.controlled && run.patch.workspace && !run.patch.checks?.length &&
              <p>This draft falls outside the trusted fixture variants. Export it for manual review.</p>}
            {run.patch.checks?.length && !changed && validation?.passed !== false && validation?.results.length !== run.patch.checks.length ? <fieldset>
              <legend className="mb-2 font-semibold">{validation ? 'Choose additional checks' : 'Choose trusted checks'}</legend>
              {run.patch.checks.map(item => <label key={item.name} className="mb-2 flex items-start gap-2">
                <input type="checkbox" className="mt-1" disabled={busy || validation?.results.some(row => row.name === item.name)}
                  checked={selected.includes(item.name) || validation?.results.some(row => row.name === item.name)}
                  onChange={event => setSelected(event.target.checked ? [...selected, item.name] : selected.filter(name => name !== item.name))}/>
                <span>{item.purpose} <code className="block text-xs text-slate-600">{item.name}</code></span>
              </label>)}
              <button disabled={busy || !selected.length} className="rounded-md bg-emerald-800 px-4 py-2 font-semibold !text-white"
                onClick={() => load(() => request<Run>(`runs/${run.run_id}/validate`, 'POST', {checkpoint_id: run.checkpoint_id, tests: selected}))}>
                Approve and run selected checks
              </button>
            </fieldset> : null}
            {validation && <div aria-label="Validation results">
              <h4 className="font-semibold">Original → Proposed</h4>
              {validation.results.map((row, index) => <p key={row.name} className="my-2">
                <strong>{row.name}</strong> · {validation.baseline[index].detail} → {row.detail}
              </p>)}
              {!validation.passed && !changed && <button disabled={busy || (run.repairs ?? 0) >= 2}
                className="font-semibold text-emerald-800" onClick={() => advance(run, 'repair')}>
                {run.repairs === 2 ? 'Correction limit reached' : `Propose correction (${run.repairs ?? 0}/2 used)`}
              </button>}
            </div>}
            <p className="text-xs text-slate-600">Base commit <code>{run.commit_sha}</code> · {run.patch.verification}</p>
            <a href={`/api/runs/${run.run_id}/patch.diff`} download={run.patch.filename} className="font-semibold text-emerald-800 underline">
              Download {run.patch.filename}
            </a>
            <PatchInstructions filename={run.patch.filename} files={run.patch.changes.map(change => change.file_path)} repo={repo}/>
          </div>
        </div>}
        {!changed && run.status === 'reported' && run.diagnosis.kind === 'probable_cause' && run.patch?.decision !== 'approved' && !run.repairs &&
          <button disabled={busy} onClick={() => advance(run, 'patch')}
            className="mt-4 rounded-md bg-emerald-800 px-4 py-2 text-sm font-semibold !text-white">
            {run.patch ? 'Generate another diff' : 'Propose a fix'}
          </button>}
        <h4 className="mt-4 border-t border-slate-200 pt-3 font-semibold">Follow-up questions</h4>
        {run.messages?.map((turn, index) => <div key={index} className="my-3 text-sm">
          <p className="font-semibold">{turn.question}</p>
          <p>{turn.answer} {citations(turn.sources)}</p>
        </div>)}
        {!changed && run.status === 'reported' && <form key={run.checkpoint_id} onSubmit={event => {
          event.preventDefault()
          const question = String(new FormData(event.currentTarget).get('question')).trim()
          if (question) void advance(run, 'messages', question)
        }}>
          <textarea aria-label="Follow-up question" name="question" required maxLength={300} disabled={busy}
            className="mt-2 block w-full rounded-md border border-slate-300 bg-white p-2" rows={2}
            placeholder="Ask about this evidence"/>
          <button disabled={busy} className="mt-2 text-sm font-semibold text-emerald-800">Ask follow-up</button>
        </form>}
      </section>}
      {run?.review && <section className="my-4 rounded-lg border border-slate-200 p-4">
        <h3 className="font-semibold">{run.diagnosis?.kind === 'unknown' ? 'Evidence needs review' :
          run.review.sufficient ? 'Evidence supports an answer' : 'More context needed'}</h3>
        {run.diagnosis?.kind !== 'unknown' && <p className="mt-2 break-words">{run.review.observation}</p>}
        {run.review.missing && <p className="mt-2 font-medium text-amber-800">{run.review.missing}</p>}
        <h4 className="mt-3 text-sm font-semibold">Sections inspected</h4>
        {run.review.sections.map(item => <a key={item.id} className="mt-2 block break-all text-sm text-emerald-800"
          href={`${sourceUrl(repo, run.commit_sha, item.file_path)}#L${item.start_line}-L${item.end_line}`}
          target="_blank" rel="noreferrer">
          {run.review?.sources.includes(item.id) && <strong>Cited · </strong>}
          {item.kind} · {item.symbol || item.file_path} · L{item.start_line}–{item.end_line} <ArrowUpRight size={13}/>
        </a>)}
      </section>}
      {run && !run.diagnosis && run.evidence.length > 0 && <div className="mt-5">
        <h3 className="font-semibold">Code evidence</h3>
        <p className="mb-3 text-sm text-slate-600">Inspect these keyword matches before drawing a conclusion.</p>
        {run.evidence.map(item => <a key={item.file_path + ':' + item.start_line}
          className="mb-2 block break-all rounded-md border border-slate-200 p-3 font-semibold text-emerald-800"
          href={`${sourceUrl(repo, run.commit_sha, item.file_path)}#L${item.start_line}-L${item.end_line}`}
          target="_blank" rel="noreferrer">
          {item.symbol || 'Module'} <ArrowUpRight size={14}/>
          <span className="block text-xs font-normal">{item.file_path} · L{item.start_line}–{item.end_line}</span>
        </a>)}
      </div>}
      {ready && !changed && <div className="mt-4">
        <button type="button" disabled={busy} className="inline-flex items-center gap-2 rounded-md bg-emerald-800 px-4 py-2 text-sm font-semibold !text-white"
          onClick={() => load(() => request<Run>(`runs/${run.run_id}/review`, 'POST', {checkpoint_id: run.checkpoint_id}))}>
          {busy ? 'Reviewing locally…' : run.error ? 'Retry evidence review' : 'Review evidence'}
        </button>
        <p className="mt-2 text-xs text-slate-600">Inspects the top match, linked code and documentation with the local model.
          {' '}If needed, OpenTrail can check one unused plan step within the search limit.</p>
      </div>}
      {exhausted && <p role="status">Search limit reached. No matching Python sections found.</p>}
      {run?.status === 'needs_clarification' && <p role="status">Search limit reached. Start a new investigation with more detail.</p>}
      {changed && <p role="alert">This run belongs to an earlier commit. Start a new investigation to use this snapshot.</p>}
      {(!ready || canRefine) && !exhausted && !finished && !changed && <form onSubmit={submit} key={run?.checkpoint_id ?? 'new'} className="mt-4">
        {run && (run.review || run.error) && !interrupted && <label className="mb-3 block">Additional context (optional)
          <textarea name="clarification" placeholder="Example input, expected behavior, and observed output"
            maxLength={300} rows={2} disabled={busy} defaultValue={run.clarification}
            className="mt-2 block w-full rounded-md border border-slate-300 p-2"/>
        </label>}
        {interrupted ? <p>Resume the interrupted step with its saved inputs.</p>
          : run ? <label>Which Python symbol or keywords should OpenTrail check{run.searches.length ? ' next' : ''}?
            <input ref={focus} name="input" required maxLength={120} disabled={busy} placeholder="e.g. escape_silent"
              className="mt-2 block w-full rounded-md border border-slate-300 p-2"/>
          </label> : <label>Describe the issue
            <textarea className="mt-2 block w-full rounded-md border border-slate-300 p-3" name="input" rows={3}
              placeholder="What happened, and what did you expect?" maxLength={600} required disabled={busy}/>
          </label>}
        <button disabled={busy} className="mt-3 inline-flex items-center gap-2 rounded-md bg-emerald-800 px-4 py-2 text-sm font-semibold !text-white">
          {busy && <LoaderCircle size={15} className="animate-spin"/>}
          {busy ? 'Working…' : !run ? 'Save investigation' : interrupted ? 'Resume saved step' :
            canRefine ? 'Search a different symbol' : 'Resume investigation'}
        </button>
      </form>}
    </section>
    <aside className="panel min-w-0 p-4">
      {run && <div aria-live="polite" className="mb-4 border-b border-slate-200 pb-4">
        <h2 className="text-base">Activity</h2>
        {events.map((label, index) => <p key={index} className="mt-2 text-sm text-slate-600">{label}</p>)}
        <p className="mt-2 flex items-center gap-2 text-sm font-semibold text-emerald-800">
          {busy ? <><LoaderCircle className="animate-spin" size={14}/>Working locally…</> : run.error ?
            (ready ? 'Evidence review needs attention' : run.status === 'awaiting_query' ? 'Waiting for a search term' : 'Action needed') :
            run.status === 'awaiting_approval' ? 'Awaiting diff review' : validation ? (validation.passed ? 'Selected checks passed' : 'Checks failed') : run.diagnosis ? 'Report saved' : finished || exhausted ? 'Finished' : 'Awaiting input'}
        </p>
      </div>}
      {run && <a href={`/api/runs/${run.run_id}/summary`} download
        className="mb-5 block text-sm font-semibold text-emerald-800 underline">Download investigation report</a>}
      <h2 className="flex items-center gap-2 text-base"><History size={16}/>Recent investigations</h2>
      {run && <button disabled={busy} className="my-3 flex items-center gap-1 text-sm font-semibold text-emerald-800"
        onClick={() => { setRun(undefined); setError('') }}><Plus size={15}/>New investigation</button>}
      {!history.length && <p className="mt-3 text-sm">Saved runs appear here.</p>}
      {history.map(item => <button key={item.run_id} disabled={busy} aria-pressed={item.run_id === run?.run_id}
        className="mt-2 block w-full rounded-md p-2 text-left text-sm hover:bg-emerald-50 aria-pressed:bg-emerald-50"
        onClick={() => load(() => request<Run>('runs/' + item.run_id))}>
        <span className="line-clamp-2 break-words">{issueInline(item.issue.split(/\r?\n/, 1)[0])}</span>
        <span className="text-xs text-slate-600">{item.commit_sha.slice(0,8)} · {item.run_id.slice(0,8)}</span>
      </button>)}
    </aside>
  </div>
}
