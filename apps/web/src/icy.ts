// The lab encoder emits 48 kHz MPEG-1 Layer III CBR, stereo, no tags or bit reservoir.
const FRAME = 960
const RATE = 320_000 / 8
const MIME = "audio/mpeg"
export type Airing = {sequence: number, version_id: string, airing_id: string}
export type Station = string
export type Target = Readonly<Airing & {station_id: Station, position_ms?:number, selection: "history" | "cursor"}>
type Boundary = {time: number, marker?: Airing}

function header(bytes: Uint8Array, i: number) {
  return bytes[i] === 255 && bytes[i+1] === 251 && bytes[i+2] === 228 && (bytes[i+3] >> 6) !== 3
}

function join(a: Uint8Array, b: Uint8Array) {
  const result = new Uint8Array(a.length + b.length)
  result.set(a)
  result.set(b,a.length)
  return result
}

function parseMarker(block: Uint8Array): Airing | undefined {
  const match = /(?:^|;)StreamTitle='([1-9]\d{0,14})-([A-Za-z0-9_-]{1,128})-([a-f0-9]{32})';/
    .exec(new TextDecoder().decode(block))
  if (!match) return
  return {sequence: Number(match[1]), version_id: match[2], airing_id: match[3]}
}

export function sameAiring(a?: Airing, b?: Airing) {
  return !!a && !!b && a.sequence === b.sequence && a.version_id === b.version_id && a.airing_id === b.airing_id
}

export function validAiring(row: Airing) {
  return !!row && Number.isSafeInteger(row.sequence) && row.sequence > 0 &&
    typeof row.version_id === "string" && row.version_id.trim().length > 0 &&
    Array.from(row.version_id).length <= 128 && !row.version_id.includes("\0") &&
    typeof row.airing_id === "string" && /^[a-f0-9]{32}$/.test(row.airing_id)
}

export class IcyTimeline {
  private wire = new Uint8Array()
  private partial = new Uint8Array()
  private bytes = 0
  private marks: Boundary[] = []
  readonly guard: number

  constructor(private interval: number) {
    if (!Number.isInteger(interval) || interval < FRAME * 2 || interval > RATE) {
      throw new Error("Missing or unsupported icy-metaint")
    }
    this.guard = (interval + FRAME) / RATE
  }

  // Hold a complete ICY interval until its length byte AND its metadata have arrived.
  *feed(chunk: Uint8Array) {
    const data = join(this.wire,chunk)
    let start = 0
    while (start + this.interval < data.length) {
      const end = start + this.interval
      const next = end + 1 + data[end] * 16
      if (next > data.length) break
      let payload = join(this.partial, data.subarray(start,end))
      if (!this.bytes) {
        // A live join can land in the middle of a frame. Verify two headers in succession.
        const skip = payload.findIndex((_, i) => header(payload,i) && header(payload,i+FRAME))
        if (skip < 0 || skip >= FRAME) throw new Error("Unaligned MP3")
        payload = payload.slice(skip)
      }
      const length = payload.length - payload.length % FRAME
      for (let i=0; i<length; i+=FRAME) {
        if (!header(payload,i)) throw new Error("Unexpected MP3 profile")
      }
      this.partial = payload.slice(length)
      this.bytes += length
      if (data[end]) {
        const marker = parseMarker(data.subarray(end+1,next))
        const previous = this.marks.at(-1)?.marker
        if (!sameAiring(marker, previous)) {
          if (previous && marker && marker.sequence <= previous.sequence) throw new Error("Stale ICY")
          this.marks.push({time:(this.bytes + this.partial.length) / RATE, marker})
          if (this.marks.length > 64) this.marks.shift()
        }
      }
      start = next
      yield payload.slice(0,length)
    }
    this.wire = data.slice(start)
  }

  elapsed(seconds: number) {
    // The first ICY title after tuning in has no reliable starting position.
    // Only a measured transition between two consecutive entries starts the clock.
    const marker = this.at(seconds)
    if (!marker) return
    const i = this.marks.findIndex(point => sameAiring(point.marker, marker))
    if (i <= 0 || this.marks[i-1].marker?.sequence !== marker.sequence - 1) return
    return Math.max(0, Math.round((seconds - this.marks[i].time) * 1000))
  }

  at(seconds: number, clipDuration?: number) {
    if (!Number.isFinite(seconds) || seconds < 0 || seconds >= this.bytes / RATE) return
    let current: Boundary | undefined
    for (const mark of this.marks) {
      if (Math.abs(mark.time - seconds) <= this.guard) return
      if (mark.time > seconds) break
      current = mark
    }
    // Only apply a known duration for the corresponding clip.
    if (current && clipDuration && seconds - current.time >= clipDuration) return
    return current?.marker
  }
}

export function outputDelay(ctx?: AudioContext) {
  // Re-read device latency on each sample. AudioContext.currentTime is a different clock.
  const delay = (ctx?.baseLatency ?? 0) + (ctx?.outputLatency ?? 0)
  return Number.isFinite(delay) && delay > 0 ? delay : 0
}

export function outputPosition(audio: HTMLAudioElement, ctx?: AudioContext) {
  if (audio.paused || audio.seeking || audio.readyState < 2 || (ctx && ctx.state !== "running")) return
  return audio.currentTime - outputDelay(ctx) * audio.playbackRate
}

function update(buffer: SourceBuffer, signal: AbortSignal, operation: () => void) {
  return new Promise<void>((resolve, reject) => {
    signal.throwIfAborted()
    function done(event: Event) {
      buffer.removeEventListener("updateend",done)
      buffer.removeEventListener("error",done)
      signal.removeEventListener("abort",done)
      if (event.type === "updateend") resolve()
      else reject(new Error("SourceBuffer interrupted"))
    }
    operation()
    buffer.addEventListener("updateend",done)
    buffer.addEventListener("error",done)
    signal.addEventListener("abort",done)
  })
}

export function supportsIcy() {
  return !!window.MediaSource?.isTypeSupported?.(MIME) && !!window.ReadableStream
    && typeof URL.createObjectURL === "function"
}

export function connectIcy(audio: HTMLAudioElement, path: string, fallback: () => void) {
  const controller = new AbortController()
  const {signal} = controller
  const media = new MediaSource()
  const url = URL.createObjectURL(media)
  let timeline: IcyTimeline | undefined
  async function pump() {
    const buffer = media.addSourceBuffer(MIME)
    media.duration = Infinity
    const response = await fetch(path, {
      headers: {"Icy-MetaData":"1"}, cache:"no-store", redirect:"error", signal
    })
    if (!response.ok || !response.body) throw new Error("Stream unavailable")
    timeline = new IcyTimeline(Number(response.headers.get("icy-metaint")))
    const reader = response.body.getReader()
    try {
      while (!signal.aborted) {
        const {done, value} = await reader.read()
        if (done) throw new Error("Stream ended")
        for (const frames of timeline.feed(value)) {
          if (buffer.buffered.length && audio.currentTime - buffer.buffered.start(0) > 30) {
            await update(buffer,signal,() => buffer.remove(0,audio.currentTime - 10))
          }
          await update(buffer,signal,() => buffer.appendBuffer(frames))
        }
      }
    } finally { reader.releaseLock() }
  }
  media.addEventListener("sourceopen", () => {
    pump().catch(() => { if (!signal.aborted) fallback() })
  }, {once:true,signal})
  audio.src = url
  return {
    at: (seconds: number, clipDuration?: number) => timeline?.at(seconds,clipDuration),
    elapsed: (seconds: number) => timeline?.elapsed(seconds),
    close: () => { controller.abort(); URL.revokeObjectURL(url) }
  }
}
