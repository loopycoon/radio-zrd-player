// Playwright against built React; private memory fixtures on *.invalid and an explicit local, licensed MP3.
// Run after building apps/web: node scripts/check-library-layout.cjs /path/to/sample.mp3 [output]
const fs=require("node:fs"), path=require("node:path"), assert=require("node:assert/strict")
const {chromium}=require(process.env.ZRD_PLAYWRIGHT||"playwright")
const web=path.resolve("apps/web/dist"), assets=fs.readdirSync(path.join(web,"assets"))
const mp3=path.resolve(process.argv[2]), out=path.resolve(process.argv[3]||".tmp/new-ui")
assert.ok(fs.statSync(mp3).size<=20_000_000 && mp3.endsWith(".mp3"))
fs.mkdirSync(out,{recursive:true})
const base="https://app.invalid", id=n=>"acbd0000-0000-4000-8000-"+String(n).padStart(12,"0")
const button=(p,name)=>p.getByRole("button",{name,exact:true})
async function fixtures(browser) {
  const p=await browser.newPage({serviceWorkers:"block"})
  await p.route("**/*",route=>route.request().url()===base+"/sample.mp3"?
    route.fulfill({path:mp3,contentType:"audio/mpeg"}):route.fulfill({body:"",contentType:"text/html"}))
  await p.goto(base)
  const source=await p.evaluate(async()=>{
    // Derive all bars from decoded samples, including during the simulated player request.
    const ctx=new OfflineAudioContext(2,1,8000)
    const audio=await ctx.decodeAudioData(await (await fetch("/sample.mp3")).arrayBuffer())
    const peaks=new Array(1024).fill(0)
    for(let ch=0;ch<audio.numberOfChannels;ch++) {
      const data=audio.getChannelData(ch)
      for(let i=0;i<data.length;i++){
        const k=Math.floor(i*1024/data.length)
        peaks[k]=Math.max(peaks[k],Math.min(255,Math.round(Math.abs(data[i])*255)))
      }
    }
    const covers=[["#100f29","#ce385f","#ffce87"],["#0c2442","#3188c9","#9efbf2"],["#241742","#8362d6","#f1b3e6"],
      ["#171c11","#696f2a","#e8ef72"],["#42116e","#e44e3e","#fff3af"]].map(([a,b,c],n)=>{
      const cv=document.createElement("canvas")
      cv.width=cv.height=640
      const g=cv.getContext("2d"),grad=g.createLinearGradient(0,0,580,620)
      grad.addColorStop(0,a);grad.addColorStop(.7,b);grad.addColorStop(1,c)
      g.fillStyle=grad;g.fillRect(0,0,640,640)
      g.translate(320,320);g.rotate(n*.24);g.fillStyle=c
      g.beginPath();g.arc(0,-40,175,0,Math.PI*2);g.fill()
      for(let i=0;i<25;i++){g.fillStyle=i%2?a:b;g.fillRect(-500,i*15-10,1000,6+i*.6)}
      return cv.toDataURL("image/webp").split(",")[1]
    })
    return {peaks,covers,length:audio.duration}
  })
  assert.ok(source.length>105 && new Set(source.peaks).size>10)
  await p.close()
  return source
}
async function check(browser,width,source){
  const p=await browser.newPage({viewport:{width,height:width<768?844:1090},serviceWorkers:"block"})
  p.setDefaultTimeout(10000)
  const errors=[], writes=[]
  const songs=["За горизонтом","Полярный свет","Кинолента","Сквозь шум большого города в короткую белую ночь","Восход"].map((title,i)=>({
    title,artist:["Маяк","Волна","Северный дуэт","Тёплый фронт","Спектр"][i],artist_id:id(10+i),
    cover:id(20+i),track_id:id(i+1),track_version_id:"demo-"+i,genre:"Электроника",style:"Амбиент",
    used_ai:i===0,duration_seconds:i?[0,219,244,201,167][i]:source.length,audio_url:"/api/v1/music/audio/demo-"+i}))
  const playlists=["Ночной город","Рабочий ритм","За рулём"].map((name,i)=>({
    id:id(30+i),name,cover:id(20+i),revision:1,count:3,duration_seconds:source.length+463}))
  const make=(ms,n,body,emoji=null)=>({id:id(40+n),position_ms:ms,name:["Саша","Маяк","Ника","Илья"][n%4],
    body,emoji,artist:n===1,replies:0,created_at:"2026-12-15T10:24:00Z",reactions:[]})
  const rows=[make(83000,0,"Вот здесь бас просто невероятный 🔥"),make(83080,1,"Спасибо за поддержку!"),
    make(160000,2,null,"🔥"),make(160050,3,null,"🔥"),make(260000,2,"Отличный переход"),
    make(390000,3,null,"❤️")].filter(r=>r.position_ms<source.length*1000)
  rows[0].reactions=[{emoji:"❤️",total:4,mine:false},{emoji:"👏",total:2,mine:false}]
  const favorites=songs.map(s=>s.track_id)
  let auto=false,revision=1
  p.on("pageerror",e=>errors.push(e.message))
  await p.route("**/*",async route=>{
    const req=route.request(), url=new URL(req.url()), key=url.pathname.slice(8)
    const send=json=>route.fulfill({json})
    try{
      if(url.origin!==base)return route.abort()
      if(url.pathname==="/closed/")return route.fulfill({path:path.join(web,"index.html"),contentType:"text/html; charset=utf-8"})
      if(url.pathname.startsWith("/assets/")&&assets.includes(key))
        return route.fulfill({path:path.join(web,"assets",key),contentType:key.endsWith(".js")?"text/javascript":"text/css"})
      if(!url.pathname.startsWith("/api/v1/"))return route.fulfill({status:404})
      const body=req.postDataJSON()||{}
      if(key==="auth/telegram")return send({access_token:"fixture",account_id:id(100),me:{role:"user",city_id:"city",group_beta:false}})
      if(key.startsWith("studio/images/"))return send({webp:source.covers[songs.findIndex(s=>s.cover===key.split("/").at(-1))]})
      if(key==="music/library")return send({favorites,playlists})
      if(key==="music/library/tracks")return send({items:body.source==="playlist"?songs.slice(0,3):songs,next:null,revision:1})
      if(key==="music/library/versions")return send(songs.filter(s=>body.versions.includes(s.track_version_id)))
      if(key==="music/audio/demo-0")return route.fulfill({path:mp3,contentType:"audio/mpeg"})
      if(key==="music/versions/demo-0/peaks")return send({peaks:source.peaks})
      if(key==="moments/preferences"){if(req.method()==="PUT")auto=body.enabled;return send({enabled:auto})}
      if(key==="moments/demo-0/markers"){
        const items=rows.map(r=>({ms:r.position_ms,first:r.id,total:1,name:r.name,emoji:r.emoji})).sort((a,b)=>a.ms-b.ms)
        return send({items,revision,duration_ms:Math.round(source.length*1000)})
      }
      if(key==="moments/demo-0/items"){
        if(req.method()==="POST"){
          assert.equal(body.track_id,id(1));assert.ok(body.request_id)
          writes.push(body);revision++
          const item={...make(body.position_ms,9+revision,body.body||null,body.emoji||null),mine:true,name:"Вера"}
          rows.push(item)
          return send({id:item.id})
        }
        const from=Number(url.searchParams.get("start")), until=Number(url.searchParams.get("until"))||Infinity
        return send({items:rows.filter(r=>r.position_ms>=from && r.position_ms<until),next:null})
      }
      return send({items:[],unread:0,active:false})
    }catch(e){errors.push([key,e.message]);return route.abort()}
  })
  await p.addInitScript(()=>{window.Telegram={WebApp:{initData:"fixture",ready(){},expand(){}}}})
  async function screen(name){
    await p.waitForTimeout(130)
    const findings=await p.evaluate(()=>{
      const problems=[]
      for(const node of [document.documentElement,...document.querySelectorAll("dialog[open],.lib-root,.lib-scroll,.lib-line,.lib-tools,.mm-discussion,.mm-auto,.mm-ticks,.mm-entry")]){
        if(node.clientWidth&&node.scrollWidth>node.clientWidth+2)problems.push("overflow "+node.className)
      }
      for(const el of document.querySelectorAll(".zrd-art-cover,.mm-ticks .ap-face")){
        const r=el.getBoundingClientRect()
        if(r.width&&Math.abs(r.width-r.height)>1)problems.push("aspect "+el.className)
      }
      return problems
    })
    if(findings.length)errors.push([name,findings])
    if([390,1440].includes(width))await p.screenshot({path:path.join(out,name+"-"+width+".png")})
  }
  try{
    await p.goto(base+"/closed/#library")
    await p.locator(".lib-line .zrd-art-cover img").first().waitFor()
    await p.locator(".lib-line .z-ai-yes").waitFor()
    await screen("library")
    await button(p,"Плейлисты").click()
    await p.locator(".lib-title img").first().waitFor()
    await screen("playlists")
    await p.locator(".lib-title").first().click()
    await button(p,"Слушать").waitFor()
    await screen("playlist")
    await button(p,"Добавить треки").click()
    await p.locator("dialog input[type=checkbox]").last().check()
    await screen("add-songs")
    await button(p,"Отмена").click()
    await button(p,"Слушать").click()
    const player=p.locator(".lib-player")
    await player.locator(".mm-graph line").first().waitFor({state:"attached"})
    await button(player,"Пауза").click()
    const seek=async ms=>{await p.locator("audio[src^='blob:']").evaluate((el,t)=>{el.currentTime=t/1000},ms)}
    await seek(83000)
    const compose=button(player,"Написать · 01:23")
    await compose.waitFor()
    await screen("player")
    await compose.click()
    await p.locator("dialog textarea").fill("Переход на 01:23 хочется переслушать!")
    await screen("comment")
    await seek(105000)
    await button(p,"Отправить").click()
    await button(player,"Написать · 01:45").waitFor()
    const reacted=p.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("/items"))
    await player.locator(".mm-emoji").getByRole("button",{name:"🔥",exact:true}).click()
    await reacted
    assert.equal(writes[0].position_ms,83000);assert.equal(writes[1].position_ms,105000);assert.equal(writes[1].emoji,"🔥")
    await player.locator(".mm-ticks button").first().click()
    await player.locator(".mm-entry").first().waitFor()
    await player.locator(".mm-discussion").evaluate(el=>el.scrollIntoView({block:"start"}))
    await screen("moments")
    await button(player,"Скрыть обсуждение").click()
    await player.locator("[role=switch]").click()
    await p.waitForFunction(()=>document.querySelector(".lib-player [role=switch]")?.checked)
    await seek(82300)
    await button(player,"Воспроизвести").click()
    await player.locator(".mm-auto").waitFor()
    await player.locator(".mm-auto").evaluate(el=>el.scrollIntoView({block:"center"}))
    await screen("auto")
    await button(player,"Свернуть").click()
    await screen("mini")
    await button(p,"Остановить музыку").click()
    console.log(JSON.stringify({width,markers:rows.length,writes:writes.length,auto,errors}))
    assert.ok(auto)
    if(errors.length)process.exitCode=1
  }catch(e){
    console.error(width,errors,(await p.locator("body").innerText()).slice(0,500))
    await p.screenshot({path:path.join(out,"failure-"+width+".png")})
    throw e
  }finally{await p.close()}
}
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.ZRD_CHROME,headless:true,
    args:["--disable-background-networking","--disable-default-apps","--disable-component-update","--mute-audio"]})
  try{
    const source=await fixtures(browser)
    for(const width of [390,1440,320,768])await check(browser,width,source)
  }finally{await browser.close()}
})().catch(e=>{console.error(e.message.slice(0,1000));process.exitCode=1})
