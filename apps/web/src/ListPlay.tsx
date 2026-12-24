import {LoaderCircle, Pause, Play} from "lucide-react"
import type {useListPlayback} from "./LibraryPlayer"

type Player=ReturnType<typeof useListPlayback>

export function ListPlay({player,version,title}:{player:Player,version:string,title:string}){
  const selected=version===player.version
  const loading=selected&&player.loading
  const playing=selected&&player.active
  const Icon=loading ? LoaderCircle : playing ? Pause : Play
  return <button type="button" disabled={loading} aria-label={(loading?"Загружаем ":playing?"Пауза · ":"Слушать ")+title}
    onClick={()=>player.toggle(version)}><Icon size={19} fill={loading?"none":"currentColor"}/></button>
}

export function PlayAll({player}:{player:Player}){
  return <button className="primary" type="button" onClick={()=>player.start()}><Play size={16}/>Слушать всё</button>
}
