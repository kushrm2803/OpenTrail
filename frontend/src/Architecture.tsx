import { useEffect, useState } from 'react'
import { ArrowRight, FileCode2, Network } from 'lucide-react'
import { request, type Snapshot, type Structure } from './api'

type Graph = {
  commit_sha: string
  nodes: {id: string, file_path: string}[]
  edges: {source: string, target: string, relation: 'calls' | 'imports' | 'inherits', confidence: string}[]
  unresolved: unknown[]
  skipped_files: string[]
}

function fileConnections(graph: Graph) {
  const paths = new Map(graph.nodes.map(node => [node.id, node.file_path]))
  const links = new Map<string, {from: string, to: string, references: Set<string>}>()
  for (const edge of graph.edges) {
    const from = paths.get(edge.source)
    const to = paths.get(edge.target)
    if (!from || !to || from === to) continue
    const key = from + '\n' + to
    if (!links.has(key)) links.set(key, {from, to, references: new Set()})
    const label = {calls: 'call', imports: 'import', inherits: 'inheritance'}[edge.relation]
    links.get(key)!.references.add(edge.confidence === 'inferred' ? 'inferred ' + label : label)
  }
  return [...links.values()]
}

export function Architecture({repo, structure, openFile}: {
  repo: Snapshot, structure: Structure, openFile: (path: string) => void
}) {
  const [graph, setGraph] = useState<Graph>()
  const [selected, setSelected] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    request<Graph>(`repositories/${repo.id}/graph`).then(data => {
      if (data.commit_sha !== repo.commit_sha) throw new Error('Snapshot changed. Reload this page.')
      setGraph(data)
    }).catch(error => setError(error.message))
  }, [repo])

  const symbols = structure.files.flatMap(file => file.symbols)
  const classes = symbols.filter(item => item.kind === 'class').length
  const functions = symbols.filter(item => item.kind === 'method' || item.kind === 'function').length
  const links = graph ? fileConnections(graph) : []
  const usedBy = new Map<string, number>()
  for (const link of links) usedBy.set(link.to, (usedBy.get(link.to) ?? 0) + 1)
  const paths = structure.files.filter(file => !file.error).map(file => file.path)
  const focus = selected || [...paths].sort((a, b) => (usedBy.get(b) ?? 0) - (usedBy.get(a) ?? 0))[0]
  const callers = links.filter(link => link.to === focus)
  const dependencies = links.filter(link => link.from === focus)

  return <section className="panel p-5">
    <h2 className="flex items-center gap-2"><Network size={18}/>Architecture summary</h2>
    <p className="my-3 text-sm text-slate-600">
      {paths.length} parsed Python files · {classes} classes · {functions} functions and methods
    </p>
    {error ? <p role="alert">{error}</p> : !graph ? <p role="status">Reading dependencies…</p> : <>
      <p className="mb-4 text-sm">{links.length} directed file connections from {graph.edges.length} linked references.
        {' '}{graph.unresolved.length} unresolved references · {graph.skipped_files.length} skipped files.</p>
      {focus && <>
        <label className="flex flex-wrap items-center gap-2 text-sm font-semibold">Focus file
          <select className="min-w-0 max-w-full rounded-md border border-slate-300 p-2 font-mono text-xs"
            value={focus} onChange={event => setSelected(event.target.value)}>
            {paths.map(path => <option key={path}>{path}</option>)}
          </select>
        </label>
        <div className="connections my-5 grid items-center gap-3">
          <Neighbors title="Used by" items={callers.map(link => ({path: link.from, labels: link.references}))}
            onSelect={setSelected}/>
          <ArrowRight size={18}/>
          <button className="break-all rounded-lg bg-emerald-800 p-4 text-sm font-semibold !text-white"
            onClick={() => openFile(focus)}>{focus}<span className="mt-2 block text-xs font-normal">Open source</span></button>
          <ArrowRight size={18}/>
          <Neighbors title="Depends on" items={dependencies.map(link => ({path: link.to, labels: link.references}))}
            onSelect={setSelected}/>
        </div>
        <p className="text-xs text-slate-600">Select a neighbor to follow a link. This view shows calls, imports and inheritance between indexed Python files. Dynamic and external references may be unresolved.</p>
      </>}
    </>}
  </section>
}

function Neighbors({title, items, onSelect}: {
  title: string, items: {path: string, labels: Set<string>}[], onSelect: (path: string) => void
}) {
  return <div className="min-w-0 text-sm">
    <h3 className="mb-2 text-sm">{title} · {items.length}</h3>
    {!items.length && <p>No linked files</p>}
    <ul className="max-h-72 space-y-2 overflow-auto">
      {items.map(item => <li key={item.path}>
        <button onClick={() => onSelect(item.path)} className="w-full rounded-md border border-slate-200 p-3 text-left hover:bg-emerald-50">
          <span className="flex items-center gap-2 break-all"><FileCode2 className="shrink-0" size={14}/>{item.path}</span>
          <span className="text-xs text-slate-500">{[...item.labels].join(' · ')}</span>
        </button>
      </li>)}
    </ul>
  </div>
}
