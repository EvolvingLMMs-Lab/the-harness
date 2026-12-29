// An entry that repeats is one entry with one time: `first`, the first of its times. Moving one occurrence moves them all.
// The time it is given is always one to come, because a time in the past would come due at once.
const EVERY = { daily: 1, weekly: 7 } // days from one time to the next, at the same local time of day

const later = (seconds, days) => { const d = new Date(seconds * 1000); d.setDate(d.getDate() + days); return d.getTime() / 1000 }
const midnight = (seconds) => new Date(seconds * 1000).setHours(0, 0, 0, 0)

// The first of the times from `first` on that is after `now`.
export function upcoming(first, repeat, now) {
    const every = EVERY[repeat]
    let n = Math.max(0, Math.floor((now - first) / (every * 86400)) - 1) // a day can have an hour more or less
    while (later(first, n * every) <= now) n++
    return later(first, n * every)
}

// The time of the entry whose occurrence at `start` was put at `to`; its own `first` when that changes nothing: a day
// later is the same for what is there every day, and a week later for what is there every week.
export function movedSeries({ first, start, repeat }, to, now) {
    const days = Math.round((midnight(to) - midnight(start)) / 86400000) % EVERY[repeat]
    const from = new Date(start * 1000), at = new Date(to * 1000)
    if (!days && from.getHours() === at.getHours() && from.getMinutes() === at.getMinutes()) return first
    const moved = new Date(later(first, days) * 1000)
    moved.setHours(at.getHours(), at.getMinutes(), at.getSeconds(), 0)
    return upcoming(moved.getTime() / 1000, repeat, now)
}
