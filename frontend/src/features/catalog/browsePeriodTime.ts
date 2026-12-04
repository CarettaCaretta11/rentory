const kstOffset = 9 * 60 * 60 * 1000
const halfHour = 30 * 60 * 1000
export const timeSlots = Array.from({ length: 48 }, (_, index) => {
  const hour = String(Math.floor(index / 2)).padStart(2, '0')
  return `${hour}:${index % 2 === 0 ? '00' : '30'}`
})

export type DateTimeDraft = { date: string; time: string }

export function toKstDraft(timestamp: string | null): DateTimeDraft {
  if (!timestamp || !/(?:Z|[+-]\d{2}:?\d{2})$/i.test(timestamp)) return { date: '', time: '' }
  const instant = Date.parse(timestamp)
  if (!Number.isFinite(instant)) return { date: '', time: '' }
  const local = new Date(instant + kstOffset).toISOString()
  return {
    date: local.slice(0, 10),
    time: local.endsWith(':00.000Z') ? local.slice(11, 16) : local.slice(11, -1),
  }
}

export function nextKstStart() {
  const boundary = Math.ceil(Date.now() / halfHour) * halfHour
  return toKstDraft(new Date(boundary).toISOString())
}

export function kstTimestamp(value: DateTimeDraft) {
  return `${value.date}T${value.time}:00+09:00`
}
