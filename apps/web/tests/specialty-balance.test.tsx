import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import type {Session} from "../src/api"
import {Reputation} from "../src/Reputation"

it("показывает реальную роль и полученный отзыв, ведёт к проекту и убирает данные при смене сессии", async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  const api=vi.fn(async(path:string)=>path==="reputation/specialties?page=1"?{
    specialties:[{role:"Вокалист",works:1,reviews:1,points:20}],
    items:[{id:"0913cc04-019e-4224-aae5-bae18c6f12db",title:"Без сна",finished_at:"2026-12-15T06:00:00Z",
      role:"Вокалист",points:20,contribution:"Бэк-вокал",reviews:[{role:"Автор",body:"Точная партия"}]}],has_more:false
  }:{total:20,items:[],has_more:false})
  const session={api,me:{role:"user",city_id:"city"},lab:false} as unknown as Session
  try{
    await act(async()=>root.render(<Reputation session={session}/>))
    const open=Array.from(host.querySelectorAll("button")).find(b=>b.textContent==="Специальности")
    await act(async()=>open!.click())
    expect(api).toHaveBeenLastCalledWith("reputation/specialties?page=1")
    expect(host.textContent).toContain("Вокалист")
    expect(host.textContent).toContain("Баллы за вклад · 20")
    expect(host.textContent).toContain("Точная партия")
    expect(host.querySelector('a[href="#projects"]')?.textContent).toContain("Открыть проект")
    const another={...session,api:vi.fn(async()=>({items:[],specialties:[],has_more:false})) as Session["api"]}
    await act(async()=>root.render(<Reputation session={another}/>))
    expect(host.textContent).not.toContain("Точная партия")
    expect(host.textContent).toContain("все участники подтвердят результат")
  }finally{
    await act(async()=>root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
