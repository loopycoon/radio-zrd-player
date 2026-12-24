import type { ArtistForm } from "./ArtistSheet"

export type SpecialtyCard = {
  specialty:string, since?:number|null, focus?:string, tools?:string, about?:string
  links?:{label:string,url:string,visible?:boolean}[]
}

export const names = {
  genres:"Дополнительные жанры", subgenres:"Поджанры", styles:"Стили",
  specialties:"Направления деятельности", skills:"Компетенции"
}
export type LabelField = keyof typeof names
export type Entries = Partial<Record<LabelField,string>>

export function uniqueLabels(values: string[], size = 12) {
  const found = new Set<string>()
  return values.map(value => value.trim()).filter(value => {
    const key = value.toLocaleLowerCase("ru")
    if (!value || found.has(key)) return false
    found.add(key)
    return true
  }).slice(0, size)
}

// Old API slots can still return the retired activity on a saved page.
export function retired(value:string) {
  return /(^|[^a-zа-яё0-9])((d[ .-]?j|deejay)(s|[ -]?ing)?|turntablis(ts?|m)|ди[ ‑–-]?дже[йияею][а-яё]*|т[её]рнтейбли[ст][а-яё]*)($|[^a-zа-яё0-9])/i.test(value)
}

export function isSpecialty(value:string) {
  return !retired(value) && !/^(слушатель|слушательница|listener)$/i.test(value.trim())
}

export function activeForm(input:ArtistForm, selected:string[]=[]):ArtistForm {
  const copy:ArtistForm & {dj_year?:number}={...input}
  delete copy.dj_year
  const roles=uniqueLabels([...(input.specialties??[]),...selected].filter(isSpecialty))
  return {...copy, specialties:roles, skills:input.skills?.filter(s=>!retired(s)),
    project_type:retired(input.project_type??"") ? "" : input.project_type,
    specialty_cards:input.specialty_cards?.filter(c=>roles.includes(c.specialty))}
}

export function prepareCard(input:ArtistForm, entries:Entries):
    {form:ArtistForm}|{field:LabelField,message:string} {
  const form={...input}
  for (const field of Object.keys(names) as LabelField[]) {
    const text=entries[field]?.trim()
    const values=uniqueLabels([...(form[field]??[]),...(text?[text]:[])],13)
    if (values.length>12) return {field,message:"В поле «"+names[field]+"» уже 12 меток. Уберите одну или очистите строку."}
    if ((field==="specialties" || field==="skills") && values.some(retired))
      return {field,message:"Проверьте поле «"+names[field]+"». Уберите недоступное направление."}
    if (field==="specialties" && !values.every(isSpecialty))
      return {field,message:"Для карточки слушателя вернитесь к выбору профиля. Здесь укажите специальность."}
    if (text) form[field]=values
  }
  const cards=form.specialty_cards??[]
  form.specialty_cards=(form.specialties??[]).map(specialty=>{
    const card=cards.find(c=>c.specialty===specialty)
    if (!card?.links) return card??{specialty}
    return {...card,links:card.links.map(link=>({...link,label:link.label.trim(),url:link.url.trim()}))
      .filter(link=>link.label || link.url)}
  })
  return {form}
}

export function prompts(specialty:string) {
  if (/вокал|исполнитель|рэп|singer/i.test(specialty)) return ["Голос и диапазон","Языки и техники исполнения"]
  if (/автор текста|сонграйтер|гострайтер|lyric/i.test(specialty)) return ["Темы и жанры текстов","Языки и форматы работы"]
  if (/звук|сведени|мастеринг|студи|инженер|реставрац/i.test(specialty)) return ["Услуги и типы записи","Оборудование и программы"]
  if (/музыкант|гитар|барабан|пиани|саксофон|скрип|перкус|клавиш|инструмент/i.test(specialty)) return ["Инструменты и партии","Техника игры и условия записи"]
  if (/продюсер|битмейкер|композитор|артист|аранжи|музыки/i.test(specialty)) return ["Стиль и звучание","Инструменты и программы"]
  if (/дизайнер|фотограф|видео|аниматор|художник|иллюстратор/i.test(specialty)) return ["Работы для музыкальных проектов","Форматы и инструменты"]
  if (/менеджер|маркет|продвиж|промо|smm|пиар/i.test(specialty)) return ["Чем помогаете артистам","Площадки и направления"]
  return ["Специализация и услуги","Форматы работы и инструменты"]
}
