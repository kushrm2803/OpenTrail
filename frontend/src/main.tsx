import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowUpDown, Bookmark, Compass, Github, LoaderCircle, CircleAlert, FolderGit2 } from 'lucide-react'
import { RepositoryExplorer } from './RepositoryExplorer'
import { githubWebUrl, request, type Preferences, type Repository } from './api'
import { defaults, PreferencesForm } from './PreferencesForm'
import { RepositoryCard } from './RepositoryCard'
import './style.css'

function App() {
  const [initial, setInitial] = useState<Preferences>()
  const [repos, setRepos] = useState<Repository[]>([])
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [route, setRoute] = useState(location.hash)
  const savedOnly = route === '#saved'
  const explorer = route === '#explorer' || route.startsWith('#repo/')
  const [sort, setSort] = useState('match')
  const [saved, setSaved] = useState<Repository[]>(() => {
    try { return JSON.parse(localStorage.getItem('opentrail.saved') ?? '[]') }
    catch { return [] }
  })

  async function search(profile?: Preferences) {
    setBusy(true)
    setError('')
    if (profile) location.hash = ''
    setRepos([])
    try {
      const preferences = profile
        ? await request<Preferences>('preferences', 'PUT', profile)
        : await request<Preferences | null>('preferences') ?? defaults
      if (!profile) setInitial(preferences)
      const result = await request<{repositories: Repository[]}>('discovery/search', 'POST', preferences)
      setRepos(result.repositories)
    } catch (error) {
      setError((error as Error).message)
      setInitial(current => current ?? defaults)
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    function navigate() {
      setRoute(location.hash)
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', navigate)
    return () => window.removeEventListener('hashchange', navigate)
  }, [])

  useEffect(() => {
    if (!explorer && !savedOnly && !initial) void search()
  }, [explorer, savedOnly, initial])

  function toggleSaved(repo: Repository) {
    const next = saved.some(item => item.id === repo.id)
      ? saved.filter(item => item.id !== repo.id)
      : [repo, ...saved]
    setSaved(next)
    try { localStorage.setItem('opentrail.saved', JSON.stringify(next)) }
    catch { setError('Browser storage unavailable. Bookmarks will only last for this session.') }
  }

  const visible = [...(savedOnly ? saved : repos)]
  if (sort === 'name') visible.sort((a, b) => a.full_name.localeCompare(b.full_name))
  else visible.sort((a, b) => b.score - a.score)

  return <>
    <header>
      <div className="wrap flex h-full items-center">
        <a href="./" className="brand flex items-center gap-2"><img src="/trail.svg" width="39" alt=""/>OpenTrail</a>
        <nav className="flex h-full">
          <button aria-pressed={!savedOnly && !explorer} onClick={() => {location.hash = ''}}><Compass/>Discover</button>
          <button aria-pressed={savedOnly} onClick={() => {location.hash = 'saved'}}>
            <Bookmark/>Saved{saved.length > 0 && <span className="count">{saved.length}</span>}
          </button>
          <button aria-pressed={explorer} onClick={() => {location.hash = 'explorer'}}><FolderGit2/>Explorer</button>
        </nav>
        <a className="github flex items-center gap-2 ml-auto" target="_blank" rel="noreferrer" href={githubWebUrl}>
          <Github size={19}/>GitHub
        </a>
      </div>
    </header>
    {explorer ? <RepositoryExplorer key={route} route={route}/> : <>
    <section className="hero">
      <div className="wrap">
        <h1>{savedOnly ? 'Saved repositories' : 'Discover repositories'}</h1>
        <p>{savedOnly ? 'Bookmarks saved in this browser.' : 'Find open-source projects and issues that match your skills and interests.'}</p>
      </div>
    </section>
    <main className="wrap grid items-start gap-7" data-saved={savedOnly}>
      {initial ? <PreferencesForm initial={initial} busy={busy} onSearch={search}/> : <div/>}
      <section className="min-w-0">
        <div className="results-title flex items-center justify-between gap-2">
          <h2>{savedOnly ? 'Bookmarks' : 'Recommended repositories'} <span className="count">{visible.length}</span></h2>
          <label className="sort flex items-center gap-1">
            <ArrowUpDown size={15}/>
            <select value={sort} aria-label="Sort repositories" onChange={e => setSort(e.target.value)}>
              <option value="match">Best match</option>
              <option value="name">Name A–Z</option>
            </select>
          </label>
        </div>
        {!savedOnly && busy ? <p role="status" className="panel notice">
          <LoaderCircle className="animate-spin" size={19}/>Searching GitHub…
        </p> : !savedOnly && error ? <p role="alert" className="panel notice"><CircleAlert size={19}/>{error}</p>
        : !visible.length ? <p className="panel notice">{savedOnly
          ? 'Use the bookmark icon on a repository to save it here.'
          : 'No matches found. Try removing the technology filter or changing the experience level.'}</p>
        : <div className="grid gap-4">
          {visible.map(repo => <RepositoryCard key={repo.id} repo={repo}
            saved={saved.some(item => item.id === repo.id)} onSave={() => toggleSaved(repo)}/>)}
        </div>}
      </section>
    </main>
    </>}
  </>
}

createRoot(document.getElementById('root')!).render(<App/>)
