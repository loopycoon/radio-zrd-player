import { afterEach,beforeEach,expect,it,vi } from "vitest"
import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import type { Session } from "../src/api"
import { RequestError } from "../src/api"
import { ArtistSheet } from "../src/ArtistSheet"
import { ArtworkView } from "../src/Artwork"


const art="cccccccc-bbbb-4ccc-8ddd-111111111111"
const form={name:"Страница",specialties:["Артист","Звукорежиссёр"],avatar:art,profile_cover:art,
  links:[{label:"Страница",url:"https://example.org",visible:true}]}
const api=vi.fn(), upload=vi.fn()
const session:Session={api,me:{role:"user",city_id:"a"},lab:false,uploadArtwork:upload}
let host:HTMLElement,root:Root
beforeEach(()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.stubGlobal("IntersectionObserver",undefined)
  host=document.createElement("div")
  document.body.append(host)
  root=createRoot(host)
  api.mockReset().mockImplementation(async (path:string)=>{
    if(path==="music/me/page") return {form,revision:5,published:true}
    if(path.startsWith("studio/images/")) return {webp:"AAAA"}
    return {}
  })
  upload.mockReset()
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})
const render=()=>act(async()=>root.render(<ArtistSheet session={session} close={vi.fn()} done={vi.fn()} preview={vi.fn()} suspended={false}/>))
function button(label:string,scope:ParentNode=host) {
  const match=[...scope.querySelectorAll("button")].find(b=>b.textContent?.trim()===label || b.getAttribute("aria-label")===label)
  if (!match) throw Error("missing "+label)
  return match
}
const click=(name:string,scope?:ParentNode)=>act(async()=>button(name,scope).click())
async function edit(input:HTMLInputElement,text:string) {
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(input,text)
    input.dispatchEvent(new Event("input",{bubbles:true}))
  })
}

const select=async(kind:string,file:File)=>{
  const node=host.querySelector<HTMLInputElement>(".ap-"+kind+" input[type=file]")!
  Object.defineProperty(node,"files",{configurable:true,value:[file]})
  await act(async()=>{node.dispatchEvent(new Event("change",{bubbles:true}))})
}
function canvas(width=2048,height=1365) {
  vi.stubGlobal("Image",class {
    naturalWidth=width
    naturalHeight=height
    onload=vi.fn()
    set src(_:string){this.onload()}
  })
  vi.stubGlobal("FileReader",class {
    result="data:image/webp;base64,AAAA"
    onload=vi.fn()
    readAsDataURL(){this.onload()}
  })
  vi.spyOn(HTMLCanvasElement.prototype,"getContext").mockReturnValue({drawImage:vi.fn(),fillRect:vi.fn()} as unknown as CanvasRenderingContext2D)
  vi.spyOn(HTMLCanvasElement.prototype,"toBlob").mockImplementation(cb=>cb(new Blob(["body"],{type:"image/png"})))
}
const jpg=()=>new File([new Uint8Array([255,216,255,1])],"foo.jpg")

it("объясняет причины отказа и не теряет установленные фотографии и поля",async()=>{
  await render()
  expect(button("Далее").disabled).toBe(false)
  const name=host.querySelector<HTMLInputElement>(".ap-section input[type=text]")!
  await edit(name,"Другая")
  await select("avatar",new File(["RIFF"],"file.jpg"))
  expect(host.textContent).toContain("Поддерживаются JPG")
  const file=jpg()
  Object.defineProperty(file,"size",{value:10_000_001})
  await select("avatar",file)
  expect(host.textContent).toContain("10 МБ")
  canvas(6001,4000)
  await select("profile",jpg())
  expect(host.textContent).toContain("24 Мп")
  expect(button("Далее").disabled).toBe(false)
  expect(name.value).toBe("Другая")
  await click("В черновик")
  expect(api.mock.calls.find(([,m])=>m==="PUT")?.[2].form).toMatchObject({avatar:art,profile_cover:art,name:"Другая"})
  expect(upload).not.toHaveBeenCalled()
})

it("объясняет блокировку для двух кадров и разрешает повтор после сетевого отказа",async()=>{
  canvas()
  await render()
  const file=jpg()
  await select("avatar",file)
  await select("profile",file)
  expect(button("Далее").disabled).toBe(true)
  await click("К аватару")
  expect(document.activeElement?.closest(".ap-avatar")).toBeTruthy()
  await click("Отменить",host.querySelector(".ap-avatar")!)
  expect(button("Далее").disabled).toBe(true)
  await click("К баннеру")
  expect(document.activeElement?.closest(".ap-profile")).toBeTruthy()
  upload.mockRejectedValueOnce(new RequestError(0,"")).mockResolvedValueOnce({id:art})
  await click("Применить кадр")
  expect(host.textContent).toContain("Нет связи с сервером")
  expect(button("Применить кадр").disabled).toBe(false)
  await click("Применить кадр")
  expect(button("Далее").disabled).toBe(false)
  await select("profile",file)
  await click("Отменить")
  expect(button("Далее").disabled).toBe(false)
  await click("Далее")
  expect(button("Музыка").getAttribute("aria-pressed")).toBe("true")
})

it("сохраняет порядок и видимость ссылок со специальностью, независимо от общих платформ",async()=>{
  await render()
  await click("Музыка")
  const cards=host.querySelectorAll(".zr-specialty")
  async function add(card:Element,label:string,url:string) {
    await click("Добавить ещё ссылку",card)
    const row=[...card.querySelectorAll(".ap-social")].at(-1)!
    await edit(row.querySelector<HTMLInputElement>("input[type=text]")!,label)
    await edit(row.querySelector<HTMLInputElement>("input[type=url]")!,url)
  }
  await add(cards[0],"Работа","https://example.org/1")
  await add(cards[0],"Концерт","https://example.org/2")
  await add(cards[1],"Запись","http://example.org/3")
  await click("Выше · Концерт")
  await click("Опустить специальность Артист")
  await click("В черновик")
  expect(host.textContent).toContain("Проверьте HTTPS-ссылку")
  expect(api.mock.calls.some(([,m])=>m==="PUT")).toBe(false)
  await edit(cards[1].querySelector<HTMLInputElement>("input[type=url]")!,"https://example.org/3")
  await act(async()=>cards[1].querySelector<HTMLInputElement>("[role=switch]")!.click())
  await click("В черновик")
  const body=api.mock.calls.find(([,m])=>m==="PUT")![2].form
  expect(body.links).toEqual(form.links)
  expect(body.specialty_cards).toMatchObject([
    {specialty:"Звукорежиссёр",links:[{label:"Запись",visible:false}]},
    {specialty:"Артист",links:[{label:"Концерт"},{label:"Работа"}]}
  ])
})

it("запрашивает большую версию через защищённый API и не дублирует вложенные кнопки",async()=>{
  await act(async()=>root.render(<>
    <button type="button"><ArtworkView api={api} artwork={art}/></button>
    <ArtworkView api={api} artwork={art} kind="avatar" zoom/>
  </>))
  expect(host.querySelectorAll("[role=button]")).toHaveLength(1)
  expect(api.mock.calls.some(([p])=>p.endsWith("?large=true"))).toBe(false)
  await act(async()=>host.querySelector<HTMLElement>("[role=button]")!.click())
  expect(api).toHaveBeenCalledWith("studio/images/"+art+"?large=true")
  await click("Увеличить",document)
  expect(document.querySelector(".zrd-photo-controls")?.textContent).toContain("150%")
  await click("Сбросить масштаб",document)
  await click("Закрыть фото",document)
  expect(document.querySelector("dialog")).toBeNull()
})
