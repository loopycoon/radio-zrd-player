import { useId, useState } from "react"
import { uniqueLabels } from "./cardFields"
export { uniqueLabels } from "./cardFields"

export type Dictionary = { revision: number, genres: string[], styles: string[] }
export type ContributorLinks = {
  vk?: string | null, telegram?: string | null, website?: string | null, other: string[]
}
export type Contributor = { name: string, links: ContributorLinks }
export type Credits = { composers: Contributor[], lyricists: Contributor[], performers: Contributor[] }
export type TrackDetails = {
  city: string, genres: string[], styles: string[], subgenres?:string[], tags: string[], description: string,
  bpm: number | null, key: string | null, instrumental: boolean, released: boolean,
  album: string, release_date: string | null, links: string[], composer: string,
  lyricist: string | null, cover: string, rights_cover: true,
  bpm_state?: "known" | "unknown" | "not_applicable",
  key_mode?: "notation" | "camelot" | "manual" | "unknown" | "not_applicable",
  credits?: Credits, previous_track?: string, version_label?: string
}

export function blankContributor(name = ""): Contributor {
  return {name, links: {other: []}}
}

export function ContributorEditor({label, addLabel, entries, change, minimum = 0}: {
  label: string, addLabel: string, entries: Contributor[], change: (entries: Contributor[]) => void, minimum?: number
}) {
  function update(index: number, value: Contributor) {
    change(entries.map((entry, offset) => offset === index ? value : entry))
  }
  return <>
    {entries.map((person, index) => {
      const name = index ? label + " " + (index + 1) : label
      return <fieldset key={index} className="tr-field">
        <label>{name}<input value={person.name} maxLength={256}
          onChange={event => update(index, {...person,name:event.target.value})}/></label>
        <details>
          <summary>Публичные ссылки</summary>
          <label>{name} · VK<input type="url" maxLength={256} placeholder="https://vk.com/…"
            value={person.links.vk ?? ""}
            onChange={event => update(index, {...person,links:{...person.links,vk:event.target.value}})}/></label>
          <label>{name} · Telegram<input type="url" maxLength={256} placeholder="https://t.me/…"
            value={person.links.telegram ?? ""}
            onChange={event => update(index, {...person,links:{...person.links,telegram:event.target.value}})}/></label>
          <label>{name} · Сайт<input type="url" maxLength={256} placeholder="https://"
            value={person.links.website ?? ""}
            onChange={event => update(index, {...person,links:{...person.links,website:event.target.value}})}/></label>
          <label>{name} · Другие ссылки<textarea rows={2} maxLength={770}
            placeholder="До трёх ссылок, по одной на строку" value={person.links.other.join("\n")}
            onChange={event => update(index, {...person,links:{
              ...person.links,other:event.target.value.split(/\r?\n/)
            }})}/></label>
        </details>
        {entries.length > minimum && <button className="ghost" type="button" aria-label={"Убрать " + name}
          onClick={() => change(entries.filter((_, offset) => offset !== index))}>Убрать</button>}
      </fieldset>
    })}
    {entries.length < 8 && <button className="ghost" type="button"
      onClick={() => change([...entries,blankContributor()])}>{addLabel}</button>}
  </>
}

export function LabelPicker({name, available, values, change, limit = 12, pending, entry}: {
  name: string, available: string[], values: string[], change: (values: string[]) => void, limit?: number
  pending?: (editing: boolean) => void
  entry?: {key:string,text:string,edit:(value:string)=>void}
}) {
  const listId = useId()
  const [localText, editLocal] = useState("")
  const text=entry?.text??localText
  const edit=entry?.edit??editLocal
  function add() {
    if (text.trim() && values.length < limit) {
      change(uniqueLabels([...values,text], limit))
      edit("")
      pending?.(false)
    }
  }
  return <div className="zrd-labels">
    <label>{name}
      <input type="text" list={listId} maxLength={80} value={text} data-card-field={entry?.key}
        onChange={event => { edit(event.target.value); pending?.(!!event.target.value.trim()) }}
        onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); add() } }}/>
      <datalist id={listId}>{available.map(item => <option key={item} value={item}/>)}</datalist>
    </label>
    <button className="ghost" type="button" disabled={!text.trim() || values.length >= limit}
      onClick={add}>Добавить</button>
    {values.length > 0 && <div className="tr-picks">
      {values.map(item => <button key={item} className="ghost" type="button" aria-label={"Убрать «" + item + "»"}
        onClick={() => change(values.filter(value => value !== item))}>{item} ×</button>)}
    </div>}
  </div>
}

function displayLinks(links?: ContributorLinks) {
  if (!links) return []
  const items = [links.vk,links.telegram,links.website,...(links.other ?? [])]
  return items.flatMap(url => {
    if (!url) return []
    try {
      const { protocol, hostname, username, password } = new URL(url)
      return protocol === "https:" && !username && !password ? [{url, hostname}] : []
    } catch { return [] }
  })
}

// Pre-Studio versions can contain just the edited fields, including only a cover.
// A missing boolean must not become an assertion about the recording or release.
export type RecordingDetails = Partial<Omit<TrackDetails,"credits"|"rights_cover">> & {
  credits?: Partial<Credits>, rights_cover?: boolean, collective?:string, remix?:string,
  label?:string, vocalists?:string[], subgenres?:string[]
}

export function MetadataView({data, artist, listens}: {
  data: RecordingDetails, artist?: string, listens?: number
}) {
  const contributors = data.credits
  const bpm = data.bpm != null ? data.bpm + " BPM"
    : data.bpm_state === "not_applicable" ? "Неприменимо" : data.bpm_state === "unknown" ? "Не определён" : null
  const key = data.key ? (data.key_mode === "camelot" ? data.key + " Camelot" : data.key)
    : data.key_mode === "not_applicable" ? "Неприменимо" : data.key_mode === "unknown" ? "Не определена" : null
  const items = [
    ["Исполнитель", artist], ["Коллектив", data.collective], ["Версия", data.version_label],
    ["Ремикс", data.remix], ["Город", data.city], ["Жанры", data.genres?.join(" · ")],
    ["Стили", data.styles?.join(" · ")], ["Поджанры", data.subgenres?.join(" · ")], ["Темп", bpm],
    ["Тональность", key], ["Состав", data.instrumental == null ? null : data.instrumental ? "Инструментал" : "С вокалом"],
    ["Официальный выпуск", data.released == null ? data.release_date : data.released ? (data.release_date || "Выпущен") : "Не выпущен"],
    ["Альбом", data.album], ["Лейбл", data.label], ["Вокалисты", data.vocalists?.join(" · ")],
    ["Автор музыки", contributors?.composers ? null : data.composer],
    ["Автор текста", contributors?.lyricists ? null : data.lyricist],
    ["Теги", data.tags?.join(" · ")], ["Прослушивания в подборках", listens]
  ]
  const credits = contributors ? [
    {label:"Авторы музыки", members:contributors.composers ?? []},
    {label:"Авторы текста", members:contributors.lyricists ?? []},
    {label:"Исполнители", members:contributors.performers ?? []}
  ] : []
  return <>
    <dl className="zrd-metadata">
      {items.filter(([, value]) => value != null && value !== "").map(([name,value]) =>
        <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
      {credits.filter(group => group.members.length).map(({label,members}) =>
        <div key={label}><dt>{label}</dt>
          {members.map(({name,links}) => <dd key={name}>{name}{" "}
            {displayLinks(links).map(({url,hostname}, index) =>
              <a key={index} href={url} target="_blank" rel="noopener noreferrer"
                aria-label={name + " · " + hostname}>{hostname} </a>)}
          </dd>)}
        </div>)}
    </dl>
    {data.description && <p className="zrd-description">{data.description}</p>}
  </>
}
