import { useEffect, useState, useRef } from 'react';
import ReactMarkdown from 'react-markdown';
import './App.css';

async function api(path, body) {
  const response = await fetch(`/api/${path}`, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Consilium-Client': '1' }, body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || 'Request failed');
  return data;
}
const text = (value) => typeof value === 'string' ? value : JSON.stringify(value, null, 2);

function Result({ result }) {
  return <section>
    <h2>Candidate · awaiting your acceptance</h2>
    <p>{result.candidate.summary}</p>
    {result.candidate.synthesis_notice && <p>{result.candidate.synthesis_notice}</p>}
    <div className="columns">{Object.entries(result.candidate.executive_summary?.author_summaries || {}).map(([author, summary]) => <section key={author}><h3>{author} · proposal summary</h3><ReactMarkdown>{summary}</ReactMarkdown></section>)}</div>
    <p>{result.delivery} · {result.candidate.cycle} · {result.candidate.mode}</p>
    <button onClick={() => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' }));
      const a = document.createElement('a'); a.href = url; a.download = `consilium-${result.run_id}.json`; a.click(); URL.revokeObjectURL(url);
    }}>Download result</button>
    {result.candidate.rows.map(row => <article key={row.question.final_id}>
      <h3>{row.question.final_id} · {row.question.text}</h3>
      <p className="badge">{row.disposition}</p>
      <details><summary>Question provenance and merge reasons</summary><pre>{text(row.question)}</pre></details>
      <div className="columns">{Object.entries(row.answers).map(([author, answer]) => {
        const reviewer = author === 'codex' ? 'claude' : 'codex';
        const review = row.reviews[reviewer];
        return <section key={author}>
        <h4>{author} · original answer · {answer.tag}</h4><ReactMarkdown>{answer.text}</ReactMarkdown>
        <p>Evidence: {answer.refs.join(', ') || 'No sources'} · {answer.verification_state}</p>
        <p>Assumptions: {answer.assumptions.join('; ')}</p>
        <h4>Review by {reviewer} · {review.verdict}</h4>
        <p>{review.reason}</p>{review.amendment && <p>Proposed amendment, awaiting approval: {review.amendment}</p>}
      </section>})}</div>
    </article>)}
    <h3>Independent final verdicts</h3>
    <div className="columns">{Object.entries(result.author_verdicts).map(([author, verdict]) => <article key={author}>
      <h4>{author} · {verdict.verdict}</h4><p>{verdict.reason}</p>
      <p>Integration: {verdict.integration_plan}</p><p>Acceptance: {verdict.acceptance}</p><p>Rollback: {verdict.rollback}</p>
      <p>Decisions: {verdict.decisions_needed.join('; ') || 'None requested'}</p>
    </article>)}</div>
    <details><summary>Coverage, identities, sources and hashes</summary><pre>{text({ coverage: result.coverage, identities: result.identities, sources: result.candidate.source_manifest, intake_hash: result.intake_hash, prompt_hash: result.prompt_hash, source_hash: result.source_hash })}</pre></details>
  </section>;
}

export default function App() {
  const [runs, setRuns] = useState([]), [selected, setSelected] = useState(null), [run, setRun] = useState(null);
  const [result, setResult] = useState(null), [prompt, setPrompt] = useState(''), [error, setError] = useState('');
  const [mode, setMode] = useState('full'), [profile, setProfile] = useState('general'), [observed, setObserved] = useState(null);
  const requestSequence = useRef(0);
  const starting = useRef(false);
  async function refresh(id) {
    const sequence = ++requestSequence.current;
    const listing = await api('runs');
    if (sequence !== requestSequence.current) return;
    setRuns(listing);
    if (id) {
      const current = await api(`runs/${id}`);
      if (sequence !== requestSequence.current) return;
      setRun(current); setObserved(new Date().toLocaleTimeString());
      if (current.state === 'READY') {
        const delivered = await api(`runs/${id}/result`);
        if (sequence === requestSequence.current) setResult(delivered);
      }
      else setResult(null);
    }
  }
  useEffect(() => {
    let mounted = true;
    async function update() { try { if (mounted) await refresh(selected); } catch (e) { if (mounted) setError(e.message); } }
    update();
    // Poll only an active selected run; terminal and disconnected clients create no watcher.
    const timer = setInterval(() => { if (!run || !['READY', 'CANCELLED', 'PARTIAL', 'WAITING_AUTH', 'WAITING_QUOTA', 'PAUSED'].includes(run.state)) update(); }, 3000);
    return () => { mounted = false; clearInterval(timer); };
  // Refresh uses only this effect's selected run and state snapshot.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected, run?.state]);
  async function start(e) {
    e.preventDefault();
    if (starting.current) return;
    starting.current = true; setError('');
    try {
      const created = await api('runs', { request_id: crypto.randomUUID(), prompt, goal: prompt,
        scope: 'Discussion of the supplied brief', exclusions: 'No target implementation, paid services or expanded access',
        deliverables: 'Questions, independent answers, reciprocal reviews, candidate and two verdicts',
        constraints: 'Preserve dissent; do not infer acceptance', criteria: 'Complete coverage and cited evidence',
        mode, profile, sources: [], origin: { client: 'panel', conversation_ref: 'private-panel', delivery_capability: 'pull' } });
      setSelected(created.run_id); await refresh(created.run_id);
    } catch (e) { setError(e.message); } finally { starting.current = false; }
  }
  async function action(name) { try { await api(`runs/${selected}/${name}`, {}); await refresh(selected); } catch (e) { setError(e.message); } }
  return <div className="consilium">
    <aside><h1>Agent Consilium</h1><p>Independent answers. Visible dissent.</p>
      <button onClick={() => { requestSequence.current++; setSelected(null); setRun(null); setResult(null); }}>New discussion</button>
      <button onClick={() => refresh(selected).catch(e => setError(e.message))}>Refresh</button>
      <nav aria-label="Runs">{runs.map(item => <button key={item.id} className={selected === item.id ? 'selected' : ''} onClick={() => { requestSequence.current++; setResult(null); setRun(null); setSelected(item.id); }}>{item.id.slice(0, 8)} · {item.state}</button>)}</nav>
    </aside>
    <main>{error && <p role="alert">{error}</p>}
      {!selected ? <form onSubmit={start}><h2>Start a discussion</h2>
        <label>Brief<textarea required value={prompt} onChange={e => setPrompt(e.target.value)} rows="9" maxLength="32000" /></label>
        <div className="columns"><label>Mode<select value={mode} onChange={e => setMode(e.target.value)}>{['full', 'review', 'research', 'specification'].map(x => <option key={x}>{x}</option>)}</select></label>
          <label>Profile<select value={profile} onChange={e => setProfile(e.target.value)}>{['general', 'crm', 'ui', 'integration', 'architecture', 'process'].map(x => <option key={x}>{x}</option>)}</select></label></div>
        <p>Review mode skips debate rounds; complete question coverage, reciprocal review and both verdicts remain required. Discussion does not authorize implementation.</p><button disabled={!prompt.trim()}>Start Consilium</button>
      </form> : run && <><h2>{run.state}</h2><p>Phase: {run.checkpoint} · {run.calls}/{run.intake.max_calls} calls · observed {observed}</p>
        {run.error && <p role="status">{run.error} · checkpoint saved</p>}
        <div className="actions">{!['READY', 'CANCELLED'].includes(run.state) && <><button onClick={() => action('cancel')}>Cancel</button><button onClick={() => action('pause')}>Pause</button><button onClick={() => action('resume')}>Resume</button></>}</div>
        <details><summary>Brief and source baseline</summary><pre>{text(run.intake)}</pre></details>
        {!result && <p>Sealed drafts are withheld until the final result is ready.</p>}
        {result && <Result result={result} />}</>}
    </main>
  </div>;
}
