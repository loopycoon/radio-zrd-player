import {useEffect,useRef,useState,type PointerEvent} from "react"
import {ArrowDown, ArrowUp, GripVertical, ListOrdered, Pin, X} from "lucide-react"
import {explain,RequestError,type Session} from "./api"
import "./artistOrder.css"

export type ReleaseMeta={description?:string|null,genres?:string[],participants?:string[]}
export function ReleaseInfo({item}:{item:ReleaseMeta}) {
  return <>
    {!!item.genres?.length&&<p>{item.genres.join(" · ")}</p>}
    {!!item.participants?.length&&<p>Участники · {item.participants.join(", ")}</p>}
    {item.description&&<p className="ao-description">{item.description}</p>}
  </>
}

const formats=[["all","Все"],["tracks","Треки"],["single","Single"],["ep","EP"],["lp","LP"],
  ["album","Альбомы"],["collection","Сборники"],["remix","Ремиксы"]]
export function ReleaseFormats({value,select}:{value:string,select:(value:string)=>void}) {
  return <div className="ao-formats" role="group" aria-label="Формат релиза">
    {formats.map(([key,label])=><button type="button" key={key} aria-pressed={value===key}
      onClick={()=>{if(key!==value)select(key)}}>{label}</button>)}
  </div>
}

export function reordered<T>(rows:T[],from:number,to:number) {
  if(from===to||from<0||to<0||from>=rows.length||to>=rows.length)return rows
  const copy=rows.slice()
  const [item]=copy.splice(from,1)
  copy.splice(to,0,item)
  return copy
}

// Only the grip captures touch. Swiping the rest of the row scrolls normally.
export function ReorderGrip({index,move}:{index:number,move:(target:number)=>void}) {
  const drag=useRef<{id:number,source:HTMLElement,target:HTMLElement,rows:HTMLElement[]}|null>(null)
  function clear() {
    const item=drag.current
    drag.current=null
    if(!item)return
    delete item.source.dataset.moving
    delete item.target.dataset.drop
  }
  useEffect(()=>clear,[])
  function start(e:PointerEvent<HTMLButtonElement>) {
    if(!e.isPrimary||e.button!==0)return
    const source=e.currentTarget.closest<HTMLElement>("[data-move-item]")
    const parent=source?.parentElement
    if(!source||!parent)return
    const rows=[...parent.querySelectorAll<HTMLElement>(":scope > [data-move-item]")]
    e.currentTarget.setPointerCapture(e.pointerId)
    source.dataset.moving="true"
    drag.current={id:e.pointerId,source,target:source,rows}
  }
  function update(e:PointerEvent<HTMLButtonElement>) {
    const item=drag.current
    if(!item||item.id!==e.pointerId)return
    const scroller=item.source.closest<HTMLElement>(".ao-order-list")
    const bounds=scroller?.getBoundingClientRect()
    const top=bounds?.top??0,bottom=bounds?.bottom??window.innerHeight
    const step=e.clientY<top+42?-18:e.clientY>bottom-42?18:0
    if(step)(scroller??window).scrollBy(0,step)
    const row=item.rows.find(node=>{const rect=node.getBoundingClientRect();return rect.bottom>=e.clientY})
      ??item.rows[item.rows.length-1]
    if(!row||row===item.target)return
    delete item.target.dataset.drop
    item.target=row
    if(item.target!==item.source)item.target.dataset.drop=item.rows.indexOf(row)>index?"after":"before"
  }
  return <button type="button" className="ao-grip" aria-label={"Перетащить · "+(index+1)}
    title="Перетащить или использовать кнопки «Выше» и «Ниже»" tabIndex={-1}
    onPointerDown={start} onPointerMove={update} onPointerUp={e=>{
      const item=drag.current
      if(!item||item.id!==e.pointerId)return
      const to=item.rows.indexOf(item.target)
      clear()
      if(to>=0&&to!==index)move(to)
    }} onLostPointerCapture={clear} onPointerCancel={clear}><GripVertical size={20}/></button>
}

type Work={id:string,title:string,visible:boolean,pinned:boolean}
type Snapshot={revision:string,items:Work[]}
export function ArtistOrder({session,category,saved}:{session:Session,category:"demos"|"releases",saved:()=>void}) {
  const [active,show]=useState(false)
  const [original,receive]=useState<Snapshot>()
  const [positions,order]=useState<number[]>([])
  const [busy,mark]=useState(false)
  const [error,fail]=useState("")
  const [retry,reload]=useState(0)
  const dialog=useRef<HTMLDialogElement>(null)
  const path="music/me/order/"+category
  useEffect(()=>{
    if(!active||!dialog.current)return
    const modal=dialog.current
    modal.showModal()
    let alive=true
    fail("");receive(undefined);order([])
    session.api<Snapshot>(path).then(data=>{
      if (!alive)return
      receive(data);order(data.items.map((_,i)=>i))
    }).catch(e=>{if(alive)fail(explain(e))})
    return ()=>{alive=false;modal.close()}
  },[active,path,retry,session.api])
  async function save() {
    if(!original||busy)return
    mark(true);fail("")
    try {
      await session.api(path,"PUT",{expected:original.revision,positions})
      show(false);saved()
    }catch(e){fail(e instanceof RequestError&&e.status===409?"Список уже изменён. Загрузите актуальный порядок.":explain(e))}
    finally{mark(false)}
  }
  const dirty=positions.some((value,index)=>index!==value)
  const name=category==="demos"?"Порядок демок":"Порядок релизов"
  return <>
    <button type="button" className="ghost" onClick={()=>show(true)}><ListOrdered size={17}/>Изменить порядок</button>
    {active&&<dialog ref={dialog} className="ao-order" aria-label={name} onCancel={e=>{e.preventDefault();if(!busy)show(false)}}>
      <div><h2>{name}</h2><button type="button" disabled={busy} aria-label="Закрыть" onClick={()=>show(false)}><X size={20}/></button></div>
      {!original&&!error&&<p>Загружаем список…</p>}
      {original&&<>
        {positions.length<2?<p>Для перестановки нужны хотя бы две работы.</p>:<p>{category==="demos" && "Первые три доступных трека появятся в «Людях». "}Потяните за ручку слева или используйте кнопки «Выше» и «Ниже».</p>}
        {original.items.some(row=>row.pinned)&&<p>Закреплённая демка останется первой до снятия закрепления.</p>}
        <ol className="ao-order-list">{positions.map((value,i)=>{
          const item=original.items[value]
          const move=(to:number)=>{if(!busy)order(reordered(positions,i,to))}
          return <li key={item.id} data-move-item="">
            <ReorderGrip index={i} move={move}/>
            <span>{i+1}. {item.pinned&&<Pin size={15}/>} {item.title}{!item.visible&&<small>Скрыто</small>}</span>
            <button type="button" disabled={busy||i===0} onClick={()=>move(i-1)}><ArrowUp size={15}/>Выше</button>
            <button type="button" disabled={busy||i===positions.length-1} onClick={()=>move(i+1)}><ArrowDown size={15}/>Ниже</button>
          </li>
        })}</ol>
      </>}
      {error&&<p role="alert">{error} <button type="button" onClick={()=>reload(n=>n+1)}>Обновить</button></p>}
      <div>
        <button type="button" className="ghost" disabled={busy} onClick={()=>show(false)}>Отмена</button>
        <button type="button" className="primary" disabled={busy||!dirty} onClick={()=>void save()}>{busy?"Сохраняем…":"Сохранить"}</button>
      </div>
    </dialog>}
  </>
}
