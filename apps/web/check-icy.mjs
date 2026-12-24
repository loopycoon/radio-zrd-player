// Optional read-only check on the running synthetic preview. No feedback or auth requests.
import { IcyTimeline, sameAiring } from "./src/icy.ts"

const root = "http://127.0.0.1:8781"
const options = {signal: AbortSignal.timeout(20000), redirect: "error"}
const response = await fetch(root + "/radio/test-a", {
  ...options, headers: {"Icy-MetaData":"1"}
})
if (!response.ok) throw new Error("No running preview")
const interval = Number(response.headers.get("icy-metaint"))
const timeline = new IcyTimeline(interval)
const reader = response.body.getReader()
let bytes = 0
try {
  while (bytes < 10.5 * 40000) {
    const {value, done} = await reader.read()
    if (done) throw new Error("Unexpected end")
    for (const part of timeline.feed(value)) bytes += part.length
  }
} finally {
  await reader.cancel()
}
const status = await fetch(root + "/lab/on-air", options)
const station = (await status.json())["test-a"]
const matched = new Set()
for (let time = 0; time < bytes / 40000; time += 0.08) {
  const marker = timeline.at(time, station.duration_seconds)
  if (!marker) continue
  if (!station.history.some(event => sameAiring(event,marker))) throw new Error("ID mismatch")
  matched.add(marker.sequence + "-" + marker.version_id)
}
console.log({interval, bytes, matched:[...matched]})
if (matched.size < 2) throw new Error("No transition")
