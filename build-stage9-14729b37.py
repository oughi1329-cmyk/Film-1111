#!/usr/bin/env python3
"""Film 1111 site builder. Reads TMDB_KEY from the environment, fetches fresh data from TMDB,
writes a static site into ./site. Nothing is cached between runs. Exits with an error (so the
old site stays online) if the data looks incomplete."""
import os,sys,json,re,html,time,shutil,datetime,unicodedata,urllib.request,urllib.parse,urllib.error,threading
import concurrent.futures as cf

HERE=os.path.dirname(os.path.abspath(__file__))
OUT=os.path.join(HERE,'site')
TARGET=int(os.environ.get('TARGET_TITLES','27000'))
MIN_TITLES=int(os.environ.get('MIN_TITLES',str(min(int(TARGET*0.5),9000))))
DISC_PAGES=int(os.environ.get('DISCOVER_PAGES','25'))
WP_REGION=os.environ.get('WATCH_REGION','DZ')
WPC=['DZ', 'MA', 'TN', 'EG', 'LY', 'SA', 'AE', 'QA', 'KW', 'BH', 'OM', 'JO', 'LB', 'IQ', 'FR', 'GB', 'US']
KEY=(os.environ.get('TMDB_KEY') or '').strip()
if not KEY:
    sys.exit('ERROR: TMDB_KEY secret is missing. Add it in Settings > Secrets and variables > Actions.')
BEARER=len(KEY)>40
API='https://api.themoviedb.org/3'
fails=0; calls=0; lock=threading.Lock()

def get(path,**params):
    global fails,calls
    q=dict(params)
    hdr={'accept':'application/json'}
    if BEARER: hdr['Authorization']='Bearer '+KEY
    else: q['api_key']=KEY
    url=API+path+('?'+urllib.parse.urlencode(q) if q else '')
    with lock: calls+=1
    for k in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=hdr),timeout=25) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code==401: sys.exit('ERROR: TMDB rejected the key (401). Check the TMDB_KEY secret.')
            if e.code==404: break
            time.sleep(int(e.headers.get('Retry-After','2')) if e.code==429 else 1+k)
        except Exception:
            time.sleep(1+k)
    with lock: fails+=1
    return None

def pmap(fn,xs,n=int(os.environ.get('THREADS','10'))):
    with cf.ThreadPoolExecutor(n) as ex: return list(ex.map(fn,xs))

# ---------- choose titles ----------
def ids_from(path,pages,**p):
    out=[]
    for r in pmap(lambda pg:get(path,page=pg,language='en-US',**p),range(1,pages+1)):
        for x in (r or {}).get('results',[]):
            if not x.get('adult') and x.get('poster_path'): out.append(x['id'])
    return out
def build_selection():
    sel={'movie':{},'tv':{}}  # id -> rank score
    def add(kind,ids,w):
        for n,i in enumerate(ids):
            sel[kind][i]=sel[kind].get(i,0)+w+(1000-n)/1000
    new_m=ids_from('/movie/now_playing',4); new_t=ids_from('/tv/on_the_air',4)+ids_from('/tv/airing_today',2)
    add('movie',ids_from('/movie/upcoming',3),45); add('movie',ids_from('/movie/popular',35),30); add('movie',ids_from('/movie/top_rated',45),20); add('movie',new_m,40)
    add('tv',ids_from('/tv/popular',30),30); add('tv',ids_from('/tv/top_rated',35),20); add('tv',new_t,40)
    trend=[]
    for r in pmap(lambda pg:get('/trending/all/week',page=pg,language='en-US'),range(1,6)):
        for x in (r or {}).get('results',[]):
            if x.get('media_type') in('movie','tv') and not x.get('adult') and x.get('poster_path'): trend.append((x['media_type'],x['id']))
    for k,i in trend: sel[k][i]=sel[k].get(i,0)+35
    # discover: spread over years, most-voted first, to reach large targets
    yrs=range(1960,datetime.date.today().year+2)
    for kind,yp,vc in (('movie','primary_release_year',int(os.environ.get('MOVIE_MIN_VOTES','60'))),('tv','first_air_date_year',int(os.environ.get('TV_MIN_VOTES','25')))):
        jobs=[(y,pg) for y in yrs for pg in range(1,DISC_PAGES+1)]
        def dj(j):
            y,pg=j
            return get('/discover/'+kind,page=pg,language='en-US',sort_by='vote_count.desc',include_adult='false',**{yp:y,'vote_count.gte':vc})
        for r in pmap(dj,jobs):
            for n,x in enumerate((r or {}).get('results',[])):
                if x.get('adult') or not x.get('poster_path'): continue
                sel[kind][x['id']]=sel[kind].get(x['id'],0)+5+(20-n)/100
    # Arabic, Gulf, Maghreb and Turkish picks, so the site is not only Hollywood
    AR_CC=['EG','SA','AE','KW','QA','BH','OM','DZ','MA','TN','LY','LB','SY','JO','IQ','PS','SD','YE']
    big={'EG','SA','AE','DZ','MA','TN','LB','SY'}
    flat=[]
    for kind in ('movie','tv'):
        flat+=[(kind,dict(with_original_language='ar'),pg) for pg in range(1,int(os.environ.get('AR_PAGES','20'))+1)]
        flat+=[(kind,dict(with_original_language='tr'),pg) for pg in range(1,11)]
        for cc in AR_CC: flat+=[(kind,dict(with_origin_country=cc),pg) for pg in range(1,13 if cc in big else 6)]
    def aj(j):
        k,p,pg=j
        return get('/discover/'+k,page=pg,language='en-US',sort_by='popularity.desc',include_adult='false',**dict({'vote_count.gte':3},**p))
    for (k,p,pg),r in zip(flat,pmap(aj,flat)):
        for n,x in enumerate((r or {}).get('results',[])):
            if x.get('adult') or not x.get('poster_path'): continue
            sel[k][x['id']]=sel[k].get(x['id'],0)+28+(20-n)/100
    ranked=sorted([(s,k,i) for k in sel for i,s in sel[k].items()],reverse=True)[:TARGET]
    return ranked,set(new_m),set(new_t),trend

def fetch_title(t):
    s,kind,i=t
    ap='videos,credits,recommendations,watch/providers,images' if kind=='movie' else 'videos,aggregate_credits,recommendations,watch/providers,images'
    en=get(f'/{kind}/{i}',language='en-US',append_to_response=ap,include_video_language='en,null',include_image_language='en,null')
    if not en: return None
    ar=get(f'/{kind}/{i}',language='ar') or {}
    try:  # keep memory small at 20k titles: drop everything the build never reads
        ar={k:ar.get(k) for k in ('title','name','overview')}
        c=en.get('credits')
        if c: en['credits']={'cast':(c.get('cast') or [])[:20],'crew':[x for x in (c.get('crew') or []) if x.get('job')=='Director'][:3]}
        c=en.get('aggregate_credits')
        if c: en['aggregate_credits']={'cast':[dict(x,roles=(x.get('roles') or [])[:1]) for x in (c.get('cast') or [])[:20]]}
        c=en.get('recommendations')
        if c: en['recommendations']={'results':[{'id':x['id']} for x in (c.get('results') or [])]}
        c=en.get('videos')
        if c: en['videos']={'results':[v for v in (c.get('results') or []) if v.get('site')=='YouTube' and v.get('type')=='Trailer'][:6]}
        for k in ('production_companies','production_countries','spoken_languages','networks','seasons','belongs_to_collection','last_episode_to_air','next_episode_to_air','episode_run_time_x','images'):
            if k=='images':
                bd=[b for b in ((en.get('images') or {}).get('backdrops') or []) if b.get('file_path') and b.get('file_path')!=en.get('backdrop_path')]
                bd.sort(key=lambda b:(b.get('iso_639_1') is not None,-(b.get('vote_average') or 0)))
                en['imgs']=[b['file_path'] for b in bd][:7]
            if k=='production_companies': en['pco']=[[x.get('id'),(x.get('name') or '').strip(),x.get('logo_path') or ''] for x in (en.get(k) or [])[:4] if x.get('id') and (x.get('name') or '').strip()]
            if k=='production_countries': en['pcs']=[x.get('iso_3166_1') for x in (en.get('production_countries') or []) if x.get('iso_3166_1')]

            en.pop(k,None)
    except Exception: pass
    return dict(kind=kind,tid=i,en=en,ar=ar,score=s)

# ---------- helpers ----------
E=lambda s:html.escape(str(s if s is not None else ''),quote=True)
def slug(s):
    s=unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+','-',s).strip('-') or 'x'
num=lambda n:f'{int(n):,}'
def trunc(s,n=155):
    s=re.sub(r'\s+',' ',s or '').strip()
    return s if len(s)<=n else s[:n].rsplit(' ',1)[0].rstrip('،,. ')+'…'
IMG='https://image.tmdb.org/t/p/'
def yt(q): return 'https://www.youtube.com/results?search_query='+urllib.parse.quote(q+' official trailer')
rel=lambda d:'../'*d
TODAY=datetime.date.today()
TODAY_S=TODAY.isoformat()
TODAY_AR=f'{TODAY.day}/{TODAY.month}/{TODAY.year}'
gh=os.environ.get('GITHUB_REPOSITORY','')
SITE=os.environ.get('SITE_URL','').rstrip('/')
if not SITE and '/' in gh:
    o,r=gh.split('/',1); SITE=f'https://{o.lower()}.github.io'+('' if r.lower()==f'{o.lower()}.github.io' else '/'+r)

ICON192_B64='iVBORw0KGgoAAAANSUhEUgAAAMAAAADACAIAAADdvvtQAAACYElEQVR42u3dsU5TURjA8XuP9pJYQuLG4uQqKZtiFwcHRzcewLDJ6MojMMDiI7jyDFLjYqRhcHBy0kGNCYHh3gAuhjiQLtrbcz5+vxXCoaf/fufepE2rCgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABYmDrb/+x0surp+dtw/E1AuolWUq0bJZUdkHSKziipp3SL3cOkHg2Vd4RJJ8xxltRjFJUUkHqC7XBSj4YKvgujdCnky4LedjupR0O5B6SewA25BiLvgIyf2EPIBEJARA3I+RX+FDOB+Ce3e17v/KI6/twdHrXvpt1k2n7/dXHtr714fmfv1YpVelslx4CuJmfbXX741E2m3eFR+/64PTm9nMdyVpn9XMzpnR59TKD9N2c7r0+sktsqroEQEAJCQFDIbXxK1YP7g/Fo8HjU3Fu99WTrh1VyWCXrgJqmerQ2GK8341GzsdasLP/5KMiXr+dWWeAqxQS0vTnc3hxaJbdVXAMhIASEgEBACAgBISAQEAJCQAgIBISAEBACAgEhIAREBHP8qoOrz8a//dg+e/nzv/zNpw+XDnbvXvsjq8xeZU6fjTeBEBACQkAICAREtNt4clDebXxWX2+uHkcYroEQkFPM+WUCISBuSEBOscDnlwlECQEZQlHHT38TSEMh6+n1CNNQvHpcA1FUQIZQvH1OgR+bemIeYRqKtLf1Ah+tNwwFeFmmG/iY1RPnLkxDpe9hnckuOM4KffnVuW2Kksoa23W226Qkxz0AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAMNtvvGE3f0pkwawAAAAASUVORK5CYII='
ICON512_B64='iVBORw0KGgoAAAANSUhEUgAAAgAAAAIACAIAAAB7GkOtAAAGz0lEQVR42u3dvWoUXRjA8Ww2Z4mmiBCCqwgWEVFmLEQyWwS8gxTegZ2lrTcgFtZ2XoCduQOrLWYsjDgBNWX8yIeNwkqc2TV2EtOZ+LF75vfrXgQhj+c5/5lN9J2aAgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/puWEUyWQb9rCIyzuZVtQxAAXPcgCQKASx/EQABw6YMYCACufpABAXDvgxIogQC4+kEGEABXP8gAAuDqBxlAAFz9IAMIgKsfZIDjmzYCtz/YKW8AOKbgVcAbAG5/sGUCgHMJdi1KPgJyHGFS+TjIG4DbH2wfAuD8gR1EAJw8sIkIgDMH9hEBcNrAViIAzhnYTQHACQMbKgA4W2BPBQCnCmyrAOA8gZ0VACcJsLkC4AwB9lcAABAAjw+ALRYA5wawywLgxAA2WgAAEAAPC4C9FgCnBLDdAgCAAHhAAOy4AAAgAB4NAJsuAAAIgIcCwL4LAAAC4HEAsPUCAIAAeBAA7L4AAAgAAALgHRBwAwgAAAIg/oB7QAAAEAAAJtSMERzPx0/f87LKy7ooq/U3w/3q4OS/55MHZ1ZvzppJTDMxFmMRgHH0ux/8VfXBy81h/qp6vlHnZb21M3J6zMRY4hjLoN+dW9kWAH7xYW+Ul3WxURdl9eL18Ft9YCZmYizGIgDRPqSsvx0WZVWUdV7W73Y9u5mJsRiLAMTr/e6o2KiLss7Lav2NhxQzMRZjEYCoHf4GwOVbe87BEWZiLE0bSzO/DeDHQAEaSgAABAAAAQBAAAAQgFj4R0ABN4M3AABvAAAIAAACAIAAACAAAETAvwZ6TAvz01kasiT00s7WzujO/c9mYibGYiwCEOmk2lPJUuilIUtClnaWLrR//tLTZ/tmYibGYiwCEJWzC9NZ0smSsJyEG1fD6dmWmZiJsRiLAMSpE1rXLs300rCcdHppuHiubSZmYizGIgDROr/YzpLQS8NyEq5fCbMdDylmYizGIgDNsLm2aAhmYizG0kB+DBRAAAAQAAAEAAABAEAAABAAAAQAAAEAQAAAEAAABAAAAQBAAAAQAAAEAAABAEAAABAAAAQAAAEAQAAAEAAABABAAAAQAAAEAAABAEAAABAAAAQAAAEAQAAAEAAABAAAAQBAAAAQAAAEAAABAEAAABAAAAQAAAEAQAAAEAAABABAAIwAQAAAEAAABAAAAQBAAAAQAAAEAICJ0Wrg1zzodw//5+O1r3cffonjS3t0b/726qmT/z5mYizNHIs3AAAEAAABAEAAABAAAAQAAAEAQAAAEAAABAAAAQBAAP6ZuZVtf/AA3gAABAAAAQBAAAAQAAAi0mrsV37k/wsGNFkzfzjQGwBAQwkAgAAAIABN4O8DAw2/DbwBAHgDAEAAABCAmPk2ANDke8AbAIAAiD/gBhAAAAQAAAHwDgjYfQEAQAA8CAC2XgAAEACPA4B9FwAABMBDAWDTBQAAAfBoANhxAQBAADwgALZbAJwSwF4LAAAC4GEBsNEC4MQAdlkAnBvAFgsAAALg8QHsLwLgDIHNRQCcJLCzAoDzBLZVAHCqwJ4KAM4W2FABwAkDuykAOGdgKwXAaQPsowA4c4BNFAAnD7CDAuD8AbZvbLWM4E8Z9LuGAK5+bwBOJGDXBMC5BGzZWPIR0F/h4yBw9XsDcFIBO+UNwKsA4OoXABkAXP0CIAOAq18AZABc/a5+AZABcPUjAEoA7n0EQAbA1Y8AiAG49BEAMQCXPgIgCeC6BwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAmAQ/AFYEsCqfSzhuAAAAAElFTkSuQmCC'
PLAYJS=r'''(function(){
var EN=document.documentElement.lang==='en',T=function(a,e){return EN?e:a};
var sc=document.currentScript,root=sc?sc.src.replace(/play\.js.*$/,''):'';
function get(k,d){try{var v=JSON.parse(localStorage.getItem('f1111_'+k));return v==null?d:v}catch(e){return d}}
function set(k,v){try{localStorage.setItem('f1111_'+k,JSON.stringify(v))}catch(e){}}
function esc(s){return String(s).replace(/[&<>"']/g,function(c){return '&#'+c.charCodeAt(0)+';'})}
var $=function(x){return document.getElementById(x)};
var S=get('p',{pts:0,views:{},battles:0,badges:{},streak:0,lastWin:'',gwins:0,lists:{},taste:0});
function today(){return new Date().toISOString().slice(0,10)}
function dayNum(){return Math.floor(Date.now()/864e5)}
var LV=[[0,'مبتدئ','Rookie'],[10,'متابع','Follower'],[30,'مشاهد','Viewer'],[80,'ناقد','Critic'],[180,'خبير','Expert'],[400,'أسطورة','Legend']];
function level(){var l=0;LV.forEach(function(x,i){if(S.pts>=x[0])l=i});return l}
var BD=[['v1','أول مشاهدة','First view',function(){return Object.keys(S.views).length>=1}],['v10','10 أعمال','10 titles viewed',function(){return Object.keys(S.views).length>=10}],['v50','50 عملا','50 titles viewed',function(){return Object.keys(S.views).length>=50}],
['b1','أول معركة','First battle',function(){return S.battles>=1}],['b10','محارب (10 معارك)','Fighter (10 battles)',function(){return S.battles>=10}],
['g1','أول تخمين صحيح','First correct guess',function(){return S.gwins>=1}],['s3','سلسلة 3 أيام','3-day streak',function(){return S.streak>=3}],['s7','سلسلة 7 أيام','7-day streak',function(){return S.streak>=7}],
['l1','صاحب قائمة','List maker',function(){return Object.keys(S.lists).length>=1}],['t1','ذوق مكتشف','Taste unlocked',function(){return S.taste>=1}],
['q1','أول إجابة صحيحة','First correct answer',function(){return (S.qc||0)>=1}],['q25','خبير الأسئلة (25)','Trivia expert (25)',function(){return (S.qc||0)>=25}],['q100','عبقري الأفلام (100)','Film genius (100)',function(){return (S.qc||0)>=100}],['qp','جولة كاملة','Perfect round',function(){return (S.qp||0)>=1}],['w10','10 مشاهدات','10 watched',function(){return (S.wcount||0)>=10}],['w50','50 مشاهدة','50 watched',function(){return (S.wcount||0)>=50}]];
function save(){set('p',S)}
function pts(n){S.pts+=n;BD.forEach(function(b){if(!S.badges[b[0]]&&b[3]()){S.badges[b[0]]=today();S.pts+=2}});save();chip()}
function chip(){var n=document.querySelector('.f-nav2');if(!n)return;var a=$('plc');if(!a){a=document.createElement('a');a.id='plc';a.href=root+'play.html';n.appendChild(a)}a.textContent='\u2B50 '+S.pts}
var C=window.FILM_CAT,G=window.FILM_GEN&&(EN?window.FILM_GENEN:window.FILM_GEN),GS=window.FILM_GENSLUG||[],I=window.FILM_IMG||'';
function nm(c){return EN?c[10]:c[1]}
function card(c){return '<a class="f-card" href="'+root+'t/'+c[0]+'.html"><div class="f-tile"><img src="'+I+c[6]+'" alt="'+esc(nm(c))+'" loading="lazy">'+(c[5]?'<span class="f-badge">\u2605 '+c[5].toFixed(1)+'</span>':'')+'</div><span class="f-card-name" dir="auto">'+esc(nm(c))+'</span><span class="f-card-meta">'+(c[4]?T('مسلسل','Series'):T('فيلم','Movie'))+' \u00b7 '+c[3]+'</span></a>'}
var BY={};if(C)C.forEach(function(c){BY[c[0]]=c});
function sec(t,body){return '<div class="sec"><div class="sh"><h2>'+t+'</h2></div>'+body+'</div>'}
function rnd(seed){var x=Math.sin(seed*9301+49297)*233280;return x-Math.floor(x)}

/* title page hook: views, points, add-to-list */
var m=location.pathname.match(/\/t\/([^\/]+)\.html$/);
if(m){var slug=m[1];if(!S.views[slug]){var gs=[].slice.call(document.querySelectorAll('.f-chips a[href*="genre/"]')).map(function(a){return a.getAttribute('href').replace(/^.*genre\//,'').replace('.html','')});var y=(slug.match(/-(\d{4})-(?:m|tv)\d+$/)||[])[1]||'0';S.views[slug]=[gs,+y];pts(1)}
var ac=document.querySelector('.f-actions');if(ac){var b=document.createElement('button');b.className='btn';b.type='button';b.textContent=T('+ أضف إلى قائمة','+ Add to list');var pn=document.createElement('div');pn.style.cssText='display:none;margin-top:8px';ac.appendChild(b);ac.parentNode.insertBefore(pn,ac.nextSibling);
b.onclick=function(){var ns=Object.keys(S.lists),h='<select id="alsel" style="font:inherit;padding:6px 10px;border-radius:999px;background:#121212;color:#fff;border:1px solid #444">';ns.forEach(function(n){h+='<option>'+esc(n)+'</option>'});h+='<option value="__new">'+T('قائمة جديدة...','New list...')+'</option></select>';pn.innerHTML=h;pn.style.display='block';$('alsel').onchange=function(){var v=this.value,nw=false;if(v==='__new'){v=(prompt(T('اسم القائمة','List name'))||'').trim().slice(0,40);if(!v){return}nw=true}
if(!S.lists[v])S.lists[v]=[];if(S.lists[v].indexOf(slug)<0&&S.lists[v].length<100){S.lists[v].push(slug);pts(nw?5:1)}save();pn.innerHTML='<span class="f-sub2">\u2713 '+T('أُضيف إلى','Added to')+' '+esc(v)+'</span>'};if(!ns.length){$('alsel').value='__new';$('alsel').onchange()}}}}
chip();
if(!C)C=[];

/* hub: me */
if($('pl-me')){var l=level(),nx=LV[l+1],h='<p style="font-size:20px"><b>\u2B50 '+S.pts+'</b> \u00b7 '+T('المستوى','Level')+': <b>'+LV[l][EN?2:1]+'</b>'+(nx?' \u00b7 '+T('التالي عند','next at')+' '+nx[0]:'')+'</p><div class="pills" style="border:0">';
BD.forEach(function(b){var on=!!S.badges[b[0]];h+='<a style="'+(on?'border-color:var(--gold);color:var(--gold)':'opacity:.45')+'">'+(on?'\uD83C\uDFC5 ':'\uD83D\uDD12 ')+b[EN?2:1]+'</a>'});
$('pl-me').innerHTML=sec(T('إنجازاتي','My achievements'),h+'</div><p class="ss">'+T('تُحفظ النقاط في هذا المتصفح. تتجمع من المشاهدة والمعارك والتخمين والقوائم.','Points are saved in this browser. You earn them from viewing, battles, guessing and lists.')+'</p>')}

/* battle */
if($('pl-battle')){var pool=C.filter(function(c){return c[5]>=6.8}).sort(function(a,b){return b[8]-a[8]}).slice(0,400),cur;
function pick(seed){var a=pool[Math.floor(rnd(seed)*pool.length)],b,t=0;do{b=pool[Math.floor(rnd(seed+7+t*13)*pool.length)];t++}while((b===a||b[4]!==a[4])&&t<60);return [a,b]}
function bid(p){var s=[p[0][0],p[1][0]].sort();return s.join('|')}
function sb(){return window.FILM_SB}
function cid(){var c=get('cid',null);if(!c){c=(Math.random().toString(36)+Date.now().toString(36)).slice(2,30);set('cid',c)}return c}
function rpc(fn,body){var s=sb();return fetch(s.url+'/rest/v1/rpc/'+fn,{method:'POST',headers:{'apikey':s.key,'Authorization':'Bearer '+s.key,'Content-Type':'application/json'},body:JSON.stringify(body)}).then(function(r){if(!r.ok)throw 0;return r.json()})}
function showB(p,choice,counts){var o=$('bt-res');var sorted=[p[0][0],p[1][0]].sort(),ch=sorted[0]===choice?'a':'b';
if(counts){var t=(counts.a+counts.b)||1,pa=Math.round(100*counts.a/t),pb=100-pa,mine=sorted[0]===p[0][0];var A=mine?pa:pb,B=mine?pb:pa;var rw=function(n,v,c){return '<div style="margin:12px 0"><div style="display:flex;justify-content:space-between;align-items:baseline;gap:10px"><span dir="auto" style="font-size:18px;font-weight:700">'+esc(n)+'</span><span style="font-size:34px;font-weight:800;color:'+c+';line-height:1">'+v+'%</span></div><div style="height:26px;border-radius:13px;background:#222;overflow:hidden;margin-top:6px" role="img" aria-label="'+v+'%"><div style="width:'+Math.max(v,2)+'%;height:100%;border-radius:13px;background:'+c+'"></div></div></div>'};var ca=A>=B?'#f5c518':'#3ea6ff',cb=B>A?'#f5c518':'#3ea6ff';if(A==B){ca='#f5c518';cb='#3ea6ff'}o.innerHTML='<div style="padding:14px;border:1px solid #333;border-radius:16px;background:#111">'+rw(nm(p[0]),A,ca)+rw(nm(p[1]),B,cb)+'<p style="font-size:16px;margin:8px 0 0;color:#ccc">'+t+' '+T('صوت','votes')+'</p></div>'}
else o.innerHTML='<p class="f-sub2">'+T('تم تسجيل صوتك. النسب العامة تظهر عند تفعيل خدمة الحسابات.','Your vote is saved. Public percentages appear once the accounts service is enabled.')+'</p>'}
function render(p){cur=p;var id=bid(p),voted=get('bv',{})[id];$('pl-battle').innerHTML=sec(T('معركة الأفلام','Movie battle'),'<p class="ss">'+T('اختر الأفضل عندك','Pick your favourite')+'</p><div style="display:flex;gap:12px">'+[0,1].map(function(i){var c=p[i];return '<div style="flex:1;text-align:center"><a href="javascript:void(0)" data-i="'+i+'" class="btv">'+'<div class="f-tile" style="'+(voted===c[0]?'border-color:var(--gold)':'')+'"><img src="'+I+c[6]+'" alt="'+esc(nm(c))+'"></div></a><b dir="auto" style="display:block;margin-top:6px">'+esc(nm(c))+'</b><small class="f-card-meta">'+c[3]+' \u00b7 \u2605 '+c[5].toFixed(1)+'</small></div>'}).join('')+'</div><div id="bt-res" style="margin-top:12px"></div><p><button class="btn" id="bt-next" type="button">'+T('معركة أخرى','Another battle')+'</button></p>');
document.querySelectorAll('.btv').forEach(function(a){a.onclick=function(){vote(+a.dataset.i)}});$('bt-next').onclick=function(){render(pick(Math.random()*1e6))};
if(voted){reveal(p,voted)}}
function reveal(p,voted){var id=bid(p),sorted=id.split('|'),ch=sorted[0]===voted?'a':'b';if(sb()){rpc('battle_counts',{p_bid:id}).then(function(r){showB(p,voted,r)}).catch(function(){showB(p,voted,null)})}else showB(p,voted,null)}
function vote(i){var p=cur,id=bid(p),v=get('bv',{});if(v[id]){return}v[id]=p[i][0];set('bv',v);S.battles++;pts(3);var sorted=id.split('|'),ch=sorted[0]===p[i][0]?'a':'b';
if(sb()){rpc('battle_vote',{p_bid:id,p_choice:ch,p_cid:cid()}).then(function(r){render(p);showB(p,p[i][0],r)}).catch(function(){render(p);showB(p,p[i][0],null)})}else{render(p);showB(p,p[i][0],null)}}
render(pick(dayNum()))}

/* daily guess */
if($('pl-guess')){var gp=C.filter(function(c){return c[5]>=6.5}).sort(function(a,b){return b[8]-a[8]}).slice(0,1200),ans=gp[Math.floor(rnd(dayNum())*gp.length)],st=get('g',{d:'',t:[],done:0,won:0});if(st.d!==today()){st={d:today(),t:[],done:0,won:0}}
var BL=[4.5,3.5,2.5,1.5,0.7,0];function norm(s){return String(s).toLowerCase().replace(/[^a-z0-9\u0600-\u06ff]+/g,'')}
function drawG(){var n=st.t.length,bl=st.done?0:BL[Math.min(n,5)];var h='<p class="ss">'+T('خمن الفيلم أو المسلسل من البوستر المشوش. 6 محاولات.','Guess the title from the blurred poster. 6 tries.')+' \uD83D\uDD25 '+T('سلسلتك','streak')+': '+S.streak+'</p><div style="max-width:240px;margin:0 auto" class="f-tile"><img src="'+I+ans[6]+'" alt="" style="filter:blur('+bl+'px);transform:scale(1.1)"></div>';
h+='<ol style="margin:12px 0">'+st.t.map(function(x){return '<li>'+esc(x)+'</li>'}).join('')+'</ol>';
if(st.done){h+=st.won?'<p style="color:var(--gold);font-size:20px">\u2705 '+T('صح!','Correct!')+' <b dir="auto">'+esc(nm(ans))+'</b></p>':'<p>\u274C '+T('الإجابة','Answer')+': <b dir="auto">'+esc(nm(ans))+'</b></p>';h+='<p><button class="btn" id="g-share" type="button">'+T('نسخ النتيجة','Copy result')+'</button> <a class="btn" href="'+root+'t/'+ans[0]+'.html">'+T('صفحة العمل','Open title')+'</a></p><p class="f-sub2">'+T('لعبة جديدة غدا','New game tomorrow')+'</p>'}
else h+='<input id="g-in" type="search" autocomplete="off" placeholder="'+T('اكتب اسم العمل','Type a title')+'" style="width:100%;padding:11px 16px;font:inherit;border:1px solid #444;border-radius:999px;background:#121212;color:#fff"><div id="g-sug"></div>';
$('pl-guess').innerHTML=sec(T('لعبة اليوم','Daily guess'),h);
if(!st.done){var inp=$('g-in');inp.oninput=function(){var q=norm(inp.value),o=[];if(q.length>=2)for(var i=0;i<C.length&&o.length<6;i++){if(norm(C[i][1]).indexOf(q)>=0||norm(C[i][10]).indexOf(q)>=0)o.push(C[i])}$('g-sug').innerHTML=o.map(function(c,i){return '<div class="lr" style="cursor:pointer" data-i="'+i+'"><div><a class="t" dir="auto">'+esc(nm(c))+'</a><small>'+c[3]+'</small></div></div>'}).join('');document.querySelectorAll('#g-sug .lr').forEach(function(d,i){d.onclick=function(){guess(o[i])}})}}
else{$('g-share').onclick=function(){var tx='Film 1111 \uD83C\uDFAC '+today()+' '+(st.won?st.t.length+'/6':'X/6')+' \uD83D\uDD25'+S.streak+' '+location.origin+location.pathname;try{navigator.clipboard.writeText(tx);this.textContent='\u2713'}catch(e){prompt('',tx)}}}}
function guess(c){var ok=c[0]===ans[0]||norm(c[1])===norm(ans[1]);st.t.push(nm(c));if(ok){st.done=1;st.won=1;var y=new Date(Date.now()-864e5).toISOString().slice(0,10);S.streak=(S.lastWin===y)?S.streak+1:(S.lastWin===today()?S.streak:1);S.lastWin=today();S.gwins++;pts(10+Math.min(S.streak,7))}else if(st.t.length>=6){st.done=1;S.streak=0;save()}set('g',st);drawG()}
drawG()}

/* taste */
if($('pl-taste')){var vs=Object.keys(S.views),n=vs.length;
if(n<10){$('pl-taste').innerHTML=sec(T('ذوقك السينمائي','Your movie taste'),'<p>'+T('افتح 10 أعمال لنكتشف ذوقك','Open 10 titles and we will find your taste')+': <b>'+n+'/10</b></p><div style="height:8px;background:#222;border-radius:4px"><div style="height:8px;width:'+n*10+'%;background:var(--gold);border-radius:4px"></div></div>')}
else{var gc={},dc={};vs.forEach(function(s){(S.views[s][0]||[]).forEach(function(g){gc[g]=(gc[g]||0)+1});var d=Math.floor(S.views[s][1]/10)*10;if(d)dc[d]=(dc[d]||0)+1});
var tg=Object.keys(gc).sort(function(a,b){return gc[b]-gc[a]}).slice(0,3),td=Object.keys(dc).sort(function(a,b){return dc[b]-dc[a]})[0];
if(!S.taste){S.taste=1;pts(10)}
function gname(sl){var i=GS.indexOf(sl);return i>=0?G[i]:sl}
var h='<p>'+T('أنواعك المفضلة','Your favourite genres')+':</p>'+tg.map(function(g){return '<div style="margin:6px 0">'+esc(gname(g))+' <small>('+gc[g]+')</small><div style="height:8px;background:#222;border-radius:4px"><div style="height:8px;width:'+Math.round(100*gc[g]/n)+'%;background:var(--gold);border-radius:4px"></div></div></div>'}).join('')+(td?'<p>'+T('عقدك المفضل','Favourite decade')+': <b>'+td+'s</b></p>':'');
var gi=tg.map(function(g){return GS.indexOf(g)}),rec=C.filter(function(c){return !S.views[c[0]]&&c[5]>=7&&c[7].some(function(x){return gi.indexOf(x)>=0})}).map(function(c){var o=c[7].filter(function(x){return gi.indexOf(x)>=0}).length;return [o*10+c[5]+c[8]/200,c]}).sort(function(a,b){return b[0]-a[0]}).slice(0,12).map(function(x){return x[1]});
h+='<h3 style="margin-top:16px">'+T('مقترح لك','Recommended for you')+'</h3><div class="f-row">'+rec.map(card).join('')+'</div>';$('pl-taste').innerHTML=sec(T('ذوقك السينمائي','Your movie taste'),h)}}

/* lists */
if($('pl-lists')){var hs=location.hash.match(/^#s=([^~]*)~(.*)$/);
function listHTML(name,slugs,own){var cs=slugs.map(function(s){return BY[s]}).filter(Boolean);var h='<div class="f-grid">'+cs.map(card).join('')+'</div>';
if(own){var u=location.origin+location.pathname+'#s='+encodeURIComponent(name)+'~'+slugs.join(',');h+='<p><button class="btn" data-share="'+esc(name)+'" type="button">'+T('نسخ رابط المشاركة','Copy share link')+'</button> <button class="btn" data-del="'+esc(name)+'" type="button">'+T('حذف','Delete')+'</button></p>'}return h}
function drawL(){var h='';if(hs){var nme=decodeURIComponent(hs[1]).slice(0,60),sl=hs[2].split(',').filter(function(s){return /^[a-z0-9-]+$/.test(s)}).slice(0,100);h+=sec(esc(nme)+' <small>('+T('قائمة مشتركة','shared list')+')</small>',listHTML(nme,sl,false)+'<p><button class="btn primary" id="l-save" type="button">'+T('احفظها في قوائمي','Save to my lists')+'</button></p>')}
var ns=Object.keys(S.lists);ns.forEach(function(n){h+=sec(esc(n),listHTML(n,S.lists[n],true))});
h+='<p><button class="btn" id="l-new" type="button">'+T('+ قائمة جديدة','+ New list')+'</button></p>'+(ns.length?'':'<p class="ss">'+T('أضف أعمالا من أي صفحة فيلم بزر "أضف إلى قائمة".','Add titles from any title page with the "Add to list" button.')+'</p>');
$('pl-lists').innerHTML=h;var sv=$('l-save');if(sv)sv.onclick=function(){var n=nme;S.lists[n]=sl;pts(5);location.hash='';drawL()};
$('l-new').onclick=function(){var n=(prompt(T('اسم القائمة','List name'))||'').trim().slice(0,40);if(n&&!S.lists[n]){S.lists[n]=[];pts(5);drawL()}};
document.querySelectorAll('[data-share]').forEach(function(b){b.onclick=function(){var n=b.dataset.share,u=location.origin+location.pathname+'#s='+encodeURIComponent(n)+'~'+S.lists[n].join(',');try{navigator.clipboard.writeText(u);b.textContent='\u2713'}catch(e){prompt('',u)}}});
document.querySelectorAll('[data-del]').forEach(function(b){b.onclick=function(){if(confirm(T('حذف القائمة؟','Delete this list?'))){delete S.lists[b.dataset.del];save();drawL()}}})}
drawL();window.addEventListener('hashchange',function(){hs=location.hash.match(/^#s=([^~]*)~(.*)$/);drawL()})}

/* quiz */
if($('pl-quiz')){
var QD=null,R=null,NQ=8;
function shuf(a){a=a.slice();for(var i=a.length-1;i>0;i--){var j=Math.floor(Math.random()*(i+1)),t=a[i];a[i]=a[j];a[j]=t}return a}
function pickN(a,n,bad){var o=[],s=shuf(a);for(var i=0;i<s.length&&o.length<n;i++){if(bad(s[i])||o.indexOf(s[i])>=0)continue;o.push(s[i])}return o}
function rp(f){var a=QD.filter(f);return a.length?a[Math.floor(Math.random()*a.length)]:null}
function tn(e){var c=BY[e.s];return c?nm(c):e.t}
function kw(e){return e.k?T('المسلسل','the series'):T('الفيلم','the film')}
function mk(q,ok,bad,x){if(bad.length<(x&&x.two?1:3))return null;var o=shuf([ok].concat(bad)),r={q:q,o:o,a:o.indexOf(ok)};if(x)for(var k in x)r[k]=x[k];return r}
function hasN(e,n){return e.c.indexOf(n)>=0}
var QT=[
function(){var E=rp(function(e){return e.d});if(!E)return;return mk(E.k?T('من أنشأ '+'"'+tn(E)+'"؟','Who created "'+tn(E)+'"?'):T('من أخرج فيلم "'+tn(E)+'"؟','Who directed "'+tn(E)+'"?'),E.d,pickN(QD.map(function(x){return x.d}).filter(Boolean),3,function(n){return n===E.d}))},
function(){var E=rp(function(e){return e.c.length>1});if(!E)return;var a=E.c[Math.floor(Math.random()*Math.min(3,E.c.length))];return mk(T('أي ممثل من هؤلاء شارك في "'+tn(E)+'"؟','Which of these actors appears in "'+tn(E)+'"?'),a,pickN(QD.reduce(function(r,x){return r.concat(x.c)},[]),3,function(n){return hasN(E,n)}))},
function(){var E=rp(function(e){return e.c.length>1}),a;if(!E)return;a=E.c[0];return mk(T('"'+a+'" شارك في أي عمل من هذه؟','"'+a+'" appeared in which of these?'),tn(E),pickN(QD.filter(function(x){return !hasN(x,a)}),3,function(){return 0}).map(tn),{})},
function(){var E=rp(function(e){return e.y});if(!E)return;var ys=[E.y],d=[-1,1,-2,2,-3,3,-4,4,-6,6,-8,8];shuf(d).forEach(function(x){if(ys.length<4&&E.y+x<=new Date().getFullYear())ys.push(E.y+x)});ys.sort();return {q:T('في أي سنة صدر '+kw(E)+' "'+tn(E)+'"؟','In which year did "'+tn(E)+'" come out?'),o:ys.map(String),a:ys.indexOf(E.y)}},
function(){var E=rp(function(e){return e.g});if(!E)return;return mk(T('من أي عمل هذا الشعار؟ (بالإنجليزية)','Which title has this tagline?'),tn(E),pickN(QD,3,function(x){return x===E}).map(tn),{quote:E.g,en:1})},
function(){var E=rp(function(e){return EN?e.e:(e.a||e.e)});if(!E)return;return mk(T('أي عمل يصفه هذا الوصف؟','Which title is described here?'),tn(E),pickN(QD,3,function(x){return x===E}).map(tn),{quote:EN?E.e:(E.a||E.e),plot:1})},
function(){var A=rp(function(e){return e.r>0}),B;if(!A)return;B=pickN(QD.filter(function(x){return x.r>0&&Math.abs(x.r-A.r)>=0.6}),1,function(){return 0})[0];if(!B)return;var w=A.r>B.r?A:B;return {q:T('أيهما أعلى تقييما على TMDB؟','Which has the higher TMDB rating?'),o:[tn(A),tn(B)],a:w===A?0:1}},
function(){if(!G)return;var E=rp(function(e){var c=BY[e.s];return c&&c[7].length});if(!E)return;var gi=BY[E.s][7];return mk(T('إلى أي نوع ينتمي "'+tn(E)+'"؟','Which genre is "'+tn(E)+'"?'),G[gi[0]],pickN(G,3,function(n){return gi.some(function(i){return G[i]===n})}))}];
function newQ(used){for(var t=0;t<40;t++){var f=QT[Math.floor(Math.random()*QT.length)],q=null;try{q=f()}catch(e){}if(q&&!used[q.q]){used[q.q]=1;return q}}return null}
var qb=$('pl-quiz');function qcid(){var c=get('cid',null);if(!c){c=(Math.random().toString(36)+Date.now().toString(36)).slice(2,30);set('cid',c)}return c}
function qhead(){return '<p class="ss">'+T('أسئلة عن الأفلام والممثلين. +2 نقطة لكل إجابة صحيحة، و +5 للجولة الكاملة.','Questions about films and actors. +2 points per correct answer, +5 for a perfect round.')+' \u2705 '+(S.qc||0)+' '+T('إجابة صحيحة','correct')+'</p>'}
function qStart(){qb.innerHTML=sec(T('تحدي الأسئلة','Trivia challenge'),qhead()+'<p><button class="btn primary" id="q-go" type="button">'+T('ابدأ جولة','Start a round')+'</button></p>');$('q-go').onclick=function(){if(QD)qRound();else{qb.innerHTML=sec(T('تحدي الأسئلة','Trivia challenge'),'<p class="ss">'+T('جاري التحميل...','Loading...')+'</p>');var s=document.createElement('script');s.src=root+'quiz.js';s.onload=function(){QD=window.FILM_QZ||[];qRound()};s.onerror=function(){qb.innerHTML=sec(T('تحدي الأسئلة','Trivia challenge'),'<p class="ss">'+T('تعذر التحميل، حاول لاحقا.','Could not load, try again later.')+'</p>')};document.head.appendChild(s)}}}
function qRound(){var used={},qs=[];for(var i=0;i<NQ;i++){var q=newQ(used);if(q)qs.push(q)}R={qs:qs,i:0,ok:0};qDraw()}
function qDraw(){var q=R.qs[R.i];if(!q){qEnd();return}
var h='<p class="ss">'+T('السؤال','Question')+' '+(R.i+1)+'/'+R.qs.length+' \u00b7 \u2705 '+R.ok+'</p><h3 dir="auto">'+esc(q.q)+'</h3>';
if(q.quote){if(q.plot&&!q.shown)h+='<p class="f-sub2">\u26A0\uFE0F '+T('تنبيه: هذا السؤال يصف جزءا من القصة وقد يحتوي حرقا خفيفا.','Spoiler warning: this question describes part of the plot.')+'</p><p><button class="btn" id="q-show" type="button">'+T('اعرض الوصف','Show the description')+'</button></p>';else h+='<blockquote dir="auto" style="border-inline-start:3px solid var(--gold,#f5c518);padding:6px 12px;margin:10px 0;color:#ddd">'+esc(q.quote)+'</blockquote>'+(q.en&&!EN?'<p class="f-sub2">'+T('الشعار بالإنجليزية كما في TMDB','The tagline is in English, as on TMDB')+'</p>':'')}
if(!(q.plot&&!q.shown)){h+='<div id="q-opts" style="display:grid;gap:8px">'+q.o.map(function(o,k){return '<button type="button" class="btn" data-k="'+k+'" dir="auto" style="text-align:start;padding:12px">'+esc(o)+'</button>'}).join('')+'</div><div id="q-fb"></div>'}
qb.innerHTML=sec(T('تحدي الأسئلة','Trivia challenge'),h);
var sh=$('q-show');if(sh)sh.onclick=function(){q.shown=1;qDraw()};
[].forEach.call(qb.querySelectorAll('#q-opts button'),function(b){b.onclick=function(){var k=+b.dataset.k,ok=k===q.a;[].forEach.call(qb.querySelectorAll('#q-opts button'),function(x){x.disabled=true;if(+x.dataset.k===q.a)x.style.cssText+=';border-color:#2ecc71;background:#12301c'});if(!ok)b.style.cssText+=';border-color:#e74c3c;background:#341515';
if(ok){R.ok++;S.qc=(S.qc||0)+1;pts(2)}$('q-fb').innerHTML='<p><b>'+(ok?T('\u2713 صحيح! +2 نقطة','\u2713 Correct! +2 points'):T('\u2717 الإجابة الصحيحة: ','\u2717 Correct answer: ')+esc(q.o[q.a]))+'</b></p><p><button class="btn primary" id="q-nx" type="button">'+(R.i+1<R.qs.length?T('التالي','Next'):T('النتيجة','Result'))+'</button></p>';$('q-nx').onclick=function(){R.i++;qDraw()}}})}
function qEnd(){var n=R.qs.length,perfect=n>=NQ&&R.ok===n;if(perfect){S.qp=(S.qp||0)+1;pts(5)}else pts(0);S.qr=(S.qr||0)+1;save();
qb.innerHTML=sec(T('نتيجتك','Your result'),'<h3>'+R.ok+'/'+n+'</h3><p>'+(perfect?T('جولة كاملة! +5 نقاط إضافية','Perfect round! +5 bonus points'):R.ok>=n/2?T('أحسنت!','Well done!'):T('حاول مرة أخرى','Try again'))+'</p><p>\u2B50 '+S.pts+' '+T('نقطة','points')+'</p><p><button class="btn primary" id="q-again" type="button">'+T('جولة جديدة','New round')+'</button></p>');$('q-again').onclick=qRound;lb()}
qStart();
/* leaderboard (needs the accounts service config; scores are self-reported) */
function qrpc(fn,body){var s=sb();return fetch(s.url+'/rest/v1/rpc/'+fn,{method:'POST',headers:{'apikey':s.key,'Authorization':'Bearer '+s.key,'Content-Type':'application/json'},body:JSON.stringify(body||{})}).then(function(r){if(!r.ok)throw 0;return r.json()})}
function lb(){var box=$('pl-lb');if(!box||!sb())return;qrpc('top_scores').then(function(rows){
var nick=get('nick','');var h='<ol style="padding-inline-start:22px">'+(rows||[]).map(function(r){return '<li dir="auto">'+esc(r.nick)+' \u2014 <b>'+(+r.score||0)+'</b></li>'}).join('')+'</ol>'
+'<p><input id="lb-n" maxlength="20" placeholder="'+T('اسمك المستعار','Your nickname')+'" value="'+esc(nick)+'" style="padding:8px;border-radius:8px;border:1px solid #444;background:#111;color:#fff"> <button class="btn" id="lb-s" type="button">'+T('أرسل نقاطي','Submit my points')+'</button> <span id="lb-m" class="f-sub2"></span></p><p class="f-sub2">'+T('النقاط مسجلة ذاتيا ولا يمكن التحقق منها بشكل كامل.','Scores are self-reported and cannot be fully verified.')+'</p>';
box.innerHTML=sec(T('لوحة المتصدرين','Leaderboard'),h);$('lb-s').onclick=function(){var n=$('lb-n').value.trim();if(n.length<2){$('lb-m').textContent=T('اسم قصير جدا','Name too short');return}set('nick',n);qrpc('submit_score',{p_cid:qcid(),p_nick:n,p_score:S.pts}).then(function(){$('lb-m').textContent='\u2713';lb()}).catch(function(){$('lb-m').textContent=T('رفضت الخدمة الطلب (اسم غير مقبول أو محاولات كثيرة)','Rejected (name not allowed or too many tries)')})}}).catch(function(){})}
lb()}

/* stage 8: reminders, compare, title-page extras, comments */
(function(){var R=get('rem',{}),t=today(),due=[];Object.keys(R).forEach(function(k){if(R[k].d<=t&&!R[k].n)due.push(k)});
if(due.length){var b=document.createElement('div');b.style.cssText='position:fixed;bottom:12px;inset-inline:12px;background:#1c1810;border:1px solid #f5c518;color:#f5c518;padding:12px;border-radius:12px;z-index:90;font-size:14px';b.innerHTML='\uD83C\uDFAC '+T('صدر اليوم أو صدر حديثا: ','Out now: ')+due.map(function(k){return esc(R[k].t)}).join(', ')+' <button type="button" class="btn" style="margin-inline-start:8px">'+T('تم','OK')+'</button>';b.querySelector('button').onclick=function(){due.forEach(function(k){R[k].n=1});set('rem',R);b.remove()};document.body.appendChild(b)}})();
function icsDl(t,d){var x=d.replace(/-/g,''),n=new Date(Date.parse(d+'T00:00:00Z')+864e5).toISOString().slice(0,10).replace(/-/g,'');var s='BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Film 1111//EN\r\nBEGIN:VEVENT\r\nUID:'+x+'-'+Math.random().toString(36).slice(2)+'@film1111\r\nDTSTAMP:'+new Date().toISOString().replace(/[-:]/g,'').slice(0,15)+'Z\r\nDTSTART;VALUE=DATE:'+x+'\r\nDTEND;VALUE=DATE:'+n+'\r\nSUMMARY:'+t.replace(/[,;\\\r\n]/g,' ')+'\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n';var a=document.createElement('a');a.href=URL.createObjectURL(new Blob([s],{type:'text/calendar'}));a.download='film1111.ics';document.body.appendChild(a);a.click();a.remove()}
[].forEach.call(document.querySelectorAll('.rm-btn'),function(b){var R=get('rem',{}),k=b.dataset.id;function lab(){b.textContent=R[k]?T('\u2713 سنذكرك','\u2713 Reminder set'):T('\uD83D\uDD14 ذكرني','\uD83D\uDD14 Remind me')}lab();b.onclick=function(){R=get('rem',{});if(R[k])delete R[k];else R[k]={t:b.dataset.t,d:b.dataset.d};set('rem',R);lab()}});
[].forEach.call(document.querySelectorAll('.ics-btn'),function(b){b.onclick=function(){icsDl(b.dataset.t,b.dataset.d)}});
if(m&&slug){var ac2=document.querySelector('.f-actions');if(ac2){var cl=document.createElement('a');cl.className='btn';cl.href=root+'compare.html#a='+slug;cl.textContent=T('\u2696 قارن','\u2696 Compare');ac2.appendChild(cl)}}

/* compare */
if($('pl-compare')){var CS={a:null,b:null},CQ=null;
function cfind(q){q=q.trim().toLowerCase();if(q.length<2)return [];var o=[];for(var i=0;i<C.length&&o.length<6;i++){var c=C[i];if((c[1]+' '+c[10]).toLowerCase().indexOf(q)>=0)o.push(c)}return o}
function cbox(k){return '<div style="flex:1;min-width:0"><input id="c-'+k+'" type="search" autocomplete="off" placeholder="'+(k==='a'?T('الفيلم الأول','First title'):T('الفيلم الثاني','Second title'))+'" style="width:100%;padding:10px;border-radius:10px;border:1px solid #444;background:#111;color:#fff"><div id="r-'+k+'"></div></div>'}
function cval(c,k){var q=CQ&&CQ[c[0]];if(k==='dir')return q&&q.d||'\u2014';if(k==='cast')return q&&q.c.slice(0,3).join(', ')||'\u2014';return ''}
function crow(l,x,y,best){return '<tr><th style="text-align:start;color:#999;padding:8px 4px">'+l+'</th><td dir="auto" style="padding:8px 4px;'+(best===1?'color:#f5c518;font-weight:700':'')+'">'+x+'</td><td dir="auto" style="padding:8px 4px;'+(best===2?'color:#f5c518;font-weight:700':'')+'">'+y+'</td></tr>'}
function cdraw2(){var a=CS.a,b=CS.b,o=$('c-out');if(!a||!b){o.innerHTML='';return}
var gn=function(c){return c[7].map(function(i){return G&&G[i]}).filter(Boolean).join(', ')||'\u2014'};
var cmp=function(x,y,hi){return x===y?0:((hi?x>y:x<y)?1:2)};
var h='<div style="display:flex;gap:10px;margin:14px 0">'+[a,b].map(function(c){return '<a href="'+root+'t/'+c[0]+'.html" style="flex:1;text-align:center"><div class="f-tile"><img src="'+I+c[6]+'" alt="'+esc(nm(c))+'"></div><b dir="auto">'+esc(nm(c))+'</b></a>'}).join('')+'</div><table style="width:100%;border-collapse:collapse"><tbody>'
+crow('TMDB \u2605',a[5]?a[5].toFixed(1):'\u2014',b[5]?b[5].toFixed(1):'\u2014',cmp(a[5],b[5],1))
+crow(T('السنة','Year'),a[3],b[3],0)+crow(T('النوع','Type'),a[4]?T('مسلسل','Series'):T('فيلم','Movie'),b[4]?T('مسلسل','Series'):T('فيلم','Movie'),0)
+crow(T('المدة (دقيقة)','Runtime (min)'),a[9]||'\u2014',b[9]||'\u2014',0)+crow(T('الأنواع','Genres'),esc(gn(a)),esc(gn(b)),0)
+crow(T('الشعبية','Popularity'),a[8],b[8],cmp(a[8],b[8],1))
+(CQ&&(CQ[a[0]]||CQ[b[0]])?crow(T('الإخراج','Director'),esc(cval(a,'dir')),esc(cval(b,'dir')),0)+crow(T('أبطال','Cast'),esc(cval(a,'cast')),esc(cval(b,'cast')),0):'')+'</tbody></table>';
var w=a[5]&&b[5]&&a[5]!==b[5]?(a[5]>b[5]?a:b):null;h+='<p><b>'+(w?T('الأعلى تقييما: ','Higher rated: ')+esc(nm(w)):T('التقييمان متقاربان أو غير متوفرين','Ratings are equal or not available'))+'</b></p><p><button class="btn" id="c-sh" type="button">'+T('نسخ رابط المقارنة','Copy comparison link')+'</button></p>';o.innerHTML=h;
$('c-sh').onclick=function(){var u=location.origin+location.pathname+'#a='+a[0]+'&b='+b[0];try{navigator.clipboard.writeText(u);$('c-sh').textContent='\u2713'}catch(e){prompt('',u)}}}
function cset(k,c){CS[k]=c;$('c-'+k).value=nm(c);$('r-'+k).innerHTML='';location.hash='#a='+(CS.a?CS.a[0]:'')+'&b='+(CS.b?CS.b[0]:'');cdraw2()}
$('pl-compare').innerHTML='<div style="display:flex;gap:10px">'+cbox('a')+cbox('b')+'</div><div id="c-out"></div>';
['a','b'].forEach(function(k){$('c-'+k).oninput=function(){var r=cfind(this.value);$('r-'+k).innerHTML=r.map(function(c,i){return '<button type="button" class="btn" data-i="'+i+'" dir="auto" style="display:block;width:100%;text-align:start;margin-top:4px">'+esc(nm(c))+' <small>('+c[3]+')</small></button>'}).join('');[].forEach.call($('r-'+k).querySelectorAll('button'),function(b){b.onclick=function(){cset(k,r[+b.dataset.i])}})}});
var hm=location.hash.match(/a=([a-z0-9-]*)&?b?=?([a-z0-9-]*)/);if(hm){if(BY[hm[1]]){CS.a=BY[hm[1]];$('c-a').value=nm(CS.a)}if(hm[2]&&BY[hm[2]]){CS.b=BY[hm[2]];$('c-b').value=nm(CS.b)}}
var qs=document.createElement('script');qs.src=root+'quiz.js';qs.onload=function(){CQ={};(window.FILM_QZ||[]).forEach(function(e){CQ[e.s]=e});cdraw2()};document.head.appendChild(qs);cdraw2()}

/* stage 8b: watched / later, binge calculator, share card */
function wl0(){S.w=S.w||{};S.wl=S.wl||{};S.wp=S.wp||{}}
var TM=$('tm');
if(m&&slug&&TM){wl0();var K=TM.dataset,row=document.createElement('div');row.style.cssText='display:flex;flex-wrap:wrap;gap:8px;margin:12px 0';
function sCard(){var og=document.querySelector('meta[property="og:image"]'),url=location.href.split('#')[0],ttl=K.t+' ('+K.y+')'+(+K.r?' \u2605 '+K.r:'');
function fb(){var u='https://wa.me/?text='+encodeURIComponent(ttl+' '+url);if(navigator.share)navigator.share({title:K.t,text:ttl,url:url}).catch(function(){});else window.open(u,'_blank','noopener')}
if(!og){fb();return}var img=new Image();img.crossOrigin='anonymous';img.onerror=fb;img.onload=function(){try{var cv=document.createElement('canvas');cv.width=1080;cv.height=1350;var x=cv.getContext('2d');x.fillStyle='#000';x.fillRect(0,0,1080,1350);var w=620,h=Math.round(w*img.height/img.width);if(h>860){h=860;w=Math.round(h*img.width/img.height)}x.drawImage(img,(1080-w)/2,70,w,h);
x.textAlign='center';x.fillStyle='#fff';x.font='bold 56px sans-serif';var t=K.t;while(x.measureText(t).width>980&&t.length>3)t=t.slice(0,-2);if(t!==K.t)t+='\u2026';x.fillText(t,540,70+h+90);x.fillStyle='#f5c518';x.font='bold 46px sans-serif';x.fillText(K.y+(+K.r?'   \u2605 '+K.r:''),540,70+h+160);x.fillStyle='#f5c518';x.fillRect(380,1230,320,70);x.fillStyle='#000';x.font='bold 46px sans-serif';x.fillText('Film 1111',540,1280);x.fillStyle='#888';x.font='28px sans-serif';x.fillText(location.host+location.pathname.replace(/\/t\/.*/,'/'),540,1330);
cv.toBlob(function(b){if(!b){fb();return}var f=new File([b],'film1111.png',{type:'image/png'});if(navigator.canShare&&navigator.canShare({files:[f]}))navigator.share({files:[f],title:K.t,text:ttl+' '+url}).catch(function(){});else{var a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='film1111-'+slug+'.png';document.body.appendChild(a);a.click();a.remove()}},'image/png')}catch(e){fb()}};img.src=og.content}
function drawW(){row.innerHTML='<button type="button" class="btn'+(S.w[slug]?' primary':'')+'" id="w-b">'+(S.w[slug]?T('\u2713 شاهدته','\u2713 Watched'):T('شاهدته؟','Mark as watched'))+'</button><button type="button" class="btn" id="l-b">'+(S.wl[slug]?T('\u2713 للمشاهدة لاحقا','\u2713 Watch later'):T('\u23F0 شاهده لاحقا','\u23F0 Watch later'))+'</button><button type="button" class="btn" id="sh-b">'+T('\uD83D\uDCE4 بطاقة مشاركة','\uD83D\uDCE4 Share card')+'</button>';
$('w-b').onclick=function(){if(S.w[slug])delete S.w[slug];else{S.w[slug]=today();delete S.wl[slug];if(!S.wp[slug]){S.wp[slug]=1;S.wcount=(S.wcount||0)+1;pts(2)}}save();drawW()};
$('l-b').onclick=function(){if(S.wl[slug])delete S.wl[slug];else{S.wl[slug]=today();delete S.w[slug]}save();drawW()};$('sh-b').onclick=sCard}
var acx=document.querySelector('.f-actions');if(acx&&acx.parentNode)acx.parentNode.insertBefore(row,acx.nextSibling);drawW();
if(K.k==='s'&&+K.rt&&+K.ep){var tot=+K.rt*+K.ep,bx=document.createElement('div');bx.className='pinfo';bx.style.cssText='margin:12px 0;padding:12px;border:1px solid #2a2a2a;border-radius:12px;background:#111';
bx.innerHTML='<b>\u23F1 '+T('حاسبة المشاهدة المتواصلة','Binge calculator')+'</b><p>'+T('المدة الكاملة تقريبا','Total time about')+': <b>'+(tot/60).toFixed(1)+'</b> '+T('ساعة','hours')+' ('+K.ep+' '+T('حلقة','episodes')+' \u00d7 '+K.rt+' '+T('دقيقة','min')+')</p><p>'+T('كم ساعة تشاهد يوميا؟','Hours you watch per day?')+' <input id="bg-h" type="number" min="0.5" max="16" step="0.5" value="2" style="width:70px;padding:6px;border-radius:8px;border:1px solid #444;background:#000;color:#fff"></p><p id="bg-o"></p>';
(acx&&acx.parentNode?acx.parentNode:document.body).insertBefore(bx,row.nextSibling);
function bg(){var h=Math.max(0.5,+$('bg-h').value||2),d=Math.ceil(tot/60/h),e=new Date(Date.now()+d*864e5);$('bg-o').innerHTML=T('تنهيه في','You finish in')+' <b>'+d+'</b> '+T('يوم','days')+' ('+esc(e.toISOString().slice(0,10))+')'}$('bg-h').oninput=bg;bg()}}
if($('pl-wl')){wl0();var drawWS=function(){var ks=Object.keys(S.w),min=0,gc={};ks.forEach(function(k){var c=BY[k];if(!c)return;min+=(c[9]||0)*(c[4]?(c[11]||1):1);c[7].forEach(function(g){gc[g]=(gc[g]||0)+1})});var tg=Object.keys(gc).sort(function(a,b){return gc[b]-gc[a]})[0];
var cs=function(o){return Object.keys(o).map(function(k){return BY[k]}).filter(Boolean)};
$('pl-wl').innerHTML=sec(T('إحصائياتي','My stats'),'<p>'+T('شاهدت','Watched')+': <b>'+ks.length+'</b> \u00b7 '+T('الساعات','Hours')+': <b>'+Math.round(min/60)+'</b> ('+(min/1440).toFixed(1)+' '+T('يوم','days')+')'+(tg!=null&&G?' \u00b7 '+T('نوعك المفضل','Favourite genre')+': <b>'+esc(G[tg])+'</b>':'')+'</p>')
+sec(T('شاهدتها','Watched'),cs(S.w).length?'<div class="f-grid">'+cs(S.w).map(card).join('')+'</div>':'<p class="ss">'+T('اضغط "شاهدته" في صفحة أي عمل.','Tap "Mark as watched" on any title page.')+'</p>')
+sec(T('للمشاهدة لاحقا','Watch later'),cs(S.wl).length?'<div class="f-grid">'+cs(S.wl).map(card).join('')+'</div>':'<p class="ss">'+T('اضغط "شاهده لاحقا" في صفحة أي عمل.','Tap "Watch later" on any title page.')+'</p>')};drawWS()}

/* comments (needs the accounts service + supabase-comments.sql) */
if(window.FILM_SB&&/\/t\/[^\/]+\.html$/.test(location.pathname)){var cm0=location.pathname.match(/\/t\/([^\/]+)\.html$/)[1],cbx=null;
function cses(){try{var ref=window.FILM_SB.url.replace(/^https?:\/\//,'').split('.')[0],j=JSON.parse(localStorage.getItem('sb-'+ref+'-auth-token'));if(j&&j.access_token&&(!j.expires_at||j.expires_at>Date.now()/1000+5))return j}catch(e){}return null}
function crpc(fn,body){var s=window.FILM_SB,j=cses();return fetch(s.url+'/rest/v1/rpc/'+fn,{method:'POST',headers:{'apikey':s.key,'Authorization':'Bearer '+(j?j.access_token:s.key),'Content-Type':'application/json'},body:JSON.stringify(body||{})}).then(function(r){if(!r.ok)return r.text().then(function(t){throw t});return r.status===204?null:r.json()})}
function cdraw(list){var j=cses(),h='<div class="f-section-head"><h2>'+T('التعليقات','Comments')+'</h2><span>'+list.length+'</span></div>';
if(j)h+='<form id="cm-f"><textarea id="cm-t" maxlength="1000" rows="3" placeholder="'+T('اكتب تعليقك (من فضلك بدون حرق للأحداث)','Write your comment (please no spoilers)')+'" style="width:100%;padding:10px;border-radius:10px;border:1px solid #444;background:#111;color:#fff"></textarea><p><label><input type="checkbox" id="cm-sp"> '+T('يحتوي حرقا للأحداث','Contains spoilers')+'</label></p><p><button class="btn primary" type="submit">'+T('نشر','Post')+'</button> <span id="cm-m" class="f-sub2"></span></p></form>';
else h+='<p><button class="btn primary" id="cm-login" type="button">'+T('سجّل الدخول لتعلّق','Sign in to comment')+'</button></p>';
h+=list.map(function(c){return '<div style="border-top:1px solid #222;padding:10px 0"><b dir="auto">'+esc(c.nick)+'</b> <small class="f-sub2">'+esc(String(c.created_at||'').slice(0,10))+'</small>'+(/^\[\[S\]\]/.test(c.body)?'<button type="button" class="btn" data-spo="1">\u26A0\uFE0F '+T('تعليق يحتوي حرقا، اضغط للعرض','Spoiler comment, tap to show')+'</button><p dir="auto" hidden style="white-space:pre-wrap;margin:6px 0">'+esc(c.body.replace(/^\[\[S\]\]/,''))+'</p>':'<p dir="auto" style="white-space:pre-wrap;margin:6px 0">'+esc(c.body)+'</p>')+(c.mine?'<button class="btn" data-cdel="'+(+c.id)+'" type="button">'+T('حذف','Delete')+'</button>':(j?'<button class="btn" data-crep="'+(+c.id)+'" type="button">'+T('إبلاغ','Report')+'</button>':''))+'</div>'}).join('')+(list.length?'':'<p class="ss">'+T('كن أول من يعلّق.','Be the first to comment.')+'</p>')+'<p class="f-sub2">'+T('التعليقات تعبّر عن أصحابها. يمكنك الإبلاغ عن أي تعليق مسيء.','Comments are the opinions of their authors. You can report abusive comments.')+'</p>';
cbx.innerHTML=h;var lg=$('cm-login');if(lg)lg.onclick=function(){var b=document.querySelector('#acct-nav .ac-btn');if(b)b.click()};
var f=$('cm-f');if(f)f.onsubmit=function(e){e.preventDefault();var t=$('cm-t').value.trim(),spo=$('cm-sp')&&$('cm-sp').checked,u=(j.user&&j.user.user_metadata)||{},nick=String(u.full_name||u.name||T('عضو','Member')).slice(0,30);if(t.length<3){$('cm-m').textContent=T('التعليق قصير','Too short');return}if(spo)t='[[S]]'+t;
crpc('post_comment',{p_slug:cm0,p_body:t,p_nick:nick}).then(cload).catch(function(){$('cm-m').textContent=T('لم يُنشر: تأكد من تأكيد بريدك، وتجنب الروابط والألفاظ المسيئة، وانتظر قليلا بين التعليقات.','Not posted: confirm your email, avoid links and abusive words, and wait a little between comments.')})};
[].forEach.call(cbx.querySelectorAll('[data-spo]'),function(b){b.onclick=function(){b.nextSibling.hidden=false;b.remove()}});
[].forEach.call(cbx.querySelectorAll('[data-cdel]'),function(b){b.onclick=function(){if(confirm(T('حذف تعليقك؟','Delete your comment?')))crpc('delete_comment',{p_id:+b.dataset.cdel}).then(cload)}});
[].forEach.call(cbx.querySelectorAll('[data-crep]'),function(b){b.onclick=function(){crpc('report_comment',{p_id:+b.dataset.crep}).then(function(){b.textContent=T('تم الإبلاغ','Reported');b.disabled=true}).catch(function(){})}})}
function cload(){crpc('list_comments',{p_slug:cm0}).then(function(l){cdraw(l||[])}).catch(function(){})}
window.addEventListener('load',function(){var mn=document.querySelector('main');if(!mn)return;cbx=document.createElement('section');cbx.className='f-section';cbx.id='cm';mn.appendChild(cbx);cload()})}

/* stage 8: good/bad vote */
(function(){var S0=window.FILM_SB,pm=location.pathname.match(/\/t\/([^\/]+)\.html$/);if(!S0||!pm)return;var sg=pm[1],vid=get('vid',null);
if(!vid||!/^[0-9a-f-]{36}$/.test(vid)){vid=(window.crypto&&crypto.randomUUID)?crypto.randomUUID():'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g,function(c){var r=Math.random()*16|0;return (c=='x'?r:(r&3|8)).toString(16)});set('vid',vid)}
function vr(fn,b){return fetch(S0.url+'/rest/v1/rpc/'+fn,{method:'POST',headers:{'apikey':S0.key,'Authorization':'Bearer '+S0.key,'Content-Type':'application/json'},body:JSON.stringify(b)}).then(function(r){if(!r.ok)return r.text().then(function(t){throw t});return r.json()})}
var box=document.createElement('div');box.className='sec';box.id='vt';var ac=document.querySelector('.f-actions');if(!ac||!ac.parentNode)return;ac.parentNode.insertBefore(box,ac.nextSibling);
function draw(d,msg){var up=+d.up||0,dn=+d.down||0,t=up+dn,m=+d.mine||0,pc=t?Math.round(up*100/t):0;
box.innerHTML='<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><b>'+T('هل أعجبك؟','Did you like it?')+'</b><button type="button" class="btn'+(m==1?' primary':'')+'" data-v="1" aria-pressed="'+(m==1)+'">\uD83D\uDC4D '+T('جيد','Good')+'</button><button type="button" class="btn'+(m==-1?' primary':'')+'" data-v="-1" aria-pressed="'+(m==-1)+'">\uD83D\uDC4E '+T('سيء','Bad')+'</button></div>'
+(t?'<div style="margin-top:8px;height:8px;border-radius:4px;background:#5a2323;overflow:hidden" role="img" aria-label="'+pc+'%"><div style="width:'+pc+'%;height:100%;background:#f5c518"></div></div><p class="f-sub2" style="margin:6px 0 0">'+pc+'% '+T('أعجبهم','liked it')+' \u00B7 '+t+' '+T('صوت','votes')+'</p>':'<p class="f-sub2" style="margin:6px 0 0">'+T('كن أول من يصوّت.','Be the first to vote.')+'</p>')+(msg?'<p class="f-sub2" style="color:#f88">'+esc(msg)+'</p>':'');
[].forEach.call(box.querySelectorAll('[data-v]'),function(b){b.onclick=function(){var v=+b.dataset.v;b.disabled=true;vr('cast_vote',{p_slug:sg,p_voter:vid,p_v:m==v?0:v}).then(function(r){draw(r);if(m!=v&&v==1)try{pts(1)}catch(e){}}).catch(function(e){draw(d,/too many/.test(String(e))?T('محاولات كثيرة، حاول لاحقا.','Too many tries, try later.'):T('تعذر التصويت الآن.','Could not vote now.'))})}})}
vr('get_votes',{p_slug:sg,p_voter:vid}).then(function(d){draw(d)}).catch(function(){})})();

})();
'''
LANGJS=r'''(function(){
var UI=__UI__,CT=__CT__,GN=__GN__,EN=false;try{EN=localStorage.f1111lang==='en'}catch(e){}
var sc=document.currentScript,base=sc?sc.src.replace(/lang\.js.*$/,''):'';
var IMG='https://image.tmdb.org/t/p/w45';
function lang(){return EN?'en':'ar'}
function ready(f){if(document.readyState!=='loading')f();else document.addEventListener('DOMContentLoaded',f)}
function toggle(){var n=document.querySelector('.f-nav2');if(!n)return;var b=document.createElement('a');b.href='#';b.id='lgb';b.textContent=EN?'\u0639\u0631\u0628\u064a':'EN';b.style.cssText='border:1px solid #666;border-radius:999px;padding:2px 12px;align-self:center;line-height:1.5';b.onclick=function(e){e.preventDefault();try{localStorage.f1111lang=EN?'ar':'en'}catch(x){}location.reload()};n.appendChild(b)}
function keys(){var k=Object.keys(UI).concat(Object.keys(GN));k.sort(function(a,b){return b.length-a.length});return k}
function tr(s,K){var o=s,L=s.length>70;K.forEach(function(k){if(L&&k.length<9)return;if(o.indexOf(k)>=0)o=o.split(k).join(UI[k]||GN[k])});return o}
function translate(titles){var K=keys(),w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT,null),a=[],n;while(n=w.nextNode()){var p=n.parentNode.nodeName;if(p==='SCRIPT'||p==='STYLE'||p==='TEXTAREA'||(n.parentNode.closest&&n.parentNode.closest('.legal:not(.xl)')))continue;if(/[\u0600-\u06ff]/.test(n.nodeValue))a.push(n)}
a.forEach(function(n){var par=n.parentNode;var m=par.closest&&par.closest('a[href]');var o=tr(n.nodeValue,K);
if(/[\u0600-\u06ff]/.test(o)&&m&&titles){var h=m.getAttribute('href')||'',x=h.match(/t\/([^\/]+)\.html$/);if(x&&titles[x[1]]&&!m.children.length){o=titles[x[1]]}}
n.nodeValue=o});
document.querySelectorAll('[placeholder],[aria-label],[title],[alt]').forEach(function(e){['placeholder','aria-label','title','alt'].forEach(function(at){var v=e.getAttribute(at);if(v&&/[\u0600-\u06ff]/.test(v))e.setAttribute(at,tr(v,K))})});
var h=document.querySelector('h1[dir=auto]');if(h&&titles){var m=location.pathname.match(/t\/([^\/]+)\.html$/);if(m&&titles[m[1]])h.textContent=titles[m[1]]}
document.querySelectorAll('.syn[data-en]').forEach(function(p){if(p.dataset.en){p.textContent=p.dataset.en;p.lang='en';p.dir='ltr'}})}
function wp(){var d=document.getElementById('wpd');if(!d)return;var D=JSON.parse(d.textContent),b=document.getElementById('wpb'),sel=document.getElementById('wpc');if(!b||!sel)return;
CT.forEach(function(c){var o=document.createElement('option');o.value=c[0];o.textContent=EN?c[2]:c[1];sel.appendChild(o)});
var cur='DZ';try{cur=localStorage.f1111country||'DZ'}catch(e){};sel.value=cur;
var L=EN?{flatrate:'Subscription',rent:'Rent',buy:'Buy'}:{flatrate:'\u0627\u0634\u062a\u0631\u0627\u0643',rent:'\u0625\u064a\u062c\u0627\u0631',buy:'\u0634\u0631\u0627\u0621'};
function esc(s){return String(s).replace(/[&<>"']/g,function(c){return '&#'+c.charCodeAt(0)+';'})}
function show(){var c=sel.value,x=D[c],h='';try{localStorage.f1111country=c}catch(e){}
if(!x){h='<p class="syn">'+(EN?UI['\u0644\u0627 \u062a\u0648\u062c\u062f \u062e\u062f\u0645\u0627\u062a \u0645\u0633\u062c\u0644\u0629 \u0641\u064a \u0647\u0630\u0627 \u0627\u0644\u0628\u0644\u062f \u062d\u0627\u0644\u064a\u0627']:'\u0644\u0627 \u062a\u0648\u062c\u062f \u062e\u062f\u0645\u0627\u062a \u0645\u0633\u062c\u0644\u0629 \u0641\u064a \u0647\u0630\u0627 \u0627\u0644\u0628\u0644\u062f \u062d\u0627\u0644\u064a\u0627')+'</p>';var u=D.US;if(u&&c!=='US')h+='<p class="f-sub2"><a href="#" id="wpus" style="text-decoration:underline">'+(EN?'Show United States':'\u0639\u0631\u0636 \u0627\u0644\u0648\u0644\u0627\u064a\u0627\u062a \u0627\u0644\u0645\u062a\u062d\u062f\u0629')+'</a></p>'}
else{[['f','flatrate'],['r','rent'],['b','buy']].forEach(function(k){var a=x[k[0]];if(a&&a.length)h+='<p class="syn"><b>'+L[k[1]]+':</b> '+a.map(function(p){return(p[1]?'<img src="'+IMG+p[1]+'" alt="" width="24" height="24" style="vertical-align:middle;border-radius:4px"> ':'')+esc(p[0])}).join(' \u00b7 ')+'</p>'});
h+='<p class="f-sub2"><a href="'+esc(x.l)+'" target="_blank" rel="noopener" style="text-decoration:underline">'+(EN?'All options on TMDB':'\u0643\u0644 \u0627\u0644\u062e\u064a\u0627\u0631\u0627\u062a \u0639\u0644\u0649 TMDB')+'</a> \u00b7 '+(EN?'Data from JustWatch':'\u0627\u0644\u0628\u064a\u0627\u0646\u0627\u062a \u0645\u0646 JustWatch')+'</p>'}
b.innerHTML=h;var us=document.getElementById('wpus');if(us)us.onclick=function(e){e.preventDefault();sel.value='US';show()}}
sel.onchange=show;show()}
ready(function(){toggle();wp();if(EN){var s=document.createElement('script');s.src=base+'titles-en.js';s.onload=function(){translate(window.FILM_TEN||{})};s.onerror=function(){translate({})};document.head.appendChild(s)}})})();
'''
EXTRA_CSS='''
div.gal{display:flex;gap:10px;overflow-x:auto;scrollbar-width:none;padding-bottom:4px}.gal::-webkit-scrollbar{display:none}.gal a{flex:0 0 250px}.gal img{width:250px;height:141px;object-fit:cover;border-radius:10px;background:#222;display:block}
ul.castg{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.castg li a{display:flex;gap:10px;align-items:center;padding:8px;border:1px solid var(--hair);border-radius:12px;background:var(--panel);min-height:64px}
.castg img,.castg .ph{width:48px;height:48px;border-radius:50%;object-fit:cover;background:#222;flex:0 0 48px}
.castg b{display:block;font-size:14px;line-height:1.3}.castg small{display:block;color:#aaa;font-size:12px;line-height:1.3}
.prov{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:10px 0;font-size:14px;color:#ccc}.prov img{border-radius:7px;background:#222}
.cmpc{display:inline-flex;gap:8px;align-items:center}.cmpc img{background:#fff;border-radius:4px;padding:2px;max-width:70px;object-fit:contain}
.cmp-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}.cmp-i{display:flex;flex-direction:column;align-items:center;gap:8px;padding:12px;border:1px solid var(--hair);border-radius:12px;background:var(--panel);text-align:center}
.cmp-i img{background:#fff;border-radius:6px;padding:4px;height:44px;max-width:120px;object-fit:contain}.cmp-i .ph{height:44px}
:root{--bg:#000;--panel:#121212;--panel2:#1a1a1a;--hair:#2b2b2b;--gold:#f5c518;--gold2:#ffd84a}
body{background:#000}
.f-top{background:#000}
.f-logo-box{color:#000;background:var(--gold)}
.btn.primary{background:var(--gold);color:#000;border-color:var(--gold)}
.f-row{scrollbar-width:none}.f-row::-webkit-scrollbar{display:none}
.sec{margin:26px 0;padding-top:6px}
.sh{display:flex;align-items:center;gap:10px;margin:0 0 4px}.sh h2{margin:0;font-size:22px;padding-inline-start:10px;border-inline-start:4px solid var(--gold)}.sh a{color:#fff;font-size:22px}
.ss{color:#aaa;margin:0 0 12px;font-size:15px}
.ft{position:relative;border-radius:16px;overflow:hidden;background:#111;min-height:250px;display:block}
.ft .bg{position:absolute;inset:0;background-size:cover;background-position:center}
.ft .bg::after{content:"";position:absolute;inset:0;background:linear-gradient(0deg,#000 8%,#0000 70%)}
.ft .pl{position:absolute;top:50%;left:50%;transform:translate(-50%,-70%);width:66px;height:66px;border:3px solid #fff;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:28px;color:#fff;background:#0006}
.ft .tx{position:absolute;inset-inline:14px;bottom:12px}.ft .tx b{display:block;font-size:20px}.ft .tx span{color:#bbb}
.pills{display:flex;gap:10px;overflow-x:auto;padding:4px 0 10px;scrollbar-width:none;border-top:1px solid var(--hair);padding-top:14px}.pills::-webkit-scrollbar{display:none}
.pills a{flex:none;border:1px solid #555;border-radius:999px;padding:8px 16px;white-space:nowrap}.pills a:hover{border-color:var(--gold);color:var(--gold)}
.pc{position:relative;flex:0 0 150px}.pc .f-tile{border-radius:12px}
.pc .pbtn{position:absolute;top:0;inset-inline-start:0;width:34px;height:44px;background:#0009;color:#fff;display:flex;align-items:center;justify-content:center;font-size:24px;clip-path:polygon(0 0,100% 0,100% 100%,50% 82%,0 100%);z-index:2}
.pc .t{display:block;margin-top:8px;font-weight:600;line-height:1.4}.pc .w{color:#5aa9ff;font-size:14px}
.ppl{display:flex;gap:14px;overflow-x:auto;scrollbar-width:none}.ppl::-webkit-scrollbar{display:none}
.pp{flex:0 0 118px;text-align:center}.pp img,.pp .ph{width:118px;height:118px;border-radius:50%;object-fit:cover;background:#222;display:block}.pp b{display:block;margin-top:8px;font-size:15px;line-height:1.35}.pp small{color:#aaa}
.cs{flex:0 0 78%;max-width:320px}.cs .ft{min-height:0;aspect-ratio:16/10}.cs .d{color:var(--gold);font-weight:700;margin:8px 0 0;font-size:14px;letter-spacing:.04em}.cs b{display:block}
.lr{display:flex;align-items:center;gap:12px;padding:12px 0;border-bottom:1px solid #1d1d1d}.pc .f-badge{top:auto;bottom:8px}.lr>div{flex:1;text-align:start}.tabs{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 16px}.tabs a{border:1px solid #555;border-radius:999px;padding:7px 16px}.tabs a.on{background:var(--gold);color:#000;border-color:var(--gold)}
.tabs .btn.on{background:var(--gold);color:#000;border-color:var(--gold)}.lr .n{width:22px;text-align:center;font-size:18px}.lr .pb{width:34px;height:44px;background:#222;display:flex;align-items:center;justify-content:center;flex:none;clip-path:polygon(0 0,100% 0,100% 100%,50% 82%,0 100%)}
.lr img{width:46px;height:68px;object-fit:cover;border-radius:6px;flex:none}.lr a.t{color:#5aa9ff;font-size:17px;display:block}.lr small{color:#aaa}
.f-detail.bd{position:relative;overflow:hidden;background:#000}
html[lang=en] .ar-only{display:none!important}html:not([lang=en]) .en-only{display:none!important}.pinfo{margin:14px 0;padding:14px;border:1px solid #2a2a2a;border-radius:14px;background:#111}.pinfo dl{display:grid;grid-template-columns:auto 1fr;gap:6px 14px;margin:0 0 10px}.pinfo dt{color:#999}.pinfo dd{margin:0}.pinfo p{line-height:1.7;margin:8px 0}.pinfo ul{margin:6px 0;padding-inline-start:20px}.pinfo .src{font-size:12px;color:#888}
.f-detail.bd::before{content:"";position:absolute;inset:0;background:var(--bdi) center/cover;opacity:.3;filter:blur(2px)}
.f-detail.bd>*{position:relative}
.closing a{text-decoration:underline;color:var(--ink2)}.closing a:hover{color:var(--gold)}
.legal{max-width:780px;line-height:2}.legal h2{font-size:20px;margin:28px 0 6px;padding-inline-start:12px;border-inline-start:4px solid var(--gold)}.legal p,.legal li{color:#d8d6d0;margin:6px 0}.legal a{color:var(--gold);text-decoration:underline}
.lgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:16px}
.lcard{display:flex;flex-direction:column;gap:10px;padding:12px;border-radius:16px;background:linear-gradient(160deg,#20232f,#14151c);border:1px solid var(--hair);transition:.15s}
.lcard:hover{border-color:var(--gold);transform:translateY(-3px)}
.lcol{display:grid;grid-template-columns:repeat(4,1fr);gap:4px}.lcol img{width:100%;aspect-ratio:2/3;object-fit:cover;border-radius:6px;display:block;background:#222}
.lcard b{font-size:16px;line-height:1.4}.lcard small{color:var(--ink2)}
.cmt{margin:4px 0 0;font-size:13px;color:var(--gold2);border-inline-start:3px solid var(--gold);padding-inline-start:8px}
.lcell{display:flex;flex-direction:column}
.intro{color:var(--ink2);max-width:760px;margin:0 0 20px}
.filters{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:8px 0 18px}
.filters select{font:inherit;padding:8px 12px;border-radius:999px;border:1px solid var(--hair);background:var(--panel);color:var(--ink)}
.idx li[hidden]{display:none}.idx small{color:var(--gold2)}
.mybox{margin-top:24px;padding:14px 18px;border-radius:12px;border:1px solid var(--gold);background:#1c1810;color:var(--gold2)}
'''
GV=SBU=SBK=''
def read_settings():
    cfg={}
    p=os.path.join(HERE,'settings.txt')
    if os.path.exists(p):
        for ln in open(p,encoding='utf-8'):
            ln=ln.strip()
            if not ln or ln.startswith('#') or '=' not in ln: continue
            k,v=ln.split('=',1); cfg[k.strip().lower()]=v.strip()
    code=cfg.get('goatcounter','').lower()
    if code.startswith('http'): code=re.sub(r'^https?://','',code).split('.')[0]
    if code and not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,40}',code):
        print('NOTE: goatcounter value ignored (use only the code, letters/numbers/dashes):',code); code=''
    contact=cfg.get('contact','')
    if contact and not re.fullmatch(r'[^\s<>"\']+@[^\s<>"\']+\.[^\s<>"\']+',contact):
        print('NOTE: contact value ignored (not an email)'); contact=''
    gv=cfg.get('google_verification','')
    m=re.search(r'content\s*=\s*["\']([^"\']+)["\']',gv)
    if m: gv=m.group(1)
    gv=gv.strip().strip('"\'')
    if gv and not re.fullmatch(r'[A-Za-z0-9_-]{10,120}',gv):
        print('NOTE: google_verification value ignored (letters, numbers, - and _ only)'); gv=''
    global GV,SBU,SBK
    GV=gv
    u=cfg.get('supabase_url','').strip().rstrip('/'); k=cfg.get('supabase_key','').strip()
    if k.startswith('sb_secret') or (k.startswith('eyJ') and len(k)>100):
        print('ERROR: supabase_key must be the PUBLISHABLE key (sb_publishable_...). Never put a secret key here. Accounts disabled.'); u=k=''
    if (u or k) and not (re.fullmatch(r'https://[a-z0-9]{10,30}\.supabase\.co',u) and re.fullmatch(r'sb_publishable_[A-Za-z0-9_-]{10,100}',k)):
        print('NOTE: supabase_url / supabase_key look wrong, accounts disabled'); u=k=''
    SBU,SBK=u,k
    return code,contact
GC,CONTACT=read_settings()

AUTH_JS=r'''(function(){
var C=window.FILM_SB;if(!C||!window.supabase)return;
var sb=window.supabase.createClient(C.url,C.key,{auth:{flowType:'pkce',persistSession:true,autoRefreshToken:true,detectSessionInUrl:true}});
var ROOT=C.root,session=null,modal=null,lastFocus=null;
var CSS='.acct{margin:18px 0;padding:14px 16px;border:1px solid #3a3d4c;border-radius:14px;background:var(--panel)}.acct button,.acct select{font:inherit;color:var(--ink);background:#1b1d27;border:1px solid #3a3d4c;border-radius:999px;padding:7px 15px;cursor:pointer}.acct button.on{background:var(--gold);color:#111;border-color:var(--gold)}.acct .row2{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:6px 0}.acct small{color:#aaa}'
+'#acct-nav{display:flex;gap:8px;align-items:center;margin-inline-start:auto;position:relative}.ac-btn{font:inherit;cursor:pointer;color:#111;background:linear-gradient(135deg,#ffd76a,#f2a900);border:0;border-radius:999px;padding:8px 16px;font-weight:700;display:inline-flex;gap:8px;align-items:center}.ac-btn svg{width:18px;height:18px}.ac-av{width:38px;height:38px;border-radius:50%;border:2px solid var(--gold);background:#23263a;color:var(--gold);font:700 16px inherit;display:flex;align-items:center;justify-content:center;cursor:pointer;padding:0;overflow:hidden}.ac-av img{width:100%;height:100%;object-fit:cover}'
+'.ac-menu{position:absolute;top:46px;inset-inline-end:0;min-width:190px;background:#171925;border:1px solid #33364a;border-radius:14px;padding:8px;z-index:60;box-shadow:0 12px 30px #000a}.ac-menu .who{padding:8px 10px;color:#aaa;font-size:13px;border-bottom:1px solid #2a2d3d;margin-bottom:6px;word-break:break-all}.ac-menu a,.ac-menu button{display:block;width:100%;text-align:start;background:none;border:0;color:var(--ink);font:inherit;padding:9px 10px;border-radius:9px;cursor:pointer;text-decoration:none}.ac-menu a:hover,.ac-menu button:hover{background:#252839}'
+'.ac-ov{position:fixed;inset:0;background:#000b;z-index:100;display:flex;align-items:center;justify-content:center;padding:14px;backdrop-filter:blur(4px)}.ac-box{width:100%;max-width:410px;max-height:94vh;overflow:auto;background:#14161f;border:1px solid #33364a;border-radius:20px;padding:22px 20px;position:relative;box-shadow:0 20px 60px #000c}.ac-x{position:absolute;top:10px;inset-inline-start:12px;background:none;border:0;color:#aaa;font-size:26px;cursor:pointer;line-height:1}.ac-logo{text-align:center;margin-bottom:10px;font-weight:800;font-size:22px}.ac-logo b{background:linear-gradient(135deg,#ffd76a,#f2a900);color:#111;border-radius:8px;padding:0 8px;margin-inline-start:6px}'
+'.ac-tabs{display:grid;grid-template-columns:1fr 1fr;background:#0e1018;border-radius:12px;padding:4px;margin:10px 0 16px}.ac-tabs button{background:none;border:0;color:#aaa;font:inherit;font-weight:700;padding:9px;border-radius:9px;cursor:pointer}.ac-tabs button.on{background:#23263a;color:var(--gold)}'
+'.ac-g{width:100%;display:flex;gap:10px;align-items:center;justify-content:center;background:#fff;color:#222;border:0;border-radius:12px;padding:11px;font:inherit;font-weight:700;cursor:pointer}.ac-g svg{width:20px;height:20px}.ac-or{display:flex;align-items:center;gap:10px;color:#888;font-size:13px;margin:14px 0}.ac-or:before,.ac-or:after{content:"";flex:1;height:1px;background:#2c2f40}'
+'.ac-f label{display:block;font-size:13px;color:#bbb;margin:10px 0 4px}.ac-f input{width:100%;box-sizing:border-box;background:#0e1018;border:1px solid #33364a;border-radius:11px;color:var(--ink);font:inherit;padding:11px 12px}.ac-f input:focus{outline:2px solid var(--gold);outline-offset:0;border-color:transparent}.ac-pw{position:relative}.ac-pw button{position:absolute;inset-inline-start:6px;top:50%;transform:translateY(-50%);background:none;border:0;color:#aaa;cursor:pointer;font:inherit;font-size:12px;padding:6px}'
+'.ac-go{width:100%;margin-top:16px;background:linear-gradient(135deg,#ffd76a,#f2a900);color:#111;border:0;border-radius:12px;padding:12px;font:inherit;font-weight:800;cursor:pointer}.ac-go[disabled]{opacity:.6;cursor:wait}.ac-link{background:none;border:0;color:var(--gold);cursor:pointer;font:inherit;font-size:13px;padding:8px 0 0;text-decoration:underline}.ac-err{background:#3a1b1f;color:#ffb3b3;border-radius:10px;padding:9px 11px;font-size:14px;margin-top:12px}.ac-ok{background:#16301f;color:#a8f0be;border-radius:10px;padding:9px 11px;font-size:14px;margin-top:12px}.ac-note{color:#999;font-size:12px;text-align:center;margin-top:14px;line-height:1.7}.ac-note a{color:var(--gold)}.ac-h{font-size:18px;font-weight:800;margin:6px 0}'
+'.ml-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:14px}.ml-grid a{display:block;color:inherit;text-decoration:none}.ml-grid img{width:100%;border-radius:10px;aspect-ratio:2/3;object-fit:cover;background:#222}.ml-grid span{display:block;font-size:14px;margin-top:4px}.ml-grid small{color:#aaa}.danger{margin-top:36px}.danger button{font:inherit;color:var(--ink);background:#1b1d27;border:1px solid #a33;border-radius:999px;padding:7px 15px;cursor:pointer}.acct-msg{color:#f3b3b3;font-size:14px;margin:6px 0}';
var st=document.createElement('style');st.textContent=CSS;document.head.appendChild(st);
function el(t,a,x){var e=document.createElement(t);if(a)for(var k in a){if(k==='class')e.className=a[k];else e.setAttribute(k,a[k])}if(x!=null)e.textContent=x;return e}
var GSVG='<svg viewBox="0 0 48 48"><path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.8 2.4 30.3 0 24 0 14.6 0 6.5 5.4 2.6 13.2l7.9 6.1C12.4 13.6 17.7 9.5 24 9.5z"/><path fill="#4285F4" d="M46.5 24.5c0-1.6-.1-3.1-.4-4.5H24v9h12.7c-.6 3-2.3 5.5-4.8 7.2l7.5 5.8c4.4-4.1 7.1-10.1 7.1-17.5z"/><path fill="#FBBC05" d="M10.5 28.7c-.5-1.4-.8-3-.8-4.7s.3-3.2.8-4.7l-7.9-6.1C.9 16.5 0 20.1 0 24s.9 7.5 2.6 10.8l7.9-6.1z"/><path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.5-5.8c-2.1 1.4-4.9 2.3-8.4 2.3-6.3 0-11.6-4.1-13.5-9.8l-7.9 6.1C6.5 42.6 14.6 48 24 48z"/></svg>';
var USVG='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-8 8-8s8 3.6 8 8"/></svg>';
function svgEl(tag,cls,html,txt){var b=el(tag,{type:'button',class:cls});b.innerHTML=html;if(txt)b.appendChild(document.createTextNode(txt));return b}
function errMsg(e){var m=((e&&(e.code||e.message))||'')+'';m=m.toLowerCase();
if(m.indexOf('invalid_credentials')>=0||m.indexOf('invalid login')>=0)return 'البريد أو كلمة السر غير صحيحة.';
if(m.indexOf('email_not_confirmed')>=0||m.indexOf('not confirmed')>=0)return 'أكدي بريدك أولا: افتحي الرسالة التي وصلتك واضغطي على الرابط.';
if(m.indexOf('not_authorized')>=0||m.indexOf('not authorized')>=0||m.indexOf('sending')>=0||m.indexOf('unexpected_failure')>=0||m.indexOf('smtp')>=0)return 'تعذر إرسال رسالة التأكيد من الموقع حاليا. جربي الدخول بحساب Google.';
if(m.indexOf('rate')>=0||m.indexOf('too many')>=0||m.indexOf('over_')>=0)return 'محاولات كثيرة. انتظري قليلا ثم حاولي.';
if(m.indexOf('weak')>=0||m.indexOf('password')>=0)return 'كلمة السر ضعيفة. استعملي 8 أحرف على الأقل.';
if(m.indexOf('already')>=0)return 'هذا البريد مسجل. سجلي الدخول.';
if(m.indexOf('network')>=0||m.indexOf('fetch')>=0)return 'مشكل في الاتصال. حاولي لاحقا.';
return 'حدث خطأ. حاولي مرة أخرى.'}
function closeModal(){if(modal){modal.remove();modal=null;document.removeEventListener('keydown',onKey);if(lastFocus&&lastFocus.focus)lastFocus.focus()}}
function onKey(e){if(e.key==='Escape')closeModal()}
function field(form,id,label,type,ac,pw){var w=el('div');w.appendChild(el('label',{for:id},label));var i=el('input',{id:id,type:type,autocomplete:ac,required:'required',dir:type==='email'||pw?'ltr':'auto'});if(pw){var p=el('div',{class:'ac-pw'});p.appendChild(i);var t=el('button',{type:'button','aria-label':'إظهار كلمة السر'},'إظهار');t.onclick=function(){var s=i.type==='password';i.type=s?'text':'password';t.textContent=s?'إخفاء':'إظهار'};p.appendChild(t);w.appendChild(p)}else w.appendChild(i);form.appendChild(w);return i}
function note(box,kind,txt){var o=box.querySelector('.ac-msg');if(o)o.remove();if(!txt)return;box.appendChild(el('div',{class:'ac-msg '+(kind==='ok'?'ac-ok':'ac-err'),role:'alert'},txt))}
function openModal(view){closeModal();lastFocus=document.activeElement;
var ov=el('div',{class:'ac-ov'});var box=el('div',{class:'ac-box',role:'dialog','aria-modal':'true','aria-label':'الحساب'});modal=ov;ov.appendChild(box);
ov.addEventListener('mousedown',function(e){if(e.target===ov)closeModal()});document.addEventListener('keydown',onKey);
var x=el('button',{class:'ac-x',type:'button','aria-label':'إغلاق'},'×');x.onclick=closeModal;box.appendChild(x);
var lg=el('div',{class:'ac-logo'});lg.appendChild(document.createTextNode('Film'));lg.appendChild(el('b',null,'1111'));box.appendChild(lg);
var body=el('div');box.appendChild(body);document.body.appendChild(ov);show(view||'in');
function busy(btn,on){btn.disabled=on}
function show(v){body.textContent='';
if(v==='in'||v==='up'){var tabs=el('div',{class:'ac-tabs',role:'tablist'});var t1=el('button',{type:'button',class:v==='in'?'on':''},'تسجيل الدخول'),t2=el('button',{type:'button',class:v==='up'?'on':''},'إنشاء حساب');t1.onclick=function(){show('in')};t2.onclick=function(){show('up')};tabs.appendChild(t1);tabs.appendChild(t2);body.appendChild(tabs);
var g=svgEl('button','ac-g',GSVG,v==='in'?'المتابعة بحساب Google':'التسجيل بحساب Google');g.onclick=function(){sb.auth.signInWithOAuth({provider:'google',options:{redirectTo:location.origin+location.pathname}}).then(function(r){if(r.error)note(body,'err',errMsg(r.error))})};body.appendChild(g);
body.appendChild(el('div',{class:'ac-or'},'أو بالبريد الإلكتروني'));
var f=el('form',{class:'ac-f',novalidate:'novalidate'});var name=null;
if(v==='up')name=field(f,'ac-name','الاسم (اختياري)','text','name',false),name.removeAttribute('required');
var em=field(f,'ac-em','البريد الإلكتروني','email','email',false);
var pw=field(f,'ac-pw','كلمة السر'+(v==='up'?' (8 أحرف على الأقل)':''),'password',v==='in'?'current-password':'new-password',true);
var pw2=null;if(v==='up')pw2=field(f,'ac-pw2','أعيدي كلمة السر','password','new-password',true);
var go=el('button',{type:'submit',class:'ac-go'},v==='in'?'دخول':'إنشاء الحساب');f.appendChild(go);
if(v==='in'){var fl=el('button',{type:'button',class:'ac-link'},'نسيتِ كلمة السر؟');fl.onclick=function(){show('reset')};f.appendChild(fl)}
f.onsubmit=function(e){e.preventDefault();note(body,'',null);var email=em.value.trim(),p=pw.value;
if(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)){note(body,'err','اكتبي بريدا صحيحا.');return}
if(v==='up'){if(p.length<8){note(body,'err','كلمة السر يجب ألا تقل عن 8 أحرف.');return}if(p!==pw2.value){note(body,'err','كلمتا السر غير متطابقتين.');return}}
busy(go,true);
var req=v==='in'?sb.auth.signInWithPassword({email:email,password:p}):sb.auth.signUp({email:email,password:p,options:{data:{full_name:(name.value||'').trim().slice(0,60)},emailRedirectTo:location.origin+location.pathname}});
req.then(function(r){busy(go,false);if(r.error){note(body,'err',errMsg(r.error));return}
if(v==='up'&&!(r.data&&r.data.session)){if(r.data&&r.data.user&&r.data.user.identities&&!r.data.user.identities.length){note(body,'err','هذا البريد مسجل. سجلي الدخول.');return}body.textContent='';body.appendChild(el('p',{class:'ac-h'},'تحققي من بريدك'));body.appendChild(el('div',{class:'ac-ok'},'أرسلنا رابط التأكيد إلى '+email+'. اضغطي عليه ثم ارجعي وسجلي الدخول. إن لم تجديها، افتحي مجلد Spam.'));return}
closeModal()}).catch(function(e){busy(go,false);note(body,'err',errMsg(e))})};
body.appendChild(f);
body.appendChild(el('p',{class:'ac-note'},'بالمتابعة توافقين على شروط الاستخدام وسياسة الخصوصية.'));
var n=body.lastChild;n.textContent='';n.appendChild(document.createTextNode('بالمتابعة توافقين على '));var a1=el('a',{href:ROOT+'terms.html'},'الشروط');n.appendChild(a1);n.appendChild(document.createTextNode(' و'));n.appendChild(el('a',{href:ROOT+'privacy.html'},'سياسة الخصوصية'));n.appendChild(document.createTextNode('.'));
setTimeout(function(){em.focus()},50)}
else if(v==='reset'){body.appendChild(el('p',{class:'ac-h'},'استرجاع كلمة السر'));body.appendChild(el('p',{class:'ac-note',style:'text-align:start'},'اكتبي بريدك وسنرسل لك رابطا لاختيار كلمة سر جديدة.'));
var f2=el('form',{class:'ac-f',novalidate:'novalidate'});var em2=field(f2,'ac-em2','البريد الإلكتروني','email','email',false);var go2=el('button',{type:'submit',class:'ac-go'},'أرسلي الرابط');f2.appendChild(go2);
var bk=el('button',{type:'button',class:'ac-link'},'رجوع لتسجيل الدخول');bk.onclick=function(){show('in')};f2.appendChild(bk);
f2.onsubmit=function(e){e.preventDefault();note(body,'',null);var email=em2.value.trim();if(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)){note(body,'err','اكتبي بريدا صحيحا.');return}busy(go2,true);
sb.auth.resetPasswordForEmail(email,{redirectTo:location.origin+location.pathname}).then(function(r){busy(go2,false);if(r.error){note(body,'err',errMsg(r.error));return}note(body,'ok','إن كان البريد مسجلا فستصلك رسالة خلال دقائق. افحصي Spam أيضا.')}).catch(function(e){busy(go2,false);note(body,'err',errMsg(e))})};
body.appendChild(f2);setTimeout(function(){em2.focus()},50)}
else if(v==='newpw'){body.appendChild(el('p',{class:'ac-h'},'كلمة سر جديدة'));var f3=el('form',{class:'ac-f',novalidate:'novalidate'});var n1=field(f3,'ac-n1','كلمة السر الجديدة (8 أحرف على الأقل)','password','new-password',true);var n2=field(f3,'ac-n2','أعيدي كلمة السر','password','new-password',true);var go3=el('button',{type:'submit',class:'ac-go'},'حفظ');f3.appendChild(go3);
f3.onsubmit=function(e){e.preventDefault();note(body,'',null);if(n1.value.length<8){note(body,'err','كلمة السر يجب ألا تقل عن 8 أحرف.');return}if(n1.value!==n2.value){note(body,'err','كلمتا السر غير متطابقتين.');return}busy(go3,true);
sb.auth.updateUser({password:n1.value}).then(function(r){busy(go3,false);if(r.error){note(body,'err',errMsg(r.error));return}note(body,'ok','تم تغيير كلمة السر.');setTimeout(closeModal,1500)}).catch(function(e){busy(go3,false);note(body,'err',errMsg(e))})};
body.appendChild(f3)}}}
function uname(){var u=session&&session.user;if(!u)return '';var m=u.user_metadata||{};return (m.full_name||m.name||(u.email||'').split('@')[0]||'').slice(0,40)}
function nav(){var n=document.getElementById('acct-nav');if(!n)return;n.textContent='';
if(!session){var b=svgEl('button','ac-btn',USVG,'حسابي');b.setAttribute('aria-label','تسجيل الدخول أو إنشاء حساب');b.onclick=function(){openModal('in')};n.appendChild(b);return}
var u=session.user,m=u.user_metadata||{};var av=el('button',{class:'ac-av',type:'button','aria-label':'قائمة الحساب','aria-haspopup':'true'});
if(m.avatar_url&&/^https:\/\/[a-z0-9.-]+\.googleusercontent\.com\//.test(m.avatar_url)){var im=el('img',{alt:'',referrerpolicy:'no-referrer',src:m.avatar_url});av.appendChild(im)}else av.textContent=(uname()||'?').charAt(0).toUpperCase();
var menu=null;av.onclick=function(e){e.stopPropagation();if(menu){menu.remove();menu=null;return}menu=el('div',{class:'ac-menu',role:'menu'});menu.appendChild(el('div',{class:'who'},uname()+' · '+(u.email||'')));menu.appendChild(el('a',{href:ROOT+'mylist.html'},'قائمتي وتقييماتي'));var o=el('button',{type:'button'},'تسجيل الخروج');o.onclick=function(){sb.auth.signOut().then(function(){location.reload()})};menu.appendChild(o);n.appendChild(menu)};
document.addEventListener('click',function(){if(menu){menu.remove();menu=null}});n.appendChild(av)}
function loginBtn(){var b=el('button',{type:'button'},'تسجيل الدخول / إنشاء حساب');b.onclick=function(){openModal('in')};return b}
function box(b){var k=b.getAttribute('data-k');b.textContent='';
if(!session){b.appendChild(el('p',null,'سجلي الدخول لإضافة هذا العمل إلى قائمتي وتقييمه.'));b.appendChild(loginBtn());return}
var msg=el('div',{class:'acct-msg'});var row=el('div',{class:'row2'});
var wb=el('button',{type:'button'},'...');var sel=el('select',{'aria-label':'تقييمي'});
sel.appendChild(el('option',{value:''},'قيّمي (1 إلى 10)'));for(var i=10;i>=1;i--)sel.appendChild(el('option',{value:i},i+' / 10'));
var rm=el('button',{type:'button'},'حذف تقييمي');rm.hidden=true;
row.appendChild(wb);row.appendChild(sel);row.appendChild(rm);b.appendChild(row);b.appendChild(msg);
var inList=false;
function paint(){wb.textContent=inList?'✓ في قائمتي (اضغطي للحذف)':'+ أضيفي إلى قائمتي';wb.className=inList?'on':''}
function err(){msg.textContent='حدث خطأ. حاولي مرة أخرى.'}
Promise.all([sb.from('watchlist').select('title_key').eq('title_key',k).maybeSingle(),sb.from('ratings').select('rating').eq('title_key',k).maybeSingle()]).then(function(r){inList=!!(r[0].data);if(r[1].data){sel.value=String(r[1].data.rating);rm.hidden=false}paint()}).catch(err);
wb.onclick=function(){msg.textContent='';var q=inList?sb.from('watchlist').delete().eq('title_key',k):sb.from('watchlist').insert({title_key:k});q.then(function(r){if(r.error){err();return}inList=!inList;paint()})};
sel.onchange=function(){msg.textContent='';var v=parseInt(sel.value,10);if(!v)return;sb.from('ratings').upsert({title_key:k,rating:v,updated_at:new Date().toISOString()},{onConflict:'user_id,title_key'}).then(function(r){if(r.error){err();return}rm.hidden=false})};
rm.onclick=function(){sb.from('ratings').delete().eq('title_key',k).then(function(r){if(r.error){err();return}sel.value='';rm.hidden=true})}}
function card(k,extra){var T=window.FILM_TITLES&&window.FILM_TITLES[k];if(!T)return null;var a=el('a',{href:ROOT+'t/'+T[1]+'.html'});var im=el('img',{alt:'',loading:'lazy'});if(T[2])im.src=C.img+T[2];a.appendChild(im);a.appendChild(el('span',{dir:'auto'},T[0]));a.appendChild(el('small',null,T[3]+(extra?' · '+extra:'')));return a}
function mylist(m){m.textContent='';
if(!session){m.appendChild(el('p',null,'سجلي الدخول لرؤية قائمتك وتقييماتك.'));m.appendChild(loginBtn());return}
Promise.all([sb.from('watchlist').select('title_key,created_at').order('created_at',{ascending:false}),sb.from('ratings').select('title_key,rating,updated_at').order('updated_at',{ascending:false})]).then(function(r){
if(r[0].error||r[1].error){m.appendChild(el('p',{class:'acct-msg'},'حدث خطأ في التحميل.'));return}
m.appendChild(el('p',null,'مرحبا '+uname()));
m.appendChild(el('h2',{class:'h2'},'قائمتي'));var g1=el('div',{class:'ml-grid'});r[0].data.forEach(function(x){var c=card(x.title_key);if(c)g1.appendChild(c)});
if(!g1.children.length)m.appendChild(el('p',null,'القائمة فارغة. افتحي أي فيلم أو مسلسل واضغطي "أضيفي إلى قائمتي".'));else m.appendChild(g1);
m.appendChild(el('h2',{class:'h2'},'تقييماتي'));var g2=el('div',{class:'ml-grid'});r[1].data.forEach(function(x){var c=card(x.title_key,'★ '+x.rating+'/10');if(c)g2.appendChild(c)});
if(!g2.children.length)m.appendChild(el('p',null,'لا تقييمات بعد.'));else m.appendChild(g2);
var d=el('div',{class:'danger'});d.appendChild(el('p',null,'حذف الحساب يمسح بريدك وقائمتك وتقييماتك نهائيا.'));var db=el('button',{type:'button'},'حذف حسابي وبياناتي');
db.onclick=function(){if(!confirm('هل أنت متأكدة؟ لا يمكن التراجع.'))return;sb.rpc('delete_my_account').then(function(x){if(x.error){alert('تعذر الحذف. حاولي لاحقا.');return}sb.auth.signOut().then(function(){location.href=ROOT+'index.html'})})};
d.appendChild(db);m.appendChild(d)}).catch(function(){m.appendChild(el('p',{class:'acct-msg'},'حدث خطأ في التحميل.'))})}
function render(){nav();var bs=document.querySelectorAll('.acct[data-k]');for(var i=0;i<bs.length;i++)box(bs[i]);var m=document.getElementById('mylist');if(m)mylist(m)}
sb.auth.getSession().then(function(r){session=r.data&&r.data.session;render()});
sb.auth.onAuthStateChange(function(ev,s){var had=!!session;session=s;if(ev==='PASSWORD_RECOVERY'){setTimeout(function(){render();openModal('newpw')},0);return}if(had!==!!s)setTimeout(render,0)});
window.FilmAuth={open:openModal};
})();
'''
SB_VER='2.119.2'; SB_SHA='8816af04d9915dbba1882d6f84f0b402dc40268063a63d9c66d24f52f371c263'
ACC_CSS=''

def main():
    t0=time.time()
    gm=(get('/genre/movie/list',language='ar') or {}).get('genres',[]); gt=(get('/genre/tv/list',language='ar') or {}).get('genres',[])
    gme=(get('/genre/movie/list',language='en-US') or {}).get('genres',[]); gte=(get('/genre/tv/list',language='en-US') or {}).get('genres',[])
    GEN={}  # (kind,id)->(slug,ar)
    GENEN={}
    for kind,ar_l,en_l in (('movie',gm,gme),('tv',gt,gte)):
        en_by={g['id']:g['name'] for g in en_l}
        for g in ar_l:
            GEN[(kind,g['id'])]=(slug(en_by.get(g['id'],str(g['id']))),g['name']); GENEN[slug(en_by.get(g['id'],str(g['id'])))]=en_by.get(g['id'],str(g['id']))
    ranked,new_m,new_t,trend=build_selection()
    print('selected',len(ranked),'calls',calls,flush=True)
    raw=[r for r in pmap(fetch_title,ranked) if r]
    # ---------- normalize ----------
    items=[]
    for r in raw:
        en,ar,kind=r['en'],r['ar'],r['kind']
        if en.get('adult') or not en.get('poster_path'): continue
        t=en.get('title') or en.get('name') or ''
        date=en.get('release_date') or en.get('first_air_date') or ''
        year=date[:4] if date else ''
        if not t or not year: continue
        ov_ar=(ar.get('overview') or '').strip(); ov_en=(en.get('overview') or '').strip()
        vids=[v for v in (en.get('videos') or {}).get('results',[]) if v.get('site')=='YouTube' and v.get('type')=='Trailer' and v.get('official')]
        vids.sort(key=lambda v:(v.get('iso_639_1')!='en',v.get('published_at') or ''))
        if kind=='movie':
            cr=en.get('credits') or {}
            cast=[dict(id=a['id'],n=a['name'],ch=a.get('character') or '',pp=a.get('profile_path')) for a in cr.get('cast',[])[:20]]
            dirs=[dict(id=a['id'],n=a['name'],pp=a.get('profile_path')) for a in cr.get('crew',[]) if a.get('job')=='Director'][:2]
        else:
            cr=en.get('aggregate_credits') or {}
            cast=[dict(id=a['id'],n=a['name'],ch=((a.get('roles') or [{}])[0].get('character') or ''),pp=a.get('profile_path')) for a in sorted(cr.get('cast',[]),key=lambda a:a.get('order',999))[:20]]
            dirs=[dict(id=a['id'],n=a['name'],pp=a.get('profile_path')) for a in en.get('created_by',[])][:2]
        gens=[GEN[(kind,g['id'])] for g in en.get('genres',[]) if (kind,g['id']) in GEN]
        rt=en.get('runtime') if kind=='movie' else ((en.get('episode_run_time') or [None])[0])
        wpr=((en.get('watch/providers') or {}).get('results') or {})
        wp=None
        for reg in (WP_REGION,'US'):
            x=wpr.get(reg)
            if x and (x.get('flatrate') or x.get('rent') or x.get('buy')):
                wp=dict(reg=reg,link=x.get('link'),**{k:[dict(n=p['provider_name'],l=p.get('logo_path')) for p in (x.get(k) or [])[:8]] for k in ('flatrate','rent','buy')}); break
        wpa={}
        for reg in WPC:
            x=wpr.get(reg)
            if x and x.get('link','').startswith('https://www.themoviedb.org/') and (x.get('flatrate') or x.get('rent') or x.get('buy')):
                wpa[reg]=dict(l=x['link'],**{k[0]:[[p['provider_name'],p.get('logo_path') or ''] for p in (x.get(k) or [])[:8]] for k in ('flatrate','rent','buy')})
        it=dict(bd=en.get('backdrop_path'),wpa=wpa,wp=wp,kind=kind,k='f' if kind=='movie' else 's',tid=r['tid'],t=t,ar=(ar.get('title') or ar.get('name') or '').strip() or None,year=year,date=date,
            poster=en['poster_path'],rating=en.get('vote_average') or 0,votes=en.get('vote_count') or 0,pop=en.get('popularity') or 0,
            ov_en=ov_en,ov=ov_ar or ov_en,ov_lang='ar' if ov_ar else 'en',yt=vids[0]['key'] if vids else None,cast=cast,dirs=dirs,gens=gens,
            recs=[x['id'] for x in (en.get('recommendations') or {}).get('results',[])],runtime=rt,tagline=(en.get('tagline') or '').strip(),ol=en.get('original_language') or '',pco=en.get('pco') or [],imgs=en.get('imgs') or [],cc=list(dict.fromkeys((en.get('origin_country') or [])+(en.get('pcs') or [])))[:2],seasons=en.get('number_of_seasons'),eps=en.get('number_of_episodes'),score=r['score'])
        it['slug']=f"{slug(t)}-{year}-{'tv' if kind=='tv' else 'm'}{r['tid']}"
        if it['ar'] and it['ar']==t: it['ar']=None
        items.append(it)
    print('titles',len(items),'calls',calls,'failed',fails,f'{time.time()-t0:.0f}s',flush=True)
    # ---------- hard-fail checks ----------
    if len(items)<MIN_TITLES: sys.exit(f'ERROR: only {len(items)} titles built (minimum {MIN_TITLES}). Keeping the old site.')
    if fails>0.05*max(calls,1): sys.exit(f'ERROR: {fails} of {calls} TMDB requests failed. Keeping the old site.')
    if sum(1 for i in items if i['ov'])<0.8*len(items): sys.exit('ERROR: too many titles without a synopsis. Keeping the old site.')
    # ---------- people ----------
    BUDGET=float(os.environ.get('SIZE_BUDGET_MB','880'))*1e6
    thr=0
    while True:
        top500={i['slug'] for i in sorted(items,key=lambda x:-x['score'])[:500]}
        people={}
        for i in items:
            for role,lst in (('dir',i['dirs']),('act',i['cast'][:6])):
                for n,a in enumerate(lst):
                    p=people.setdefault(a['id'],dict(id=a['id'],n=a['n'],pp=a.get('pp'),dir=[],act=[],star=False))
                    if i['slug'] not in p[role]: p[role].append(i['slug'])
                    if not p['pp'] and a.get('pp'): p['pp']=a['pp']
                    if role=='act' and n<3 and i['slug'] in top500: p['star']=True
        keep={pid for pid,p in people.items() if p['star'] or (thr==0 and p['dir']) or len(set(p['dir']+p['act']))>=2+thr}
        for pid in keep: people[pid]['slug']=f"{slug(people[pid]['n'])}-{pid}"
        people={k:v for k,v in people.items() if k in keep}
        proj=len(items)*22.8e3+len(people)*6.4e3+90e6
        if proj<=BUDGET: break
        if thr<4: thr+=1; continue
        items=sorted(items,key=lambda x:-x['score'])[:int(len(items)*0.94)]
        if len(items)<MIN_TITLES: sys.exit('ERROR: cannot fit the size budget with the minimum number of titles. Lower SIZE_BUDGET_MB or TARGET_TITLES. Keeping the old site.')
    print('size projection MB',int(proj/1e6),'titles',len(items),'people',len(people),'person-threshold',thr,flush=True)
    byslug={i['slug']:i for i in items}
    comp={}
    for i in sorted(items,key=lambda x:-x['score']):
        for cid,cn,lg in i.get('pco') or []:
            c=comp.setdefault(cid,dict(id=cid,n=cn,lg=lg,items=[]))
            c['items'].append(i)
            if not c['lg'] and lg: c['lg']=lg
    comp={k:c for k,c in comp.items() if len(c['items'])>=int(os.environ.get('COMPANY_MIN','5'))}
    for c in comp.values(): c['slug']=f"{slug(c['n'])}-{c['id']}"
    print('companies with pages',len(comp),flush=True)
    # ---------- person details (TMDB bio/birth + Wikidata awards, CC0) ----------
    PD={}
    PDN=int(os.environ.get('PERSON_DETAILS','2500'))
    def fetch_pd(pid):
        en=get(f'/person/{pid}',language='en-US',append_to_response='external_ids')
        if not en: return pid,None
        ar=get(f'/person/{pid}',language='ar') or {}
        return pid,dict(bd=en.get('birthday') or '',dd=en.get('deathday') or '',pl=(en.get('place_of_birth') or '').strip(),bio_en=(en.get('biography') or '').strip(),bio_ar=(ar.get('biography') or '').strip(),
            wd=((en.get('external_ids') or {}).get('wikidata_id') or ''),aw=[],wp_en='',wp_ar='')
    # trending and born-today people always get their own full page, even without credits in our titles
    TP_RAW=[x for x in ((get('/trending/person/week') or {}).get('results',[])) if x.get('profile_path') and not x.get('adult')][:14]
    BP_IDS=[]
    for r in pmap(lambda pg:get('/person/popular',page=pg),range(1,6)):
        BP_IDS+=[x['id'] for x in (r or {}).get('results',[])]
    BORN_RAW=[]
    for x in pmap(lambda i:get('/person/'+str(i),language='en-US'),BP_IDS):
        if x and (x.get('birthday') or '')[5:]==TODAY_S[5:] and not x.get('deathday') and x.get('profile_path') and not x.get('adult'): BORN_RAW.append(x)
    BORN_RAW=BORN_RAW[:14]
    _bykt={(i['kind'],i['tid']):i for i in items}
    def _addp(x):
        pid=x['id']
        if pid in people: people[pid]['star']=True; return
        cr=get(f'/person/{pid}/combined_credits',language='en-US') or {}
        act=[];dr=[]
        for c in (cr.get('cast') or []):
            i=_bykt.get(('movie' if c.get('media_type')=='movie' else 'tv',c.get('id')))
            if i: act.append(i['slug'])
        for c in (cr.get('crew') or []):
            if c.get('job')=='Director':
                i=_bykt.get(('movie' if c.get('media_type')=='movie' else 'tv',c.get('id')))
                if i: dr.append(i['slug'])
        people[pid]=dict(id=pid,n=x.get('name') or '',pp=x.get('profile_path'),dir=list(dict.fromkeys(dr)),act=list(dict.fromkeys(act)),star=True,slug=f"{slug(x.get('name') or 'person')}-{pid}")
    for x in TP_RAW+BORN_RAW: _addp(x)
    _pl=sorted(people.values(),key=lambda p:(-int(p['star']),-len(set(p['dir']+p['act']))))[:max(PDN,len(TP_RAW)+len(BORN_RAW))]
    for pid,dd in pmap(lambda p:fetch_pd(p['id']),_pl):
        if dd: PD[pid]=dd
    print('person details',len(PD),'calls',calls,'failed',fails,f'{time.time()-t0:.0f}s',flush=True)
    try:
        UA={'User-Agent':'Film1111-site-builder/1.0 (https://github.com/oughi1329-cmyk/Film-1111; narjdjess@gmail.com)'}
        def wd(params):
            u='https://www.wikidata.org/w/api.php?'+urllib.parse.urlencode(dict(params,format='json'))
            for k in range(3):
                try:
                    with urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=40) as r: return json.load(r)
                except Exception: time.sleep(2+k)
            return {}
        qs=[(pid,d['wd']) for pid,d in PD.items() if re.fullmatch(r'Q\d+',d['wd'] or '')]
        awq={}
        for n in range(0,len(qs),40):
            ch=qs[n:n+40]
            ent=(wd(dict(action='wbgetentities',ids='|'.join(q for _,q in ch),props='claims|sitelinks',sitefilter='enwiki|arwiki')).get('entities') or {})
            for pid,q in ch:
                e=ent.get(q) or {}
                sl=e.get('sitelinks') or {}
                if 'enwiki' in sl: PD[pid]['wp_en']=sl['enwiki'].get('title','')
                if 'arwiki' in sl: PD[pid]['wp_ar']=sl['arwiki'].get('title','')
                seen=set()
                for c in (e.get('claims') or {}).get('P166',[]):
                    try: aid=c['mainsnak']['datavalue']['value']['id']
                    except Exception: continue
                    yr=''
                    try: yr=c['qualifiers']['P585'][0]['datavalue']['value']['time'][1:5]
                    except Exception: pass
                    if (aid,yr) in seen: continue
                    seen.add((aid,yr)); PD[pid]['aw'].append((aid,yr)); awq[aid]=None
            time.sleep(0.3)
        ids=list(awq)
        for n in range(0,len(ids),40):
            ent=(wd(dict(action='wbgetentities',ids='|'.join(ids[n:n+40]),props='labels',languages='en|ar')).get('entities') or {})
            for a,e in ent.items():
                lb=e.get('labels') or {}
                awq[a]=((lb.get('en') or {}).get('value',''),(lb.get('ar') or {}).get('value',''))
            time.sleep(0.3)
        for d in PD.values():
            d['aw']=[(awq.get(a) or ('',''),y) for a,y in d['aw']]
            d['aw']=[x for x in d['aw'] if x[0][0]]
            d['aw'].sort(key=lambda x:x[1] or '0000',reverse=True)
        print('wikidata ids',len(qs),'awards',len(awq),'people with awards',sum(1 for d in PD.values() if d['aw']),flush=True)
    except Exception as ex:
        print('NOTE: awards skipped:',str(ex)[:100],flush=True)
    def _age(b,dth):
        try:
            b=datetime.date.fromisoformat(b); e=datetime.date.fromisoformat(dth) if dth else TODAY
            return e.year-b.year-((e.month,e.day)<(b.month,b.day))
        except Exception: return None
    def _bio(t,n=900):
        t=re.sub(r'\s+',' ',t or '').strip()
        if len(t)<=n: return t
        c=t[:n]; k=max(c.rfind('. '),c.rfind('! '),c.rfind('? '))
        return (c[:k+1] if k>300 else c.rsplit(' ',1)[0]+'…')
    def bi(ar,en): return f'<span class="ar-only">{ar}</span><span class="en-only">{en}</span>'
    def pinfo(p,ts,d):
        x=PD.get(p['id'])
        if not x: return ''
        h='<div class="pinfo"><dl>'
        a=_age(x['bd'],x['dd'])
        if x['bd']:
            h+=f'<dt>{bi("تاريخ الميلاد","Born")}</dt><dd dir="ltr">{E(x["bd"])}'+(f' ({bi(f"العمر {a} سنة",f"age {a}")})' if a is not None and not x['dd'] else '')+'</dd>'
        if x['dd']: h+=f'<dt>{bi("تاريخ الوفاة","Died")}</dt><dd dir="ltr">{E(x["dd"])}'+(f' ({bi(f"عن {a} سنة",f"aged {a}")})' if a is not None else '')+'</dd>'
        if x['pl']: h+=f'<dt>{bi("مكان الميلاد","Birthplace")}</dt><dd dir="ltr">{E(x["pl"])}</dd>'
        h+='</dl>'
        if x['bio_ar'] or x['bio_en']:
            be=_bio(x['bio_en']); ba=_bio(x['bio_ar'])
            if ba: h+=f'<p class="ar-only" dir="auto">{E(ba)}</p>'
            elif be: h+=f'<p class="ar-only" dir="auto"><small>(بالإنجليزية)</small> {E(be)}</p>'
            if be: h+=f'<p class="en-only" dir="auto">{E(be)}</p>'
            elif ba: h+=f'<p class="en-only" dir="auto">{E(ba)}</p>'
        if x['aw']:
            h+=f'<h2 class="h2">{bi("الجوائز","Awards")}</h2><ul>'+''.join(f'<li><span class="ar-only">{E(l[1] or l[0])}</span><span class="en-only">{E(l[0])}</span>'+(f' ({E(y)})' if y else '')+'</li>' for l,y in x['aw'][:10])+'</ul>'
        src=[]
        if x['wp_en']: src.append('<a href="https://en.wikipedia.org/wiki/'+urllib.parse.quote(x['wp_en'].replace(' ','_'))+'" target="_blank" rel="noopener">Wikipedia</a>')
        h+=f'<p class="src">{bi("المصدر: TMDB، والجوائز من Wikidata (CC0).","Source: TMDB. Awards from Wikidata (CC0).")} '+' '.join(src)+'</p>'
        top=[t for t in ts if t['k'] in ('f','s')][:6]
        if top: h+=f'<h2 class="h2">{bi("أشهر الأعمال","Best known works")}</h2><div class="f-grid">'+''.join(card(t,d) for t in top)+'</div>'
        return h+'</div>'
    # ---------- genres ----------
    gen={}
    for i in sorted(items,key=lambda x:-x['score']):
        for s,a in i['gens']: gen.setdefault(s,dict(slug=s,ar=a,en=GENEN.get(s,s),items=[]))['items'].append(i)
    gen={k:v for k,v in gen.items() if len(v['items'])>=5}
    # ---------- curated lists ----------
    byid={(i['kind'],i['tid']):i for i in items}
    gset=lambda i:{s for s,_ in i["gens"]}
    LISTS=[
     dict(slug='best-mystery-films',ar='أفضل أفلام الغموض والتشويق',intro='أفلام ألغاز وتشويق تُبقيك متابعا حتى آخر مشهد، من أعلى ما قيّمه جمهور TMDB.',
          ok=lambda i:i['k']=='f' and gset(i)&{'mystery','thriller'} and i['votes']>=3000 and i['rating']>=7.3,key=lambda i:(-i['rating'],-i['votes'])),
     dict(slug='binge-series',ar='مسلسلات تنسيك الوقت',intro='مسلسلات بمواسم وحلقات كثيرة وتقييم عال، تبدأ حلقة وتجد نفسك في الموسم الثالث.',
          ok=lambda i:i['k']=='s' and ((i['seasons'] or 0)>=3 or (i['eps'] or 0)>=40) and i['rating']>=8.0 and i['votes']>=1500,key=lambda i:(-i['rating'],-i['votes'])),
     dict(slug='hidden-gems',ar='جواهر مخفية',intro='أعمال بتقييم مرتفع لكن عدد مقيّميها أقل من المشاهير، فرصة لاكتشاف شيء جديد.',
          ok=lambda i:400<=i['votes']<=4000 and i['rating']>=7.6,key=lambda i:(-i['rating'],-i['votes'])),
     dict(slug='mind-bending-scifi',ar='خيال علمي يفتح العقل',intro='أفلام ومسلسلات خيال علمي بأفكار كبيرة وتقييمات قوية.',
          ok=lambda i:gset(i)&{'science-fiction','sci-fi-fantasy'} and i['rating']>=7.4 and i['votes']>=3000,key=lambda i:(-i['rating'],-i['votes'])),
     dict(slug='family-night',ar='سهرة عائلية',intro='أفلام عائلية وأنيميشن يستمتع بها الكبار والصغار معا.',
          ok=lambda i:i['k']=='f' and gset(i)&{'family','animation'} and i['rating']>=7.2 and i['votes']>=2000,key=lambda i:(-i['rating'],-i['votes'])),
     dict(slug='short-series',ar='مسلسلات قصيرة تنتهي في عطلة',intro='موسم واحد وحلقات قليلة: قصة كاملة بدون التزام طويل.',
          ok=lambda i:i['k']=='s' and i['seasons']==1 and (i['eps'] or 99)<=10 and i['rating']>=7.6 and i['votes']>=800,key=lambda i:(-i['rating'],-i['votes'])),
     dict(slug='edge-of-seat-action',ar='أكشن يشد الأنفاس',intro='أفلام حركة ومغامرة بتقييم جمهور عال ومشاهد لا تُنسى.',
          ok=lambda i:i['k']=='f' and gset(i)&{'action'} and i['rating']>=7.2 and i['votes']>=6000,key=lambda i:(-i['rating'],-i['votes'])),
     dict(slug='laugh-night',ar='ليلة ضحك',intro='أفلام كوميدية بتقييم جيد، للمزاج الخفيف.',
          ok=lambda i:i['k']=='f' and gset(i)&{'comedy'} and i['rating']>=7.2 and i['votes']>=2500,key=lambda i:(-i['rating'],-i['votes'])),
    ]
    for L in LISTS: L['items']=sorted([i for i in items if L['ok'](i)],key=L['key'])[:12]
    LISTS=[L for L in LISTS if len(L['items'])>=6]
    print('lists',[(L['slug'],len(L['items'])) for L in LISTS],flush=True)
    if len(LISTS)<6: sys.exit(f'ERROR: only {len(LISTS)} picks lists could be built. Keeping the old site.')
    COMM={}
    cf_=os.path.join(HERE,'comments.txt')
    if os.path.exists(cf_):
        for ln in open(cf_,encoding='utf-8'):
            ln=ln.strip()
            if not ln or ln.startswith('#') or '|' not in ln: continue
            a,b=ln.split('|',1)
            if a.strip() and b.strip(): COMM[a.strip().lower()]=b.strip()
        used_c=set()
        for i in items:
            for k in (i['t'].lower(),(i['ar'] or '').lower()):
                if k in COMM: i['comment']=COMM[k]; used_c.add(k)
        for k in COMM:
            if k not in used_c: print('NOTE: comment did not match any title:',k)
    # ---------- write ----------
    shutil.rmtree(OUT,ignore_errors=True)
    for d in ('t','person','genre'): os.makedirs(f'{OUT}/{d}')
    def asset(n):
        for p in (f'{HERE}/templates/{n}',f'{HERE}/{n}'):
            if os.path.exists(p): return p
        sys.exit(f'ERROR: {n} not found (put it in the templates folder or next to build.py).')
    for n in ('style.css','tmdb.svg','search.js'): shutil.copy(asset(n),f'{OUT}/{n}')
    open(OUT+'/style.css','a').write(EXTRA_CSS)
    open(OUT+'/.nojekyll','w').write('')
    ACC=False
    if SBU and SBK:
        try:
            import hashlib
            lib=urllib.request.urlopen(urllib.request.Request(f'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@{SB_VER}/dist/umd/supabase.js',headers={'User-Agent':'film1111-build'}),timeout=60).read()
            if hashlib.sha256(lib).hexdigest()!=SB_SHA: raise ValueError('hash mismatch')
            open(OUT+'/supabase.js','wb').write(lib)
            open(OUT+'/auth.js','w').write(AUTH_JS)
            ACC=True
            try:
                rq=urllib.request.Request(SBU+'/rest/v1/watchlist?select=title_key&limit=1',headers={'apikey':SBK})
                print('supabase keep-alive status',urllib.request.urlopen(rq,timeout=30).status)
            except Exception as e: print('NOTE: supabase keep-alive failed:',str(e)[:80])
        except Exception as e:
            print('NOTE: accounts disabled (could not load the sign-in library):',str(e)[:80])
    kindAr=lambda i:'فيلم' if i['k']=='f' else 'مسلسل'
    name=lambda i:i['ar'] or i['t']
    def canon(path): return f'<link rel="canonical" href="{SITE}/{path}">\n' if SITE else ''
    def head(title,desc,d,path,extra=''):
        r=rel(d)
        return f'''<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="referrer" content="strict-origin-when-cross-origin"><meta name="robots" content="index,follow,max-image-preview:large"><link rel="manifest" href="{r}manifest.webmanifest"><link rel="apple-touch-icon" href="{r}icon-192.png"><script>if("serviceWorker"in navigator)addEventListener("load",function(){{navigator.serviceWorker.register("{r}sw.js").catch(function(){{}})}})</script><meta name="theme-color" content="#000000">
{GVMETA}<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)}</title>
<meta name="description" content="{E(desc)}">
<meta property="og:title" content="{E(title)}">
<meta property="og:description" content="{E(desc)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Film 1111">
<script>try{{if(localStorage.f1111lang==="en"){{document.documentElement.lang="en";document.documentElement.dir="ltr"}}}}catch(e){{}}</script><link rel="preconnect" href="https://image.tmdb.org"><meta property="og:locale" content="ar_AR"><meta property="og:locale:alternate" content="en_US"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{E(title)}"><meta name="twitter:description" content="{E(desc)}"><script defer src="{r}lang.js"></script><script defer src="{r}play.js"></script><link rel="stylesheet" href="{r}style.css">
{canon(path)}{extra}</head>
<body>
'''
    def top(d):
        r=rel(d)
        return f'''<div class="wrap"><header class="f-top"><a class="f-logo" href="{r}index.html"><span class="f-logo-box">1111</span><span>Film</span></a><nav class="f-nav2"><a href="{r}index.html">الرئيسية</a><a href="{r}choices.html">اختياراتنا</a><a href="{r}browse.html">تصفح الكل</a><a href="{r}tonight.html">ماذا نشاهد الليلة؟</a><a href="{r}play.html">العب واربح</a><a href="{r}charts-top-films.html">الأعلى تقييما</a><a href="{r}all.html">فهرس الصفحات</a></nav>{ACCNAV(r)}<div class="f-search"><input id="q" type="search" placeholder="ابحث باسم فيلم أو مسلسل أو مخرج أو ممثل" autocomplete="off" aria-label="بحث"><div id="res"></div></div></header>
<main>
'''
    ACCNAV=lambda r:('<div id="acct-nav"></div>' if ACC else '')
    GVMETA=(f'<meta name="google-site-verification" content="{GV}">\n' if GV else '')
    ACCJS=lambda r:((f'<script>window.FILM_SB={{url:"{SBU}",key:"{SBK}",img:"{IMG}w185",root:"{r}"}};</script><script defer src="{r}supabase.js"></script><script defer src="{r}auth.js"></script>\n') if ACC else '')
    COUNTER=(f'<script data-goatcounter="https://{GC}.goatcounter.com/count" async src="https://gc.zgo.at/count.js"></script>\n' if GC else '')
    def foot(d):
        r=rel(d)
        return f'''</main>
<div class="note"><b>عن البيانات.</b> العناوين والأوصاف والبوسترات والتقييمات وأسماء الممثلين والمخرجين وروابط الإعلانات من TMDB. تتجدد البيانات يوميا ولا نحتفظ بها أكثر من 6 أشهر. آخر تحديث: {TODAY_AR}. الإعلانات مضمّنة من يوتيوب وتعمل حسب شروطه.</div>
<div class="f-attr"><img src="{r}tmdb.svg" alt="TMDB" height="14"><p dir="ltr">This website uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.</p><p>الموقع للاستعمال غير التجاري، بدون إعلانات ولا يحقق أي ربح.</p></div>
<p class="closing"><a href="{r}arabic.html">محتوى عربي</a> · <a href="{r}companies.html">الشركات</a> · <a href="{r}best.html">الأفضل</a> · <a href="{r}upcoming.html">قريبا</a> · <a href="{r}compare.html">قارن</a> · <a href="{r}privacy.html">سياسة الخصوصية</a> · <a href="{r}terms.html">شروط الاستخدام</a> · <a href="{r}contact.html">تواصل معنا</a> · Film 1111 موقع مستقل غير تابع لأي قاعدة بيانات أخرى.</p>
</div>
{COUNTER}{ACCJS(r)}<script src="{r}search.js"></script>
<script>FilmSearch("{r}");</script>
</body></html>
'''
    turl=lambda i,d:f"{rel(d)}t/{i['slug']}.html"
    purl=lambda p,d:f"{rel(d)}person/{p['slug']}.html"
    gurl=lambda s,d:f"{rel(d)}genre/{s}.html"
    def tile(i,d,big=False):
        return f'<div class="f-tile{" f-tile-big" if big else ""}"><img src="{IMG}{"w500" if big else "w342"}{i["poster"]}" alt="بوستر {E(name(i))}" loading="{"eager" if big else "lazy"}">'+(f'<span class="f-badge">★ {i["rating"]:.1f}</span>' if i['rating'] and i['votes']>=20 else '')+'</div>'
    def card(i,d,note=''):
        return f'<a class="f-card" href="{turl(i,d)}">{tile(i,d)}<span class="f-card-name" dir="auto">{E(name(i))}</span><span class="f-card-meta">{kindAr(i)} · {i["year"]}{" · "+E(note) if note else ""}</span></a>'
    def row(title,sub,lst,d,notef=None):
        return f'<section class="f-section"><div class="f-section-head"><h2>{title}</h2><span>{sub}</span></div><div class="f-row">'+''.join(card(i,d,notef(i) if notef else '') for i in lst[:16])+'</div></section>'
    def chips(gs,d): return ''.join(f'<a class="btn" href="{gurl(s,d)}">{E(a)}</a>' for s,a in dict.fromkeys(gs) if s in gen)
    # title pages
    def mk_title(i):
        return (f"{name(i)} ({i['t']}, {i['year']}) - {kindAr(i)} | Film 1111" if i['ar'] else f"{i['t']} ({i['year']}) - {kindAr(i)} | Film 1111")
    from collections import Counter
    dup=Counter(mk_title(i) for i in items)
    for i in items:
        d=1;n=name(i);en=i['t'];path=f"t/{i['slug']}.html"
        title=mk_title(i)
        if dup[title]>1: title=title.replace(f"{i['year']}",i['date'],1)
        cn=', '.join(a['n'] for a in i['cast'][:3])
        desc=(f"{n} ({en}). " if i['ar'] else f"{en}. ")+(trunc(i['ov'])+' ' if i['ov'] else '')+(f"بطولة {cn}. " if cn else '')+f"{kindAr(i)} {i['year']}"+(f"، تقييم TMDB {i['rating']:.1f}/10" if i['rating'] and i['votes']>=20 else '')+'.'
        ld={"@context":"https://schema.org","@type":"Movie" if i['k']=='f' else "TVSeries","name":en,"datePublished":i['date'],"image":IMG+'w500'+i['poster'],"url":(f"{SITE}/{path}" if SITE else path),"genre":[GENEN.get(x,x) for x,_ in i['gens']]}
        if i['ar']: ld['alternateName']=i['ar']
        if i['ov']: ld['description']=i['ov']
        if i['dirs']: ld['director' if i['k']=='f' else 'creator']=[{"@type":"Person","name":a['n']} for a in i['dirs']]
        if i['cast']: ld['actor']=[{"@type":"Person","name":a['n']} for a in i['cast'][:10]]
        def plink(a):
            p=people.get(a['id']); return f'<a href="{purl(p,d)}" dir="ltr">{E(a["n"])}</a>' if p else f'<span dir="ltr">{E(a["n"])}</span>'
        def cpl(a):
            p=people.get(a['id']); hr=purl(p,d) if p else f'{rel(d)}person.html#{a["id"]}'
            im=f'<img src="{IMG}w92{a["pp"]}" alt="" width="48" height="48" loading="lazy">' if a.get('pp') else '<span class="ph"></span>'
            return f'<li><a href="{hr}">{im}<span><b dir="ltr">{E(a["n"])}</b>'+(f'<small dir="ltr">{E(a["ch"])}</small>' if a.get('ch') else '')+'</span></a></li>'
        desc=desc+(' Trailer, cast and where to watch.' if i['k']=='f' else ' Trailer, cast, seasons and where to watch.')
        ogx=f'<meta property="og:image" content="{IMG}w500{i["poster"]}"><meta property="og:url" content="{(SITE+"/"+path) if SITE else path}"><meta name="twitter:image" content="{IMG}w500{i["poster"]}">\n'
        kws=', '.join(dict.fromkeys([x for x in (n,en,f'مشاهدة {n}',f'{en} trailer',f'{en} cast',f'where to watch {en}',f'{kindAr(i)} {n}',f'{en} {i["year"]}') if x]))
        bcl={"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":[{"@type":"ListItem","position":1,"name":"Film 1111","item":(SITE+'/' if SITE else 'index.html')},{"@type":"ListItem","position":2,"name":kindAr(i),"item":(SITE+'/browse.html' if SITE else 'browse.html')},{"@type":"ListItem","position":3,"name":n,"item":(f"{SITE}/{path}" if SITE else path)}]}
        page=head(title,desc,d,path,ogx+f'<meta name="keywords" content="{E(kws)}">\n<script type="application/ld+json">'+json.dumps(ld,ensure_ascii=False).replace('</','<\\/')+'</script>\n<script type="application/ld+json">'+json.dumps(bcl,ensure_ascii=False).replace('</','<\\/')+'</script>\n')+top(d)
        page+=f'<nav class="crumbs" aria-label="مسار"><a href="{rel(d)}index.html">الرئيسية</a> › {kindAr(i)} › {E(n)}</nav>'
        page+=f'<section class="f-detail{" bd" if i.get("bd") else ""}"'+(f' style="--bdi:url({IMG}w780{i["bd"]})"' if i.get('bd') else '')+f'>{tile(i,d,True)}<div class="f-detail-info"><h1 dir="auto">{E(n)}</h1>'
        if i['ar']: page+=f'<p class="f-sub" dir="ltr">{E(en)} ({i["year"]})</p>'
        if i['rating'] and i['votes']>=20: page+=f'<p class="f-rate">★ {i["rating"]:.1f} / 10 <small>({num(i["votes"])} تقييم على TMDB)</small></p>'
        page+=f'<div class="f-chips">{chips(i["gens"],d)}</div><div class="f-actions"><a class="btn primary" target="_blank" rel="noopener" href="{yt(en+" "+i["year"])}">ابحث عن الإعلان على يوتيوب</a><a class="btn" target="_blank" rel="noopener" href="https://www.themoviedb.org/{i["kind"]}/{i["tid"]}">TMDB</a></div></div></section>'
        if ACC: page+=f'<div class="acct" data-k="{i["kind"]}-{i["tid"]}"><small>...</small></div>'
        _w=i.get('wp')
        if _w and _w.get('flatrate') and any(p.get('l') for p in _w['flatrate']):
            page+='<p class="prov"><span>'+bi('متاح للاشتراك على','Streaming on')+f' ({_w["reg"]}):</span>'+''.join(f'<img src="{IMG}w92{p["l"]}" alt="{E(p["n"])}" title="{E(p["n"])}" width="30" height="30" loading="lazy">' for p in _w['flatrate'][:5] if p.get('l'))+'</p>'
        page+=f'<div id="tm" hidden data-k="{i["k"]}" data-rt="{i["runtime"] or 0}" data-ep="{i["eps"] or 0}" data-t="{E(name(i))}" data-r="{i["rating"] if i["votes"]>=20 else 0:.1f}" data-y="{i["year"]}"></div>'
        page+='<section class="f-section"><div class="f-section-head"><h2>القصة</h2>'+('<span>الوصف متوفر بالإنجليزية فقط</span>' if i['ov_lang']=='en' and i['ov'] else '')+'</div>'+(f'<p class="syn" data-en="{E(i["ov_en"] or i["ov"])}" {"lang=en dir=ltr" if i["ov_lang"]=="en" else ""}>{E(i["ov"])}</p>' if i['ov'] else '<p class="syn">لا يوجد وصف متوفر لهذا العمل بعد.</p>')+'</section>'
        if i['yt']:
            page+=f'<section class="f-section"><div class="f-section-head"><h2>الإعلان الرسمي</h2><span>فيديو يوتيوب</span></div><div class="vid"><iframe src="https://www.youtube-nocookie.com/embed/{i["yt"]}" title="الإعلان الرسمي: {E(en)}" loading="lazy" referrerpolicy="strict-origin-when-cross-origin" allow="encrypted-media; picture-in-picture; fullscreen" allowfullscreen></iframe></div><p class="f-sub2"><a href="https://www.youtube.com/watch?v={i["yt"]}" target="_blank" rel="noopener" style="text-decoration:underline">إذا لم يعمل الفيديو، افتحه على يوتيوب</a></p></section>'
        else:
            page+=f'<section class="f-section"><div class="f-section-head"><h2>الإعلان</h2></div><p class="syn">لم نجد إعلانا رسميا مرتبطا بهذا العمل. <a href="{yt(en+" "+i["year"])}" target="_blank" rel="noopener" style="text-decoration:underline">ابحث عن الإعلان على يوتيوب</a></p></section>'
        if i.get('imgs'):
            page+='<section class="f-section"><div class="f-section-head"><h2>'+bi('صور من العمل','Stills')+'</h2><span>'+bi('من TMDB','from TMDB')+'</span></div><div class="gal">'+''.join(f'<a href="{IMG}w1280{g}" target="_blank" rel="noopener"><img src="{IMG}w300{g}" alt="{E(en)}" width="300" height="169" loading="lazy"></a>' for g in i['imgs'])+'</div></section>'
        w=i.get('wp'); wpa=i.get('wpa') or {}
        if wpa:
            lab={'flatrate':'اشتراك','rent':'إيجار','buy':'شراء'}
            st=''
            if w and w.get('link','').startswith('https://www.themoviedb.org/'):
                st=''.join(f'<p class="syn"><b>{lab[k]}:</b> '+' · '.join(E(p['n']) for p in w[k])+'</p>' for k in ('flatrate','rent','buy') if w.get(k))+f'<p class="f-sub2"><a href="{E(w["link"])}" target="_blank" rel="noopener" style="text-decoration:underline">كل الخيارات على TMDB</a> · البيانات من JustWatch</p>'
            page+='<section class="f-section" id="wps"><div class="f-section-head"><h2>أين تشاهده</h2><span><select id="wpc" aria-label="اختر البلد" style="font:inherit;padding:4px 10px;border-radius:999px;background:#121212;color:#fff;border:1px solid #444"></select></span></div><div id="wpb">'+st+'</div><script type="application/json" id="wpd">'+json.dumps(wpa,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')+'</script></section>'
        facts=[('النوع',E(kindAr(i))),('تاريخ الصدور' if i['k']=='f' else 'تاريخ أول عرض',E(i['date']))]
        if i['dirs']: facts.append(('الإخراج' if i['k']=='f' else 'المنشئ','، '.join(plink(a) for a in i['dirs'])))
        if i['runtime']: facts.append(('المدة' if i['k']=='f' else 'مدة الحلقة',f"{i['runtime']} دقيقة"))
        if i['seasons']: facts.append(('المواسم',str(i['seasons'])))
        if i['eps']: facts.append(('الحلقات',str(i['eps'])))
        if i.get('comment'): page+=f'<div class="mybox"><b>رأي Film 1111:</b> {E(i["comment"])}</div>'
        page+='<dl class="facts">'+''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k,v in facts)+'</dl>'
        if i['cast']:
            page+='<section class="f-section"><div class="f-section-head"><h2>الممثلون</h2><span>من TMDB</span></div><ul class="castg">'+''.join(cpl(a) for a in i['cast'])+'</ul></section>'
        if i.get('pco'):
            page+='<section class="f-section"><div class="f-section-head"><h2>'+bi('الشركات المنتجة','Production companies')+'</h2><span>'+bi('من TMDB','from TMDB')+'</span></div><div class="f-chips">'+''.join((f'<a class="btn cmpc" href="{rel(d)}company/{comp[c[0]]["slug"]}.html">'+(f'<img src="{IMG}w92{c[2]}" alt="" height="18" loading="lazy">' if c[2] else '')+f'{E(c[1])}</a>') if c[0] in comp else f'<span class="btn cmpc">{E(c[1])}</span>' for c in i['pco'])+'</div></section>'
        gs={s for s,_ in i['gens']}
        sim=[byid[(i['kind'],r)] for r in i['recs'] if (i['kind'],r) in byid and byid[(i['kind'],r)]['slug']!=i['slug']][:12]
        src='توصيات TMDB'
        if len(sim)<6:
            more=sorted([x for x in items if x['slug']!=i['slug'] and x['k']==i['k'] and gs&{s for s,_ in x['gens']} and x not in sim],key=lambda x:-x['score'])
            sim=(sim+more)[:12]; src='توصيات TMDB ومن نفس النوع'
        page+=row('أفلام مشابهة' if i['k']=='f' else 'مسلسلات مشابهة',src,sim,d)+foot(d)
        open(f"{OUT}/{path}",'w').write(page)
    # person pages
    for p in people.values():
        d=1;path=f"person/{p['slug']}.html"
        ts=[byslug[x] for x in dict.fromkeys(p['dir']+p['act'])]; ts.sort(key=lambda x:-x['score'])
        roles=(['مخرج'] if p['dir'] else [])+(['ممثل'] if p['act'] else [])
        if not roles: roles=['ممثل']
        title=f"{p['n']} - {' و'.join(roles)}: أفلام ومسلسلات | Film 1111"
        desc=f"{p['n']} ({' و'.join(roles)}). أعمال على Film 1111: "+', '.join(name(t) for t in ts[:4])+(' وغيرها' if len(ts)>4 else '')+'. بيانات TMDB.'
        page=head(title,desc,d,path,'<script type="application/ld+json">'+json.dumps({"@context":"https://schema.org","@type":"Person","name":p['n'],**({'birthDate':PD[p['id']]['bd']} if PD.get(p['id']) and PD[p['id']]['bd'] else {}),**({'deathDate':PD[p['id']]['dd']} if PD.get(p['id']) and PD[p['id']]['dd'] else {}),**({'award':[l[0] for l,y in PD[p['id']]['aw'][:10]]} if PD.get(p['id']) and PD[p['id']]['aw'] else {})},ensure_ascii=False)+'</script>\n')+top(d)
        page+=f'<nav class="crumbs" aria-label="مسار"><a href="{rel(d)}index.html">الرئيسية</a> › {E(p["n"])}</nav><section class="f-section"><div class="f-person">'+(f'<img src="{IMG}w185{p["pp"]}" alt="{E(p["n"])}" loading="lazy">' if p['pp'] else '')+f'<div><h1 class="h1" dir="ltr">{E(p["n"])}</h1><p class="f-sub2">{" · ".join(roles)} · {len(ts)} عنوان على Film 1111</p></div></div>'
        page+=pinfo(p,ts,d)
        if p['dir']: page+='<h2 class="h2">أخرج أو أنشأ</h2><div class="f-grid">'+''.join(card(byslug[x],d) for x in p['dir'])+'</div>'
        if p['act']: page+='<h2 class="h2">شارك كممثل في</h2><div class="f-grid">'+''.join(card(byslug[x],d) for x in p['act'])+'</div>'
        page+='</section>'+foot(d)
        open(f"{OUT}/{path}",'w').write(page)
    # genre pages
    for s,g in gen.items():
        d=1;path=f"genre/{s}.html";lst=g['items'][:120]
        title=f"{g['ar']}: أفضل أفلام ومسلسلات {g['ar']} | Film 1111"
        desc=f"{len(g['items'])} عمل من نوع {g['ar']} مع القصة والإعلان والممثلين: "+'، '.join(name(i) for i in lst[:4])+'.'
        page=head(title,desc,d,path)+top(d)+f'<section class="f-section"><div class="f-section-head"><h1 class="h1">{E(g["ar"])}</h1><span>{len(g["items"])} عنوان</span></div><div class="f-grid">'+''.join(card(i,d) for i in lst)+'</div></section>'+foot(d)
        open(f"{OUT}/{path}",'w').write(page)
    # picks pages
    def lcard(L,d):
        return f'<a class="lcard" href="{rel(d)}list/{L["slug"]}.html"><div class="lcol">'+''.join(f'<img src="{IMG}w185{x["poster"]}" alt="" loading="lazy">' for x in L['items'][:4])+f'</div><b>{E(L["ar"])}</b><small>{len(L["items"])} عنوان</small></a>'
    os.makedirs(OUT+'/list')
    for L in LISTS:
        d=1;path=f"list/{L['slug']}.html"
        title=f"{L['ar']} | اختيارات Film 1111"
        desc=L['intro']+' '+'، '.join(name(i) for i in L['items'][:4])+'.'
        page=head(title,desc,d,path)+top(d)+f'<nav class="crumbs" aria-label="مسار"><a href="{rel(d)}index.html">الرئيسية</a> › <a href="{rel(d)}choices.html">اختيارات Film 1111</a> › {E(L["ar"])}</nav><section class="f-section"><h1 class="h1">{E(L["ar"])}</h1><p class="intro">{E(L["intro"])} الاختيار تلقائي حسب بيانات TMDB وتتجدد القائمة يوميا.</p><div class="f-grid">'+''.join('<div class="lcell">'+card(i,d)+(f'<p class="cmt">{E(i["comment"])}</p>' if i.get('comment') else '')+'</div>' for i in L['items'])+'</div></section>'+foot(d)
        open(f"{OUT}/{path}",'w').write(page)
    d=0
    page=head('اختيارات Film 1111: قوائم أفلام ومسلسلات مختارة','قوائم مختارة: أفضل أفلام الغموض، مسلسلات تنسيك الوقت، جواهر مخفية وغيرها، حسب تقييمات TMDB.',0,'choices.html')+top(0)+'<section class="f-section"><h1 class="h1">اختيارات Film 1111</h1><p class="intro">قوائم مختارة من الكتالوج حسب تقييمات TMDB وعدد المقيّمين. تتجدد يوميا.</p><div class="lgrid">'+''.join(lcard(L,0) for L in LISTS)+'</div></section>'+foot(0)
    open(OUT+'/choices.html','w').write(page)

    # ---------- stage 8: best-of pages ----------
    CN={'US':('الولايات المتحدة','United States'),'GB':('بريطانيا','United Kingdom'),'FR':('فرنسا','France'),'DE':('ألمانيا','Germany'),'IT':('إيطاليا','Italy'),'ES':('إسبانيا','Spain'),'JP':('اليابان','Japan'),'KR':('كوريا الجنوبية','South Korea'),'IN':('الهند','India'),'CN':('الصين','China'),'EG':('مصر','Egypt'),'TR':('تركيا','Turkey'),'CA':('كندا','Canada'),'AU':('أستراليا','Australia'),'MX':('المكسيك','Mexico'),'BR':('البرازيل','Brazil'),'RU':('روسيا','Russia'),'SE':('السويد','Sweden'),'DK':('الدنمارك','Denmark'),'NO':('النرويج','Norway'),'PL':('بولندا','Poland'),'NL':('هولندا','Netherlands'),'AR':('الأرجنتين','Argentina'),'TH':('تايلاند','Thailand'),'HK':('هونغ كونغ','Hong Kong'),'LB':('لبنان','Lebanon'),'SY':('سوريا','Syria'),'MA':('المغرب','Morocco'),'DZ':('الجزائر','Algeria'),'TN':('تونس','Tunisia'),'SA':('السعودية','Saudi Arabia'),'AE':('الإمارات','UAE'),'IE':('أيرلندا','Ireland'),'NZ':('نيوزيلندا','New Zealand'),'BE':('بلجيكا','Belgium'),'ID':('إندونيسيا','Indonesia'),'IR':('إيران','Iran')}
    bi2=lambda a,e:f'<span class="ar-only">{E(a)}</span><span class="en-only">{E(e)}</span>'
    os.makedirs(OUT+'/best',exist_ok=True)
    def ranked_pool(pred,minv=300):
        return sorted([i for i in items if i['votes']>=minv and i['rating'] and pred(i)],key=lambda x:(-x['rating'],-x['votes']))
    BEST=[]
    def bestpage(slug_,ar,en,lst,group):
        if len(lst)<10: return
        lst=lst[:50]; d=1; path=f'best/{slug_}.html'
        title=f"أفضل أفلام ومسلسلات {ar} | Best {en} movies and series | Film 1111"
        desc=f"قائمة أفضل أفلام ومسلسلات {ar} حسب تقييمات TMDB: "+'، '.join(name(x) for x in lst[:5])+f". Best {en} movies and TV series ranked by TMDB user ratings."
        ld={"@context":"https://schema.org","@type":"ItemList","name":f"Best {en}","itemListElement":[{"@type":"ListItem","position":n+1,"url":(f"{SITE}/t/{x['slug']}.html" if SITE else f"t/{x['slug']}.html"),"name":x['t']} for n,x in enumerate(lst)]}
        kw=f"أفضل أفلام {ar}, أفضل مسلسلات {ar}, best {en} movies, best {en} series, top rated {en}"
        page=head(title,desc,d,path,f'<meta name="keywords" content="{E(kw)}">\n<script type="application/ld+json">'+json.dumps(ld,ensure_ascii=False).replace('</','<\\/')+'</script>\n')+top(d)
        page+=f'<nav class="crumbs" aria-label="مسار"><a href="{rel(d)}index.html">الرئيسية</a> › <a href="{rel(d)}best.html">{bi2("الأفضل","Best of")}</a> › {bi2(ar,en)}</nav><section class="f-section"><h1 class="h1">{bi2("أفضل أفلام ومسلسلات "+ar,"Best "+en+" movies and series")}</h1><p class="intro">{bi2("مرتبة حسب تقييم مستخدمي TMDB (للأعمال التي لها 300 تقييم أو أكثر). تتجدد يوميا.","Ranked by TMDB user rating (titles with 300+ votes). Updated daily.")}</p><div class="f-grid">'+''.join(card(x,d,f'#{n+1}') for n,x in enumerate(lst))+'</div></section>'+foot(d)
        open(f"{OUT}/{path}",'w').write(page); BEST.append((group,slug_,ar,en,len(lst)))
    for y in sorted({int(i['year']) for i in items},reverse=True):
        bestpage(f'year-{y}',str(y),str(y),ranked_pool(lambda i,y=y:int(i['year'])==y,200),'year')
    for gs,g in gen.items():
        bestpage(f'genre-{gs}',g['ar'],g['en'],ranked_pool(lambda i,gs=gs:any(x==gs for x,_ in i['gens'])),'genre')
        for dec in range(1950,TODAY.year+1,10):
            bestpage(f'genre-{gs}-{dec}s',f"{g['ar']} في {dec}s",f"{g['en']} of the {dec}s",ranked_pool(lambda i,gs=gs,dec=dec:any(x==gs for x,_ in i['gens']) and dec<=int(i['year'])<dec+10,150),'gdec')
    for cc,(car,cen) in CN.items():
        bestpage(f'country-{cc.lower()}',car,cen,ranked_pool(lambda i,cc=cc:cc in i.get('cc',[]),200),'country')
    def blinks(grp,lab_ar,lab_en):
        L=[b for b in BEST if b[0]==grp]
        if not L: return ''
        return f'<h2 class="h2">{bi2(lab_ar,lab_en)}</h2><div class="pills">'+''.join(f'<a href="best/{b[1]}.html">{bi2(b[2],b[3])}</a>' for b in L)+'</div>'
    hub=head('الأفضل: أفضل أفلام ومسلسلات حسب السنة والنوع والبلد | Best movies and series by year, genre and country | Film 1111','أفضل الأفلام والمسلسلات حسب السنة والنوع والبلد وفق تقييمات TMDB. Best movies and series by year, genre and country.',0,'best.html')+top(0)
    hub+=f'<section class="f-section"><h1 class="h1">{bi2("الأفضل","Best of")}</h1><p class="intro">{bi2("اختر سنة أو نوعا أو بلدا لترى أفضل الأعمال.","Pick a year, genre or country to see the best titles.")}</p>'+blinks('year','حسب السنة','By year')+blinks('genre','حسب النوع','By genre')+blinks('country','حسب البلد','By country')+blinks('gdec','النوع حسب العقد','Genre by decade')+'</section>'+foot(0)
    open(OUT+'/best.html','w').write(hub)
    print('best pages',len(BEST),flush=True)
    # ---------- stage 9: production companies ----------
    os.makedirs(OUT+'/company',exist_ok=True)
    CL=sorted(comp.values(),key=lambda c:(-len(c['items']),c['n']))
    for c in CL:
        d=1; path=f"company/{c['slug']}.html"; pool=c['items'][:60]
        title=f"{c['n']}: أفلام ومسلسلات الشركة | {c['n']} movies and series | Film 1111"
        desc=f"{c['n']}: "+'، '.join(name(x) for x in pool[:5])+f". {len(c['items'])} "+'عمل على Film 1111. بيانات TMDB.'
        lg=f'<img src="{IMG}w185{c["lg"]}" alt="{E(c["n"])}" style="background:#fff;border-radius:10px;padding:8px;max-height:80px;max-width:200px;object-fit:contain">' if c['lg'] else ''
        page=head(title,desc,d,path)+top(d)+f'<nav class="crumbs" aria-label="مسار"><a href="{rel(d)}index.html">الرئيسية</a> › <a href="{rel(d)}companies.html">{bi2("الشركات","Companies")}</a> › {E(c["n"])}</nav><section class="f-section"><div style="display:flex;gap:14px;align-items:center;flex-wrap:wrap">{lg}<h1 class="h1" dir="auto" style="margin:0">{E(c["n"])}</h1></div><p class="intro">{len(c["items"])} {bi2("عمل على Film 1111 من إنتاج هذه الشركة (بيانات TMDB).","titles on Film 1111 produced by this company (TMDB data).")}</p><div class="f-grid">'+''.join(card(x,d) for x in pool)+'</div></section>'+foot(d)
        open(f"{OUT}/{path}",'w').write(page)
    page=head('الشركات المنتجة: استوديوهات الأفلام والمسلسلات | Production companies | Film 1111','تصفح الأفلام والمسلسلات حسب الشركة المنتجة والاستوديو مع الشعار والاسم. Browse movies and series by production company and studio.',0,'companies.html')+top(0)
    page+=f'<section class="f-section"><h1 class="h1">{bi2("الشركات المنتجة","Production companies")}</h1><p class="intro">{bi2("اختر شركة لترى أعمالها. البيانات والشعارات من TMDB.","Pick a company to see its titles. Data and logos from TMDB.")} ({len(CL)})</p><p><input id="cmp-q" type="search" placeholder="بحث / Search" style="width:100%;padding:12px;border-radius:12px;border:1px solid #333;background:#111;color:#fff;font:inherit"></p><div class="cmp-grid" id="cmp-g">'
    for c in CL[:2500]:
        lg=f'<img src="{IMG}w185{c["lg"]}" alt="" loading="lazy">' if c['lg'] else '<span class="ph"></span>'
        page+=f'<a class="cmp-i" href="company/{c["slug"]}.html" data-n="{E(c["n"].lower())}">{lg}<b dir="auto">{E(c["n"])}</b><small>{len(c["items"])}</small></a>'
    page+='</div><script>(function(){var q=document.getElementById("cmp-q"),g=document.getElementById("cmp-g").children;q.oninput=function(){var v=q.value.trim().toLowerCase();for(var i=0;i<g.length;i++)g[i].style.display=(!v||g[i].dataset.n.indexOf(v)>-1)?"":"none"}})();</script></section>'+foot(0)
    open(OUT+'/companies.html','w').write(page)
    # ---------- stage 8: Arabic section ----------
    os.makedirs(OUT+'/arabic',exist_ok=True)
    ARC={'EG','SA','AE','KW','QA','BH','OM','DZ','MA','TN','LY','LB','SY','JO','IQ','PS','SD','YE'}
    LANGN={'ar':'عربي','tr':'تركي','en':'إنجليزي','fr':'فرنسي','es':'إسباني','hi':'هندي','ko':'كوري','ja':'ياباني','de':'ألماني','it':'إيطالي','ru':'روسي','fa':'فارسي','zh':'صيني'}
    SETS=[('arab','محتوى عربي','Arabic content','أفلام ومسلسلات عربية من كل الدول.','Arabic movies and series from all countries.',lambda i:i['ol']=='ar' or bool(set(i['cc'])&ARC)),
      ('egypt','مصري','Egyptian','أفلام ومسلسلات مصرية.','Egyptian movies and series.',lambda i:'EG' in i['cc']),
      ('gulf','خليجي','Gulf','أعمال من السعودية والإمارات والكويت وقطر والبحرين وعُمان.','Titles from Saudi Arabia, the UAE, Kuwait, Qatar, Bahrain and Oman.',lambda i:bool(set(i['cc'])&{'SA','AE','KW','QA','BH','OM'})),
      ('maghreb','مغاربي','Maghreb','أعمال من الجزائر والمغرب وتونس وليبيا.','Titles from Algeria, Morocco, Tunisia and Libya.',lambda i:bool(set(i['cc'])&{'DZ','MA','TN','LY'})),
      ('algeria','جزائري','Algerian','أفلام ومسلسلات جزائرية.','Algerian movies and series.',lambda i:'DZ' in i['cc']),
      ('levant','شامي وعراقي','Levant and Iraq','أعمال من سوريا ولبنان والأردن وفلسطين والعراق.','Titles from Syria, Lebanon, Jordan, Palestine and Iraq.',lambda i:bool(set(i['cc'])&{'LB','SY','JO','PS','IQ'})),
      ('turkish','تركي','Turkish','أفلام ومسلسلات تركية. التفاصيل بالعربية من TMDB عندما تتوفر، وتوفر الدبلجة أو الترجمة يظهر في خدمات المشاهدة القانونية.','Turkish movies and series. Arabic details from TMDB when available. Dubbing and subtitle availability shows in the legal watch services.',lambda i:i['ol']=='tr' or 'TR' in i['cc'])]
    ARS=[]
    for key,ar,en,ia,ie,pred in SETS:
        pool=[i for i in items if pred(i)]
        if len(pool)<6: continue
        fl=sorted([i for i in pool if i['k']=='f'],key=lambda x:-x['pop'])[:60]; sr=sorted([i for i in pool if i['k']=='s'],key=lambda x:-x['pop'])[:60]
        d=1; path=f'arabic/{key}.html'
        title=f"أفلام ومسلسلات {ar} | {en} movies and series | Film 1111"
        desc=f"{ia} {ie} "+'، '.join(name(x) for x in (fl[:3]+sr[:2]))+'.'
        kw=f"أفلام {ar}, مسلسلات {ar}, {en} movies, {en} series, {en} TV"
        ld={"@context":"https://schema.org","@type":"ItemList","name":en,"itemListElement":[{"@type":"ListItem","position":n+1,"url":(f"{SITE}/t/{x['slug']}.html" if SITE else f"t/{x['slug']}.html"),"name":x['t']} for n,x in enumerate((fl+sr)[:50])]}
        page=head(title,desc,d,path,f'<meta name="keywords" content="{E(kw)}">\n<script type="application/ld+json">'+json.dumps(ld,ensure_ascii=False).replace('</','<\\/')+'</script>\n')+top(d)
        page+=f'<nav class="crumbs" aria-label="مسار"><a href="{rel(d)}index.html">الرئيسية</a> › <a href="{rel(d)}arabic.html">{bi2("محتوى عربي","Arabic content")}</a> › {bi2(ar,en)}</nav><section class="f-section"><h1 class="h1">{bi2("أفلام ومسلسلات "+ar,en+" movies and series")}</h1><p class="intro">{bi2(ia,ie)}</p>'
        if fl: page+=f'<h2 class="h2">{bi2("أفلام","Movies")}</h2><div class="f-grid">'+''.join(card(x,d,LANGN.get(x['ol'],'')) for x in fl)+'</div>'
        if sr: page+=f'<h2 class="h2">{bi2("مسلسلات","Series")}</h2><div class="f-grid">'+''.join(card(x,d,LANGN.get(x['ol'],'')) for x in sr)+'</div>'
        page+=f'<p class="src">{bi2("اللغة الأصلية والدول من بيانات TMDB. لا يوفر TMDB معلومات الدبلجة أو الترجمة، فاستعمل قسم أين تشاهده في صفحة كل عمل.","Original language and countries come from TMDB. TMDB has no dubbing or subtitle data, so use the Where to watch section on each title page.")}</p></section>'+foot(d)
        open(f"{OUT}/{path}",'w').write(page); ARS.append((key,ar,en,ia,ie,fl[:12]+sr[:0],len(pool)))
    pa=head('محتوى عربي: أفلام ومسلسلات عربية ومصرية وخليجية ومغاربية وجزائرية وتركية | Arabic movies and series | Film 1111','تصفح الأفلام والمسلسلات العربية والمصرية والخليجية والمغاربية والجزائرية والشامية والتركية بالتفصيل من TMDB. Browse Arabic, Egyptian, Gulf, Maghreb, Algerian, Levant and Turkish movies and series.',0,'arabic.html','<meta name="keywords" content="أفلام عربية, مسلسلات عربية, أفلام مصرية, مسلسلات خليجية, مسلسلات جزائرية, مسلسلات تركية, Arabic movies, Egyptian series, Turkish series">\n')+top(0)
    pa+=f'<section class="f-section"><h1 class="h1">{bi2("محتوى عربي","Arabic content")}</h1><p class="intro">{bi2("اختر البلد أو اللغة. البيانات من TMDB وتتجدد يوميا.","Pick a country or language. Data from TMDB, updated daily.")}</p>'
    for key,ar,en,ia,ie,pv,n in ARS:
        pa+=f'<div class="sh"><h2><a href="arabic/{key}.html">{bi2(ar,en)}</a></h2><a href="arabic/{key}.html">&#8250;</a></div><p class="ss">{bi2(ia,ie)} ({n})</p><div class="f-row">'+''.join(card(x,0) for x in pv)+'</div>'
    pa+='</section>'+foot(0)
    open(OUT+'/arabic.html','w').write(pa)
    print('arabic sets',[(k[0],k[6]) for k in ARS],flush=True)
    # ---------- stage 8: upcoming ----------
    upc={}
    for r in pmap(lambda pg:get('/movie/upcoming',page=pg,language='en-US'),range(1,7)):
        for x in (r or {}).get('results',[]):
            if x.get('poster_path') and not x.get('adult') and (x.get('release_date') or '')>=TODAY_S: upc[('movie',x['id'])]=dict(k='movie',id=x['id'],t=x.get('title') or '',d=x['release_date'],p=x['poster_path'],o=x.get('overview') or '')
    for r in pmap(lambda pg:get('/discover/tv',page=pg,language='en-US',sort_by='popularity.desc',include_adult='false',**{'first_air_date.gte':TODAY_S}),range(1,4)):
        for x in (r or {}).get('results',[]):
            if x.get('poster_path') and (x.get('first_air_date') or '')>=TODAY_S: upc[('tv',x['id'])]=dict(k='tv',id=x['id'],t=x.get('name') or '',d=x['first_air_date'],p=x['poster_path'],o=x.get('overview') or '')
    ul=sorted(upc.values(),key=lambda x:(x['d'],x['t']))[:90]
    def ucard(x):
        it=byid.get((x['k'],x['id']))
        link=f"t/{it['slug']}.html" if it else f"https://www.themoviedb.org/{x['k']}/{x['id']}"
        ex='' if it else ' target="_blank" rel="noopener"'
        return f'<div class="lcell"><a class="f-card" href="{link}"{ex}><div class="f-tile"><img src="{IMG}w342{x["p"]}" alt="{E(x["t"])}" loading="lazy"></div><span class="f-card-name" dir="auto">{E(x["t"])}</span><span class="f-card-meta" dir="ltr">{x["d"]} · {bi2("مسلسل","Series") if x["k"]=="tv" else bi2("فيلم","Movie")}</span></a><p><button type="button" class="btn rm-btn" data-id="{x["k"]}{x["id"]}" data-t="{E(x["t"])}" data-d="{x["d"]}"></button> <button type="button" class="btn ics-btn" data-t="{E(x["t"])}" data-d="{x["d"]}">{bi2("إضافة للتقويم","Add to calendar")}</button></p></div>'
    pu=head('قريبا: أفلام ومسلسلات قادمة وتنبيهات الصدور | Upcoming movies and series | Film 1111','أفلام ومسلسلات قادمة مع تواريخ الصدور وتذكير. Upcoming movies and series with release dates and reminders. من TMDB.',0,'upcoming.html')+top(0)
    pu+=f'<section class="f-section"><h1 class="h1">{bi2("قريبا","Coming soon")}</h1><p class="intro">{bi2("اضغط ذكرني وسنظهر لك تنبيها عندما تفتح الموقع في يوم الصدور، أو أضف الموعد لتقويمك. التواريخ من TMDB وقد تتغير.","Tap Remind me and we will show an alert when you open the site on release day, or add the date to your calendar. Dates are from TMDB and may change.")}</p><div class="f-grid">'+''.join(ucard(x) for x in ul)+'</div></section>'+foot(0)
    open(OUT+'/upcoming.html','w').write(pu)
    print('upcoming',len(ul),flush=True)
    # ---------- stage 8: compare page ----------
    pc=head('قارن بين فيلمين أو مسلسلين | Compare two movies or series | Film 1111','قارن بين فيلمين أو مسلسلين: التقييم والسنة والمدة والأنواع والمخرج والأبطال. Compare two titles side by side.',0,'compare.html')+top(0)
    pc+=f'<section class="f-section"><h1 class="h1">{bi2("قارن بين عملين","Compare two titles")}</h1><p class="intro">{bi2("اكتب اسم عملين لتقارن بينهما.","Type two titles to compare them.")}</p><div id="pl-compare"></div></section><script src="catalog.js"></script>'+foot(0)
    open(OUT+'/compare.html','w').write(pc)
    # ---------- stage 8: PWA ----------
    import base64
    open(OUT+'/icon-192.png','wb').write(base64.b64decode(ICON192_B64)); open(OUT+'/icon-512.png','wb').write(base64.b64decode(ICON512_B64))
    open(OUT+'/manifest.webmanifest','w').write(json.dumps({"name":"Film 1111","short_name":"Film 1111","description":"أفلام ومسلسلات: القصة والإعلانات والتقييمات | Movies and series","start_url":"./index.html","scope":"./","display":"standalone","background_color":"#000000","theme_color":"#000000","lang":"ar","dir":"rtl","icons":[{"src":"icon-192.png","sizes":"192x192","type":"image/png","purpose":"any"},{"src":"icon-512.png","sizes":"512x512","type":"image/png","purpose":"any"},{"src":"icon-512.png","sizes":"512x512","type":"image/png","purpose":"maskable"}]},ensure_ascii=False))
    open(OUT+'/offline.html','w').write('<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>Film 1111 offline</title><style>body{background:#000;color:#fff;font-family:sans-serif;text-align:center;padding:60px 20px}b{color:#f5c518}</style></head><body><h1><b>Film</b> 1111</h1><p>لا يوجد اتصال بالإنترنت. أعد المحاولة عند عودته.</p><p dir="ltr">You are offline. Try again when you are back online.</p></body></html>')
    open(OUT+'/sw.js','w').write("""var V='f1111-%s',PG='f1111-pages';
var SHELL=['offline.html','style.css','lang.js','play.js','search.js','tmdb.svg','icon-192.png'];
self.addEventListener('install',function(e){self.skipWaiting();e.waitUntil(caches.open(V).then(function(c){return Promise.all(SHELL.map(function(u){return c.add(u).catch(function(){})}))}))});
self.addEventListener('activate',function(e){e.waitUntil(caches.keys().then(function(ks){return Promise.all(ks.filter(function(k){return k!==V&&k!==PG}).map(function(k){return caches.delete(k)}))}).then(function(){return self.clients.claim()}))});
function trim(c){c.keys().then(function(ks){if(ks.length>80)c.delete(ks[0])})}
self.addEventListener('fetch',function(e){var r=e.request;if(r.method!=='GET')return;var u=new URL(r.url);if(u.origin!==location.origin||/sw\\.js$/.test(u.pathname))return;
if(r.mode==='navigate'){e.respondWith(fetch(r).then(function(x){var y=x.clone();caches.open(PG).then(function(c){c.put(r,y);trim(c)});return x}).catch(function(){return caches.match(r).then(function(m){return m||caches.match('offline.html')})}));return}
if(/\\.(js|css|svg|png|webmanifest)$/.test(u.pathname)&&!/(auth|supabase)\\.js$/.test(u.pathname)){e.respondWith(caches.open(V).then(function(c){return c.match(r).then(function(m){var f=fetch(r).then(function(x){if(x.ok)c.put(r,x.clone());return x}).catch(function(){return m});return m||f})}))}});
""" % TODAY_S)
    if ACC:
        tdata={f"{i['kind']}-{i['tid']}":[name(i),i['slug'],i['poster'],kindAr(i)+' '+i['year']] for i in items}
        open(OUT+'/mylist-data.js','w').write('window.FILM_TITLES='+json.dumps(tdata,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')+';')
        open(OUT+'/mylist.html','w').write(head('قائمتي | Film 1111','قائمتي وتقييماتي على Film 1111.',0,'mylist.html','<meta name="robots" content="noindex">\n')+top(0)+'<h1 class="h1">قائمتي</h1><div id="mylist"><p>جارٍ التحميل...</p></div><script src="mylist-data.js"></script>'+foot(0))
    # privacy + terms
    contact_html=(f'عبر البريد: <a href="mailto:{CONTACT}">{CONTACT}</a>' if CONTACT else (f'عبر صفحة المستودع على GitHub: <a href="https://github.com/{gh}" rel="noopener">github.com/{gh}</a>' if gh else 'عبر الجهة المشغلة للموقع'))
    stats0=('<li>إذا كتبت تعليقا نحفظ نصه واسمك المعروض وتاريخه وحسابك، ويمكنك حذفه بنفسك. التعليقات المبلغ عنها 3 مرات تُخفى تلقائيا، وقد نحذف ما يخالف الشروط.</li><li>التذكيرات بالأفلام القادمة تُحفظ في متصفحك فقط.</li><li>نقاطك وشاراتك وقوائمك ونتائج الأسئلة تُحفظ في متصفحك فقط. إذا أرسلت نقاطك للوحة المتصدرين نحفظ اسمك المستعار ونقاطك فقط.</li><li>بعض معلومات الأشخاص (الجوائز) من Wikidata ضمن ترخيص CC0.</li>')
    stats=stats0+('<li>نستعمل GoatCounter لعدّ الزيارات فقط: أرقام مجمعة للصفحات والدولة والمتصفح، بلا كوكيز، ولا نحفظ ولا نرى عنوان IP.</li>' if GC else '<li>لا نستعمل أي أداة لقياس الزيارات.</li>')
    legal_note='<p><small>صفحة عامة وليست استشارة قانونية.</small></p>'
    if ACC:
        ACC_P='<li>التسجيل اختياري، بحساب Google أو بالبريد وكلمة السر. نحفظ بريدك واسمك وقائمتك وتقييماتك لدى خدمة Supabase، وكلمة السر تُحفظ مشفّرة ولا نراها. لا نبيعها ولا نشاركها ولا نستعملها للإعلانات.</li><li>يحفظ متصفحك رمز الدخول (وليس كوكيز إعلانية) لتبقى مسجلة. لحذف حسابك وكل بياناتك افتحي صفحة قائمتي واضغطي "حذف حسابي وبياناتي".</li>'
        ACC_T='<li>Film 1111 موقع غير تجاري، بلا إعلانات ولا أرباح. التسجيل اختياري ومجاني ويمكن حذفه في أي وقت، ويُمنع استعمال الموقع بطريقة تضر به أو بمستخدميه.</li>'
    else:
        ACC_P='<li>لا حسابات ولا تسجيل، ولا نطلب منك أي بيانات شخصية. الموقع لا يضع كوكيز.</li>'
        ACC_T='<li>Film 1111 موقع غير تجاري، بلا إعلانات ولا أرباح، ولا توجد حسابات.</li>'
    priv=f'''<section class="f-section legal"><h1 class="h1">سياسة الخصوصية</h1>
<ul>{ACC_P}
{stats}
<li>الصور تُحمَّل من خوادم TMDB، والإعلانات التشويقية من يوتيوب، والموقع مستضاف على GitHub Pages. هذه الجهات قد ترى عنوان IP حسب سياساتها.</li>
<li>للتواصل أو طلب إزالة محتوى: {contact_html}.</li></ul>{legal_note}</section>'''
    terms=f'''<section class="f-section legal"><h1 class="h1">شروط الاستخدام</h1>
<ul>{ACC_T}
<li>بيانات الأفلام من TMDB. الموقع يستعمل TMDB لكنه غير معتمد منه. الصور والإعلانات لأصحابها.</li>
<li>المعلومات تلقائية وقد تحتوي أخطاء، والموقع بلا أي ضمان.</li>
<li>لأصحاب الحقوق: لطلب إزالة محتوى تواصلوا معنا {contact_html}.</li></ul>{legal_note}</section>'''
    for nm,ttl,desc,body in (('privacy','سياسة الخصوصية | Film 1111','سياسة الخصوصية لموقع Film 1111: لا حسابات وما تجمعه أداة الإحصاء.',priv),('terms','شروط الاستخدام | Film 1111','شروط استخدام موقع Film 1111: موقع غير تجاري يعتمد على بيانات TMDB.',terms)):
        open(f'{OUT}/{nm}.html','w').write(head(ttl,desc,0,f'{nm}.html')+top(0)+body+foot(0))
    # home
    d=0
    newest=sorted([i for i in items if (i['kind']=='movie' and i['tid'] in new_m) or (i['kind']=='tv' and i['tid'] in new_t)],key=lambda x:x['date'],reverse=True)
    newest=[i for i in newest if i['date']<=TODAY_S] or newest
    tr=[]
    for k,tid in trend:
        for i in items:
            if i['kind']==k and i['tid']==tid: tr.append(i);break
    films=sorted([i for i in items if i['k']=='f'],key=lambda x:-x['pop']); series=sorted([i for i in items if i['k']=='s'],key=lambda x:-x['pop'])
    top_=sorted([i for i in items if i['votes']>=2000],key=lambda x:(-x['rating'],-x['votes']))
    gtop=sorted(gen.values(),key=lambda g:-len(g['items']))[:14]
    feat=(tr or films)[:6]
    # ---- IMDb-style mobile home sections ----
    tp=TP_RAW
    for x,(_,dd) in zip(tp,pmap(lambda x:fetch_pd(x['id']) if x['id'] not in PD else (x['id'],PD[x['id']]),tp)):
        if dd: PD[x['id']]=dd
    born=BORN_RAW
    def plink2(pid,nm):
        p=people.get(pid)
        return purl(p,0) if p else f'https://www.themoviedb.org/person/{pid}'
    def _agesm(pid):
        d=PD[pid]; a=_age(d['bd'],d['dd'])
        return f'<small>{bi(f"العمر {a} سنة",f"Age {a}")}</small>' if a is not None and not d['dd'] else ''
    def pcard(x,sub=''):
        ex=' target="_blank" rel="noopener"' if x['id'] not in people else ''
        return f'<a class="pp" href="{plink2(x["id"],x["name"])}"{ex}><img src="{IMG}w185{x["profile_path"]}" alt="{E(x["name"])}" loading="lazy"><b dir="ltr">{E(x["name"])}</b>'+(f'<small>{sub}</small>' if sub else '')+(_agesm(x['id']) if x['id'] in PD else '')+'</a>'
    def sh(t,link=None,sub=''):
        return f'<div class="sh"><h2>{t}</h2>'+(f'<a href="{link}">&#8250;</a>' if link else '')+'</div>'+(f'<p class="ss">{sub}</p>' if sub else '')
    def pcd(i):
        return f'<div class="pc"><a href="{turl(i,0)}" class="pbtn" aria-label="أضف إلى قائمتي">+</a><a href="{turl(i,0)}">{tile(i,0)}</a><a class="t" href="{turl(i,0)}" dir="auto">{E(name(i))}</a><span class="f-card-meta">{kindAr(i)} · {i["year"]}</span><br><a class="w" href="{turl(i,0)}">القصة والإعلان</a></div>'
    hero=[i for i in (tr+films) if i.get('bd') and i['yt']][:1] or [i for i in (tr+films) if i.get('bd')][:1]
    hp=''
    if hero:
        i=hero[0]
        hp+=f'<div class="sec"><a class="ft" href="{turl(i,0)}"><span class="bg" style="background-image:url({IMG}w780{i["bd"]})"></span><span class="pl">&#9654;</span><span class="tx"><b dir="auto">{E(name(i))}</b><span>شاهد الإعلان الرسمي</span></span></a>'+f'<div style="margin-top:14px"><a href="browse.html" style="font-weight:700;font-size:20px">تصفح الكل &#8250;</a></div></div>'
    hp+='<div class="pills">'+''.join(f'<a href="genre/{g["slug"]}.html">{E(g["ar"])} &#8250;</a>' for g in gtop[:10])+''.join(f'<a href="list/{L["slug"]}.html">{E(L["ar"] if "ar" in L else L["title"])} &#8250;</a>' for L in LISTS[:3] if ("ar" in L or "title" in L))+'</div>'
    hp+='<div class="pills"><a href="companies.html">الشركات المنتجة &#8250;</a><a href="arabic.html">محتوى عربي &#8250;</a></div>'
    hp+='<div class="sec">'+sh('مميز اليوم','browse.html','أعمال رائجة الآن')+'<div class="f-row">'+''.join(pcd(i) for i in (tr or films)[:12])+'</div></div>'
    if tp: hp+='<div class="sec">'+sh('الأشخاص الرائجون',None,'الأكثر رواجا هذا الأسبوع حسب TMDB')+'<div class="ppl">'+''.join(pcard(x) for x in tp)+'</div></div>'
    wt=sorted([i for i in items if i['votes']>=500],key=lambda x:(-x['rating'],-x['votes']))[:10]
    hp+='<div class="sec">'+sh('ماذا تشاهد','browse.html','توصيات من أعلى الأعمال تقييما')+''.join(f'<div class="lr"><span class="n">{n+1}</span><a class="pb" href="{turl(i,0)}">+</a><a href="{turl(i,0)}"><img src="{IMG}w92{i["poster"]}" alt="" loading="lazy"></a><div><a class="t" href="{turl(i,0)}" dir="auto">{E(name(i))}</a><small>{kindAr(i)} · {i["year"]} · ★ {i["rating"]:.1f}</small></div></div>' for n,i in enumerate(wt))+'</div>'
    up=sorted([i for i in items if i['date']>TODAY_S and i.get('bd')],key=lambda x:x['date'])[:10]
    if up: hp+='<div class="sec">'+sh('قريبا في السينما','browse.html','الإعلانات الرسمية للأعمال القادمة')+'<div class="f-row">'+''.join(f'<div class="cs"><a class="ft" href="{turl(i,0)}"><span class="bg" style="background-image:url({IMG}w500{i["bd"]})"></span><span class="pl" style="width:46px;height:46px;font-size:18px">&#9654;</span></a><p class="d">{E(i["date"])}</p><a href="{turl(i,0)}" dir="auto"><b>{E(name(i))}</b></a></div>' for i in up)+'</div></div>'
    if born: hp+='<div class="sec">'+sh('ولدوا اليوم',None,f'مشاهير ولدوا في {TODAY.day}/{TODAY.month}')+'<div class="ppl">'+''.join(pcard(x,str(TODAY.year-int(x['birthday'][:4]))) for x in born)+'</div></div>'
    HOMEHP=hp
    page=head('Film 1111 - أفلام ومسلسلات: القصة والإعلانات والتقييمات والممثلون','دليل عربي للأفلام والمسلسلات الجديدة والأعلى تقييما: القصة، الإعلان الرسمي، التقييمات، الممثلون والمخرجون. تحديث يومي.',0,'index.html','<meta name="keywords" content="أفلام, مسلسلات, مشاهدة افلام, اين اشاهد, افضل افلام, افضل مسلسلات, تقييم افلام, اعلانات افلام, movies, series, where to watch, trailers, ratings, Film 1111">\n<script type="application/ld+json">'+json.dumps({"@context":"https://schema.org","@type":"WebSite","name":"Film 1111","alternateName":["فيلم 1111","Film1111"],"url":(SITE+'/' if SITE else ''),"inLanguage":["ar","en"]},ensure_ascii=False)+'</script>\n')+top(0)
    page+='<h1 class="h1 sr">Film 1111 - أفلام ومسلسلات</h1>'+HOMEHP
    page+=row('جديد وصل حديثا','أفلام في دور العرض ومسلسلات تُعرض حاليا',newest,0,lambda i:i['date'])
    page+='<section class="f-section"><div class="f-section-head"><h2>اختيارات Film 1111</h2><a class="btn" href="choices.html">كل القوائم</a></div><div class="lgrid">'+''.join(lcard(L,0) for L in LISTS[:4])+'</div></section>'
    page+=row('أفلام رائجة','الأكثر شعبية على TMDB',films,0)
    page+=row('مسلسلات رائجة','الأكثر شعبية على TMDB',series,0)
    page+=row('الأعلى تقييما','تقييم مستخدمي TMDB، لأعمال لها 2000 تقييم أو أكثر',top_,0,lambda i:f"★ {i['rating']:.1f}")
    page+=f'<section class="f-section"><div class="f-section-head"><h2>تصفح حسب النوع</h2></div><div class="f-chips">{chips([(g["slug"],g["ar"]) for g in gtop],0)}</div></section>'+foot(0)
    open(OUT+'/index.html','w').write(page)
    # chart pages: top 250 films, top 250 series, most popular
    def lrow(n,i,extra):
        return f'<div class="lr"><span class="n">{n}</span><a class="pb" href="{turl(i,0)}">+</a><a href="{turl(i,0)}"><img src="{IMG}w92{i["poster"]}" alt="" loading="lazy"></a><div><a class="t" href="{turl(i,0)}" dir="auto">{E(name(i))}</a><small>{kindAr(i)} · {i["year"]} · {extra}</small></div></div>'
    charts=[('charts-top-films','أفضل 250 فيلم','فيلم',sorted([i for i in items if i['k']=='f' and i['votes']>=1000],key=lambda x:(-x['rating'],-x['votes']))[:250],lambda i:f"★ {i['rating']:.1f}"),
            ('charts-top-series','أفضل 250 مسلسل','مسلسل',sorted([i for i in items if i['k']=='s' and i['votes']>=500],key=lambda x:(-x['rating'],-x['votes']))[:250],lambda i:f"★ {i['rating']:.1f}"),
            ('charts-popular','الأكثر شعبية الآن','شعبية',sorted(items,key=lambda x:-x['pop'])[:100],lambda i:f"★ {i['rating']:.1f}" if i['rating'] else '')]
    for slug_,ttl,_,lst,ex in charts:
        tabs='<div class="tabs">'+''.join(f'<a href="{c[0]}.html"'+(' class="on"' if c[0]==slug_ else '')+f'>{c[1]}</a>' for c in charts)+'</div>'
        pg=head(ttl+' | Film 1111',ttl+' على Film 1111 حسب تقييمات TMDB.',0,slug_+'.html')+top(0)+f'<h1 class="h1">{ttl}</h1><p class="ss">حسب تقييمات مستخدمي TMDB</p>'+tabs+''.join(lrow(n+1,i,ex(i)) for n,i in enumerate(lst))+foot(0)
        open(f'{OUT}/{slug_}.html','w').write(pg)
    # lang.js, titles-en.js, tonight.html
    GNd={g['ar']:g['en'] for g in gen.values()}
    UIJ=json.dumps({"الرئيسية": "Home", "اختياراتنا": "Our picks", "تصفح الكل": "Browse all", "الأعلى تقييما": "Top rated", "تواصل معنا": "Contact us", "العب واربح": "Play and earn", "قوائمي": "My lists", "للاقتراحات أو الأخطاء أو طلبات إزالة المحتوى، راسلنا:": "For suggestions, errors or content removal requests, write to us:", "البريد الإلكتروني:": "Email:", "تيليجرام:": "Telegram:", "نرد في أقرب وقت ممكن.": "We reply as soon as we can.", "فهرس الصفحات": "Page index", "ماذا نشاهد الليلة؟": "What to watch tonight", "ابحث باسم فيلم أو مسلسل أو مخرج أو ممثل": "Search a movie, series, director or actor", "بحث": "Search", "أضف إلى قائمتي": "Add to my list", "شاهد الإعلان الرسمي": "Watch the official trailer", "مميز اليوم": "Featured today", "أعمال رائجة الآن": "Trending now", "القصة والإعلان": "Story and trailer", "الأشخاص الرائجون": "Trending people", "الأكثر رواجا هذا الأسبوع حسب TMDB": "Most trending this week on TMDB", "ماذا تشاهد": "What to watch", "توصيات من أعلى الأعمال تقييما": "Picks from the top rated titles", "قريبا في السينما": "Coming soon", "الإعلانات الرسمية للأعمال القادمة": "Official trailers for upcoming titles", "ولدوا اليوم": "Born today", "مشاهير ولدوا في": "Celebrities born on", "جديد وصل حديثا": "New arrivals", "أفلام في دور العرض ومسلسلات تُعرض حاليا": "Movies in theaters and series airing now", "اختيارات Film 1111": "Film 1111 picks", "كل القوائم": "All lists", "عنوان": "titles", "أفلام رائجة": "Trending movies", "مسلسلات رائجة": "Trending series", "الأكثر شعبية على TMDB": "Most popular on TMDB", "تصفح حسب النوع": "Browse by genre", "تقييم مستخدمي TMDB، لأعمال لها 2000 تقييم أو أكثر": "TMDB user rating, titles with 2000+ votes", "عن البيانات.": "About the data.", "الموقع للاستعمال غير التجاري، بدون إعلانات ولا يحقق أي ربح.": "Non-commercial site, no ads, no profit.", "سياسة الخصوصية": "Privacy policy", "شروط الاستخدام": "Terms of use", "موقع مستقل غير تابع لأي قاعدة بيانات أخرى.": "An independent site, not affiliated with any other database.", "أفلام ومسلسلات": "Movies and series", "أفلام": "Movies", "مسلسلات": "Series", "كل التصنيفات": "All genres", "كل السنوات": "All years", "وما بعد": "and later", "قبل": "Before", "الأكثر شعبية": "Most popular", "الأحدث": "Newest", "عرض المزيد": "Show more", "النوع": "Type", "التصنيف": "Genre", "السنة": "Year", "الترتيب": "Sort", "فيلم": "Movie", "مسلسل": "Series", "القصة": "Story", "الإعلان الرسمي": "Official trailer", "الإعلان": "Trailer", "ابحث عن الإعلان على يوتيوب": "Search the trailer on YouTube", "لم نجد إعلانا رسميا مرتبطا بهذا العمل.": "No official trailer found for this title.", "تاريخ الصدور": "Release date", "تاريخ أول عرض": "First air date", "المدة": "Runtime", "مدة الحلقة": "Episode runtime", "دقيقة": "min", "المواسم": "Seasons", "الحلقات": "Episodes", "الإخراج": "Director", "المنشئ": "Creator", "الممثلون": "Cast", "من TMDB": "from TMDB", "أفلام مشابهة": "Similar movies", "مسلسلات مشابهة": "Similar series", "توصيات TMDB ومن نفس النوع": "TMDB recommendations and same genre", "توصيات TMDB": "TMDB recommendations", "تقييم على TMDB": "ratings on TMDB", "شارك كممثل في": "Appeared as actor in", "أخرج أو أنشأ": "Directed or created", "ممثل": "Actor", "مخرج": "Director", "أين تشاهده": "Where to watch", "كل الخيارات على TMDB": "All options on TMDB", "البيانات من JustWatch": "Data from JustWatch", "اشتراك": "Subscription", "إيجار": "Rent", "شراء": "Buy", "أفضل 250 فيلم": "Top 250 movies", "أفضل 250 مسلسل": "Top 250 series", "الأكثر شعبية الآن": "Most popular now", "حسب تقييمات مستخدمي TMDB": "Based on TMDB user ratings", "كل الصفحات": "All pages", "المخرجون والممثلون": "Directors and actors", "الأنواع": "Genres", "كل التقييمات": "All ratings", "الوصف متوفر بالإنجليزية فقط": "Description in English only", "لا يوجد وصف متوفر لهذا العمل بعد.": "No description available yet.", "جواهر مخفية": "Hidden gems", "ليلة ضحك": "Comedy night", "مسلسلات تنسيك الوقت": "Binge-worthy series", "خيال علمي يفتح العقل": "Mind-bending sci-fi", "أفضل أفلام الغموض والتشويق": "Best mystery and thriller films", "ماذا نشاهد الليلة": "What to watch tonight", "ما مزاجك الليلة؟": "What's your mood tonight?", "نضحك": "Laugh", "نبكي": "Cry", "نخاف": "Get scared", "نتشوق": "Thrill", "نتحمس": "Action", "نحلم": "Dream", "عائلي": "Family", "كم عندك وقت؟": "How much time do you have?", "أي شيء": "Anything", "فيلم قصير": "Short movie", "فيلم طويل": "Long movie", "مسلسل فقط": "Series only", "فيلم فقط": "Movie only", "اقترح لي": "Suggest one", "اقترح آخر": "Suggest another", "التفاصيل": "Details", "لا يوجد اقتراح بهذه الشروط، جرب شروطا أخرى.": "Nothing matches, try other options.", "اختر البلد": "Choose country", "لا توجد خدمات مسجلة في هذا البلد حاليا": "No services listed in this country right now", "الخدمات القانونية في": "Legal services in", "العناوين والأوصاف والبوسترات والتقييمات وأسماء الممثلين والمخرجين وروابط الإعلانات من TMDB. تتجدد البيانات يوميا ولا نحتفظ بها أكثر من 6 أشهر.": "Titles, descriptions, posters, ratings, cast and crew names and trailer links come from TMDB. The data refreshes daily and we keep it no longer than 6 months.", "آخر تحديث:": "Last updated:", "الإعلانات مضمّنة من يوتيوب وتعمل حسب شروطه.": "Trailers are embedded from YouTube and follow its terms.", "يحتاج هذا القسم إلى JavaScript.": "This section needs JavaScript.", "مسار": "Path", "بوستر": "Poster"},ensure_ascii=False); CTJ=json.dumps([["DZ", "الجزائر", "Algeria"], ["MA", "المغرب", "Morocco"], ["TN", "تونس", "Tunisia"], ["EG", "مصر", "Egypt"], ["LY", "ليبيا", "Libya"], ["SA", "السعودية", "Saudi Arabia"], ["AE", "الإمارات", "UAE"], ["QA", "قطر", "Qatar"], ["KW", "الكويت", "Kuwait"], ["BH", "البحرين", "Bahrain"], ["OM", "عُمان", "Oman"], ["JO", "الأردن", "Jordan"], ["LB", "لبنان", "Lebanon"], ["IQ", "العراق", "Iraq"], ["FR", "فرنسا", "France"], ["GB", "بريطانيا", "United Kingdom"], ["US", "الولايات المتحدة", "United States"]],ensure_ascii=False)
    open(OUT+'/lang.js','w').write(LANGJS.replace('__UI__',UIJ).replace('__CT__',CTJ).replace('__GN__',json.dumps(GNd,ensure_ascii=False)))
    open(OUT+'/titles-en.js','w').write('window.FILM_TEN='+json.dumps({i['slug']:i['t'] for i in items if i['ar']},ensure_ascii=False,separators=(',',':'))+';')
    TJS=r"""<script src="catalog.js"></script><script>(function(){var EN=document.documentElement.lang==='en',C=window.FILM_CAT,GE=window.FILM_GENEN.map(function(x){return x.toLowerCase()}),I=window.FILM_IMG;
var M={laugh:['comedy'],cry:['drama','romance'],scare:['horror'],thrill:['thriller','mystery','crime'],action:['action','adventure','action & adventure','war'],dream:['science fiction','sci-fi & fantasy','fantasy'],family:['family','animation','kids']};
var mood='laugh',tm='any',last={},el=function(x){return document.getElementById(x)};
function esc(s){return String(s).replace(/[&<>"']/g,function(c){return '&#'+c.charCodeAt(0)+';'})}
function sel(id,fn){document.querySelectorAll('#'+id+' button').forEach(function(b){b.onclick=function(){document.querySelectorAll('#'+id+' button').forEach(function(x){x.classList.remove('on')});b.classList.add('on');fn(b.dataset.v)}})}
sel('moods',function(v){mood=v;go()});sel('times',function(v){tm=v;go()});
function pool(){var gi=[];GE.forEach(function(g,n){if(M[mood].indexOf(g)>=0)gi.push(n)});
return C.filter(function(c){if(c[5]<6.8)return false;if(!c[7].some(function(x){return gi.indexOf(x)>=0}))return false;
if(tm==='series')return c[4]===1;if(tm==='film')return c[4]===0;if(tm==='short')return c[4]===0&&c[9]>0&&c[9]<=105;if(tm==='long')return c[4]===0&&c[9]>105;return true}).sort(function(a,b){return b[8]-a[8]}).slice(0,300)}
function go(){var p=pool(),o=el('tres');if(!p.length){o.innerHTML='<p class="syn">'+(EN?'Nothing matches, try other options.':'لا يوجد اقتراح بهذه الشروط، جرب شروطا أخرى.')+'</p>';return}
var k=p.filter(function(c){return c[0]!==last.s}),c=(k.length?k:p)[Math.floor(Math.random()*(k.length||p.length))];last.s=c[0];var nm=esc(EN?c[10]:c[1]);
o.innerHTML='<div class="lr" style="align-items:flex-start;gap:16px"><a href="t/'+c[0]+'.html"><img src="'+I+c[6]+'" alt="'+nm+'" style="width:140px;height:auto;aspect-ratio:2/3;border-radius:12px;object-fit:cover"></a><div><a class="t" style="font-size:22px" href="t/'+c[0]+'.html" dir="auto">'+nm+'</a><small>'+(c[4]?(EN?'Series':'مسلسل'):(EN?'Movie':'فيلم'))+' · '+c[3]+' · ★ '+c[5].toFixed(1)+(c[9]?' · '+c[9]+(EN?' min':' دقيقة'):'')+'</small><p style="margin-top:14px"><a class="btn primary" href="t/'+c[0]+'.html">'+(EN?'Details':'التفاصيل')+'</a> <button class="btn" id="again" type="button">'+(EN?'Suggest another':'اقترح آخر')+'</button></p></div></div>';
el('again').onclick=go}
el('tgo').onclick=go;go()})();</script>"""
    pg=head('ماذا نشاهد الليلة؟ اقتراح فيلم أو مسلسل حسب مزاجك | What to watch tonight | Film 1111','اختر مزاجك والوقت المتاح ونقترح عليك فيلما أو مسلسلا. Pick your mood and time, get one movie or series to watch tonight.',0,'tonight.html')+top(0)
    mo=[('laugh','نضحك'),('cry','نبكي'),('scare','نخاف'),('thrill','نتشوق'),('action','نتحمس'),('dream','نحلم'),('family','عائلي')]
    tt=[('any','أي شيء'),('short','فيلم قصير'),('long','فيلم طويل'),('film','فيلم فقط'),('series','مسلسل فقط')]
    pg+='<h1 class="h1">ماذا نشاهد الليلة؟</h1><h2 class="h2">ما مزاجك الليلة؟</h2><div class="tabs" id="moods">'+''.join(f'<button class="btn{" on" if n==0 else ""}" data-v="{k}" type="button">{v}</button>' for n,(k,v) in enumerate(mo))+'</div><h2 class="h2">كم عندك وقت؟</h2><div class="tabs" id="times">'+''.join(f'<button class="btn{" on" if n==0 else ""}" data-v="{k}" type="button">{v}</button>' for n,(k,v) in enumerate(tt))+'</div><p><button class="btn primary" id="tgo" type="button">اقترح لي</button></p><div id="tres"></div><noscript><p>يحتاج هذا القسم إلى JavaScript.</p></noscript>'+TJS+foot(0)
    open(OUT+'/tonight.html','w').write(pg)
    # contact page
    pgc=head('تواصل معنا | Contact Film 1111','تواصل مع فريق Film 1111 عبر البريد الإلكتروني أو تيليجرام. Contact Film 1111 by email or Telegram.',0,'contact.html')+top(0)
    pgc+='<section class="f-section legal xl"><h1 class="h1">تواصل معنا</h1><p>للاقتراحات أو الأخطاء أو طلبات إزالة المحتوى، راسلنا:</p><ul><li>البريد الإلكتروني: <a href="mailto:narjdjess@gmail.com">narjdjess@gmail.com</a></li><li>تيليجرام: <a href="https://t.me/NARIMAN2225" target="_blank" rel="noopener">t.me/NARIMAN2225</a></li></ul><p>نرد في أقرب وقت ممكن.</p></section>'+foot(0)
    open(OUT+'/contact.html','w').write(pgc)

    # play hub + lists
    open(OUT+'/play.js','w').write(PLAYJS)
    def _mask(txt,titles):
        txt=re.sub(r'\s+',' ',txt or '').strip()
        if len(txt)<50: return ''
        if len(txt)>190: txt=txt[:190].rsplit(' ',1)[0]+'…'
        ws=set()
        for tt in titles:
            if tt: ws.add(tt); ws.update(w for w in re.split(r'\W+',tt) if len(w)>=4)
        for w in sorted(ws,key=len,reverse=True): txt=re.sub(re.escape(w),'…',txt,flags=re.I)
        return txt
    qz=[]
    for i in sorted(items,key=lambda x:-x['score']):
        if i['votes']<300 or len(i['cast'])<2: continue
        tg=i['tagline'] if 8<=len(i['tagline'])<=120 and i['t'].lower() not in i['tagline'].lower() and not (i['ar'] and i['ar'] in i['tagline']) else ''
        qz.append(dict(s=i['slug'],t=i['t'],y=int(i['year']),k=0 if i['k']=='f' else 1,d=(i['dirs'][0]['n'] if i['dirs'] else ''),c=[a['n'] for a in i['cast'][:4]],g=tg,
            a=_mask(i['ov'] if i['ov_lang']=='ar' else '',[i['t'],i['ar']]),e=_mask(i['ov_en'],[i['t'],i['ar']]),r=round(i['rating'],1)))
        if len(qz)>=2500: break
    open(OUT+'/quiz.js','w').write('window.FILM_QZ='+json.dumps(qz,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')+';')
    print('QUIZ entries',len(qz),'bytes',os.path.getsize(OUT+'/quiz.js'))
    pgp=head('العب واربح | Play and earn points | Film 1111','معارك أفلام، لعبة تخمين يومية، نقاط وشارات وذوقك السينمائي. Movie battles, daily guess game, points, badges and your movie taste.',0,'play.html')+top(0)
    pgp+='<h1 class="h1">العب واربح</h1><div id="pl-me"></div><div id="pl-quiz"></div><div id="pl-lb"></div><div id="pl-battle"></div><div id="pl-guess"></div><div id="pl-taste"></div><p><a class="btn primary" href="lists.html">قوائمي</a> <a class="btn" href="tonight.html">ماذا نشاهد الليلة حسب مزاجك</a> <a class="btn" href="compare.html">قارن</a> <a class="btn" href="upcoming.html">قريبا</a></p><script src="catalog.js"></script>'+foot(0)
    open(OUT+'/play.html','w').write(pgp)
    pgl=head('قوائمي | My lists | Film 1111','أنشئ قوائم أفلام ومسلسلات وشاركها برابط. Build movie and series lists and share them with a link.',0,'lists.html')+top(0)
    pgl+='<h1 class="h1">قوائمي</h1><div id="pl-wl"></div><div id="pl-lists"></div><script src="catalog.js"></script>'+foot(0)
    open(OUT+'/lists.html','w').write(pgl)
    # browse.html: scrollable poster catalog, loaded in batches from catalog.js
    gl=sorted(gen.values(),key=lambda g:g['ar'])
    gix={g['slug']:n for n,g in enumerate(gl)}
    cat=[[i['slug'],name(i),i['t'] if i['ar'] else '',int(i['year']),0 if i['k']=='f' else 1,round(i['rating'],1) if i['votes']>=20 else 0,i['poster'],[gix[x] for x,_ in i['gens'] if x in gix],round(i['pop'],1),i['runtime'] or 0,i['t'],(i['eps'] or 0)] for i in sorted(items,key=lambda x:-x['pop'])]
    open(OUT+'/catalog.js','w').write('window.FILM_CAT='+json.dumps(cat,ensure_ascii=False,separators=(',',':'))+';window.FILM_GEN='+json.dumps([g['ar'] for g in gl],ensure_ascii=False)+';window.FILM_GENSLUG='+json.dumps([g['slug'] for g in gl])+';window.FILM_GENEN='+json.dumps([g['en'] for g in gl],ensure_ascii=False)+';window.FILM_IMG="'+IMG+'w342";')
    # ---------- stage 9: shared person page for every cast member ----------
    os.makedirs(OUT+'/pdata',exist_ok=True)
    cidx={i['slug']:n for n,i in enumerate(sorted(items,key=lambda x:-x['pop']))}
    SH=[{} for _ in range(256)]
    for i in items:
        for a in i['cast']:
            e=SH[a['id']%256].setdefault(str(a['id']),[a['n'],a.get('pp') or '',[]])
            if not e[1] and a.get('pp'): e[1]=a['pp']
            e[2].append([cidx[i['slug']],a.get('ch') or ''])
    for n,sh_ in enumerate(SH):
        open(f"{OUT}/pdata/{n}.json",'w').write(json.dumps(sh_,ensure_ascii=False,separators=(',',':')))
    print('cast shards: people',sum(len(x) for x in SH),flush=True)
    pj=head('ممثل | Actor | Film 1111','صفحة ممثل: أعماله على Film 1111. Actor page: titles on Film 1111.',0,'person.html').replace('index,follow','noindex,follow')+top(0)
    PJJS='(function(){var EN=document.documentElement.lang===\'en\',id=(location.hash||\'\').replace(/[^0-9]/g,\'\'),B=document.getElementById(\'pj\'),C=window.FILM_CAT,I=\'https://image.tmdb.org/t/p/\';\nfunction T(a,e){return EN?e:a}function esc(s){return String(s).replace(/[&<>"\']/g,function(c){return \'&#\'+c.charCodeAt(0)+\';\'})}\nif(!id){B.innerHTML=\'<p>\'+T(\'لم يتم اختيار ممثل.\',\'No actor selected.\')+\'</p>\';return}\nfetch(\'pdata/\'+(+id%256)+\'.json\').then(function(r){return r.json()}).then(function(d){var p=d[id];\nif(!p){B.innerHTML=\'<p>\'+T(\'لا توجد بيانات لهذا الممثل.\',\'No data for this person.\')+\'</p>\';return}\ndocument.title=p[0]+\' | Film 1111\';\nvar h=\'<div style="display:flex;gap:14px;align-items:center">\'+(p[1]?\'<img src="\'+I+\'w185\'+p[1]+\'" alt="" width="96" height="96" style="border-radius:50%;object-fit:cover">\':\'\')+\'<div><h1 class="h1" dir="ltr" style="margin:0">\'+esc(p[0])+\'</h1><p class="intro" style="margin:4px 0">\'+p[2].length+\' \'+T(\'عمل على Film 1111\',\'titles on Film 1111\')+\'</p></div></div><div class="f-grid" style="margin-top:16px">\';\np[2].forEach(function(x){var c=C[x[0]];if(!c)return;h+=\'<a class="f-card" href="t/\'+c[0]+\'.html"><div class="f-tile"><img loading="lazy" src="\'+I+\'w342\'+c[6]+\'" alt=""></div><span class="f-card-name" dir="auto">\'+esc(EN&&c[10]?c[10]:c[1])+\'</span><span class="f-card-meta" dir="ltr">\'+esc(x[1]||\'\')+\' \\u00b7 \'+c[3]+\'</span></a>\'});\nh+=\'</div><p class="src"><a href="https://www.themoviedb.org/person/\'+(+id)+\'" target="_blank" rel="noopener">\'+T(\'المزيد عن الممثل على TMDB\',\'More about this person on TMDB\')+\'</a> \\u00b7 \'+T(\'بيانات TMDB\',\'Data from TMDB\')+\'</p>\';B.innerHTML=h\n}).catch(function(){B.innerHTML=\'<p>\'+T(\'تعذر تحميل البيانات.\',\'Could not load data.\')+\'</p>\'})})();'
    pj+='<section class="f-section" id="pj"><p class="ss">...</p></section><script src="catalog.js"></script><script>'+PJJS+'</script>'+foot(0)
    open(OUT+'/person.html','w').write(pj)
    page=head('تصفح كل الأفلام والمسلسلات | Film 1111','قائمة طويلة بالبوسترات لآلاف الأفلام والمسلسلات مع التقييم والسنة، مع فلاتر النوع والتصنيف والسنة والترتيب.',0,'browse.html')+top(0)
    page+='<h1 class="h1">تصفح الكل</h1><div class="filters"><select id="bk" aria-label="النوع"><option value="">أفلام ومسلسلات</option><option value="0">أفلام</option><option value="1">مسلسلات</option></select><select id="bg" aria-label="التصنيف"><option value="">كل التصنيفات</option></select><select id="by" aria-label="السنة"><option value="">كل السنوات</option><option value="2020-2099">2020 وما بعد</option><option value="2010-2019">2010 - 2019</option><option value="2000-2009">2000 - 2009</option><option value="1990-1999">1990 - 1999</option><option value="0-1989">قبل 1990</option></select><select id="bs" aria-label="الترتيب"><option value="p">الأكثر شعبية</option><option value="r">الأعلى تقييما</option><option value="n">الأحدث</option></select><span id="bc" class="f-sub2"></span></div><div class="f-grid" id="bgrid"></div><p style="text-align:center;margin:22px 0"><button id="bm" class="btn primary" type="button">عرض المزيد</button></p><div id="bs0"></div><noscript><p>يحتاج هذا القسم إلى JavaScript. <a href="all.html">فهرس الصفحات</a></p></noscript>'
    page+="""<script src="catalog.js"></script><script>(function(){var EN=document.documentElement.lang==='en',C=window.FILM_CAT,G=EN?window.FILM_GENEN:window.FILM_GEN,I=window.FILM_IMG,N=48,pos=0,cur=[];
var el=function(x){return document.getElementById(x)},gs=el('bg');G.forEach(function(g,n){var o=document.createElement('option');o.value=n;o.textContent=g;gs.appendChild(o)});
function esc(s){return String(s).replace(/[&<>"']/g,function(c){return '&#'+c.charCodeAt(0)+';'})}
function filt(){var k=el('bk').value,g=el('bg').value,y=el('by').value,s=el('bs').value,y0=0,y1=9999;if(y){var p=y.split('-');y0=+p[0];y1=+p[1]}
cur=C.filter(function(c){return(k===''||c[4]==+k)&&(g===''||c[7].indexOf(+g)>=0)&&c[3]>=y0&&c[3]<=y1});
if(s==='r')cur.sort(function(a,b){return b[5]-a[5]||b[8]-a[8]});else if(s==='n')cur.sort(function(a,b){return b[3]-a[3]||b[8]-a[8]});else cur.sort(function(a,b){return b[8]-a[8]});
el('bgrid').innerHTML='';pos=0;el('bc').textContent=cur.length+(EN?' titles':' عنوان');more()}
function more(){var h='',e=Math.min(pos+N,cur.length);for(var n=pos;n<e;n++){var c=cur[n];h+='<a class="f-card" href="t/'+c[0]+'.html"><div class="f-tile"><img src="'+I+c[6]+'" alt="'+esc(EN?c[10]:c[1])+'" loading="lazy" width="342" height="513">'+(c[5]?'<span class="f-badge">★ '+c[5].toFixed(1)+'</span>':'')+'</div><span class="f-card-name" dir="auto">'+esc(EN?c[10]:c[1])+'</span><span class="f-card-meta">'+(c[4]?(EN?'Series':'مسلسل'):(EN?'Movie':'فيلم'))+' · '+c[3]+'</span></a>'}
el('bgrid').insertAdjacentHTML('beforeend',h);pos=e;el('bm').hidden=pos>=cur.length}
['bk','bg','by','bs'].forEach(function(x){el(x).addEventListener('change',filt)});el('bm').addEventListener('click',more);
if('IntersectionObserver' in window){new IntersectionObserver(function(en){if(en[0].isIntersecting&&pos<cur.length&&pos>0)more()},{rootMargin:'800px'}).observe(el('bs0'))}
filt()})();</script>"""
    page+=foot(0)
    open(OUT+'/browse.html','w').write(page)
    # all.html
    page=head('كل الأفلام والمسلسلات والمخرجين والممثلين | Film 1111','فهرس كامل لصفحات Film 1111: الأفلام والمسلسلات والمخرجون والممثلون.',0,'all.html')+top(0)
    decs=[('2020-2099','2020 وما بعد'),('2010-2019','2010 - 2019'),('2000-2009','2000 - 2009'),('1990-1999','1990 - 1999'),('0-1989','قبل 1990')]
    page+='<h1 class="h1">كل الصفحات</h1><h2 class="h2">الأفلام والمسلسلات</h2><div class="filters"><select id="fk" aria-label="النوع"><option value="">أفلام ومسلسلات</option><option value="f">أفلام</option><option value="s">مسلسلات</option></select><select id="fg" aria-label="التصنيف"><option value="">كل التصنيفات</option>'+''.join(f'<option value="{E(g["slug"])}">{E(g["ar"])}</option>' for g in sorted(gen.values(),key=lambda g:g['ar']))+'</select><select id="fy" aria-label="السنة"><option value="">كل السنوات</option>'+''.join(f'<option value="{v}">{l}</option>' for v,l in decs)+'</select><select id="fr" aria-label="التقييم"><option value="">كل التقييمات</option><option value="6">6+ ★</option><option value="7">7+ ★</option><option value="8">8+ ★</option></select><span id="fc" class="f-sub2"></span></div><ul class="idx" id="tl">'+''.join(f'<li data-k="{i["k"]}" data-g="{" ".join(sorted(gset(i)))}" data-y="{i["year"]}" data-r="{i["rating"]:.1f}"><a href="{turl(i,0)}">{E(name(i))}'+(f' <span dir="ltr">({E(i["t"])})</span>' if i['ar'] else '')+f' · {i["year"]}</a>'+(f' <small>★ {i["rating"]:.1f}</small>' if i['rating'] and i['votes']>=20 else '')+'</li>' for i in sorted(items,key=lambda i:i['t'].lower()))+'</ul><h2 class="h2">الأنواع</h2><div class="f-chips">'+chips([(g['slug'],g['ar']) for g in gen.values()],0)+'</div><h2 class="h2">المخرجون والممثلون</h2><ul class="idx" dir="ltr">'+''.join(f'<li><a href="{purl(p,0)}">{E(p["n"])}</a></li>' for p in sorted(people.values(),key=lambda p:p['n']))+'</ul>'
    page+="""<script>(function(){var ids=['fk','fg','fy','fr'].map(function(x){return document.getElementById(x)}),li=[].slice.call(document.querySelectorAll('#tl li')),c=document.getElementById('fc');
function run(){var k=ids[0].value,g=ids[1].value,y=ids[2].value,r=parseFloat(ids[3].value)||0,y0=0,y1=9999;if(y){var p=y.split('-');y0=+p[0];y1=+p[1]}var n=0;
li.forEach(function(e){var yy=+e.dataset.y,ok=(!k||e.dataset.k===k)&&(!g||(' '+e.dataset.g+' ').indexOf(' '+g+' ')>=0)&&yy>=y0&&yy<=y1&&parseFloat(e.dataset.r)>=r;e.hidden=!ok;if(ok)n++});c.textContent=n+' عنوان'}
ids.forEach(function(e){e.addEventListener('change',run)});run()})();</script>"""
    page+=foot(0)
    open(OUT+'/all.html','w').write(page)
    idx=[[name(i),i['t'],f"t/{i['slug']}.html",kindAr(i)+' '+i['year']] for i in items]+[['',p['n'],f"person/{p['slug']}.html",'مخرج' if p['dir'] and not p['act'] else ('ممثل' if not p['dir'] else 'مخرج وممثل')] for p in people.values()]
    open(OUT+'/search-index.js','w').write('window.FILM_INDEX='+json.dumps(idx,ensure_ascii=False,separators=(',',':'))+';')
    # robots + sitemap
    urls=['index.html']+[os.path.relpath(os.path.join(r,f),OUT).replace(os.sep,'/') for r,_,fs in os.walk(OUT) for f in fs if f.endswith('.html') and f not in ('index.html','mylist.html','person.html')]
    if SITE:
        us=sorted(urls); CH=40000
        mk=lambda L:'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'+''.join(f'<url><loc>{SITE}/{u if u!="index.html" else ""}</loc><lastmod>{TODAY_S}</lastmod></url>\n' for u in L)+'</urlset>\n'
        if len(us)<=CH: open(OUT+'/sitemap.xml','w').write(mk(us))
        else:
            parts=[us[n:n+CH] for n in range(0,len(us),CH)]
            for n,p in enumerate(parts): open(OUT+f'/sitemap-{n+1}.xml','w').write(mk(p))
            open(OUT+'/sitemap.xml','w').write('<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'+''.join(f'<sitemap><loc>{SITE}/sitemap-{n+1}.xml</loc><lastmod>{TODAY_S}</lastmod></sitemap>\n' for n in range(len(parts)))+'</sitemapindex>\n')
        open(OUT+'/robots.txt','w').write(f'User-agent: *\nAllow: /\n\nSitemap: {SITE}/sitemap.xml\n')
    else: open(OUT+'/robots.txt','w').write('User-agent: *\nAllow: /\n')
    tot=sum(os.path.getsize(os.path.join(r,f)) for r,_,fs in os.walk(OUT) for f in fs)
    print(f'SIZE site={tot/1e6:.0f} MB (GitHub Pages limit 1000 MB)',flush=True)
    if tot>950e6: sys.exit(f'ERROR: site is {tot/1e6:.0f} MB, too close to the 1 GB Pages limit. Lower TARGET_TITLES. Keeping the old site.')
    print(f'DONE titles={len(items)} people={len(people)} genres={len(gen)} pages={len(urls)} site={SITE or "-"} trailers={sum(1 for i in items if i["yt"])} calls={calls} failed={fails} {time.time()-t0:.0f}s')
main()
