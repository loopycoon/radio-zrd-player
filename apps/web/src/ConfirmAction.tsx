import { type ReactNode, useEffect, useRef, useState } from "react"
import { X } from "lucide-react"
import { explain } from "./api"

export function ConfirmAction({heading, title, children, cancel, submit, requireReason = true, canSubmit = true}: {
  heading: string, title: string, children: ReactNode, cancel: () => void,
  submit: (reason: string) => Promise<void>
  requireReason?: boolean
  canSubmit?: boolean
}) {
  const modal = useRef<HTMLDialogElement>(null)
  const [reason, type] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState("")
  useEffect(() => { modal.current?.showModal() }, [])
  return <dialog ref={modal} aria-labelledby="confirm-title" onCancel={e => {e.preventDefault(); if (!busy) cancel()}}>
    <div className="row"><small>{heading}</small>
      <button className="ghost" aria-label="Закрыть" onClick={cancel} disabled={busy}><X size={21}/></button>
    </div>
    <h2 id="confirm-title">{title}</h2>
    {children}
    {requireReason && <label className="reason">Причина изменения
      <textarea maxLength={400} rows={3} value={reason} onChange={e => type(e.target.value)}/>
    </label>}
    {error && <p role="alert">{error}</p>}
    <div className="row">
      <button className="ghost" onClick={cancel} disabled={busy}>Отмена</button>
      <button className="primary" disabled={busy || !canSubmit || (requireReason && !reason.trim())} onClick={async () => {
        setBusy(true)
        try { await submit(reason.trim()) }
        catch (err) { setBusy(false); fail(explain(err)) }
      }}>{busy ? "Сохраняем…" : "Подтвердить"}</button>
    </div>
  </dialog>
}
