// Keep command tracebacks in Diagnostics, not in the operation status line.
export function errorSummary(error){
 const text=String(error||'').trim();
 if(!text)return '';
 const exceptions=[...text.matchAll(/(?:^|\n)(?:[\w.]*Error|Exception):\s*([^\n]+)/g)];
 const message=exceptions.length?exceptions[exceptions.length-1][1]:text.split('\n')[0];
 return message.length>180?message.slice(0,177)+'…':message;
}
