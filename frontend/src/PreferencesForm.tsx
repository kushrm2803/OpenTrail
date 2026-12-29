import { RotateCcw, Search, SlidersHorizontal, LoaderCircle } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import type { Preferences } from './api'

export const defaults: Preferences = {
  language: 'Python', technology: null, interests: [], experience: 'beginner',
  contribution: null, complexity: null, limit: 5,
}

const contributions = {
  bug: 'Bug fixes', feature: 'New features', documentation: 'Documentation',
  testing: 'Testing', performance: 'Performance', refactoring: 'Refactoring',
}

export function PreferencesForm({ initial, busy, onSearch }: {
  initial: Preferences
  busy: boolean
  onSearch: (profile: Preferences) => void
}) {
  const [form, setForm] = useState(initial)
  const [expanded, setExpanded] = useState(false)
  const [interests, setInterests] = useState(initial.interests.join(', '))

  function submit(event: FormEvent) {
    event.preventDefault()
    setExpanded(false)
    onSearch({
      ...form,
      language: form.language.trim(),
      technology: form.technology?.trim() || null,
      interests: interests.split(',').map(term => term.trim()).filter(Boolean),
    })
  }

  return <form className="panel preferences" onSubmit={submit}>
    <button className="mobile-toggle" type="button" aria-expanded={expanded}
      onClick={() => setExpanded(!expanded)}>
      <SlidersHorizontal size={18}/>Preferences
      <span className="ml-auto">{expanded ? 'Close' : 'Edit'}</span>
    </button>
    <div className={expanded ? '' : 'collapsed'}>
    <div className="flex items-center justify-between">
      <h2 className="flex items-center gap-2"><SlidersHorizontal size={19}/>Preferences</h2>
      <button type="button" disabled={busy} className="subtle flex gap-1 items-center" onClick={() => {
        setForm(defaults)
        setInterests('')
      }}><RotateCcw size={13}/>Reset</button>
    </div>
    <fieldset disabled={busy} className="flex flex-col gap-4">
      <label>Language
        <input list="languages" required maxLength={40} value={form.language}
          onChange={e => setForm({...form, language: e.target.value})}/>
        <datalist id="languages">
          {['Python','TypeScript','JavaScript','Java','C++','C#','Go','Rust','Ruby','Kotlin'].map(lang =>
            <option key={lang} value={lang}/>)}
        </datalist>
      </label>
      <label>Framework or technology
        <input placeholder="e.g. FastAPI" maxLength={40} value={form.technology ?? ''}
          onChange={e => setForm({...form, technology: e.target.value})}/>
      </label>
      <label>Experience level
        <select value={form.experience} onChange={e => setForm({...form, experience: e.target.value})}>
          <option value="beginner">Beginner</option>
          <option value="intermediate">Intermediate</option>
          <option value="advanced">Advanced</option>
        </select>
      </label>
      <label>Interests
        <input placeholder="e.g. API, backend, NLP" value={interests} onChange={e => setInterests(e.target.value)}/>
        <small>Separate up to 10 interests with commas.</small>
      </label>
      <label>Contribution type
        <select value={form.contribution ?? ''} onChange={e => setForm({...form, contribution: e.target.value || null})}>
          <option value="">Any type</option>
          {Object.entries(contributions).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
        </select>
      </label>
      <div className="flex gap-3">
        <label className="grow">Project size
          <select value={form.complexity ?? ''} onChange={e => setForm({...form, complexity: e.target.value || null})}>
            <option value="">Any size</option>
            <option value="small">Small</option>
            <option value="medium">Medium</option>
            <option value="large">Large</option>
          </select>
        </label>
        <label>Results
          <select value={form.limit} onChange={e => setForm({...form, limit: Number(e.target.value)})}>
            {Array.from({length: 10}, (_, index) => <option key={index}>{index + 1}</option>)}
          </select>
        </label>
      </div>
      <button className="primary flex items-center justify-center gap-2">
        {busy ? <LoaderCircle size={17} className="animate-spin"/> : <Search size={17}/>}
        {busy ? 'Searching…' : 'Find repositories'}
      </button>
    </fieldset>
    </div>
  </form>
}
