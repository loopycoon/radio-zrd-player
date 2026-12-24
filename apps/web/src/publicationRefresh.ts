import {useEffect, useRef} from "react"
import type {Session} from "./api"

// One bounded, authenticated clock per WebView, regardless of mounted players.
export function usePublicationClock(session?: Session) {
  useEffect(() => {
    if (!session || session.lab || !session.me.city_id) return
    const api = session.api
    let mounted = true, busy = false
    let clock: string | undefined
    async function check() {
      if (busy || !mounted || document.hidden) return
      busy = true
      try {
        const data = await api<{edition:string}>("music/edition")
        if (mounted && typeof data?.edition === "string") {
          if (clock !== undefined && data.edition !== clock) window.dispatchEvent(new Event("zrd-publication"))
          clock = data.edition
        }
      } catch { /* The next foreground refresh retries without interrupting audio. */ }
      finally { busy = false }
    }
    const timer = window.setInterval(check, 20000)
    document.addEventListener("visibilitychange",check)
    void check()
    return () => {
      mounted=false
      clearInterval(timer)
      document.removeEventListener("visibilitychange",check)
    }
  },[session])
}

// Never tear down a form when a reviewer publishes on another device.
export function usePublicationRefresh(refresh: () => void) {
  const latest = useRef(refresh)
  useEffect(() => { latest.current = refresh })
  useEffect(() => {
    let pending = false
    const observer = new MutationObserver(closed)
    function update() {
      if (document.hidden || document.querySelector("dialog[open]")) {
        pending = true
        // React may detach the dialog before its native close event bubbles.
        if (!document.hidden) observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:["open"]})
        return
      }
      pending = false
      observer.disconnect()
      latest.current()
    }
    function closed() { if (pending) update() }
    window.addEventListener("zrd-publication", update)
    document.addEventListener("visibilitychange",closed)
    document.addEventListener("close",closed,true)
    return () => {
      observer.disconnect()
      window.removeEventListener("zrd-publication",update)
      document.removeEventListener("visibilitychange",closed)
      document.removeEventListener("close",closed,true)
    }
  },[])
}
