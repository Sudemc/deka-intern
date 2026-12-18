'use strict';
const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.resolve(__dirname,'../..');
const catalog=fs.readFileSync(path.join(root,'static/js/i18n_alpha526.js'),'utf8');
const shell=fs.readFileSync(path.join(root,'static/js/ux_shell_v10620.js'),'utf8');
const html=fs.readFileSync(path.join(root,'static/index.html'),'utf8');
const ctx=vm.createContext({window:{},localStorage:{getItem:()=>null}});
vm.runInContext(catalog,ctx);
const a=shell.indexOf('const phrases='),b=shell.indexOf('let lang=',a);
vm.runInContext(shell.substring(a,b)+';window.ArdenixI18n.registerLegacy(phrases);',ctx);
const t=ctx.window.ArdenixI18n;
const cases=[
 ['Motor teşhisi','Renderer diagnostics','Renderdiagnose'],
 ['Yeni kaynak olarak ekle','Add as new source','Als neue Quelle hinzufügen'],
 ['Seçili katmanları dönüştür','Transform selected layers','Ausgewählte Lagen transformieren'],
 ['Kaynak Özellikleri…','Source Properties...','Quelleigenschaften…'],
 ['2 kaynak · 78.404 obje','2 sources · 78.404 objects','2 Quellen · 78.404 Objekte'],
 ['GPU V2 · Kaynak Çakışması','GPU V2 · Source Overlay','GPU V2 · Quellüberlagerung'],
 ['Ölçümü sıfırla','Reset statistics','Statistik zurücksetzen'],
 ['3 Görünüş PDF','Three-view PDF','Drei-Ansichten-PDF'],
 ['PCB kalınlığı (mm)','PCB thickness (mm)','Leiterplattendicke (mm)'],
 ['Dosyalar sunucuya gönderiliyor: 42%','Uploading files to server: 42%','Dateien werden zum Server übertragen: 42%'],
 ['1/2 · A · board.gbr referansını seç','1/2 · Select A · board.gbr reference','1/2 · Referenz A · board.gbr wählen'],
 ['Katman adı / Layer name\nOrijinal / Original: file.gbr','Layer name\nOriginal: file.gbr','Lagenname\nOriginal: file.gbr'],
 ['GPU Overlay · maskeler 702 / cache 10 · 9.8 MB maske (tahmini)','GPU Overlay · masks 702 / cache 10 · 9.8 MB masks (estimated)','GPU-Überlagerung · Masken 702 / Cache 10 · 9.8 MB Masken (geschätzt)']
];
for(const row of cases)for(const source of row)for(const [i,l] of ['tr','en','de'].entries())assert.equal(t.translate(source,l),row[i],source+' -> '+l);
for(const x of ['808-404R5.gtp','1.000','87.3°','A · board.gbr','PWR_CTRL_R5','J3'])for(const l of ['tr','en','de'])assert.equal(t.translate(x,l),x);
t.setLocale('de');assert.equal(t.translate('Ölçümü sıfırla'),'Statistik zurücksetzen');t.setLocale('tr');assert.equal(t.translate('Statistik zurücksetzen'),'Ölçümü sıfırla');
assert(t.stats().rows>1000);assert(t.stats().patterns>100);assert(html.includes('id="startLanguage526"'));assert(!html.includes('id="gpuExperimental523"'));
assert(html.indexOf('i18n_alpha526.js')<html.indexOf('app.js?v=100alpha526'));
assert(shell.includes('isRaw(p)')&&shell.includes('isRaw(el)')&&shell.includes('attributeFilter:[\'title\',\'aria-label\',\'placeholder\',\'alt\']'));
console.log('PASS Alpha 5.2.6: TR/EN/DE roundtrip, static/dynamic UI, literal names/coordinates, persisted locale bridge, raw guards, no experimental checkbox',t.stats());
