"""Local, user-selected training material and public PubMed metadata."""
import hashlib
import json
import posixpath
import re
import subprocess
import time
import urllib.parse
import urllib.request
from http.client import HTTPException
import xml.etree.ElementTree as ET
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile
from publish import check

EVIDENCE=[
 dict(reading_status='curated_summary',pmid="23752040",url="https://pubmed.ncbi.nlm.nih.gov/23752040/",population="30 位休閒跑者，10 週，10K 隨機試驗",
      finding="兩組均改善；主要組間差異未達顯著。",application="以容易跑為主是起始教練選擇；不可據此固定每人的強度比例。"),
 dict(reading_status='curated_summary',pmid="40623829",url="https://pubmed.ncbi.nlm.nih.gov/40623829/",population="5,205 位成年跑者，觀察性世代研究",
      finding="單次距離相對近期最長跑的增幅與過度使用傷害率相關。",application="檢查長跑增幅、經驗與恢復。研究無法給個人安全保證。")]
PROMPTS = json.loads(Path(__file__).with_name('prompts.json').read_bytes())
PLAN_GUIDES = PROMPTS['modes']
GUIDE = PROMPTS['guide']

RESEARCH_TERMS = json.loads(Path(__file__).with_name('research_terms.json').read_bytes())


def choose_training_file(plan, args):
    path = choose()
    plan.s['document'] = str(path)
    plan.save()
    return dict(name=path.name, status='selected', next='使用 read_training_section 讀頁或章。')


def document_identity(path):
    info = path.stat()
    return [str(path), info.st_size, info.st_mtime_ns]


def read_training_section(plan, args):
    check(plan.s.get('document'), '請先選取文件')
    path = Path(plan.s['document'])
    identity = document_identity(path)
    result = excerpt(path, args['location'], args.get('offset', 0))
    if result['reading_status'] == 'source_excerpt':
        check(identity == document_identity(path), '文件剛有變更，請重讀這一頁或章')
        reading = plan.s.get('document_reading', {})
        if reading.get('identity') != identity:
            reading = dict(identity=identity, source=path.name, unit=result['unit'], locations=[])
            plan.s['document_reading'] = reading
        location = result['location']
        ranges = reading.setdefault('ranges', {}).setdefault(str(location), [])
        span = [result['offset'], result['end'], result['length']]
        if span not in ranges:
            ranges.append(span)
        if location not in reading['locations']:
            reading['locations'].append(location)
        plan.save()
    return result


def method_preview(plan, args):
    check(args['mode'] in ('primary', 'principles', 'reference', 'default'), '方法用途無效')
    draft = dict(mode=args['mode'], source=args['source'], rules=args['rules'],
                 locations=args.get('locations', ''), applies_when=args.get('applies_when'),
                 coaching_adjustment=args.get('coaching_adjustment'))
    locations = args.get('cited_locations', [])
    provenance = dict(reading_status='user_or_coach_input', locations=locations, unit=None)
    if locations:
        reading = plan.s.get('document_reading', {})
        path = Path(plan.s['document']) if plan.s.get('document') else None
        check(path and path.is_file() and reading.get('source') == args['source']
              and reading.get('identity') == document_identity(path)
              and set(locations) <= set(reading['locations']), '引用頁章需先從所選文件讀取')
        provenance.update(reading_status='source_excerpt', unit=reading['unit'],
                          character_ranges={str(n): reading.get('ranges', {}).get(str(n)) for n in locations})
    draft['provenance'] = provenance
    if args.get('save_draft') is not True:
        return dict(saved=False, draft=draft)
    identity = reading['identity'] if locations else None
    if (not plan.s.get('method_key') or plan.s.get('method_draft') != draft
            or identity!=plan.s.get('draft_edition')):
        check(args.get('prior_key') == plan.s.get('method_key'),
              'Saved method changed. Review the latest method before replacing it.')
        plan.s.update(method_draft=draft, method_key=uuid4().hex, draft_edition=identity)
        plan.save()
    return dict(saved=True, draft=draft, key=plan.s['method_key'])


def verify_method(state,method,field='method_edition'):
    proof=method.get('provenance') or {}
    if proof.get('reading_status')!='source_excerpt':
        return
    path=Path(state.get('document') or '')
    reading=state.get('document_reading',{})
    check(path.is_file() and reading.get('identity')==document_identity(path)
          and state.get(field)==reading['identity'],
          'The selected source changed. Review the cited sections before reuse.')


def method_accept(plan, args):
    state = plan.s
    check(state.get('method_key') and args['key'] == state['method_key'], '請先檢視方法摘要')
    verify_method(state,state['method_draft'],'draft_edition')
    state['method_edition']=state.pop('draft_edition',None)
    state['method'] = state.pop('method_draft')
    del state['method_key']
    state['version'] += 1
    plan.save()
    return state['method']


def search_research(plan, args):
    readings = plan.s.setdefault('research_readings', {})
    results = []
    for item in search(args):
        metadata = {k:item.get(k) for k in ('pmid','title','pmcid','url')}
        metadata.update(reading_status='metadata_only',has_abstract=bool(item.get('abstract')))
        record = readings.get(item['pmid'],{})
        if any(record.get(k)!=metadata[k] for k in ('title','pmcid','url')):
            record = {}
        record.update(metadata)
        readings[item['pmid']] = record
        results.append(metadata)
    plan.save()
    return dict(articles=results, default_evidence=EVIDENCE)


def read_research_section(plan, args):
    record = plan.s.get('research_readings', {}).get(args['pmid'])
    check(record, 'Search for this study first')
    result = research_section(record, args.get('section'), args.get('paragraph', 1),
                              args.get('offset', 0), args.get('source', 'full_text'))
    if result['status'] == 'read':
        record.setdefault('passages', {})[result['passage_id']] = {
            key: value for key, value in result.items() if key != 'text'
        }
        plan.save()
    return result


def search(criteria):
    check(isinstance(criteria, dict) and criteria and criteria.keys() <= RESEARCH_TERMS.keys(),
          'Select general research topics from the available fields')
    terms = []
    for field, choices in RESEARCH_TERMS.items():
        if field not in criteria:
            continue
        values = criteria[field]
        check(isinstance(values, list) and 1 <= len(values) <= 4
              and all(isinstance(v, str) and v in choices for v in values),
              'Choose up to four listed research terms per field')
        terms.append('(' + ' OR '.join(dict.fromkeys(values)) + ')')
    query = ' AND '.join(terms)
    ids=json.loads(pubmed('esearch',dict(term='('+query+') AND english[lang]',retmode='json',retmax=4)))['esearchresult']['idlist']
    if not ids:return []
    time.sleep(.35)
    return articles_by_id(ids)


def pubmed(method, params):
    url='https://eutils.ncbi.nlm.nih.gov/entrez/eutils/'+method+'.fcgi?'+urllib.parse.urlencode(
        dict(db='pubmed',tool='marathoncoach',**params))
    with urllib.request.urlopen(url,timeout=8) as response:
        return response.read(2_000_000)


def excerpt_range(text, offset, size):
    check(type(offset) is int and 0 <= offset < max(1,len(text)), 'The reading offset is outside the text')
    end = min(offset + size, len(text))
    return dict(text=text[offset:end], offset=offset, end=end, length=len(text),
                truncated=offset > 0 or end < len(text), next_offset=end if end < len(text) else None)


def articles_by_id(ids, offset=0):
    data=ET.fromstring(pubmed('efetch',dict(id=','.join(ids),retmode='xml')))
    def txt(node):return ''.join(node.itertext()) if node is not None else ''
    results = []
    for article in data.findall('PubmedArticle'):
        abstract = ' '.join(txt(p) for p in article.findall('.//AbstractText')).strip()
        pmid=txt(article.find('MedlineCitation/PMID'))
        if pmid not in ids:
            continue
        pmcid=txt(article.find(".//ArticleIdList/ArticleId[@IdType='pmc']"))
        part=excerpt_range(abstract,offset,4500)
        results.append(dict(pmid=pmid, title=txt(article.find('.//ArticleTitle')), abstract=part.pop('text'), **part,
                            pmcid=pmcid if re.fullmatch(r'PMC[0-9]+',pmcid) else None,
                            url=f'https://pubmed.ncbi.nlm.nih.gov/{pmid}/',
                            reading_status='abstract_only' if abstract else 'metadata_only'))
    return results


def research_section(article, section=None, paragraph=1, offset=0, source="full_text"):
    """A table of contents is not a reading receipt. Only return a receipt with actual text."""
    if source == 'abstract':
        found = articles_by_id([article['pmid']], offset)
        check(found and found[0]['pmid']==article['pmid'] and found[0]['abstract'], 'Abstract unavailable')
        part = found[0]
        text = part.pop('abstract')
        digest = hashlib.sha256(text.encode()).hexdigest()[:16]
        return dict(part, status='read', text=text, passage_id=f"abstract/{part['pmid']}/{offset}/{digest}")
    pmcid=article.get('pmcid')
    unavailable=dict(status='full_text_unavailable',pmid=article['pmid'],
                     reading_status=article['reading_status'])
    if not pmcid or not re.fullmatch(r'PMC[0-9]+',pmcid):
        return unavailable
    url=f'https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML'
    try:
        with urllib.request.urlopen(url,timeout=10) as response:
            data=response.read(8_000_001)
        if len(data)>8_000_000:
            return unavailable
        xml=ET.fromstring(data)
    except (OSError,HTTPException,ET.ParseError):
        return unavailable
    ids={node.get('pub-id-type'):node.text for node in xml.findall('./front/article-meta/article-id')}
    if ids.get('pmid') and ids['pmid']!=article['pmid']:
        return unavailable
    if ids.get('pmid')!=article['pmid'] and pmcid.removeprefix('PMC') not in {str(ids.get(k,'')).removeprefix('PMC') for k in ('pmcid','pmc')}:
        return unavailable
    sections=[]
    for sec in xml.findall('./body//sec'):
        paras=[' '.join(''.join(p.itertext()).split()) for p in sec.findall('p')]
        paras=[p for p in paras if p]
        if paras:
            sections.append((''.join(sec.find('title').itertext()) if sec.find('title') is not None else '',paras))
    if not sections:
        return unavailable
    if section is None:
        return dict(status='contents',pmid=article['pmid'],reading_status=article['reading_status'],
                    sections=[dict(section=i,title=title,paragraphs=len(paras))
                              for i,(title,paras) in enumerate(sections,1)])
    check(type(section) is int and 1<=section<=len(sections),'Unknown section')
    title,paras=sections[section-1]
    check(type(paragraph) is int and 1<=paragraph<=len(paras),'Unknown paragraph')
    part=excerpt_range(paras[paragraph-1],offset,4500)
    text=part['text']
    digest=hashlib.sha256(text.encode()).hexdigest()[:16]
    return dict(status='read',pmid=article['pmid'],pmcid=pmcid,title=title,section=section,paragraph=paragraph,
                passage_id=f'{pmcid}/{section}/{paragraph}/{offset}/{digest}',reading_status='full_text_excerpt',
                **part,url=f'https://europepmc.org/articles/{pmcid}')


def decision_sources(state, args):
    """Save the evidence actually used, separately from the coach's decision and rationale."""
    sources=[]
    for cite in args.get('research_citations',[]):
        pmid=cite['pmid']
        record=state.get('research_readings',{}).get(pmid)
        if record is None:
            record=next((item for item in EVIDENCE if item['pmid']==pmid),None)
        check(record is not None,'Look up the study before citing it')
        passage=cite.get('passage_id')
        if passage:
            record=record.get('passages',{}).get(passage)
            check(record is not None,'Read the cited paragraph first')
        check(record['reading_status'] in ('abstract_only','full_text_excerpt','curated_summary'),
              'A bibliographic record alone cannot support a training change')
        check(cite['population'].strip() and cite['limitation'].strip(),'Describe the study population and applicability')
        sources.append({**{k:record[k] for k in ('pmid','url','reading_status','title','section','paragraph','passage_id','offset','end','length','truncated') if k in record},
                        'population':cite['population'],'limitation':cite['limitation']})
    if args.get('use_adopted_method'):
        method=state.get('method')
        check(method,'No adopted method')
        verify_method(state,method)
        sources.append(dict(source=method['source'],rules=method['rules'],applies_when=method.get('applies_when'),
                            coaching_adjustment=method.get('coaching_adjustment'),
                            provenance=method.get('provenance',{'reading_status':'unverified_legacy'})))
    return sources


def choose():
    p=subprocess.run(['/usr/bin/osascript','-e','POSIX path of (choose file with prompt "Coach Mew · PDF / EPUB")'],
                     capture_output=True,timeout=90)
    check(p.returncode==0,"未選取文件")
    f=Path(p.stdout.decode().strip())
    check(f.suffix.lower() in ('.pdf','.epub') and f.is_file() and f.stat().st_size<=100_000_000,"限 100 MB 以下的 PDF 或 EPUB")
    return f

def excerpt(f,loc,offset=0):
    check(type(offset) is int and offset>=0, 'Invalid reading offset')
    check(type(loc) is int and loc>=1,"頁或章從 1 起算")
    if f.suffix.lower()=='.pdf':
        script="""ObjC.import('PDFKit');function run(a){var d=$.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(a[0])); if(!d||d.isLocked)throw Error('locked');var n=Number(d.pageCount);var i=Number(a[1]);if(i>n)throw Error('page');var s=ObjC.unwrap(d.pageAtIndex(i-1).string)||'';var chars=Array.from(s), start=Number(a[2]), end=Math.min(start+6000, chars.length);if(start>=Math.max(1,chars.length))throw Error('offset');return JSON.stringify({total:n,text:chars.slice(start,end).join(''),offset:start,end:end,length:chars.length,truncated:start>0||end<chars.length,next_offset:end<chars.length?end:null});}"""
        p=subprocess.run(['/usr/bin/osascript','-l','JavaScript','-e',script,str(f),str(loc),str(offset)],capture_output=True,timeout=20)
        check(p.returncode==0,"此 PDF 頁面無法讀取，請確認頁碼及加密狀態")
        result=json.loads(p.stdout)
    else:
        with ZipFile(f) as z:
            def xml(n,limit):
                check(z.getinfo(n).file_size<=limit,"章節超出容量限制")
                return ET.fromstring(z.read(n))
            opf=xml('META-INF/container.xml',100000).find('.//{*}rootfile').attrib['full-path']
            root=xml(opf,2_000_000)
            items={n.attrib['id']:n.attrib['href'] for n in root.findall('.//{*}manifest/{*}item')}
            spine=[items[n.attrib['idref']] for n in root.findall('.//{*}spine/{*}itemref')]
            check(loc<=len(spine),"章節超出範圍")
            dest=posixpath.normpath(posixpath.join(posixpath.dirname(opf),urllib.parse.unquote(spine[loc-1])))
            body=xml(dest,4_000_000)
            result=dict(total=len(spine),**excerpt_range(re.sub(r'\s+',' ',' '.join(body.itertext())),offset,6000))
    return dict(location=loc, source=f.name, unit='page' if f.suffix.lower()=='.pdf' else 'chapter',
                reading_status='source_excerpt' if result['text'].strip() else 'no_readable_text', **result)
