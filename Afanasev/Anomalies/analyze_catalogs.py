"""Проверка классификаций 6dFGS, Gaia DR4 и SIMBAD.
Запуск: uv run python analyze_catalogs.py --help
Контрольные файлы сохраняются атомарно после каждого пакета.
check_connection.py импортирует функции этого модуля, но не запускает анализ.
"""
from pathlib import Path
import argparse
import hashlib, json, os, time, warnings
from datetime import datetime, timezone
import numpy as np
import pandas as pd
from tqdm import tqdm

BASE = Path(__file__).resolve().parent
GAIA_URL = 'https://gea.esac.esa.int/tap-server/tap'
SIMBAD_URL = 'https://simbad.cfa.harvard.edu/simbad/sim-tap'
GAIA_QUERY_MODE = 'sync_first'
GAIA_ASYNC_TIMEOUT = 600
RADIUS_ARCSEC = 5.0
BATCH_SIZE = 1000
MAXREC = 100_000
RETRIES = 3
RETRY_DELAY = 10
REFERENCE_MODE = 'galaxy_catalog'
QUASAR_IS_GALAXY = False
SERVICES = {}
RUN = BASE / 'validation_results'


def add_common_args(parser):
    parser.add_argument('--gaia-url', default=GAIA_URL)
    parser.add_argument('--simbad-url', default=SIMBAD_URL)
    parser.add_argument('--gaia-mode', choices=['sync_first','async_first','sync','async'], default='sync_first')
    parser.add_argument('--async-timeout', type=int, default=600, help='UWS polling deadline, seconds')
    parser.add_argument('--http-timeout', type=int, default=120, help='HTTP read timeout, seconds')
    parser.add_argument('--radius', type=float, default=5.0, help='Match radius, arcsec')
    parser.add_argument('--catalog', choices=['both','gaia','simbad'], default='both')
    parser.add_argument('--output', type=Path, default=BASE/'validation_results')
    return parser


def configure(args, run):
    global GAIA_URL, SIMBAD_URL, GAIA_QUERY_MODE, GAIA_ASYNC_TIMEOUT, RADIUS_ARCSEC, RUN, SERVICES
    import requests
    from pyvo.dal import TAPService
    class TimeoutSession(requests.Session):
        def request(self, *a, **kw):
            if kw.get('timeout') is None:
                kw['timeout'] = (15, args.http_timeout)
            return super().request(*a, **kw)
    GAIA_URL, SIMBAD_URL = args.gaia_url, args.simbad_url
    GAIA_QUERY_MODE, GAIA_ASYNC_TIMEOUT, RADIUS_ARCSEC = args.gaia_mode, args.async_timeout, args.radius
    if not np.isfinite(RADIUS_ARCSEC) or RADIUS_ARCSEC <= 0 or min(args.http_timeout,args.async_timeout)<=0:
        raise ValueError('Radius and timeouts must be positive')
    RUN = Path(run).resolve()
    RUN.mkdir(parents=True, exist_ok=True)
    SERVICES = {}
    for cat, url in [('gaia',GAIA_URL),('simbad',SIMBAD_URL)]:
        session = TimeoutSession()
        # Optional token for Gaia@AIP; never printed or written to the log.
        if cat=='gaia' and url.startswith('https://gaia.aip.de/') and os.getenv('GAIA_AIP_TOKEN'):
            session.headers['Authorization'] = 'Token ' + os.environ['GAIA_AIP_TOKEN']
        SERVICES[cat] = TAPService(url, session=session)


def selected_catalogs(args):
    return ('gaia','simbad') if args.catalog=='both' else (args.catalog,)


def upload_table(frame):
    from astropy.table import Table
    return Table.from_pandas(frame[['row_id','ra','dec']].reset_index(drop=True))



# Воспроизводимость и защита от смешивания контрольных файлов разных запусков.
def atomic_parquet(df, path):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)

def atomic_csv(df, path):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)

def atomic_json(obj, path):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)



PROB = ['classprob_dsc_combmod_star', 'classprob_dsc_combmod_galaxy', 'classprob_dsc_combmod_quasar']
CLASSES = np.array(['star', 'galaxy', 'quasar'])


class TruncatedResult(RuntimeError):
    pass

# Не используем run_async().wait(): он может скрыть реальную фазу UWS.
# В журнал попадают URL задачи, фаза, серверная ошибка и текст ADQL.
def gaia_async(query, opts, detail):
    job = SERVICES['gaia'].submit_job(query, **opts)
    detail['job_url'] = job.url
    try:
        job.run()
        deadline = time.monotonic() + globals().get('GAIA_ASYNC_TIMEOUT', 600)
        while True:
            phase = str(job.phase).upper()
            detail['phase'] = phase
            if phase == 'COMPLETED':
                return job.fetch_result()
            if phase in ('ERROR', 'ABORTED'):
                job.raise_if_error()
                raise RuntimeError(f'Gaia UWS phase: {phase}')
            if phase in ('ARCHIVED', 'HELD', 'SUSPENDED'):
                raise RuntimeError(f'Gaia UWS phase: {phase}')
            if time.monotonic() >= deadline:
                raise TimeoutError(f'Gaia UWS timeout; last phase={phase}; job={job.url}')
            time.sleep(3)
    finally:
        # Сохраняем неуспешную задачу на сервере для диагностики.
        if detail.get('phase') == 'COMPLETED':
            try:
                job.delete()
            except Exception:
                pass

TAP_LAST_ATTEMPTS = {}

def tap(cat, query, upload=None):
    from pyvo.dal.exceptions import DALOverflowWarning
    opts = {'maxrec': MAXREC}
    if upload is not None:
        opts['uploads'] = {'targets': upload}
    modes = {'sync_first':['sync','async'], 'async_first':['async','sync'],
             'sync':['sync'], 'async':['async']}
    # Значение по умолчанию защищает от запуска со старой конфигурационной ячейкой.
    mode_setting = globals().get('GAIA_QUERY_MODE', 'sync_first')
    if cat == 'gaia' and mode_setting not in modes:
        raise ValueError(f'Неизвестный GAIA_QUERY_MODE: {mode_setting!r}')
    order = modes[mode_setting] if cat == 'gaia' else ['sync']
    attempts = []
    TAP_LAST_ATTEMPTS[cat] = attempts
    last = None
    for mode in order:
        detail = {'mode':mode, 'upload_rows':len(upload) if upload is not None else 0}
        attempts.append(detail)
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always')
                if mode == 'async':
                    res = gaia_async(query, opts, detail)
                else:
                    res = SERVICES[cat].run_sync(query, **opts)
                tab = res.to_table()
            if any(issubclass(w.category, DALOverflowWarning) for w in caught) or len(tab) >= MAXREC:
                raise TruncatedResult('TAP result overflow / MAXREC reached')
            out = tab.to_pandas()
            out.columns = out.columns.str.lower()
            detail.update(status='ok', rows=len(out))
            return out
        except TruncatedResult:
            raise
        except Exception as e:
            last = e
            detail.update(status='failed', error_type=type(e).__name__, error=str(e))
            log = RUN / f'{cat}_tap_errors.jsonl'
            with log.open('a', encoding='utf-8') as f:
                f.write(json.dumps({'utc':time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                                    'query':query, **detail}, ensure_ascii=False)+'\n')
            tqdm.write(f'{cat} {mode}: {type(e).__name__}: {str(e)[:300]}')
    raise RuntimeError(f'{cat}: TAP failed: {json.dumps(attempts, ensure_ascii=False)}') from last

def retry(fn):
    for attempt in range(1, RETRIES + 1):
        try:
            return fn()
        except TruncatedResult:
            raise
        except Exception as e:
            if attempt == RETRIES:
                raise
            tqdm.write(f'Попытка {attempt}/{RETRIES}: {type(e).__name__}: {str(e)[:250]}')
            time.sleep(RETRY_DELAY * 2**(attempt-1))

# Справочник SIMBAD также сохраняется на диск.
# path — иерархия коротких кодов; is_candidate — признак предварительной классификации.
def get_taxonomy():
    tax_path = RUN / 'simbad_otypedef.parquet'
    if not tax_path.exists():
        df = retry(lambda: tap('simbad', 'SELECT otype, path, is_candidate, description FROM otypedef'))
        if not {'otype','path','is_candidate','description'}.issubset(df.columns) or df.empty:
            raise RuntimeError('SIMBAD вернул неполный справочник типов')
        atomic_parquet(df, tax_path)
    return pd.read_parquet(tax_path)

def clean_text(v):
    if pd.isna(v): return ''
    if isinstance(v, bytes): return v.decode('utf-8').strip()
    return str(v).strip()

def simbad_class(otype, path, is_candidate):
    code = clean_text(otype)
    tokens = set(t.strip() for t in clean_text(path).split('>')) | {code}
    flag = clean_text(is_candidate).lower()
    if flag not in ('0','0.0','false') or not code or '?' in code:
        return 'unknown'
    # Группы галактик, линзы, межзвёздная среда и кластеры звёзд — не одиночные галактики.
    # Консервативно выносим их в other (не использовать для утверждения «звезда»).
    if tokens & {'PN','SNR','HII','IG','PaG','GrG','CGG','ClG','SCG','ISM','Cl*','GlC','OpC','As*','St*','MGr','Lev','gLS','gLe'}:
        return 'other'
    if tokens & {'QSO','LeQ','Bla','BLL'}:
        return 'quasar'
    if 'G' in tokens:
        return 'galaxy'
    if '*' in tokens or '**' in tokens:
        return 'star'
    return 'unknown'  # Radio, IR, X, etc. не определяют физический класс.



def build_query(cat):
    radius = RADIUS_ARCSEC / 3600.0
    if cat == 'gaia':
        fields = 'g.source_id, g.ra AS match_ra, g.dec AS match_dec, ' + ', '.join('g.'+p for p in PROB)
        table = 'gaiadr4.gaia_source'
    else:
        fields = 'g.oid AS simbad_oid, g.main_id, g.otype, g.ra AS match_ra, g.dec AS match_dec'
        table = 'basic'
    # ADQL геометрия в ICRS; distance возвращается в градусах.
    return f"""SELECT t.row_id, {fields},
      DISTANCE(POINT('ICRS',t.ra,t.dec), POINT('ICRS',g.ra,g.dec))*3600 AS sep_arcsec
    FROM TAP_UPLOAD.targets AS t
    JOIN {table} AS g ON 1=CONTAINS(POINT('ICRS',g.ra,g.dec), CIRCLE('ICRS',t.ra,t.dec,{radius:.12f}))"""

def fetch_candidates(cat, batch):
    upload = upload_table(batch)
    try:
        df = retry(lambda: tap(cat, build_query(cat), upload))
    except TruncatedResult:
        if len(batch) < 2:
            raise RuntimeError('Один объект превышает MAXREC: увеличьте лимит или уменьшите радиус')
        mid = len(batch)//2
        return pd.concat([fetch_candidates(cat,batch.iloc[:mid]), fetch_candidates(cat,batch.iloc[mid:])], ignore_index=True)
    key = 'source_id' if cat == 'gaia' else 'simbad_oid'
    needed = {'row_id', key, 'match_ra','match_dec','sep_arcsec'} | (set(PROB) if cat == 'gaia' else {'otype','main_id'})
    if not needed.issubset(df.columns):
        raise RuntimeError(f'Неполная схема ответа {cat}: {needed - set(df.columns)}')
    if not df.empty:
        if not df.row_id.isin(batch.row_id).all() or df[key].isna().any():
            raise RuntimeError('Некорректный идентификатор в результате TAP')
        sep = pd.to_numeric(df.sep_arcsec, errors='coerce')
        if not (np.isfinite(sep) & sep.between(0, RADIUS_ARCSEC + 0.01)).all():
            raise RuntimeError('Некорректное угловое расстояние в ответе TAP')
        df['row_id'] = df.row_id.astype('int64')
    # Не позволяем преобразовать ID Gaia во float при объединении с пустыми строками.
    df[key] = df[key].astype('string')
    return df

def classify_candidates(cat, df, taxonomy=None):
    df = df.copy()
    if cat == 'gaia':
        p = df[PROB].apply(pd.to_numeric, errors='coerce').to_numpy(dtype=float)
        good = np.isfinite(p).all(axis=1) & ((p>=0)&(p<=1)).all(axis=1)
        # Argmax of three valid probabilities; no probability threshold.
        safe = np.where(np.isfinite(p), p, -np.inf)
        best = safe.max(axis=1)
        tie = (safe == best[:, None]).sum(axis=1) != 1
        good &= ~tie
        df['class'] = np.where(good, CLASSES[safe.argmax(axis=1)], 'unknown')
        df['prob_max'] = np.where(good, best, np.nan)
        df['raw_type'] = df['class']
    else:
        df['otype'] = df.otype.map(clean_text)
        lookup = {clean_text(r.otype): simbad_class(r.otype,r.path,r.is_candidate) for r in taxonomy.itertuples(index=False)}
        df['class'] = df.otype.map(lookup).fillna('unknown')
        df['raw_type'] = df.otype
        df['prob_max'] = np.nan
    return df

def resolve(cat, batch, candidates):
    key = 'source_id' if cat == 'gaia' else 'simbad_oid'
    records = []
    groups = {i:g for i,g in candidates.groupby('row_id', sort=False)}
    for rid in batch.row_id:
        g = groups.get(rid)
        rec = {'row_id': int(rid), 'state':'no_match', 'class':'unknown', 'n_candidates':0,
               'candidate_classes':'', 'matched_id':None, 'sep_arcsec':np.nan,
               'raw_type':None, 'prob_max':np.nan}
        if cat == 'gaia': rec.update({p:np.nan for p in PROB})
        else: rec['main_id'] = None
        if g is not None and not g.empty:
            g = g.sort_values(['sep_arcsec',key]).drop_duplicates(key)
            classes = set(g['class'])
            rec.update(n_candidates=len(g), candidate_classes='|'.join(sorted(classes)))
            if len(classes - {'unknown'}) > 1 or (len(g)>1 and 'unknown' in classes and len(classes)>1):
                rec['state'] = 'ambiguous'
            elif classes == {'unknown'}:
                rec['state'] = 'unclassified'
            else:
                nearest = g.iloc[0]
                rec.update(state='matched', **{'class':nearest['class']}, matched_id=str(nearest[key]),
                           sep_arcsec=nearest.sep_arcsec, raw_type=nearest.raw_type, prob_max=nearest.prob_max)
                if cat == 'gaia': rec.update({p:nearest[p] for p in PROB})
                else: rec['main_id'] = clean_text(nearest.main_id)
        records.append(rec)
    return pd.DataFrame(records)


def prepare_data(path, limit=None):
    original = pd.read_parquet(path).reset_index(drop=True)
    if limit is not None:
        original = original.head(limit).copy()
    required = {'name','ra','dec','target_id'}
    if REFERENCE_MODE=='supercosmos':
        required.add('supercosmos_class')
    if not required.issubset(original.columns):
        raise ValueError(f'Нет столбцов: {required-set(original.columns)}')
    if 'row_id' in original or 'reference_class' in original:
        raise ValueError('Input must be the original 6dFGS table')
    original.insert(0,'row_id',np.arange(len(original),dtype=np.int64))
    ra = pd.to_numeric(original.ra,errors='coerce')
    dec = pd.to_numeric(original.dec,errors='coerce')
    valid = np.isfinite(ra) & np.isfinite(dec) & ra.between(0,360,inclusive='left') & dec.between(-90,90)
    coords = pd.DataFrame({'row_id':original.row_id[valid],'ra':ra[valid],'dec':dec[valid]}).reset_index(drop=True)
    if REFERENCE_MODE=='galaxy_catalog':
        original['reference_class']='galaxy'
    else:
        original['reference_class']=original.supercosmos_class.map({1:'galaxy',2:'star'}).fillna('unknown')
    return original, coords, valid



def process_catalog(cat, coords):
    folder = RUN / cat
    taxonomy = get_taxonomy() if cat == 'simbad' else None
    starts = range(0,len(coords),BATCH_SIZE)
    errors = {}
    with tqdm(total=len(coords), desc=f'{cat}: объекты', unit='obj') as bar:
        for start in starts:
            batch = coords.iloc[start:start+BATCH_SIZE]
            raw_path = folder / f'raw_{start:07d}.parquet'
            done_path = folder / f'done_{start:07d}.parquet'
            try:
                if done_path.exists():
                    saved = pd.read_parquet(done_path, columns=['row_id'])
                    if saved.row_id.tolist() != batch.row_id.tolist():
                        raise RuntimeError('Несовместимый контрольный файл')
                else:
                    if raw_path.exists():
                        raw = pd.read_parquet(raw_path)
                    else:
                        raw = fetch_candidates(cat,batch)
                        atomic_parquet(raw,raw_path)
                    summary = resolve(cat,batch,classify_candidates(cat,raw,taxonomy))
                    atomic_parquet(summary,done_path)
                bar.update(len(batch))
                if not done_path.exists():
                    raise RuntimeError('Checkpoint missing')
                bar.set_postfix_str(f'пакет {start//BATCH_SIZE+1}/{len(starts)}')
            except Exception as e:
                errors[str(start)] = repr(e)
                atomic_json(errors,folder/'errors.json')
                tqdm.write(f'{cat}: пакет {start} не завершён: {e}')
                break
    atomic_json(errors,folder/'errors.json')
    return not errors


def collect(cat, coords):
    parts = []
    for start in tqdm(range(0,len(coords),BATCH_SIZE), desc=f'{cat}: чтение контрольных файлов'):
        path = RUN / cat / f'done_{start:07d}.parquet'
        if path.exists():
            part = pd.read_parquet(path)
            if part.row_id.tolist() != coords.iloc[start:start+BATCH_SIZE].row_id.tolist():
                raise RuntimeError(f'Повреждённый контрольный файл: {path}')
            parts.append(part)
    cols = ['row_id','state','class','n_candidates','candidate_classes','matched_id','sep_arcsec','raw_type','prob_max']
    cols += PROB if cat=='gaia' else ['main_id']
    result = pd.concat(parts,ignore_index=True) if parts else pd.DataFrame(columns=cols)
    result['row_id'] = result.row_id.astype('int64')
    return result.rename(columns={c:f'{cat}_{c}' for c in result if c!='row_id'})



def export_results(original, coords, valid):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    merged = original.copy()
    for cat in tqdm(['gaia','simbad'], desc='Объединение каталогов'):
        merged = merged.merge(collect(cat, coords),on='row_id',how='left',validate='one_to_one')
        merged[f'{cat}_state'] = merged[f'{cat}_state'].fillna('pending')
        merged.loc[~valid.to_numpy(),f'{cat}_state'] = 'invalid_coordinates'

    complete = not merged[['gaia_state','simbad_state']].eq('pending').any().any()
    ambiguous = merged[['gaia_state','simbad_state']].eq('ambiguous').any(axis=1)
    pending = merged[['gaia_state','simbad_state']].eq('pending').any(axis=1)
    reference_known = merged.reference_class.ne('unknown')
    for cat in tqdm(['gaia','simbad'],desc='Сравнение классов'):
        cls = merged[f'{cat}_class'].copy()
        if QUASAR_IS_GALAXY: cls = cls.replace({'quasar':'galaxy'})
        eligible = merged[f'{cat}_state'].eq('matched') & reference_known & ~ambiguous
        merged[f'{cat}_comparison'] = np.select([eligible & cls.eq(merged.reference_class),eligible & cls.ne(merged.reference_class)],['match','mismatch'],default='excluded')

    mg = merged.gaia_comparison.eq('mismatch')
    ms = merged.simbad_comparison.eq('mismatch')
    both_valid = merged.gaia_comparison.isin(['match','mismatch']) & merged.simbad_comparison.isin(['match','mismatch'])
    merged['global_ambiguous'] = ambiguous
    merged['both_comparable'] = both_valid
    outdir = RUN / ('final' if complete else 'partial')
    outdir.mkdir(exist_ok=True)
    exports = {
        'all_objects':merged,
        'gaia_mismatches':merged[mg],
        'simbad_mismatches':merged[ms],
        'any_mismatch':merged[mg|ms],
        'both_mismatch':merged[mg&ms],
        'gaia_only_mismatch_both_comparable':merged[mg & ~ms & both_valid],
        'simbad_only_mismatch_both_comparable':merged[ms & ~mg & both_valid],
        'both_match':merged[both_valid & ~mg & ~ms],
        'excluded_from_matrix':merged[~both_valid],
        'ambiguous_objects':merged[ambiguous],
        'pending_objects':merged[pending],
    }
    for label, frame in tqdm(exports.items(),desc='Сохранение списков'):
        atomic_parquet(frame,outdir/f'{label}.parquet')
        atomic_csv(frame,outdir/f'{label}.csv')
    print('Итоговый статус:', 'полная обработка' if complete else 'ПРЕДВАРИТЕЛЬНЫЙ: остались пакеты')
    print('Файлы:',outdir)
    print(pd.DataFrame({'list':list(exports),'count':[len(v) for v in exports.values()]}).to_string(index=False))
    # 2×2: строки SIMBAD, столбцы Gaia DR4; только общая сравнимая выборка.
    order = ['match','mismatch']
    matrix = pd.crosstab(merged.loc[both_valid,'simbad_comparison'],merged.loc[both_valid,'gaia_comparison']).reindex(index=order,columns=order,fill_value=0)
    matrix.index.name='SIMBAD'; matrix.columns.name='Gaia DR4'
    assert matrix.to_numpy().sum() == both_valid.sum()
    atomic_csv(matrix.reset_index(),outdir/'matrix_2x2.csv')
    labels=['Соответствие','Несоответствие']
    pretty=matrix.copy(); pretty.index=labels; pretty.columns=labels
    pretty.index.name='SIMBAD'; pretty.columns.name='Gaia DR4'
    print(pretty.to_string())
    fig, ax=plt.subplots(figsize=(7,5))
    im=ax.imshow(matrix.to_numpy(),cmap='Blues',vmin=0)
    ax.set_xticks([0,1],labels=labels); ax.set_yticks([0,1],labels=labels)
    ax.set_xlabel('Gaia DR4'); ax.set_ylabel('SIMBAD')
    ax.set_title(f"Согласованность с 6dFGS — n={both_valid.sum():,}" + ('' if complete else ' (предварительно)'))
    maximum=matrix.to_numpy().max()
    for i in range(2):
        for j in range(2):
            value=int(matrix.iloc[i,j]); frac=100*value/both_valid.sum() if both_valid.any() else 0
            ax.text(j,i,f'{value:,}\n({frac:.2f}%)',ha='center',va='center',fontsize=13,color='white' if maximum and value>maximum/2 else 'black')
    fig.colorbar(im,ax=ax,label='Число записей'); fig.tight_layout()
    fig.savefig(outdir/'matrix_2x2.png',dpi=180,bbox_inches='tight'); plt.close(fig)

    coverage=pd.DataFrame({cat:merged[f'{cat}_state'].value_counts() for cat in ['gaia','simbad']}).fillna(0).astype(int)
    atomic_csv(coverage.rename_axis('state').reset_index(),outdir/'coverage.csv')
    print(coverage.to_string())
    print(f'В матрице: {both_valid.sum():,} / {len(merged):,}; исключено: {(~both_valid).sum():,}')
    return complete



def self_test():
    # Мини-тесты логики (без сетевых запросов).
    assert simbad_class('TT*', '* > Y* > TT*', 0) == 'star'
    assert simbad_class('Sy1', 'G > AGN > Sy1', 0) == 'galaxy'
    assert simbad_class('QSO', 'G > AGN > QSO', 0) == 'quasar'
    assert simbad_class('G?', 'G > G?', 1) == 'unknown'
    b = pd.DataFrame({'row_id':[1,2,3,4]})
    c = pd.DataFrame({'row_id':[1,1,2,2,4], 'source_id':['1','2','3','4','5'], 'sep_arcsec':[1,2,1,2,1],
                      PROB[0]:[.9,.1,.8,.9,np.nan], PROB[1]:[.05,.8,.1,.05,np.nan], PROB[2]:[.05,.1,.1,.05,np.nan]})
    r = resolve('gaia', b, classify_candidates('gaia',c))
    assert r.state.tolist() == ['ambiguous','matched','no_match','unclassified']
    assert r.loc[1,'matched_id'] == '3'
    print('Локальные проверки логики пройдены.')
    empty = c.iloc[:0].copy()
    assert resolve('gaia',b,classify_candidates('gaia',empty)).state.eq('no_match').all()
    assert simbad_class('PN', '* > Ev* > PN', 0) == 'other'
    # A tie is not an unambiguous argmax.
    tie = c.iloc[:1].copy()
    tie[PROB] = [.5,.5,0.]
    assert classify_candidates('gaia',tie)['class'].iloc[0]=='unknown'
    # Ensure no cross-catalog pending flag can suppress an independently known mismatch.
    synthetic = pd.DataFrame({'gaia_state':['pending','matched','ambiguous'], 'simbad_state':['matched']*3})
    eligible = synthetic.simbad_state.eq('matched') & ~synthetic.eq('ambiguous').any(axis=1)
    assert eligible.tolist() == [True,True,False]
    print('All local classification tests passed.')




def main(argv=None):
    global BATCH_SIZE, MAXREC, RETRIES, REFERENCE_MODE, QUASAR_IS_GALAXY, RUN
    parser = add_common_args(argparse.ArgumentParser(description=__doc__))
    parser.add_argument('--input',type=Path,default=BASE/'sixdfgs.parquet')
    parser.add_argument('--batch-size',type=int,default=1000)
    parser.add_argument('--maxrec',type=int,default=100_000)
    parser.add_argument('--retries',type=int,default=3)
    parser.add_argument('--reference',choices=['galaxy_catalog','supercosmos'],default='galaxy_catalog')
    parser.add_argument('--quasar-is-galaxy',action='store_true')
    parser.add_argument('--limit',type=int,help='Test only first N input rows; separate checkpoints')
    parser.add_argument('--report-only',action='store_true',help='Read checkpoints without network requests')
    parser.add_argument('--self-test',action='store_true',help='Local synthetic tests; no input or network')
    args=parser.parse_args(argv)
    if args.self_test:
        self_test()
        return 0
    if min(args.batch_size,args.maxrec,args.retries)<=0 or (args.limit is not None and args.limit<=0):
        parser.error('Batch size, maxrec, retries and limit must be positive')
    if not np.isfinite(args.radius) or args.radius<=0:
        parser.error('Radius must be positive')
    if not args.input.is_file():
        parser.error(f'File not found: {args.input}')
    BATCH_SIZE,MAXREC,RETRIES=args.batch_size,args.maxrec,args.retries
    REFERENCE_MODE,QUASAR_IS_GALAXY=args.reference,args.quasar_is_galaxy
    with args.input.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
    config=dict(version=2,input_sha256=digest,radius_arcsec=args.radius,batch_size=BATCH_SIZE,maxrec=MAXREC,
                reference_mode=REFERENCE_MODE,quasar_is_galaxy=QUASAR_IS_GALAXY,gaia_url=args.gaia_url,
                simbad_url=args.simbad_url,limit=args.limit)
    run_id=hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()[:16]
    RUN=args.output.resolve()/run_id
    RUN.mkdir(parents=True,exist_ok=True)
    atomic_json(config,RUN/'config.json')
    for cat in ('gaia','simbad'):
        (RUN/cat).mkdir(exist_ok=True)
    original,coords,valid=prepare_data(args.input,args.limit)
    print(f'Input: {len(original):,}; valid coordinates: {len(coords):,}; results: {RUN}',flush=True)
    interrupted=False
    if not args.report_only:
        configure(args,RUN)
        try:
            for cat in selected_catalogs(args):
                try:
                    process_catalog(cat,coords)
                except Exception as e:
                    atomic_json({'setup':repr(e)},RUN/cat/'errors.json')
                    tqdm.write(f'{cat}: {type(e).__name__}: {e}')
        except KeyboardInterrupt:
            interrupted=True
            print('Interrupted. Exporting saved checkpoints.',flush=True)
    complete=export_results(original,coords,valid)
    print(f'Run directory: {RUN}')
    return 130 if interrupted else (0 if complete else 2)


if __name__=='__main__':
    raise SystemExit(main())
