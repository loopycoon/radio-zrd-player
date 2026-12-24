import { useEffect, useState } from "react"
import { type Session, RequestError } from "./api"
import { ConfirmAction } from "./ConfirmAction"

const endpoint = "admin/testers"
type Tester = {telegram_id: string}
type Change = {id: string, grant: boolean}
type Mode = {group_beta: boolean, revision: number}
type Admissions = Mode & {items: Tester[], subscription_channel?:number}

function valid(id: unknown): id is string {
  return typeof id === "string" && /^[1-9][0-9]{0,15}$/.test(id) && Number(id) < 2 ** 52
}

function message(error: unknown) {
  if (error instanceof RequestError) {
    if (error.status === 401) return "Сессия истекла. Заново откройте приложение в Telegram."
    if (error.status === 403) return "Изменять список может только владелец."
    if (error.code === "tester_protected") return "Владелец и администратор уже имеют доступ. Здесь их изменить нельзя."
    if (error.code === "tester_exists") return "Этот ID уже есть в списке. Обновите список."
    if (error.code === "tester_not_found") return "Доступ уже отозван. Обновите список."
    if (error.code === "invalid_telegram_id") return "Проверьте числовой Telegram ID."
    if (error.code === "group_unavailable") return "Сервер не подтвердил основную группу. Проверьте её настройки."
    if (error.code === "stale_revision" || error.code === "no_changes")
      return "Режим уже изменился. Обновите список перед подтверждением."
  }
  return "Сервер не подтвердил результат. Обновите список перед повтором."
}

export function Testers({session}: {session: Session}) {
  const [list, show] = useState<Admissions>()
  const [mode, propose] = useState<Mode>()
  const items = list?.items
  const group = list?.group_beta === true
  const channel = list?.subscription_channel
  const audience = channel ? "подписчики канала" : "участники основной группы"
  const [id, type] = useState("")
  const [change, confirm] = useState<Change>()
  const [error, fail] = useState("")
  const [notice, notify] = useState("")
  const [loading, pending] = useState(true)
  const duplicate = items?.some(item => item.telegram_id === id)

  async function refresh() {
    if (session.me.role !== "owner") return
    pending(true)
    fail("")
    show(undefined)
    try {
      const reply = await session.api<Admissions>(endpoint)
      if (!Array.isArray(reply?.items) || reply.items.some(row => !valid(row?.telegram_id)) ||
          typeof reply.group_beta !== "boolean" || !Number.isSafeInteger(reply.revision) || reply.revision < 0)
        throw new Error()
      show(reply)
    } catch (e) { fail(message(e)) }
    finally { pending(false) }
  }
  useEffect(() => { void refresh() }, [session])

  async function switchMode() {
    if (session.me.role !== "owner" || !mode || !list) return
    notify("")
    try {
      const result = await session.api<Mode>(endpoint + "/group-beta", "POST", {
        enabled: mode.group_beta, expected_revision: mode.revision
      })
      if (result?.group_beta !== mode.group_beta || !Number.isSafeInteger(result.revision) ||
          result.revision <= mode.revision) throw new Error()
    } catch (e) {
      throw new RequestError(400, message(e))
    }
    propose(undefined)
    await refresh()
  }

  async function apply() {
    if (session.me.role !== "owner" || !change || !valid(change.id)) return
    const {id,grant} = change
    notify("")
    try {
      const result = await (grant
        ? session.api<Tester>(endpoint, "POST", {telegram_id:id})
        : session.api<Tester>(endpoint + "/" + id, "DELETE"))
      if (result?.telegram_id !== id) throw new Error()
    } catch (err) {
      throw new RequestError(400, message(err))
    }
    confirm(undefined)
    if (grant) type("")
    notify(grant ? "ID добавлен в список." : "ID удалён из списка.")
    await refresh()
  }

  if (session.me.role !== "owner") return null
  return <section className="settings testers" aria-busy={loading}>
    <h2>Доступ к бета-версии</h2>
    {list && <div className="beta-mode">
      <strong>{group ? "Все " + audience : "Только по списку"}</strong>
      <p>{group ? "Удаление ID из списка не закрывает вход, пока действует этот режим и подтверждена подписка."
        : "Войти могут владелец, первоначальный администратор и тестировщики из списка."}</p>
      <button className="primary" onClick={() => propose({group_beta: !group, revision: list.revision})}>
        {group ? "Вернуться к списку" : channel ? "Открыть для подписчиков" : "Открыть для группы"}
      </button>
    </div>}
    <h3>Список тестировщиков</h3>
    <p>Дополнительные тестировщики входят с правами обычного участника. Доступ к управлению и модерации им не выдаётся.</p>
    <p>Для входа {channel ? <>подпишитесь на канал <b>{channel}</b></> : "вступите в основную группу"}, откройте личный чат с @radio_zrd_example_bot
      и нажмите кнопку <b>RADIO ZRD</b> в меню бота.</p>
    <label className="search">Telegram ID
      <input type="text" inputMode="numeric" autoComplete="off" placeholder="Числовой ID"
        value={id} onChange={e => {type(e.target.value); notify("")}}/>
    </label>
    {id && !valid(id) && <p role="alert">Введите числовой Telegram ID без пробелов и начальных нулей.</p>}
    {duplicate && <p role="alert">Этот участник уже в списке.</p>}
    <div className="row controls">
      <button className="ghost" disabled={loading} onClick={() => {notify(""); void refresh()}}>Обновить список</button>
      <button className="primary" disabled={!items || !valid(id) || duplicate}
        onClick={() => confirm({id,grant:true})}>{group ? "Добавить в список" : "Открыть доступ"}</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {loading && <p role="status">Загружаем список…</p>}
    {items?.length === 0 && <p>Дополнительных тестировщиков пока нет.</p>}
    {items?.map(({telegram_id}) =>
      <div className="field" key={telegram_id}>
        <span>{telegram_id}</span>
        <button className="ghost" aria-label={(group ? "Удалить из списка " : "Отозвать доступ у ") + telegram_id}
          onClick={() => confirm({id:telegram_id,grant:false})}>{group ? "Удалить из списка" : "Отозвать доступ"}</button>
      </div>
    )}
    {mode && <ConfirmAction heading="ДОСТУП К БЕТА-ВЕРСИИ" requireReason={false}
      title={mode.group_beta ? "Открыть эфир всем подписчикам?" : "Вернуться к закрытому тесту?"}
      cancel={() => propose(undefined)} submit={switchMode}>
      <p>{mode.group_beta
        ? "Все " + audience + " смогут слушать радио после входа через Telegram. Для новых участников действует обычная роль без прав управления."
        : "Участники вне списка потеряют доступ к приложению и эфиру. Владелец и первоначальный администратор сохранят доступ."}</p>
      <p>Проверка подписки остаётся обязательной.</p>
    </ConfirmAction>}
    {change && <ConfirmAction heading="СПИСОК ТЕСТИРОВЩИКОВ" requireReason={false}
      title={group ? (change.grant ? "Добавить в список?" : "Удалить из списка?")
        : (change.grant ? "Открыть доступ?" : "Отозвать доступ?")}
      cancel={() => confirm(undefined)} submit={apply}>
      <p>Telegram ID <strong>{change.id}</strong></p>
      <p>{group ? "В открытой бете вход для подписчиков доступен независимо от списка."
        : change.grant ? "После проверки подписки участник сможет открыть Mini App."
        : "Участник потеряет доступ к закрытому тесту."}</p>
    </ConfirmAction>}
  </section>
}
