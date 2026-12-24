const trackId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i

export function uploadRoute(hash: string): {previousTrack?:string} | undefined {
  if (hash === "#upload/demo" || hash === "#upload/release") return {}
  if (hash === "#upload") return {}
  const [route, track, extra] = hash.split("/")
  if (route === "#upload" && track && extra === undefined && trackId.test(track)) {
    return {previousTrack:track.toLowerCase()}
  }
}

export function uploadVersionLocation(track: string) {
  return "#upload/" + track
}
