import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {Portfolio} from "../src/Portfolio"
import type {Session} from "../src/api"

const base={owner_id:"owner",name:"Квартет",mine:true,status:"declared",
  details:{description:"Аранжировка",role:"Гитарист",format:"part",links:[]}}
const works=[{...base,id:"first",title:"Колыбельная",version:"one",track_id:"a"},
  {...base,id:"second",title:"Ветер",version:"two",track_id:"b"}]
const cast=(ids:string[])=>ids.map(id=>{
  const row=works.find(item=>item.id===id)!
  return {id,title:row.title,role:row.details.role,version:row.version,track_id:row.track_id,playable:true}
})

it("изменяет порядок на витрине и оставляет полный каталог доступным",async()=>{
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  let order=["first"], revision=3
  const api=vi.fn(async(path:string,method?:string,body?:{music:string[],revision:number})=>{
    if(path==="music/works/showcase"&&method==="PUT"){
      if(!body||body.revision!==revision)throw Error("revision")
      order=body.music
      return {music:cast(order),photos:[],revision:++revision}
    }
    if(path.startsWith("music/works?"))return {items:works.map(row=>({...row,mine:!path.includes("owner=")})),
      showcase:{music:cast(order),photos:[],revision:path.includes("owner=")?undefined:revision},next:null}
    return {items:[]}
  })
  const session={api,lab:false,me:{role:"user",city_id:"city"}} as unknown as Session
  function click(title:string) {
    const button=Array.from(host.querySelectorAll("button")).find(node=>node.textContent?.trim()===title||
      node.getAttribute("aria-label")===title)
    if(!button)throw Error("missing "+title)
    return act(async()=>button.click())
  }
  try{
    await act(async()=>root.render(<Portfolio session={session} mine/>))
    await click("Настроить витрину")
    await click("На витрину")
    expect(api).toHaveBeenCalledWith("music/works/showcase","PUT",{music:["first","second"],photos:[],revision:3})
    await click("Переместить работу 2 выше")
    expect(order).toEqual(["second","first"])
    await click("Убрать работу 2 с витрины")
    expect(order).toEqual(["second"])
    expect(host.querySelectorAll(".zr-works>article")).toHaveLength(2)
    await act(async()=>root.render(<Portfolio session={session} owner="owner" key="viewer"/>))
    expect(host.querySelector(".wk-showcase")?.textContent).toContain("Ветер")
    expect(host.querySelector(".wk-showcase")?.textContent).not.toContain("Колыбельная")
    expect(host.querySelectorAll(".zr-works>article")).toHaveLength(2)
    expect(host.textContent).not.toContain("Настроить витрину")
  }finally{
    await act(async()=>root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
