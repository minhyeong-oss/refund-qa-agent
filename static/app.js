'use strict';
const $ = (s) => document.querySelector(s);
const names = {ready:'검사표 준비',running:'검사 중',passed:'QA 확인 대기',failed:'불일치',blocked:'검사 보류',accepted:'촬영 가능',pending:'검증 전'};
const reports = {
  '한도 초과':'부분 환불 한도 초과 사유를 화면 안내까지 연결했습니다.',
  '중복 환불':'환불을 두 번 눌러도 거래가 한 건만 남도록 수정했습니다.',
  '기간 만료':'환불 가능 기간의 마지막 날과 다음 날 안내를 수정했습니다.',
  '조건 충돌':'이미 환불한 주문의 기한도 지났을 때 중복과 만료 안내를 확인해 주세요.'
};
let state, selected, reportSource='manual', isBusy=false, timer;
const stamp = (s) => new Date(s).toLocaleString('ko-KR',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
function el(tag, text, cls) {
  const node=document.createElement(tag);
  if(text!==undefined) node.textContent=text;
  if(cls) node.className=cls;
  return node;
}
function action(text, fn, cls) {
  const b=el('button',text,cls); b.type='button';
  b.addEventListener('click',()=>perform(fn));
  return b;
}
function badge(code) {
  const style=['passed','accepted'].includes(code)?'good':code==='failed'?'bad':['blocked','running'].includes(code)?'hold':'';
  return el('span',names[code]||code,'badge '+style);
}
function toast(text, error=false) {
  const n=$('#feedback'); clearTimeout(timer);
  n.textContent=text; n.className='feedback'+(error?' error':''); n.hidden=false;
  timer=setTimeout(()=>{n.hidden=true;},error?9000:3500);
}
async function perform(fn) {
  if(isBusy) return;
  isBusy=true; document.body.setAttribute('aria-busy','true');
  const buttons=[...document.querySelectorAll('button,select')].filter(b=>!b.disabled);
  buttons.forEach(b=>b.disabled=true);
  try {await fn();} catch (e){toast(e.message||'요청에 실패했습니다.',true);}
  finally {buttons.forEach(b=>b.disabled=false);isBusy=false;document.body.removeAttribute('aria-busy');}
}
async function api(path, data) {
  const resp=await fetch(path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  if(!resp.ok){
    let message='요청을 처리할 수 없습니다.';
    try {const payload=await resp.json();if(typeof payload.detail==='string')message=payload.detail;} catch {}
    throw new Error(message);
  }
  return resp.json();
}
function reviewer(){
  const v=$('#reviewer').value.trim();
  if(!v){$('#reviewer').focus();throw new Error('실행 환경에서 QA 확인자 이름을 입력해 주세요.');}
  return v;
}
function describe(s){
  if(s.op==='reset')return '가상 주문 초기화 · 잔액 '+s.balance.toLocaleString()+'원 / 결제 후 '+s.age+'일';
  if(s.op==='request')return s.amount.toLocaleString()+'원 환불 요청';
  if(s.op==='observe')return '서버 '+s.code+' · 화면 “'+s.message+'”';
  return '환불 거래 '+s.value+'건 확인';
}
function fold(title, body, open=false) {
  const n=el('details'); n.open=open; n.append(el('summary',title),body); return n;
}
async function sync(){
  state=await api('/api/state');
  $('#source').textContent=state.source==='bedrock'?'AWS Bedrock KB':'로컬 예시 기준서';
  $('#planner').textContent=state.planner==='claude'?'Claude Agent SDK':'로컬 예시 생성기';
  $('#env').textContent=state.source==='bedrock'?'AWS KB 연결 모드':'로컬 시연';
  $('#database').textContent=state.database;$('#revision').value=state.expiry_revision;
  $('#notion').hidden=!state.notion;
  const list=$('#list');list.replaceChildren();
  if(!state.plans.length){
    list.append(el('p','아직 작성한 검사표가 없습니다.','empty-history'));
    return;
  }
  const headings=el('div',undefined,'history-columns');
  for(const name of ['검사 장면','기준 버전','작성 시각','상태']) headings.append(el('span',name));
  list.append(headings);
  for(const p of state.plans){
    const b=action('',()=>openPlan(p.id),'history-item'+(selected?.id===p.id?' selected':''));
    const old=p.scene==='expiry'&&p.revision!==state.expiry_revision;
    const label=el('strong',state.scenes[p.scene],'scene-name '+p.scene);
    const created=el('time',stamp(p.created_at));
    created.dateTime=p.created_at;
    b.append(label,el('span',p.revision,'history-revision'),created,
      old?el('span','이전 기준','badge'):badge(p.latest||(p.approved_at?'pending':'ready')));
    list.append(b);
  }
}
async function openPlan(id, scroll=true){
  selected=await api('/api/plans/'+id);await sync();render();
  if(scroll)$('#detail').scrollIntoView({block:'start'});
}
async function replacePlan(response){
  selected=response;await sync();render();
}
function drawRun(run,stale){
  const box=el('article',undefined,'run'),head=el('div',undefined,'runhead');
  head.append(el('strong',run.build+' 빌드'),badge(run.status));box.append(head);
  box.append(el('p',stamp(run.created_at)+' · 실행 '+run.id.slice(0,8),'run-meta'));
  if(run.note&&run.status!=='accepted')box.append(el('p',run.note,'muted'));
  if(run.checks.length){
    const t=el('table',undefined,'evidence'),h=el('thead'),row=el('tr');
    ['항목','승인 기대값','실제 관측값'].forEach(v=>row.append(el('th',v)));h.append(row);t.append(h);
    const body=el('tbody');
    for(const check of run.checks){
      for(const key of Object.keys(check.expected)){
        const tr=el('tr',undefined,check.expected[key]!==check.actual[key]?'mismatch':'');
        tr.append(el('td',check.step+' · '+({code:'응답',message:'화면',count:'건수'}[key])),
          el('td',String(check.expected[key])),el('td',String(check.actual[key])));body.append(tr);
      }
    }
    t.append(body);box.append(t);
  }
  if(run.status==='failed'){
    box.append(fold('수정 요청 초안',el('pre',run.draft,'draft'),true));
    box.append(action('초안 복사',async()=>{await navigator.clipboard.writeText(run.draft);toast('수정 요청 초안을 복사했습니다.');},'link-btn'));
    const form=el('form',undefined,'assignment'),owner=el('input'),due=el('input');
    owner.required=true;owner.maxLength=60;owner.value=run.assigned_to||'';due.type='date';due.required=true;due.value=run.due||'';
    const ol=el('label','담당자'),dl=el('label','해결 기한');ol.append(owner);dl.append(due);
    const b=el('button','조치 저장');form.append(ol,dl,b);box.append(form);
    form.onsubmit=(e)=>{e.preventDefault();perform(async()=>{
      await replacePlan(await api('/api/plans/'+selected.id+'/runs/'+run.id+'/assign',{owner:owner.value.trim(),due:due.value}));
      toast('담당자와 기한을 저장했습니다.');
    });};
  }
  if(run.status==='passed'&&!stale&&selected.runs.find(r=>r.build===run.build)?.id===run.id){
    box.append(action('리허설 완료 · 촬영 승인',async()=>{
      await replacePlan(await api('/api/plans/'+selected.id+'/runs/'+run.id+'/accept',{name:reviewer()}));
      toast('해당 빌드의 촬영을 승인했습니다.');
    },'primary'));
  }
  if(run.accepted_by)box.append(el('p','리허설 승인 · '+run.accepted_by+' · '+stamp(run.accepted_at),'muted'));
  return box;
}
function render(){
  const box=$('#detail');box.hidden=!selected;if(!selected)return;box.replaceChildren();
  const p=selected,head=el('div',undefined,'section-top'),stale=p.scene==='expiry'&&p.revision!==state.expiry_revision;
  head.append(el('h2',state.scenes[p.scene]+' 검사표'),stale?el('span','이전 기준','badge'):badge(p.runs[0]?.status||(p.approved_at?'pending':'ready')));box.append(head);
  box.append(el('p',p.report_source+' · '+p.report,'source-note'));
  const ref=el('div');ref.append(el('pre',p.rule.text),el('small',p.rule.uri+' · '+p.revision));
  box.append(fold('QA 승인 원문 · '+p.revision,ref,true));
  const steps=el('ol',undefined,'step-list');
  for(const s of p.proposal.steps){
    const li=el('li',describe(s));li.append(el('small',s.quote));steps.append(li);
  }
  box.append(fold('검사 순서와 근거 · '+p.proposal.steps.length+'단계',steps,!p.approved_at));
  const controls=el('div',undefined,'controls');
  if(stale)controls.append(el('p','현재 기간 기준은 '+state.expiry_revision+'입니다. 새 검사표를 생성해 주세요.','notice'));
  else if(!p.approved_at)controls.append(action('원문 확인 · 검사표 승인',async()=>{
    await replacePlan(await api('/api/plans/'+p.id+'/approve',{name:reviewer()}));toast('검사표를 승인했습니다.');
  },'primary'));
  else{
    controls.append(el('p','검사표 승인 · '+p.approved_by+' · '+stamp(p.approved_at),'muted'));
    const buttons=el('div',undefined,'actions');
    for(const build of ['v1','v2'])buttons.append(action(build+' 브라우저 검사',async()=>{
      toast(build+' 빌드에서 실제 브라우저를 실행 중입니다.');
      await replacePlan(await api('/api/plans/'+p.id+'/runs',{build,request_id:crypto.randomUUID()}));
      toast('검사 결과를 기록했습니다.');
    },build==='v2'?'primary':''));
    controls.append(buttons);
  }
  box.append(controls);
  for(const run of p.runs)box.append(drawRun(run,stale));
}
for(const button of document.querySelectorAll('[data-example]')){
  button.addEventListener('click',()=>perform(()=>{
    const field=$('#report');
    field.value=reports[button.dataset.example];
    reportSource='manual';
    $('#question').hidden=true;
    $('#workspace').scrollIntoView({block:'start'});
    field.focus({preventScroll:true});
  }));
}
for(const link of document.querySelectorAll('a[href="#workspace"]')){
  link.addEventListener('click',()=>$('#report').focus({preventScroll:true}));
}
$('#compose').onsubmit=(e)=>{e.preventDefault();perform(async()=>{
  $('#question').hidden=true;
  $('#generate').textContent='근거를 찾는 중…';
  try{
    const result=await api('/api/plans',{text:$('#report').value.trim(),source:reportSource});
    if(result.status==='question'){
      $('#question').textContent='QA 확인 필요 · '+result.question;$('#question').hidden=false;
      selected=null;render();return;
    }
    await openPlan(result.id);
  }finally{$('#generate').textContent='검사표 생성';}
});};
$('#report').oninput=()=>{reportSource='manual';};
$('#notion').onclick=()=>perform(async()=>{const r=await api('/api/report');$('#report').value=r.report;reportSource='notion';toast('공유한 Notion 보고를 불러왔습니다.');});
$('#refresh').onclick=()=>perform(async()=>{if(selected)await openPlan(selected.id,false);else await sync();});
$('#revision').onchange=()=>perform(async()=>{try{await api('/api/revision',{value:$('#revision').value});}finally{await sync();render();}});
$('#reviewer').value=sessionStorage.getItem('refund-reviewer')||'';
$('#reviewer').oninput=()=>sessionStorage.setItem('refund-reviewer',$('#reviewer').value);
perform(sync);
