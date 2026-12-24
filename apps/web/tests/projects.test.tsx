import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {Projects,ProjectInvite,ProjectHistory} from "../src/Projects"
import type {Session} from "../src/api"

it("передаёт привязку к работе и не дублирует заявку после тайм-аута",async()=>{
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const api=vi.fn().mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce({id:"project"})
  const session={api,lab:false,me:{role:"user",city_id:"x"}} as Session
  try{
    await act(async()=>root.render(<ProjectInvite session={session} target="artist" work="work"/>))
    await act(async()=>host.querySelector("button")!.click())
    const form=document.querySelector("form.pj-form")!
    const values={title:"Премьера",task:"Съёмка",terms:"Совместно",partner_role:"Режиссёр",initiator_role:"Музыкант"}
    Object.entries(values).forEach(([name,value])=>{
      const input=form.querySelector<HTMLInputElement>('[name="'+name+'"]')!
      input.value=value
    })
    const submit=()=>act(async()=>{form.dispatchEvent(new Event("submit",{bubbles:true,cancelable:true}))})
    await submit()
    expect(api).toHaveBeenCalledWith("projects","POST",expect.objectContaining({...values,target:"artist",work:"work"}))
    await submit()
    expect(api.mock.calls[1][2].request_id).toBe(api.mock.calls[0][2].request_id)
    expect(document.body.textContent).toContain("Предложение отправлено")
  }finally{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()}
})

it("открывает ролевые вкладки и не показывает личные условия в истории",async()=>{
  const host=document.createElement("div")
  const root=createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const entry={id:"project",revision:4,title:"Новая музыка",state:"completed",terms:"Частная договорённость",
    created_at:"2026-12-15",finished_at:"2026-12-15",members:[{name:"А",leader:true,mine:true},{name:"Б",leader:false}]}
  const api=vi.fn().mockResolvedValue({items:[entry]})
  const session={api,lab:false,me:{role:"user",city_id:"x"}} as Session
  try{
    await act(async()=>root.render(<Projects session={session}/>))
    expect(host.textContent).not.toContain("Обращения к модератору")
    await act(async()=>[...host.querySelectorAll("button")].find(b=>b.textContent==="Завершённые")!.click())
    expect(api).toHaveBeenCalledWith("projects?tab=completed&offset=0")
    await act(async()=>[...host.querySelectorAll("button")].find(b=>b.textContent==="Подтвердить вклад для репутации")!.click())
    expect(api).toHaveBeenCalledWith("projects/project","PATCH",{revision:4,action:"credit"})
    await act(async()=>root.render(<ProjectHistory session={session} target="artist"/>))
    expect(host.textContent).toContain("Новая музыка")
    expect(host.textContent).not.toContain("Частная договорённость")
  }finally{await act(async()=>root.unmount());vi.unstubAllGlobals()}
})

it("адресует отзыв конкретному участнику и подтверждает вклад только выбранного исполнителя",async()=>{
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const entry={id:"team",revision:8,title:"Команда",state:"completed",
    created_at:"2026-12-15",finished_at:"2026-12-15",members:[
      {key:"h",name:"Анна",leader:true,mine:true,role:"Автор"},
      {key:"v",name:"Иван",role:"Вокал"},
      {key:"m",name:"Алексей",role:"Сведение",helps:"v",to_me:"Личный ответ"}]}
  const api=vi.fn().mockResolvedValue({teams:true,items:[entry]})
  const session={api,lab:false,me:{role:"admin",city_id:"x"}} as Session
  try{
    await act(async()=>root.render(<Projects session={session}/>))
    const click=(label:string,index=0)=>act(async()=>[...host.querySelectorAll("button")]
      .filter(b=>b.textContent===label)[index].click())
    expect(host.textContent).toContain("Личный ответ")
    expect(host.textContent).toContain("Бесплатная помощь для Иван")
    await click("Оставить отзыв",1)
    const form=host.querySelector("form.pj-form")!
    expect(form.textContent).toContain("Алексей")
    form.querySelector("textarea")!.value="Отличное сведение"
    await act(async()=>{form.dispatchEvent(new Event("submit",{bubbles:true,cancelable:true}))})
    expect(api).toHaveBeenCalledWith("projects/team","PATCH",{revision:8,action:"review",member:"m",note:"Отличное сведение"})
    await click("Учесть вклад в репутации",0)
    expect(api).toHaveBeenCalledWith("projects/team","PATCH",{revision:8,action:"credit",member:"v"})
  }finally{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()}
})

it("согласует расширение команды до подтверждения результата и передаёт получателя помощи",async()=>{
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const entry={id:"team",revision:5,title:"Совместно",state:"active",terms:"Обмен",
    created_at:"2026-12-15",result:"Песня",members:[
      {key:"a",name:"Анна",leader:true,role:"Автор",contribution:"Текст"},
      {key:"v",name:"Иван",mine:true,role:"Вокал",contribution:"Партия"},
      {key:"t",name:"Мария",pending:true,role:"Сведение"}]}
  const api=vi.fn().mockResolvedValue({teams:true,items:[entry]})
  const session={api,lab:false,me:{role:"user",city_id:"x"}} as Session
  const click=(label:string)=>act(async()=>[...host.querySelectorAll("button")].find(b=>b.textContent===label)!.click())
  try{
    await act(async()=>root.render(<Projects session={session}/>))
    expect(host.textContent).not.toContain("Подтвердить результат")
    expect(host.textContent).not.toContain("Пригласить участника")
    await click("Разрешить приглашение")
    expect(api).toHaveBeenCalledWith("projects/team","PATCH",{revision:5,action:"allow",member:"t"})
    await click("Указать вклад и результат")
    const form=host.querySelector("form.pj-form")!
    const options=form.querySelector("select")!
    expect(options.options).toHaveLength(2)
    options.value="a"
    await act(async()=>{form.dispatchEvent(new Event("submit",{bubbles:true,cancelable:true}))})
    expect(api).toHaveBeenCalledWith("projects/team","PATCH",expect.objectContaining({revision:5,action:"edit",helps:"a"}))
  }finally{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()}
})
