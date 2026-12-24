import {it,expect} from "vitest"
import {inspectMp3} from "../src/mp3Inspection"

function input(count=2,padding=0,version=3){
  const name=new TextEncoder().encode("Ночь в Ижевске")
  const size=11+name.length+padding
  const bytes=new Uint8Array(10+size+960*count)
  bytes.set([73,68,51,version,0,0,size>>>21,size>>>14&127,size>>>7&127,size&127,84,73,84,50,0,0,0,name.length+1,0,0,3])
  bytes.set(name,21)
  for(let i=0;i<count;i++)bytes.set([255,251,228,64],10+size+i*960)
  return bytes
}
it("reads Russian titles, skips a heavy old tag and never changes audio",()=>{
  const file=input(20000,4_700_000,4)
  const snapshot=file.slice()
  const info=inspectMp3(file,20000000,480)
  expect(file.length).toBeGreaterThan(20000000)
  expect(info.tags.title).toBe("Ночь в Ижевске")
  expect(info.audioBytes).toBe(19200000)
  expect(file.every((b,i)=>snapshot[i]===b)).toBe(true)
  expect(()=>inspectMp3(file,19000000,480)).toThrow(/хранилище/)
})
it("rejects a bitrate or channel change in a later frame, excess duration and corrupt size",()=>{
  const bytes=input(4)
  const p=bytes.length-960
  bytes[p+2]=0xd4
  expect(()=>inspectMp3(bytes,20000000,480)).toThrow(/320/)
  bytes[p+2]=228;bytes[p+3]=192
  expect(()=>inspectMp3(bytes,20000000,480)).toThrow(/стерео/)
  expect(()=>inspectMp3(input(50),20000000,1)).toThrow(/длительности/)
  bytes[6]=255
  expect(()=>inspectMp3(bytes,20000000,480)).toThrow(/целостность/)
})
it("accepts tags encoded as UTF-16 and a complete last frame followed by ID3v1",()=>{
  const bytes=input()
  bytes.fill(0,20,bytes.length-1920)
  bytes.set([1,255,254,0x1c,4,0x38,4,0x40,4],20)
  const tagged=new Uint8Array(bytes.length+128)
  tagged.set(bytes);tagged.set([84,65,71],bytes.length)
  expect(inspectMp3(tagged,20000000,480).tags.title).toBe("Мир")
})

function oldTags(audio:Uint8Array){
  const bytes=new Uint8Array(audio.length+128)
  bytes.set(audio)
  const tag=bytes.subarray(audio.length)
  tag.set([84,65,71])
  tag.set([0xCD,0xEE,0xF7,0xFC,32,0,88],3) // Ночь in Windows-1251 with padding
  tag.set([66,106,0xF6,114,107],33) // Björk in Latin-1
  tag.fill(32,63,93)
  tag.set([67,97,102,0xE9],63)
  return bytes
}

it("заполняет отсутствующие поля ID3v1 с разной кодировкой и сохраняет MPEG",()=>{
  const bytes=oldTags(input().slice(-1920))
  const copy=bytes.slice()
  const {tags,audioBytes}=inspectMp3(bytes,20_000_000,480)
  expect(tags).toEqual({title:"Ночь",artist:"Björk",album:"Café"})
  expect(audioBytes).toBe(1920)
  expect(bytes).toEqual(copy)
  expect(()=>inspectMp3(bytes.slice(0,-1),20_000_000,480)).toThrow(/целостность/)
})

it("оставляет заполненный ID3v2, использует ID3v1 только для недостающих полей",()=>{
  const bytes=oldTags(input())
  bytes.set(new TextEncoder().encode("Зимний лес"),bytes.length-128+63)
  expect(inspectMp3(bytes,20_000_000,480).tags).toEqual({
    title:"Ночь в Ижевске",artist:"Björk",album:"Зимний лес"
  })
  // An explicitly Latin-1 encoded older v2 title must also win over v1.
  bytes.fill(0,20,bytes.length-1920-128)
  bytes.set([0,70,114,97,110,0xE7,111,105,115],20)
  expect(inspectMp3(bytes,20_000_000,480).tags.title).toBe("François")
})
