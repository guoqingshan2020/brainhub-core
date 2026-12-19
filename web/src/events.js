// Transport-independent SSE parser. Handles chunk boundaries and CRLF.
export function consumeEvents(buffer, onEvent){
  let boundary;
  while((boundary=buffer.search(/\r?\n\r?\n/))>=0){
    const block=buffer.slice(0,boundary), separator=buffer.slice(boundary).match(/^\r?\n\r?\n/)[0];
    buffer=buffer.slice(boundary+separator.length);
    const event={type:'message',data:'',id:null};
    for(const line of block.split(/\r?\n/)){
      if(line.startsWith('id:'))event.id=Number(line.slice(3).trim());
      if(line.startsWith('event:'))event.type=line.slice(6).trim();
      if(line.startsWith('data:'))event.data+=line.slice(5).trimStart()+'\n';
    }
    if(event.data){event.data=JSON.parse(event.data.trimEnd());onEvent(event);}
  }
  return buffer;
}
