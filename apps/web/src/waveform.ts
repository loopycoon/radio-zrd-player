import type {Session} from "./api"

export const waveMessage = {
  loading:"Загружаем волну…",
  waiting:"Волна ещё строится. Проверим снова…",
  retrying:"Загрузка прервалась. Пробуем снова…",
  denied:"Нет доступа к волне этой записи",
  unavailable:"Для этой версии нет доступного аудио",
  decode:"Не удалось разобрать аудио",
  failed:"Не удалось загрузить волну"
}
export type WaveState = keyof typeof waveMessage | number[]
type Reply = {peaks:number[], state?:"busy"|"unavailable"|"decode_failed"}
type Api = Session["api"]

// A live player's playback ID changes after sync. Keep only the in-flight
// request across remounts, scoped to the authenticated client and version.
const pending = new WeakMap<Api,Map<string,Promise<Reply>>>()
function fetchPeaks(api:Api, version:string) {
  const requests = pending.get(api) ?? new Map<string,Promise<Reply>>()
  pending.set(api,requests)
  const active = requests.get(version)
  if (active) return active
  const request = api<Reply>("music/versions/"+encodeURIComponent(version)+"/peaks")
    .finally(()=>requests.delete(version))
  requests.set(version,request)
  return request
}

// Older servers return {peaks:[]} when another request owns the decoder slot.
const busyDelay = [1200,3000,6500,13000,24000,24000]
export function watchWave(api:Api, version:string, emit:(value:WaveState)=>void) {
  let stopped = false
  let timer:ReturnType<typeof setTimeout>|undefined
  let attempt = 0
  const started = Date.now()
  function later(reason:"waiting"|"retrying", delay:number) {
    if (attempt >= busyDelay.length || !Number.isFinite(delay) ||
        Date.now()-started+delay > 90000) {
      emit("failed")
      return
    }
    attempt++
    emit(reason)
    timer = setTimeout(load,delay)
  }
  async function load() {
    try {
      const reply = await fetchPeaks(api,version)
      if (stopped) return
      if (reply?.state==="unavailable") return emit("unavailable")
      if (reply?.state==="decode_failed") return emit("decode")
      const values = reply?.peaks
      if (!Array.isArray(values) || values.length>1024 ||
          !values.every(n=>Number.isInteger(n) && n>=0 && n<=255)) return emit("failed")
      if (values.length) return emit(values)
      later("waiting",busyDelay[attempt])
    } catch (error) {
      if (stopped) return
      const {status,retryAfter} = (error??{}) as {status?:number,retryAfter?:number}
      if (status===401 || status===403) return emit("denied")
      if (status===404) return emit("unavailable")
      if (status && status<500 && status!==408 && status!==429) return emit("failed")
      if (attempt>=3) return emit("failed")
      later("retrying",Math.max(busyDelay[attempt],(retryAfter || (status===429?5:0))*1000))
    }
  }
  emit("loading")
  void load()
  return ()=>{
    stopped = true
    clearTimeout(timer)
  }
}
