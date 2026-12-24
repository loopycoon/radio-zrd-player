import {act} from "react"
import {createRoot} from "react-dom/client"
import {afterEach,expect,it,vi} from "vitest"
import {RequestError,type Session} from "../src/api"
import {Materials} from "../src/Materials"
import {focusNotice} from "../src/noticeFocus"

const materialId="0af23ea0-bec3-4656-90bb-f459c0de843c"
const entry={id:materialId,title:"Ищем вокалиста",body:"Для записи демо",action:"clarify",note:"Укажите условия",
  stamp:"2026-12-15T12:00:00Z",revision:3,fingerprint:"4a".repeat(32),choices:["resubmit"]}
const decision="materials/post/"+materialId
let clean:(()=>Promise<void>)|undefined
afterEach(async()=>{await clean?.();vi.unstubAllGlobals()})

async function render(role:string,item:typeof entry & {images?:unknown}=entry,problem?:RequestError,focus?:string,
                      picture?:(path:string)=>Promise<{webp:string}>){
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  clean=async()=>{await act(async()=>root.unmount());host.remove()}
  let saved=false
  const api=vi.fn(async(path:string,method?:string,body?:{action:string})=>{
    if(picture && path.endsWith("?large=true"))return picture(path)
    if(method==="POST"){
      if(problem)throw problem
      saved=true
      return {revision:4,action:body?.action}
    }
    if(path===decision+"?offset=0")return {items:[{...item,author:false,mine:false}],next:24}
    if(path===decision+"?offset=24")return {items:[{...item,revision:1,action:"taken",note:"Проверяем"}],next:null}
    return {items:saved?[]:[item],next:null}
  })
  const session:Session={lab:false,api:api as Session["api"],me:{role,city_id:"city"}}
  if(focus)focusNotice(session,{href:"#materials",kind:"material_returned",object_kind:focus,focus:materialId})
  await act(async()=>root.render(<Materials session={session}/>))
  function button(label:string,base:HTMLElement=host){
    const node=[...base.querySelectorAll("button")].find(x=>x.textContent?.trim()===label)
    if(!node)throw Error("missing "+label)
    return node
  }
  const click=(label:string,base:HTMLElement=host)=>act(async()=>button(label,base).click())
  const select=(value:string,base:HTMLElement=host)=>act(async()=>{
    const input=base.querySelector("select")!
    input.value=value
    input.dispatchEvent(new Event("change",{bubbles:true}))
  })
  const type=(value:string)=>act(async()=>{
    const input=host.querySelector("textarea")!
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")!.set!.call(input,value)
    input.dispatchEvent(new Event("input",{bubbles:true}))
  })
  return {api,host,button,click,select,type,dialog:()=>host.querySelector("dialog")!}
}

it("открывает нужный материал только в личном списке и сбрасывает фильтр",async()=>{
  const {api,click}=await render("admin",entry,undefined,"work")
  expect(api).toHaveBeenLastCalledWith("materials/work?scope=mine&object_id="+materialId+"&offset=0")
  await click("Все решения")
  expect(api).toHaveBeenLastCalledWith("materials/work?scope=mine&offset=0")
})

it("отбрасывает неожиданный тип материала в уведомлении",async()=>{
  const {api}=await render("user",entry,undefined,"work?scope=public")
  expect(api).toHaveBeenLastCalledWith("materials/post?scope=mine&offset=0")
})

it("автор читает историю до первого решения, отвечает и отправляет на повторную проверку",async()=>{
  const {api,host,button,click,type,dialog}=await render("user")
  expect(api.mock.calls[0][0]).toBe("materials/post?scope=mine&offset=0")
  expect(host.textContent).not.toContain("Публичные")
  expect(host.textContent).toContain("Материал остаётся видимым")
  await click("История")
  await click("Показать ещё",dialog())
  expect(dialog().textContent).toContain("Проверяем")
  await click("Закрыть")
  await click("Отправить повторно")
  await type("  да ")
  expect(button("Отправить повторно",dialog()).disabled).toBe(true)
  await type("  Оплата по договорённости  ")
  await click("Отправить повторно",dialog())
  expect(api).toHaveBeenCalledWith(decision,"POST",{action:"resubmit",note:"Оплата по договорённости",
    revision:3,fingerprint:entry.fingerprint})
  expect(dialog()).toBeNull()
  expect(host.textContent).toContain("На повторной проверке")
})

it("только предлагаемые API действия, отдельное подтверждение скрытия и корзины",async()=>{
  const {api,host,button,click,dialog,type,select}=await render("moderator",
    {...entry,action:"taken",choices:["returned","hidden","trashed"]})
  await select("artist")
  await click("Публичные")
  expect(api.mock.calls.at(-1)?.[0]).toBe("materials/post?scope=public&offset=0")
  expect(host.textContent).not.toContain("Плейлисты")
  await click("Принять решение")
  expect(dialog().textContent).toContain("Материал останется видимым")
  expect([...dialog().querySelectorAll("option")].map(o=>o.value)).toEqual(["returned","hidden","trashed"])
  await select("hidden",dialog())
  await type("Нарушает правила публикаций")
  expect(button("Скрыть",dialog()).disabled).toBe(true)
  const confirm=()=>act(async()=>dialog().querySelector("input")!.click())
  await confirm()
  expect(button("Скрыть",dialog()).disabled).toBe(false)
  await select("trashed",dialog())
  expect(button("Переместить в корзину",dialog()).disabled).toBe(true)
  await confirm()
  await click("Переместить в корзину",dialog())
  expect(api).toHaveBeenCalledWith(decision,"POST",expect.objectContaining({action:"trashed"}))
})

it("автор обжалует скрытие, конфликт блокирует повтор до обновления",async()=>{
  const {api,host,click,dialog,type}=await render("user",{...entry,action:"hidden",choices:["appeal"]},
    new RequestError(409,"stale"))
  await click("Подать апелляцию")
  await type("Есть разрешение правообладателя")
  await click("Подать апелляцию",dialog())
  expect(api).toHaveBeenCalledWith(decision,"POST",expect.objectContaining({action:"appeal"}))
  expect(host.querySelector("[role=alert]")?.textContent).toContain("сверьте новую версию")
  await click("Обновить список",dialog())
  expect(dialog()).toBeNull()
  expect(api.mock.calls.filter(c=>c[1]==="POST")).toHaveLength(1)
})

it("администратор открывает скрытые работы, без выбора сервера кнопок решения нет",async()=>{
  const {api,host,click,select}=await render("admin",{...entry,action:"appeal",choices:[]})
  await click("Скрытые")
  await select("work")
  expect(api.mock.calls.at(-1)?.[0]).toBe("materials/work?scope=bin&offset=0")
  expect(host.textContent).toContain("Апелляция на рассмотрении")
  expect(host.textContent).not.toContain("Принять решение")
  expect(host.textContent).not.toContain("Восстановить")
})

it("для одобрения пояснение не обязательно",async()=>{
  const {api,click,dialog}=await render("owner",{...entry,action:"taken",choices:["approved"]})
  await click("Публичные")
  await click("Одобрить")
  await click("Одобрить",dialog())
  expect(api).toHaveBeenCalledWith(decision,"POST",expect.objectContaining({action:"approved",note:""}))
})

const otherId="40f7fee3-6ca3-42e8-8b54-8e72b1311f1e"
const pixel="UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA"

it("просмотр только публичной публикации по её ID, без чтения частного файла",async()=>{
  const picture=vi.fn(async(_path:string)=>({webp:pixel}))
  const {host,click,dialog}=await render("moderator",{...entry,images:[
    {id:materialId,kind:"project"},{id:otherId,kind:"project"},{id:otherId,kind:"cover"},
    {id:"../admin",kind:"project"},{id:materialId,kind:"__proto__"},null
  ]},undefined,undefined,picture)
  expect(host.textContent).not.toContain("Изображения")
  await click("Скрытые")
  expect(host.textContent).not.toContain("Изображения")
  await click("Публичные")
  expect(picture).not.toHaveBeenCalled()
  await click("Изображения · 1")
  expect(picture).toHaveBeenCalledExactlyOnceWith("community/posts/"+materialId+"/image?large=true")
  expect(dialog().querySelector("img")?.src).toBe("data:image/webp;base64,"+pixel)
  await click("Закрыть",dialog())
  await click("Мои")
  expect(host.querySelector("img")).toBeNull()
  expect(host.textContent).not.toContain("Изображения")
  expect(picture).toHaveBeenCalledTimes(1)
})

it("при смене изображения старый ответ не раскрывает аватар вместо баннера",async()=>{
  let resolve!:(data:{webp:string})=>void
  const pending=new Promise<{webp:string}>(done=>{resolve=done})
  const picture=vi.fn(async(path:string)=>path.includes(materialId)?pending:{webp:pixel})
  const {click,dialog,select}=await render("admin",{...entry,images:[
    {id:materialId,kind:"avatar"},{id:otherId,kind:"profile"},{id:materialId+"?redirect",kind:"avatar"}
  ]},undefined,undefined,picture)
  await click("Публичные")
  await select("artist")
  await click("Изображения · 2")
  expect(picture).toHaveBeenCalledExactlyOnceWith("studio/images/"+materialId+"?large=true")
  expect(dialog().querySelector("[role=status]")).toBeTruthy()
  await act(async()=>dialog().querySelector<HTMLButtonElement>('[aria-label="Следующее изображение"]')!.click())
  expect(picture).toHaveBeenLastCalledWith("studio/images/"+otherId+"?large=true")
  await act(async()=>resolve({webp:"late"}))
  expect(dialog().querySelector("img")?.src).toBe("data:image/webp;base64,"+pixel)
  expect(dialog().querySelector("img")?.alt).toBe("Баннер")
  expect(dialog().textContent).toContain("2 из 2")
})

it.each(["work","playlist"])("обложка %s повторно проверяет доступ и отклоняет неверный ответ",async kind=>{
  let attempts=0
  const picture=vi.fn(async(_path:string)=>{
    if(++attempts===1)throw new RequestError(403,"private details")
    return {webp:attempts===2?"https://invalid.test/":pixel}
  })
  const {click,dialog,select}=await render("owner",{...entry,images:[{id:otherId,kind:"cover"}]},undefined,undefined,picture)
  await click("Публичные")
  await select(kind)
  await click("Изображения · 1")
  expect(dialog().querySelector("img")).toBeNull()
  expect(dialog().querySelector("[role=alert]")?.textContent).toContain("Изображение недоступно")
  expect(dialog().textContent).not.toContain("private details")
  await click("Повторить",dialog())
  expect(dialog().querySelector("img")).toBeNull()
  expect(dialog().textContent).toContain("Не удалось прочитать изображение")
  await click("Повторить",dialog())
  expect(dialog().querySelector("img")?.alt).toBe("Обложка")
  await act(async()=>{dialog().querySelector("img")!.dispatchEvent(new Event("error"))})
  expect(dialog().querySelector("img")).toBeNull()
  expect(picture.mock.calls.map(row=>row[0])).toEqual(Array(3).fill("studio/images/"+otherId+"?large=true"))
})
