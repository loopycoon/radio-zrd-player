export type StreamScope = {single_stream?: boolean, lease_scope?: string | null}
export type StreamLease = {id: string, scope: string, previous?: string}

export function newStreamLease(scope: StreamScope | undefined, previous?: string): StreamLease | undefined {
  if (!scope?.single_stream) return undefined
  if (!scope.lease_scope || !/^[a-f0-9]{32}$/.test(scope.lease_scope) || !crypto.randomUUID)
    throw new Error("Для запуска радио откройте Mini App заново.")
  return {id: crypto.randomUUID(), scope: scope.lease_scope, previous}
}

export function streamUrl(path: string, lease: StreamLease | undefined) {
  if (!lease) return path
  const query = new URLSearchParams({lease: lease.id, scope: lease.scope})
  if (lease.previous) query.set("previous", lease.previous)
  return path + "?" + query
}
