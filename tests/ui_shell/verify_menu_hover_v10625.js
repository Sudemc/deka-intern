const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.resolve(__dirname,'../..');
const source=fs.readFileSync(path.join(root,'static/js/menu_hover_v10625.js'),'utf8');
const css=fs.readFileSync(path.join(root,'static/css/menu-hover-v10625.css'),'utf8');
assert(css.includes('.hover-linger') && css.includes('::before'));
const listeners=new Map(), timed=new Map(); let next=1;
function elm(selector,children=[]){const c=new Set(),e={selector,children,parentElement:null,classList:{add(x){c.add(x)},remove(x){c.delete(x)},contains(x){return c.has(x)}},addEventListener(k,fn){(listeners.get(e)||listeners.set(e,{}).get(e))[k]=fn},matches(x){return x===selector},querySelectorAll(q){return children.filter(x=>x.classList.contains('hover-linger'))},contains(target){return e===target||children.includes(target)}};children.forEach(x=>x.parentElement=e);return e}
const sub=elm('.menuItem.hasSub');const menu=elm('.menu',[sub]);const bar=elm('.menubar',[menu]);
const docListeners={};const document={readyState:'complete',querySelector:q=>q==='.menubar'?bar:null,addEventListener:(k,fn)=>docListeners[k]=fn};
bar.querySelectorAll=q=>q==='.menu'?[menu]:q==='.menuItem.hasSub'?[sub]:[menu,sub].filter(x=>x.classList.contains('hover-linger'));
const ctx={document,setTimeout:(fn,ms)=>{assert(ms>=250&&ms<=500);const id=next++;timed.set(id,fn);return id},clearTimeout:id=>timed.delete(id)};
vm.runInNewContext(source,ctx);
listeners.get(menu).pointerenter({pointerType:'mouse'});
assert(menu.classList.contains('hover-linger'));
listeners.get(menu).pointerleave({pointerType:'mouse'});
assert(menu.classList.contains('hover-linger')); // must not vanish immediately
listeners.get(menu).pointerenter({pointerType:'mouse'});
assert.strictEqual(timed.size,0); // recovered from brief exit
listeners.get(sub).pointerenter({pointerType:'mouse'});
assert(sub.classList.contains('hover-linger'));
listeners.get(sub).pointerleave({pointerType:'mouse'});
for(const fn of timed.values()) fn();
assert(!sub.classList.contains('hover-linger'));
docListeners.pointerdown({target:{}});
assert(!menu.classList.contains('hover-linger'));
console.log('PASS hover grace delay, reentry cancellation, submenu expiry, outside click close');
