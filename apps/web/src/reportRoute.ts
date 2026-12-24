type Kind = "track" | "profile" | "project" | "comment"
const id = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i

export function reportTarget(hash: string) {
  const match = /^#reports\/(track|profile|project|comment)\/([a-zA-Z0-9_-]{1,128})$/.exec(hash)
  if (!match) return
  const kind = match[1] as Kind
  const target = match[2]
  if (kind === "track" || id.test(target) || (kind === "comment" && /^[a-f0-9]{64}$/.test(target)))
    return {kind, id:target}
}

export function reportLink(kind:Kind, target:string) {
  const hash = "#reports/"+kind+"/"+target
  return reportTarget(hash) ? hash : undefined
}
