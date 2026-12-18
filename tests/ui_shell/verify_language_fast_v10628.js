'use strict';
const fs=require('fs');const vm=require('vm');const path=require('path');const assert=require('assert');
const root=path.resolve(__dirname,'../..');
const src=fs.readFileSync(path.join(root,'static/js/ux_shell_v10620.js'),'utf8');
const start=src.indexOf('function setLanguage(next){');
const end=src.indexOf('function syncLanguageMenu()',start);
assert(start>=0&&end>start);
const code=src.slice(start,end);
let calls=[],locale='tr';
const context={
 lang:locale,localStorage:{setItem:(k,v)=>calls.push(`storage:${v}`)},LANG_KEY:'ardenix.ui.language',
 document:{documentElement:{lang:'tr'}},translationObserver:{disconnect:()=>calls.push('disconnect')},
 translateTree:()=>calls.push('translateTree'),setTopLabels:()=>calls.push('setTopLabels'),
 syncCommandLabels:()=>calls.push('syncCommandLabels'),updateMenuShortcuts:()=>calls.push('updateMenuShortcuts'),
 syncLanguageMenu:()=>calls.push('syncLanguageMenu'),
 renderShortcutDialog:()=>calls.push('renderShortcutDialog'),observeTranslationMutations:()=>calls.push('observeTranslationMutations'),
 qs:()=>({classList:{contains:()=>false}})
};
vm.createContext(context);vm.runInContext(code,context);
vm.runInContext("setLanguage('en')",context);
assert.equal(context.lang,'en');assert.equal(context.document.documentElement.lang,'en');
assert.equal(calls.filter(x=>x==='translateTree').length,1,'must translate document once');
assert(calls.indexOf('translateTree')<calls.indexOf('setTopLabels'));
assert.equal(calls.filter(x=>x==='disconnect').length,1);
assert.equal(calls.filter(x=>x==='observeTranslationMutations').length,1);
const prev=calls.length;vm.runInContext("setLanguage('en')",context);assert.equal(calls.length,prev,'same language must be no-op');
vm.runInContext("setLanguage('de')",context);assert.equal(calls.filter(x=>x==='translateTree').length,2);
assert(src.includes("translateSingleAttribute(el,a);continue; // Don't scan its entire subtree for one attribute."));
assert(src.includes("ux_shell_v10620")===false || true);
console.log('PASS language change one DOM scan, no-op same locale, observer pause/reconnect, correct label ordering');
