/** Board geometry helpers — pure-ish; read bd.svg.*/
import { bd } from './owned.ts'

export function ang(i){return (90-18*i)*Math.PI/180;}

export function P(r,a){return [r*Math.cos(a), -r*Math.sin(a)];}


export function wedge(r1,r2,ac){            // annular slice (±9°) around centre angle ac, built from chords
  const h=9*Math.PI/180; let d='';
  for(let k=0;k<=8;k++){const a=ac-h+2*h*k/8; d+=(k?'L ':'M ')+(r2*Math.cos(a)).toFixed(1)+' '+(-r2*Math.sin(a)).toFixed(1)+' ';}
  for(let k=8;k>=0;k--){const a=ac-h+2*h*k/8; d+='L '+(r1*Math.cos(a)).toFixed(1)+' '+(-r1*Math.sin(a)).toFixed(1)+' ';}
  return d+'Z';
}

export function svgPoint(ev){
  const pt=bd.svg.createSVGPoint(); const t=ev.touches?ev.touches[0]:ev;
  pt.x=t.clientX;pt.y=t.clientY; const p=pt.matrixTransform(bd.svg.getScreenCTM().inverse());
  return [p.x,-p.y];
}


export function boardMmAtClient(clientX, clientY){
  const pt = bd.svg.createSVGPoint();
  pt.x = clientX; pt.y = clientY;
  const p = pt.matrixTransform(bd.svg.getScreenCTM().inverse());
  return {x: Math.round(p.x*10)/10, y: Math.round((-p.y)*10)/10};
}


export function clientAtBoardMm(x, y){
  const pt = bd.svg.createSVGPoint();
  pt.x = x; pt.y = -y;
  const p = pt.matrixTransform(bd.svg.getScreenCTM());
  return {x: p.x, y: p.y};
}


export function mmDist(a, b){
  if(!a || !b) return Infinity;
  return Math.hypot(a.x - b.x, a.y - b.y);
}


