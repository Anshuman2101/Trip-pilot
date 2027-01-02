export interface SseEvent {
  event: string
  data: string
}

/**
 * Reads a text/event-stream body piece by piece, by the rules EventSource follows
 * (https://html.spec.whatwg.org/multipage/server-sent-events.html#event-stream-interpretation).
 * The pieces can split anywhere, even between the \r and \n of one line ending.
 */
export class SseParser {
  private buffer = ''
  private eventName = ''
  private data: string[] = []
  private skipLineFeed = false // the last piece ended with \r: a \n starting the next one belongs to it

  feed(chunk: string): SseEvent[] {
    if (this.skipLineFeed && chunk !== '') {
      if (chunk.startsWith('\n')) chunk = chunk.slice(1)
      this.skipLineFeed = false
    }
    this.buffer += chunk
    const events: SseEvent[] = []
    const lineEnd = /\r\n|\n|\r/g
    let start = 0
    for (let match = lineEnd.exec(this.buffer); match !== null; match = lineEnd.exec(this.buffer)) {
      const event = this.line(this.buffer.slice(start, match.index))
      if (event !== null) events.push(event)
      start = lineEnd.lastIndex
    }
    this.skipLineFeed = start === this.buffer.length && this.buffer.endsWith('\r')
    this.buffer = this.buffer.slice(start)
    return events
  }

  private line(line: string): SseEvent | null {
    if (line === '') return this.dispatch()
    if (line.startsWith(':')) return null // a comment, e.g. a keep-alive
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    const value = colon === -1 ? '' : line.slice(colon + (line[colon + 1] === ' ' ? 2 : 1))
    if (field === 'event') this.eventName = value
    else if (field === 'data') this.data.push(value)
    // "id" and "retry" only matter to EventSource's reconnection; a fetch stream doesn't reconnect.
    return null
  }

  private dispatch(): SseEvent | null {
    const event = this.data.length === 0 ? null : { event: this.eventName || 'message', data: this.data.join('\n') }
    this.eventName = ''
    this.data = []
    return event
  }
}
