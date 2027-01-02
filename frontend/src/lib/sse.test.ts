import { describe, expect, it } from 'vitest'
import { SseParser } from './sse'

const STREAM =
  'retry: 3000\n: watching flight:TP105-20270108\n\n' +
  'event: step\ndata: {"tool": "search_flights"}\n\n' +
  ': keep-alive\n\n' +
  'event: reply\ndata: {"reply": "Done."}\n\n'

const EVENTS = [
  { event: 'step', data: '{"tool": "search_flights"}' },
  { event: 'reply', data: '{"reply": "Done."}' },
]

describe('SseParser', () => {
  it('reads named events and skips comments such as keep-alives', () => {
    expect(new SseParser().feed(STREAM)).toEqual(EVENTS)
  })

  it('gives the same events however the network splits the stream', () => {
    for (let cut = 0; cut <= STREAM.length; cut++) {
      const parser = new SseParser()
      expect([...parser.feed(STREAM.slice(0, cut)), ...parser.feed(STREAM.slice(cut))]).toEqual(EVENTS)
    }
  })

  it('accepts \\r\\n and \\r line endings, even a \\r\\n split between two pieces', () => {
    const parser = new SseParser()
    expect(parser.feed('event: a\r\ndata: 1\r')).toEqual([])
    expect(parser.feed('\n\r\nevent: b\rdata: 2\r\r')).toEqual([
      { event: 'a', data: '1' },
      { event: 'b', data: '2' },
    ])
  })

  it('gives the same events for \\r\\n line endings however the stream is split', () => {
    const crlf = STREAM.replaceAll('\n', '\r\n')
    for (let cut = 0; cut <= crlf.length; cut++) {
      const parser = new SseParser()
      expect([...parser.feed(crlf.slice(0, cut)), ...parser.feed(crlf.slice(cut))]).toEqual(EVENTS)
    }
  })

  it('joins data lines with newlines, and names an unnamed event "message"', () => {
    expect(new SseParser().feed('data: line 1\ndata: line 2\n\n')).toEqual([{ event: 'message', data: 'line 1\nline 2' }])
  })

  it('removes one space after the colon, no more', () => {
    expect(new SseParser().feed('data:x\n\ndata:  y\n\n')).toEqual([
      { event: 'message', data: 'x' },
      { event: 'message', data: ' y' },
    ])
  })

  it('sends nothing for an event without data, and forgets its name', () => {
    const parser = new SseParser()
    expect(parser.feed('event: step\n\n')).toEqual([])
    expect(parser.feed('data: {}\n\n')).toEqual([{ event: 'message', data: '{}' }])
  })

  it('waits for the blank line that ends an event', () => {
    const parser = new SseParser()
    expect(parser.feed('event: reply\ndata: {}\n')).toEqual([])
    expect(parser.feed('\n')).toEqual([{ event: 'reply', data: '{}' }])
  })
})
