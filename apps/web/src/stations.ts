export const channels = {
  main:{name:"Демки",text:"Новые идеи и музыка в работе"},
  release:{name:"Релизы",text:"Синглы, EP и альбомы"},
  ai:{name:"ИИ-радио",text:"Музыка с участием ИИ"}
} as const
export type Channel = keyof typeof channels
export const ids = Object.keys(channels) as Channel[]
export const channelOf = (id?:string):Channel=>ids.includes(id as Channel) ? id as Channel : "main"
