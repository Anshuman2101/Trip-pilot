import { describe, expect, it } from 'vitest'
import { boldParts, clockTime, countdown, duration, localDate, plural } from './format'

describe('formatting', () => {
  it('shows the schedule time as written, in any browser time zone', () => {
    expect(clockTime('2027-01-08T06:35:00Z')).toBe('06:35')
  })

  it('shows a flight duration in hours and minutes', () => {
    expect(duration('2027-01-08T06:35:00Z', '2027-01-08T07:55:00Z')).toBe('1h 20m')
  })

  it('counts down in minutes and seconds, never below zero', () => {
    expect(countdown(600_000)).toBe('10:00')
    expect(countdown(65_000)).toBe('1:05')
    expect(countdown(1)).toBe('0:01')
    expect(countdown(-5_000)).toBe('0:00')
  })

  it('adds days across month ends', () => {
    expect(localDate(new Date(2027, 0, 31), 1)).toBe('2027-02-01')
  })

  it('splits **bold** words out of a reply, leaving everything else plain text', () => {
    expect(boldParts('Held **1A** on **TP105**.')).toEqual([
      { text: 'Held ', bold: false },
      { text: '1A', bold: true },
      { text: ' on ', bold: false },
      { text: 'TP105', bold: true },
      { text: '.', bold: false },
    ])
    expect(boldParts('<b>not html</b> 2 ** 3')).toEqual([{ text: '<b>not html</b> 2 ** 3', bold: false }])
  })

  it('turns list markers at line starts into bullets', () => {
    expect(boldParts('Options:\n* **Refund:** yes\n- Change: no')).toEqual([
      { text: 'Options:\n• ', bold: false },
      { text: 'Refund:', bold: true },
      { text: ' yes\n• Change: no', bold: false },
    ])
  })

  it('pluralises counts', () => {
    expect([plural(1, 'tool call'), plural(2, 'tool call'), plural(12345, 'token')]).toEqual([
      '1 tool call',
      '2 tool calls',
      '12,345 tokens',
    ])
  })
})
