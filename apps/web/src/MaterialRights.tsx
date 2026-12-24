import "./materialRights.css"

const revision="2026-12-15.1"
const statements={
  composition:"Могу разместить музыкальное произведение от имени всех авторов.",
  recording:"Имею права на эту фонограмму.",
  performance:"Согласовал размещение записи с исполнителями.",
  vocals:"Согласовал использование вокальных партий.",
  lyrics:"У меня есть разрешение на использование текста в записи.",
  cover:"У меня есть права на эту обложку.",
  images:"У меня есть разрешение на изображения, использованные в обложке.",
  placement:"Разрешаю хранение и размещение этой версии в RADIO ZRD.",
  on_demand:"Разрешаю прослушивание записи по запросу.",
  first_airing:"Разрешаю первый выход в радиоэфир.",
  repeat_airing:"Разрешаю повторные выходы в радиоэфир."
} as const
type Check=keyof typeof statements
const optional={samples:"Семплы сторонних авторов",derivative:"Переработка или ремикс"} as const
type Scope={revision:string,vocal:boolean,customCover:boolean}
export type Rights=Partial<Record<Check,boolean> & Record<keyof typeof optional,"none"|"authorized">>

function clauses(scope:Scope) {
  return (Object.keys(statements) as Check[]).filter(key=>
    key==="vocals"||key==="lyrics"?scope.vocal:key==="cover"||key==="images"?scope.customCover:true)
}

export function claims(scope:Scope,answers:Rights) {
  const affirm=clauses(scope)
  if (scope.revision!==revision || !answers.samples || !answers.derivative || !affirm.every(key=>answers[key]))
    return undefined
  return revision+";"+[...affirm,answers.samples==="none"?"no_samples":"samples",
    answers.derivative==="none"?"no_derivative":"derivative"].join(",")
}

export function MaterialRights({scope,value,update,disabled}:{
  scope:Scope,value:Rights,update:(rights:Rights)=>void,disabled:boolean
}) {
  if (scope.revision!==revision) return <p role="alert">Изменились условия размещения. Переоткройте приложение.</p>
  return <fieldset className="zr-permissions" disabled={disabled}>
    <legend>Права на эту версию</legend>
    <p>Редакция от 15 декабря 2026 года. Выберите подтверждения для выбранного файла. Они сохранятся вместе с его контрольной суммой.</p>
    {clauses(scope).map(key=><label className="tr-check" key={key}>
      <input type="checkbox" checked={value[key]===true} onChange={e=>update({...value,[key]:e.target.checked})}/>
      {statements[key]}
    </label>)}
    {(Object.keys(optional) as (keyof typeof optional)[]).map(key=><label key={key}>{optional[key]}
      <select value={value[key]??""}
        onChange={e=>update({...value,[key]:e.target.value||undefined})}>
        <option value="">Уточните</option>
        <option value="none">В этой записи нет</option>
        <option value="authorized">Использую с разрешения</option>
      </select>
    </label>)}
  </fieldset>
}
