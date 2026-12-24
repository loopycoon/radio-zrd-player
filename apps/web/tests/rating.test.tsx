import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {TrackRating} from "../src/TrackRating"
import {Feedback} from "../src/Feedback"
import type {Session} from "../src/api"
import type {Target} from "../src/icy"

const review="Хорошее вступление с тембром баса и вокала."
const first="ac8a094b-a191-4332-bbbc-3a7d39419b5b"
const old={body:review,id:first}
const summary={likes:0,dislikes:0,my_vote:null,can_vote:true,can_change:true,
  minimum_comment:30,sources:[old],comments:[]}

async function fixture(test:(f:{
  host:HTMLDivElement,render:(version:string)=>Promise<void>,click:(text:string)=>Promise<void>,
  input:(text:string)=>Promise<void>,pick:()=>Promise<void>,requests:{path:string,data:any}[]
})=>Promise<void>,radio=false,retry=false){
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  const requests:{path:string,data:any}[]=[]
  const api=vi.fn(async(path:string,method?:string,data?:any)=>{
    if(path==="feedback/archive/counts")return {items:[]}
    const info={...summary,track_version_id:path.split("/")[1]}
    if(!method)return info
    requests.push({path,data})
    if(retry&&requests.length===1)throw new Error("offline")
    return {...info,...data,my_vote:data.value?{request_id:data.request_id,value:data.value}:null}
  })
  const session={api,me:{role:"user",city_id:"city"},lab:false,accountId:"fixture"} as Session
  const render=async(version:string)=>{
    const target={airing_id:first,version_id:version,station_id:"main",sequence:1,selection:"history"} as Target
    await act(async()=>root.render(radio?<Feedback target={target} api={session.api} close={()=>{}}/>:
      <TrackRating session={session} version={version}/>))
  }
  const click=async(text:string)=>{
    const button=[...host.querySelectorAll("button")].find(b=>b.textContent?.trim().startsWith(text))
    expect(button,text).toBeTruthy()
    await act(async()=>button!.click())
  }
  const input=async(text:string)=>{
    const field=host.querySelector("textarea")!
    await act(async()=>{
      Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),"value")!.set!.call(field,text)
      field.dispatchEvent(new Event("input",{bubbles:true}))
    })
  }
  const pick=async()=>{
    const field=host.querySelector("select")!
    await act(async()=>{field.value=first;field.dispatchEvent(new Event("change",{bubbles:true}))})
  }
  try{
    await render("v1")
    await test({host,render,click,input,pick,requests})
  }finally{
    await act(async()=>root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
}

it("не отправляет лайк без отзыва или с эмодзи, сохраняет версию при смене трека",async()=>{
  await fixture(async({host,render,click,input,requests})=>{
    await click("Лайк")
    expect(host.textContent).toContain("Расскажи, что тебе понравилось")
    await click("Отправить")
    await input("🍎".repeat(32))
    await click("Отправить")
    expect(requests).toEqual([])
    await input(review)
    await render("v2")
    expect(host.textContent).toContain("предыдущем треке")
    await click("Отправить")
    expect(requests).toEqual([{path:"ratings/v1",data:{value:1,comment:review,request_id:expect.any(String)}}])
  })
})

it("использует собственный отзыв, сохраняет запрос при потере ответа и снимает только свою оценку",async()=>{
  await fixture(async({host,click,pick,requests})=>{
    await click("Дизлайк")
    expect(host.textContent).toContain("Напиши, что можно улучшить")
    await pick()
    await click("Отправить")
    await click("Подтвердить повтор")
    expect(requests[0]).toEqual(requests[1])
    expect(requests[0].data).toMatchObject({source_id:first,comment:"",value:-1})
    await click("Отозвать голос")
    expect(requests[2].data).toMatchObject({withdraw_vote_id:requests[0].data.request_id,comment:"",value:null})
  },false,true)
})

it("разрешает короткий самостоятельный комментарий",async()=>{
  await fixture(async({click,input,requests})=>{
    await click("Без оценки")
    await input("Спасибо!")
    await click("Отправить")
    expect(requests[0].data).toMatchObject({comment:"Спасибо!",value:null})
  })
})

it("передаёт ссылку на свой комментарий в эфире только после явного подтверждения",async()=>{
  await fixture(async({click,pick,requests})=>{
    await click("Лайк")
    await click("Отправить")
    expect(requests).toEqual([])
    await pick()
    await click("Отправить")
    expect(requests[0].data).toMatchObject({source_id:first,comment:"",value:1,track_version_id:"v1",
      selection:"history",playback_session_id:first})
  },true)
})
