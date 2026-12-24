import { useEffect, useRef, useState } from "react"
import { Disc3, UserRound } from "lucide-react"
import { type ArtworkKind, type Session, explain, RequestError } from "./api"
import { PhotoViewer } from "./PhotoViewer"
import "./artwork.css"

const imageId = /^(?:standard|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$/i
export const artworkFormats = "image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp"
export const MAX_IMAGE_BYTES = 10_000_000

const photoNames={cover:"обложку",profile:"баннер",avatar:"аватар",project:"фотографию"}
type ArtProps={api:Session["api"], artwork?:string|null, kind?:ArtworkKind, large?:boolean, zoom?:boolean}

async function photo(api:Session["api"],id:string,kind:ArtworkKind,large:boolean) {
  if(!imageId.test(id)) throw new Error()
  const path=kind==="project"?"community/images/":"studio/images/"
  const data=await api<{webp:string}>(path+id+(large?"?large=true":""))
  if(typeof data?.webp!=="string" || data.webp.length>1_000_000 || !/^[A-Za-z0-9+/]+={0,2}$/.test(data.webp))
    throw new Error()
  return "data:image/webp;base64,"+data.webp
}

export function ArtworkPhoto({api,artwork,kind="cover",onClose,alt}:ArtProps & {artwork:string,onClose:()=>void,alt:string}) {
  const [src,setSrc]=useState<string>()
  const [error,fail]=useState("")
  const [attempt,retry]=useState(0)
  useEffect(()=>{
    let active=true
    fail("")
    setSrc(undefined)
    photo(api,artwork,kind,true).then(url=>{if(active)setSrc(url)}).catch(err=>{
      if(active)fail(err instanceof RequestError && [403,404].includes(err.status)
        ?"Фотография недоступна.":"Не удалось загрузить фото. Проверьте соединение.")
    })
    return ()=>{active=false}
  },[api,artwork,kind,attempt])
  return <PhotoViewer src={src} alt={alt} error={error} onClose={onClose} retry={()=>retry(n=>n+1)}/>
}

export function ArtworkView({api, artwork, kind = "cover", large = false, zoom = kind==="cover"}:ArtProps) {
  const [image, show] = useState<{id:string,url:string,interactive:boolean}>()
  const [opened,open]=useState(false)
  const container = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    show(undefined)
    open(false)
    if (!artwork || !imageId.test(artwork)) return
    let active = true
    const load = () => photo(api,artwork,kind,large).then(url => {
      // Avoid nesting controls in a play button, navigation link or file picker.
      const interactive=zoom&&!container.current?.parentElement?.closest('button,a,label,[role=button],.zrd-artwork-preview')
      if(active) show({id:artwork,url,interactive})
    }).catch(() => undefined)
    if (large || typeof IntersectionObserver !== "function" || !container.current) void load()
    else {
      const observer = new IntersectionObserver(rows => {
        if (rows.some(row => row.isIntersecting)) { observer.disconnect(); void load() }
      }, {rootMargin: "160px"})
      observer.observe(container.current)
      return () => { active = false; observer.disconnect() }
    }
    return () => { active = false }
  }, [api, artwork, kind, large, zoom])
  const Icon = kind === "avatar" ? UserRound : Disc3
  const alt="Увеличить "+photoNames[kind]
  const canOpen=image && image.id===artwork && image.interactive
  return <><span ref={container} className={"zrd-art zrd-art-" + kind} aria-hidden={!canOpen}
    {...(canOpen?{role:"button",tabIndex:0,"aria-label":alt,onClick:(e:React.MouseEvent)=>{e.stopPropagation();open(true)},
      onKeyDown:(e:React.KeyboardEvent)=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();e.stopPropagation();open(true)}}}:{})}>
    {image && image.id === artwork ? <img alt="" src={image.url} loading={large ? "eager" : "lazy"}
      onError={() => show(undefined)}/> : <Icon strokeWidth={1.3}/>}
  </span>
    {canOpen&&opened&&artwork&&<ArtworkPhoto api={api} artwork={artwork} kind={kind} alt={alt} onClose={()=>open(false)}/>}
  </>
}

const MAX_SOURCE_PIXELS=24_000_000
class PhotoIssue extends Error {}
export type PhotoStage="idle"|"reading"|"crop"|"upload"|"failed"|"retry"
const readError="Не удалось прочитать фото. Сохраните его на устройстве и выберите снова."
const formatError="Поддерживаются JPG, PNG и WebP. Экспортируйте фото в один из этих форматов."
const processError="Не удалось обработать кадр. Попробуйте фото меньшего размера или экспортируйте его в JPG."

async function decode(file: File) {
  // Detect by signature. Some Telegram pickers report an empty or incorrect MIME type.
  const bytes = new Uint8Array(await file.slice(0, 12).arrayBuffer())
  const header = String.fromCharCode(...bytes.slice(0, 4))
  const mime=(bytes[0]===255 && bytes[1]===216 && bytes[2]===255)?"image/jpeg":
    (bytes[0]===137 && header.slice(1)==="PNG")?"image/png":
    (header==="RIFF" && String.fromCharCode(...bytes.slice(8,12))==="WEBP")?"image/webp":null
  if (!mime) throw new PhotoIssue(formatError)
  const src = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => typeof reader.result === "string" ? resolve(reader.result) : reject()
    reader.onerror = reader.onabort = reject
    reader.readAsDataURL(file.slice(0,file.size,mime))
  })
  return new Promise<HTMLImageElement>((resolve, reject) => {
    // HTMLImageElement and drawImage both apply EXIF orientation. Never rotate twice.
    const image = new Image()
    image.onerror = () => reject(new PhotoIssue("Не удалось декодировать фото. Сохраните новую копию в JPG, PNG или WebP."))
    image.onload = () => {
      const {naturalWidth:w,naturalHeight:h}=image
      if(!w||!h) return reject(new PhotoIssue(readError))
      if(w*h>MAX_SOURCE_PIXELS) return reject(new PhotoIssue(
        "Разрешение "+w+" × "+h+" превышает лимит 24 Мп. Уменьшите фото, например до 6000 × 4000 пикселей."))
      resolve(image)
    }
    image.src = src
  })
}

async function bounded<T>(operation:Promise<T>,ms:number,message:string) {
  let timer=0
  try {
    return await Promise.race([operation,new Promise<never>((_,reject)=>{
      timer=window.setTimeout(()=>reject(new PhotoIssue(message)),ms)
    })])
  } finally { window.clearTimeout(timer) }
}

type Crop = {x: number, y: number, zoom: number}
type ImageOptions = {
  max_input_bytes: number, avatar_pixels: number, cover_pixels: number, profile_pixels: number,
  project_pixels: number
}
const center = {x: 50, y: 50, zoom: 1}
const defaultPixels: Record<ArtworkKind, number> = {avatar: 512, cover: 800, profile: 1200, project: 1280}

export function cropArea(width: number, height: number, crop: Crop, aspect = 1) {
  const maxWidth = Math.min(width, height * aspect)
  const zoom = Math.min(crop.zoom, maxWidth / Math.max(1, aspect))
  const edge = maxWidth / zoom
  return [(width - edge) * crop.x / 100, (height - edge / aspect) * crop.y / 100, edge] as const
}

function draw(canvas: HTMLCanvasElement, image: HTMLImageElement, crop: Crop, maxEdge: number, aspect?: number) {
  const ratio = aspect ?? image.naturalWidth / image.naturalHeight
  if (image.naturalWidth < ratio) throw new Error()
  const [x, y, edge] = cropArea(image.naturalWidth, image.naturalHeight, crop, ratio)
  const scale = Math.min(1, maxEdge / Math.max(edge, edge / ratio))
  canvas.height = Math.max(1, Math.floor(edge * scale / ratio))
  canvas.width = aspect === undefined ? Math.max(1, Math.floor(edge * scale)) : canvas.height * aspect
  const context = canvas.getContext("2d", {alpha: false})
  if (!context) throw new Error()
  context.fillStyle = "#141714"
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.drawImage(image, x, y, edge, edge / ratio, 0, 0, canvas.width, canvas.height)
}

function blobFrom(canvas: HTMLCanvasElement, format: string, quality?: number) {
  return new Promise<Blob>((resolve, reject) =>
    canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error()), format, quality))
}

async function prepare(image: HTMLImageElement, crop: Crop, pixels: number, limit: number, aspect?: number) {
  const canvas = document.createElement("canvas")
  draw(canvas, image, crop, pixels, aspect)
  const png = await blobFrom(canvas, "image/png")
  if (png.size <= limit) return png
  for (;;) {
    const jpeg = await blobFrom(canvas, "image/jpeg", .91)
    if (jpeg.size <= limit) return jpeg
    const side = Math.max(canvas.width, canvas.height)
    if (side <= 16) throw new Error()
    draw(canvas, image, crop, Math.max(16, Math.floor(side * 2 / 3)), aspect)
  }
}

export function ArtworkPicker({session, kind, value, change, onPending, onStage, maxBytes = MAX_IMAGE_BYTES,
  initialFile, resetLabel = "Удалить"}: {
  session: Session, kind: ArtworkKind, value?: string | null,
  change: (value: string | null) => void, onPending?: (pending: boolean) => void, maxBytes?: number
  initialFile?: File, resetLabel?: string, onStage?:(stage:PhotoStage)=>void
}) {
  const [image, setImage] = useState<HTMLImageElement>()
  const [crop, setCrop] = useState(center)
  const [error, fail] = useState("")
  const [reading, read] = useState(false)
  const [progress, report] = useState<number>()
  const [options, limits] = useState<ImageOptions>()
  const drawing = useRef<HTMLCanvasElement>(null)
  const version = useRef(0)
  const sending = useRef<AbortController | null>(null)
  const name = {avatar:"аватарку", profile:"обложку профиля", cover:"обложку", project:"изображение публикации"}[kind]
  const limit = Math.min(MAX_IMAGE_BYTES,maxBytes, options?.max_input_bytes ?? MAX_IMAGE_BYTES)
  const sizeError="Лимит файла — "+(limit / 1_000_000).toLocaleString("ru")+" МБ. Сожмите изображение и повторите выбор."
  const stage=(state:PhotoStage)=>{
    onStage?.(state)
    onPending?.(!["idle","failed"].includes(state))
  }
  const pixels = options?.[`${kind}_pixels`] ?? defaultPixels[kind]
  const aspect = kind === "profile" ? 2 : kind === "project" ? undefined : 1
  useEffect(() => () => { version.current++; sending.current?.abort() }, [])
  useEffect(() => {
    if (!session.uploadArtwork) return
    let active = true
    session.api<ImageOptions>("studio/images/options").then(result => {
      if (active && [result?.max_input_bytes, result?.avatar_pixels, result?.cover_pixels,
        result?.profile_pixels, result?.project_pixels]
        .every(value => Number.isSafeInteger(value) && value > 0)) limits(result)
    }).catch(() => undefined)
    return () => { active = false }
  }, [session.api, session.uploadArtwork])
  useEffect(() => {
    if (!image || !drawing.current) return
    try { draw(drawing.current, image, crop, 480, aspect) }
    catch { setImage(undefined); stage("failed"); fail(processError) }
  }, [image, crop, aspect])

  async function pick(file?: File) {
    if (!file || sending.current) return
    fail("")
    const nextVersion = ++version.current
    setImage(undefined)
    if (!file.size || file.size > limit) {
      read(false)
      stage("failed")
      fail(file.size ? sizeError : "Файл пуст. Выберите другое фото.")
      return
    }
    read(true)
    stage("reading")
    try {
      const decoded = await bounded(decode(file),30_000,readError)
      if (decoded.naturalWidth < (aspect ?? 1)) throw new PhotoIssue("Слишком узкое фото. Выберите другой снимок.")
      if (nextVersion === version.current) { setCrop(center); setImage(decoded); stage("crop") }
    } catch (err) {
      if (nextVersion === version.current) {
        fail(err instanceof PhotoIssue ? err.message : readError)
        stage("failed")
      }
    } finally { if (nextVersion === version.current) read(false) }
  }

  // Telegram may revoke the user gesture before an asynchronous editor has loaded.
  // A file selected on the track card still goes through the same checks and crop.
  useEffect(() => { if (initialFile) void pick(initialFile) }, [initialFile])

  function discard() {
    version.current++
    sending.current?.abort()
    sending.current=null
    setImage(undefined)
    read(false)
    fail("")
    report(undefined)
    stage("idle")
  }

  async function upload() {
    if (!image || sending.current || !session.uploadArtwork) return
    const controller = new AbortController()
    sending.current = controller
    report(0)
    stage("upload")
    fail("")
    let transferring=false
    try {
      const prepared = await bounded(prepare(image,crop,pixels,limit,aspect),30_000,processError)
      if (controller.signal.aborted) return
      transferring=true
      const saved = await session.uploadArtwork(kind,prepared,controller.signal,n=>{
        if (!controller.signal.aborted) report(n)
      })
      if (controller.signal.aborted) return
      if (!saved || saved.id === "standard" || !imageId.test(saved.id))
        throw new PhotoIssue("Сервер не подтвердил сохранение. Повторите загрузку.")
      change(saved.id)
      discard()
    } catch (err) {
      if (!controller.signal.aborted) {
        stage("retry")
        if(err instanceof PhotoIssue) fail(err.message)
        else if(!transferring) fail(processError)
        else if(!(err instanceof RequestError)||err.status===0)
          fail("Нет связи с сервером. Проверьте сеть и повторите загрузку.")
        else if(err.status===413) fail(sizeError)
        else if(err.status===415) fail(formatError)
        else if(err.code==="invalid_cover") fail(processError)
        else fail(explain(err))
      }
    } finally {
      if (sending.current === controller) sending.current = null
      if (!controller.signal.aborted) report(undefined)
    }
  }

  return <div className={"zrd-artwork zrd-artwork-" + kind}>
    <div className="zrd-artwork-preview">
      {image ? <canvas ref={drawing} aria-label="Предпросмотр кадра"/>
        : <ArtworkView api={session.api} artwork={value} kind={kind} large/>}
      <div>
        <label>{image || value && value !== "standard" ? "Заменить " + name : "Выбрать " + name}
          <input type="file" accept={artworkFormats} disabled={!session.uploadArtwork || progress !== undefined}
            onChange={event => {
              const file = event.target.files?.[0]
              event.target.value = ""
              void pick(file)
            }}/>
        </label>
        {value && resetLabel && !image && !reading && <button className="ghost" type="button" onClick={() => change(null)}>
          {resetLabel}</button>}
      </div>
    </div>
    {reading && <div role="status">Открываем изображение… <button type="button" className="ghost"
      onClick={discard}>Отменить</button></div>}
    {image && <div className="zrd-crop">
      <label>Масштаб<input type="range" min="1" max="3" step=".05" value={crop.zoom}
        disabled={progress !== undefined} onChange={event => setCrop({...crop, zoom: Number(event.target.value)})}/></label>
      <label>Горизонталь<input type="range" min="0" max="100" value={crop.x}
        disabled={progress !== undefined} onChange={event => setCrop({...crop, x: Number(event.target.value)})}/></label>
      <label>Вертикаль<input type="range" min="0" max="100" value={crop.y}
        disabled={progress !== undefined} onChange={event => setCrop({...crop, y: Number(event.target.value)})}/></label>
      <div className="mz-actions" tabIndex={-1}>
        <button className="primary" type="button" onClick={upload} disabled={progress !== undefined}>Применить кадр</button>
        <button className="ghost" type="button" onClick={discard}>Отменить</button>
      </div>
    </div>}
    {progress !== undefined && <div role="status"><progress max={100} value={progress}/>
      {progress === 100 ? "Сохраняем изображение…" : "Загрузка изображения · " + progress + "%"}</div>}
    {error && <p role="alert">{error}</p>}
  </div>
}
