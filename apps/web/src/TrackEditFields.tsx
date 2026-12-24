import { useId } from "react"
import { ContributorEditor, LabelPicker, type Dictionary } from "./TrackDetails"
import type { EditForm } from "./trackEdit"

type Props = {
  form: EditForm
  update: (patch: Partial<EditForm>) => void
  dictionary?: Dictionary & {keys?:string[]}
  pending: (field:string, editing:boolean) => void
}

export function BasicFields({form, update, dictionary, pending}: Props) {
  const id = useId()
  return <>
    <div className="te-pair">
      <label>Исполнитель<input type="text" maxLength={160} value={form.artist}
        onChange={e => update({artist:e.target.value})}/></label>
      <label>Коллектив<input type="text" maxLength={160} value={form.collective}
        onChange={e => update({collective:e.target.value})}/></label>
      <label>Название композиции<input type="text" maxLength={160} value={form.title}
        onChange={e => update({title:e.target.value})}/></label>
      <label>Версия<input type="text" maxLength={160} value={form.version_label}
        placeholder="Например, Radio Edit" onChange={e => update({version_label:e.target.value})}/></label>
      <label>Ремикс<input type="text" maxLength={160} value={form.remix}
        onChange={e => update({remix:e.target.value})}/></label>
      <label>Город<input type="text" maxLength={128} value={form.city}
        onChange={e => update({city:e.target.value})}/></label>
      <label>Жанр<input type="text" maxLength={80} list={id+"genres"} value={form.genre}
        onChange={e => update({genre:e.target.value})}/></label>
      <datalist id={id+"genres"}>{dictionary?.genres?.map(g => <option value={g} key={g}/>)}</datalist>
      <label>Стиль<input type="text" list={id+"styles"} maxLength={80} value={form.style}
        onChange={e => update({style:e.target.value})}/></label>
      <datalist id={id+"styles"}>{dictionary?.styles?.map(g => <option value={g} key={g}/>)}</datalist>
    </div>
    <LabelPicker name="Дополнительные жанры" available={dictionary?.genres ?? []} values={form.genres} limit={11}
      pending={value => pending("genres",value)} change={genres => update({genres})}/>
    <LabelPicker name="Дополнительные стили" available={dictionary?.styles ?? []} values={form.styles} limit={11}
      pending={value => pending("styles",value)} change={styles => update({styles})}/>
    <LabelPicker name="Поджанры" available={dictionary?.styles ?? []} values={form.subgenres}
      pending={value => pending("subgenres",value)} change={subgenres => update({subgenres})}/>
    <LabelPicker name="Ключевые слова" available={[]} values={form.tags}
      pending={value => pending("tags",value)} change={tags => update({tags})}/>
    <label>Описание<textarea rows={3} value={form.description} maxLength={1000}
      onChange={e => update({description:e.target.value})}/></label>
  </>
}

export function SoundFields({form, update, dictionary}: Omit<Props,"pending">) {
  const notes = dictionary?.keys?.length ? dictionary.keys :
    ["C","C#","D","Eb","E","F","F#","G","Ab","A","Bb","B"].flatMap(note => [note,note+"m"])
  const choices = form.key_mode === "camelot"
    ? Array.from({length:12},(_,i) => [(i+1)+"A",(i+1)+"B"]).flat()
    : notes
  return <>
    <div className="te-pair">
      <label>Темп<select value={form.bpm_state} onChange={e => update({bpm_state:e.target.value})}>
        <option value="">Не указан</option><option value="known">Задать BPM</option>
        <option value="unknown">Не определён</option><option value="not_applicable">Неприменимо</option>
      </select></label>
      {form.bpm_state === "known" && <label>BPM<input type="number" step=".01" min=".01" max="999"
        value={form.bpm} onChange={e => update({bpm:e.target.value})}/></label>}
    </div>
    <div className="te-pair">
      <label>Тональность<select value={form.key_mode} onChange={e => update({key_mode:e.target.value,key:""})}>
        <option value="">Не указана</option><option value="notation">Нота и лад</option>
        <option value="camelot">Camelot</option><option value="manual">Ручной ввод</option>
        <option value="unknown">Не определена</option><option value="not_applicable">Неприменимо</option>
      </select></label>
      {(form.key_mode === "notation" || form.key_mode === "camelot") &&
        <label>{form.key_mode === "camelot" ? "Код Camelot" : "Нота и лад"}
          <select value={form.key} onChange={e => update({key:e.target.value})}>
            <option value="">Выберите</option>
            {form.key && !choices.includes(form.key) && <option value={form.key}>{form.key}</option>}
            {choices.map(note => <option key={note} value={note}>{note}
              {form.key_mode === "notation" ? note.endsWith("m") ? " · минор" : " · мажор" : ""}</option>)}
          </select>
        </label>}
      {form.key_mode === "manual" && <label>Тональность вручную<input type="text" maxLength={80} value={form.key}
        onChange={e => update({key:e.target.value})}/></label>}
    </div>
    <label>Инструментальная композиция<select value={form.instrumental}
      onChange={e => update({instrumental:e.target.value})}>
      <option value="">Не указано</option><option value="yes">Да</option><option value="no">Нет</option>
    </select></label>
  </>
}

export function CreditFields({form, update, pending}: Pick<Props,"form"|"update"|"pending">) {
  const groups = [
    ["composers", "Автор музыки", "Добавить автора музыки"],
    ["lyricists", "Автор текста", "Добавить автора текста"],
    ["performers", "Исполнитель", "Добавить исполнителя"]
  ] as const
  return <><LabelPicker name="Вокалисты" available={[]} values={form.vocalists}
    pending={value => pending("vocalists",value)} change={vocalists => update({vocalists})}/>
    {groups.map(([group,label,addLabel]) =>
    <ContributorEditor key={group} label={label} addLabel={addLabel} entries={form.credits[group]}
      change={people => update({credits:{...form.credits,[group]:people}})}/>)}</>
}

export function ReleaseFields({form, update}: Pick<Props,"form"|"update">) {
  return <>
    <label>Альбом или релиз<input type="text" value={form.album} maxLength={160}
      onChange={e => update({album:e.target.value})}/></label>
    <label>Лейбл<input type="text" value={form.label} maxLength={160}
      onChange={e => update({label:e.target.value})}/></label>
    <div className="te-pair">
      <label>Статус выпуска<select value={form.released} onChange={e => update({released:e.target.value})}>
        <option value="">Не указан</option><option value="yes">Выпущен</option><option value="no">Не выпущен</option>
      </select></label>
      <label>Дата выпуска<input type="date" value={form.release_date}
        onChange={e => update({release_date:e.target.value})}/></label>
    </div>
    <label>Ссылки на площадки, по одной на строку<textarea rows={3} maxLength={2055} value={form.links}
      onChange={e => update({links:e.target.value})}/></label>
  </>
}
