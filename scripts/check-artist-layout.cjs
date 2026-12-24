// Local acceptance using the two archive references as fixtures only. All requests intercepted.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict")
const {chromium}=require(process.env.ZRD_PLAYWRIGHT || 'playwright')
const web=path.resolve('apps/web/dist'), files=fs.readdirSync(path.join(web,"assets"))
const source=path.resolve(process.argv[2]), out=path.resolve(process.argv[3])
fs.mkdirSync(out,{recursive:true})
const id=i=>"bead0000-0000-4000-8000-"+String(i).padStart(12,"0")
const links=["Telegram","VK","SoundCloud","Spotify","YouTube","Яндекс Музыка","YouTube Music","VK Музыка"].map((label,i)=>({label,visible:true,url:"https://"+["t.me","vk.com","soundcloud.com","open.spotify.com","youtube.com","music.yandex.ru","music.youtube.com","vk.com/music"][i]+"/sample"}))
const actor=id(1), music={name:"Северный свет",avatar:null,genres:["Трип-хоп","Даунтемпо"],styles:["Инди"],skills:[],formats:[],bio:"Собираю музыку из звуков города и старых плёнок. Ищу вокалистку для следующего релиза.",specialties:["Продюсер","DJ"],public_city:true,city:"Ижевск",started_year:2014,links,public_cover:true,profile_cover:id(20),collaboration:true,discoverable:true}
const demos=["Дым над водой","После полуночи","Дальние огни"].map((title,i)=>({artist_id:actor,track_id:id(10+i),track_version_id:id(11+i),version_no:1,genre:["Трип-хоп","Хаус","Эмбиент"][i],title,style:"",bpm:[85,120,98][i],duration_seconds:210+23*i,visible:true,details:{cover:id(21+i)},plays:5,likes:2,dislikes:0,comments:[],audio_url:"/api/v1/music/audio/"+id(11+i)}))
const releases=["Первая ночь","Север","Расстояния"].map((title,i)=>({artist_id:actor,id:id(60+i),title,genre:"Электроника",style:"Инди",kind:["single","ep","album"][i],release_date:"2025-11-01",links:[],visible:true,cover:id(24+i)}))
const people=[music.name,"Александра Миронова","Ян Лис","Марта","Тихий берег","Николай Орлов","Мария","Леонид"].map((name,i)=>({name,id:i%2?"b".repeat(63)+i:id(i+1),kind:i%2?"listener":"artist",city:["Ижевск","Казань","Москва","Уфа"][i%4],genres:i%2?[]:["Инди","Эмбиент"],skills:[],styles:[],formats:[],avatar:i>1&&i<6?id(21+i):null,collaboration:i%4===0}))
;(async()=>{
 const browser=await chromium.launch({executablePath:process.env.ZRD_CHROME,headless:true,args:["--disable-background-networking","--disable-default-apps","--disable-component-update"]})
 try{
 const images={}
 const prep=await browser.newPage()
 for (const [file,count] of [["banner-source.png",1],["square-covers-grid.png",6]]){
  const png=fs.readFileSync(path.join(source,file)).toString('base64')
  const result=await prep.evaluate(async({png,count})=>{
    const img=new Image();img.src="data:image/png;base64,"+png; await img.decode()
    const canvas=document.createElement("canvas")
    canvas.width=count===1 ? 1200:512; canvas.height=count===1 ? 600:512
    return Array.from({length:count},(_,i)=>{
      const w=img.width/(count===1?1:3),h=img.height/(count===1?1:2)
      canvas.getContext("2d").drawImage(img,(i%3)*w,Math.floor(i/3)*h,w,h,0,0,canvas.width,canvas.height)
      return canvas.toDataURL("image/webp",.8).split(",")[1]
    })
  },{png,count})
  result.forEach((data,i)=>images[id(count===1?20:21+i)]=data)
 }
 await prep.close()
 for(const width of [390,1440,320,768]){
  let errors=[],long=false,seen=0,account=true
  const c=await browser.newContext({viewport:{width,height:width===320?720:width===390?844:1100},serviceWorkers:"block"})
  const page=await c.newPage()
  page.setDefaultTimeout(4500)
  page.on("pageerror",err=>errors.push(err.message))
  await c.route("**/*",route=>{
    const url=new URL(route.request().url()),p=url.pathname
    if(url.hostname!=="app.invalid") return route.abort()
    if(p==="/closed/") return route.fulfill({path:path.join(web,"index.html"),contentType:"text/html; charset=utf-8"})
    if(p.startsWith("/assets/")&&files.includes(p.slice(8))) return route.fulfill({path:path.join(web,p),contentType:p.endsWith(".js")?"text/javascript":"text/css"})
    if(!p.startsWith("/api/v1/")) return route.fulfill({status:404})
    const k=p.slice(8), preview=url.searchParams.get("preview")==="true"
    const form=long ? {name:"Проект"+"длинноеназвание".repeat(9),genres:[],city:null} : music
    const data={
      "auth/telegram":{me:{role:"user",city_id:"city",group_beta:false},access_token:"local-test",account_id:actor},
      "radio/on-air":{}, "radio/first":{active:true,artist:music.name,title:demos[0].title,sequence:11,cover:id(21),track_version_id:id(11),playback_session_id:id(8),marker:"11-"+id(11)+"-"+id(8),details:{artist_id:actor,track_id:id(10),bpm:85,genre:"Трип-хоп"}},
      ["studio/edits/"+id(11)]:{revision:0,artist:music.name,title:demos[0].title,style:"",genre:demos[0].genre,details:demos[0].details,has_draft:false,publication_available:false},
      "notifications":{items:[],unread:0}, "uploads/options":{genres:[{name:"Хаус",styles:["Дип-хаус"]}]},
      "studio/images/options":{max_input_bytes:10000000,cover_pixels:800,avatar_pixels:512,profile_pixels:1200,project_pixels:1280},
      "radio/player-preferences":{volume:15},
      "music/me/page":{revision:1,published:true,hidden:false,form:music},
      "community/listener":{name:"Александра",city:"Казань",telegram:{first_name:"Александра"},discoverable:true,links:[]},
      "community/people":{items:people,total:people.length,next:null},
      ["community/listeners/"+people[1].id]:people[1],
    }
    if(k==="music/me" || k.startsWith("music/artists/")){
      const isDemo=url.searchParams.get("category")==="demos"
      return route.fulfill({json:{artist_id:actor,name:account?form.name:"",mine:k==="music/me"&&!preview,profile:account?form:{},page:{published:account,hidden:false,revision:1,demo_count:long||!account?0:3,release_count:long||!account?0:3,playable:!long&&account?demos[0]:null},activity:account?{skills:[],formats:[],likes:0,dislikes:0,airings:0,reviews:0,discoverable:true,following:false}:null,tracklists:true,demos:!long&&account&&isDemo?demos:[],releases:!long&&account&&!isDemo?releases:[]}})
    }
    if(images[k.split('/').at(-1)]) return route.fulfill({json:{webp:images[k.split('/').at(-1)]}})
    return route.fulfill({json:data[k]||{items:[]}})
  })
  await page.addInitScript(()=>{window.Telegram={WebApp:{initData:"test",ready(){},expand(){}}};HTMLMediaElement.prototype.play=async function(){this.onplaying?.(new Event("playing"))}})
  await page.goto("https://app.invalid/closed/#music")
  const button=(name,box=page)=>box.getByRole("button",{name,exact:true})
  async function check(stage,save=false){
    await page.waitForTimeout(220)
    const v=await page.evaluate(()=>{
      const dialog=document.querySelector('dialog[open]')
      const root=dialog||document
      const frames=[...root.querySelectorAll(".mz-cover,.zrd-art-cover,.zrd-artwork-cover canvas,.ap-face,.zrd-art-avatar,.ap-song .mz-art")]
      const bad=[], banner=document.querySelectorAll('.ap-hero').length
      let squares=0
      for(const el of frames){
        const r=el.getBoundingClientRect()
        if(!r.width) continue
        if(Math.abs(r.width-r.height)>1) bad.push([el.className,r.width,r.height])
        if(el.matches(".ap-face,.zrd-art-avatar")&&!["50%","100%"].includes(getComputedStyle(el).borderRadius))bad.push(["radius",el.className])
        squares++
      }
      for(const el of [document.documentElement,dialog,...root.querySelectorAll('.ap-sheet-content,.ap-section:not([hidden]),.ap-hero,.people-person,.ap-bio')]){
        if(el&&el.scrollWidth>el.clientWidth+2)bad.push([el.className||'document',el.scrollWidth,el.clientWidth])
      }
      return {bad,banner,squares}
    })
    if(v.bad.length) errors.push([stage,v.bad])
    if(['artist','releases','visitor','long'].includes(stage)&&v.banner!==1) errors.push([stage,"banner",v.banner])
    if(['artist','releases'].includes(stage)&&v.squares<4)errors.push([stage,"squares",v.squares])
    seen+=v.squares
    if(save){
      const old=page.viewportSize()
      if(!await page.locator("dialog[open]").count()){
        const height=await page.evaluate(()=>document.documentElement.scrollHeight)
        await page.setViewportSize({width,height})
        await page.evaluate(()=>window.scrollTo(0,0))
        await page.waitForTimeout(100)
      }
      await page.screenshot({path:path.join(out,stage+"-"+width+".png")})
      await page.setViewportSize(old)
    }
  }
  await page.locator('.ap-song').first().waitFor()
  await check('artist',true)
  await button("Редактировать",page.locator('.ap-hero')).click()
  const sheet=page.locator('.ap-sheet[open]')
  await sheet.locator('.ap-tabs').waitFor()
  await check("form",true)
  await button('Ссылки',sheet).click()
  await check("form-links",true)
  await button("Отмена",sheet).first().click()
  await page.waitForTimeout(120)
  const choice=page.waitForEvent('filechooser')
  await page.locator('.ap-song .te-pencil').first().click()
  await (await choice).setFiles({name:"demo.webp",mimeType:"image/webp",buffer:Buffer.from(images[id(21)],"base64")})
  await page.locator(".te canvas").waitFor()
  await check("crop",true)
  await button("Закрыть редактор",page.locator(".te")).click()
  await page.locator(".te").waitFor({state:"hidden"})
  await button("Релизы").click()
  await page.locator(".mz-release").first().waitFor()
  await check("releases",true)
  await button("Как видят другие").click()
  await page.locator(".ap-hero").waitFor()
  assert.equal(await page.locator(".ap-brands a").count(),8)
  await check('visitor',true)
  await page.locator('.zr-tabs [href="#people"]').click()
  await page.locator(".people-person").first().waitFor()
  await check('people',true)
  await page.getByText(people[1].name,{exact:true}).click()
  await sheet.locator('.people-view').waitFor()
  await check("listener",true)
  await button("К каталогу").click()
  long=true
  await page.locator(".people-person a").first().click()
  await page.locator(".ap-long").waitFor()
  await check('long')
  account=false
  await page.locator('.zr-tabs [href="#music"]').click()
  await button('Создать карточку артиста').waitFor()
  await check('new',true)
  console.log(JSON.stringify({width,seen,errors}))
  if(errors.length)process.exitCode=1
  await c.close()
 }
 }finally{await browser.close()}
})().catch(e=>{console.error(e.message);process.exitCode=1})
