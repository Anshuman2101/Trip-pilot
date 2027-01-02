const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 })
const weekday = new Intl.DateTimeFormat('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })

export const formatInr = (amount: number) => rupees.format(amount)

export const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

/** Models mark words **like this**: split a reply into plain and bold parts (rendered as text, never HTML). */
export function boldParts(text: string): { text: string; bold: boolean }[] {
  return text
    .replace(/^[*-] /gm, '• ')
    .split(/\*\*(.+?)\*\*/g)
    .map((part, index) => ({ text: part, bold: index % 2 === 1 }))
    .filter((part) => part.text !== '')
}

export const plural = (count: number, word: string) => `${count.toLocaleString('en-IN')} ${word}${count === 1 ? '' : 's'}`

/** The schedule's clock time as written ("06:35"), without converting it to this browser's time zone. */
export const clockTime = (iso: string) => iso.slice(11, 16)

/** "Fri, 8 Jan", from the date part of the schedule. */
export const scheduleDay = (iso: string) => weekday.format(new Date(`${iso.slice(0, 10)}T00:00:00`))

export function duration(from: string, to: string): string {
  const minutes = Math.round((Date.parse(to) - Date.parse(from)) / 60_000)
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`
}

export function countdown(ms: number): string {
  const seconds = Math.max(0, Math.ceil(ms / 1000))
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

/** YYYY-MM-DD in this browser's time zone, `days` after `date`. */
export function localDate(date: Date, days = 0): string {
  const day = new Date(date.getFullYear(), date.getMonth(), date.getDate() + days)
  const month = String(day.getMonth() + 1).padStart(2, '0')
  return `${day.getFullYear()}-${month}-${String(day.getDate()).padStart(2, '0')}`
}
