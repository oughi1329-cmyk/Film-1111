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
    ap='videos,credits' if kind=='movie' else 'videos,aggregate_credits'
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
            runtime=rt,seasons=en.get('number_of_seasons'),eps=en.get('number_of_episodes'),score=r['score'])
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
    # ---------- write ----------
    shutil.rmtree(OUT,ignore_errors=True)
    for d in ('t','person','genre'): os.makedirs(f'{OUT}/{d}')
    def asset(n):
        for p in (f'{HERE}/templates/{n}',f'{HERE}/{n}'):
            if os.path.exists(p): return p
        sys.exit(f'ERROR: {n} not found (put it in the templates folder or next to build.py).')
    for n in ('style.css','tmdb.svg','search.js'): shutil.copy(asset(n),f'{OUT}/{n}')
    open(OUT+'/.nojekyll','w').write('')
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
<meta name="viewport" content="width=device-width, initial-scale=1">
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
        return f'''<div class="wrap"><header class="f-top"><a class="f-logo" href="{r}index.html"><span class="f-logo-box">1111</span><span>Film</span></a><nav class="f-nav2"><a href="{r}index.html">الرئيسية</a><a href="{r}all.html">كل الصفحات</a></nav><div class="f-search"><input id="q" type="search" placeholder="ابحث باسم فيلم أو مسلسل أو مخرج أو ممثل" autocomplete="off" aria-label="بحث"><div id="res"></div></div></header>
<main>
'''
    def foot(d):
        r=rel(d)
        return f'''</main>
<div class="note"><b>عن البيانات.</b> العناوين والأوصاف والبوسترات والتقييمات وأسماء الممثلين والمخرجين وروابط الإعلانات من TMDB. تتجدد البيانات يوميا ولا نحتفظ بها أكثر من 6 أشهر. آخر تحديث: {TODAY_AR}. الإعلانات مضمّنة من يوتيوب وتعمل حسب شروطه.</div>
<div class="f-attr"><img src="{r}tmdb.svg" alt="TMDB" height="14"><p dir="ltr">This website uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.</p><p>الموقع للاستعمال غير التجاري، بدون إعلانات ولا يحقق أي ربح.</p></div>
<p class="closing">Film 1111 · موقع مستقل غير تابع لأي قاعدة بيانات أخرى.</p>
</div>
<script src="{r}search.js"></script>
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
        page+='<dl class="facts">'+''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k,v in facts)+'</dl>'
        if i['cast']:
            page+='<section class="f-section"><div class="f-section-head"><h2>الممثلون</h2><span>من TMDB</span></div><ul class="cast">'+''.join(f'<li>{plink(a)}'+(f'<small dir="ltr">{E(a["ch"])}</small>' if a['ch'] else '')+'</li>' for a in i['cast'])+'</ul></section>'
        gs={s for s,_ in i['gens']}
        sim=sorted([x for x in items if x['slug']!=i['slug'] and x['k']==i['k'] and gs&{s for s,_ in x['gens']}],key=lambda x:-x['score'])[:12]
        page+=row('أعمال مشابهة','من نفس النوع',sim,d)+foot(d)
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
    page+=row('أفلام رائجة','الأكثر شعبية على TMDB',films,0)
    page+=row('مسلسلات رائجة','الأكثر شعبية على TMDB',series,0)
    page+=row('الأعلى تقييما','تقييم مستخدمي TMDB، لأعمال لها 2000 تقييم أو أكثر',top_,0,lambda i:f"★ {i['rating']:.1f}")
    page+=f'<section class="f-section"><div class="f-section-head"><h2>تصفح حسب النوع</h2></div><div class="f-chips">{chips([(g["slug"],g["ar"]) for g in gtop],0)}</div></section>'+foot(0)
    open(OUT+'/index.html','w').write(page)
    # all.html
    page=head('كل الأفلام والمسلسلات والمخرجين والممثلين | Film 1111','فهرس كامل لصفحات Film 1111: الأفلام والمسلسلات والمخرجون والممثلون.',0,'all.html')+top(0)
    page+='<h1 class="h1">كل الصفحات</h1><h2 class="h2">الأنواع</h2><div class="f-chips">'+chips([(g['slug'],g['ar']) for g in gen.values()],0)+'</div><h2 class="h2">الأفلام والمسلسلات</h2><ul class="idx">'+''.join(f'<li><a href="{turl(i,0)}">{E(name(i))}'+(f' <span dir="ltr">({E(i["t"])})</span>' if i['ar'] else '')+f' · {i["year"]}</a></li>' for i in sorted(items,key=lambda i:i['t'].lower()))+'</ul><h2 class="h2">المخرجون والممثلون</h2><ul class="idx" dir="ltr">'+''.join(f'<li><a href="{purl(p,0)}">{E(p["n"])}</a></li>' for p in sorted(people.values(),key=lambda p:p['n']))+'</ul>'+foot(0)
    open(OUT+'/all.html','w').write(page)
    idx=[[name(i),i['t'],f"t/{i['slug']}.html",kindAr(i)+' '+i['year']] for i in items]+[['',p['n'],f"person/{p['slug']}.html",'مخرج' if p['dir'] and not p['act'] else ('ممثل' if not p['dir'] else 'مخرج وممثل')] for p in people.values()]
    open(OUT+'/search-index.js','w').write('window.FILM_INDEX='+json.dumps(idx,ensure_ascii=False,separators=(',',':'))+';')
    # robots + sitemap
    urls=['index.html']+[os.path.relpath(os.path.join(r,f),OUT).replace(os.sep,'/') for r,_,fs in os.walk(OUT) for f in fs if f.endswith('.html') and f!='index.html']
    if SITE:
        open(OUT+'/sitemap.xml','w').write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'+''.join(f'<url><loc>{SITE}/{u if u!="index.html" else ""}</loc><lastmod>{TODAY_S}</lastmod></url>\n' for u in sorted(urls))+'</urlset>\n')
        open(OUT+'/robots.txt','w').write(f'User-agent: *\nAllow: /\n\nSitemap: {SITE}/sitemap.xml\n')
    else: open(OUT+'/robots.txt','w').write('User-agent: *\nAllow: /\n')
    print(f'DONE titles={len(items)} people={len(people)} genres={len(gen)} pages={len(urls)} site={SITE or "-"} trailers={sum(1 for i in items if i["yt"])} calls={calls} failed={fails} {time.time()-t0:.0f}s')
main()
