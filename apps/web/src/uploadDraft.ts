// One draft in the signed-in account's current Mini App tab. Files, links, consent and sessions stay out.
export type UploadDraft = {
  artist: string, title: string, genre: string, style: string, city: string,
  bpm: string, key: string, customKey: string, instrumental: string, released: string,
  cover: string | null, composers: string[], lyricists: string[], performers: string[],
  attemptId?: string
}

const namespace = "zrd.upload-draft.v1."
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i
const accountKey = (value: string | undefined) => value && /^[a-zA-Z0-9_-]{1,128}$/.test(value)
  ? namespace + value : undefined

function safeText(value: unknown, limit: number) {
  // Avoid saving accidental URLs, contact details or control characters in required fields.
  return typeof value === "string" && !/[\u0000-\u001f]|https?:\/\/|(?:^|\s)@\w|\S@\S/iu.test(value)
    ? value.slice(0, limit) : ""
}

function clean(data: Partial<UploadDraft>): UploadDraft {
  const names = (value: unknown) => Array.isArray(value) ? value.slice(0, 12).map(name => safeText(name, 160)) : []
  return {
    artist:safeText(data.artist,160), title:safeText(data.title,160),
    genre:safeText(data.genre,80), style:safeText(data.style,80), city:safeText(data.city,128),
    bpm:safeText(data.bpm,20), key:safeText(data.key,80), customKey:safeText(data.customKey,80),
    instrumental:safeText(data.instrumental,3), released:safeText(data.released,3),
    cover:typeof data.cover === "string" && (data.cover === "standard" || uuid.test(data.cover)) ? data.cover : null,
    composers:names(data.composers), lyricists:names(data.lyricists), performers:names(data.performers),
    attemptId:typeof data.attemptId === "string" && uuid.test(data.attemptId) ? data.attemptId : undefined,
  }
}

export function readUploadDraft(account: string | undefined): UploadDraft | undefined {
  const key = accountKey(account)
  if (!key) return
  try {
    const stored = sessionStorage.getItem(key)
    if (!stored || stored.length > 12_000) return
    const parsed: unknown = JSON.parse(stored)
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return clean(parsed)
  } catch { /* The form also works when WebView storage is unavailable. */ }
}

export function writeUploadDraft(account: string | undefined, draft?: UploadDraft) {
  const key = accountKey(account)
  if (!key) return
  try {
    if (draft) sessionStorage.setItem(key, JSON.stringify(clean(draft)))
    else sessionStorage.removeItem(key)
  } catch { /* The form retains values in memory if WebView storage is unavailable. */ }
}
