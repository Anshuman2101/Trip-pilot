import { BookingPanel } from './components/BookingPanel'
import { ChatPanel } from './components/ChatPanel'

export default function App() {
  return (
    <div className="app">
      <header className="topbar">
        <span className="brand">
          <img src="/favicon.svg" alt="" width={30} height={30} /> TripPilot
        </span>
        <span className="muted">Book it yourself or ask the assistant. Seat maps update live.</span>
      </header>
      <main className="columns">
        <BookingPanel />
        <ChatPanel />
      </main>
      <footer>
        A portfolio project: simulated airlines, test cards, no real bookings ·{' '}
        <a href="/docs" target="_blank" rel="noopener">
          API docs
        </a>{' '}
        ·{' '}
        <a href="https://github.com/Anshuman2101/Trip-pilot" target="_blank" rel="noopener">
          Source code
        </a>
      </footer>
    </div>
  )
}
