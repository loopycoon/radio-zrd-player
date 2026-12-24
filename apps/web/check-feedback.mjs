// Opt-in E2E only for the existing loopback preview and ephemeral zrd_lab database.
import assert from "node:assert/strict"
import { createHash, randomUUID } from "node:crypto"
import { execFileSync } from "node:child_process"
import { IcyTimeline, sameAiring } from "./src/icy.ts"

const root = "http://127.0.0.1:8781"
const base = root + "/api/v1/"
const opts = {redirect:"error",signal:AbortSignal.timeout(45000)}
async function login(){
  const input = await fetch(root+"/lab/launch",opts)
  assert.equal(input.status,200)
  const auth = await fetch(base+"auth/telegram",{...opts, method:"POST",
    headers:{"Content-Type":"application/json"},body:JSON.stringify(await input.json())})
  assert.equal(auth.status,200)
  const info = await auth.json()
  assert.ok(info.me.city_id && info.account_id,"Complete the test city selection first")
  return info
}
function sql(query){
  return execFileSync("docker", ["compose","exec","-T","db","psql","-v","ON_ERROR_STOP=1","-XqAt","-U","zrd","-d","zrd_lab"],
    {input:query,encoding:"utf8",stdio:["pipe","pipe","ignore"]}).trim()
}
function expire(auth){
  const hash=createHash("sha256").update(auth.access_token).digest("hex")
  assert.equal(sql("UPDATE sessions SET expires_at=now()-interval '1 second' WHERE digest='"+hash+"' RETURNING 1;"),"1")
}
let user=await login()
async function submit(payload,code){
  const r=await fetch(base+"feedback",{...opts,method:"POST",headers:{"Content-Type":"application/json",
    "Authorization":"Bearer "+user.access_token},body:JSON.stringify(payload)})
  assert.equal(r.status, code)
  if(code===200){
    const data=await r.json()
    for(const key of ["playback_session_id","track_version_id","request_id"])assert.equal(data[key],payload[key])
    assert.equal(data.comments.filter(c=>c.playback_session_id===payload.playback_session_id && c.comment===payload.comment).length,1)
  }
}
const stream=await fetch(root+"/radio/test-a",{...opts,headers:{"Icy-MetaData":"1"}})
assert.equal(stream.status,200)
const timeline=new IcyTimeline(Number(stream.headers.get("icy-metaint")))
const reader=stream.body.getReader()
let first, second, frozen, bytes=0
try {
  while(!second){
    const {value,done}=await reader.read()
    assert.ok(!done)
    for(const part of timeline.feed(value))bytes+=part.length
    const now=timeline.at(bytes/40000-0.4,8)
    if(!now)continue
    if(!first && now.version_id==="music-1"){
      first=now
      frozen=Object.freeze({request_id:randomUUID(),station_id:"test-a",sequence:now.sequence,
        playback_session_id:now.airing_id,track_version_id:now.version_id,selection:"cursor",
        value:1,comment:"Проверка первого музыкального фрагмента перед сменой записи. "+randomUUID()})
    }else if(first && now.version_id==="music-2") second=now
  }
} finally {await reader.cancel()}
const station=(await (await fetch(root+"/lab/on-air",opts)).json())["test-a"]
assert.ok([first,second].every(a=>station.history.some(e=>sameAiring(e,a))))
expire(user)
await submit(frozen,401)
const original=user.account_id
user=await login()
assert.equal(user.account_id,original)
await submit(frozen,200)
expire(user)
user=await login()
assert.equal(user.account_id,original)
await submit(frozen,200)
await submit({...frozen,track_version_id:second.version_id},409)
await submit({...frozen,request_id:randomUUID(),selection:"history",track_version_id:second.version_id},409)
await submit({...frozen,request_id:randomUUID(),selection:"history"},200)
assert.match(frozen.playback_session_id,/^[a-f0-9]{32}$/)
assert.match(original,/^[a-f0-9-]{36}$/)
const totals=sql("SELECT (SELECT count(*) FROM feedback_comments WHERE playback_session_id='"+
 frozen.playback_session_id+"' AND voter_id='"+original+"'),(SELECT count(*) FROM feedback_events WHERE active AND track_version_id='music-1' AND voter_id='"+original+"');")
assert.equal(totals,"1|1")
console.log({first,second,expired:401,retry:200,conflict:409,comments:1,activeVotes:1,bytes})
