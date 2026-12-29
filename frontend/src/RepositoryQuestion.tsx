import { useState, type FormEvent } from 'react'
import { ArrowUpRight, ChevronDown, LoaderCircle, MessageCircleQuestion } from 'lucide-react'
import { request, sourceUrl, type RepositoryIdentity, type RepositoryAnswer, type Snapshot } from './api'

export function RepositoryQuestion({repo, snapshot}: {repo: RepositoryIdentity, snapshot: Snapshot}) {
  const [answer, setAnswer] = useState<RepositoryAnswer>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const question = String(new FormData(event.currentTarget).get('question')).trim()
    setBusy(true)
    setAnswer(undefined)
    setError('')
    try {
      const result = await request<RepositoryAnswer>('chat', 'POST', {repository_id: repo.id, question})
      if (result.commit_sha !== snapshot.commit_sha) throw new Error('The snapshot changed. Import again.')
      setAnswer(result)
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <details className="mt-3 rounded-md bg-emerald-50 p-3 [contain:inline-size]">
    <summary><MessageCircleQuestion size={16}/>Ask about this repository <ChevronDown size={14}/></summary>
    <form className="mt-2" onSubmit={ask}>
      <textarea className="block w-full resize-y rounded-md border border-slate-300 bg-white p-2"
        aria-label="Question about Python code" name="question" required maxLength={400} disabled={busy}
        placeholder="How does this project handle invalid input?" onChange={() => {
          setAnswer(undefined)
          setError('')
        }}/>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-slate-600">Local model · Python source only</span>
        <button className="flex items-center gap-2 rounded-md bg-emerald-800 px-3 py-2 font-semibold text-white"
          disabled={busy}>{busy && <LoaderCircle className="animate-spin" size={15}/>}{busy ? 'Answering…' : 'Ask'}</button>
      </div>
    </form>
    {error && <p className="mt-2 text-red-800" role="alert">{error}</p>}
    {busy && <p className="mt-2" role="status">Reading local code and generating an answer…</p>}
    {answer && <div className="mt-3 border-t border-emerald-200 pt-3">
      <p role="status" className="whitespace-pre-wrap">{answer.answer}</p>
      {answer.sources.length > 0 && <h4 className="mt-3 font-semibold">Sources · {answer.commit_sha.slice(0, 8)}</h4>}
      {answer.sources.map(item => <details key={item.id} className="my-2">
        <summary className="flex-wrap">
          <ChevronDown size={14}/>{item.symbol || 'Module'}
          <span className="break-all text-xs font-normal">{item.file_path} · L{item.start_line}–{item.end_line}</span>
        </summary>
        <pre className="my-2 max-h-60 overflow-auto rounded-md bg-slate-900 p-3 text-xs leading-5 text-slate-100">
          <code>{item.content}</code>
        </pre>
        <a href={`${sourceUrl(repo, answer.commit_sha, item.file_path)}#L${item.start_line}-L${item.end_line}`}
          target="_blank" rel="noreferrer">View on GitHub <ArrowUpRight size={14}/></a>
      </details>)}
    </div>}
  </details>
}
