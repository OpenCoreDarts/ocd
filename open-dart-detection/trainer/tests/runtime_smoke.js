// Runtime smoke: execute the trainer UI's top-level script with DOM stubs. Catches what
// node --check cannot: TDZ/undefined-identifier crashes at load (the class of bug that shipped
// a dead page as 0.4.14 and killed detection for four spike rounds).
const s = require("fs").readFileSync(process.argv[2], "utf8");
const el = () => new Proxy(function(){}, {get:(t,k)=>{
  if(k==="classList") return {add(){},remove(){},toggle(){},contains(){return false}};
  if(k==="style") return new Proxy({},{get:()=>"",set:()=>true});
  if(k==="dataset") return {};
  if(k==="value") return "";
  if(k==="addEventListener"||k==="setAttribute"||k==="getAttribute"||k==="requestFullscreen") return ()=>{};
  if(k==="appendChild"||k==="removeChild") return ()=>el();
  if(k==="querySelectorAll") return ()=>[];
  if(k==="getBoundingClientRect") return ()=>({left:0,top:0,width:100,height:100});
  if(k==="clientWidth"||k==="clientHeight") return 100;
  return typeof t[k]!=="undefined"?t[k]:el(); }, set:()=>true, apply:()=>el()});
global.window = new Proxy({}, {get:(t,k)=>{ if(k==="addEventListener") return ()=>{};
  if(k==="location") return {reload(){}}; if(k==="navigator") return global.navigator; if(k==="matchMedia") return ()=>({matches:false,addEventListener(){}}); if(k==="innerWidth"||k==="innerHeight") return 800; return t[k]; }, set:()=>true});
global.document = {getElementById:()=>el(), createElementNS:()=>el(), createElement:()=>el(),
  addEventListener:()=>{}, body:el(), documentElement:el(), querySelectorAll:()=>[], querySelector:()=>el(),
  fullscreenElement:null};
global.localStorage = {getItem:()=>null, setItem(){}};
global.navigator = {}; global.performance = {now:()=>0};
global.requestAnimationFrame = ()=>0; global.cancelAnimationFrame = ()=>{};
global.setInterval = ()=>0; global.setTimeout = ()=>0; global.clearTimeout = ()=>{};
global.fetch = ()=>new Promise(()=>{});
global.matchMedia = ()=>({matches:false,addEventListener(){}});
global.screen = {orientation:{addEventListener(){}}};
global.Image = function(){ return {decode:()=>new Promise(()=>{})}; };
try { new Function(s); console.log("RUNTIME SMOKE: top-level executed without throwing"); }
catch(e){ console.log("RUNTIME SMOKE FAILED:", e.constructor.name+":", e.message, "\n",
  (e.stack||"").split("\n")[1]); process.exit(1); }
