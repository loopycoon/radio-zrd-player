import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {Community} from "../src/Community"
import type {Session} from "../src/api"

const post="849db6cd-a35c-4dea-bfef-6382d790e455"
const track={kind:"track",id:"913af5cf-4cac-4c99-9cf4-d1c784840135",version:"demo-1",
  title:"Тишина",artist:"Первый снег",audio_url:"/api/v1/music/audio/demo-1"}
const list={kind:"playlist",id:"165a05d6-7715-4c57-afc5-45a8d567994c",title:"Утро",artist:"Северный дуэт"}
const release={kind:"release",id:"e009d4df-1f86-40cd-9099-e1d703363af9",title:"Весна",artist:"Северный дуэт",
  links:["https://music.example.com/album"]}
const entry={id:post,author_id:"me",name:"Северный дуэт",title:"Мастеринг",kind:"collaboration",edition:8,
  attrs:{direction:"offer",genres:"Trip-Hop",role:"Вокал",tags:"сэмпл",budget:"По запросу"},
  mine:true,state:"open",visibility:"members",links:["https://example.org/works"],body:"Помогу с записью",
  terms:"Бартер",work_mode:"remote",attachments:[track,list,release],reputation:10}

async function mount(section:"collaboration"|"news"){
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.stubGlobal("IntersectionObserver",undefined)
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  const api=vi.fn(async(path:string,method?:string,body?:unknown)=>{
    if(path.startsWith("community/posts?"))return {items:section==="news"?[]:[entry]}
    if(path.startsWith("community/media?"))return {items:[track],next:null}
    if(path==="professional/me")return {active:false}
    return {edition:9}
  })
  const session:Session={api:api as Session["api"],me:{city_id:"city",role:"user"},lab:false}
  await act(async()=>root.render(<Community session={session} section={section}/>))
  function button(title:string){
    const node=[...host.querySelectorAll("button")].find(b=>b.textContent?.trim()===title)
    if(!node)throw new Error("Button "+title+" missing")
    return node
  }
  return {host,api,button,click:(title:string)=>act(async()=>button(title).click()),
    close:async()=>{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()}}
}

it("редактирует объявление без потери условий и ссылок, снимает вложение",async()=>{
  const {api,host,click,close}=await mount("collaboration")
  try{
    expect(host.querySelector('a[href="#track/'+track.id+'/version/demo-1"]')).toBeTruthy()
    expect(host.querySelector('a[href="#playlist/'+list.id+'"]')).toBeTruthy()
    expect(host.querySelector('a[href="https://music.example.com/album"]')).toBeTruthy()
    expect(host.textContent).toContain("Репутация 10")
    const played=vi.fn()
    window.addEventListener("zrd-play-tracks",played,{once:true})
    await click("Слушать")
    expect(played.mock.calls[0][0].detail.versions).toEqual(["demo-1"])
    await click("Редактировать публикацию")
    const edit=host.querySelector<HTMLFormElement>(".feed-edit")!
    edit.querySelector<HTMLInputElement>('[name="role"]')!.value="Композитор"
    await act(async()=>edit.querySelector<HTMLButtonElement>('[aria-label="Открепить Утро"]')!.click())
    await act(async()=>edit.requestSubmit())
    expect(api).toHaveBeenCalledWith("community/posts/"+post+"/edition","PUT",expect.objectContaining({
      title:entry.title,body:entry.body,links:entry.links,edition:8,work_mode:"remote",compensation:"barter",
      attrs:expect.objectContaining({...entry.attrs,role:"Композитор",terms:"Бартер"}),
      attachments:{track:[track.id],release:[release.id]}}))
  }finally{await close()}
})

it("слушатель ищет предложения и прикрепляет трек по ID без загрузки",async()=>{
  const {api,host,click,close}=await mount("collaboration")
  try{
    await click("Предлагаю")
    await click("Фильтры")
    const filter=host.querySelector<HTMLFormElement>(".feed-search")!
    filter.querySelector<HTMLInputElement>('[name="genre"]')!.value="Рок"
    await act(async()=>filter.requestSubmit())
    const params=new URLSearchParams(api.mock.calls.at(-1)![0].split("?")[1])
    expect(params.get("genre")).toBe("Рок")
    expect(params.get("direction")).toBe("offer")
    await click("Создать объявление")
    await click("Прикрепить музыку")
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,270))})
    const form=host.querySelector<HTMLFormElement>(".feed-edit")!
    const add=form.querySelector<HTMLButtonElement>('[aria-label="Прикрепить Тишина"]')!
    await act(async()=>add.click())
    expect(add.disabled).toBe(true)
    form.querySelector<HTMLInputElement>('[name="title"]')!.value="Предлагаю"
    form.querySelector<HTMLTextAreaElement>('[name="body"]')!.value="Песни для радио"
    await act(async()=>form.requestSubmit())
    expect(api).toHaveBeenCalledWith("community/posts","POST",expect.objectContaining({
      attrs:expect.objectContaining({direction:"offer"}),attachments:{track:[track.id]}}))
  }finally{await close()}
})

it("публикация новости закрыта без профессионального профиля",async()=>{
  const {host,click,close}=await mount("news")
  try{
    await click("Новая публикация")
    expect(host.textContent).toContain("Заполните профессиональную карточку")
    expect(host.querySelector(".feed-edit")).toBeNull()
  }finally{await close()}
})
