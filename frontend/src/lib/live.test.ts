import { describe, expect, it } from 'vitest'
import { emptyFeed, feedReducer, type Feed, type FeedAction } from './live'

// State: the list of changes applied so far, so the tests see exactly what was applied, in which order.
const reducer = feedReducer<string[], string>((state, change) => [...state, change])

function run(...actions: FeedAction<string[], string>[]): Feed<string[], string> {
  return actions.reduce(reducer, emptyFeed<string[], string>())
}

describe('a live feed', () => {
  it('applies changes that arrived while the snapshot loaded on top of it, in order', () => {
    const feed = run(
      { type: 'connected' },
      { type: 'change', change: 'held 14A' },
      { type: 'change', change: 'booked 14A' },
      { type: 'snapshot', state: ['snapshot'] },
    )
    expect(feed.state).toEqual(['snapshot', 'held 14A', 'booked 14A'])
    expect(feed.waiting).toBe(false)
  })

  it('shows nothing before the first snapshot', () => {
    expect(run({ type: 'connected' }, { type: 'change', change: 'held 14A' }).state).toBeNull()
  })

  it('applies changes at once after the snapshot', () => {
    const feed = run({ type: 'connected' }, { type: 'snapshot', state: ['snapshot'] }, { type: 'change', change: 'free 14A' })
    expect(feed.state).toEqual(['snapshot', 'free 14A'])
  })

  it('after a reconnection keeps the old state until a new snapshot replaces it', () => {
    const before = run({ type: 'connected' }, { type: 'snapshot', state: ['old'] }, { type: 'change', change: 'held 1A' })
    const reconnected = [
      { type: 'connected' },
      { type: 'change', change: 'held 2B' },
    ] satisfies FeedAction<string[], string>[]
    const waiting = reconnected.reduce(reducer, before)
    expect(waiting.state).toEqual(['old', 'held 1A'])

    // The new snapshot includes whatever was missed while disconnected; nothing old is replayed.
    const after = reducer(waiting, { type: 'snapshot', state: ['new'] })
    expect(after.state).toEqual(['new', 'held 2B'])
  })
})
