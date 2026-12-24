import { useEffect, useRef, useState } from "react"
import { ArrowDown, ArrowUp, Eye, Undo2 } from "lucide-react"
import type { PhotoStage } from "./Artwork"
import { RequestError, explain, type Session } from "./api"
import type { Profile } from "./ArtistProfile"
import { Sheet, PhotoField, Switch, PlatformFields, validLink } from "./ProfileFields"
import { LabelPicker, uniqueLabels, type Dictionary } from "./TrackDetails"
import { activeForm, names, prepareCard, prompts, retired, type Entries, type LabelField, type SpecialtyCard } from "./cardFields"
import { destination } from "./ArtistLinks"

export type ArtistForm = Profile & {
  specialty_cards?:SpecialtyCard[],
  name:string, tagline?:string, project_type?:string, label?:string, influences?:string, instruments?:string,
  software?:string, equipment?:string, languages?:string, seeking?:string, offering?:string,
  started_year?:number|null, founded_year?:number|null, country?:string,collective?:string,team?:string,
  experience?:string,achievements?:string,about?:string,conditions?:string[],budget_min?:number|null,budget_max?:number|null, specialties?:string[], subgenres?:string[],
  skills?:string[], formats?:string[], availability?:string, collaboration?:boolean, discoverable?:boolean,
  links?:{label:string,url:string,visible:boolean}[]
}
export type ArtistState = {
  revision:number, published:boolean, hidden:boolean, has_draft:boolean, form:ArtistForm
}
type Options = {genres:{name:string,styles:string[]}[],dictionary?:Dictionary}
type Action = "preview"|"publish"|"draft"|"discard"|"show"|"hide"
type Props = {session:Session, close:()=>void, done:(msg:string,action:Action)=>void, platform?:string, initialRoles?:string[],
  preview:(v:ArtistForm)=>void, suspended:boolean}
const tabs = ["Основное","Музыка","О себе","Ссылки"]
const specialties = ["Продюсер","Композитор","Битмейкер","Исполнитель","Вокалист","Рэпер",
  "Автор текста","Музыкант","Звукорежиссёр","Группа"]
const modes = [["remote","Дистанционно"],["local","Лично"],["either","Оба формата"]]
const thisYear = new Date().getFullYear()

export function ArtistSheet({session, close, done, preview, suspended, platform, initialRoles}:Props) {
  const [catalog, setCatalog] = useState<string[][]>([])
  useEffect(()=>{let alive=true
    session.api<{items:string[][]}>("professional/catalog").then(result=>{if(alive)setCatalog(result.items??[])}).catch(()=>{})
    return ()=>{alive=false}
  },[session.api])
  const [state, set] = useState<ArtistState>()
  const [reload, retry] = useState(0)
  const [form, fill] = useState<ArtistForm>({name:""})
  const [entries, typeLabel] = useState<Entries>({})
  const [options, suggest] = useState<Options>()
  const [tab, select] = useState(platform!==undefined ? 3 : 0)
  const [pending, mark] = useState<Record<string,boolean>>({})
  const [stages, stage] = useState<Record<string,PhotoStage>>({})
  const [busy, wait] = useState<Action>()
  const [confirm, ask] = useState<Action>()
  const [error, fail] = useState("")
  const [conflict, stale] = useState(false)
  const start = useRef<HTMLDivElement>(null)
  const change = (fields:Partial<ArtistForm>)=>{ fill(old=>({...old,...fields})); fail(""); ask(undefined) }
  const prepare = (key:string)=>(value:boolean)=>mark(old=>({...old,[key]:value}))
  const photo = (key:string)=>(value:PhotoStage)=>stage(old=>({...old,[key]:value}))
  function reveal(key:string) {
    const editor=start.current?.querySelector<HTMLElement>(".ap-"+key+" .mz-actions, .ap-"+key+" [role=status] button")
    editor?.focus({preventScroll:true})
    editor?.scrollIntoView?.({block:"center"})
  }
  const choose = (i:number)=>{ select(i); ask(undefined); fail(""); const box=start.current?.closest(".ap-sheet-content"); if (box) box.scrollTop = 0 }
  const processing = pending.profile || pending.avatar
  const entry = (key:LabelField)=>({key,text:entries[key]??"",edit:(value:string)=>{
    typeLabel(old=>({...old,[key]:value}))
    fail("")
  }})
  function issue(tab:number, field:string, message:string) {
    choose(tab)
    fail(message)
    requestAnimationFrame(()=>{
      const input=start.current?.querySelector<HTMLInputElement>('[data-card-field="'+field+'"]')
      if (!input) return
      const group=input.closest("details")
      if (group) group.open=true
      input.scrollIntoView?.({block:"center"})
      input.focus()
    })
  }
  const visible = state?.published && !state.hidden
  useEffect(()=>{
    let live = true
    fail("")
    set(undefined)
    stale(false)
    mark({})
    stage({})
    typeLabel({})
    session.api<ArtistState>("music/me/page").then(result=>{
      if (!live) return
      if (!result?.form || !Number.isInteger(result.revision)) throw new Error()
      set(result)
      const initial=activeForm(result.form,initialRoles)
      const links = initial.links ?? []
      fill(platform && !reload && links.length < 16 && !links.some(item=>item.label===platform)
        ? {...initial,links:[{label:platform,url:"",visible:true},...links]} : initial)
    }).catch(err=>{ if (live) fail(explain(err)) })
    session.api<Options>("uploads/options").then(items=>{
      if (live && Array.isArray(items?.genres)) suggest(items)
    }).catch(()=>undefined)
    return ()=>{live=false}
  },[session.api,reload,initialRoles])

  async function submit(action:Action) {
    if (busy || !state || conflict) return
    const sending = action==="draft" || action==="preview" || action==="publish"
    if (processing) return fail("Примените или отмените кадрирование.")
    const prepared=prepareCard(form,entries)
    if (sending && "field" in prepared) return issue(prepared.field==="skills"?2:1,prepared.field,prepared.message)
    const ready="form" in prepared ? prepared.form : form
    if (sending) {
      const form=ready
      if (retired(form.project_type??"")) return issue(0,"project_type","Уточните тип проекта, например «Соло» или «Группа».")
      if (initialRoles && action==="publish" && !form.specialties?.length)
        return issue(1,"specialties","Выберите специальность или вернитесь к карточке слушателя.")
      const badYear=form.specialty_cards?.findIndex(c=>c.since!=null && (!Number.isInteger(c.since)||c.since<1||c.since>thisYear))??-1
      if (badYear>=0) return issue(1,"since-"+badYear,"Проверьте год начала работы по специальности.")
      for(const [i,card] of (form.specialty_cards??[]).entries()) {
        const urls=new Set<string>()
        const links=card.links??[]
        for(const [j,link] of links.entries()) {
          if(!link.label) return issue(1,"work-name-"+i+"-"+j,"Укажите название работы или площадки · "+card.specialty)
          if(!destination(link.label,link.url)) return issue(1,"work-link-"+i+"-"+j,"Проверьте HTTPS-ссылку · "+card.specialty)
          if(urls.has(link.url)) return issue(1,"work-link-"+i+"-"+j,"Эта ссылка уже добавлена · "+card.specialty)
          urls.add(link.url)
        }
      }
      if (action==="publish" && !(form.name||"").trim()) {
        choose(0)
        return fail(initialRoles?"Укажите имя, псевдоним или название проекта.":"Укажите сценическое имя или название группы.")
      }
      if (action==="publish" && !form.specialties?.length && !form.genres?.[0]?.trim()) {
        choose(1); return fail("Укажите основной жанр или направление деятельности.")
      }
      if ([form.started_year,form.founded_year].some(year=>year!=null && (!Number.isInteger(year) || year<1 || year>thisYear))) {
        choose(1); return fail("Проверьте год. Последний допустимый год — "+thisYear+".")
      }
      if (form.links?.some(item=>!item.label.trim() || !destination(item.label,item.url)) ||
        [form.telegram,form.vk,...form.other??[]].some(link=>link && !validLink(link))) {
        choose(3); return fail("Укажите название и полный HTTPS-адрес каждой площадки.")
      }
    }
    if (["hide","discard","show"].includes(action) && confirm!==action) return ask(action)
    ask(undefined)
    wait(action)
    fail("")
    const {city:_,...values} = ready
    try {
      const result = await session.api<ArtistState>("music/me/page","PUT",{
        expected_revision:state.revision, action,
        ...(sending ? {form:{...values,genres:uniqueLabels(values.genres??[]),other:values.other?.filter(Boolean)}} : {})
      })
      if (action==="preview") {
        if (!result?.form) throw new Error()
        preview(result.form)
      } else {
        done({draft:"Черновик сохранён",publish:"Карточка опубликована",hide:"Страница скрыта",
          discard:"Черновик удалён",show:"Страница снова доступна"}[action],action)
      }
    } catch (err) {
      if (err instanceof RequestError && err.status===409) {
        stale(true)
        fail("Карточка уже изменилась. Загрузите свежую редакцию перед сохранением.")
      } else fail(err instanceof RequestError && err.status===422 ? "Проверьте поля, год и адреса площадок." : explain(err))
    } finally { wait(undefined) }
  }
  const genres = form.genres??[]
  const available = options?.dictionary?.genres ?? options?.genres?.map(g=>g.name) ?? []
  const dependent = options?.genres?.filter(g=>genres.includes(g.name)).flatMap(g=>g.styles) ?? []
  const styles = dependent.length ? Array.from(new Set(dependent)) : options?.dictionary?.styles ?? []
  const lock = !!busy || !state || conflict
  function labels(key:"styles"|"subgenres"|"specialties"|"skills", name:string, list:string[]) {
    return <LabelPicker name={name} available={list} values={form[key]??[]} entry={entry(key)}
      change={items=>change({[key]:items})}/>
  }
  function card(specialty:string,index:number) {
    const row:SpecialtyCard=form.specialty_cards?.find(c=>c.specialty===specialty)??{specialty}
    const [focus,tools]=prompts(specialty)
    function update(patch:Partial<SpecialtyCard>) {
      change({specialty_cards:[...(form.specialty_cards??[]).filter(c=>c.specialty!==specialty),{...row,...patch}]})
    }
    function move(to:number) {
      const order=[...form.specialties??[]]
      order.splice(to,0,...order.splice(index,1))
      change({specialties:order})
    }
    return <fieldset key={specialty} className="zr-specialty">
      <legend>{specialty}</legend>
      {(form.specialties?.length??0)>1 && <div className="ap-social-tools">
        <button type="button" disabled={!index} onClick={()=>move(index-1)}
          aria-label={"Поднять специальность "+specialty}><ArrowUp size={18}/></button>
        <button type="button" disabled={index+1===form.specialties?.length} onClick={()=>move(index+1)}
          aria-label={"Опустить специальность "+specialty}><ArrowDown size={18}/></button>
      </div>}
      <label>Год начала работы<input data-card-field={"since-"+index} type="number" inputMode="numeric"
        min={1} max={thisYear} value={row.since??""} onChange={e=>update({since:e.target.value?Number(e.target.value):null})}/></label>
      <label>{focus}<input type="text" maxLength={320} value={row.focus??""} onChange={e=>update({focus:e.target.value})}/></label>
      <label>{tools}<input type="text" maxLength={320} value={row.tools??""} onChange={e=>update({tools:e.target.value})}/></label>
      <label>Об этой работе<textarea rows={3} maxLength={1000} value={row.about??""} onChange={e=>update({about:e.target.value})}/></label>
      <PlatformFields artist specialty={index} value={row.links??[]} change={links=>update({links})}/>
    </fieldset>
  }
  return <Sheet title={initialRoles ? "Моя профессиональная карточка" : state?.published || state?.hidden ? "Редактировать карточку" : "Создать карточку артиста"}
    close={close} locked={!!busy} suspended={suspended} footer={<>
      {error && <p role="alert">{error}</p>}
      {processing&&<div className="ap-photo-reasons" role="status" id="ap-crop-block">
        <span>{pending.avatar&&pending.profile?"Завершите оба кадра":"Завершите кадрирование"}</span>
        {["avatar","profile"].filter(key=>pending[key]).map(key=>
          <div key={key}>
            <span>{stages[key]==="reading"?"Открываем фото…":stages[key]==="upload"?"Сохраняем кадр…":
              stages[key]==="retry"?"Сбой загрузки. Повторите или отмените.":"Примените или отмените"}</span>
            <button type="button" onClick={()=>reveal(key)}>{key==="avatar"?"К аватару":"К баннеру"}</button>
          </div>)}
      </div>}
      {(conflict || (!state && error)) ? <button className="primary" onClick={()=>retry(reload+1)}>
        {conflict ? "Загрузить заново" : "Повторить"}</button> : confirm ? <>
        <p>{confirm==="discard" ? "Удалить сохранённый черновик?" :
          confirm==="hide" ? "Скрыть страницу? Музыка сохранится." : "Показать последнюю публикацию без правок?"}</p>
        <button type="button" className="ap-plain" onClick={()=>ask(undefined)}>Отмена</button>
        <button type="button" className="primary" onClick={()=>submit(confirm)}>Подтвердить</button>
      </> : <>
        <button type="button" className="ap-plain" disabled={lock||processing} onClick={()=>submit("draft")}>
          {busy==="draft" ? "Сохраняем…" : "В черновик"}</button>
        <button type="button" className="ap-eye" disabled={lock||processing} onClick={()=>submit("preview")}
          aria-label="Как видят другие" title="Как видят другие"><Eye size={18}/></button>
        {tab<tabs.length-1 ? <button type="button" className="primary" disabled={lock||processing}
          aria-describedby={processing?"ap-crop-block":undefined} onClick={()=>choose(tab+1)}>Далее</button>
          : <button type="button" className="primary" disabled={lock} onClick={()=>submit("publish")}>
            {busy==="publish" ? "Сохраняем…" : "Опубликовать"}</button>}
      </>}
    </>}>
    {!state ? !error && <p role="status">Открываем анкету…</p> : <>
      {initialRoles && session.me.profile_ready===false && <small>ШАГ 3 ИЗ 3</small>}
      <div className="ap-tabs" role="group" aria-label="Разделы анкеты">
        {tabs.map((item,index)=><button type="button" aria-pressed={tab===index} key={item}
          disabled={processing && tab!==index} onClick={()=>choose(index)}>{item}</button>)}
      </div>
      <div ref={start} className="ap-sections" key={reload}>
        <section className="ap-section" hidden={tab!==0}>
          {state.has_draft && <p>Загружен ваш черновик. Правки видны только вам.</p>}
          <div className="ap-portraits">
            <PhotoField session={session} kind="avatar" value={form.avatar} pending={pending.avatar}
              mark={prepare("avatar")} onStage={photo("avatar")} change={avatar=>change({avatar})}/>
            <PhotoField session={session} kind="profile" value={form.profile_cover} pending={pending.profile}
              mark={prepare("profile")} onStage={photo("profile")} change={profile_cover=>change({profile_cover,public_cover:!!profile_cover})}/>
          </div>
          <label>{initialRoles?"Имя, псевдоним или название проекта *":"Сценическое имя или группа *"}<input type="text" value={form.name??""} maxLength={160}
            onChange={e=>change({name:e.target.value})}/></label>
          <label>Страна<input type="text" maxLength={80} value={form.country??""} onChange={e=>change({country:e.target.value})}/></label>
          <label>Название коллектива<input type="text" maxLength={160} value={form.collective??""} onChange={e=>change({collective:e.target.value})}/></label>
          <label>Лейбл<input type="text" value={form.label??""} placeholder="Например, независимый артист"
            maxLength={160} onChange={e=>change({label:e.target.value})}/></label>
          <Switch checked={form.discoverable!==false} onChange={discoverable=>change({discoverable})}>
            Показывать карточку в «Людях»</Switch>
          <Switch checked={!!form.public_city} onChange={public_city=>change({public_city})}>
            Показывать город{form.city && " · " + form.city}</Switch>
          <p>{initialRoles?"Укажите имя. На следующем шаге можно описать работу по каждой специальности.":"Для публикации укажите имя и хотя бы один жанр или специальность."} Баннер и аватар можно добавить позже.</p>
          <details><summary>Подпись и тип проекта</summary>
            <label>Короткая подпись<input type="text" maxLength={160} value={form.tagline??""}
              onChange={e=>change({tagline:e.target.value})}/></label>
            <label>Тип проекта<input data-card-field="project_type" type="text" maxLength={160} value={form.project_type??""}
              placeholder="Соло, дуэт, группа…" onChange={e=>change({project_type:e.target.value})}/></label>
            {form.profile_cover && <Switch checked={!!form.public_cover} onChange={public_cover=>change({public_cover})}>
              Показывать баннер</Switch>}
          </details>
          {(state.has_draft || state.published || state.hidden) && <div className="ap-more">
            {state.has_draft && <button className="ap-plain" onClick={()=>submit("discard")}><Undo2 size={16}/>Удалить черновик</button>}
            {(state.published || state.hidden) && <button className="ap-plain" onClick={()=>submit(visible?"hide":"show")}>
              {visible ? "Скрыть страницу" : "Показать страницу"}</button>}
          </div>}
        </section>
        <section className="ap-section" hidden={tab!==1}>
          <label>Основной жанр<input list="ap-genres" maxLength={80} type="text" value={genres[0]??""}
            onChange={event=>change({genres:[event.target.value,...genres.slice(1)]})}/></label>
          <datalist id="ap-genres">{available.map(name=><option key={name} value={name}/>)}</datalist>
          <LabelPicker name={names.genres} available={available} values={genres.slice(1)} limit={11}
            entry={entry("genres")} change={others=>change({genres:[genres[0]||"",...others]})}/>
          {labels("subgenres","Поджанры",styles)}
          {labels("styles","Стили",styles)}
          <label>С какого года пишете музыку?<input type="number" inputMode="numeric" min={1} max={thisYear}
            value={form.started_year??""} onChange={e=>change({started_year:e.target.value ? Number(e.target.value) : null})}/></label>
          <label>Год создания проекта<input type="number" inputMode="numeric" min={1} max={thisYear}
            value={form.founded_year??""} onChange={e=>change({founded_year:e.target.value ? Number(e.target.value) : null})}/></label>
          {labels("specialties","Направления деятельности",catalog.length ? catalog.flat().filter(s=>!retired(s)) : specialties)}
          <div className="ap-skills">{specialties.filter(s=>!form.specialties?.includes(s)).map(name=>
            <button key={name} disabled={(form.specialties?.length??0)>=12}
              onClick={()=>change({specialties:uniqueLabels([...form.specialties??[],name])})}>{name}</button>)}</div>
          {form.specialties?.map(card)}
        </section>
        <section className="ap-section" hidden={tab!==2}>
          <label>Биография<textarea rows={5} maxLength={1000} value={form.bio??""} onChange={e=>change({bio:e.target.value})}/></label>
          {([["about","О себе"],["experience","Опыт работы"],["achievements","Достижения"],["team","Состав коллектива"],["influences","Влияния"],["instruments","Инструменты"],["software","Программы"],
            ["equipment","Оборудование"],["languages","Языки"]] as const).map(([key,label])=>
            <label key={key}>{label}<input type="text" value={form[key]??""} maxLength={500}
              onChange={e=>change({[key]:e.target.value})}/></label>)}
          {labels("skills","Компетенции",specialties)}
          <Switch checked={!!form.collaboration} onChange={collaboration=>change({collaboration})}>
            Открыт к сотрудничеству</Switch>
          <label>Предложения о сотрудничестве<select value={form.availability??""}
            onChange={e=>change({availability:e.target.value,collaboration:["open","paid","exchange","joint"].includes(e.target.value)})}>
            <option value="">Без уточнения</option><option value="open">Открыт к предложениям</option>
            <option value="paid">Только коммерческие предложения</option><option value="exchange">Готов к взаимопомощи</option>
            <option value="joint">Совместные релизы</option><option value="busy">Сейчас занят</option>
            <option value="closed">Временно не принимаю предложения</option>
          </select></label>
          <label>Кого ищете<input type="text" value={form.seeking??""} maxLength={500}
            onChange={e=>change({seeking:e.target.value})}/></label>
          <label>Что предлагаете<input type="text" value={form.offering??""} maxLength={500}
            onChange={e=>change({offering:e.target.value})}/></label>
          <div>Условия сотрудничества</div>
          <div className="ap-skills">{["Бесплатно","Взаимопомощь","Бартер","Совместное творчество","Для портфолио","Платно","По договорённости"].map(term=>{
            const values=form.conditions??[]
            return <button type="button" key={term} aria-pressed={values.includes(term)} onClick={()=>change({conditions:
              values.includes(term)?values.filter(v=>v!==term):[...values,term]})}>{term}</button>
          })}</div>
          {form.conditions?.includes("Платно") && (["budget_min","budget_max"] as const).map(key=>
            <label key={key}>{key==="budget_min"?"Бюджет от, ₽":"Бюджет до, ₽"}<input type="number" min={0} max={1e9} value={form[key]??""}
              onChange={e=>change({[key]:e.target.value ? Number(e.target.value):null})}/></label>)}
          <div>Форматы работы и выступлений</div>
          <div className="ap-skills">{modes.map(([key,label])=>{
            const formats=form.formats??[]
            return <button type="button" key={key} aria-pressed={formats.includes(key)} onClick={()=>change({
              formats:formats.includes(key)?formats.filter(v=>v!==key):[...formats,key]
            })}>{label}</button>
          })}</div>
        </section>
        <section className="ap-section" hidden={tab!==3}>
          <p>Добавьте площадки или сразу опубликуйте страницу. Оставляйте только ссылки, которыми готовы поделиться.</p>
          <PlatformFields artist value={form.links??[]} change={links=>change({links:links.map(link=>({...link,visible:link.visible!==false}))})}/>
          {(form.telegram || form.vk || form.other?.length || state.form.telegram || state.form.vk ||
            !!state.form.other?.length) ? <>
            <h3>Прежние ссылки</h3>
            <label>Telegram<input type="url" maxLength={256} value={form.telegram??""} onChange={e=>change({telegram:e.target.value})}/></label>
            <label>VK<input type="url" maxLength={256} value={form.vk??""} onChange={e=>change({vk:e.target.value})}/></label>
            <label>Другие ссылки, по одной на строку<textarea value={form.other?.join("\n")??""}
              maxLength={2055} onChange={e=>change({other:e.target.value.split("\n")})}/></label>
          </> : null}
        </section>
      </div>
    </>}
  </Sheet>
}
