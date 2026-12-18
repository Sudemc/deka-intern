/* V10.6.25 - forgiving nested menu hover; no polling, no canvas listeners. */
(() => {
  'use strict';
  const CLOSE_DELAY_MS = 320;
  const timers = new WeakMap();
  function clear(node) { const t = timers.get(node); if (t) clearTimeout(t); timers.delete(node); }
  function hide(node) { clear(node); node.classList.remove('hover-linger'); node.querySelectorAll('.hasSub.hover-linger').forEach(child => {clear(child); child.classList.remove('hover-linger');}); }
  function scheduleClose(node) { clear(node); timers.set(node, setTimeout(() => hide(node), CLOSE_DELAY_MS)); }
  function open(node, selector) {
    clear(node);
    const parent=node.parentElement;
    if (parent) [...parent.children].forEach(sibling => { if(sibling!==node && sibling.matches?.(selector)) hide(sibling); });
    node.classList.add('hover-linger');
  }
  function attach(node, selector) {
    node.addEventListener('pointerenter', e => {if(e.pointerType==='touch')return; open(node,selector)});
    node.addEventListener('pointerleave', e => {if(e.pointerType==='touch')return; scheduleClose(node)});
    node.addEventListener('focusin', () => open(node,selector));
  }
  function init() {
    const menuBar=document.querySelector('.menubar'); if(!menuBar)return;
    menuBar.querySelectorAll('.menu').forEach(n=>attach(n,'.menu'));
    menuBar.querySelectorAll('.menuItem.hasSub').forEach(n=>attach(n,'.menuItem.hasSub'));
    document.addEventListener('pointerdown', event=>{if(!menuBar.contains(event.target))menuBar.querySelectorAll('.hover-linger').forEach(hide);},true);
    menuBar.addEventListener('click',event=>{const item=event.target.closest('.menuItem');if(item && !item.classList.contains('hasSub'))menuBar.querySelectorAll('.hover-linger').forEach(hide);});
    document.addEventListener('keydown',event=>{if(event.key==='Escape')menuBar.querySelectorAll('.hover-linger').forEach(hide)});
  }
  if (document.readyState==='loading') document.addEventListener('DOMContentLoaded',init,{once:true}); else init();
})();
