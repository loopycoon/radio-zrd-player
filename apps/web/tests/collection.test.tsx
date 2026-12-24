import {act} from "react"
import {createRoot} from "react-dom/client"
import {it,vi,expect} from "vitest"
import {PersonalRadio} from "../src/PersonalRadio"
import type {Session} from "../src/api"

it("циклическая подборка запрашивает одну категорию, без подмены предпочтений и общего эфира",async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  const requests:{route:string,body:unknown}[]=[]
  const api=vi.fn(async(route:string,_method?:string,body?:unknown)=>{
    requests.push({route,body})
    if(route==="radio/preferences")return {filters:{station:"main"},genres:[],styles:[],history:[],recent:[],favorites:{},keys:[]}
    return {total:2,items:["alpha","beta"].map(id=>({id,track_id:id,title:id,artist:"Artist",used_ai:true}))}
  })
  const play=vi.spyOn(HTMLMediaElement.prototype,"play").mockResolvedValue(undefined)
  vi.spyOn(HTMLMediaElement.prototype,"pause").mockImplementation(()=>{})
  vi.spyOn(HTMLMediaElement.prototype,"load").mockImplementation(()=>{})
  try{
    await act(async()=>root.render(<PersonalRadio collection initial="ai" api={api as Session["api"]} back={()=>{}}/>))
    expect(requests.at(-1)).toMatchObject({route:"radio/selection",body:{filters:{station:"ai"},collection:true}})
    const player=host.querySelector("audio")!
    expect(player.src).toContain("/personal/ai/alpha")
    for(const name of ["beta","alpha"]){
      await act(async()=>{player.dispatchEvent(new Event("ended"))})
      expect(player.src).toContain("/personal/ai/"+name)
    }
    expect(play).toHaveBeenCalledTimes(3)
  }finally{
    await act(async()=>root.unmount())
    host.remove()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  }
})
