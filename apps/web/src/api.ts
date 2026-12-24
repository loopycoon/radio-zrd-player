export type Me = { role: string, city_id: string | null, group_beta?: boolean, profile_ready?:boolean }
export type City = { id: string, canonical_name: string, region_name: string }
export type Value = string | boolean | number
export type Values = Record<string, Value>
export type Config = { revision: number, labels: Record<string, string>, values: Values, time_zones?: Record<string,string> }
export type Revision = {
  revision: number, created_at: string, change_reason: string, diff: Record<string, [Value, Value]>
}

declare global {
  interface Window {
    TelegramWebviewProxy?: {postEvent(event: string, data: string): void}
    webkit?: {messageHandlers?: {performAction?: {
      postMessage(data: {eventName: string, eventData: string}): void
    }}}
    Telegram?: {WebApp?: {
      initData: string, ready(): void, expand(): void, openTelegramLink?(url: string): void
    }}
  }
}

export class RequestError extends Error {
  constructor(public status: number, message: string, public retryAfter?: number, public code?: string,
              public requestId?: string) { super(message) }
}

const errors: Record<string, string> = {
  professional_profile_required: "Опубликуйте профессиональную карточку. Укажите имя и жанр или специальность.",
  invalid_profession: "Выберите доступную специальность.",
  invalid_position: "Укажите момент в пределах длительности записи.",
  editorial_unavailable: "Редакционная подборка пока недоступна.",
  moderated_material: "Материал скрыт модерацией. В личном кабинете можно посмотреть причину и подать апелляцию.",
  stale_revision: "Настройки уже изменились. Загрузите актуальную версию и проверьте значения.",
  rotation_sum: "Сумма долей ротации должна быть равна 100%.",
  duration_size_conflict: "Длительность при заданном битрейте превышает лимит размера файла.",
  storage_limit: "Размер превышает технический лимит хранилища.",
  invalid_setting: "Недопустимое значение параметра.",
  no_changes: "Эта версия совпадает с текущими настройками.",
  wrong_airing: "Сервер не подтвердил этот эфир. Выберите его заново из истории.",
  broadcast_unavailable: "Нет связи со станцией. Повторите после восстановления эфира.",
  idempotency_conflict: "С этим номером уже получен другой запрос. Проверьте отклики в истории эфиров.",
  self_vote: "Нельзя голосовать за свой трек.",
  vote_changed: "Оценка уже изменилась. Откройте отзывы ещё раз.",
  vote_locked: "Изменение оценки этой версии недоступно.",
  city_required: "Чтобы оставить отклик, выберите город.",
  invalid_comment: "Комментарий не отвечает текущим требованиям к отзыву.",
  image_size: "Изображение превышает допустимый размер.",
  invalid_cover: "Выберите корректное изображение JPG, PNG или WebP.",
  image_quota: "Лимит изображений исчерпан. Повторите позже.",
  studio_unavailable: "Студия временно недоступна.",
  version_migration: "Приём новых версий трека пока не включён.",
}

export function explain(err: unknown) {
  if (!(err instanceof RequestError)) return "Нет связи с сервером. Повторите попытку."
  if (err.status === 401) return "Сессия истекла. Откройте приложение заново."
  if (err.status === 403) return "Доступ к настройкам закрыт."
  return err.message
}

// Never display raw Telegram input, HTTP text or exception messages at sign-in.
export function loginError(error: unknown) {
  if (error instanceof RequestError) {
    if (error.status === 401) return "Срок входа истёк или подпись Telegram недействительна. Заново откройте Mini App в Telegram."
    if (error.status === 403) return "Для этого аккаунта закрытый тест недоступен. Проверьте аккаунт Telegram и попросите владельца проверить список тестировщиков."
    if (error.status === 429) return "Слишком много попыток. Откройте приложение через " + (error.retryAfter ?? 60) + " с."
    if (error.code === "invalid_response") return "Сервер не подтвердил вход. Откройте приложение заново."
    if (error.status >= 500) return "Сервер RADIO ZRD временно недоступен. Откройте приложение чуть позже."
    return "Данные Telegram отсутствуют или недействительны. Откройте приложение кнопкой RADIO ZRD в личном чате с ботом."
  }
  if ((error instanceof Error || error instanceof DOMException) && (error.name === "TimeoutError" || error.name === "AbortError"))
    return "Сервер не ответил вовремя. Откройте приложение заново."
  return "Нет связи с сервером. Проверьте интернет и заново откройте приложение."
}

// Older Telegram WebViews support AbortController but not AbortSignal.timeout.
function timeout(ms = 12000) {
  if (typeof AbortSignal.timeout === "function") return AbortSignal.timeout(ms)
  const controller = new AbortController()
  setTimeout(() => controller.abort(), ms)
  return controller.signal
}

export const MEMBERSHIP_TIMEOUT_MS = 21000

function supportId(value: unknown) {
  if (typeof value === "string" && value.length === 36 &&
      /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value))
    return value
}

async function exchange<T>(path: string, method: string, data?: object, token?: string, signal?: AbortSignal) {
  // The retag worker retrieves and verifies the stored MP3 before reading ID3.
  const publication = method === "POST" && /^studio\/(edits\/[^/]+\/publish|publications\/[^/]+\/(decision|preview))$/.test(path)
  const preview = method === "POST" && /^studio\/(edits|retag)\/[^/]+\/preview$/.test(path)
  // A cold waveform can require a verified Telegram download plus up to 15s of decoding.
  const waveform = method === "GET" && /^music\/versions\/[^/]+\/peaks$/.test(path)
  const response = await fetch("/api/v1/" + path, {
    method, redirect: "error", cache: "no-store", referrerPolicy: "same-origin",
    signal: signal ?? timeout(path.startsWith("auth/") ? MEMBERSHIP_TIMEOUT_MS : publication ? 120000 : waveform ? 75000 : preview ? 70000 : 12000),
    headers: {
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...(data ? { "Content-Type": "application/json" } : {})
    },
    body: data ? JSON.stringify(data) : undefined
  })
  const body = await response.json().catch(() => undefined)
  const error = body?.error
  const requestId = supportId(response.headers.get("X-Request-ID")) ?? supportId(error?.request_id)
  if (!response.ok) {
    const pause = Number(response.headers.get("Retry-After") ?? error?.retry_after)
    throw new RequestError(response.status,
      errors[error?.code] ?? error?.message ?? "Запрос отклонён. Повторите попытку.",
      Number.isSafeInteger(pause) && pause > 0 ? pause : undefined, error?.code, requestId)
  }
  return {body:body as T, requestId}
}

export function client(token?: string) {
  return async function api<T>(path: string, method = "GET", data?: object): Promise<T> {
    return (await exchange<T>(path, method, data, token)).body
  }
}

export type Transfer = { id: string, audio: File, rights?: string }
type Upload = (data: Transfer, signal: AbortSignal, progress: (value: number) => void) => Promise<unknown>
export type ArtworkKind = "cover" | "avatar" | "profile" | "project"
export type Artwork = { id: string, size: number, thumb_size: number }
type ArtworkUpload = (kind: ArtworkKind, file: Blob, signal: AbortSignal,
                      progress: (value: number) => void) => Promise<Artwork>

// Unlike fetch, XHR reports bytes actually transferred on mobile WebViews. Never send
// credentials to a URL from a metadata field.
function transfer<T>(token: string, path: string, type: string, body: Blob, signal: AbortSignal,
                     progress: (value: number) => void, rights?:string): Promise<T> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(new DOMException("Aborted", "AbortError"))
    const xhr = new XMLHttpRequest()
    xhr.open("PUT", path)
    xhr.timeout = 300000
    xhr.responseType = "json"
    xhr.setRequestHeader("Authorization", "Bearer " + token)
    xhr.setRequestHeader("Content-Type", type)
    if (rights) xhr.setRequestHeader("X-ZRD-Material-Rights",rights)
    const abort = () => xhr.abort()
    const network = () => reject(new RequestError(0, "Связь прервалась. Результат загрузки пока неизвестен."))
    xhr.upload.onprogress = e => {
      if (e.lengthComputable && e.total > 0) progress(Math.min(100, Math.floor(e.loaded * 100 / e.total)))
    }
    xhr.onload = () => {
      if (xhr.responseURL && xhr.responseURL !== new URL(path, location.origin).href) return network()
      if (xhr.status >= 200 && xhr.status < 300) return resolve(xhr.response)
      const error = xhr.response?.error
      reject(new RequestError(xhr.status, error?.message || "Сервер отклонил файл.", undefined, error?.code))
    }
    xhr.ontimeout = xhr.onerror = network
    xhr.onabort = () => reject(new DOMException("Aborted", "AbortError"))
    xhr.onloadend = () => signal.removeEventListener("abort", abort)
    signal.addEventListener("abort", abort, {once:true})
    xhr.send(body)
  })
}

export function uploader(token: string): Upload {
  return (data, signal, progress) => {
    if (!/^[a-zA-Z0-9_-]{1,128}$/.test(data.id))
      return Promise.reject(new RequestError(422, "Неизвестный адрес загрузки."))
    return transfer(token, "/api/v1/uploads/" + data.id + "/audio", "audio/mpeg",
      data.audio, signal, progress, data.rights)
  }
}

function artworkUploader(token: string): ArtworkUpload {
  return (kind, file, signal, progress) => {
    if (!["cover","avatar","profile","project"].includes(kind) ||
        !["image/jpeg","image/png","image/webp"].includes(file.type))
      return Promise.reject(new RequestError(422, "Выберите JPG, PNG или WebP."))
    return transfer(token, "/api/v1/studio/images/" + kind, file.type, file, signal, progress)
  }
}

// Release Telegram's loading screen even if the SDK or login is unavailable.
// The native bridge receives only UI events, never the launch payload.
export function showWebView() {
  const app = window.Telegram?.WebApp
  for (const action of ["ready", "expand"] as const) {
    try {
      if (app) { app[action](); continue }
    } catch { /* Try the native bridge on incomplete SDKs. */ }
    const eventType = "web_app_" + action
    try {
      const proxy = window.TelegramWebviewProxy
      const external = window.external as {notify?(message: string): void} | undefined
      const message = JSON.stringify({eventType, eventData: {}})
      const apple = window.webkit?.messageHandlers?.performAction
      if (typeof proxy?.postEvent === "function") proxy.postEvent(eventType, "{}")
      else if (typeof apple?.postMessage === "function") apple.postMessage({eventName:eventType,eventData:"{}"})
      else if (external?.notify) external.notify(message)
      else if (window.parent !== window) window.parent.postMessage(message, "https://web.telegram.org")
    } catch { /* A missing host must not hide an error or interrupt sign-in. */ }
  }
}

function telegram() {
  if (location.pathname !== "/closed/") showWebView()
  const sdk = window.Telegram?.WebApp?.initData
  const values = new URLSearchParams(location.hash.slice(1)).getAll("tgWebAppData")
  if (!values.length && sdk) return sdk
  if (values.length) history.replaceState(null, "", location.pathname + location.search)
  const raw = values[0]
  if (values.length !== 1 || !raw || raw.length > 16384 || (sdk && sdk !== raw))
    throw new RequestError(400, "Закройте приложение и откройте его кнопкой RADIO ZRD в личном чате с ботом.")
  // Decode the outer fragment once. Only the server verifies this signature
  // and decides the identity, role and membership using the original string.
  const hashes = new URLSearchParams(raw).getAll("hash")
  if (hashes.length !== 1 || !/^[0-9a-f]{64}$/.test(hashes[0]))
    throw new RequestError(400, "Не получена подпись Telegram. Откройте Mini App заново.")
  return raw
}

export type Community = {label: string, invite_url: string | null, member: boolean | null, kind?: "channel"}
type Challenge = {
  membership_required: true, check_token: string, membership_state: "missing" | "unavailable",
  communities: [Community] | [Community, Community], retry_after: number | null
}
export type MembershipGate = Challenge & {lab: boolean, requestId?: string}
type AuthResponse = Challenge | {access_token: string, me: Me, account_id: string}

export async function launch(): Promise<Session | MembershipGate> {
  if (location.pathname === "/closed/") {
    const init_data = telegram()
    const response = await exchange<AuthResponse>("auth/telegram", "POST", {init_data})
    return authorize(response.body, false, response.requestId)
  }
  const result = await fetch("/lab/launch", {
    redirect: "error", cache: "no-store", signal: timeout()
  })
  if (!result.ok && result.status !== 404) throw new RequestError(503, "Стенд недоступен.")
  const init_data = result.ok ? (await result.json()).init_data : telegram()
  if (!init_data) throw new RequestError(400, "Отсутствуют данные входа.")
  const response = await exchange<AuthResponse>("auth/telegram", "POST", {init_data})
  return authorize(response.body, result.ok, response.requestId)
}

export async function checkMembership(gate: MembershipGate, signal: AbortSignal): Promise<Session | MembershipGate> {
  const response = await exchange<AuthResponse>("auth/membership", "POST", {check_token:gate.check_token}, undefined, signal)
  return authorize(response.body, gate.lab, response.requestId)
}

function authorize(data: AuthResponse, lab: boolean, requestId?: string): Session | MembershipGate {
  const invalid = () => new RequestError(502, "Сервер не подтвердил вход. Откройте приложение заново.",
    undefined, "invalid_response", requestId)
  if (!data || typeof data !== "object") throw invalid()
  if ("membership_required" in data) {
    if (data.membership_required !== true || typeof data.check_token !== "string" ||
        !data.check_token.trim() || !["missing","unavailable"].includes(data.membership_state) ||
        !Array.isArray(data.communities) || ![1,2].includes(data.communities.length) ||
        data.communities.some(row => !row || typeof row.label !== "string" || !row.label.trim() ||
          (row.kind !== undefined && row.kind !== "channel") ||
          (row.member !== null && typeof row.member !== "boolean")) ||
        (data.retry_after != null && (!Number.isSafeInteger(data.retry_after) || data.retry_after < 0))) {
      throw invalid()
    }
    return {membership_required:true, check_token:data.check_token, lab, requestId,
      membership_state:data.membership_state, communities:data.communities, retry_after:data.retry_after}
  }
  const {access_token, me, account_id} = data
  if (typeof access_token !== "string" || !access_token || !me || typeof me.role !== "string") throw invalid()
  async function audio(url: string, signal: AbortSignal) {
    if (!/^\/api\/v1\/(?:music\/audio\/[a-z0-9-]{1,128}|moderation\/tracks\/[a-z0-9_-]{1,128}\/audio)$/i.test(url))
      throw new Error("bad media reference")
    const response = await fetch(url, { signal, redirect: "error", cache: "no-store", referrerPolicy: "no-referrer",
      headers: {Authorization: "Bearer " + access_token} })
    if (!response.ok || response.headers.get("content-type")?.split(";")[0] !== "audio/mpeg")
      throw new RequestError(response.status, "Аудио недоступно.")
    return response.blob()
  }
  return { api: client(access_token), lab, me, accountId: account_id, audio, upload: uploader(access_token),
    uploadArtwork: artworkUploader(access_token) }
}

export type Session = {
  api: ReturnType<typeof client>, lab: boolean, me: Me, accountId?: string,
  audio?: (url: string, signal: AbortSignal) => Promise<Blob>
  upload?: Upload, uploadArtwork?: ArtworkUpload
}
