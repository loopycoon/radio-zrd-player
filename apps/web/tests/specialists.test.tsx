import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {type Session} from "../src/api"
import {Formula} from "../src/Specialists"

it("Owner approves only the currently previewed coefficient set",async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  const changed=vi.fn()
  const current={revision:2,work_weight:0,partner_weight:0}
  const api=vi.fn(async(_path:string,_method?:string,body?:{action:string})=>{
    if(!body)return current
    if(body.action==="preview")return {preview:"abc",affected:1,previous_count:0,new_count:1,examples:[]}
    return {...current,work_weight:5,revision:3}
  })
  const session={api,me:{role:"owner"}} as unknown as Session
  const setValue=async(value:string)=>act(async()=>{
    const field=host.querySelector("input")!
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(field,value)
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
  const preview=()=>act(async()=>{host.querySelector("form")!.dispatchEvent(new Event("submit",{bubbles:true,cancelable:true}))})
  const approval=()=>host.querySelector<HTMLButtonElement>("button.primary")
  try{
    await act(async()=>root.render(<Formula session={session} onChange={changed}/>))
    expect(approval()).toBeNull()
    await setValue("3")
    await preview()
    expect(approval()).toBeTruthy()
    await setValue("5")
    expect(approval()).toBeNull()
    await preview()
    await act(async()=>approval()!.click())
    expect(api).toHaveBeenLastCalledWith("charts/coefficients","POST",{...current,work_weight:5,action:"approve",preview:"abc"})
    expect(changed).toHaveBeenCalledTimes(1)
    expect(approval()).toBeNull()
  }finally{
    await act(async()=>root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
