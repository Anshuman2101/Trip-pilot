import { useEffect, useReducer, useState } from 'react'
import { errorText, getJson } from '../api'
import { emptyFeed, type FeedReducer } from '../lib/live'

export interface LiveFeed<S> {
  state: S | null
  live: boolean
  error: string | null
}

const RETRY_MS = 3000 // the same wait the server asks EventSource for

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
    let source: EventSource
    let timer: ReturnType<typeof setTimeout> | undefined
    let connection = 0
    let closed = false

    function reopenLater() {
      source.close()
      setConnected(false)
      clearTimeout(timer)
      timer = setTimeout(open, RETRY_MS)
    }

    function open() {
      source = new EventSource(streamUrl)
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
            if (closed || current !== connection) return
            setError(errorText(e))
            reopenLater()
          },
        )
      }
      source.onerror = () => {
        setConnected(false)
        // EventSource retries a dropped stream by itself, but gives up after an HTTP error such as 504.
        if (source.readyState === EventSource.CLOSED) reopenLater()
      }
      source.addEventListener(eventName, (event: MessageEvent<string>) => {
        dispatch({ type: 'change', change: JSON.parse(event.data) as C })
      })
    }

    open()
    return () => {
      closed = true
      clearTimeout(timer)
      source.close()
    }
  }, [streamUrl, snapshotUrl, eventName, finished])

  return { state: feed.state, live: connected && !finished, error }
}
