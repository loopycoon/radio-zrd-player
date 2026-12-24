import {act} from "react"
import {createRoot,type Root} from "react-dom/client"
import {afterEach,beforeEach,expect,it,vi} from "vitest"
import type {Session} from "../src/api"
import {Follows} from "../src/Follows"
import {Notifications} from "../src/Notifications"
import {Listener} from "../src/Community"

const handle="abc3".repeat(16)
const row={id:handle,kind:"listener",name:"Ольга",stamp:"2026-12-15T00:00:00Z",action:"follow",
  following:true,mine:false,genres:[],styles:[],skills:[],formats:[]}
const notice={id:"follow:"+"d".repeat(64),title:"Ольга",kind:"follow",category:"subscription",
  happened_at:row.stamp,href:"#music",related_href:"#following",focus:handle}
let host:HTMLDivElement,root:Root
beforeEach(()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host=document.createElement("div")
  document.body.append(host)
  root=createRoot(host)
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

function click(name:string){
  const button=Array.from(document.querySelectorAll("button")).find(x=>x.textContent?.trim()===name)
  if(!button)throw new Error(name)
  return act(async()=>button.click())
}

function setup(){
  let followed=true, read=false
  const api=vi.fn(async(path:string,method?:string,body?:{enabled:boolean})=>{
    if(path.startsWith("notifications/read")){read=true;return {read:true,count:1}}
    if(path.startsWith("notifications?"))return {
      items:[{...notice,read_at:read?row.stamp:null}], unread:read?0:1, quiet_supported:true,
      preferences:{categories:{subscription:true}, timezone:"Europe/Samara",quiet:"off"}
    }
    if(path==="community/follows"){
      if(method==="PUT"){followed=!!body?.enabled;return {enabled:followed}}
      return {items:[]}
    }
    if(path==="community/listeners/"+handle)return {...row,following:followed}
    if(path.startsWith("community/subscriptions?")){
      const empty=path.includes("tab=following")&&!followed
      return {items:empty?[]:[{...row,following:followed}],next:null}
    }
    if(path.includes("history"))return {items:[]}
    return {}
  })
  const session:Session={lab:false,api:api as Session["api"],me:{role:"user",city_id:"city"}}
  return {api,session}
}

it("ведёт из уведомления на доступную карточку подписчика с публичным ключом",async()=>{
  const {api,session}=setup()
  await act(async()=>root.render(<Notifications session={session}/>))
  const link=host.querySelector<HTMLAnchorElement>("a[href='#following']")!
  link.addEventListener("click",e=>e.preventDefault())
  await act(async()=>link.click())
  await act(async()=>root.render(<Follows session={session}/>))
  expect(api).toHaveBeenCalledWith("community/subscriptions?tab=followers&offset=0&focus="+handle)
  expect(host.textContent).toContain("Ольга")
  expect(host.textContent).not.toContain(handle)
  await click("Все подписчики")
  expect(api).toHaveBeenCalledWith("community/subscriptions?tab=followers&offset=0")
  await click("Подписки")
  await click("Отписаться")
  expect(api).toHaveBeenCalledWith("community/follows","PUT",{kind:"listener",subject:handle,enabled:false})
  expect(host.textContent).toContain("пока нет открытых карточек")
  await click("История")
  expect(api).toHaveBeenCalledWith("community/subscriptions?tab=history&offset=0")
  expect(host.textContent).toContain("Ольга")
})

it("сохраняет текущую подписку прямо в карточке слушателя",async()=>{
  const {api,session}=setup()
  await act(async()=>root.render(<Listener session={session} id={handle} close={()=>{}}/>))
  await click("Отписаться")
  await click("Подписаться")
  expect(api).toHaveBeenCalledWith("community/follows","PUT",{kind:"listener",subject:handle,enabled:true})
  expect(document.body.textContent).toContain("Отписаться")
})

it("фильтрует категории на сервере и обновляет счётчик после массовой отметки",async()=>{
  const {api,session}=setup()
  await act(async()=>root.render(<Notifications session={session}/>))
  const filter=host.querySelector("select")!
  await act(async()=>{
    filter.value="subscription"
    filter.dispatchEvent(new Event("change",{bubbles:true}))
  })
  expect(api).toHaveBeenCalledWith("notifications?unread=false&category=subscription")
  await click("Прочитать всё во всех категориях")
  expect(api).toHaveBeenCalledWith("notifications/read","PUT")
  expect(host.textContent).toContain("Непрочитанных: 0")
})
