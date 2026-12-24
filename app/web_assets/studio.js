const el = id => document.getElementById(id);
const library = el('library'), player = el('player'), notice = el('notice');
function notify(text, isError=false){
  notice.textContent=text;
  notice.classList.toggle('error',isError);
}
// Older running API processes can still serve the previous HTML with this script.
if(!el('stop-upload')) el('upload').insertAdjacentHTML('beforeend','<button id="stop-upload" type="button" disabled>업로드 취소</button>');
if(!el('delete-video')) library.insertAdjacentHTML('afterend','<button id="delete-video" type="button" disabled>선택 영상 삭제</button>');
let sessionExpired=false;
async function api(url, options) {
  if(sessionExpired) throw Error('다시 로그인하세요.');
  const response = await fetch(url, options);
  if(response.status===401 && !url.endsWith('/login')){
    if(!sessionExpired){
      sessionExpired=true;
      location.replace('/assets/login.html');
    }
    throw Error('세션이 유효하지 않습니다. 다시 로그인하세요.');
  }
  if (!response.ok) {
    const error=await response.json().catch(()=>null);
    if(response.status===409 && options?.method==='DELETE' &&
       error?.detail==='취소가 완료된 분석만 삭제할 수 있습니다.'){
      throw Error('서버에 이전 삭제 기능이 실행 중입니다. 진행 중인 작업이 끝난 뒤 서버를 재시작하고 다시 삭제하세요.');
    }
    throw Error(typeof error?.detail==='string'?error.detail:'요청 실패: '+response.status);
  }
  return response.json();
}
function post(data) {
  return {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)};
}
let catalogSignature='',catalogPage=0;
function displayCatalog(items,force=false){
  const signature=JSON.stringify(items);
  if(!force && signature===catalogSignature)return;
  catalogSignature=signature;
  const sorted=[...items].sort((a,b)=>b.uploaded_at-a.uploaded_at);
  resultCatalog=sorted;
  if(!resultMedia) renderFolders([]);
  const pages=Math.max(1,Math.ceil(sorted.length/10));
  catalogPage=Math.min(catalogPage,pages-1);
  const canAssign=['owner','admin'].includes(teamRole);
  const table=document.createElement('table'), header=table.createTHead().insertRow();
  for(const title of ['영상 이름','출처','용량','등록 날짜','등록 시간','재생 시간','업로더 · 역할','담당자']){
    const th=document.createElement('th');th.textContent=title;header.append(th);
  }
  const body=table.createTBody();
  for(const item of sorted.slice(catalogPage*10,catalogPage*10+10)){
    const row=body.insertRow(),date=new Date(item.uploaded_at*1000);
    const open=()=>{library.value=item.id;library.dispatchEvent(new Event('change'));location.hash=teamRole==='viewer'?'results':'analysis';};
    row.insertCell().append(button(item.name,open));
    row.onclick=e=>{if(!e.target.closest('button,input,form'))open();};
    for(const value of [item.source==='chzzk'?'치지직':'로컬 업로드',item.size?(item.size/1024/1024/1024).toFixed(1)+'GB':'—',
        date.toLocaleDateString('ko-KR'),date.toLocaleTimeString('ko-KR'),item.duration_ms?clock(item.duration_ms):'—',[item.uploaded_by,item.upload_role].filter(Boolean).join(' · ')||'기록 없음']){
      row.insertCell().textContent=value;
    }
    const assignCell=row.insertCell();
    if(canAssign){
      const form=document.createElement('form');form.className='assign-form';form.onsubmit=e=>e.preventDefault();
      const input=document.createElement('input');input.value=item.assigned_to||'';input.placeholder='미지정';
      input.setAttribute('aria-label',item.name+' 담당자');
      form.append(input,button('저장',async()=>{
        await api('/api/media/'+item.id+'/assignment',{...post({assigned_to:input.value.trim()||null}),method:'PUT'});
        notify('담당자를 저장했습니다.');
      }));
      assignCell.append(form);
    }else assignCell.textContent=item.assigned_to||'미지정';
  }
  const prev=button('이전',()=>{catalogPage--;displayCatalog(items,true);});
  const next=button('다음',()=>{catalogPage++;displayCatalog(items,true);});
  prev.disabled=!catalogPage;next.disabled=catalogPage+1>=pages;
  const pagination=document.createElement('div');pagination.className='pagination';pagination.append(prev,' '+(catalogPage+1)+' / '+pages+' ',next);el('media-table').replaceChildren(table,pagination);
}
function syncCandidateMedia(){
  const select=el('candidate-media');
  if(!select) return;
  select.replaceChildren(...Array.from(library.options).map(o=>new Option(o.text,o.value)));
  select.value=library.value;
}
async function refresh(selected) {
  const items = await api('/api/media');
  displayCatalog(items);
  library.replaceChildren(...items.map(m => new Option(m.name, m.id)));
  if (selected) library.value = selected;
  syncCandidateMedia();
  library.dispatchEvent(new Event('change'));
}
library.onchange = () => {
  el('delete-video').disabled=!library.value;
  if (library.value && teamRole!=='viewer') player.src = '/api/media/'+library.value+'/video';
  else { player.removeAttribute('src'); player.load(); }
};
function submit(form, action) {
  form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector('button');
    button.disabled = true;
    try { await action(); } catch (error) { notify(error.message, true); }
    finally { button.disabled = false; }
  };
}
submit(el('upload'), async () => {
  const controller=new AbortController();
  const stop=el('stop-upload');
  stop.disabled=false;
  stop.onclick=()=>{ stop.disabled=true; controller.abort(); };
  try { await upload(controller.signal); }
  catch(error){
    if(!controller.signal.aborted) throw error;
    notify('업로드를 취소했습니다. 같은 파일로 이어받을 수 있습니다.');
  } finally { stop.disabled=true; stop.onclick=null; }
});
async function upload(signal) {
  const file = el('upload').querySelector('input').files[0];
  const key = JSON.stringify(['studio-upload', file.name, file.size, file.lastModified]);
  let id = localStorage.getItem(key);
  if (id && (await fetch('/api/media/'+id)).status === 404) id = null;
  if (!id) {
    id = (await api('/api/media',post({name:file.name,size:file.size}))).id;
    localStorage.setItem(key,id);
  }
  const base = '/api/media/'+id;
  const state = await api(base);
  signal.throwIfAborted();
  const total=Math.ceil(file.size/state.part_size);
  let next=0, completed=0, stopped=false;
  async function sendPart(p) {
    const block = file.slice(p*state.part_size,(p+1)*state.part_size);
    const hash = new Uint8Array(await crypto.subtle.digest('SHA-256',await block.arrayBuffer()));
    signal.throwIfAborted();
    const hex = Array.from(hash,b=>b.toString(16).padStart(2,'0')).join('');
    if (state.parts[p] !== hex)
      await api(base+'/parts/'+p,{method:'PUT',headers:{'X-SHA256':hex},body:block,signal});
    notify('확인된 파트 '+(++completed)+' / '+total);
  }
  async function uploadLane() {
    try {
      while(!state.ready && !stopped && next<total) await sendPart(next++);
    } catch(error) { stopped=true; throw error; }
  }
  notify('업로드 준비 중…');
  const lanes=await Promise.allSettled([uploadLane(),uploadLane()]);
  for(const lane of lanes) if(lane.status==='rejected') throw lane.reason;
  signal.throwIfAborted();
  el('stop-upload').disabled=true;
  notify('전송 완료 · 서버에서 영상을 병합하고 검증합니다. 다시 업로드하지 마세요.');
  let finishing=true;
  async function progress(){
    try {
      const state=await api(base+'/progress');
      if(!finishing) return;
      if(state.stage==='merging') notify('전송 완료 · 영상 병합 '+Math.floor(100*state.bytes/state.total)+'%');
      if(state.stage==='validating') notify('병합 완료 · 영상 정보와 파일 무결성을 확인하고 있습니다.');
    } catch { /* Completion request reports its own error. */ }
    if(finishing && !sessionExpired) setTimeout(progress,2500);
  }
  const timer=setTimeout(progress,2000);
  try { await api(base+'/complete',{method:'POST'}); }
  finally { finishing=false; clearTimeout(timer); }
  localStorage.removeItem(key);
  await refresh(id);
  notify('영상 등록 완료');
}
el('delete-video').onclick=async()=>{
  const id=library.value, name=library.selectedOptions[0]?.textContent;
  if(!id || !confirm(name+' 영상을 내 영상에서 삭제할까요? 해당 영상의 분석·클립도 삭제되며 복구할 수 없습니다. PC에서 선택한 원본 파일은 유지됩니다.')) return;
  player.pause(); player.removeAttribute('src'); player.load();
  try {
    await api('/api/media/'+id,{method:'DELETE'});
    await refresh(); notify('영상을 삭제했습니다.');
  } catch(error){ notify(error.message, true); library.dispatchEvent(new Event('change')); }
};
submit(el('vod'), async () => {
  notify('다시보기를 가져오는 중…');
  const url = el('vod').querySelector('input').value;
  const item = await api('/api/media/chzzk/import?url='+encodeURIComponent(url),{method:'POST'});
  await refresh(item.id);
  notify('VOD 등록 완료');
});
const studio=el('studio');
const nav=document.createElement('nav');
nav.className='workspace-nav'; nav.setAttribute('aria-label','작업 화면');
const pages={library:'영상 관리',analysis:'분석·작업',candidates:'후보 검토',results:'결과 보기'};
const importPanel=el('upload').closest('details')||el('upload').closest('section');
importPanel.before(nav);
function navigate(key){
  if(!Object.hasOwn(pages,key)) key='library';
  player.pause(); delete player.dataset.stopAt;
  el('details').querySelector('video')?.pause();
  importPanel.hidden=key!=='library';
  for(const panel of studio.querySelectorAll('[data-page]')) panel.hidden=panel.dataset.page!==key;
  library.closest('section').hidden=key!=='library';
  player.hidden=key!=='candidates';
  const host=key==='candidates'?el('candidate-player'):library.parentElement;
  host.append(player);
  for(const b of nav.children) b.setAttribute('aria-current',b.dataset.key===key?'page':'false');
}
for(const [key,label] of Object.entries(pages)){
  if(key==='analysis')continue;
  const b=button(label,()=>{location.hash=key;});
  b.dataset.key=key; nav.append(b);
}
window.addEventListener('hashchange',()=>navigate(location.hash.slice(1)));
navigate(location.hash.slice(1));
let suggestions=[],teamRole='',folderName=null,jobsSignature='',composeList=[],currentAnalysisJob=null,currentAnalysisTranscribed=false;
let draftRevision=0,draftStatus=null; // draftStatus holds the raw latest draft payload {revision,rows,parent,action}
function composeKey(rows,parent){return JSON.stringify([parent||null,rows.map(r=>[r.name,r.start_ms,r.end_ms])]);}
async function loadDraftStatus(){
  if(!library.value){ draftRevision=0; draftStatus=null; renderDraftStatus(); return; }
  const data=await api('/api/media/'+library.value+'/draft');
  draftRevision=data.revision;
  draftStatus=data.revision?data:null; // revision 0 means nobody has ever saved a draft for this video
  // Nothing built locally yet (fresh page, or a reviewer who never builds their own list):
  // show the saved composition so there is something to actually review before approving.
  if(!composeList.length && draftStatus?.rows.length){
    composeList=draftStatus.rows.map(r=>({name:r.name,start_ms:r.start_ms,end_ms:r.end_ms}));
    renderCompose();
  }
  renderDraftStatus();
}
function approvalMatches(){
  return Boolean(draftStatus) && draftStatus.action==='approve' &&
    composeKey(draftStatus.rows,draftStatus.parent)===composeKey(composeList,currentAnalysisJob);
}
function renderDraftStatus(){
  const canApprove=['owner','admin','reviewer'].includes(teamRole);
  const canEdit=['owner','admin','editor'].includes(teamRole);
  const approved=approvalMatches();
  const pendingReview=Boolean(draftStatus) && draftStatus.action==='save';
  el('draft-request').hidden=!canEdit;
  el('draft-request').disabled=!composeList.length;
  el('draft-approve').hidden=!canApprove;
  el('draft-approve').disabled=!pendingReview;
  el('draft-status').textContent=!composeList.length?''
    :approved?'검토자 승인 완료 — 바로 합본을 만들 수 있습니다.'
    :pendingReview?'검토 요청됨 — 승인을 기다리는 중입니다.'
    :teamRole==='editor'?'검토자의 승인이 필요합니다. "검토 요청"을 눌러 지금 구성을 저장하세요.'
    :'아직 승인되지 않은 구성입니다.';
}
el('draft-request').onclick=()=>Promise.resolve().then(async()=>{
  await api('/api/media/'+library.value+'/draft',{...post({revision:draftRevision,
    rows:composeList.map(c=>({name:c.name,start_ms:c.start_ms,end_ms:c.end_ms})),parent:currentAnalysisJob||null}),method:'PUT'});
  await loadDraftStatus();
  notify('검토를 요청했습니다.');
}).catch(error=>notify(error.message,true));
el('draft-approve').onclick=()=>Promise.resolve().then(async()=>{
  await api('/api/media/'+library.value+'/draft/approve',post({revision:draftRevision}));
  await loadDraftStatus();
  notify('구성을 승인했습니다.');
}).catch(error=>notify(error.message,true));
function renderCompose(){
  const list=el('compose-list');
  if(!list) return;
  list.replaceChildren();
  composeList.forEach((item,index)=>{
    const row=document.createElement('div');row.className='entry-row';
    const label=document.createElement('div');label.className='entry-label';
    const name=document.createElement('span');name.className='name';name.textContent=item.name;
    const startInput=document.createElement('input'),endInput=document.createElement('input');
    startInput.value=clock(item.start_ms);endInput.value=clock(item.end_ms);
    startInput.setAttribute('aria-label',item.name+' 시작');endInput.setAttribute('aria-label',item.name+' 끝');
    startInput.onchange=()=>{try{item.start_ms=milliseconds(startInput.value);}
      catch(error){notify(error.message,true);startInput.value=clock(item.start_ms);}};
    endInput.onchange=()=>{try{item.end_ms=milliseconds(endInput.value);}
      catch(error){notify(error.message,true);endInput.value=clock(item.end_ms);}};
    label.append(name,startInput,endInput);
    const actions=document.createElement('div');actions.className='actions';
    const up=button('▲',()=>{[composeList[index-1],composeList[index]]=[composeList[index],composeList[index-1]];renderCompose();});
    up.disabled=index===0;up.title='앞으로 이동';
    const down=button('▼',()=>{[composeList[index+1],composeList[index]]=[composeList[index],composeList[index+1]];renderCompose();});
    down.disabled=index===composeList.length-1;down.title='뒤로 이동';
    actions.append(up,down,button('제거',()=>{composeList.splice(index,1);renderCompose();}));
    row.append(label,actions);
    list.append(row);
  });
  if(!composeList.length) list.textContent='추천 후보에서 "추가"를 눌러 구간을 담으세요.';
  renderCandidates();
  renderDraftStatus();
}
el('compose-split').onchange=()=>{el('compose-minutes').disabled=!el('compose-split').checked;};
el('compose-build').onclick=()=>Promise.resolve().then(async()=>{
  if(!composeList.length) throw Error('합본에 담긴 구간이 없습니다.');
  if(teamRole==='editor' && !approvalMatches())
    throw Error('검토자의 승인을 받은 구성만 합본으로 만들 수 있습니다. 먼저 "검토 요청"을 누르세요.');
  // Unchecked = one file: 240 is the schema's max episode length, well past any realistic
  // manual selection, so the length-based splitter in export.py never actually cuts it up.
  const episodeMinutes=el('compose-split').checked?Number(el('compose-minutes').value):240;
  // Whenever the linked analysis has a transcript, always produce the SRT — captions are a
  // default deliverable now, not an opt-in; burning them into the video stays opt-in below.
  const captions=Boolean(currentAnalysisJob) && currentAnalysisTranscribed;
  const burnCaptions=el('compose-burn-captions').checked;
  await queue({kind:'export',episode_minutes:episodeMinutes,captions,burn_captions:burnCaptions,parent:currentAnalysisJob||undefined,
    audio:tracks(el('compose-audio').value),
    intervals:composeList.map(c=>({name:c.name,start_ms:c.start_ms,end_ms:c.end_ms}))});
  composeList=[]; renderCompose();
}).catch(error=>notify(error.message,true));
el('compose-clear').onclick=()=>{composeList=[];renderCompose();};
function candidateKind(cut){return cut.quiet?'quiet':cut.overlooked?'overlooked':'ranked';}
const candidateKindLabel={ranked:'추천 후보',quiet:'조용한 대화',overlooked:'놓쳤을 수 있는 구간'};
function renderCandidates(){
  const used=new Set();
  // Already-added candidates are hidden here while they sit in the compose list below,
  // so "추가" can't be double-clicked into a duplicate; removing them there brings them back.
  const added=new Set(composeList.map(item=>item.start_ms+':'+item.end_ms));
  const list=el('suggestions'); list.replaceChildren();
  const direction=Number(el("candidate-order").value);
  for(const cut of [...suggestions].sort((a,b)=>direction*(a.start_ms-b.start_ms||a.end_ms-b.end_ms))){
    if(candidateKind(cut)!==el('candidate-kind').value) continue;
    const key=cut.start_ms+':'+cut.end_ms;
    if(used.has(key) || added.has(key)) continue;
    used.add(key);
    const row=document.createElement('div');row.className='entry-row';
    const label=document.createElement('span');
    label.textContent=candidateKindLabel[candidateKind(cut)]+' · '+clock(cut.start_ms)+' – '+clock(cut.end_ms);
    const actions=document.createElement('div');actions.className='actions';
    actions.append(button('미리보기',async()=>{if(el('review-clips').value){el('review-clips').value='';player.src='/api/media/'+library.value+'/video';}
        player.currentTime=cut.start_ms/1000; player.dataset.stopAt=String(cut.end_ms/1000); await player.play();}),
      button('추가',()=>{
        composeList.push({name:candidateKindLabel[candidateKind(cut)]+' '+clock(cut.start_ms),start_ms:cut.start_ms,end_ms:cut.end_ms});
        renderCompose();
        notify('합본 구성에 추가했습니다.');
      }),
    );
    row.append(label,actions);
    list.append(row);
  }
  if(!list.childElementCount) list.textContent='검토할 후보가 없습니다.';
}
el('candidate-media').onchange=()=>{
  library.value=el('candidate-media').value;
  library.dispatchEvent(new Event('change'));
};
el('candidate-kind').onchange=renderCandidates;
el('review-clips').onchange=async()=>{
  delete player.dataset.stopAt;
  player.src=el('review-clips').value||'/api/media/'+library.value+'/video';
  await player.play();
};
el('candidate-edl').onclick=()=>{
  const kind=el('candidate-kind').value;
  const rows=suggestions.filter(c=>candidateKind(c)===kind).sort((a,b)=>a.start_ms-b.start_ms);
  if(!rows.length){notify('내보낼 후보가 없습니다.', true);return;}
  downloadEdl(rows,candidateKindLabel[kind],library.selectedOptions[0].text);
};
function downloadEdl(rows,title,sourceName){
  const tc=n=>[Math.floor(n/108000),Math.floor(n/1800)%60,Math.floor(n/30)%60,n%30].map(v=>String(v).padStart(2,'0')).join(':');
  const lines=['TITLE: '+title,'FCM: NON-DROP FRAME',''];let cursor=0;
  rows.forEach((c,i)=>{
    const start=Math.round(c.start_ms*.03),end=Math.round(c.end_ms*.03),next=cursor+end-start;
    lines.push(String(i+1).padStart(3,'0')+'  SOURCE   AA/V  C        '+[start,end,cursor,next].map(tc).join(' '),
      '* FROM CLIP NAME: '+sourceName,'');cursor=next;
  });
  const url=URL.createObjectURL(new Blob([lines.join('\r\n')],{type:'text/plain;charset=utf-8'}));
  const a=document.createElement('a');a.href=url;a.download=title+'.edl';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
el('candidate-order').onchange=renderCandidates;
const base=()=>'/api/media/'+library.value+'/jobs';
const tracks=value=>value.trim()?value.split(',').map(s=>Number(s.trim())):null;
async function queue(data){
  if(!library.value) throw Error('먼저 영상을 등록하세요.');
  const mediaId=library.value;
  await api(base(),post(data));
  if(library.value!==mediaId)return;
  notify('작업 등록 완료');
  if(data.kind==='review'){
    location.hash='analysis';
    navigate('analysis');
    const heading=el('jobs-title');
    heading.focus({preventScroll:true});
    heading.scrollIntoView({block:'start'});
  }
  if(['analysis','split','export'].includes(data.kind)) location.hash='analysis';
  await listJobs();
}
submit(el('analysis'),async()=>{
  const f=el('analysis').elements;
  await queue({kind:'analysis',fraction:Number(f.fraction.value),index:f.index.value===''?null:Number(f.index.value),
    audio:tracks(f.audio.value),stt:f.stt.checked,model:f.model.value,device:f.device.value});
});
function button(label,action){
  const b=document.createElement('button'); b.type='button'; b.textContent=label;
  b.onclick=()=>Promise.resolve().then(action).catch(error=>notify(error.message, true));
  return b;
}
function clock(ms){
  const pad=n=>String(n).padStart(2,'0');
  const sec=Math.floor(ms/1000);
  const fraction=ms%1000;
  return [Math.floor(sec/3600),Math.floor(sec/60)%60,sec%60].map(pad).join(':')
    +(fraction?'.'+String(fraction).padStart(3,'0'):'');
}
// Reference-only ranges (part/chapter lists) read easier rounded to the second;
// editable time fields keep clock()'s millisecond precision.
function roughClock(ms){ return clock(Math.round(ms/1000)*1000); }
function milliseconds(input){
  const m=/^(\d+):([0-5]\d):([0-5]\d)(?:\.(\d{1,3}))?$/.exec(input.trim());
  if(!m) throw Error('시간은 시:분:초 형식으로 입력하세요. 예: 01:15:35');
  return ((Number(m[1])*60+Number(m[2]))*60+Number(m[3]))*1000+Number((m[4]||'').padEnd(3,'0'));
}
const groups={opening:'저챗',game:'게임플레이',closing:'마무리 저챗',highlight:'하이라이트'};
player.addEventListener('timeupdate',()=>{
  if(player.dataset.stopAt && player.currentTime>=Number(player.dataset.stopAt)){
    player.pause(); delete player.dataset.stopAt;
  }
});
function link(parent,url,text){
  const a=document.createElement('a'); a.href=url+'?download=true'; a.download=url.split('/').pop(); a.textContent=text;
  parent.append(a,' ');
}
function addResults(parent,prefix,data){
  const range=r=>clock(r.start_ms)+' – '+clock(r.end_ms);
  const score=n=>typeof n==='number'?n.toFixed(2):'—';
  function section(container,title,file,loadRows){
    const box=document.createElement('details'), heading=document.createElement('summary');
    heading.textContent=title; box.append(heading); container.append(box);
    let started=false;
    box.ontoggle=async()=>{
      if(!box.open || started) return;
      started=true;
      const body=document.createElement('div'); box.append(body);
      body.textContent='불러오는 중…';
      try {
        const result=await loadRows();
        if(result instanceof Node){
          body.replaceChildren(result);
          link(body,prefix+file,'원본 JSON 다운로드');
          return;
        }
        const rows=result;
        let page=0;
        function render(){
          body.replaceChildren();
          for(const text of rows.slice(page*50,page*50+50)){
            const line=document.createElement('div'); line.textContent=text; body.append(line);
          }
          if(!rows.length) body.textContent='해당 구간이 없습니다. ';
          if(page>0) body.append(button('이전 50개',()=>{page--;render();}));
          if((page+1)*50<rows.length) body.append(button('다음 50개',()=>{page++;render();}));
          link(body,prefix+file,'원본 JSON 다운로드');
        }
        render();
      }catch(error){body.remove(); started=false; notify(error.message, true);}
    };
  }
  section(parent,'시간대별 분석 보고서','report.json',()=>{
    const table=document.createElement('table'); table.className='hours-table';
    table.innerHTML='<thead><tr><th>시간대</th><th>분석 분량</th><th>후보</th><th>주요 내용</th></tr></thead>';
    const tbody=document.createElement('tbody');
    for(const h of data.hours){
      const tr=document.createElement('tr');
      for(const text of [range(h),clock(h.observed_ms),h.ranks.length+'개',(h.summaries||[]).map(s=>s.summary).join(' · ')]){
        const td=document.createElement('td'); td.textContent=text; tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(tbody);
    return table;
  });
  if(data.transcribed) section(parent,'방송 대사 보기','transcripts.json',async()=>{
    const t=await api(prefix+'transcripts.json');
    return t.utterances.map(r=>range(r)+' · 트랙 '+r.track+' · '+r.text);
  });
  const advanced=document.createElement('details'), advHeading=document.createElement('summary');
  advHeading.textContent='고급 분석 데이터'; advanced.append(advHeading); parent.append(advanced);
  const advBody=document.createElement('div'); advanced.append(advBody);
  link(advBody,prefix+'candidates.json','후보 원본 JSON 다운로드');
  section(advBody,'5초 단위 영상·음성 신호','signals.json',async()=>{
    const s=await api(prefix+'signals.json');
    return s.windows.map(r=>range(r)+' · 화면 변화(상대값) '+score(r.frame_change_norm)
      +Object.entries(r.audio).map(([track,a])=>' · 트랙 '+track+' 음량(상대값) '+score(a.rms_norm)
        +' / 발화 비율 '+(typeof a.vad_density==='number'?Math.round(a.vad_density*100)+'%':'—')).join(''));
  });
}
async function showJob(job,episodeFile){
  const current=library.value, selection=mediaSelection;
  const prefix=base()+'/'+job.id+'/files/';
  const data=await api(prefix+'result.json');
  if(library.value!==current || selection!==mediaSelection) return;
  if(job.kind==='analysis' && currentAnalysisJob!==null && currentAnalysisJob!==job.id && composeList.length){
    if(!confirm('지금 구성한 합본 목록을 비우고 다른 분석을 열까요?')) return false;
    composeList=[];
    renderCompose();
  }
  const details=el(job.kind==='analysis'?'analysis-details':'details'); details.replaceChildren();
  details.dataset.job=job.id;
  if(Array.isArray(data.parts)){
    const heading=document.createElement('h3');
    heading.textContent='자동 분리된 방송 파트'; details.append(heading);
    if(!data.parts.length) details.append('저챗과 게임의 두 경계를 구별하지 못했습니다.');
    else{
      const viewer=document.createElement('video');
      viewer.controls=true; viewer.preload='metadata';
      for(const part of data.parts){
        const row=document.createElement('div'); row.className='entry-row';
        const actions=document.createElement('div'); actions.className='actions';
        const url=prefix+part.file;
        const trigger=button('',async()=>{ viewer.src=url; await viewer.play(); });
        trigger.className='part-trigger';
        const name=document.createElement('span'); name.className='name'; name.textContent=groups[part.group];
        const range=document.createElement('span'); range.textContent=roughClock(part.start_ms)+' – '+roughClock(part.end_ms);
        trigger.append(name,range);
        row.append(trigger);
        link(actions,url,groups[part.group]+' 다운로드');
        row.append(actions);
        details.append(row);
      }
      details.append(viewer);
    }
  }else if(job.kind==='analysis' && !data.partial){
    if(data.parts_error) details.append('방송 파일 생성 실패: '+data.parts_error+' ');
    details.append(button('기존 분석으로 방송 파트 생성',()=>queue({kind:'split',parent:job.id})));
  }
  if(job.kind==='split') return;
  if(job.kind==='analysis'){
    const summary=document.createElement('section'); summary.className='analysis-summary';
    const status=document.createElement('p'); status.className='status-line';
    status.textContent=data.partial?'🟡 부분 분석 완료':'🟢 분석 완료';
    const stats=document.createElement('div'); stats.className='stat-cards';
    const stat=(label,value)=>{
      const card=document.createElement('div'); card.className='stat-card';
      const n=document.createElement('strong'); n.textContent=value;
      const l=document.createElement('span'); l.textContent=label;
      card.append(n,l); return card;
    };
    const observedMs=data.hours.reduce((sum,h)=>sum+h.observed_ms,0);
    stats.append(stat('하이라이트 후보',data.ranked.length+'개'),stat('분석 분량',clock(observedMs)),
      stat('방송 파트',(data.parts?.length??0)+'개'));
    const cta=button('하이라이트 후보 검토하기 ('+data.ranked.length+'개)',()=>{
      if(!data.ranked.length) el('candidate-kind').value='quiet';
      renderCandidates();
      location.hash='candidates';
    });
    cta.className='primary summary-cta';
    if(!data.ranked.length){ cta.disabled=true; cta.textContent='발견된 하이라이트가 없습니다'; }
    summary.append(status,stats,cta);
    details.prepend(summary);
    currentAnalysisJob=job.id;
    currentAnalysisTranscribed=Boolean(data.transcribed);
    const burnBox=el('compose-burn-captions');
    burnBox.disabled=!currentAnalysisTranscribed;
    burnBox.title=currentAnalysisTranscribed?'':'이 분석에는 음성 인식 결과가 없습니다. "한국어 음성 인식"을 켜고 다시 분석하세요.';
    if(!currentAnalysisTranscribed) burnBox.checked=false;
    renderDraftStatus();
    suggestions=data.ranked;
    renderCandidates();
    const extra=await api(prefix+'candidates.json');
    if(library.value!==current || !details.isConnected || suggestions!==data.ranked) return;
    // Quiet speech and below-the-bar activity are both measured every five seconds.
    // Keep one review card per overlapping scene, giving the ranked highlights first
    // choice, then quiet speech, so "놓쳤을 수 있는 구간" never shadows a better pick.
    const scenes=[...data.ranked];
    for(const r of [...extra.quiet_review].sort((a,b)=>b.score-a.score||a.start_ms-b.start_ms)){
      if(!scenes.some(s=>s.start_ms<r.end_ms && r.start_ms<s.end_ms)) scenes.push({...r,quiet:true});
    }
    for(const r of [...(extra.overlooked_review||[])].sort((a,b)=>b.score-a.score||a.start_ms-b.start_ms)){
      if(!scenes.some(s=>s.start_ms<r.end_ms && r.start_ms<s.end_ms)) scenes.push({...r,overlooked:true});
    }
    suggestions=scenes;
    renderCandidates();
    notify('하이라이트 후보 '+data.ranked.length+'개');
    if(summary.isConnected && scenes.length){
      cta.disabled=false;
      cta.textContent=scenes.length>data.ranked.length
        ?'후보 검토하기 ('+scenes.length+'개 · 추가 검토 '+(scenes.length-data.ranked.length)+'개 포함)'
        :'하이라이트 후보 검토하기 ('+scenes.length+'개)';
      // Quick-fill reuses the candidates already reviewed above — never recomputed server-side —
      // so what you see here is exactly what ends up in the compilation.
      const fillRow=document.createElement('div'); fillRow.className='actions';
      const quietByDefault={opening:true, game:false, closing:true};
      const fill=(range,includeQuiet,label)=>{
        // "놓쳤을 수 있는 구간"은 신뢰도가 낮아 빠르게 담기에서는 항상 제외 —
        // 사람이 직접 훑어보고 고를 때만 "추가" 버튼으로 담도록 둔다.
        const added=new Set(composeList.map(c=>c.start_ms+':'+c.end_ms));
        let count=0;
        for(const s of scenes){
          if(s.overlooked) continue;
          if(s.quiet && !includeQuiet) continue;
          if(range && !(s.start_ms<range.end_ms && s.end_ms>range.start_ms)) continue;
          const key=s.start_ms+':'+s.end_ms;
          if(added.has(key)) continue;
          added.add(key);
          composeList.push({name:(s.quiet?'조용한 대화 ':'추천 ')+clock(s.start_ms),start_ms:s.start_ms,end_ms:s.end_ms});
          count++;
        }
        renderCompose();
        notify(label+' 후보 '+count+'개를 합본 구성에 담았습니다.'+(count?'':' (이미 담겼거나 해당 구간에 후보가 없습니다)'));
      };
      fillRow.append(button('전체 하이라이트 담기',()=>fill(null,false,'전체 하이라이트')));
      for(const part of data.parts||[]){
        fillRow.append(button(groups[part.group]+' 담기',()=>fill(part,quietByDefault[part.group]??false,groups[part.group])));
      }
      summary.append(fillRow);
    }
    const lengthHint=el('length-hint');
    if(lengthHint) try{
      const tier=await api(base()+'/'+job.id+'/length-recommendation');
      if(library.value===current && lengthHint.isConnected && details.dataset.job===job.id){
        lengthHint.replaceChildren();
        const row=document.createElement('div');row.className='entry-row';
        const text=document.createElement('span');
        text.textContent=(tier.tier==='short'?'숏폼(8~15분)':'롱폼(20~50분)')+' 추천 · 약 '+
          Math.round(tier.target_ms/60000)+'분 · 하이라이트 '+tier.clips.length+'개 · '+tier.reason;
        const actions=document.createElement('div');actions.className='actions';
        const fill=button('추천대로 채우기',()=>{
          if(composeList.length && !confirm('지금 구성한 목록을 추천 내용으로 바꿀까요?')) return;
          // tier.clips is already overlap-merged and trimmed to the target length server-side;
          // the split option stays off here since this already is the single target-length edit.
          composeList=tier.clips.map(c=>({name:'추천 '+clock(c.start_ms),start_ms:c.start_ms,end_ms:c.end_ms}));
          renderCompose();
          notify('추천 구성을 담았습니다. 순서와 구간을 확인한 뒤 합본을 만드세요.');
        });
        fill.disabled=!tier.clips.length;
        actions.append(fill);
        row.append(text,actions);
        lengthHint.append(row);
        if(summary.isConnected){
          const recommend=document.createElement('p'); recommend.className='summary-recommend';
          recommend.textContent='추천 편집 '+(tier.tier==='short'?'숏폼':'롱폼')+' 약 '+
            Math.round(tier.target_ms/60000)+'분 · 하이라이트 '+tier.clips.length+'개';
          summary.append(recommend);
        }
      }
    }catch{ /* 보조 기능: 실패해도 나머지 화면은 그대로 둔다 */ }
    if(library.value!==current || details.dataset.job!==job.id) return;
    addResults(details,prefix,data);
    const report=document.createElement('details'), heading=document.createElement('summary');
    heading.textContent='세부 챕터 보기 · AI 추정'; report.append(heading);details.append(report);
    const chapters=await api(base()+'/'+job.id+'/chapters');
    if(library.value!==current || !report.isConnected || details.dataset.job!==job.id)return;
    heading.textContent='세부 챕터 보기 ('+chapters.length+'개) · AI 추정';
    if(!chapters.length) report.append('전체 방송 경계를 확인하지 못했습니다.');
    const chapterPlayer=document.createElement('video');
    chapterPlayer.controls=true;chapterPlayer.preload='none';
    if(chapters.length) report.append(chapterPlayer);
    chapterPlayer.ontimeupdate=()=>{
      if(chapterPlayer.currentTime>=Number(chapterPlayer.dataset.end)) chapterPlayer.pause();
    };
    for(const chapter of chapters){
      const row=document.createElement('div'); row.className='entry-row';
      const label=document.createElement('div'); label.className='entry-label';
      const name=document.createElement('span'); name.className='name'; name.textContent=chapter.kind;
      const range=document.createElement('span'); range.textContent=roughClock(chapter.start_ms)+' – '+roughClock(chapter.end_ms);
      const note=document.createElement('span'); note.className='note'; note.textContent=chapter.title;
      if(chapter.cue && chapter.evidence)note.append(' · 전환 발언: '+chapter.evidence);
      label.append(name,range,note);
      const actions=document.createElement('div'); actions.className='actions';
      actions.append(button('구간 보기',async()=>{
          if(!chapterPlayer.src) chapterPlayer.src='/api/media/'+current+'/video';
          chapterPlayer.dataset.end=String(chapter.end_ms/1000);
          chapterPlayer.currentTime=chapter.start_ms/1000;await chapterPlayer.play();
        }),
        button('이 구간 추출',()=>queue({kind:'export',intervals:[{start_ms:chapter.start_ms,end_ms:chapter.end_ms,name:chapter.kind+' '+chapter.title}]})));
      row.append(label,actions);
      report.append(row);
    }
  }else if(job.kind==='export'){
    if(data.fallback) details.append(data.fallback);
    const viewer=document.createElement('video'), chooser=document.createElement('select');
    viewer.controls=true; viewer.playsInline=true; viewer.preload='metadata';
    viewer.setAttribute('aria-label','편집 결과 미리보기');
    chooser.setAttribute('aria-label','재생할 합본');
    for(const [i,episode] of (data.episodes||[]).entries()){
      if(episode.file!=='final.mp4') chooser.add(new Option((job.labels?.[episode.file]?.name||'합본 '+(i+1)+'편')+' · '+clock(episode.duration_ms),episode.file));
    }
    chooser.add(new Option(job.labels?.['final.mp4']?.name||((groups[job.compilation]||'최종')+' 합본'),'final.mp4'));
    const downloads=document.createElement('div');
    function selectPreview(){
      viewer.src=prefix+chooser.value;
      downloads.replaceChildren();
      link(downloads,viewer.src,'선택 영상 다운로드');
      link(downloads,prefix+'timeline.edl','편집 타임라인 EDL');
      link(downloads,prefix+'edits.csv','편집점 CSV 다운로드');
      link(downloads,prefix+'edits.json','편집점 JSON 다운로드');
      // The SRT is timed to the full compilation only — not meaningful for a split episode file.
      if(data.captions && chooser.value==='final.mp4') link(downloads,prefix+'final.srt','자막 SRT 다운로드 (프리미어 등 편집기용)');
    }
    chooser.onchange=selectPreview;
    if(episodeFile && Array.from(chooser.options).some(o=>o.value===episodeFile)) chooser.value=episodeFile;
    details.append('합본 '+clock(data.edits.at(-1)?.timeline_end_ms||0)+' · '+data.edits.length+'개 클립',chooser,viewer,downloads); selectPreview();
    if(teamRole==='viewer') return;
    const form=document.createElement('form');form.className='review-form';
    form.innerHTML='<label>검수할 영상 <select name="target" required></select></label> <label>공급자 <select name="provider"><option value="openai">GPT · 화면 표본과 대사</option><option value="gemini">Gemini · 영상과 음성</option></select></label><label>리뷰 모델 <select required name="model"></select></label> <label>예산(원) <input name="budget" required type="number" min="1"></label> <label>예상 비용(원) <input name="estimate" required type="number" min="1"></label><label><input type="checkbox" name="consent" required> 선택 영상의 검수 자료(대사·편집 타임라인 포함) 전송에 동의</label><label><input type="checkbox" name="third" required> 디스코드 등 제3자의 음성·대사가 없거나 해당 공급자에 전송할 동의를 받았습니다.</label><button class="primary">LLM 검수 요청</button>';
    const transcript=document.createElement('textarea'); transcript.name='transcript';
    transcript.placeholder='추가 편집 메모 (선택)'; transcript.setAttribute('aria-label','추가 편집 메모'); form.insertBefore(transcript,form.querySelector('button'));
    const reviewPanel=document.createElement("details"), title=document.createElement("summary"); title.textContent="LLM 영상 검수"; reviewPanel.append(title,form); details.append(reviewPanel); const f=form.elements;
    const targetSelect=f.namedItem('target');
    for(const option of chooser.options)targetSelect.add(new Option(option.text,option.value));
    for(const [index,edit] of data.edits.entries())targetSelect.add(new Option('개별 클립 '+(index+1)+' · '+clock(edit.start_ms)+' – '+clock(edit.end_ms),edit.file));
    targetSelect.value=episodeFile||chooser.value;
    const resetConsent=()=>{f.consent.checked=false;f.third.checked=false;};
    function previewTarget(){
      viewer.src=prefix+targetSelect.value;
      downloads.querySelector('a').href=viewer.src+'?download=true';
      chooser.selectedIndex=Array.from(chooser.options).findIndex(o=>o.value===targetSelect.value);
      resetConsent();
    }
    targetSelect.onchange=previewTarget;
    if(targetSelect.value!==chooser.value)previewTarget();
    chooser.onchange=()=>{selectPreview();targetSelect.value=chooser.value;resetConsent();};
    const inputs=document.createElement('p');
    form.insertBefore(inputs,transcript);
    function updateModels(){
      const gpt=f.provider.value==='openai';
      const models=gpt?['gpt-4.1-mini','gpt-4.1','gpt-6.3-astra']:['gemini-2.5-flash','gemini-2.5-pro'];
      f.model.replaceChildren(...models.map(name=>new Option(name,name)));
      inputs.textContent=(gpt?'GPT: 화면 표본만 전송하며 원음은 보내지 않습니다.':'Gemini: 선택 영상과 음성을 전송합니다.')+' 편집 타임라인과 해당 구간 대사를 자동 첨부합니다. 전사가 없으면 오디오가 있는 영상에서 먼저 전사합니다.';
      resetConsent();
    }
    f.provider.onchange=updateModels;
    updateModels();
    submit(form,()=>queue({kind:'review',parent:job.id,review_file:targetSelect.value,provider:f.provider.value,third_party_consent:f.third.checked,provider_model:f.model.value,
      budget:Number(f.budget.value),estimate:Number(f.estimate.value),consent:f.consent.checked,transcript:f.transcript.value}));
  }else{
    if(job.kind==='review'){
      const report=document.createElement('a');report.href=prefix+'review.pdf';report.target='_blank';report.rel='noopener';
      report.textContent='검수 보고서 열기 (PDF)';details.append(report);
      const summary=document.createElement('p');summary.textContent=data.summary;details.append(summary);
      if(!job.parent || !data.highlights?.length)return;
      const parentFiles=base()+'/'+job.parent+'/files/';
      const manifest=await api(parentFiles+'edits.json');
      if(selection!==mediaSelection || details.dataset.job!==job.id)return;
      const clip=manifest.edits.find(edit=>edit.file===job.review_target);
      const offset=clip?.start_ms||0;
      const length=clip?clip.end_ms-offset:job.review_target==='final.mp4'
        ?manifest.edits.at(-1).timeline_end_ms:manifest.episodes.find(e=>e.file===job.review_target)?.duration_ms;
      if(!length)return;
      const preview=document.createElement('video');preview.controls=true;preview.preload='metadata';
      preview.src=parentFiles+job.review_target;details.append(preview);
      let stopAt=null;
      preview.ontimeupdate=()=>{if(stopAt!==null && preview.currentTime>=stopAt){preview.pause();stopAt=null;}};
      const selected=[];
      for(const h of data.highlights){
        const card=document.createElement('fieldset'); card.className='highlight-card';
        const title=document.createElement('legend');
        const check=document.createElement('input');check.type='checkbox';check.setAttribute('aria-label',h.title+' 선택');
        const titleText=document.createElement('span');titleText.textContent=h.title;
        const score=document.createElement('span');score.className='score';
        score.textContent='점수 '+h.score+'/100 · 확신도 '+h.confidence.toFixed(2);
        title.append(check,titleText,score);card.append(title);
        const why=document.createElement('p');why.className='why';why.textContent=h.reason;card.append(why);
        const row=document.createElement('div'); row.className='time-row';
        function field(label,value){
          const wrap=document.createElement('label'),input=document.createElement('input');
          input.value=clock(value-offset);wrap.append(label,input);row.append(wrap);return input;
        }
        const start=field('선택 영상 시작',h.start_ms),end=field('끝',h.end_ms);
        const bounds=()=>{
          const start_ms=milliseconds(start.value),end_ms=milliseconds(end.value);
          if(!(start_ms<end_ms && end_ms<=length))throw Error('선택 영상 범위 안에서 시작과 끝을 지정하세요.');
          return {start_ms,end_ms};
        };
        row.append(button('전후 5초 재생',async()=>{
          const b=bounds();preview.currentTime=Math.max(0,b.start_ms/1000-5);
          stopAt=Math.min(length/1000,b.end_ms/1000+5);await preview.play();
        }));
        card.append(row);
        details.append(card);selected.push({check,bounds});
      }
      details.append(button('선택 구간 EDL · 검수 영상 기준',()=>{
        const cuts=selected.filter(c=>c.check.checked).map(c=>c.bounds());
        if(!cuts.length)throw Error('내보낼 추천 구간을 선택하세요.');
        downloadEdl(cuts,'검수 선택 구간',job.review_target);
      }));
    }else{
      const pre=document.createElement('pre'); pre.textContent=JSON.stringify(data,null,2); details.append(pre);
    }
  }
}
function episodeItems(job){
  const category=groups[job.compilation]||'하이라이트';
  return (job.episodes||[{file:'final.mp4'}]).map((part,i)=>({
    ...part,name:category+' '+(i+1),category,...job.labels?.[part.file],job
  }));
}
let resultCatalog=[], resultMedia=null, browsingClips=false, browsingReports=false;
function renderFolders(jobs){
  const exports=jobs.filter(j=>j.kind==='export' && j.status==='done');
  const entries=exports.flatMap(episodeItems), aliases=exports[0]?.folder_names||{};
  const folders=el('folders'); folders.replaceChildren();
  const editable=['editor','admin','owner'].includes(teamRole), removable=['admin','owner'].includes(teamRole);
  const endpoint=base();
  const clear=()=>{el('details').replaceChildren();renderFolders(jobs);};
  const crumbs=el('result-path');crumbs.replaceChildren();
  function crumb(label,open){
    if(crumbs.childNodes.length)crumbs.append(' › ');
    if(open)crumbs.append(button(label,open));
    else{const current=document.createElement('span');current.textContent=label;current.setAttribute('aria-current','page');crumbs.append(current);}
  }
  crumb('전체 영상',resultMedia?()=>{resultMedia=null;folderName=null;browsingClips=browsingReports=false;clear();}:null);
  async function rename(key,current){
    const name=prompt('새 이름',current)?.trim();if(!name || name===current)return;
    await api(endpoint+'/folders',{...post({key,name}),method:'PUT'});await listJobs();
  }
  function tile(icon,title,open,onRename,onDelete,onMove){
    const card=document.createElement('article'), main=button(title,open);
    const glyph=document.createElement('span');glyph.className='result-icon';glyph.textContent=icon;main.prepend(glyph);
    card.className='result-card';card.append(main);
    if(onRename && editable){
      const menu=document.createElement('div');menu.className='result-menu';menu.hidden=true;
      menu.append(button('이름 변경',onRename));
      if(onMove)menu.append(button('분류 이동',onMove));
      const reveal=e=>{e.preventDefault();for(const other of folders.querySelectorAll('.result-menu'))other.hidden=true;
        menu.hidden=false;menu.firstChild.focus();};
      card.oncontextmenu=reveal;
      main.onkeydown=e=>{if(e.key==='ContextMenu'||(e.shiftKey&&e.key==='F10'))reveal(e);};
      menu.onkeydown=e=>{if(e.key==='Escape'){menu.hidden=true;main.focus();}};
      menu.onfocusout=e=>{if(!menu.contains(e.relatedTarget))menu.hidden=true;};
      menu.onclick=()=>{menu.hidden=true;};card.append(menu);
    }
    if(onDelete && removable){
      const del=button('×',onDelete);del.className='tile-delete';del.title=title+' 삭제';del.setAttribute('aria-label',del.title);card.append(del);
    }
    folders.append(card);
    return glyph;
  }
  async function removeJobs(ids,title){
    if(!confirm('「'+title+'」의 합본 작업 '+ids.length+'개와 모든 편·클립을 서버에서 삭제할까요? 원본 영상은 유지됩니다.'))return;
    try{for(const id of ids)await api(endpoint+'/'+id,{method:'DELETE'});}
    finally{if(endpoint===base()){browsingClips=false;el('details').replaceChildren();await listJobs();}}
  }
  if(!resultMedia){
    for(const item of resultCatalog){
      const cover=tile('🎞',item.name,()=>{
        library.value=item.id;
        library.dispatchEvent(new Event('change'));
        resultMedia=item.id;
        folders.textContent='선택한 영상의 결과를 불러오는 중…';
      });
      const image=document.createElement('img');
      image.className='source-cover';image.loading='lazy';image.alt='';
      image.onerror=()=>cover.replaceChildren('🎞');
      image.src='/api/media/'+item.id+'/thumbnail';
      cover.replaceChildren(image);
    }
    if(!resultCatalog.length)folders.textContent='등록된 영상이 없습니다.';
    return;
  }
  if(resultMedia!==library.value)return;
  const categories=[...new Set(entries.map(e=>e.category))];
  if(!categories.includes(folderName)){folderName=null;browsingClips=false;}
  const mediaName=library.selectedOptions[0]?.text||'영상';
  crumb(mediaName,folderName||browsingReports?()=>{folderName=null;browsingClips=browsingReports=false;clear();}:null);
  if(browsingReports){
    crumb('결과파일');
    const reports=jobs.filter(j=>j.kind==='review' && j.status==='done');
    for(const job of reports){
      const link=document.createElement('a');
      link.href=endpoint+'/'+job.id+'/files/review.pdf';link.target='_blank';link.rel='noopener';
      link.textContent='검수 보고서 · '+job.review_target+' · '+new Date(job.created*1000).toLocaleString('ko-KR')+' · PDF';
      const card=document.createElement('article');card.className='entry-row';
      card.append(link,button('추천 구간 검토',()=>showJob(job)));folders.append(card);
    }
    if(!reports.length)folders.append('완료된 검수 보고서가 없습니다.');
    return;
  }
  if(folderName)crumb(aliases['category:'+folderName]||folderName,browsingClips?()=>{browsingClips=false;clear();}:null);
  if(browsingClips)crumb(aliases['clips-category:'+folderName]||'합본 구성 클립');
  if(!folderName){
    if(teamRole!=='viewer')tile('📁','결과파일',()=>{browsingReports=true;clear();});
    for(const cat of categories){
      const key='category:'+cat,title=aliases[key]||cat,ids=[...new Set(entries.filter(e=>e.category===cat).map(e=>e.job.id))];
      const shared=entries.some(e=>ids.includes(e.job.id)&&e.category!==cat);
      tile('📁',title,()=>{folderName=cat;browsingClips=false;clear();},()=>rename(key,title),shared?null:()=>removeJobs(ids,title));
    }
    if(!entries.length)folders.append('이 영상에는 아직 생성된 합본이 없습니다.');
    return;
  }
  const grouped=entries.filter(e=>e.category===folderName);
  const categoryJobs=[...new Set(grouped.map(e=>e.job))];
  if(!browsingClips){
    for(const [index,e] of grouped.entries()){
      const job=e.job;
      const change=async(move)=>{
        const value=prompt(move?'새 카테고리':'새 이름',move?e.category:e.name)?.trim();if(!value)return;
        const category=move?value:e.category,name=move?e.name:value;
        await api(endpoint+'/'+job.id+'/episodes/'+e.file,{...post({name,category}),method:'PUT'});
        folderName=category;await listJobs();
      };
      tile('▶',(index+1)+'편 · '+e.name,()=>showJob(job,e.file),()=>change(false),null,()=>change(true));
    }
    const key='clips-category:'+folderName,title=aliases[key]||'합본 구성 클립';
    tile('📁',title,()=>{browsingClips=true;clear();},()=>rename(key,title));
  }else{
    for(const job of categoryJobs){
    for(let i=1;i<=job.clips;i++){
      const file='clip-'+String(i).padStart(4,'0')+'.mp4',key=job.id+':'+file,title=aliases[key]||'클립 '+i;
      tile('▶',categoryJobs.length>1?title+' · '+job.id.slice(0,6):title,async()=>{
        if(teamRole!=='viewer'){await showJob(job,file);return;}
        const viewer=document.createElement('video');viewer.controls=true;viewer.src=endpoint+'/'+job.id+'/files/'+file;
        el('details').replaceChildren(title,viewer);await viewer.play();
      },()=>rename(key,title));
    }
    }
  }
}
let mediaSelection=0, jobsRequest=0;
async function listJobs(openSaved=false){
  const current=library.value;
  if(!current) return;
  const request=++jobsRequest, selection=mediaSelection;
  const jobs=await api(base());
  if(request!==jobsRequest || selection!==mediaSelection || library.value!==current) return;
  let autoOpen=null;
  const signature=JSON.stringify(jobs);
  if(signature!==jobsSignature){
    jobsSignature=signature;
    const analyses=jobs.filter(j=>j.kind==='analysis' && j.status==='done' && !j.partial);
    if(!openSaved && !currentAnalysisJob && analyses.length) autoOpen=analyses[0];
    renderFolders(jobs);
    const clips=el('review-clips'),previousClip=clips.value;
    clips.replaceChildren(new Option('원본 후보 미리보기',''));
    for(const job of jobs.filter(j=>j.kind==='export' && j.status==='done')){
      for(let i=1;i<=job.clips;i++)clips.add(new Option((groups[job.compilation]||'하이라이트')+' · '+job.id.slice(0,6)+' · 클립 '+i,
        base()+'/'+job.id+'/files/clip-'+String(i).padStart(4,'0')+'.mp4'));
    }
    if(previousClip && Array.from(clips.options).some(o=>o.value===previousClip))clips.value=previousClip;
  }
  el('jobs').replaceChildren(...jobs.map(job=>{
    const row=document.createElement('div');
    const kinds={analysis:'하이라이트 분석',split:'방송 파트 자동 분리',export:'클립·합본 생성',evaluate:'품질 평가',review:'AI 클립 리뷰'};
    const states={done:'완료',running:'진행 중',queued:'대기',cancelled:'취소됨',failed:'실패'};
    const head=document.createElement('div');head.className='job-head';row.append(head);
    const heading=document.createElement('strong');head.append(heading);
    heading.textContent=(groups[job.compilation]?groups[job.compilation]+' 합본':kinds[job.kind]||job.kind)+' · '+(states[job.status]||job.status)+' '+(job.total?job.done+'/'+job.total:'')+' '+(job.error||'');
    if(job.duration_ms!==undefined){
      const stat=document.createElement('span');stat.className='job-stat';
      stat.textContent=clock(job.duration_ms)+' · '+job.clips+'클립 · '+
        (job.auto_fraction===null?'선택 편집점':'자동 후보 '+Math.round(job.auto_fraction*100)+'%');
      head.append(stat);
    }
    const label=document.createElement('label'), bar=document.createElement('progress');
    const phase=job.status!=='running'?states[job.status]||job.status:
      job.phase==='report'?'보고서 정리':job.phase==='split'?'방송 파일 생성':
      job.total?'구간 분석':'진행 중';
    const measured=job.percent??(job.total>0 && Number.isFinite(job.done)?Math.floor(100*job.done/job.total):null);
    const percent=job.status==='done'?100:job.status==='queued'?0:measured;
    bar.max=100;
    if(percent!==null) bar.value=percent;
    else if(job.status!=='running'){
      bar.value=0;
      bar.setAttribute('aria-valuetext','진행률 기록 없음');
    }
    label.append(phase+(percent===null?' ':' '+percent+'% '),bar);
    row.append(label);
    if(job.episodes){
      const episodes=document.createElement('div');episodes.className='episodes';
      for(const e of episodeItems(job))episodes.append(button(e.name,async()=>{
        await showJob(job,e.file);location.hash='results';
      }));
      row.append(episodes);
    }
    const actions=document.createElement('div');actions.className='actions';
    row.append(actions);
    if(job.status==='done') actions.append(button('결과 열기',async()=>{
      if(await showJob(job)===false) return;
      const key=job.kind==='analysis'?'analysis':'results';
      location.hash=key; navigate(key);
    }));
    else{
      if(['running','queued'].includes(job.status)) actions.append(button('취소 요청',()=>api(base()+'/'+job.id+'/cancel',{method:'POST'})));
      if(job.kind!=='review') actions.append(button('재개',()=>api(base()+'/'+job.id+'/retry',{method:'POST'})));
    }
    if(['owner','admin'].includes(teamRole)){
      const remove=button('작업 삭제',async()=>{
        if(!confirm('이 작업과 서버에 저장된 해당 작업의 결과 파일을 삭제할까요? 원본 영상과 다른 작업은 유지됩니다.')) return;
        await api('/api/media/'+current+'/jobs/'+job.id,{method:'DELETE'});
        if(current!==library.value) return;
        const panel=el(job.kind==='analysis'?'analysis-details':'details');
        if(panel.dataset.job===job.id){
          panel.replaceChildren();
          if(job.kind==='analysis'){suggestions=[];renderCandidates();}
        }
        await listJobs(); notify('작업과 해당 결과 파일을 삭제했습니다.');
      });
      remove.disabled=!['done','failed','cancelled'].includes(job.status);
      if(remove.disabled) remove.title='작업이 끝나거나 취소된 후 삭제할 수 있습니다.';
      actions.append(remove);
    }
    return row;
  }));
  if(!jobs.length) el('jobs').textContent='이 영상에는 아직 작업이 없습니다.';
  if(openSaved){
    const saved=jobs.find(job=>job.status==='done' && job.kind==='analysis')
      ||jobs.find(job=>job.status==='done' && job.kind==='export');
    autoOpen=saved;
  }
  if(autoOpen) await showJob(autoOpen);
}
library.addEventListener('change',async()=>{
  mediaSelection++;
  delete player.dataset.stopAt;
  const id=library.value;resultMedia=null;folderName=null;browsingClips=browsingReports=false;jobsSignature='';suggestions=[];composeList=[];currentAnalysisJob=null;currentAnalysisTranscribed=false;
  draftRevision=0;draftStatus=null;
  el('compose-burn-captions').disabled=true; el('compose-burn-captions').title=''; el('compose-burn-captions').checked=false;
  el('compose-audio').value='';
  for(const key of ['details','analysis-details','jobs','folders','review-clips','length-hint'])el(key).replaceChildren();
  syncCandidateMedia();
  renderCompose();
  loadDraftStatus();
  el('selected-title').textContent=(library.selectedOptions[0]?.text||'영상 선택')+' · 하이라이트 분석';
  el('jobs-title').textContent=(library.selectedOptions[0]?.text||'영상 선택')+' · 작업 목록';
  el('jobs').textContent=id?'이 영상의 작업을 불러오는 중…':'영상을 선택하세요.';
  renderCandidates(); renderFolders([]); if(!id)return;
  if(teamRole==='viewer'){await listJobs(true);return;}
  if(id) api('/api/media/'+id).then(data=>{
    if(library.value!==id || !data.metadata) return;
    const info=data.metadata;
    el('analysis').elements.index.max=Math.ceil(info.duration_ms/300000)-1;
    el('analysis').elements.audio.placeholder='사용 가능: '+(info.audio.join(', ')||'없음');
  }).catch(error=>notify(error.message, true));
  listJobs(true).catch(error=>notify(error.message, true));
});
async function pollJobs(){
  if(sessionExpired) return;
  try{
    const items=await api('/api/media');
    displayCatalog(items);
    const known=new Set(Array.from(library.options,option=>option.value));
    for(const item of items){
      if(!known.has(item.id)){
        const wasEmpty=library.options.length===0;
        library.add(new Option(item.name,item.id));
        syncCandidateMedia();
        if(wasEmpty) library.dispatchEvent(new Event('change'));
      }
    }
    await listJobs();
  }catch(error){notify(error.message, true);}
  if(!sessionExpired) setTimeout(pollJobs,3000);
}
async function startStudio(){
  const account=await api('/api/session/memberships');
  teamRole=account.role;
  el('team-roles').hidden=!['owner','admin'].includes(teamRole);
  submit(el('member-role'),async()=>{
    const f=el('member-role').elements;
    await api('/api/session/members',{...post({username:f.username.value,role:f.role.value}),method:'PUT'});
    notify('역할을 저장했습니다. 해당 사용자의 다음 요청부터 적용됩니다.');
    f.username.value='';
  });
  el('clear-vod-cache').onclick=()=>Promise.resolve().then(async()=>{
    if(!confirm('다운로드해 둔 치지직 VOD 원본 캐시를 전부 지울까요? 이미 등록된 영상에는 영향이 없습니다.')) return;
    const result=await api('/api/media/vod-cache/clear',{method:'POST'});
    const mb=(result.freed_bytes/1024/1024).toFixed(1);
    notify(result.removed?`VOD 캐시 ${result.removed}개(${mb}MB)를 지웠습니다.`:'지울 캐시가 없습니다.');
  }).catch(error=>notify(error.message,true));
  const canEditGlossary=['owner','admin','editor'].includes(teamRole);
  el('glossary-add').hidden=!canEditGlossary;
  async function renderGlossary(){
    const list=el('glossary-list'); list.replaceChildren();
    for(const entry of await api('/api/glossary')){
      const row=document.createElement('div');row.className='entry-row';
      const label=document.createElement('span');label.textContent=entry.term+' → '+entry.replacement;
      row.append(label);
      if(canEditGlossary){
        const actions=document.createElement('div');actions.className='actions';
        actions.append(button('삭제',async()=>{
          await api('/api/glossary/'+encodeURIComponent(entry.term),{method:'DELETE'});
          await renderGlossary();
        }));
        row.append(actions);
      }
      list.append(row);
    }
    if(!list.childElementCount) list.textContent='등록된 교정 항목이 없습니다.';
  }
  async function renderGlossarySeed(){
    const container=el('glossary-seed'); container.replaceChildren();
    if(!canEditGlossary) return;
    const categories=await api('/api/glossary/seed');
    const keys=Object.keys(categories);
    if(!keys.length) return;
    const select=document.createElement('select'); select.setAttribute('aria-label','게임 용어집 카테고리');
    for(const key of keys){
      const info=categories[key];
      select.add(new Option(info.label+' ('+info.corrections+'개 교정)',key));
    }
    const importButton=button('이 게임 용어 가져오기',async()=>{
      importButton.disabled=true;
      try{
        const result=await api('/api/glossary/seed/'+encodeURIComponent(select.value),{method:'POST'});
        notify(result.added+'개 용어를 추가했습니다.');
        await renderGlossary();
      } finally { importButton.disabled=false; }
    });
    container.append(select, importButton);
  }
  submit(el('glossary-add'),async()=>{
    const f=el('glossary-add').elements;
    await api('/api/glossary',post({term:f.term.value,replacement:f.replacement.value}));
    f.term.value=f.replacement.value='';
    await renderGlossary();
  });
  await renderGlossary();
  try { await renderGlossarySeed(); } catch (error) { notify(error.message, true); }
  const org=document.createElement('select');
  org.setAttribute('aria-label','활성 조직');
  for(const m of account.memberships) org.add(new Option(m.organization+' · '+m.role,m.organization));
  org.value=account.active;
  org.onchange=async()=>{await api('/api/session/organization',post({organization:org.value}));location.reload();};
  el('logout').before(org);
  await refresh(); await pollJobs();
}
startStudio().catch(error=>notify(error.message, true));

