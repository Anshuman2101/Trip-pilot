/**
 * A live view: a snapshot from the API, plus the changes streamed since.
 *
 * The stream opens first and the snapshot loads second, so no change can slip in between.
 * Changes that arrive while the snapshot loads wait, then apply on top of it, in order.
 * Nothing missed while disconnected is replayed, so every (re)connection reloads the snapshot.
 */
export interface Feed<S, C> {
  state: S | null // null until the first snapshot
  waiting: boolean // a snapshot is loading: changes wait in `early`
  early: C[]
}

export type FeedAction<S, C> =
  | { type: 'connected' }
  | { type: 'snapshot'; state: S }
  | { type: 'change'; change: C }

export type FeedReducer<S, C> = (feed: Feed<S, C>, action: FeedAction<S, C>) => Feed<S, C>

export function emptyFeed<S, C>(): Feed<S, C> {
  return { state: null, waiting: true, early: [] }
}

export function feedReducer<S, C>(apply: (state: S, change: C) => S): FeedReducer<S, C> {
  return (feed, action) => {
    switch (action.type) {
      case 'connected': // keep showing the old state until the new snapshot arrives
        return { ...feed, waiting: true, early: [] }
      case 'snapshot':
        return { state: feed.early.reduce(apply, action.state), waiting: false, early: [] }
      case 'change':
        if (feed.waiting) return { ...feed, early: [...feed.early, action.change] }
        return feed.state === null ? feed : { ...feed, state: apply(feed.state, action.change) }
    }
  }
}
