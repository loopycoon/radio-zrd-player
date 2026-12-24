import {it,expect} from "vitest"
import {IcyTimeline} from "../src/icy"

function interval(sequence:number) {
  const bytes=new Uint8Array(1920+1+64)
  for(const i of [0,960]) bytes.set([255,251,228,0],i)
  bytes[1920]=4
  bytes.set(new TextEncoder().encode("StreamTitle='"+sequence+"-song-"+String(sequence).repeat(32)+"';"),1921)
  return bytes
}
it("не подставляет время с начала соединения и измеряет лишь подтверждённую смену трека",()=>{
  const clock = new IcyTimeline(1920)
  for(const seq of [1,2,4]) for(let i=0;i<20;i++) Array.from(clock.feed(interval(seq)))
  expect(clock.elapsed(.5)).toBeUndefined()
  expect(clock.elapsed(1)).toBeUndefined()
  expect(clock.elapsed(1.508)).toBe(500)
  expect(clock.elapsed(2.5)).toBeUndefined()
})
