import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { RequestError, type Session } from "../src/api"
import { TrackModeration } from "../src/Tracks"

const queue="studio/publications"
const id="c3517d54-ffb8-4669-8534-7694ecc0aa75"
const item={id,status:"pending",can_review:true,created_at:"2026-12-01T12:10:04Z",
  revision:7,version:"early-1",artist:"Восход",title:"Берег",details:{subgenres:["Поп"],vocalists:["Валерия"]}}
const path=queue+"/"+id
let host:HTMLDivElement, root:Root, session:Session, row:typeof item
const calls=vi.fn()
const event=vi.fn()
beforeEach(()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host=document.createElement("div")
  document.body.append(host)
  root=createRoot(host)
  session={api:calls,lab:true,me:{role:"moderator",city_id:"city"}}
  event.mockReset()
  window.addEventListener("zrd-publication",event)
  row={...item}
  calls.mockReset().mockImplementation(async(route:string,_method:string,data?:{decision:string})=>{
    if(route==="moderation/tracks") return {items:[]}
    if(route===queue+"?offset=0") return {items:[row],next:null}
    if(route===path+"/preview") return {mpeg_unchanged:true,size_bytes:2000000,fields:[{label:"TIT2",value:row.title}],
      cover:{mime:"image/jpeg",base64:"AQID"}}
    if(route===path+"/decision") return {status:data?.decision==="approve"?"published":"rejected",revision:7}
    throw new Error("Неизвестное действие")
  })
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  window.removeEventListener("zrd-publication",event)
  vi.unstubAllGlobals()
})

const button=(label:string)=>{
  const result=[...host.querySelectorAll("button")].find(b=>b.textContent===label)
  if(!result) throw new Error(label)
  return result
}
const click=(label:string)=>act(async()=>button(label).click())
const render=()=>act(async()=>root.render(<TrackModeration session={session}/>))
async function open() {
  await render()
  await click("Изменения опубликованных треков")
}

it.each(["moderator","admin","owner"])("подтверждает редакцию один раз с правом tracks (%s)",async role=>{
  session.me.role=role
  await open()
  expect(host.textContent).toContain("Восход — Берег")
  expect(host.textContent).toContain("Валерия")
  await click("Проверить ID3 и обложку")
  expect(calls).toHaveBeenCalledWith(path+"/preview","POST",{})
  expect(host.querySelector<HTMLImageElement>("img.zrd-id3-art")?.src).toBe("data:image/jpeg;base64,AQID")
  await click("Одобрить изменения")
  expect(event).not.toHaveBeenCalled()
  expect(calls.mock.calls.some(([p])=>p===path+"/decision")).toBe(false)
  const approve=button("Подтвердить решение")
  await act(async()=>{approve.click();approve.click()})
  expect(calls.mock.calls.filter(([p])=>p===path+"/decision")).toEqual([[path+"/decision","POST",{decision:"approve"}]])
  expect(event).toHaveBeenCalledTimes(1)
  expect(host.textContent).toContain("Изменения опубликованы")
  expect(calls.mock.calls.filter(([p])=>p==="moderation/tracks")).toHaveLength(role==="moderator"?0:2)
})

it("автор без прав не получает панель",async()=>{
  session.me.role="user"
  await render()
  expect(host.textContent).not.toContain("Изменения опубликованных треков")
  expect(calls).not.toHaveBeenCalled()
})

it("запрашивает причину отклонения и не посылает сигнал публикации",async()=>{
  await open()
  await click("Отклонить изменения")
  expect(button("Подтвердить решение").disabled).toBe(true)
  const field=host.querySelector("textarea")!
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")!.set!.call(field,"  Исправьте обложку  ")
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
  await click("Подтвердить решение")
  expect(calls).toHaveBeenCalledWith(path+"/decision","POST",{decision:"reject",reason:"Исправьте обложку"})
  expect(event).not.toHaveBeenCalled()
})

it.each([["uncertain",true],["sending",true],["pending",false]] as const)(
  "при статусе %s и can_review=%s повторная отправка закрыта",async(status,can_review)=>{
    row={...row,status,can_review}
    await open()
    expect(host.textContent).not.toContain("Одобрить изменения")
    expect(host.textContent).not.toContain("Отклонить изменения")
    expect(calls.mock.calls).toEqual([[queue+"?offset=0"]])
  })

it("сверяет запрос после ошибки и не повторяет решение автоматически",async()=>{
  row={...row,status:"verifying"}
  await open()
  await click("Повторить проверку")
  calls.mockRejectedValueOnce(new RequestError(409,"busy",undefined,"publication_busy"))
  await click("Подтвердить решение")
  expect(host.textContent).toContain("Обновите список")
  expect(host.textContent).not.toContain("Повторить проверку")
  row={...row,status:"uncertain",can_review:false}
  await click("Обновить заявки")
  expect(host.textContent).toContain("Доставка не подтверждена")
  expect(calls.mock.calls.filter(([p])=>p===path+"/decision")).toHaveLength(1)
  expect(event).not.toHaveBeenCalled()
})

it("не принимает ответ о другой редакции за подтверждение доставки",async()=>{
  await open()
  await click("Одобрить изменения")
  calls.mockResolvedValueOnce({status:"published",revision:6})
  await click("Подтвердить решение")
  expect(host.textContent).toContain("не подтверждено")
  expect(event).not.toHaveBeenCalled()
})
