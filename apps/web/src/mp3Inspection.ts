// Local hints only. FFprobe, full decoding, MPEG integrity and the finished
// file size are still checked on the server before any storage operation.
export type Tags=Partial<Record<"title"|"artist"|"genre"|"album"|"bpm"|"key"|"date"|"composer"|"lyricist",string>>
const fields:Record<string,keyof Tags>={
  TIT2:"title",TPE1:"artist",TCON:"genre",TALB:"album",TBPM:"bpm",TKEY:"key",TDRC:"date",
  TCOM:"composer",TEXT:"lyricist",TT2:"title",TP1:"artist",TAL:"album",TCO:"genre",TBP:"bpm"
}
const damaged="Не получилось прочитать MP3. Проверьте целостность файла."
const headerSize=10
const tagBudget=512_000+headerSize // services/worker/tags.py MAX_ID3_PAYLOAD

function clean(value:string){
  return value.split("\0",1)[0]
    .replace(/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g," ").trim().slice(0,160)
}

function legacyText(data:Uint8Array){
  const nul=data.indexOf(0)
  const bytes=nul<0?data:data.subarray(0,nul)
  // Old tags lack an encoding declaration. Prefer intact UTF-8, then recognise
  // Cyrillic words in Windows-1251. An isolated accent in Björk or Café stays Latin.
  try{return clean(new TextDecoder("utf-8",{fatal:true}).decode(bytes))}catch{}
  try{
    const russian=new TextDecoder("windows-1251",{fatal:true}).decode(bytes)
    if(/(?:^|[^a-zа-яё])(?:[а-яё]{2,}|я)(?=$|[^a-zа-яё])/i.test(russian))return clean(russian)
  }catch{}
  return clean(String.fromCharCode(...bytes))
}

function textField(bytes:Uint8Array){
  if(bytes.length<2||bytes.length>2048||bytes[0]>3)return ""
  if(bytes[0]===0)return legacyText(bytes.subarray(1))
  const charset=bytes[0]===3?"utf-8":
    bytes[0]===2||bytes[1]===254&&bytes[2]===255?"utf-16be":"utf-16le"
  try{
    return clean(new TextDecoder(charset,{fatal:true}).decode(bytes.subarray(1)))
  }catch{return ""}
}
export function inspectMp3(input:Uint8Array,storage:number,seconds:number){
  const view=new DataView(input.buffer,input.byteOffset,input.byteLength)
  const tags:Tags={}
  const ascii=(start:number,len:number)=>String.fromCharCode(...input.subarray(start,start+len))
  function sync(start:number){
    if(start+4>input.length)return -1
    const [a,b,c,d]=input.subarray(start,start+4)
    return (a|b|c|d)>127?-1:a*2097152+b*16384+c*128+d
  }
  let at=0
  for(let count=0;ascii(at,3)==="ID3";count++){
    const version=input[at+3],flags=input[at+5],size=sync(at+6)
    const begin=at+10,end=begin+size
    if(count>=63||size<0||end>input.length||![2,3,4].includes(version))throw Error(damaged)
    // Ignore unknown frames and old cover bytes. Never transfer them to the new tags.
    const small=version===2,header=small?6:10
    let p=begin
    if((flags&64)&&!small&&size>=4){
      const extra=version===4?sync(p):view.getUint32(p)+4
      p=extra>0?p+extra:end
    }
    for(let n=0;n<512 && p+header<=end && input[p]!==0;n++){
      const key=fields[ascii(p,small?3:4)]
      const length=small?view.getUint32(p+2)&0xffffff:version===4?sync(p+4):view.getUint32(p+4)
      if(length<=0||length>end-p-header)break
      if(key && !tags[key] && (small||!input[p+9])){
        const value=textField(input.subarray(p+header,p+header+length))
        if(value)tags[key]=value
      }
      p+=header+length
    }
    at=end+(version===4&&(flags&16)?10:0)
  }
  if(at)while(at<input.length && input[at]===0)at++
  const start=at
  let count=0,rate=0
  while(at+4<=input.length && input[at]===255 && (input[at+1]&254)===250){
    const frequency=[44100,48000][input[at+2]>>2&3]
    if(!frequency||rate&&frequency!==rate)throw Error("Нужна постоянная частота 44,1 или 48 кГц.")
    rate=frequency
    if((input[at+3]>>6)>1)throw Error("Поддерживается только стерео MP3.")
    const kbps=[0,32,40,48,56,64,80,96,112,128,160,192,224,256,320][input[at+2]>>4]
    const indexFrame=!count&&["Info","Xing"].includes(ascii(at+36,4))
    if(!kbps||kbps!==320&&!indexFrame)throw Error("Требуется MP3 с постоянным битрейтом 320 кбит/с.")
    at+=Math.floor(144000*kbps/rate)+(input[at+2]>>1&1)
    count++
  }
  if(!count||at>input.length)throw Error(damaged)
  let end=input.length
  if(end-at>=128&&ascii(end-128,3)==="TAG"){
    end-=128
    for(const [i,key] of (["title","artist","album"] as const).entries()){
      if(tags[key])continue
      const offset=end+3+i*30
      const value=legacyText(input.subarray(offset,offset+30))
      if(value)tags[key]=value
    }
  }
  if(end-at>=32&&ascii(end-32,8)==="APETAGEX"){
    const length=view.getUint32(end-20,true)
    if(length<32)throw Error(damaged)
    end-=length+(input[end-9]&128?32:0)
  }
  if(end!==at)throw Error(damaged)
  // Gapless MP3 may include an Info frame, encoder delay and final padding.
  if((count-4)*1152>seconds*rate)throw Error("Композиция превышает лимит длительности.")
  const audioBytes=at-start
  if(audioBytes+tagBudget>Math.min(20_000_000,storage))
    throw Error("С учётом новых тегов и обложки нельзя гарантировать размещение этой версии в хранилище.")
  return {tags,audioBytes}
}
