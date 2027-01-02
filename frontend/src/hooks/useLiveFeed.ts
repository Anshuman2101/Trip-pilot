import { useEffect, useReducer, useState } from 'react'
import { errorText, getJson } from '../api'
import { emptyFeed, type FeedReducer } from '../lib/live'

export interface LiveFeed<S> {
  state: S | null
  live: boolean
  error: string | null
}

/**
 * A snapshot plus live changes (lib/live.ts): opens the SSE stream, then loads the snapshot, again
 * after every reconnection. Closes the stream once `done` says nothing more will change: a browser
 * allows only 6 open HTTP/1.1 connections per site, shared by all its tabs.
 * To watch something else, remount the component (give it a `key`).
 */
export function useLiveFeed<S, C>(
  streamUrl: string,
  snapshotUrl: string,
  eventName: string,
  reducer: FeedReducer<S, C>,
  done?: (state: S) => boolean,
): LiveFeed<S> {
  const [feed, dispatch] = useReducer(reducer, undefined, emptyFeed<S, C>)
  const [connected, setConnected] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const finished = feed.state !== null && done !== undefined && done(feed.state)

  useEffect(() => {
    if (finished) return
    const source = new EventSource(streamUrl)
    let connection = 0
    let closed = false
    source.onopen = () => {
      const current = ++connection
      setConnected(true)
      dispatch({ type: 'connected' })
      getJson<S>(snapshotUrl).then(
        (state) => {
          if (closed || current !== connection) return // a newer connection loads its own snapshot
          setError(null)
          dispatch({ type: 'snapshot', state })
        },
        (e: unknown) => {
          if (!closed && current === connection) setError(errorText(e))
        },
      )
    }
    source.onerror = () => {
      setConnected(false)
      // While CONNECTING the browser retries by itself; CLOSED means the server refused the stream.
      if (source.readyState === EventSource.CLOSED) setError('Live updates stopped. Reload the page to try again.')
    }
    source.addEventListener(eventName, (event: MessageEvent<string>) => {
      dispatch({ type: 'change', change: JSON.parse(event.data) as C })
    })
    return () => {
      closed = true
      source.close()
    }
  }, [streamUrl, snapshotUrl, eventName, finished])

  return { state: feed.state, live: connected && !finished, error }
}
