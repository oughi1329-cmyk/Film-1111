function FilmSearch(root){
var q=document.getElementById('q'),res=document.getElementById('res');if(!q)return;
var loading=false;
function esc(s){return String(s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
function load(cb){if(window.FILM_INDEX)return cb();if(loading)return;loading=true;var s=document.createElement('script');s.src=root+'search-index.js';s.onload=cb;document.head.appendChild(s)}
function run(){var t=q.value.trim().toLowerCase();if(!t){res.innerHTML='';return}
var f=window.FILM_INDEX.filter(function(r){return r[0].indexOf(t)>=0||r[1].toLowerCase().indexOf(t)>=0}).slice(0,8);
res.innerHTML='<div class="f-results">'+(f.length?f.map(function(r){return '<a class="f-result" href="'+root+r[2]+'"><span dir="auto">'+esc(r[0]||r[1])+'</span><small>'+esc(r[3])+'</small></a>'}).join(''):'<p class="f-empty">لا نتائج.</p>')+'</div>'}
q.addEventListener('focus',function(){load(function(){})});
q.addEventListener('input',function(){loading=false;load(run)});
}
