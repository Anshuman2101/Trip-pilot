import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, errorText, streamChat, type ChatReply, type ChatStep } from '../api'
import { boldParts, plural } from '../lib/format'
import { ProposalCard } from './ProposalCard'

interface UserTurn {
  id: number
  role: 'user'
  text: string
}

interface AssistantTurn {
  id: number
  role: 'assistant'
  steps: ChatStep[]
  reply: ChatReply | null
  error: string | null
}

const EXAMPLES = [
  'A window seat from Bengaluru to Goa tomorrow for Asha Rao',
  'Can I get my money back if I cancel a Monsoon Air Saver ticket?',
  'The cheapest flight from Delhi to Mumbai the day after tomorrow?',
]

/** Chat with the agent. Each tool call shows up as it happens (server-sent events over a POST). */
export function ChatPanel() {
  const [turns, setTurns] = useState<(UserTurn | AssistantTurn)[]>([])
  const [draft, setDraft] = useState('')
  const [budget, setBudget] = useState('')
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const nextId = useRef(0)
  const reading = useRef<AbortController | null>(null)
  const log = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const element = log.current
    if (element) element.scrollTop = element.scrollHeight
  }, [turns])

  // Leaving stops reading the answer; the chat itself still finishes on the server and is kept.
  useEffect(() => () => reading.current?.abort(), [])

  async function send(message: string) {
    const text = message.trim()
    if (!text || busy) return
    const replyId = ++nextId.current
    setTurns((current) => [
      ...current,
      { id: -replyId, role: 'user', text },
      { id: replyId, role: 'assistant', steps: [], reply: null, error: null },
    ])
    const update = (change: (turn: AssistantTurn) => AssistantTurn) =>
      setTurns((current) => current.map((turn) => (turn.id === replyId && turn.role === 'assistant' ? change(turn) : turn)))
    setDraft('')
    setBusy(true)
    const controller = new AbortController()
    reading.current = controller
    let answered = false
    try {
      const amount = Math.round(Number(budget))
      await streamChat(
        { message: text, session_id: sessionId, budget_inr: amount >= 1 ? amount : null },
        (event) => {
          if (event.event === 'session') setSessionId(event.session_id)
          else if (event.event === 'step') update((turn) => ({ ...turn, steps: [...turn.steps, event.step] }))
          else {
            answered = true
            if (event.event === 'reply') update((turn) => ({ ...turn, reply: event.reply }))
            else update((turn) => ({ ...turn, error: event.detail }))
          }
        },
        controller.signal,
      )
      if (!answered) update((turn) => ({ ...turn, error: 'The connection closed before the answer arrived.' }))
    } catch (e) {
      if (controller.signal.aborted) return
      const forgotten = e instanceof ApiError && e.status === 404 // e.g. the server restarted
      if (forgotten) setSessionId(null)
      const error = forgotten ? 'That chat has ended. Send your message again to start a new one.' : errorText(e)
      update((turn) => ({ ...turn, error }))
    } finally {
      setBusy(false)
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void send(draft)
  }

  return (
    <section className="panel" aria-labelledby="chat-heading">
      <div className="panel-head">
        <h2 id="chat-heading">Ask the assistant</h2>
        {turns.length > 0 && (
          <button
            type="button"
            className="link"
            disabled={busy}
            onClick={() => {
              setTurns([])
              setSessionId(null)
            }}
          >
            New chat
          </button>
        )}
      </div>
      <div className="chat-log" ref={log} aria-live="polite">
        {turns.length === 0 && (
          <div className="examples">
            <p className="muted">Try one of these, or write your own:</p>
            {EXAMPLES.map((example) => (
              <button key={example} type="button" className="example" onClick={() => void send(example)}>
                {example}
              </button>
            ))}
          </div>
        )}
        {turns.map((turn) =>
          turn.role === 'user' ? (
            <p key={turn.id} className="bubble user">
              {turn.text}
            </p>
          ) : (
            <AssistantBubble key={turn.id} turn={turn} />
          ),
        )}
      </div>
      <form className="composer" onSubmit={submit}>
        <textarea
          value={draft}
          rows={2}
          maxLength={2000}
          aria-label="Message"
          placeholder="Where do you want to go?"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) submit(e)
          }}
        />
        <label className="budget">
          Budget (₹)
          <input
            type="number"
            min={1}
            step={1}
            value={budget}
            placeholder="none"
            onChange={(e) => setBudget(e.target.value)}
          />
        </label>
        <button type="submit" className="primary" disabled={busy || !draft.trim()}>
          {busy ? 'Working…' : 'Send'}
        </button>
      </form>
      <p className="hint">
        The assistant can search, hold seats and propose a booking; only your Confirm books and pays. The budget is
        enforced by code, not by the model.
      </p>
    </section>
  )
}

function AssistantBubble({ turn }: { turn: AssistantTurn }) {
  const working = turn.reply === null && turn.error === null
  return (
    <div className="bubble assistant">
      {turn.steps.length > 0 && (
        <ol className="steps">
          {turn.steps.map((step, index) => (
            <li key={index} className={step.ok ? 'ok' : 'failed'}>
              <details>
                <summary>
                  <code>{step.tool}</code> {describe(step.arguments)}
                </summary>
                <pre>{step.result.length > 800 ? `${step.result.slice(0, 800)}…` : step.result}</pre>
              </details>
            </li>
          ))}
        </ol>
      )}
      {working && (
        <p className="muted">
          <span className="spinner" aria-hidden="true" /> {turn.steps.length > 0 ? 'Working…' : 'Thinking…'}
        </p>
      )}
      {turn.reply && (
        <>
          <p className="reply">
            {boldParts(turn.reply.reply).map((part, index) =>
              part.bold ? <strong key={index}>{part.text}</strong> : part.text,
            )}
          </p>
          {turn.reply.proposals.map((proposal) => (
            <ProposalCard key={proposal.proposal_id} proposal={proposal} />
          ))}
          {turn.reply.citations.length > 0 && (
            <p className="footnote">Sources: {turn.reply.citations.map(({ citation }) => citation).join('; ')}</p>
          )}
          <p className="footnote">
            {plural(turn.reply.usage.model_calls, 'model call')} · {plural(turn.reply.usage.tool_calls, 'tool call')} ·{' '}
            {plural(turn.reply.usage.input_tokens + turn.reply.usage.output_tokens, 'token')}
          </p>
        </>
      )}
      {turn.error && <p className="error">{turn.error}</p>}
    </div>
  )
}

function describe(args: Record<string, unknown>): string {
  return Object.entries(args)
    .map(([name, value]) => `${name}: ${Array.isArray(value) ? value.join(', ') : String(value)}`)
    .join(' · ')
}
