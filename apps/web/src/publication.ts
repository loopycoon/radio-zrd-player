import type { Edition, PublicationStatus } from "./trackEdit"

export const stateLabels: Record<PublicationStatus,string> = {
  draft:"Черновик", published:"Опубликовано", pending:"На модерации",
  sending:"Файл отправляется", verifying:"Проверка файла", failed:"Ошибка публикации",
  uncertain:"Доставка не подтверждена", rejected:"Нужно исправить"
}

export function stateOf(data:Edition): PublicationStatus {
  return data.status ?? (data.has_draft ? "draft" : "published")
}

export function validEdition(value: Edition) {
  return Number.isSafeInteger(value?.revision) && value.revision >= 0 &&
    typeof value.has_draft === "boolean" && typeof value.title === "string" &&
    typeof value.publication_available === "boolean" &&
    (!value.status || Object.hasOwn(stateLabels,value.status))
}

export function publicationNotice(status:PublicationStatus) {
  switch (status) {
    case "sending":return "Сервер отправляет файл в фонотеку. Дождитесь обновления статуса."
    case "verifying":return "Нужна повторная проверка файла модератором. Новая загрузка не требуется."
    case "uncertain":return "Доставка файла не подтверждена. Повторная отправка заблокирована до проверки."
    case "pending":return "Заявка на модерации. Если сохранить новую редакцию, её нужно будет отправить заново."
    case "rejected":return "Модератор вернул правки. Внесите исправления и сохраните новый черновик."
    case "failed":return "Файл не обновлён. Модератор может повторить проверку. Действующая версия сохранена."
    default:return ""
  }
}

export function locked(status:PublicationStatus) {
  return ["sending","verifying","uncertain"].includes(status)
}

// Publication compares the saved revision to the public one on the server.
// Form edits are local until an explicit save. They must not silently publish an older draft.
export function publishReason(source:Edition, dirty:boolean): string {
  const status=stateOf(source)
  if (locked(status)) return publicationNotice(status)
  if (!source.publication_available)
    return source.reason === "scheduler_not_upgraded"
      ? "Публикация недоступна. Ожидается обновление службы эфира. Черновик останется у вас."
      : "Публикация недоступна. Можно сохранить личный черновик."
  if (dirty) return "Перед публикацией сохраните черновик."
  if (status==="pending" || status==="rejected" || status==="failed") return publicationNotice(status)
  if (!source.has_draft || status==="published" || source.revision===source.published_revision)
    return "Нет отличий от опубликованной версии."
  return source.status === "draft" ? "" : "Обновите статус черновика перед публикацией."
}

export function notifyPublication() {
  window.dispatchEvent(new Event("zrd-publication"))
}
