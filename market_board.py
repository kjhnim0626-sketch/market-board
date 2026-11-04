"""시장 그룹판 — 한국(업종 시총가중 지수)·미국·일본·유럽·중국 추세 보드를 index.html로 만든다.

실행:  python market_board.py           (매일 장 마감 후 1회)
       python market_board.py --cache   (오늘 받은 데이터를 재사용, 화면만 다시 그릴 때)
"""
import os, re, sys, json, html, pickle, warnings, datetime as dt
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode, unquote
from urllib.request import urlopen

import numpy as np
import pandas as pd
import yfinance as yf
import FinanceDataReader as fdr

warnings.filterwarnings('ignore')
BASE = Path(__file__).parent
OUT = BASE / 'index.html'
CACHE = BASE / 'cache'
KR_MIN_CAP = 1e11          # 시총 1000억 원 이상만 업종 지수에 넣는다
KST = dt.timezone(dt.timedelta(hours=9))
MA_LINES = [(200, 'm200'), (120, 'm120'), (50, 'm50')]   # 차트에 그리는 일 이평선
MA = {'일': ('D', 50), '주': ('W', 30), '월': ('M', 10)}

# ── 해외 구성: (티커, 이름) ──────────────────────────────────────────────
SECTIONS = [
    dict(region='us', title='미국 — 지수·섹터·산업 ETF', bench='SPY',
         indices=[('SPY', 'S&P 500'), ('QQQ', '나스닥100'), ('IWM', '러셀2000'), ('RSP', 'S&P 500 동일가중')],
         items=[('XLK', '기술'), ('SMH', '반도체'), ('IGV', '소프트웨어'), ('XLC', '커뮤니케이션'),
                ('XLY', '경기소비재'), ('XRT', '소매'), ('XLP', '필수소비재'), ('XLV', '헬스케어'),
                ('XBI', '바이오'), ('IHI', '의료기기'), ('XLF', '금융'), ('KRE', '지방은행'),
                ('XLE', '에너지'), ('XOP', '석유·가스 개발'), ('XLI', '산업재'), ('ITA', '항공·방산'),
                ('IYT', '운송'), ('XLB', '소재'), ('GDX', '금광'), ('XME', '금속·광업'),
                ('XLU', '유틸리티'), ('XLRE', '부동산'), ('ITB', '주택건설'), ('ARKK', '혁신성장(투기 성향)'),
                ('TAN', '태양광'), ('URA', '우라늄')]),
    dict(region='jp', title='일본 — 지수·TOPIX-17 업종 ETF', bench='1306.T',
         indices=[('^N225', '닛케이225'), ('1306.T', 'TOPIX'), ('2516.T', '그로스250')],
         items=[('1617.T', '식품'), ('1618.T', '에너지자원'), ('1619.T', '건설·자재'), ('1620.T', '소재·화학'),
                ('1622.T', '자동차·수송기'), ('1623.T', '철강·비철'), ('1624.T', '기계'), ('1625.T', '전기·정밀'),
                ('1626.T', '정보통신·서비스'), ('1627.T', '전력·가스'), ('1628.T', '운수·물류'), ('1629.T', '상사·도매'),
                ('1630.T', '소매'), ('1631.T', '은행'), ('1632.T', '금융(은행 제외)'), ('1633.T', '부동산'),
                ('2644.T', '반도체')]),
    dict(region='eu', title='유럽 — 지수·STOXX 600 업종 ETF', bench='^STOXX',
         indices=[('^STOXX', 'STOXX 600'), ('^STOXX50E', '유로스톡스50'), ('^GDAXI', '독일 DAX'),
                  ('^FCHI', '프랑스 CAC40'), ('^FTSE', '영국 FTSE100')],
         items=[('EXV1.DE', '은행'), ('EXH2.DE', '금융서비스'), ('EXH5.DE', '보험'), ('EXV3.DE', '기술'),
                ('EXV2.DE', '통신'), ('EXH6.DE', '미디어'), ('EXV4.DE', '헬스케어'), ('EXV5.DE', '자동차·부품'),
                ('EXH7.DE', '생활용품'), ('EXH3.DE', '음식료'), ('EXH8.DE', '소매'), ('EXV9.DE', '여행·레저'),
                ('EXH4.DE', '산업재'), ('EXV8.DE', '건설·자재'), ('EXV7.DE', '화학'), ('EXV6.DE', '기초자원'),
                ('EXH1.DE', '석유·가스'), ('EXH9.DE', '유틸리티'), ('EXI5.DE', '부동산'), ('DFEN.DE', '방산(글로벌)')]),
    dict(region='cn', title='중국 — 미국 상장 ETF', bench='MCHI',
         indices=[('MCHI', 'MSCI 중국'), ('FXI', '중국 대형주50'), ('ASHR', 'CSI300 A주')],
         items=[('KWEB', '인터넷'), ('CQQQ', '기술'), ('KTEC', '항셍테크'), ('CHIQ', '경기소비재'),
                ('KURE', '헬스케어'), ('KGRN', '클린테크'), ('CNXT', '창업판(ChiNext)'), ('CNYA', 'MSCI A주'),
                ('PGJ', '나스닥 골든드래곤')]),
    dict(region='cn', title='중국 — 홍콩 상장 지수·ETF', bench='^HSI',
         indices=[('^HSI', '항셍'), ('^HSCE', '항셍중국기업(H주)'), ('3033.HK', '항셍테크'), ('000001.SS', '상하이종합')],
         items=[('3188.HK', 'CSI300'), ('2822.HK', 'FTSE A50'), ('3147.HK', '창업판(ChiNext)'),
                ('3191.HK', '반도체'), ('2826.HK', '클라우드'), ('2845.HK', '전기차·배터리'),
                ('2809.HK', '클린에너지'), ('2820.HK', '바이오'), ('3069.HK', '항셍바이오'), ('3110.HK', '항셍고배당')]),
]
KR_INDICES = [('^KS11', '코스피'), ('^KQ11', '코스닥')]
REGIONS = [('kr', '한국'), ('us', '미국'), ('jp', '일본'), ('eu', '유럽'), ('cn', '중국'), ('macro', '매크로'), ('mon', '수출·소비')]

# ── 매크로(일간): (출처, 코드, 이름, 금리형 — 변화를 bp로, 설명) ──────────────
MACRO = [('fred', 'DGS10', '미국 10년 국채금리', True, '미 국채 10년물 수익률(FRED DGS10)'),
         ('fred', 'BAMLH0A0HYM2', '하이일드 스프레드', True, 'ICE BofA 미국 하이일드 OAS — 오르면 신용 위험이 커진다는 뜻'),
         ('yf', 'DX-Y.NYB', '달러인덱스', False, 'ICE 달러인덱스(DXY)'),
         ('yf', 'GC=F', '금', False, 'COMEX 금 선물'), ('yf', 'HG=F', '구리', False, 'COMEX 구리 선물'),
         ('yf', 'NG=F', '천연가스', False, 'NYMEX 헨리허브 천연가스 선물'),
         ('yf', 'BDRY', '해운운임(건화물선)', False, 'BDI 운임선물 ETF — 컨테이너(SCFI)는 무료 API가 없어 건화물선 운임으로 대신')]

# ── 월간: 한국은행 수출물가(품목별, 달러기준) · 관세청 수출 · FRED ─────────────
ECOS_ITEMS = [('30911201AA', 'D램 수출물가'), ('30911202AA', '플래시메모리 수출물가')]
TRADE = [('8542', '반도체 수출', 'HS 8542 집적회로'), ('3304', '화장품 수출', 'HS 3304'),
         ('190230', '라면 수출', 'HS 190230'), ('2105', '아이스크림 수출', 'HS 2105')]
FRED_M = ['RSAFS', 'UMCSENT']
TRADE_REGIONS = [('미국', 'US'), ('일본', 'JP'), ('중국', 'CN'), ('홍콩·대만', 'HK TW'),
                 ('유럽', 'DE FR NL IT ES PL GB BE SE AT CZ DK FI IE PT GR HU RO SK SI BG HR LT LV EE LU CY MT CH NO'),
                 ('중동', 'AE SA KW QA OM BH IL JO IQ IR LB YE SY'), ('동남아', 'VN TH SG MY ID PH KH MM LA BN'),
                 ('러시아·CIS', 'RU KZ KG UZ BY AM AZ TJ TM MD')]
REGION_OF = {c: r for r, cs in TRADE_REGIONS for c in cs.split()}
# 국가코드 없이 전체 조회가 안 될 때 합산할 주요 교역국
TRADE_FALLBACK = 'US JP CN HK TW VN TH SG MY ID PH IN AU CA MX DE FR NL IT ES PL GB BE AE SA KW QA IL RU KZ KG'.split()

# ── 한국 업종: KSIC 업종 → 그룹 ─────────────────────────────────────────
KR_GROUPS = {
    '반도체': ['반도체 제조업'],
    'IT하드웨어·전자부품': ['전자부품 제조업', '통신 및 방송 장비 제조업', '컴퓨터 및 주변장치 제조업', '영상 및 음향기기 제조업',
                       '측정, 시험, 항해, 제어 및 기타 정밀기기 제조업; 광학기기 제외', '사진장비 및 광학기기 제조업',
                       '마그네틱 및 광학 매체 제조업', '전구 및 조명장치 제조업'],
    '2차전지·전기장비': ['일차전지 및 이차전지 제조업', '전동기, 발전기 및 전기 변환 · 공급 · 제어 장치 제조업',
                    '절연선 및 케이블 제조업', '기타 전기장비 제조업'],
    '자동차·부품': ['자동차용 엔진 및 자동차 제조업', '자동차 신품 부품 제조업', '고무제품 제조업', '자동차 차체나 트레일러 제조업',
                '자동차 판매업', '자동차 부품 및 내장품 판매업'],
    '조선': ['선박 및 보트 건조업'],
    '방산·우주항공': ['항공기,우주선 및 부품 제조업', '무기 및 총포탄 제조업', '그외 기타 운송장비 제조업'],
    '기계·산업재': ['특수 목적용 기계 제조업', '일반 목적용 기계 제조업', '구조용 금속제품, 탱크 및 증기발생기 제조업',
               '기타 금속 가공제품 제조업', '기계장비 및 관련 물품 도매업', '산업용 기계 및 장비 임대업'],
    '건설·건자재': ['토목 건설업', '건물 건설업', '건축기술, 엔지니어링 및 관련 기술 서비스업', '시멘트, 석회, 플라스터 및 그 제품 제조업',
               '기타 비금속 광물제품 제조업', '유리 및 유리제품 제조업', '내화, 비내화 요업제품 제조업', '전기 및 통신 공사업',
               '실내건축 및 건축마무리 공사업', '기반조성 및 시설물 축조관련 전문공사업', '건물설비 설치 공사업', '나무제품 제조업'],
    '화학·소재': ['기초 화학물질 제조업', '기타 화학제품 제조업', '합성고무 및 플라스틱 물질 제조업', '화학섬유 제조업',
              '플라스틱제품 제조업', '비료, 농약 및 살균, 살충제 제조업', '펄프, 종이 및 판지 제조업',
              '골판지, 종이 상자 및 종이용기 제조업', '기타 종이 및 판지 제품 제조업'],
    '철강·비철금속': ['1차 철강 제조업', '1차 비철금속 제조업'],
    '에너지·유틸리티': ['석유 정제품 제조업', '전기업', '연료용 가스 제조 및 배관공급업', '증기, 냉·온수 및 공기조절 공급업',
                  '연료 소매업', '폐기물 처리업'],
    '바이오·헬스케어': ['기초 의약물질 제조업', '의약품 제조업', '의료용품 및 기타 의약 관련제품 제조업', '의료용 기기 제조업',
                  '자연과학 및 공학 연구개발업', '기타 과학기술 서비스업'],
    '인터넷·소프트웨어': ['소프트웨어 개발 및 공급업', '자료처리, 호스팅, 포털 및 기타 인터넷 정보매개 서비스업',
                   '컴퓨터 프로그래밍, 시스템 통합 및 관리업', '기타 정보 서비스업'],
    '미디어·엔터·게임': ['오디오물 출판 및 원판 녹음업', '영화, 비디오물, 방송프로그램 제작 및 배급업', '텔레비전 방송업', '광고업',
                   '창작 및 예술관련 서비스업'],
    '통신': ['전기 통신업'],
    '화장품·의류·생활용품': ['봉제의복 제조업', '가죽, 가방 및 유사제품 제조업', '신발 및 신발 부분품 제조업', '방적 및 가공사 제조업',
                     '직물직조 및 직물제품 제조업', '생활용품 도매업', '가정용 기기 제조업', '가구 제조업', '그외 기타 제품 제조업',
                     '그외 기타 개인 서비스업', '개인 및 가정용품 임대업', '개인 및 가정용품 수리업', '상품 종합 도매업'],
    '음식료·유통': ['기타 식품 제조업', '담배 제조업', '알코올음료 제조업', '비알코올음료 및 얼음 제조업', '동·식물성 유지 및 낙농제품 제조업',
               '동물용 사료 및 조제식품 제조업', '곡물가공품, 전분 및 전분제품 제조업', '수산물 가공 및 저장 처리업',
               '도축, 육류 가공 및 저장 처리업', '어로 어업', '작물 재배업', '음·식료품 및 담배 도매업', '종합 소매업',
               '기타 상품 전문 소매업', '무점포 소매업', '섬유, 의복, 신발 및 가죽제품 소매업', '가전제품 및 정보통신장비 소매업'],
    '운송': ['해상 운송업', '항공 여객 운송업', '기타 운송관련 서비스업', '도로 화물 운송업', '육상 여객 운송업', '운송장비 임대업'],
    '레저·교육·서비스': ['유원지 및 기타 오락관련 서비스업', '여행사 및 기타 여행보조 서비스업', '일반 및 생활 숙박시설 운영업',
                   '일반 교습 학원', '기타 교육기관', '서적, 잡지 및 기타 인쇄물 출판업', '경비, 경호 및 탐정업',
                   '기타 사업지원 서비스업', '기타 전문 서비스업', '전문디자인업', '그외 기타 전문, 과학 및 기술 서비스업'],
    '은행·금융지주': ['은행 및 저축기관'],
    '증권': ['금융 지원 서비스업', '신탁업 및 집합투자업'],
    '보험': ['보험업', '재 보험업', '보험 및 연금관련 서비스업'],
    '지주·상사': ['기타 금융업', '회사 본부 및 경영 컨설팅 서비스업', '기타 전문 도매업', '상품 중개업'],
    '부동산·리츠': ['부동산 임대 및 공급업'],
}
FINANCE = {'은행·금융지주', '증권', '보험', '지주·상사'}
# 주요제품 키워드로 다시 분류: (그룹, 키워드, 이 그룹에서만 옮김 — None이면 금융 외 전부)
KR_KEYWORDS = [
    ('반도체', ('반도체',), None),
    ('2차전지·전기장비', ('이차전지', '2차전지', '양극재', '음극재', '전해액', '분리막', '배터리'),
     {'화학·소재', '기계·산업재', 'IT하드웨어·전자부품', '철강·비철금속'}),
    ('화장품·의류·생활용품', ('화장품',), {'화학·소재', '음식료·유통'}),
    ('미디어·엔터·게임', ('게임',), {'인터넷·소프트웨어'}),
]
KR_OVERRIDE = {'005930': '반도체', '105560': '은행·금융지주', '055550': '은행·금융지주', '086790': '은행·금융지주',
               '316140': '은행·금융지주', '138930': '은행·금융지주', '175330': '은행·금융지주', '139130': '은행·금융지주',
               '138040': '은행·금융지주', '071050': '증권'}


# ── 데이터 ──────────────────────────────────────────────────────────────
def download(tickers, chunk=300):
    frames = []
    for i in range(0, len(tickers), chunk):
        part = yf.download(tickers[i:i + chunk], period='3y', auto_adjust=True, progress=False, threads=True)['Close']
        frames.append(part)
    df = pd.concat(frames, axis=1)
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    return df[~df.index.duplicated()].sort_index().replace(0, np.nan)


def kr_universe():
    lst = fdr.StockListing('KRX')[['Code', 'Name', 'Market', 'Marcap', 'Stocks']]
    desc = fdr.StockListing('KRX-DESC')[['Code', 'Industry', 'Products']]
    u = lst.merge(desc, on='Code')
    u = u[(u.Marcap >= KR_MIN_CAP) & u.Market.isin(['KOSPI', 'KOSDAQ']) & u.Code.str.endswith('0')
          & ~u.Name.str.contains('스팩')].copy()
    ind2grp = {ind: g for g, inds in KR_GROUPS.items() for ind in inds}

    def classify(r):
        if r.Code in KR_OVERRIDE:
            return KR_OVERRIDE[r.Code]
        g = ind2grp.get(r.Industry)
        prod = r.Products if isinstance(r.Products, str) else ''
        if g and g not in FINANCE:
            for grp, kws, only in KR_KEYWORDS:
                if (only is None or g in only) and any(k in prod for k in kws):
                    return grp
        return g
    u['Group'] = u.apply(classify, axis=1)
    u = u.dropna(subset=['Group'])
    u['Ticker'] = u.Code + np.where(u.Market == 'KOSPI', '.KS', '.KQ')
    return u.sort_values('Marcap', ascending=False)


def cap_weighted(px, shares):
    """전일 시총 비중으로 일간 수익률을 이어 붙인 지수(100 시작)."""
    ret = px.pct_change(fill_method=None)
    ret = ret.where(ret.abs() <= 0.305)            # 상하한 ±30% 밖은 오류·신규상장으로 보고 제외
    w = (px.ffill() * shares).shift(1)
    ok = ret.notna() & w.notna()
    r = (ret.fillna(0) * w.where(ok, 0)).sum(axis=1) / w.where(ok, 0).sum(axis=1)
    return (1 + r.fillna(0)).cumprod() * 100


def fred(sid, years=3):
    start = dt.date.today() - dt.timedelta(days=365 * years + 40)
    s = pd.read_csv(f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={start}',
                    index_col=0, parse_dates=True, na_values='.').iloc[:, 0]
    return s.dropna().astype(float)


def ecos(item, months=50):
    """한국은행 수출물가지수(품목별, 402Y016) 달러기준. ECOS_KEY가 없으면 sample 키(10건씩)로 나눠 받는다."""
    key = os.environ.get('ECOS_KEY') or 'sample'
    step = 10 if key == 'sample' else 100
    p1 = pd.Period(dt.date.today(), 'M')
    p0 = p1 - months
    rows, i, total = [], 1, 1
    while i <= total:
        u = (f'https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/{i}/{i + step - 1}/402Y016/M/'
             f'{p0.strftime("%Y%m")}/{p1.strftime("%Y%m")}/{item}/D')
        r = json.loads(urlopen(u, timeout=30).read())['StatisticSearch']
        total, i = r['list_total_count'], i + step
        rows += r['row']
    return pd.Series({pd.to_datetime(x['TIME'], format='%Y%m'): float(x['DATA_VALUE']) for x in rows}).sort_index()


def trade_rows(hs, cnty, y0, y1):
    """관세청 품목별 국가별 수출입실적(공공데이터포털) — (연월, 국가, HS, 수출달러) 목록."""
    q = dict(serviceKey=unquote(os.environ['DATA_GO_KR_KEY']), strtYymm=y0, endYymm=y1, hsSgn=hs)
    if cnty:
        q['cntyCd'] = cnty
    for n in range(3):
        try:
            root = ET.fromstring(urlopen(f'https://apis.data.go.kr/1220000/nitemtrade/getNitemtradeList?{urlencode(q)}',
                                         timeout=60).read())
            break
        except Exception:
            if n == 2:
                raise
    code = root.findtext('.//resultCode')
    if code not in ('00', '0'):
        raise RuntimeError(f'{code} {root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg")}')
    return [(it.findtext('year'), it.findtext('statCd') or '', it.findtext('hsCd') or '', float(it.findtext('expDlr') or 0))
            for it in root.iter('item') if re.fullmatch(r'\d{4}\.\d{2}', it.findtext('year') or '')]


def trade(hs):
    """월별 × 국가별 수출액(달러) 표와, 주요국 합산(근사)인지 여부."""
    p1 = pd.Period(dt.date.today(), 'M')
    wins = [((p1 - 12 * k - 11).strftime('%Y%m'), (p1 - 12 * k).strftime('%Y%m')) for k in range(4)]
    try:
        rows, approx = [r for w in wins for r in trade_rows(hs, None, *w)], False
        if len({r[1] for r in rows}) < 5:
            raise ValueError('국가별 행 없음')
    except Exception as e:
        print(f'  {hs}: 전체 조회 실패({e}) → 주요 {len(TRADE_FALLBACK)}개국 합산')
        with ThreadPoolExecutor(8) as ex:
            parts = ex.map(lambda a: trade_rows(hs, *a), [(c, *w) for c in TRADE_FALLBACK for w in wins])
            rows, approx = [r for p in parts for r in p], True
    df = pd.DataFrame(rows, columns=['ym', 'cty', 'hs', 'v'])
    df = df[df.cty.str.fullmatch('[A-Z]{2}') & (df.hs.str.len() == df.hs.str.len().min())]   # 하위 HS가 섞이면 가장 굵은 단위만
    m = df.pivot_table(index='ym', columns='cty', values='v', aggfunc='sum').fillna(0)
    m.index = pd.to_datetime(m.index, format='%Y.%m')
    return m.sort_index(), approx


def external():
    """FRED·한국은행·관세청 데이터. 하나가 실패해도 나머지는 그린다(실패는 오류 문자열로 남김)."""
    out = {}

    def safe(k, f, *a):
        try:
            out[k] = f(*a)
        except Exception as e:
            out[k] = f'{type(e).__name__}: {e}'[:200]
            print('  실패', k, out[k])
    for _, sid, *_ in [m for m in MACRO if m[0] == 'fred']:
        safe(sid, fred, sid)
    for sid in FRED_M:
        safe(sid, fred, sid, 5)
    for code, _ in ECOS_ITEMS:
        safe(code, ecos, code)
    if os.environ.get('DATA_GO_KR_KEY'):
        for hs, *_ in TRADE:
            safe(hs, trade, hs)
    return out


def load(use_cache):
    CACHE.mkdir(exist_ok=True)
    f = CACHE / f'{dt.datetime.now(KST):%Y%m%d}.pkl'
    if use_cache and f.exists():
        data = pickle.loads(f.read_bytes())
    else:
        uni = kr_universe()
        overseas = sorted({t for s in SECTIONS for t, _ in s['indices'] + s['items']} | {t for t, _ in KR_INDICES}
                          | {m[1] for m in MACRO if m[0] == 'yf'})
        print(f'해외 {len(overseas)}개, 한국 {len(uni)}종목 다운로드…')
        data = dict(ov=download(overseas), kr=download(uni.Ticker.tolist()), uni=uni)
    if 'ext' not in data:
        print('FRED·한국은행·관세청…')
        data['ext'] = external()
    f.write_bytes(pickle.dumps(data))
    return data


# ── 지표 ────────────────────────────────────────────────────────────────
def resample(s, rule):
    return s if rule == 'D' else s.resample('W-FRI' if rule == 'W' else 'ME').last().dropna()


def trend_state(s, rule, n):
    s = resample(s, rule)
    ma = s.rolling(n).mean()
    if ma.dropna().shape[0] < 2:
        return None
    above, rising = s.iloc[-1] > ma.iloc[-1], ma.iloc[-1] > ma.iloc[-2]
    kind = 'up' if above and rising else 'down' if not above and not rising else 'mix'
    return kind, above


def ret_since(s, **offset):
    base = s.asof(s.index[-1] - pd.DateOffset(**offset))
    return (s.iloc[-1] / base - 1) * 100 if pd.notna(base) else np.nan


def stats(s, bench=None, rate=False):
    s = s.dropna()
    if len(s) < 260:
        return None
    badges = []
    for label, (rule, n) in MA.items():
        now, prev = trend_state(s, rule, n), trend_state(s.iloc[:-1], rule, n)
        if now:
            badges.append((label, now[0], now[1], now != prev))
    r3 = ret_since(s, months=3)
    st = dict(
        last=s.iloc[-1], date=s.index[-1], day=(s.iloc[-1] / s.iloc[-2] - 1) * 100,
        m1=ret_since(s, months=1), rel3=r3 - ret_since(bench.dropna(), months=3) if bench is not None else np.nan,
        dd52=(s.iloc[-1] / s[s.index > s.index[-1] - pd.Timedelta(weeks=52)].max() - 1) * 100,
        badges=badges, daily=s)
    if rate:                                   # 금리·스프레드는 % 대신 bp 변화
        bp = lambda **o: (s.iloc[-1] - s.asof(s.index[-1] - pd.DateOffset(**o))) * 100
        st.update(rate=True, day=(s.iloc[-1] - s.iloc[-2]) * 100, m1=bp(months=1), y1=bp(years=1))
    return st


# ── 그리기 ──────────────────────────────────────────────────────────────
def pct(v, digits=0, unit='%'):
    if pd.isna(v):
        return '–'
    v = round(v, digits)
    return f'{v:+.{digits}f}{unit}' if v else f'0{unit}'


def money(v):
    return f'{v / 1e8:,.0f}억$' if v >= 1e10 else f'{v / 1e8:.1f}억$' if v >= 1e8 else f'{v / 1e4:,.0f}만$'


def spark(s, level=None):
    W, H, L, R, T, B = 300, 112, 6, 246, 12, 88
    w = resample(s, 'W').iloc[-104:]
    mas = [(cls, resample(s.rolling(n).mean(), 'W').reindex(w.index)) for n, cls in MA_LINES]
    base = w.iloc[0]
    vals = pd.concat([w] + [m for _, m in mas])
    lo, hi = vals.min(), vals.max()
    span = (hi - lo) or 1
    x = lambda i: L + (R - L) * i / (len(w) - 1)
    y = lambda v: B - (B - T) * (v - lo) / span
    line = ' '.join(f'{x(i):.1f},{y(v):.1f}' for i, v in enumerate(w))
    mlines = ''.join(f'<polyline class="ma {cls}" points="'
                     + ' '.join(f'{x(i):.1f},{y(v):.1f}' for i, v in enumerate(m) if pd.notna(v)) + '"/>'
                     for cls, m in mas)
    end = (w.iloc[-1] / base - 1) * 100
    peak = (w.max() / base - 1) * 100
    ey = min(max(y(w.iloc[-1]) + 4, T + 14), B + 2)
    parts = [f'<svg viewBox="0 0 {W} {H}" class="sp">',
             f'{mlines}<polyline class="px" points="{line}"/>',
             f'<text x="{R + 4}" y="{ey:.1f}" class="lb end">{level or pct(end)}</text>']
    if peak - end >= 5 and not level:
        parts.append(f'<text x="{W - 2}" y="{T - 2}" class="lb pk" text-anchor="end">{pct(peak)}</text>')
    seen = set()
    for i, d in enumerate(w.index):
        if d.month in (1, 7) and (d.year, d.month) not in seen and d.day <= 7:
            seen.add((d.year, d.month))
            parts.append(f'<text x="{x(i):.1f}" y="{H - 6}" class="ax">{d:%y.%m}</text>')
    parts.append('</svg>')
    return ''.join(parts)


def card(name, sub, st, kind, tip=''):
    changed = any(b[3] for b in st['badges'])
    rate = st.get('rate')
    cls = 'card' + (' idx' if kind == 'index' else ' chg' if changed else '')
    day_cls = 'up' if st['day'] > 0 else 'down' if st['day'] < 0 else ''
    badges = ''.join(
        f'<span class="b {k}{" now" if c else ""}">{lab}{"▲" if above else "▼"}</span>'
        for lab, k, above, c in st['badges'])
    foot = (f'1개월 {pct(st["m1"], unit="bp")} · 1년 {pct(st["y1"], unit="bp")}' if rate
            else f'1개월 {pct(st["m1"])} · 3개월 상대 {pct(st["rel3"], unit="%p")}' if kind == 'item'
            else f'1개월 {pct(st["m1"])} · 52주 고점 대비 {pct(st["dd52"])}')
    day = pct(st['day'], 0, 'bp') if rate else pct(st['day'], 1)
    level = f'{st["last"]:.2f}%' if rate else None
    t = f' title="{html.escape(tip)}"' if tip else ''
    return (f'<div class="{cls}"{t}><div class="hd"><b>{html.escape(name)}</b><span class="tk">{html.escape(sub)}</span>'
            f'<span class="d {day_cls}">{day}</span></div>{spark(st["daily"], level)}'
            f'<div class="bd">{badges}</div><div class="ft">{foot}</div></div>')


def mspark(s, fmt):
    """월간 막대(전년 같은 달보다 크면 빨강·작으면 파랑) + 12개월 평균선, 최근 24개월."""
    W, H, L, R, T, B = 300, 112, 6, 246, 12, 88
    yoy, avg = s / s.shift(12) - 1, s.rolling(12).mean()
    w, a = s.iloc[-24:], avg.iloc[-24:]
    vals = pd.concat([w, a]).dropna()
    hi, lo = vals.max(), vals.min()
    lo -= (hi - lo) * 0.25
    span = (hi - lo) or 1
    bw = (R - L) / len(w)
    y = lambda v: B - (B - T) * (v - lo) / span
    parts = [f'<svg viewBox="0 0 {W} {H}" class="sp">']
    for i, (d, v) in enumerate(w.items()):
        g = yoy.get(d)
        c = ' up' if g > 0 else ' down' if g < 0 else ''
        parts.append(f'<rect class="bar{c}" x="{L + i * bw + bw * .15:.1f}" y="{y(v):.1f}" width="{bw * .7:.1f}" height="{B - y(v):.1f}"/>')
        if d.month in (1, 7):
            parts.append(f'<text x="{L + i * bw:.1f}" y="{H - 6}" class="ax">{d:%y.%m}</text>')
    parts.append('<polyline class="ma m50" points="'
                 + ' '.join(f'{L + (i + .5) * bw:.1f},{y(v):.1f}' for i, v in enumerate(a) if pd.notna(v)) + '"/>')
    ey = min(max(y(w.iloc[-1]) + 4, T + 14), B + 2)
    parts.append(f'<text x="{R + 4}" y="{ey:.1f}" class="lb end">{fmt(w.iloc[-1])}</text></svg>')
    return ''.join(parts)


def mcard(name, sub, s, fmt, tip=''):
    s = s.dropna().groupby(level=0).last().asfreq('MS')
    yoy = (s / s.shift(12) - 1) * 100
    s3 = s.rolling(3).sum()
    r3 = (s3 / s3.shift(12) - 1) * 100
    g = yoy.iloc[-1]
    chips = ''.join(f'<span class="b {"up" if v > 0 else "down" if v < 0 else "mix"}">{d.month}월 {pct(v)}</span>'
                    for d, v in yoy.iloc[-3:].items())
    t = f' title="{html.escape(tip)}"' if tip else ''
    return (f'<div class="card"{t}><div class="hd"><b>{html.escape(name)}</b><span class="tk">{html.escape(sub)}</span>'
            f'<span class="d {"up" if g > 0 else "down" if g < 0 else ""}"><small>전년비</small> {pct(g, 1)}</span></div>'
            f'{mspark(s, fmt)}<div class="bd">{chips}</div>'
            f'<div class="ft">{s.index[-1]:%y.%m} · 전월비 {pct((s.iloc[-1] / s.iloc[-2] - 1) * 100, 1)}'
            f' · 3개월 전년비 {pct(r3.iloc[-1])}</div></div>')


def mini(s):
    lo, hi = s.min(), s.max()
    pts = ' '.join(f'{70 * i / (len(s) - 1):.1f},{16 - 14 * (v - lo) / ((hi - lo) or 1):.1f}' for i, v in enumerate(s))
    return f'<svg viewBox="0 0 70 18"><polyline class="ms" points="{pts}"/></svg>'


def region_card(name, m):
    """국가별 수출 표 → 지역별 최근 3개월 합계·전년비·비중·2년 추이."""
    g = m.T.groupby(lambda c: REGION_OF.get(c, '기타')).sum().T.asfreq('MS', fill_value=0)
    g['합계'] = g.sum(axis=1)
    s3 = g.rolling(3).sum()
    now, ago = s3.iloc[-1], s3.iloc[-13]
    yoy = ((now / ago - 1) * 100).replace([np.inf, -np.inf], np.nan)
    share = now / now['합계'] * 100
    order = sorted([r for r in g if r != '합계'], key=lambda r: (r == '기타', -np.nan_to_num(yoy[r], nan=-1e9))) + ['합계']
    rows = ''.join(
        f'<tr{" class=tot" if r == "합계" else ""}><td>{r}</td><td>{money(now[r])}</td>'
        f'<td class="{"up" if yoy[r] > 0 else "down" if yoy[r] < 0 else ""}">{pct(yoy[r])}</td>'
        f'<td>{share[r]:.0f}%</td><td>{mini(s3[r].iloc[-24:])}</td></tr>' for r in order)
    per = f'{g.index[-3]:%y.%m}~{g.index[-1]:%m}'
    return (f'<div class="card wide"><div class="hd"><b>{html.escape(name)}</b><span class="tk">최근 3개월 {per}, 전년 같은 기간 대비</span></div>'
            f'<table class="rg"><tr><th>지역</th><th>3개월 합</th><th>전년비</th><th>비중</th><th>2년 추이(3개월 합)</th></tr>'
            f'{rows}</table></div>')


def section(sid, title, index_cards, items):
    items = sorted(items, key=lambda c: -np.nan_to_num(c[0], nan=-1e9))
    body = ''.join(index_cards) + ''.join(c for _, c in items)
    return f'<section id="{sid}"><h2>{title}</h2><div class="grid">{body}</div></section>'


def build(data):
    ov, kr, uni = data['ov'], data['kr'], data['uni']
    out, asof = [], {}

    # 한국: 지수 + 업종별 시총가중 지수
    kospi = ov['^KS11'].dropna()
    kr = kr[kr.notna().sum(axis=1) > kr.shape[1] * 0.5]      # 휴장일 행 제거
    idx_cards = [card(nm, '', st, 'index') for t, nm in KR_INDICES if (st := stats(ov[t]))]
    items = []
    for g, members in uni.groupby('Group'):
        cols = [t for t in members.Ticker if t in kr and kr[t].notna().sum() > 20]
        if len(cols) < 3:
            continue
        shares = members.set_index('Ticker').loc[cols, 'Stocks']
        st = stats(cap_weighted(kr[cols], shares), kospi)
        if st:
            top = ', '.join(members.Name.head(6))
            items.append((st['rel3'], card(g, f'{len(cols)}종목', st, 'item', f'시총 상위: {top}')))
    asof['kr'] = kospi.index[-1]
    out.append(section('kr', '한국 — 업종은 구성종목 시총 가중 지수', idx_cards, items))

    # 해외
    for s in SECTIONS:
        bench = ov[s['bench']]
        idx_cards = [card(nm, t.lstrip('^'), st, 'index') for t, nm in s['indices'] if t in ov and (st := stats(ov[t]))]
        items = [(st['rel3'], card(nm, t.lstrip('^'), st, 'item'))
                 for t, nm in s['items'] if t in ov and (st := stats(ov[t], bench))]
        sid = s['region'] + ('-2' if s['region'] in asof else '')
        asof[s['region']] = max(asof.get(s['region'], pd.Timestamp(0)), bench.dropna().index[-1])
        out.append(section(sid, s['title'], idx_cards, items))

    # 매크로(일간) — 정의 순서대로
    ext = data.get('ext', {})
    cards = []
    for src, code, nm, rate, tip in MACRO:
        s = ext.get(code) if src == 'fred' else ov.get(code)
        if isinstance(s, pd.Series) and (st := stats(s, rate=rate)):
            cards.append(card(nm, code.lstrip('^'), st, 'macro', tip))
            asof['macro'] = max(asof.get('macro', pd.Timestamp(0)), st['date'])
    out.append(section('macro', '매크로 — 금리·신용·달러·원자재·운임', cards, []))

    # 월간 지표
    cards, months, notes = [], [], []

    def add(nm, sub, s, fmt, tip=''):
        if isinstance(s, pd.Series) and len(s.dropna()) > 15:
            cards.append(mcard(nm, sub, s, fmt, tip))
            months.append(s.dropna().index[-1])
    tr = {hs: ext.get(hs) for hs, *_ in TRADE}
    ttip = lambda hs: '관세청 통관 기준, 매월 15일경 전월분 반영' + (f' · 주요 {len(TRADE_FALLBACK)}개국 합(근사)' if tr[hs][1] else '')
    ok = {hs for hs, v in tr.items() if isinstance(v, tuple)}
    if '8542' in ok:
        add('반도체 수출', 'HS 8542', tr['8542'][0].sum(axis=1), money, ttip('8542') + ' · HS 8542 집적회로')
    for code, nm in ECOS_ITEMS:
        add(nm, '달러기준', ext.get(code), '{:.0f}'.format, '한국은행 수출물가지수(품목별), 2020=100')
    for hs, nm, sub in TRADE[1:]:
        if hs in ok:
            add(nm, sub, tr[hs][0].sum(axis=1), money, ttip(hs))
            if hs == '3304':
                cards.append(region_card('화장품 수출 — 지역별', tr[hs][0]))
    add('미국 소매판매', 'RSAFS', ext.get('RSAFS') * 1e6 if isinstance(ext.get('RSAFS'), pd.Series) else None, money,
        '계절조정 명목 소매판매(식품 서비스 포함)')
    add('미시간 소비심리', 'UMCSENT', ext.get('UMCSENT'), '{:.1f}'.format, '미시간대 소비자심리지수, 1966년 1분기=100')
    if not os.environ.get('DATA_GO_KR_KEY') and not ok:
        notes.append('관세청 수출(반도체·화장품·라면·아이스크림)은 공공데이터포털 인증키(DATA_GO_KR_KEY)를 넣으면 나와요.')
    notes += [f'{hs} {v}' for hs, v in tr.items() if isinstance(v, str)]
    cards += [f'<div class="card note">{html.escape(n)}</div>' for n in notes]
    if months:
        asof['mon'] = f'{max(months):%y.%m}'
    out.append(section('mon', '수출·소비 — 월간 (막대: 전년 같은 달보다 크면 빨강·작으면 파랑, 선: 12개월 평균)', cards, []))

    nav = ' '.join(f'<a href="#{rid}">{nm} <small>{v if isinstance(v := asof[rid], str) else f"{v:%m.%d}"}</small></a>'
                   for rid, nm in REGIONS if rid in asof)
    return PAGE.format(nav=nav, body=''.join(out), now=dt.datetime.now(KST).strftime('%Y-%m-%d %H:%M KST'))


PAGE = '''<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>시장 그룹판</title>
<style>
:root{{--bg:#f6f6f4;--card:#fff;--line:#e3e3df;--ink:#1d1d1f;--sub:#86868b;--up:#d6303a;--down:#2563c9;
--ma:#e8742f;--m120:#2e9e6a;--m200:#8b5cf6;--upbg:#fdecec;--downbg:#e8f0fc;--mixbg:#eeeeec;--chg:#d96a2b}}
@media (prefers-color-scheme:dark){{:root{{--bg:#151516;--card:#1f1f21;--line:#333336;--ink:#ececec;--sub:#9a9aa0;
--up:#ff5b62;--down:#5b93ff;--upbg:#3a1f22;--downbg:#1d2a40;--mixbg:#2c2c2f}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);
font-family:Pretendard,"Apple SD Gothic Neo","Malgun Gothic",system-ui,sans-serif;font-size:14px}}
header{{padding:20px 16px 8px;max-width:1280px;margin:auto}}h1{{font-size:24px;margin:0 0 6px}}
h1 small{{font-size:13px;color:var(--sub);font-weight:400;margin-left:6px}}
.tip{{color:var(--sub);font-size:12.5px;line-height:1.8}}
nav{{position:sticky;top:0;z-index:5;background:var(--bg);border-bottom:1px solid var(--line);padding:8px 16px;
display:flex;gap:6px;flex-wrap:wrap;justify-content:center}}
nav a{{color:var(--ink);text-decoration:none;padding:5px 12px;border-radius:999px;background:var(--card);border:1px solid var(--line);font-weight:600}}
nav small{{color:var(--sub);font-weight:400}}
main{{max-width:1280px;margin:auto;padding:0 16px 40px}}section{{scroll-margin-top:56px}}
h2{{font-size:18px;margin:26px 0 12px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:12px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 12px 10px}}
.card.idx{{border:1.5px solid var(--ink)}}.card.chg{{border:1.5px solid var(--chg)}}
.hd{{display:flex;align-items:baseline;gap:6px}}.hd b{{font-size:15px}}
.tk{{color:var(--sub);font-size:12px}}.d{{margin-left:auto;font-weight:700}}
.up{{color:var(--up)}}.down{{color:var(--down)}}
.sp{{width:100%;height:auto;display:block;margin:4px 0 2px}}
.px{{fill:none;stroke:var(--ink);stroke-width:1.4;stroke-linejoin:round}}.ma{{fill:none;stroke-width:1.2;opacity:.9}}.m50{{stroke:var(--ma)}}.m120{{stroke:var(--m120)}}.m200{{stroke:var(--m200)}}
.c50{{color:var(--ma)}}.c120{{color:var(--m120)}}.c200{{color:var(--m200)}}
.lb{{font-size:11px;font-weight:700;fill:var(--ink)}}.lb.pk{{font-weight:400;fill:var(--sub)}}
.ax{{font-size:10px;fill:var(--sub)}}
.bd{{display:flex;gap:4px}}.b{{font-size:11.5px;padding:1px 5px;border-radius:5px;font-weight:600;border:1.5px solid transparent}}
.b.up{{background:var(--upbg);color:var(--up)}}.b.down{{background:var(--downbg);color:var(--down)}}
.b.mix{{background:var(--mixbg);color:var(--sub)}}.b.now{{border-color:var(--chg)}}
.ft{{text-align:right;color:var(--sub);font-size:12px;margin-top:4px}}
.d small{{font-weight:400;color:var(--sub);font-size:11px}}
.bar{{fill:var(--sub);opacity:.35}}.bar.up{{fill:var(--up);opacity:.55}}.bar.down{{fill:var(--down);opacity:.55}}
@media (min-width:600px){{.wide{{grid-column:span 2}}}}
.rg{{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:8px}}
.rg td,.rg th{{padding:4px;text-align:right;border-bottom:1px solid var(--line)}}.rg th{{color:var(--sub);font-weight:400}}
.rg td:first-child,.rg th:first-child{{text-align:left;white-space:nowrap}}.rg tr.tot td{{font-weight:700;border-bottom:0}}
.rg td.up{{color:var(--up)}}.rg td.down{{color:var(--down)}}
.rg svg{{width:70px;height:18px;vertical-align:middle}}.ms{{fill:none;stroke:var(--ink);stroke-width:1.2}}
.note{{color:var(--sub);font-size:12.5px;line-height:1.6}}
footer{{text-align:center;color:var(--sub);font-size:12px;padding:20px}}
</style></head><body>
<header><h1>시장 그룹판<small>일·주·월 추세 · 2년 주봉 종가와 50·120·200일선</small></h1>
<div class="tip">칩: <span class="b up">일▲</span> 이평 위·이평 상승 &nbsp;<span class="b down">주▼</span> 이평 아래·이평 하락
&nbsp;<span class="b mix">월▲</span> 엇갈림 &nbsp;<span class="b up now">일▲</span> 오늘 바뀜 · 일=50일선, 주=30주선, 월=10개월선.
선: <b class="c50">━ 50일</b> <b class="c120">━ 120일</b> <b class="c200">━ 200일</b>.<br>업종은 3개월 상대수익률(지수 대비) 순. 지수 카드는 검은 테, 오늘 칩이 바뀐 카드는 주황 테.
<br>매크로의 금리·스프레드는 변화를 bp로 표시. 월간 카드의 칩은 최근 3개월 각각의 전년 같은 달 대비 증감.</div></header>
<nav>{nav}</nav><main>{body}</main>
<footer>생성 {now} · 데이터: Yahoo Finance, KRX(FinanceDataReader), FRED, 한국은행 ECOS, 관세청(공공데이터포털) · 한국 업종은 시총 1000억 이상 종목, 현재 상장주식수 기준 근사</footer>
</body></html>'''


if __name__ == '__main__':
    data = load('--cache' in sys.argv)
    OUT.write_text(build(data), encoding='utf-8')
    print('저장:', OUT)
