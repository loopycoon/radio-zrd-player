import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {Portfolio} from "../src/Portfolio"
import {guess} from "../src/WorkFields"
import type {Session} from "../src/api"

const song={id:"w",owner_id:"a",name:"Творческий дуэт",title:"Лето",mine:false,status:"confirmed",
  recording_title:"Мелодия",recording_artist:"c",version:"mix",track_id:"t",comparison:"dry",comparison_track:"t2",
  playable:true,compare_audio:true,details:{description:"Объём голоса",role:"Звукорежиссёр",format:"mix",
    public_work_url:"https://example.org/track",links:[],marker_ms:12000,lyrics:"Строчка",
    cues:[{position_ms:95000,label:"Вторая партия"}]},credits:[{id:"b",name:"Квартет",role:"Струнные"}]}
async function mounted(run:(host:HTMLDivElement,api:ReturnType<typeof vi.fn>)=>Promise<void>){
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  const api=vi.fn(async(path:string,method?:string)=>{
    if(path.startsWith("music/works?"))return {items:[path.includes("inbox=true")?
      {...song,my_role:"Сведение",status:"pending",my_decision:null}:song],next:null}
    if(path==="professional/catalog")return {items:[["Звукорежиссёр"]]}
    if(path==="professional/me")return {active:true,specialties:["Вокалист"]}
    if(path.startsWith("community/people?"))return {items:[
      {kind:"artist",mine:true,id:"a",name:"Себя нельзя"},
      {kind:"artist",mine:false,id:"b",name:"Квартет",specialties:["Скрипач"]}],next:null}
    if(method==="POST"||method==="PUT")return {status:"pending"}
    return {items:[]}
  })
  const session={api,me:{role:"user",city_id:"x"}} as unknown as Session
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  try{
    await act(async()=>root.render(<Portfolio session={session} mine/>))
    await run(host,api)
  }finally{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()}
}
const button=(el:Element,title:string)=>[...el.querySelectorAll("button")].find(b=>b.textContent?.trim()===title)!
const click=(el:Element,title:string)=>act(async()=>button(el,title).click())
const input=(el:Element,selector:string,v:string)=>act(async()=>{
  const field=el.querySelector<HTMLInputElement>(selector)!
  Object.getOwnPropertyDescriptor(field.tagName==="TEXTAREA"?HTMLTextAreaElement.prototype:HTMLInputElement.prototype,"value")!.set!.call(field,v)
  field.dispatchEvent(new Event("input",{bubbles:true}))
})

it("подбирает формат по профессии, оставляет выбор автору",()=>{
  expect(["Звукорежиссёр","Бэк-вокалист","Гитарист","Автор текста","Композитор","Битмейкер","Иллюстратор","Клипмейкер",
    "Маркетолог","Другое"].map(guess)).toEqual(["mix","vocal","part","lyrics","composer","beat","visual","video","promo","other"])
})

it("переходит к соавтору, исполнителю и нужной партии, сравнивает записи без копирования",async()=>{
  const play=vi.fn()
  window.addEventListener("zrd-play-tracks",play)
  try{
    await mounted(async host=>{
      expect(host.querySelector('[href="#artist/b"]')?.textContent).toContain("Струнные")
      expect(host.querySelector('[href="#artist/c"]')?.textContent).toBe("К исполнителю")
      expect(host.querySelector("a[target=_blank]")?.getAttribute("rel")).toContain("noreferrer")
      await click(host,"До обработки")
      await click(host,"После обработки")
      await click(host,"Слушать подряд")
      await click(host,"1:35 · Вторая партия")
      expect(play.mock.calls.map(c=>c[0].detail)).toEqual([{versions:["dry"]},{versions:["mix"]},
        {versions:["dry","mix"]},{versions:["mix"],startMs:95000}])
    })
  }finally{window.removeEventListener("zrd-play-tracks",play)}
})

it("передаёт отдельное подтверждение публикации роли",async()=>mounted(async(host,api)=>{
  await click(host,"На подтверждение")
  const submit=button(host,"Подтвердить участие")
  expect(submit.disabled).toBe(true)
  await act(async()=>host.querySelector<HTMLInputElement>(".tr-check input")!.click())
  expect(submit.disabled).toBe(false)
  await act(async()=>submit.click())
  expect(api).toHaveBeenCalledWith("music/works/w/decision","PUT",{decision:"accepted",public_credit:true})
}))

it("создаёт внешнюю работу с приглашением другого участника и согласием автора",async()=>mounted(async(host,api)=>{
  await click(host,"Добавить работу")
  const form=host.querySelector("form")!
  await input(form,'[name=title]',"Этюд")
  await input(form,'[name=description]',"Записала вокал")
  await click(form,"Вокалист")
  await click(form,"Основной вокал")
  await input(form,'[type=url]',"https://example.org/song")
  await input(form,'[placeholder="Имя или псевдоним"]',"Квартет")
  await act(async()=>form.querySelector<HTMLButtonElement>('[aria-label="Искать соавтора"]')!.click())
  expect(form.textContent).not.toContain("Себя нельзя")
  await act(async()=>form.querySelector<HTMLButtonElement>(".ed-replace")!.click())
  for(const name of ["external_rights","rights","placement"]){
    await act(async()=>form.querySelector<HTMLInputElement>('[name="'+name+'"]')!.click())
  }
  await act(async()=>form.dispatchEvent(new Event("submit",{bubbles:true,cancelable:true})))
  expect(api).toHaveBeenCalledWith("music/works","POST",expect.objectContaining({role:"Основной вокал",
    format:"vocal",credits:[{artist:"b",role:"Скрипач"}],external_rights:true,public_work_url:"https://example.org/song"}))
}))
