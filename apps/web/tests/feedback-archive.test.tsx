import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {ReviewArchive,ReviewHost,FeedbackArchive} from "../src/FeedbackArchive"
import type {Session} from "../src/api"

it("сохраняет первый эфир и версию при переходе очереди во время ответа",async()=>{
  const api=vi.fn(async(path:string)=>{
    if(path.endsWith("/counts"))return {items:[{version:"A",total:1},{version:"B",total:0}]}
    if(path.endsWith("/mine"))return {items:[{title:"Ночная музыка",version:"A",track_id:"T",total:1,unread:1}]}
    if(path.endsWith("/items"))return {total:1,mine:true,title:"Ночная музыка",versions:[{id:"A",number:1}],
      items:[{id:"ref",stamp:"2026-12-15T02:30:00+04:00",version:"A",version_no:1,body:"Хороший вокал",
        name:"Слушатель",position_ms:83000,reactions:0,replies:0,unread:true}]}
    return {items:[]}
  })
  const session={api,lab:false,me:{role:"user",city_id:"a"}} as unknown as Session
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  const draw=(version:string)=>act(async()=>root.render(<>
    <ReviewHost session={session}/><ReviewArchive key={version} version={version} airing={"air"+version} session={session}/>
  </>))
  const click=(text:string)=>act(async()=>[...document.querySelectorAll("button")].find(b=>b.textContent===text)!.click())
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  try{
    await draw("A")
    await click("Все отзывы (1)")
    await click("Этот эфир")
    expect(api).toHaveBeenCalledWith("feedback/archive/items","POST",expect.objectContaining({version:"A",airing:"airA"}))
    expect(document.body.textContent).toContain("01:23")
    await click("Ответить")
    const input=document.querySelector("textarea")!
    await act(async()=>{
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")!.set!.call(input,"Благодарю")
      input.dispatchEvent(new Event("input",{bubbles:true}))
    })
    await draw("B")
    expect(document.body.textContent).toContain("Все отзывы (0)")
    await click("Отправить ответ")
    expect(api).toHaveBeenCalledWith("feedback/archive/action","POST",
      expect.objectContaining({action:"reply",version:"A",review:"ref",body:"Благодарю"}))
    await act(async()=>root.render(<FeedbackArchive session={session}/>))
    expect(host.textContent).toContain("Ночная музыка")
    expect(host.textContent).toContain("Не прочитано 1")
  }finally{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()}
})
