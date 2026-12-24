// Built UI only. Three isolated browser contexts, in-memory fixtures, no production requests or audio.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict")
const {chromium}=require(process.env.ZRD_PLAYWRIGHT || "playwright")
const web=path.resolve("apps/web/dist")
const files=fs.readdirSync(path.join(web,"assets"))
const out=path.resolve(process.argv[2] || ".tmp/publication-qa")
fs.mkdirSync(out,{recursive:true})
const id=n=>"acbd0000-0000-4000-8000-"+String(n).padStart(12,"0")
const actor=id(1),track=id(2),version="1".repeat(32),airing="2".repeat(32),cover=id(3)
const edit="studio/edits/"+version,queue="studio/publications",attempt=queue+"/"+id(4)
const demo={artist_id:actor,artist:"Маяк",track_id:track,track_version_id:version,version_no:1,
  title:"За горизонтом",genre:"Электроника",style:"Амбиент",bpm:null,key:null,status:"demo",plays:270,
  likes:7,dislikes:1,rating:75.5,comments:[],personal_plays:22,visible:true,duration_seconds:201}
const start="https://app.invalid/closed/"
const button=(page,name)=>page.getByRole("button",{name,exact:true})
function fixtureArtwork() {
  const canvas=document.createElement("canvas")
  canvas.width=900
  canvas.height=860
  const g=canvas.getContext("2d")
  const grad=g.createLinearGradient(0,0,800,860)
  grad.addColorStop(0,"#433176")
  grad.addColorStop(.52,"#ce4759")
  grad.addColorStop(1,"#f2a069")
  g.fillStyle=grad
  g.fillRect(0,0,900,860)
  g.fillStyle="#fec587"
  g.beginPath()
  g.arc(460,410,228,0,Math.PI*2)
  g.fill()
  for(let i=0;i<20;i++){
    g.fillStyle=i%2?"#263254":"#c0585f"
    g.fillRect(0,475+i*19,900,17)
  }
  g.fillStyle="#fff"
  g.font="bold 44px sans-serif"
  g.fillText("МАЯК",55,92)
  const square=document.createElement("canvas")
  square.width=square.height=480
  square.getContext("2d").drawImage(canvas,20,0,860,860,0,0,480,480)
  return {png:canvas.toDataURL().split(",")[1],webp:square.toDataURL("image/webp").split(",")[1],
    jpg:square.toDataURL("image/jpeg",.76).split(",")[1]}
}
async function check(browser,width) {
  const errors=[]
  const counts={uploads:0,drafts:0,publishes:0,decisions:0}
  let input, squares=0
  let edition={revision:0,artist:demo.artist,title:demo.title,style:demo.style,genre:demo.genre,
    details:{},has_draft:false,publication_available:true,published_revision:0,status:"published"}
  function preview() {
    return {mode:"preview_only",mpeg_unchanged:true,fields:[{frame:"TIT2",label:"Название",value:demo.title}],
      source_sha256:"1".repeat(64),prepared_sha256:"2".repeat(64),mpeg_sha256:"3".repeat(64),
      size_bytes:8041150,duration_seconds:201,cover:{mime:"image/jpeg",base64:input.jpg}}
  }
  const viewport={width,height:width===320?640:width===390?844:1100}
  async function open(kind,hash) {
    const c=await browser.newContext({viewport,serviceWorkers:"block"})
    const page=await c.newPage()
    page.setDefaultTimeout(6000)
    page.on("pageerror",err=>errors.push(err.message))
    await c.route("**/*",async route=>{
      try {
        const req=route.request(),url=new URL(req.url()),p=url.pathname
        if(url.hostname!=="app.invalid") return route.abort()
        if(p==="/closed/") return route.fulfill({path:path.join(web,"index.html"),contentType:"text/html; charset=utf-8"})
        if(p.startsWith("/assets/")&&files.includes(p.slice(8)))
          return route.fulfill({path:path.join(web,p),contentType:p.endsWith(".js")?"text/javascript":"text/css"})
        if(!p.startsWith("/api/v1/")) return route.fulfill({status:404})
        const k=p.slice(8)
        const send=json=>route.fulfill({json})
        if (k.startsWith(edit)) {
          assert.equal(kind,"author")
          if(k===edit+"/preview") return send(preview())
          if(k===edit+"/publish") {
            const body=req.postDataJSON()
            assert.equal(req.method(),"POST")
            assert.ok(body.request_id)
            assert.deepEqual(Object.keys(body).sort(),["expected_revision","request_id"])
            assert.equal(body.expected_revision,1)
            assert.equal(edition.status,"draft")
            counts.publishes++
            edition={...edition,status:"pending"}
          } else if (req.method()==="PUT") {
            const body=req.postDataJSON()
            assert.equal(body.expected_revision,0)
            assert.deepEqual(body.details,{cover,rights_cover:true})
            assert.ok(body.request_id)
            counts.drafts++
            edition={...edition,revision:1,details:body.details,has_draft:true,status:"draft"}
          }
          return send(edition)
        }
        if(k.startsWith(queue)) {
          assert.equal(kind,"staff")
          if(k===queue) return send({items:edition.status==="pending" ? [{...edition,id:id(4),
            version,track_id:track,created_at:"2026-12-15T09:04:00Z",can_review:true}] : [],next:null})
          if(k===attempt+"/preview") return send(preview())
          assert.equal(k,attempt+"/decision")
          assert.deepEqual(req.postDataJSON(),{decision:"approve"})
          assert.equal(req.method(),"POST")
          counts.decisions++
          edition={...edition,status:"published",has_draft:false,published_revision:1}
          return send({status:"published",revision:1})
        }
        if(k==="studio/images/cover") {
          assert.equal(req.method(),"PUT")
          assert.equal(kind,"author")
          assert.ok(req.postDataBuffer()?.length>32)
          counts.uploads++
          return send({id:cover})
        }
        if(k==="studio/images/"+cover) {
          if(kind==="visitor") assert.equal(edition.published_revision,1)
          return send({webp:input.webp})
        }
        const song={...demo,details:edition.published_revision?edition.details:{}}
        if(k==="music/tracks/"+track || k==="music/artists/"+actor || k==="music/me") {
          return send({name:demo.artist,artist_id:actor,mine:kind==="author",releases:[],
            versions:[song],demos:url.searchParams.get("category")==="demos"?[song]:[],
            profile:{genres:[demo.genre],styles:[demo.style],city:"Ижевск",public_city:true},
            page:{published:true,hidden:false,revision:1,demo_count:1,release_count:0}})
        }
        const data={
          "auth/telegram":{me:{role:kind==="staff"?"moderator":"user",city_id:"city",group_beta:false},
            access_token:"fixture",account_id:kind==="author"?actor:kind==="staff"?id(5):id(6)},
          "radio/on-air":{},"radio/first":{active:true,artist:demo.artist,title:demo.title,
            sequence:15,track_version_id:version,playback_session_id:airing,marker:"15-"+version+"-"+airing,
            details:{artist_id:actor,track_id:track,genre:demo.genre,style:demo.style,cover:song.details.cover}},
          "notifications":{items:[],unread:0},"studio/dictionary":{genres:["Рок",demo.genre],styles:[demo.style],revision:1},
          "music/edition":{edition:String(edition.published_revision)},
          "studio/images/options":{max_input_bytes:10000000,cover_pixels:800,avatar_pixels:512,profile_pixels:1200,project_pixels:1280},
          "radio/player-preferences":{volume:15}
        }
        return send(data[k]||{items:[]})
      } catch(error) {errors.push(error.message);return route.abort()}
    })
    await page.addInitScript(()=>{window.Telegram={WebApp:{initData:"fixture",ready(){},expand(){}}}})
    await page.goto(start+hash)
    return page
  }
  async function screen(page,name,save=true) {
    await page.waitForTimeout(140)
    const check=await page.evaluate(()=>{
      const dialog=document.querySelector("dialog[open]")
      const root=dialog||document
      const failures=[]
      for(const el of [document.documentElement,dialog,...root.querySelectorAll(".te-actions,.te-scroll,.te-footer,.tr-panel,.te-queue,.radio-current,.ap-song")]) {
        if(el && el.scrollWidth>el.clientWidth+2) failures.push("overflow "+el.className)
      }
      const frames=[...root.querySelectorAll(".zrd-art-cover,.zrd-artwork-cover canvas,.ap-song .mz-art")]
      for(const el of frames) {
        const box=el.getBoundingClientRect()
        if(box.width>0 && Math.abs(box.width-box.height)>1) failures.push("aspect "+el.className)
      }
      for(const el of root.querySelectorAll(".te-actions button")) {
        if(el.disabled && !el.title && !el.closest(".te-footer").querySelector("[role=status]")?.textContent)
          failures.push("reason "+el.textContent)
      }
      return {failures,frames:frames.length}
    })
    if(check.failures.length) errors.push([name,check.failures])
    squares+=check.frames
    if(save) {
      const full=!await page.locator(".te[open]").count()
      if(full){
        const height=await page.evaluate(()=>document.documentElement.scrollHeight)
        await page.setViewportSize({width,height})
        await page.evaluate(()=>window.scrollTo(0,0))
        await page.waitForTimeout(100)
      }
      await page.screenshot({path:path.join(out,name+"-"+width+".png")})
      if(full) await page.setViewportSize(viewport)
    }
  }
  const author=await open("author","#track/"+track)
  input=await author.evaluate(fixtureArtwork)
  await author.locator(".mz-track .te-pencil").waitFor()
  const chooser=author.waitForEvent("filechooser")
  await button(author,"Загрузить обложку").click()
  await (await chooser).setFiles({name:"fixture.png",mimeType:"image/png",buffer:Buffer.from(input.png,"base64")})
  await author.locator(".te canvas").waitFor()
  await screen(author,"crop")
  await button(author,"Применить кадр").click()
  await author.locator(".te input[type=checkbox]").check()
  const save=button(author,"Сохранить черновик"), publish=button(author,"Опубликовать изменения")
  assert.equal(await publish.isDisabled(),true)
  await save.click()
  await author.getByText("Черновик сохранён.",{exact:true}).waitFor()
  await screen(author,"saved")
  await button(author,"Закрыть редактор").click()
  await button(author,"Редактировать трек").click()
  await author.locator(".te-fields").waitFor()
  assert.equal(await save.isDisabled(),true)
  assert.equal(await publish.isEnabled(),true)
  await author.locator(".te summary").filter({hasText:"Обложка"}).click()
  await author.locator(".te .zrd-art-cover img").waitFor()
  await screen(author,"reopen")
  await publish.click()
  await author.locator(".te-header").getByText(/На модерации/).waitFor()
  assert.equal(await publish.isDisabled(),true)
  await screen(author,"pending")
  const visitor=await open("visitor","#artist/"+actor)
  await visitor.locator(".ap-song").waitFor()
  assert.equal(await visitor.locator(".te-pencil,.ap-song .zrd-art-cover img").count(),0)
  const staff=await open("staff","#moderation")
  await button(staff,"Изменения опубликованных треков").click()
  await button(staff,"Проверить ID3 и обложку").click()
  await staff.locator(".te-queue .zrd-id3-art").waitFor()
  await screen(staff,"review")
  await button(staff,"Одобрить изменения").click()
  await button(staff,"Подтвердить решение").click()
  await staff.getByText(/Изменения опубликованы/).waitFor()
  await button(author,"Обновить статус").click()
  await author.getByText("Опубликовано · редакция 1",{exact:true}).waitFor()
  await button(author,"Закрыть редактор").click()
  await author.locator(".mz-track .mz-art .zrd-art-cover img").first().waitFor({state:"attached",timeout:3000})
  await visitor.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")))
  await visitor.locator(".ap-song .zrd-art-cover img").waitFor()
  assert.equal(await visitor.locator(".te-pencil").count(),0)
  await screen(visitor,"visitor")
  await visitor.locator('.zr-tabs [href="#radio"]').click()
  await visitor.locator(".radio-current .zrd-art-cover img").waitFor()
  await screen(visitor,"player")
  await visitor.getByRole("link",{name:"О треке",exact:true}).click()
  await visitor.locator(".mz-track .mz-art .zrd-art-cover img").first().waitFor()
  assert.match(await visitor.locator(".mz-stats").first().innerText(),/270/)
  await screen(visitor,"track")
  assert.deepEqual(counts,{uploads:1,drafts:1,publishes:1,decisions:1})
  console.log(JSON.stringify({width,squares,...counts,errors}))
  assert.deepEqual(errors,[])
  await Promise.all([author,visitor,staff].map(p=>p.context().close()))
}
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.ZRD_CHROME,headless:true,
    args:["--disable-background-networking","--disable-default-apps","--disable-component-update"]})
  try {
    for(const width of [320,390,768,1440]) await check(browser,width)
  } finally {await browser.close()}
})().catch(error=>{console.error(error.message.slice(0,1500));process.exitCode=1})
