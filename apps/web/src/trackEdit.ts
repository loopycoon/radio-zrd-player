import { blankContributor, type Contributor, type Credits, type RecordingDetails } from "./TrackDetails"

type Core = {artist: string, title: string, genre: string, style: string}
type Fields = Omit<RecordingDetails, "previous_track">
export type PublicationStatus = "published" | "draft" | "pending" | "sending" | "uncertain" |
  "verifying" | "failed" | "rejected"
export type Edition = Core & {
  revision: number, has_draft: boolean, publication_available: boolean,
  max_image_bytes?: number, details?: Fields | null, published_revision?:number,
  status?:PublicationStatus, moderation_reason?:string | null, reason?:string | null
}

type Change = Partial<Core> & {details?: {[K in keyof Fields]?: Fields[K] | null}}

const yesNo = (value?: boolean) => value == null ? "" : value ? "yes" : "no"
const additional = (values: string[] | undefined, first: string) =>
  (values ?? []).filter(item => item.toLocaleLowerCase("ru") !== first.toLocaleLowerCase("ru"))
const creditGroup = (group?: Contributor[], name?: string | null) =>
  group?.map(member => ({name:member.name, links:{...member.links, other:member.links?.other ?? []}}))
    ?? (name ? [blankContributor(name)] : [])
const lines = (text: string) => text.split(/\r?\n/).map(entry => entry.trim()).filter(Boolean)
const same = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right)

export function editForm(source: Edition) {
  const d = source.details ?? {}
  return {
    artist:source.artist || "", title:source.title || "", genre:source.genre || "", style:source.style || "",
    version_label:d.version_label ?? "", city:d.city ?? "", album:d.album ?? "",
    collective:d.collective ?? "", remix:d.remix ?? "", label:d.label ?? "",
    vocalists:d.vocalists ?? [], subgenres:d.subgenres ?? [],
    description:d.description ?? "", release_date:d.release_date ?? "",
    genres:additional(d.genres,source.genre || ""), styles:additional(d.styles,source.style || ""),
    tags:d.tags ?? [], links:d.links?.join("\n") ?? "",
    instrumental:yesNo(d.instrumental), released:yesNo(d.released),
    bpm:d.bpm == null ? "" : String(d.bpm), bpm_state:d.bpm_state ?? (d.bpm != null ? "known" : ""),
    key:d.key ?? "", key_mode:d.key_mode ?? (d.key ? "notation" : ""),
    credits:{
      composers:creditGroup(d.credits?.composers,d.composer),
      lyricists:creditGroup(d.credits?.lyricists,d.lyricist),
      performers:creditGroup(d.credits?.performers)
    },
    cover:d.cover ?? "standard", rights_cover:false
  }
}

export type EditForm = ReturnType<typeof editForm>

function cleanCredits(group: Contributor[]) {
  return group.map(({name,links}) => ({name:name.trim(), links:{
    vk:links.vk?.trim() || null, telegram:links.telegram?.trim() || null,
    website:links.website?.trim() || null, other:links.other.map(link => link.trim()).filter(Boolean)
  }}))
}

// Sparse changes only. Opening a track from before Studio must never create
// missing credits, rights, a release date or even a default image in its record.
export function editChanges(original: EditForm, form: EditForm) {
  const change: Change = {}
  const details: NonNullable<Change["details"]> = {}
  let invalid = ""
  for (const key of ["artist","title","genre","style"] as const) {
    if (form[key].trim() !== original[key].trim()) {
      if (!form[key].trim() && (key === "title" || key === "artist")) invalid = "Введите исполнителя и название."
      change[key] = form[key].trim()
    }
  }
  for (const key of ["version_label","city","album","description","collective","remix","label"] as const) {
    if (form[key].trim() !== original[key].trim()) details[key] = form[key].trim()
  }
  for (const [main, extras] of [["genre","genres"],["style","styles"]] as const) {
    if (main in change || !same(original[extras],form[extras])) {
      const first = form[main].trim()
      if (!first && form[extras].length) invalid = "Укажите основной жанр или стиль."
      details[extras] = [first,...additional(form[extras],first)].filter(Boolean)
    }
  }
  for (const key of ["tags","subgenres","vocalists"] as const) {
    if (!same(original[key],form[key])) details[key] = form[key]
  }
  if (form.released !== original.released) details.released = form.released ? form.released === "yes" : null
  if (form.instrumental !== original.instrumental)
    details.instrumental = form.instrumental ? form.instrumental === "yes" : null
  if (form.release_date !== original.release_date) details.release_date = form.release_date || null
  if (form.links !== original.links) {
    details.links = lines(form.links)
    if (details.links.length > 8 || details.links.some(link => link.length > 256))
      invalid = "Укажите до 8 ссылок длиной до 256 символов каждая."
  }
  if (form.bpm_state !== original.bpm_state || form.bpm !== original.bpm) {
    details.bpm = form.bpm_state === "known" ? Number(form.bpm) : null
    details.bpm_state = form.bpm_state as Fields["bpm_state"] || null
    if (details.bpm !== null && !(details.bpm > 0 && details.bpm <= 999))
      invalid = "Укажите BPM от 0,01 до 999 или выберите другой вариант."
  }
  if (form.key_mode !== original.key_mode || form.key !== original.key) {
    details.key_mode = form.key_mode as Fields["key_mode"] || null
    if (form.key_mode === "manual" || form.key_mode === "notation" || form.key_mode === "camelot") {
      details.key = form.key.trim()
      if (!details.key) invalid = "Укажите тональность или выберите другой вариант."
    } else details.key = null
  }
  const credits: Partial<Credits> = {}
  for (const group of ["composers","lyricists","performers"] as const) {
    if (same(form.credits[group],original.credits[group])) continue
    const entries = cleanCredits(form.credits[group])
    if (entries.some(person => !person.name || person.links.other.length > 3))
      invalid = "Заполните имена участников и оставьте не более трёх дополнительных ссылок на человека."
    credits[group] = entries
  }
  if (Object.keys(credits).length) details.credits = credits
  if ((details.credits?.lyricists || "instrumental" in details) &&
      form.instrumental === "yes" && form.credits.lyricists.length)
    invalid = "У инструментальной версии удалите авторов текста или измените признак инструментала."
  if (("released" in details || "release_date" in details) && form.released === "no" && form.release_date)
    invalid = "Для невыпущенной записи очистите дату выпуска."
  if (form.cover !== original.cover) {
    details.cover = form.cover
    if (form.cover !== "standard") {
      if (!form.rights_cover) invalid = "Подтвердите права на новую обложку."
      else details.rights_cover = true
    }
  }
  if (Object.keys(details).length) change.details = details
  return {change, invalid, dirty:Object.keys(change).length > 0}
}
