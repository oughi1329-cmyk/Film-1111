#!/usr/bin/env python3
"""Film 1111 site builder. Reads TMDB_KEY from the environment, fetches fresh data from TMDB,
writes a static site into ./site. Nothing is cached between runs. Exits with an error (so the
old site stays online) if the data looks incomplete."""
import os,sys,json,re,html,time,shutil,datetime,unicodedata,urllib.request,urllib.parse,urllib.error,threading
import concurrent.futures as cf

HERE=os.path.dirname(os.path.abspath(__file__))
OUT=os.path.join(HERE,'site')
TARGET=int(os.environ.get('TARGET_TITLES','2000'))
MIN_TITLES=int(os.environ.get('MIN_TITLES','1200'))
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
    add('movie',ids_from('/movie/popular',35),30); add('movie',ids_from('/movie/top_rated',45),20); add('movie',new_m,40)
    add('tv',ids_from('/tv/popular',30),30); add('tv',ids_from('/tv/top_rated',35),20); add('tv',new_t,40)
    trend=[]
    for r in pmap(lambda pg:get('/trending/all/week',page=pg,language='en-US'),range(1,6)):
        for x in (r or {}).get('results',[]):
            if x.get('media_type') in('movie','tv') and not x.get('adult') and x.get('poster_path'): trend.append((x['media_type'],x['id']))
    for k,i in trend: sel[k][i]=sel[k].get(i,0)+35
    ranked=sorted([(s,k,i) for k in sel for i,s in sel[k].items()],reverse=True)[:TARGET]
    return ranked,set(new_m),set(new_t),trend

def fetch_title(t):
    s,kind,i=t
    ap='videos,credits,recommendations' if kind=='movie' else 'videos,aggregate_credits,recommendations'
    en=get(f'/{kind}/{i}',language='en-US',append_to_response=ap,include_video_language='en,null')
    if not en: return None
    ar=get(f'/{kind}/{i}',language='ar') or {}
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

EXTRA_CSS='''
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
var st=document.createElement('style');st.textContent='.acct{margin:18px 0;padding:14px 16px;border:1px solid #3a3d4c;border-radius:14px;background:var(--panel)}.acct button,.acct select,#acct-nav button{font:inherit;color:var(--ink);background:#1b1d27;border:1px solid #3a3d4c;border-radius:999px;padding:6px 14px;cursor:pointer}.acct button.on{background:var(--gold);color:#111;border-color:var(--gold)}.acct .row2{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:6px 0}.acct small{color:#aaa}#acct-nav{display:flex;gap:8px;align-items:center;margin-inline-start:auto}#acct-nav a{color:var(--gold)}.acct-msg{color:#f3b3b3;font-size:14px;margin:6px 0}.ml-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:14px}.ml-grid a{display:block;color:inherit;text-decoration:none}.ml-grid img{width:100%;border-radius:10px;aspect-ratio:2/3;object-fit:cover;background:#222}.ml-grid span{display:block;font-size:14px;margin-top:4px}.ml-grid small{color:#aaa}.danger{margin-top:36px}.danger button{border-color:#a33!important}';document.head.appendChild(st);
var session=null,ROOT=C.root;
function el(t,a,x){var e=document.createElement(t);if(a)for(var k in a){if(k==='class')e.className=a[k];else e.setAttribute(k,a[k])}if(x!=null)e.textContent=x;return e}
function login(){sb.auth.signInWithOAuth({provider:'google',options:{redirectTo:location.origin+location.pathname}}).then(function(r){if(r.error)alert('تعذر تسجيل الدخول. حاولي لاحقا.')})}
function logout(){sb.auth.signOut().then(function(){location.reload()})}
function nav(){var n=document.getElementById('acct-nav');if(!n)return;n.textContent='';
if(session){n.appendChild(el('a',{href:ROOT+'mylist.html'},'قائمتي'));var b=el('button',{type:'button'},'خروج');b.onclick=logout;n.appendChild(b)}
else{var b2=el('button',{type:'button'},'دخول بحساب Google');b2.onclick=login;n.appendChild(b2)}}
function box(b){var k=b.getAttribute('data-k');b.textContent='';
if(!session){b.appendChild(el('p',null,'سجلي الدخول لإضافة هذا العمل إلى قائمتي وتقييمه.'));var lb=el('button',{type:'button'},'دخول بحساب Google');lb.onclick=login;b.appendChild(lb);return}
var msg=el('div',{class:'acct-msg'});var row=el('div',{class:'row2'});
var wb=el('button',{type:'button'},'...');var sel=el('select',{'aria-label':'تقييمي'});
sel.appendChild(el('option',{value:''},'قيّمي (1 إلى 10)'));for(var i=10;i>=1;i--)sel.appendChild(el('option',{value:i},i+' / 10'));
var rm=el('button',{type:'button'},'حذف تقييمي');rm.hidden=true;
row.appendChild(wb);row.appendChild(sel);row.appendChild(rm);b.appendChild(row);b.appendChild(msg);
var inList=false;
function paint(){wb.textContent=inList?'✓ في قائمتي (اضغطي للحذف)':'+ أضيفي إلى قائمتي';wb.className=inList?'on':'';}
function err(){msg.textContent='حدث خطأ. حاولي مرة أخرى.'}
Promise.all([sb.from('watchlist').select('title_key').eq('title_key',k).maybeSingle(),sb.from('ratings').select('rating').eq('title_key',k).maybeSingle()]).then(function(r){inList=!!(r[0].data);if(r[1].data){sel.value=String(r[1].data.rating);rm.hidden=false}paint()}).catch(err);
wb.onclick=function(){msg.textContent='';var q=inList?sb.from('watchlist').delete().eq('title_key',k):sb.from('watchlist').insert({title_key:k});q.then(function(r){if(r.error){err();return}inList=!inList;paint()})};
sel.onchange=function(){msg.textContent='';var v=parseInt(sel.value,10);if(!v)return;sb.from('ratings').upsert({title_key:k,rating:v,updated_at:new Date().toISOString()},{onConflict:'user_id,title_key'}).then(function(r){if(r.error){err();return}rm.hidden=false})};
rm.onclick=function(){sb.from('ratings').delete().eq('title_key',k).then(function(r){if(r.error){err();return}sel.value='';rm.hidden=true})}}
function card(k,extra){var T=window.FILM_TITLES&&window.FILM_TITLES[k];if(!T)return null;var a=el('a',{href:ROOT+'t/'+T[1]+'.html'});var im=el('img',{alt:'',loading:'lazy',src:T[2]?C.img+T[2]:''});if(!T[2])im.removeAttribute('src');a.appendChild(im);a.appendChild(el('span',{dir:'auto'},T[0]));a.appendChild(el('small',null,T[3]+(extra?' · '+extra:'')));return a}
function mylist(m){m.textContent='';
if(!session){m.appendChild(el('p',null,'سجلي الدخول لرؤية قائمتك وتقييماتك.'));var lb=el('button',{type:'button'},'دخول بحساب Google');lb.onclick=login;m.appendChild(lb);return}
Promise.all([sb.from('watchlist').select('title_key,created_at').order('created_at',{ascending:false}),sb.from('ratings').select('title_key,rating,updated_at').order('updated_at',{ascending:false})]).then(function(r){
if(r[0].error||r[1].error){m.appendChild(el('p',{class:'acct-msg'},'حدث خطأ في التحميل.'));return}
m.appendChild(el('h2',{class:'h2'},'قائمتي'));var g1=el('div',{class:'ml-grid'});r[0].data.forEach(function(x){var c=card(x.title_key);if(c)g1.appendChild(c)});
if(!g1.children.length)m.appendChild(el('p',null,'القائمة فارغة. افتحي أي فيلم أو مسلسل واضغطي "أضيفي إلى قائمتي".'));else m.appendChild(g1);
m.appendChild(el('h2',{class:'h2'},'تقييماتي'));var g2=el('div',{class:'ml-grid'});r[1].data.forEach(function(x){var c=card(x.title_key,'★ '+x.rating+'/10');if(c)g2.appendChild(c)});
if(!g2.children.length)m.appendChild(el('p',null,'لا تقييمات بعد.'));else m.appendChild(g2);
var d=el('div',{class:'danger'});d.appendChild(el('p',null,'حذف الحساب يمسح بريدك وقائمتك وتقييماتك نهائيا.'));var db=el('button',{type:'button'},'حذف حسابي وبياناتي');
db.onclick=function(){if(!confirm('هل أنت متأكدة؟ لا يمكن التراجع.'))return;sb.rpc('delete_my_account').then(function(x){if(x.error){alert('تعذر الحذف. حاولي لاحقا.');return}sb.auth.signOut().then(function(){location.href=ROOT+'index.html'})})};
d.appendChild(db);m.appendChild(d)}).catch(function(){m.appendChild(el('p',{class:'acct-msg'},'حدث خطأ في التحميل.'))})}
function render(){nav();var bs=document.querySelectorAll('.acct[data-k]');for(var i=0;i<bs.length;i++)box(bs[i]);var m=document.getElementById('mylist');if(m)mylist(m)}
sb.auth.getSession().then(function(r){session=r.data&&r.data.session;render()});
sb.auth.onAuthStateChange(function(ev,s){var had=!!session;session=s;if(had!==!!s)render()});
})();
'''
SB_VER='2.119.2'; SB_SHA='8816af04d9915dbba1882d6f84f0b402dc40268063a63d9c66d24f52f371c263'
ACC_CSS=''

def main():
    t0=time.time()
    gm=(get('/genre/movie/list',language='ar') or {}).get('genres',[]); gt=(get('/genre/tv/list',language='ar') or {}).get('genres',[])
    gme=(get('/genre/movie/list',language='en-US') or {}).get('genres',[]); gte=(get('/genre/tv/list',language='en-US') or {}).get('genres',[])
    GEN={}  # (kind,id)->(slug,ar)
    for kind,ar_l,en_l in (('movie',gm,gme),('tv',gt,gte)):
        en_by={g['id']:g['name'] for g in en_l}
        for g in ar_l:
            GEN[(kind,g['id'])]=(slug(en_by.get(g['id'],str(g['id']))),g['name'])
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
            cast=[dict(id=a['id'],n=a['name'],ch=a.get('character') or '',pp=a.get('profile_path')) for a in cr.get('cast',[])[:6]]
            dirs=[dict(id=a['id'],n=a['name'],pp=a.get('profile_path')) for a in cr.get('crew',[]) if a.get('job')=='Director'][:2]
        else:
            cr=en.get('aggregate_credits') or {}
            cast=[dict(id=a['id'],n=a['name'],ch=((a.get('roles') or [{}])[0].get('character') or ''),pp=a.get('profile_path')) for a in cr.get('cast',[])[:6]]
            dirs=[dict(id=a['id'],n=a['name'],pp=a.get('profile_path')) for a in en.get('created_by',[])][:2]
        gens=[GEN[(kind,g['id'])] for g in en.get('genres',[]) if (kind,g['id']) in GEN]
        rt=en.get('runtime') if kind=='movie' else ((en.get('episode_run_time') or [None])[0])
        it=dict(kind=kind,k='f' if kind=='movie' else 's',tid=r['tid'],t=t,ar=(ar.get('title') or ar.get('name') or '').strip() or None,year=year,date=date,
            poster=en['poster_path'],rating=en.get('vote_average') or 0,votes=en.get('vote_count') or 0,pop=en.get('popularity') or 0,
            ov=ov_ar or ov_en,ov_lang='ar' if ov_ar else 'en',yt=vids[0]['key'] if vids else None,cast=cast,dirs=dirs,gens=gens,
            recs=[x['id'] for x in (en.get('recommendations') or {}).get('results',[])],runtime=rt,seasons=en.get('number_of_seasons'),eps=en.get('number_of_episodes'),score=r['score'])
        it['slug']=f"{slug(t)}-{year}-{'tv' if kind=='tv' else 'm'}{r['tid']}"
        if it['ar'] and it['ar']==t: it['ar']=None
        items.append(it)
    print('titles',len(items),'calls',calls,'failed',fails,f'{time.time()-t0:.0f}s',flush=True)
    # ---------- hard-fail checks ----------
    if len(items)<MIN_TITLES: sys.exit(f'ERROR: only {len(items)} titles built (minimum {MIN_TITLES}). Keeping the old site.')
    if fails>0.05*max(calls,1): sys.exit(f'ERROR: {fails} of {calls} TMDB requests failed. Keeping the old site.')
    if sum(1 for i in items if i['ov'])<0.8*len(items): sys.exit('ERROR: too many titles without a synopsis. Keeping the old site.')
    # ---------- people ----------
    top500={i['slug'] for i in sorted(items,key=lambda x:-x['score'])[:500]}
    people={}
    for i in items:
        for role,lst in (('dir',i['dirs']),('act',i['cast'])):
            for n,a in enumerate(lst):
                p=people.setdefault(a['id'],dict(id=a['id'],n=a['n'],pp=a.get('pp'),dir=[],act=[],star=False))
                if i['slug'] not in p[role]: p[role].append(i['slug'])
                if not p['pp'] and a.get('pp'): p['pp']=a['pp']
                if role=='act' and n<3 and i['slug'] in top500: p['star']=True
    keep={pid for pid,p in people.items() if p['dir'] or len(set(p['dir']+p['act']))>=2 or p['star']}
    for pid in keep: people[pid]['slug']=f"{slug(people[pid]['n'])}-{pid}"
    people={k:v for k,v in people.items() if k in keep}
    byslug={i['slug']:i for i in items}
    # ---------- genres ----------
    gen={}
    for i in sorted(items,key=lambda x:-x['score']):
        for s,a in i['gens']: gen.setdefault(s,dict(slug=s,ar=a,items=[]))['items'].append(i)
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
<meta name="referrer" content="strict-origin-when-cross-origin">
{GVMETA}<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)}</title>
<meta name="description" content="{E(desc)}">
<meta property="og:title" content="{E(title)}">
<meta property="og:description" content="{E(desc)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Film 1111">
<link rel="stylesheet" href="{r}style.css">
{canon(path)}{extra}</head>
<body>
'''
    def top(d):
        r=rel(d)
        return f'''<div class="wrap"><header class="f-top"><a class="f-logo" href="{r}index.html"><span class="f-logo-box">1111</span><span>Film</span></a><nav class="f-nav2"><a href="{r}index.html">الرئيسية</a><a href="{r}choices.html">اختياراتنا</a><a href="{r}all.html">كل الصفحات</a></nav>{ACCNAV(r)}<div class="f-search"><input id="q" type="search" placeholder="ابحث باسم فيلم أو مسلسل أو مخرج أو ممثل" autocomplete="off" aria-label="بحث"><div id="res"></div></div></header>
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
<p class="closing"><a href="{r}privacy.html">سياسة الخصوصية</a> · <a href="{r}terms.html">شروط الاستخدام</a> · Film 1111 موقع مستقل غير تابع لأي قاعدة بيانات أخرى.</p>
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
        ld={"@context":"https://schema.org","@type":"Movie" if i['k']=='f' else "TVSeries","name":en,"datePublished":i['date']}
        if i['ar']: ld['alternateName']=i['ar']
        if i['ov']: ld['description']=i['ov']
        if i['dirs']: ld['director' if i['k']=='f' else 'creator']=[{"@type":"Person","name":a['n']} for a in i['dirs']]
        if i['cast']: ld['actor']=[{"@type":"Person","name":a['n']} for a in i['cast']]
        def plink(a):
            p=people.get(a['id']); return f'<a href="{purl(p,d)}" dir="ltr">{E(a["n"])}</a>' if p else f'<span dir="ltr">{E(a["n"])}</span>'
        page=head(title,desc,d,path,'<script type="application/ld+json">'+json.dumps(ld,ensure_ascii=False).replace('</','<\\/')+'</script>\n')+top(d)
        page+=f'<nav class="crumbs" aria-label="مسار"><a href="{rel(d)}index.html">الرئيسية</a> › {kindAr(i)} › {E(n)}</nav>'
        page+=f'<section class="f-detail">{tile(i,d,True)}<div class="f-detail-info"><h1 dir="auto">{E(n)}</h1>'
        if i['ar']: page+=f'<p class="f-sub" dir="ltr">{E(en)} ({i["year"]})</p>'
        if i['rating'] and i['votes']>=20: page+=f'<p class="f-rate">★ {i["rating"]:.1f} / 10 <small>({num(i["votes"])} تقييم على TMDB)</small></p>'
        page+=f'<div class="f-chips">{chips(i["gens"],d)}</div><div class="f-actions"><a class="btn primary" target="_blank" rel="noopener" href="{yt(en+" "+i["year"])}">ابحث عن الإعلان على يوتيوب</a><a class="btn" target="_blank" rel="noopener" href="https://www.themoviedb.org/{i["kind"]}/{i["tid"]}">TMDB</a></div></div></section>'
        if ACC: page+=f'<div class="acct" data-k="{i["kind"]}-{i["tid"]}"><small>...</small></div>'
        page+='<section class="f-section"><div class="f-section-head"><h2>القصة</h2>'+('<span>الوصف متوفر بالإنجليزية فقط</span>' if i['ov_lang']=='en' and i['ov'] else '')+'</div>'+(f'<p class="syn" {"lang=en dir=ltr" if i["ov_lang"]=="en" else ""}>{E(i["ov"])}</p>' if i['ov'] else '<p class="syn">لا يوجد وصف متوفر لهذا العمل بعد.</p>')+'</section>'
        if i['yt']:
            page+=f'<section class="f-section"><div class="f-section-head"><h2>الإعلان الرسمي</h2><span>فيديو يوتيوب</span></div><div class="vid"><iframe src="https://www.youtube-nocookie.com/embed/{i["yt"]}" title="الإعلان الرسمي: {E(en)}" loading="lazy" referrerpolicy="strict-origin-when-cross-origin" allow="encrypted-media; picture-in-picture; fullscreen" allowfullscreen></iframe></div><p class="f-sub2"><a href="https://www.youtube.com/watch?v={i["yt"]}" target="_blank" rel="noopener" style="text-decoration:underline">إذا لم يعمل الفيديو، افتحه على يوتيوب</a></p></section>'
        else:
            page+=f'<section class="f-section"><div class="f-section-head"><h2>الإعلان</h2></div><p class="syn">لم نجد إعلانا رسميا مرتبطا بهذا العمل. <a href="{yt(en+" "+i["year"])}" target="_blank" rel="noopener" style="text-decoration:underline">ابحث عن الإعلان على يوتيوب</a></p></section>'
        facts=[('النوع',E(kindAr(i))),('تاريخ الصدور' if i['k']=='f' else 'تاريخ أول عرض',E(i['date']))]
        if i['dirs']: facts.append(('الإخراج' if i['k']=='f' else 'المنشئ','، '.join(plink(a) for a in i['dirs'])))
        if i['runtime']: facts.append(('المدة' if i['k']=='f' else 'مدة الحلقة',f"{i['runtime']} دقيقة"))
        if i['seasons']: facts.append(('المواسم',str(i['seasons'])))
        if i['eps']: facts.append(('الحلقات',str(i['eps'])))
        if i.get('comment'): page+=f'<div class="mybox"><b>رأي Film 1111:</b> {E(i["comment"])}</div>'
        page+='<dl class="facts">'+''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k,v in facts)+'</dl>'
        if i['cast']:
            page+='<section class="f-section"><div class="f-section-head"><h2>الممثلون</h2><span>من TMDB</span></div><ul class="cast">'+''.join(f'<li>{plink(a)}'+(f'<small dir="ltr">{E(a["ch"])}</small>' if a['ch'] else '')+'</li>' for a in i['cast'])+'</ul></section>'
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
        title=f"{p['n']} - {' و'.join(roles)}: أفلام ومسلسلات | Film 1111"
        desc=f"{p['n']} ({' و'.join(roles)}). أعمال على Film 1111: "+', '.join(name(t) for t in ts[:4])+(' وغيرها' if len(ts)>4 else '')+'. بيانات TMDB.'
        page=head(title,desc,d,path,'<script type="application/ld+json">'+json.dumps({"@context":"https://schema.org","@type":"Person","name":p['n']},ensure_ascii=False)+'</script>\n')+top(d)
        page+=f'<nav class="crumbs" aria-label="مسار"><a href="{rel(d)}index.html">الرئيسية</a> › {E(p["n"])}</nav><section class="f-section"><div class="f-person">'+(f'<img src="{IMG}w185{p["pp"]}" alt="{E(p["n"])}" loading="lazy">' if p['pp'] else '')+f'<div><h1 class="h1" dir="ltr">{E(p["n"])}</h1><p class="f-sub2">{" · ".join(roles)} · {len(ts)} عنوان على Film 1111</p></div></div>'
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
    if ACC:
        tdata={f"{i['kind']}-{i['tid']}":[name(i),i['slug'],i['poster'],kindAr(i)+' '+i['year']] for i in items}
        open(OUT+'/mylist-data.js','w').write('window.FILM_TITLES='+json.dumps(tdata,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')+';')
        open(OUT+'/mylist.html','w').write(head('قائمتي | Film 1111','قائمتي وتقييماتي على Film 1111.',0,'mylist.html','<meta name="robots" content="noindex">\n')+top(0)+'<h1 class="h1">قائمتي</h1><div id="mylist"><p>جارٍ التحميل...</p></div><script src="mylist-data.js"></script>'+foot(0))
    # privacy + terms
    contact_html=(f'عبر البريد: <a href="mailto:{CONTACT}">{CONTACT}</a>' if CONTACT else (f'عبر صفحة المستودع على GitHub: <a href="https://github.com/{gh}" rel="noopener">github.com/{gh}</a>' if gh else 'عبر الجهة المشغلة للموقع'))
    stats=('<li>نستعمل GoatCounter لعدّ الزيارات فقط: أرقام مجمعة للصفحات والدولة والمتصفح، بلا كوكيز، ولا نحفظ ولا نرى عنوان IP.</li>' if GC else '<li>لا نستعمل أي أداة لقياس الزيارات.</li>')
    legal_note='<p><small>صفحة عامة وليست استشارة قانونية.</small></p>'
    if ACC:
        ACC_P='<li>التسجيل اختياري عبر حساب Google. عند الدخول نحفظ بريدك واسمك ومعرّف حسابك مع قائمتك وتقييماتك لدى خدمة Supabase. لا نبيعها ولا نشاركها ولا نستعملها للإعلانات.</li><li>يحفظ متصفحك رمز الدخول (وليس كوكيز إعلانية) لتبقى مسجلة. لحذف حسابك وكل بياناتك افتحي صفحة قائمتي واضغطي "حذف حسابي وبياناتي".</li>'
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
    page=head('Film 1111 - أفلام ومسلسلات: القصة والإعلانات والتقييمات والممثلون','دليل عربي للأفلام والمسلسلات الجديدة والأعلى تقييما: القصة، الإعلان الرسمي، التقييمات، الممثلون والمخرجون. تحديث يومي.',0,'index.html')+top(0)
    page+='<h1 class="h1 sr">Film 1111 - أفلام ومسلسلات</h1>'
    page+='<section class="f-section"><div class="f-section-head"><h2>رائج هذا الأسبوع</h2><span>حسب TMDB</span></div><div class="f-feat">'+''.join(f'<div class="f-feat-card"><a href="{turl(i,0)}">{tile(i,0)}</a><div class="f-feat-info"><a class="f-card-name" href="{turl(i,0)}" dir="auto">{E(name(i))}</a><span class="f-card-meta">{kindAr(i)} · {i["year"]}</span><a class="btn" href="{turl(i,0)}">القصة والإعلان</a></div></div>' for i in feat)+'</div></section>'
    page+=row('جديد وصل حديثا','أفلام في دور العرض ومسلسلات تُعرض حاليا',newest,0,lambda i:i['date'])
    page+='<section class="f-section"><div class="f-section-head"><h2>اختيارات Film 1111</h2><a class="btn" href="choices.html">كل القوائم</a></div><div class="lgrid">'+''.join(lcard(L,0) for L in LISTS[:4])+'</div></section>'
    page+=row('أفلام رائجة','الأكثر شعبية على TMDB',films,0)
    page+=row('مسلسلات رائجة','الأكثر شعبية على TMDB',series,0)
    page+=row('الأعلى تقييما','تقييم مستخدمي TMDB، لأعمال لها 2000 تقييم أو أكثر',top_,0,lambda i:f"★ {i['rating']:.1f}")
    page+=f'<section class="f-section"><div class="f-section-head"><h2>تصفح حسب النوع</h2></div><div class="f-chips">{chips([(g["slug"],g["ar"]) for g in gtop],0)}</div></section>'+foot(0)
    open(OUT+'/index.html','w').write(page)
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
    urls=['index.html']+[os.path.relpath(os.path.join(r,f),OUT).replace(os.sep,'/') for r,_,fs in os.walk(OUT) for f in fs if f.endswith('.html') and f not in ('index.html','mylist.html')]
    if SITE:
        open(OUT+'/sitemap.xml','w').write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'+''.join(f'<url><loc>{SITE}/{u if u!="index.html" else ""}</loc><lastmod>{TODAY_S}</lastmod></url>\n' for u in sorted(urls))+'</urlset>\n')
        open(OUT+'/robots.txt','w').write(f'User-agent: *\nAllow: /\n\nSitemap: {SITE}/sitemap.xml\n')
    else: open(OUT+'/robots.txt','w').write('User-agent: *\nAllow: /\n')
    print(f'DONE titles={len(items)} people={len(people)} genres={len(gen)} pages={len(urls)} site={SITE or "-"} trailers={sum(1 for i in items if i["yt"])} calls={calls} failed={fails} {time.time()-t0:.0f}s')
main()
