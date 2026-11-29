/* Film 1111 — small progressive enhancements; no external dependencies */
(function(){
  'use strict';
  var q=document.getElementById('q');
  if(q){
    q.setAttribute('enterkeyhint','search');
    q.addEventListener('keydown',function(e){if(e.key==='Escape'){q.value='';q.dispatchEvent(new Event('input'));q.blur();}});
  }
  document.querySelectorAll('.f-row,.f-feat').forEach(function(row){
    row.setAttribute('tabindex','0');
    row.setAttribute('aria-label','قائمة أعمال قابلة للتمرير أفقياً');
    row.addEventListener('keydown',function(e){
      if(e.key==='ArrowLeft'){row.scrollBy({left:-220,behavior:'smooth'});e.preventDefault();}
      if(e.key==='ArrowRight'){row.scrollBy({left:220,behavior:'smooth'});e.preventDefault();}
    });
  });
  document.querySelectorAll('img[loading="lazy"]').forEach(function(img){img.decoding='async';});
})();
