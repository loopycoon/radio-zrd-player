import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { App } from "../src/App"

const user = {id:"00000000-0000-4000-8200-000000000001", first_name:"Иван",last_name:"Лесной",telegram_id:"71001",username:"lesnoy",role:"user", access_revision:1, grants:[]}
const moderator = {...user, id:"00000000-0000-4000-8200-000000000002", role:"moderator",telegram_id:"71002",artist_name:"Лесной сон",username:null,
  access_revision:4, grants:["queue"]}
const admin = {...user, id:"00000000-0000-4000-8200-000000000003", role:"admin",first_name:"",last_name:"",username:null,telegram_id:"71003"}
const owner = {...user, id:"00000000-0000-4000-8200-000000000004", role:"owner"}
let role = ""
let rejected = 0
let empty = false
let root: Root
let host: HTMLDivElement
const reads: string[] = []
const writes: object[] = []
let testers: string[]
let channel: number | undefined
let groupBeta: boolean
let revision: number

beforeEach(() => {
  history.replaceState(null, "", "/")
  role = "owner"
  rejected = 0
  empty = false
  reads.length = writes.length = 0
  testers = []
  channel = undefined
  groupBeta = false
  revision = 7
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.stubGlobal("fetch",async (url:string, opts:RequestInit) => {
    if (url === "/lab/launch") return Response.json({init_data:"test"})
    if (url.endsWith("/auth/telegram")) return Response.json({access_token:"test-only",me:{city_id:"x",role}})
    if (url === "/lab/on-air") return Response.json({})
    if (url === "/api/v1/professional/me") return Response.json({active:false,specialties:[]})
    if (url === "/api/v1/moments/preferences") return Response.json({enabled:false})
    if (url === "/api/v1/notifications?limit=1&unread=true") return Response.json({unread:0})
    const path = url.replace("/api/v1/admin/","")
    if (path === "users/search") {
      const {page, q, sort, role:filter} = JSON.parse(String(opts.body))
      expect(opts.method).toBe("POST")
      reads.push("users"+(page>1?"-next":""))
      const rows = empty || page>1 ? [] : [user,moderator,...(role==="owner"?[admin]:[])]
      const items = rows.filter(r=>(!filter||r.role===filter) && (!q||r.telegram_id===q))
      if (sort==="activity_asc") items.reverse()
      return Response.json({items,total:items.length,has_more:page===1 && !q,page,page_size:25})
    }
    if (path.endsWith("/history?page=1")) {
      return Response.json({items:[{id:"event",created_at:"2026-12-01T10:00:00Z",
        from_role:"user",to_role:"moderator",revoked_grants:[],reason:"Ведёт форум"}],has_more:false})
    }
    if (path.startsWith("testers")) {
      if (opts.method === "GET") {
        reads.push(path)
        return Response.json({subscription_channel:channel,items:testers.map(telegram_id => ({telegram_id})),group_beta:groupBeta,revision})
      }
      const body = opts.body ? JSON.parse(String(opts.body)) : undefined
      writes.push({path,method:opts.method,body})
      if (path === "testers/group-beta") {
        if (body.expected_revision !== revision) return Response.json({error:{code:"stale_revision"}},{status:409})
        groupBeta = body.enabled
        return Response.json({group_beta:groupBeta,revision:++revision})
      }
      if (rejected) return Response.json({error:{code:"tester_protected",message:"private-payload"}}, {status:rejected})
      const id = body?.telegram_id ?? path.split("/")[1]
      testers = opts.method === "POST" ? [...testers,id] : testers.filter(value => value !== id)
      return Response.json({telegram_id:id})
    }
    if (opts.method === "POST") {
      writes.push({path, ...JSON.parse(String(opts.body))})
      if (rejected) return Response.json({error:{code:"stale_revision"}},{status:rejected})
      return Response.json({access_revision:5})
    }
    reads.push(path)
    if (path === "config") return Response.json({revision:2, labels:{},values:{}})
    if (path === "audit?offset=0") return Response.json({items:[
      {id:"e1",target_id:moderator.id,actor_id:owner.id,request_id:"request",
        action:"role.changed",diff:{role:["moderator","user"],grants:[["queue"],[]]},
        reason:"Уточнение",created_at:"2026-12-13T10:00:00Z"},
      {id:"e2",target_id:"batch",actor_id:owner.id,request_id:"request-2",
        action:"cities.import.test",diff:{rows:127,changed:0,source:"Test source",release:"2026-01-01",
          missing:null,nested:{ok:true},multiple:[1,2,3]},
        reason:"Проверка импорта",created_at:"2026-12-13T09:00:00Z"}
    ]})
    throw new Error("Unexpected request")
  })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  history.replaceState(null, "", "/")
  vi.unstubAllGlobals()
})
// Send the browser's hashchange deterministically, without a deferred event leaking into another test.
const follow = (hash:string) => act(async () => {
  history.replaceState(null, "", hash)
  window.dispatchEvent(new HashChangeEvent("hashchange"))
})
async function render() {
  await act(async () => root.render(<App/>))
  expect(host.querySelector('nav a[aria-current="page"]')?.textContent).toBe("Эфир")
  expect(host.querySelector("main.radio-test")).not.toBeNull()
  expect(host.querySelector(".dashboard")).toBeNull()
  expect(reads).toEqual([])
  expect(writes).toEqual([])
  await act(async () => host.querySelector<HTMLAnchorElement>('nav a[href="#cabinet"]')!.click())
  expect(host.querySelector("h1")?.textContent).toBe("Мой кабинет")
  expect(reads).toEqual([])
  const manage = host.querySelector<HTMLAnchorElement>('a[href="#manage"]')
  if (role === "user" || role === "moderator") {
    expect(manage).toBeNull()
    await follow("#manage")
    expect(host.textContent).toContain("Раздел недоступен")
    expect(host.querySelector(".dashboard")).toBeNull()
    expect(writes).toEqual([])
    return
  }
  expect(manage?.textContent).toBe("Панель управления")
  await follow(manage!.hash)
  expect(host.querySelector(".dashboard h1")?.textContent).toBe(
    role === "owner" ? "Панель владельца" : "Панель администратора")
}
function button(name:string, scope:Element=host) {
  const found = [...scope.querySelectorAll("button")].find(b => b.textContent?.trim() === name)
  if (!found) throw new Error("Missing button " + name)
  return found
}
const click = (name:string, scope?:Element) => act(async () => button(name,scope).click())
const enterID = (id: string) => act(async () => {
  const field = host.querySelector(".testers input")!
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),"value")!.set!.call(field,id)
  field.dispatchEvent(new Event("input",{bubbles:true}))
})

it("показывает фактический канал беты независимо от форума", async () => {
  channel = -1000000008101
  groupBeta = true
  await render()
  await click("Тестировщики")
  expect(host.textContent).toContain("Все подписчики канала")
  expect(host.textContent).toContain(String(channel))
  expect(host.textContent).not.toContain("вступите в основную группу")
  expect(writes).toEqual([])
})

it("только Owner добавляет и отзывает допуск с подтверждением и перечитывает список", async () => {
  await render()
  expect(reads).toEqual(["config"])
  await click("Тестировщики")
  expect(host.textContent).toContain("обычного участника")
  expect(host.textContent).toContain("основную группу")
  expect(host.textContent).toContain("личный чат с @radio_zrd_example_bot")
  expect(host.textContent).toContain("RADIO ZRD в меню бота")
  expect(host.textContent).not.toContain("/start")
  expect(host.textContent).toContain("пока нет")
  for (const id of ["", "0", "012", "123 ", "-555", "1e10", String(2**52)]) {
    await enterID(id)
    expect(button("Открыть доступ").disabled).toBe(true)
  }
  const id = String(2**52 - 1)
  await enterID(id)
  await click("Открыть доступ")
  expect(host.querySelector("dialog")?.textContent).toContain(id)
  await click("Отмена")
  expect(writes).toHaveLength(0)
  await click("Открыть доступ")
  await click("Подтвердить")
  expect(writes).toEqual([{path:"testers",method:"POST",body:{telegram_id:id}}])
  expect(reads).toEqual(["config","testers","testers"])
  expect(host.querySelector(".testers .field")?.textContent).toContain(id)
  await enterID(id)
  expect(button("Открыть доступ").disabled).toBe(true)
  await click("Отозвать доступ")
  await click("Отмена")
  expect(writes).toHaveLength(1)
  await click("Отозвать доступ")
  await click("Подтвердить")
  expect(writes[1]).toEqual({path:"testers/"+id,method:"DELETE",body:undefined})
  expect(reads).toEqual(["config","testers","testers","testers"])
  expect(host.textContent).toContain("пока нет")
})

it("не показывает список и не запрашивает его для Admin", async () => {
  role = "admin"
  await render()
  expect(host.textContent).not.toContain("Тестировщики")
  expect(reads).not.toContain("testers")
  expect(writes).toHaveLength(0)
})

it("требует подтверждение Owner при открытии и закрытии доступа основной группы", async () => {
  testers = ["1234"]
  await render()
  await click("Тестировщики")
  expect(host.textContent).toContain("Только по списку")
  await click("Открыть для группы")
  expect(host.querySelector("dialog")?.textContent).toContain("остаётся обязательной")
  await click("Отмена")
  expect(writes).toEqual([])
  await click("Открыть для группы")
  await click("Подтвердить")
  expect(writes).toEqual([{path:"testers/group-beta",method:"POST",body:{enabled:true,expected_revision:7}}])
  expect(host.textContent).toContain("Все участники основной группы")
  await click("Удалить из списка")
  expect(host.querySelector("dialog")?.textContent).toContain("независимо от списка")
  await click("Отмена")
  await click("Вернуться к списку")
  expect(host.querySelector("dialog")?.textContent).toContain("потеряют доступ")
  await click("Подтвердить")
  expect(writes[1]).toEqual({path:"testers/group-beta",method:"POST",body:{enabled:false,expected_revision:8}})
  expect(host.textContent).toContain("Только по списку")
  expect(reads).toEqual(["config","testers","testers","testers"])
})

it("не открывает доступ группе при конфликте версий", async () => {
  await render()
  await click("Тестировщики")
  await click("Открыть для группы")
  revision++
  await click("Подтвердить")
  expect(host.querySelector("dialog [role=alert]")?.textContent).toContain("Режим уже изменился")
  expect(host.textContent).toContain("Только по списку")
  expect(groupBeta).toBe(false)
})

it("не подтверждает доступ защищённому аккаунту при отказе сервера", async () => {
  rejected = 409
  await render()
  await click("Тестировщики")
  await enterID("345678")
  await click("Открыть доступ")
  await click("Подтвердить")
  expect(host.querySelector("dialog [role=alert]")?.textContent).toContain("уже имеют доступ")
  expect(host.textContent).not.toContain("private-payload")
  expect(host.textContent).not.toContain("Доступ открыт.")
  expect(reads).toEqual(["config","testers"])
})
const choose = (row:Element, value:string) => act(async () => {
  const select = row.querySelector("select")!
  select.value = value
  select.dispatchEvent(new Event("change",{bubbles:true}))
})
const explain = () => act(async () => {
  const node = host.querySelector("textarea")!
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(node),"value")!.set!.call(node,"  Проверка  ")
  node.dispatchEvent(new Event("input",{bubbles:true}))
})

it("не позволяет назначить Owner или изменить самого Owner, требует подтверждения роли", async () => {
  await render()
  expect(reads).toEqual(["config"])
  await click("Роли и права")
  expect(host.querySelector('option[value="owner"]')).toBeNull()
  expect(host.textContent).not.toContain(owner.id)
  const row = host.querySelectorAll("article")[1]
  await choose(row,"admin")
  await click("Сменить роль",row)
  expect(host.querySelector("dialog")?.textContent).toContain("Будут отозваны")
  expect(button("Подтвердить").disabled).toBe(true)
  await explain()
  expect(writes).toEqual([])
  await click("Подтвердить")
  expect(writes).toEqual([{path:"users/"+moderator.id+"/role",role:"admin",expected_revision:4,reason:"Проверка"}])
  expect(reads.at(-1)).toBe("users")
  expect(host.textContent).toContain("Права обновлены")
})

it.each([["Выдать","stations",true],["Отозвать","queue",false]])(
  "проверяет делегирование · %s", async (action,capability,enable) => {
    await render()
    await click("Роли и права")
    await click(String(action),host.querySelector("article:has(.delegation) details:not(.staff-tech)")!)
    await explain()
    await click("Подтвердить")
    expect(writes).toEqual([{path:"users/"+moderator.id+"/grants",capability,enable,expected_revision:4,reason:"Проверка"}])
  })

it("показывает конфликт и не перезаписывает устаревшие права",async () => {
  rejected = 409
  await render()
  await click("Роли и права")
  await click("Отозвать")
  await explain()
  await click("Подтвердить")
  expect(host.querySelector("dialog")?.textContent).toContain("Права изменились")
  expect(button("Подтвердить").disabled).toBe(true)
  expect(reads.slice(-2)).toEqual(["users","users"])
  expect(host.textContent).not.toContain("Права обновлены")
  await click("Отмена")
  await click("Обновить")
  expect(writes.length).toBe(1)
})

it("ограничивает Admin и учитывает отказ сервера",async () => {
  role = "admin"
  rejected = 403
  await render()
  expect(reads).toEqual(["users"])
  expect(host.textContent).not.toContain("Журнал действий")
  expect(host.textContent).not.toContain(owner.id)
  expect(host.textContent).not.toContain(admin.id)
  expect(host.querySelector(".delegation")).toBeNull()
  expect(host.querySelector('option[value="admin"]')).toBeNull()
  const row = host.querySelector("article")!
  await choose(row,"moderator")
  await click("Сменить роль",row)
  await explain()
  await click("Подтвердить")
  expect(host.querySelector("dialog")?.textContent).toContain("Доступ")
  expect(host.textContent).not.toContain("Права обновлены")
})

it("читает журнал Owner и страницы пользователей, не блокирует настройки при пустом списке",async () => {
  await render()
  await click("Роли и права")
  await click("Далее")
  expect(reads.at(-1)).toEqual("users-next")
  expect(host.textContent).toContain("Нет доступных")
  await click("Журнал действий")
  expect(reads.at(-1)).toEqual("audit?offset=0")
  expect(host.textContent).toContain("Уточнение")
  expect(host.textContent).toContain("Очередь → Нет")
  expect(host.textContent).toContain("Импорт городов")
  expect(host.textContent).toContain("Test source")
  expect(host.textContent).toContain("Строк127")
  expect(host.textContent).toContain("Изменено0")
  expect(host.textContent).toContain("[1,2,3]")
  empty = true
  await click("Роли и права")
  await click("Эфир")
  expect(host.textContent).toContain("Версия 2")
  expect(writes.length).toBe(0)
})

it.each(["user","moderator"])("не загружает управление персоналом для %s",async other => {
  role = other
  await render()
  expect(reads.length).toBe(0)
  expect(host.textContent).not.toContain("Роли и права")
})

it("различает тёзок, копирует только выбранный ID, сохраняет ID решения и позволяет отменить",async()=>{
  const copied = vi.fn(async (_id:string)=>{})
  vi.stubGlobal("navigator",{...navigator,clipboard:{writeText:copied}})
  await render()
  await click("Роли и права")
  const [first,second,legacy]=host.querySelectorAll("article")
  expect(first.querySelector("strong")?.textContent).toBe("Иван Лесной")
  expect(second.querySelector("strong")?.textContent).toBe("Иван Лесной")
  expect(legacy.querySelector("strong")?.textContent).toBe("Участник · 71003")
  expect(first.textContent).toContain("@lesnoy")
  expect(second.querySelector(".staff-tech code")?.textContent).toBe(moderator.id)
  expect(second.querySelector("details.staff-tech")?.hasAttribute("open")).toBe(false)
  await act(async()=>second.querySelector<HTMLButtonElement>(".staff-number button")!.click())
  expect(copied).toHaveBeenCalledWith("71002")
  await click("История ролей",second)
  expect(second.textContent).toContain("Ведёт форум")
  await choose(second,"admin")
  await click("Сменить роль",second)
  const text=host.querySelector("dialog")?.textContent
  for (const fact of ["Иван Лесной","Лесной сон","71002","Очередь","Модератор","Администратор","повторный вход"]) {
    expect(text).toContain(fact)
  }
  expect(text).not.toContain("71001")
  await click("Отмена")
  expect(writes).toEqual([])
})

it("отправляет поиск в теле запроса и сбрасывает поиск с фильтром",async()=>{
  await render()
  await click("Роли и права")
  await act(async()=>{
    const field = host.querySelector(".staff-filter input")!
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),"value")!.set!.call(field,"71002")
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
  await click("Найти")
  expect(host.querySelectorAll(".staff-person")).toHaveLength(1)
  expect(host.querySelector(".staff-person")?.textContent).toContain("71002")
  await choose(host.querySelector(".staff-filter")!,"user")
  expect(host.textContent).toContain("Никого не нашли")
  await click("Сбросить")
  expect(host.querySelectorAll(".staff-person")).toHaveLength(3)
  expect(host.textContent).toContain("Найдено 3")
  expect(writes).toHaveLength(0)
})
